from datetime import datetime, timedelta, timezone
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from ..core.auth import get_current_user, require_roles
from ..core.limiter import limiter
from ..db import get_db
from ..models import Page, Post, PublishLog, ScheduledPost, Source
from ..schemas import (
    AutoScheduleRequest,
    PublishNowRequest,
    ReconcilePublishing,
    ScheduleCreate,
    ScheduleReschedule,
    ScheduleSettingsUpdate,
)
from ..services.notifications import audit, notify_user
from ..services.access import require_owned_record
from ..services.scheduling import (
    auto_schedule_approved,
    create_manual_schedule,
    selected_page,
    settings_for,
    settings_json,
    validate_manual_slot,
)
from ..services.automation_control import automation_control

router = APIRouter(prefix="/api/schedule", tags=["scheduler"])
publishing_router = APIRouter(prefix="/api/publishing", tags=["publishing"])


def _schedule_access(schedule: ScheduledPost, user) -> None:
    if user.role != "admin" and schedule.owner_user_id != user.id:
        raise HTTPException(404, "Scheduled post not found")


def _serialize_schedule(schedule: ScheduledPost, db: Session) -> dict:
    post = db.get(Post, schedule.post_id)
    page = db.get(Page, schedule.page_id)
    source = db.get(Source, post.source_id) if post else None
    latest = db.query(PublishLog).filter_by(scheduled_post_id=schedule.id).order_by(
        PublishLog.attempt_number.desc()
    ).first()
    return {
        "id": str(schedule.id),
        "post_id": str(schedule.post_id),
        "page_id": str(schedule.page_id),
        "page_name": page.name if page else None,
        "post_caption": schedule.content_snapshot or (post.edited_content or post.original_content if post else ""),
        "source_name": source.name if source else "",
        "media_snapshot": schedule.media_snapshot or [],
        "scheduled_at": schedule.scheduled_at,
        "status": schedule.status,
        "content_version": schedule.content_version,
        "attempt_count": schedule.attempt_count,
        "last_error_code": latest.error_code if latest else None,
        "last_error_message": latest.error_message if latest else None,
        "facebook_post_id": latest.facebook_post_id if latest else None,
        "actual_published_at": latest.actual_published_at if latest else None,
    }


def _validate_destination(db: Session, page_id: UUID, user) -> Page:
    page = selected_page(db)
    if not page or page.id != page_id:
        raise HTTPException(409, {"code": "facebook_page_not_selected", "message": "Connect and select the authorized Facebook Page before scheduling."})
    if user.role != "admin" and page.owner_user_id != user.id:
        raise HTTPException(404, "Selected destination Page not found")
    return page


def _settings_owner(db: Session, user) -> UUID:
    if user.role != "admin":
        return user.id
    page = selected_page(db)
    return page.owner_user_id if page and page.owner_user_id else user.id


def _require_publishing_resumed(db: Session) -> None:
    # Hold the singleton lock until the caller commits, serializing new queue
    # creation against an admin enabling the stop.
    control = automation_control(db, lock=True)
    if control is None or control.emergency_stop:
        raise HTTPException(423, {
            "code": "publishing_emergency_stopped",
            "message": "Publishing is paused by the global emergency stop.",
        })


@router.get("")
def list_schedule(
    start: datetime | None = None,
    end: datetime | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = db.query(ScheduledPost)
    if user.role != "admin":
        query = query.filter(ScheduledPost.owner_user_id == user.id)
    if start:
        query = query.filter(ScheduledPost.scheduled_at >= start)
    if end:
        query = query.filter(ScheduledPost.scheduled_at <= end)
    return [_serialize_schedule(item, db) for item in query.order_by(ScheduledPost.scheduled_at.asc()).all()]


@router.get("/settings")
def read_settings(db: Session = Depends(get_db), user=Depends(get_current_user)):
    result = settings_json(settings_for(db, _settings_owner(db, user)))
    db.commit()
    return result


@router.put("/settings")
@limiter.limit("20/minute")
def update_settings(
    request: Request,
    payload: ScheduleSettingsUpdate,
    db: Session = Depends(get_db),
    user=Depends(require_roles("admin")),
):
    row = settings_for(db, _settings_owner(db, user))
    row.timezone = payload.timezone
    row.time_slots = [slot.model_dump() for slot in payload.time_slots]
    row.working_days = payload.working_days
    row.daily_limit = payload.daily_limit
    row.auto_schedule_enabled = payload.auto_schedule_enabled
    row.publishing_paused = payload.publishing_paused
    audit(db, user.id, "publishing_settings_updated", "scheduling_settings", row.id, {
        "timezone": row.timezone,
        "daily_limit": row.daily_limit,
        "auto_schedule_enabled": row.auto_schedule_enabled,
        "publishing_paused": row.publishing_paused,
    })
    db.commit()
    return settings_json(row)


@router.post("/auto", status_code=202)
@limiter.limit("10/minute")
def request_auto_schedule(
    request: Request,
    payload: AutoScheduleRequest,
    db: Session = Depends(get_db),
    user=Depends(require_roles("admin")),
):
    _require_publishing_resumed(db)
    try:
        owner_id = _settings_owner(db, user)
        schedules = auto_schedule_approved(db, owner_id, payload.post_ids or None)
        for item in schedules:
            audit(db, user.id, "post_auto_scheduled", "scheduled_post", item.id, {"scheduled_at": item.scheduled_at.isoformat()})
            notify_user(
                db, item.owner_user_id, "scheduled", "workspace.publishing.autoScheduled",
                {"scheduled_at": item.scheduled_at.isoformat()},
                entity_id=item.id, dedupe_key=f"auto-scheduled:{item.id}",
            )
        db.commit()
    except (ValueError, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    return {"scheduled": len(schedules), "items": [_serialize_schedule(item, db) for item in schedules]}


@router.post("", status_code=201)
@limiter.limit("20/minute")
def schedule_post(
    request: Request,
    payload: ScheduleCreate,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    _require_publishing_resumed(db)
    post = require_owned_record(db, Post, payload.post_id, user)
    page = _validate_destination(db, payload.page_id, user)
    settings_owner = page.owner_user_id
    if settings_owner is None:
        raise HTTPException(409, "The selected Page has no connected account owner")
    row = settings_for(db, settings_owner)
    try:
        scheduled = create_manual_schedule(
            db,
            post=post,
            page=page,
            row=row,
            scheduled_at=payload.scheduled_at,
            owner_user_id=user.id,
            override_rules=payload.override_rules,
        )
        audit(db, user.id, "post_scheduled", "scheduled_post", scheduled.id, {
            "scheduled_at": scheduled.scheduled_at.isoformat(),
            "override_rules": payload.override_rules,
        })
        notify_user(
            db, user.id, "scheduled", "workspace.publishing.scheduled",
            {"scheduled_at": scheduled.scheduled_at.isoformat()},
            entity_id=scheduled.id, dedupe_key=f"scheduled:{scheduled.id}:{scheduled.scheduled_at.isoformat()}",
        )
        db.commit()
        db.refresh(scheduled)
    except (ValueError, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    return _serialize_schedule(scheduled, db)


@router.post("/now", status_code=202)
@limiter.limit("10/minute")
def publish_now(
    request: Request,
    payload: PublishNowRequest,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    _require_publishing_resumed(db)
    post = require_owned_record(db, Post, payload.post_id, user)
    if post.status != "APPROVED":
        raise HTTPException(409, "Only approved posts may be published")
    page = selected_page(db)
    if not page:
        raise HTTPException(409, "Connect and select a Facebook Page before publishing")
    if user.role != "admin" and page.owner_user_id != user.id:
        raise HTTPException(404, "Selected destination Page not found")
    row = settings_for(db, page.owner_user_id)
    try:
        scheduled = create_manual_schedule(
            db,
            post=post,
            page=page,
            row=row,
            scheduled_at=datetime.now(timezone.utc) + timedelta(seconds=2),
            owner_user_id=user.id,
            override_rules=True,
        )
        audit(db, user.id, "publish_now_requested", "scheduled_post", scheduled.id)
        db.commit()
        db.refresh(scheduled)
    except (ValueError, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    return {"id": str(scheduled.id), "status": scheduled.status, "dispatch": "background"}


@router.patch("/{schedule_id}")
@limiter.limit("30/minute")
def reschedule_post(
    request: Request,
    schedule_id: UUID,
    payload: ScheduleReschedule,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    scheduled = db.get(ScheduledPost, schedule_id)
    if not scheduled:
        raise HTTPException(404, "Scheduled post not found")
    _schedule_access(scheduled, user)
    if scheduled.status != "QUEUED":
        raise HTTPException(409, "Only queued posts can be rescheduled")
    page = _validate_destination(db, scheduled.page_id, user)
    row = settings_for(db, page.owner_user_id)
    old_status = scheduled.status
    try:
        scheduled.status = "CANCELLED"
        db.flush()
        new_time = validate_manual_slot(
            db, page, row, payload.scheduled_at, override_rules=payload.override_rules
        )
        scheduled.status = old_status
        scheduled.scheduled_at = new_time
        scheduled.upcoming_notification_sent_at = None
        audit(db, user.id, "post_rescheduled", "scheduled_post", scheduled.id, {"scheduled_at": new_time.isoformat()})
        db.commit()
        db.refresh(scheduled)
    except (ValueError, IntegrityError) as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    return _serialize_schedule(scheduled, db)


@router.post("/{schedule_id}/publish-now", status_code=202)
@limiter.limit("10/minute")
def publish_scheduled_now(
    request: Request,
    schedule_id: UUID,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    _require_publishing_resumed(db)
    scheduled = db.get(ScheduledPost, schedule_id)
    if not scheduled:
        raise HTTPException(404, "Scheduled post not found")
    _schedule_access(scheduled, user)
    if scheduled.status != "QUEUED":
        raise HTTPException(409, "Only queued posts can be published now")
    scheduled.scheduled_at = datetime.now(timezone.utc)
    scheduled.upcoming_notification_sent_at = None
    audit(db, user.id, "publish_now_requested", "scheduled_post", scheduled.id)
    db.commit()
    return {"id": str(scheduled.id), "status": "QUEUED", "dispatch": "background"}


@router.delete("/{schedule_id}", status_code=204)
@limiter.limit("30/minute")
def cancel_schedule(
    request: Request,
    schedule_id: UUID,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    scheduled = db.get(ScheduledPost, schedule_id)
    if not scheduled:
        raise HTTPException(404, "Scheduled post not found")
    _schedule_access(scheduled, user)
    if scheduled.status not in {"QUEUED", "FAILED"}:
        raise HTTPException(409, "Only queued or confirmed-failed posts can be cancelled")
    scheduled.status = "CANCELLED"
    scheduled.claim_token = None
    scheduled.claimed_at = None
    post = db.get(Post, scheduled.post_id)
    if post and post.status in {"SCHEDULED", "FAILED"}:
        post.status = "APPROVED"
    audit(db, user.id, "schedule_cancelled", "scheduled_post", scheduled.id)
    db.commit()


@router.post("/{schedule_id}/retry", status_code=202)
@limiter.limit("5/minute")
def retry_schedule(
    request: Request,
    schedule_id: UUID,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    _require_publishing_resumed(db)
    scheduled = db.get(ScheduledPost, schedule_id)
    if not scheduled:
        raise HTTPException(404, "Scheduled post not found")
    _schedule_access(scheduled, user)
    last_attempt = db.query(PublishLog).filter_by(scheduled_post_id=scheduled.id).order_by(
        PublishLog.attempt_number.desc()
    ).first()
    if scheduled.status != "FAILED" or not last_attempt or last_attempt.status != "FAILED":
        raise HTTPException(409, "Retry is allowed only after a definite failed publishing attempt")
    if last_attempt.error_code in {"META_TIMEOUT", "META_NETWORK_ERROR", "META_POST_ID_MISSING"}:
        raise HTTPException(409, "The previous outcome is ambiguous; reconcile it before retrying")
    scheduled.status = "QUEUED"
    scheduled.scheduled_at = datetime.now(timezone.utc)
    scheduled.claim_token = None
    scheduled.claimed_at = None
    post = db.get(Post, scheduled.post_id)
    if post:
        post.status = "SCHEDULED"
    audit(db, user.id, "publishing_retry_requested", "scheduled_post", scheduled.id, {
        "previous_attempt_id": str(last_attempt.attempt_id),
    })
    db.commit()
    return {"id": str(scheduled.id), "status": scheduled.status}


@router.post("/{schedule_id}/reconcile")
@limiter.limit("5/minute")
def reconcile_schedule(
    request: Request,
    schedule_id: UUID,
    payload: ReconcilePublishing,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    scheduled = db.get(ScheduledPost, schedule_id)
    if not scheduled:
        raise HTTPException(404, "Scheduled post not found")
    _schedule_access(scheduled, user)
    if scheduled.status not in {"UNKNOWN", "NEEDS_RECONCILIATION"}:
        raise HTTPException(409, "This schedule does not need reconciliation")
    last_attempt = db.query(PublishLog).filter_by(scheduled_post_id=scheduled.id).order_by(
        PublishLog.attempt_number.desc()
    ).first()
    if not last_attempt:
        raise HTTPException(409, "No publishing attempt is available to reconcile")
    post = db.get(Post, scheduled.post_id)
    if payload.outcome == "published":
        scheduled.status = "PUBLISHED"
        if post:
            post.status = "PUBLISHED"
        last_attempt.status = "PUBLISHED"
        last_attempt.facebook_post_id = payload.facebook_post_id
        last_attempt.actual_published_at = datetime.now(timezone.utc)
        message_key = "workspace.publishing.published"
        action = "publishing_reconciled_published"
    else:
        scheduled.status = "FAILED"
        if post:
            post.status = "FAILED"
        last_attempt.status = "FAILED"
        last_attempt.error_code = "RECONCILED_NOT_PUBLISHED"
        message_key = "workspace.publishing.reconciledNotPublished"
        action = "publishing_reconciled_not_published"
    last_attempt.api_response = {
        **(last_attempt.api_response or {}),
        "reconciliation": payload.outcome,
        "confirmed_by_user_id": str(user.id),
    }
    audit(db, user.id, action, "scheduled_post", scheduled.id, {
        "attempt_id": str(last_attempt.attempt_id),
        "outcome": payload.outcome,
    })
    notify_user(
        db, scheduled.owner_user_id or user.id, "reconciliation", message_key,
        {"scheduled_at": scheduled.scheduled_at.isoformat()},
        entity_id=scheduled.id, dedupe_key=f"reconciled:{scheduled.id}:{last_attempt.attempt_id}",
    )
    db.commit()
    return {"id": str(scheduled.id), "status": scheduled.status}


@router.get("/logs")
def publish_logs(db: Session = Depends(get_db), user=Depends(get_current_user)):
    query = db.query(PublishLog)
    if user.role != "admin":
        query = query.join(ScheduledPost, PublishLog.scheduled_post_id == ScheduledPost.id).filter(
            ScheduledPost.owner_user_id == user.id
        )
    return query.order_by(PublishLog.created_at.desc()).limit(200).all()


@publishing_router.get("/history")
def publishing_history(
    search: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = db.query(PublishLog, ScheduledPost, Post, Page, Source.name).outerjoin(
        ScheduledPost, PublishLog.scheduled_post_id == ScheduledPost.id
    ).join(Post, PublishLog.post_id == Post.id).join(Page, PublishLog.page_id == Page.id).join(
        Source, Post.source_id == Source.id
    )
    if user.role != "admin":
        query = query.filter(ScheduledPost.owner_user_id == user.id)
    if status_filter:
        query = query.filter(PublishLog.status == status_filter.upper())
    if date_from:
        query = query.filter(PublishLog.created_at >= date_from)
    if date_to:
        query = query.filter(PublishLog.created_at <= date_to)
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(or_(
            Post.original_content.ilike(term),
            Post.edited_content.ilike(term),
            Page.name.ilike(term),
            PublishLog.facebook_post_id.ilike(term),
            PublishLog.error_code.ilike(term),
        ))
    total = query.count()
    rows = query.order_by(PublishLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {
        "items": [{
            "attempt_id": str(log.attempt_id),
            "scheduled_post_id": str(schedule.id) if schedule else "",
            "post_id": str(post.id),
            "page_name": page.name,
            "page_id": page.external_id,
            "source_name": source_name,
            "caption": (schedule.content_snapshot if schedule else None) or post.edited_content or post.original_content,
            "media_snapshot": (schedule.media_snapshot if schedule else None) or [],
            "scheduled_at": log.scheduled_at,
            "actual_published_at": log.actual_published_at,
            "facebook_post_id": log.facebook_post_id,
            "status": log.status,
            "error_code": log.error_code,
            "error_message": log.error_message,
            "retry_count": max(0, log.attempt_number - 1),
            "created_at": log.created_at,
        } for log, schedule, post, page, source_name in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
    }


@publishing_router.get("/statuses")
def publishing_statuses():
    return {"statuses": ["DRAFT", "APPROVED", "SCHEDULED", "PUBLISHING", "PUBLISHED", "FAILED", "CANCELLED", "UNKNOWN", "NEEDS_RECONCILIATION"]}
