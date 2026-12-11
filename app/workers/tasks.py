import asyncio
import threading
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from sqlalchemy import and_, update
from sqlalchemy.orm import Session
from ..core.config import settings
from ..db import SessionLocal
from ..integrations.meta import (
    MetaAPIError,
    PublishMedia,
    PublishingDisabled,
    create_publisher,
)
from ..models import (
    ConnectedAccount,
    ScanJob,
    Source,
    Page,
    Post,
    PublishLog,
    ScheduledPost,
    SchedulingSettings,
)
from ..services.notifications import audit, notify_user
from ..services.automation_control import automation_control, publishing_is_stopped
from ..services.scheduling import (
    _is_source_page_destination,
    as_aware_utc,
    auto_schedule_approved,
    publication_snapshot,
    source_text_is_unedited,
)
from ..services.storage import read_media
from ..services.token_vault import TokenVaultError, decrypt_credentials
from ..services.source_adapters import collect_meta_page, page_id_for_source
from .celery_app import celery_app


def _safe_payload(payload: dict) -> dict:
    if isinstance(payload, dict):
        return {
            key: "[redacted]" if key.lower() in {
                "access_token", "token", "appsecret_proof", "client_secret", "fb_exchange_token",
            } else _safe_payload(value)
            for key, value in payload.items()
        }
    if isinstance(payload, list):
        return [_safe_payload(value) for value in payload]
    return payload


def _finish_failure(
    db: Session,
    schedule: ScheduledPost,
    post: Post | None,
    page: Page | None,
    attempt: PublishLog,
    *,
    code: str,
    message: str,
    ambiguous: bool,
    response: dict | None = None,
) -> None:
    now = datetime.now(timezone.utc)
    if ambiguous:
        schedule.status = "UNKNOWN"
        if post:
            post.status = "UNKNOWN"
        attempt.status = "UNKNOWN"
    else:
        schedule.status = "FAILED"
        if post:
            post.status = "FAILED"
        attempt.status = "FAILED"
    attempt.error_code = code[:255]
    attempt.error_message = message[:2000]
    attempt.api_response = _safe_payload(response or {})
    schedule.claim_token = None
    schedule.claimed_at = None
    owner_id = schedule.owner_user_id or (page.owner_user_id if page else None)
    notification_type = "reconciliation" if ambiguous else "publish_failed"
    message_key = "workspace.publishing.needsReconciliation" if ambiguous else "workspace.publishing.failed"
    notify_user(
        db,
        owner_id,
        notification_type,
        message_key,
        {"error_code": code, "scheduled_at": schedule.scheduled_at.isoformat()},
        entity_id=schedule.id,
        dedupe_key=f"publishing-result:{schedule.id}:{attempt.attempt_id}",
    )
    if code in {"190", "FACEBOOK_AUTHORIZATION_EXPIRED"} and page:
        page.connection_status = "EXPIRED"
        page.is_connected = False
        page.is_selected = False
        notify_user(
            db, page.owner_user_id, "authorization_expired", "workspace.publishing.authorizationExpired",
            {"page_name": page.name}, entity_id=page.id,
            dedupe_key=f"meta-expired:{page.id}:{attempt.attempt_id}",
        )
    elif code in {"200", "10", "FACEBOOK_PERMISSION_MISSING", "FACEBOOK_PAGE_TASK_MISSING"} and page:
        page.connection_status = "ERROR"
        page.is_connected = False
        page.is_selected = False
    audit(db, owner_id, "publishing_attempt_ambiguous" if ambiguous else "publishing_attempt_failed", "publish_attempt", attempt.attempt_id, {
        "schedule_id": str(schedule.id),
        "error_code": code,
        "at": now.isoformat(),
    })


def _claim_schedule(db: Session, schedule_id: UUID | None = None) -> tuple[ScheduledPost, Post | None, Page | None, PublishLog] | None:
    # No row or an enabled stop is a fail-closed condition.
    if publishing_is_stopped(db):
        return None
    now = datetime.now(timezone.utc)
    fresh_after = now - timedelta(minutes=settings.schedule_lateness_grace_minutes)
    query = db.query(ScheduledPost.id).filter(
        ScheduledPost.status == "QUEUED",
        ScheduledPost.scheduled_at <= now,
        ScheduledPost.scheduled_at >= fresh_after,
    )
    if schedule_id:
        query = query.filter(ScheduledPost.id == schedule_id)
    candidate_ids = [row[0] for row in query.order_by(ScheduledPost.scheduled_at.asc()).limit(1).all()]
    if not candidate_ids:
        return None
    target_id = candidate_ids[0]
    claim_token = uuid4().hex
    claimed = db.execute(
        update(ScheduledPost)
        .where(
            ScheduledPost.id == target_id,
            ScheduledPost.status == "QUEUED",
            ScheduledPost.scheduled_at <= now,
            ScheduledPost.scheduled_at >= fresh_after,
        )
        .values(
            status="PUBLISHING",
            claim_token=claim_token,
            claimed_at=now,
            attempt_count=ScheduledPost.attempt_count + 1,
        )
    )
    if claimed.rowcount != 1:
        db.rollback()
        return None
    schedule = db.get(ScheduledPost, target_id)
    post = db.get(Post, schedule.post_id) if schedule else None
    page = db.get(Page, schedule.page_id) if schedule else None
    attempt_number = schedule.attempt_count
    attempt = PublishLog(
        post_id=schedule.post_id,
        page_id=schedule.page_id,
        scheduled_post_id=schedule.id,
        attempt_number=attempt_number,
        idempotency_key=f"schedule:{schedule.id}:attempt:{attempt_number}",
        scheduled_at=schedule.scheduled_at,
        status="PUBLISHING",
        retry_count=max(0, attempt_number - 1),
    )
    db.add(attempt)
    if post and post.status == "SCHEDULED":
        post.status = "PUBLISHING"
    db.commit()
    db.refresh(schedule)
    db.refresh(attempt)
    return schedule, post, page, attempt


def _admit_publish_request(db: Session, attempt: PublishLog) -> bool:
    """Serialize request admission with emergency-stop changes via a row lock."""
    control = automation_control(db, lock=True)
    if control is None or control.emergency_stop:
        return False
    attempt.request_started_at = datetime.now(timezone.utc)
    db.commit()
    return True


def _process_schedule(schedule_id: UUID | None = None) -> bool:
    db: Session = SessionLocal()
    try:
        claimed = _claim_schedule(db, schedule_id)
        if not claimed:
            return False
        schedule, post, page, attempt = claimed
        if not post or post.deleted_at or post.status != "PUBLISHING":
            _finish_failure(
                db, schedule, post, page, attempt,
                code="POST_NOT_PUBLISHABLE",
                message="The scheduled post is missing, deleted, or no longer publishable.",
                ambiguous=False,
            )
            db.commit()
            return False
        if source_text_is_unedited(post.original_content, post.edited_content):
            _finish_failure(
                db, schedule, post, page, attempt,
                code="SOURCE_TEXT_UNCHANGED",
                message="The scheduled content is unchanged from the source and was blocked before sending.",
                ambiguous=False,
            )
            db.commit()
            return False
        if not page or not page.is_selected or not page.is_connected or page.connection_status != "CONNECTED":
            _finish_failure(
                db, schedule, post, page, attempt,
                code="FACEBOOK_PAGE_NOT_CONNECTED",
                message="The selected Facebook Page is disconnected or no longer authorized.",
                ambiguous=False,
            )
            db.commit()
            return False
        if _is_source_page_destination(db, post, page):
            _finish_failure(
                db, schedule, post, page, attempt,
                code="SOURCE_PAGE_DESTINATION_FORBIDDEN",
                message="The publishing destination is the Facebook Page used as this post's source.",
                ambiguous=False,
            )
            db.commit()
            return False
        if schedule.owner_user_id is None or page.owner_user_id != schedule.owner_user_id:
            _finish_failure(
                db, schedule, post, page, attempt,
                code="FACEBOOK_PAGE_OWNER_MISMATCH",
                message="The publishing request owner does not own the selected Facebook Page connection.",
                ambiguous=False,
            )
            db.commit()
            return False
        settings_row = db.query(SchedulingSettings).filter_by(user_id=page.owner_user_id).first()
        if settings_row and settings_row.publishing_paused:
            schedule.status = "QUEUED"
            schedule.scheduled_at = datetime.now(timezone.utc) + timedelta(seconds=30)
            schedule.claim_token = None
            schedule.claimed_at = None
            if post:
                post.status = "SCHEDULED"
            attempt.status = "CANCELLED"
            attempt.error_code = "PUBLISHING_PAUSED"
            attempt.error_message = "Publishing was paused before this job reached Meta."
            db.commit()
            return False
        account = db.get(ConnectedAccount, page.token_reference) if page.token_reference else None
        if not account or account.user_id != page.owner_user_id:
            _finish_failure(
                db, schedule, post, page, attempt,
                code="FACEBOOK_TOKEN_MISSING",
                message="No authorized Page token is available. Reconnect the Facebook account.",
                ambiguous=False,
            )
            db.commit()
            return False
        if account.expires_at and as_aware_utc(account.expires_at) <= datetime.now(timezone.utc):
            page.connection_status = "EXPIRED"
            page.is_connected = False
            page.is_selected = False
            _finish_failure(
                db, schedule, post, page, attempt,
                code="FACEBOOK_AUTHORIZATION_EXPIRED",
                message="Facebook authorization has expired. Reconnect the account before publishing.",
                ambiguous=False,
            )
            db.commit()
            return False
        permissions = set(account.granted_permissions or [])
        if not {"pages_show_list", "pages_read_engagement", "pages_manage_posts"}.issubset(permissions):
            _finish_failure(
                db, schedule, post, page, attempt,
                code="FACEBOOK_PERMISSION_MISSING",
                message="The connected account is missing Page publishing permissions.",
                ambiguous=False,
            )
            db.commit()
            return False
        if not set(page.tasks or []).intersection({"CREATE_CONTENT", "MANAGE"}):
            _finish_failure(
                db, schedule, post, page, attempt,
                code="FACEBOOK_PAGE_TASK_MISSING",
                message="The connected account no longer has permission to create Page content.",
                ambiguous=False,
            )
            db.commit()
            return False
        try:
            credentials = decrypt_credentials(account.encrypted_credentials)
            page_token = credentials.get("page_tokens", {}).get(page.external_id)
            if not isinstance(page_token, str) or not page_token:
                raise TokenVaultError("The encrypted Page token is missing")
        except TokenVaultError:
            _finish_failure(
                db, schedule, post, page, attempt,
                code="FACEBOOK_TOKEN_UNAVAILABLE",
                message="The encrypted Facebook Page token is unavailable. Reconnect the account.",
                ambiguous=False,
            )
            db.commit()
            return False
        if schedule.content_snapshot is None:
            message, media_snapshot = publication_snapshot(db, post)
            schedule.content_snapshot = message
            schedule.media_snapshot = media_snapshot
            schedule.content_version = post.edit_version
        media_items: list[PublishMedia] = []
        try:
            for snapshot in schedule.media_snapshot or []:
                media_items.append(PublishMedia(
                    file_name=snapshot["file_name"],
                    mime_type=snapshot["mime_type"],
                    content=read_media(snapshot["object_key"]),
                ))
        except (KeyError, FileNotFoundError, OSError, ValueError):
            _finish_failure(
                db, schedule, post, page, attempt,
                code="SCHEDULED_MEDIA_UNAVAILABLE",
                message="A scheduled image is missing or could not be read from private storage.",
                ambiguous=False,
            )
            db.commit()
            return False
        caption = schedule.content_snapshot or ""
        if not caption.strip() and not media_items:
            _finish_failure(
                db, schedule, post, page, attempt,
                code="EMPTY_PUBLISH_CONTENT",
                message="A text-only Facebook post requires content.",
                ambiguous=False,
            )
            db.commit()
            return False
        db.commit()
        # This admission marker is committed while holding the same singleton
        # row lock used by the emergency-stop endpoint. Tasks admitted before
        # the stop may already be in flight; they cannot be cancelled safely.
        if not _admit_publish_request(db, attempt):
            schedule.status = "QUEUED"
            schedule.claim_token = None
            schedule.claimed_at = None
            post.status = "SCHEDULED"
            attempt.status = "CANCELLED"
            attempt.error_code = "GLOBAL_EMERGENCY_STOP_ACTIVE"
            attempt.error_message = "Publishing was stopped before this request was admitted to Meta."
            audit(db, schedule.owner_user_id, "publishing_blocked_by_emergency_stop", "publish_attempt", attempt.attempt_id, {
                "schedule_id": str(schedule.id),
            })
            db.commit()
            return False
        try:
            publisher = create_publisher()
            result = asyncio.run(publisher.publish(page.external_id, page_token, caption, media_items))
        except PublishingDisabled:
            _finish_failure(
                db, schedule, post, page, attempt,
                code="DEVELOPMENT_ADAPTER_DISABLED",
                message="Development publishing is non-publishing. Configure and verify Meta authorization to publish.",
                ambiguous=False,
            )
        except ValueError as exc:
            _finish_failure(
                db, schedule, post, page, attempt,
                code="PUBLISH_VALIDATION_FAILED",
                message=str(exc),
                ambiguous=False,
            )
        except MetaAPIError as exc:
            _finish_failure(
                db, schedule, post, page, attempt,
                code=exc.code,
                message=str(exc),
                ambiguous=exc.ambiguous,
                response=exc.payload,
            )
        except Exception as exc:
            # An unexpected error after the network call starts may follow a successful remote write.
            _finish_failure(
                db, schedule, post, page, attempt,
                code="PUBLISH_OUTCOME_UNKNOWN",
                message="The publishing worker failed after starting the Meta request; reconcile before retrying.",
                ambiguous=True,
                response={"exception_type": type(exc).__name__},
            )
        else:
            now = datetime.now(timezone.utc)
            schedule.status = "PUBLISHED"
            schedule.claim_token = None
            schedule.claimed_at = None
            post.status = "PUBLISHED"
            attempt.status = "PUBLISHED"
            attempt.facebook_post_id = result.facebook_post_id
            attempt.actual_published_at = now
            attempt.api_response = _safe_payload(result.response)
            page.last_checked_at = now
            notify_user(
                db,
                schedule.owner_user_id or page.owner_user_id,
                "publish_success",
                "workspace.publishing.published",
                {"page_name": page.name, "facebook_post_id": result.facebook_post_id},
                entity_id=schedule.id,
                dedupe_key=f"publish-success:{schedule.id}:{attempt.attempt_id}",
            )
            audit(db, schedule.owner_user_id or page.owner_user_id, "publishing_succeeded", "publish_attempt", attempt.attempt_id, {
                "schedule_id": str(schedule.id),
                "facebook_post_id": result.facebook_post_id,
            })
        db.commit()
        return schedule.status == "PUBLISHED"
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.publish_scheduled_post")
def publish_scheduled_post(schedule_id: str):
    return _process_schedule(UUID(schedule_id))


@celery_app.task(name="app.workers.tasks.publish_due_posts")
def publish_due_posts():
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=settings.schedule_lateness_grace_minutes)
        overdue = db.query(ScheduledPost).filter(
            ScheduledPost.status == "QUEUED", ScheduledPost.scheduled_at < cutoff
        ).all()
        for item in overdue:
            item.status = "MISSED"
            item.claim_token = None; item.claimed_at = None
            post = db.get(Post, item.post_id)
            if post and post.status == "SCHEDULED": post.status = "APPROVED"
            page = db.get(Page, item.page_id)
            owner_id = item.owner_user_id or (page.owner_user_id if page else None)
            notify_user(db, owner_id, "schedule_missed", "workspace.publishing.missed", {
                "scheduled_at": item.scheduled_at.isoformat(),
            }, entity_id=item.id, dedupe_key=f"schedule-missed:{item.id}")
            audit(db, owner_id, "scheduled_post_missed", "scheduled_post", item.id, {})
        db.commit()
        due_ids = [
            row[0] for row in db.query(ScheduledPost.id).filter(
                ScheduledPost.status == "QUEUED",
                ScheduledPost.scheduled_at <= now,
                ScheduledPost.scheduled_at >= cutoff,
            ).order_by(ScheduledPost.scheduled_at.asc()).limit(100).all()
        ]
    finally:
        db.close()
    completed = 0
    for schedule_id in due_ids:
        completed += int(_process_schedule(schedule_id))
    return {"claimed": len(due_ids), "published": completed}


@celery_app.task(name="app.workers.tasks.auto_schedule_approved")
def schedule_approved_posts():
    db = SessionLocal()
    try:
        owner_ids = [
            row[0] for row in db.query(SchedulingSettings.user_id).filter(
                SchedulingSettings.auto_schedule_enabled.is_(True),
                SchedulingSettings.publishing_paused.is_(False),
            ).all()
        ]
        created = 0
        paused = False
        for owner_id in owner_ids:
            control = automation_control(db, lock=True)
            if control is None or control.emergency_stop:
                db.rollback()
                paused = True
                break
            items = auto_schedule_approved(db, owner_id)
            for item in items:
                audit(db, owner_id, "post_auto_scheduled", "scheduled_post", item.id, {
                    "scheduled_at": item.scheduled_at.isoformat(),
                })
                notify_user(
                    db, owner_id, "scheduled", "workspace.publishing.autoScheduled",
                    {"scheduled_at": item.scheduled_at.isoformat()},
                    entity_id=item.id, dedupe_key=f"auto-scheduled:{item.id}",
                )
            db.commit()
            created += len(items)
        return {"scheduled": created, "paused": paused}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.recover_stale_publish_claims")
def recover_stale_publish_claims():
    db = SessionLocal()
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(minutes=5)
        stale = db.query(ScheduledPost).filter(
            ScheduledPost.status == "PUBLISHING",
            ScheduledPost.claimed_at < cutoff,
        ).all()
        for schedule in stale:
            schedule.status = "NEEDS_RECONCILIATION"
            schedule.claim_token = None
            schedule.claimed_at = None
            post = db.get(Post, schedule.post_id)
            if post:
                post.status = "NEEDS_RECONCILIATION"
            attempt = db.query(PublishLog).filter_by(scheduled_post_id=schedule.id).order_by(
                PublishLog.attempt_number.desc()
            ).first()
            if attempt and attempt.status == "PUBLISHING":
                attempt.status = "NEEDS_RECONCILIATION"
                attempt.error_code = "WORKER_LEASE_EXPIRED"
                attempt.error_message = "The worker stopped while publishing; verify the Facebook Page before retrying."
            page = db.get(Page, schedule.page_id)
            owner_id = schedule.owner_user_id or (page.owner_user_id if page else None)
            notify_user(
                db, owner_id, "reconciliation", "workspace.publishing.needsReconciliation",
                {"error_code": "WORKER_LEASE_EXPIRED"},
                entity_id=schedule.id, dedupe_key=f"worker-lease-expired:{schedule.id}",
            )
        db.commit()
        return {"needs_reconciliation": len(stale)}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.notify_upcoming_posts")
def notify_upcoming_posts():
    db = SessionLocal()
    try:
        now = datetime.now(timezone.utc)
        soon = now + timedelta(hours=1)
        rows = db.query(ScheduledPost).filter(
            ScheduledPost.status == "QUEUED",
            ScheduledPost.scheduled_at > now,
            ScheduledPost.scheduled_at <= soon,
            ScheduledPost.upcoming_notification_sent_at.is_(None),
        ).all()
        for schedule in rows:
            notify_user(
                db,
                schedule.owner_user_id,
                "upcoming",
                "workspace.publishing.upcoming",
                {"scheduled_at": schedule.scheduled_at.isoformat()},
                entity_id=schedule.id,
                dedupe_key=f"upcoming:{schedule.id}",
            )
            schedule.upcoming_notification_sent_at = now
        db.commit()
        return {"notified": len(rows)}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.scan_source_job")
def scan_source_job(job_id: str):
    """Collect one source through Meta Graph API and persist only new text posts."""
    db = SessionLocal()
    try:
        parsed_job_id = UUID(job_id)
        now = datetime.now(timezone.utc)
        lease_token = uuid4().hex
        claimed = db.execute(
            update(ScanJob)
            .where(ScanJob.id == parsed_job_id, ScanJob.status == "QUEUED", ScanJob.attempt_count < 3,
                   (ScanJob.next_retry_at.is_(None) | (ScanJob.next_retry_at <= now)))
            .values(status="RUNNING", started_at=now, error_message=None,
                    attempt_count=ScanJob.attempt_count + 1, lease_token=lease_token,
                    lease_expires_at=now + timedelta(seconds=90))
        )
        if claimed.rowcount != 1:
            db.rollback()
            existing = db.get(ScanJob, parsed_job_id)
            return {"status": existing.status if existing else "missing_job"}
        db.commit()
        job = db.get(ScanJob, parsed_job_id)
        if not job:
            return {"status": "missing_job"}
        # Keep the PostgreSQL lease alive while a potentially slow upstream scan runs.
        lease_stop = threading.Event()
        def renew_lease():
            while not lease_stop.wait(20):
                lease_db = SessionLocal()
                try:
                    changed = lease_db.execute(update(ScanJob).where(
                        ScanJob.id == parsed_job_id, ScanJob.status == "RUNNING", ScanJob.lease_token == lease_token
                    ).values(lease_expires_at=datetime.now(timezone.utc) + timedelta(seconds=90)))
                    lease_db.commit()
                    if changed.rowcount != 1: return
                except Exception:
                    lease_db.rollback(); return
                finally: lease_db.close()
        lease_thread = threading.Thread(target=renew_lease, daemon=True)
        lease_thread.start()
        source = db.get(Source, job.source_id)
        if not source or not source.enabled:
            job.status = "BLOCKED"
            job.error_message = "Nguồn không tồn tại hoặc đã tắt."
            job.completed_at = datetime.now(timezone.utc)
            lease_stop.set(); lease_thread.join(timeout=2)
            job.lease_token = None; job.lease_expires_at = None
            db.commit()
            return {"status": job.status}
        try:
            if source.source_type == "facebook_group":
                raise RuntimeError("Không hỗ trợ quét Facebook Group.")
            collection = asyncio.run(collect_meta_page(source, db))
            inserted = 0
            for item in collection.posts:
                # Graph post IDs identify a Facebook post globally, including
                # when a source was recreated or represented by another alias.
                exists = db.query(Post.id).join(Source, Source.id == Post.source_id).filter(
                    Post.external_post_id == item["external_post_id"],
                    Source.access_method == "meta_graph_api",
                    Source.source_type.in_(["facebook_page", "external"]),
                ).first() or db.query(Post.id).filter_by(facebook_post_id=item["external_post_id"]).first()
                if exists:
                    continue
                db.add(Post(
                    source_id=source.id,
                    owner_user_id=source.owner_user_id,
                    external_post_id=item["external_post_id"],
                    facebook_post_id=item["external_post_id"],
                    original_content=item["original_content"],
                    source_url=item["source_url"],
                    original_publication_date=item["original_publication_date"],
                    status="COLLECTED",
                    media_asset_ids=[],
                    hashtags=[],
                    facebook_metrics=item.get("facebook_metrics"),
                ))
                inserted += 1
            source.last_successful_collection = datetime.now(timezone.utc)
            source.collection_cursor = collection.next_cursor
            source.error_message = None
            source.status = "CONNECTED"
            job.status = "PARTIAL" if collection.truncated else "COMPLETED"
            job.items_found = inserted
            if collection.truncated:
                job.error_message = "Quét bị giới hạn ở 1.000 bài cho mỗi lần chạy; lần quét tiếp theo sẽ tiếp tục theo lịch."
        except MetaAPIError as exc:
            message = str(exc)[:2000]
            error_code = exc.code
            if exc.code == "190":
                page_id = page_id_for_source(source)
                page = db.query(Page).filter_by(external_id=page_id).first() if page_id else None
                if page:
                    page.connection_status = "EXPIRED"
                    page.is_connected = False
                    page.is_selected = False
                source.status = "PENDING_AUTHORIZATION"
                message = "Meta token đã hết hạn hoặc bị thu hồi. Hãy kết nối lại tài khoản quản lý Page."
                job.status = "BLOCKED"
            elif error_code in {"10", "200", "283", "FACEBOOK_PERMISSION_MISSING", "FACEBOOK_PAGE_TASK_MISSING"}:
                source.status = "PENDING_AUTHORIZATION"
                job.status = "BLOCKED"
            elif exc.rate_limited:
                job.status = "QUEUED" if job.attempt_count < 3 else "RATE_LIMITED"
                job.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=min(30 * (2 ** (job.attempt_count - 1)), 300)) if job.status == "QUEUED" else None
                message = "Meta API đang giới hạn tốc độ. Hãy đợi chu kỳ quét tiếp theo trước khi thử lại."
            else:
                job.status = "FAILED"
                source.status = "ERROR"
            source.error_message = message
            job.error_message = message
        except Exception as exc:
            message = str(exc)[:2000]
            pending_ppca = source.source_type == "external" and ("PPCA" in message or "System User token" in message)
            retry = not pending_ppca and job.attempt_count < 3
            source.status = "PENDING_PPCA" if pending_ppca else "ERROR"
            job.status = "BLOCKED" if pending_ppca or "quyền" in message.lower() else "FAILED"
            source.error_message = message
            if retry and job.status == "FAILED":
                job.status = "QUEUED"
                job.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=min(30 * (2 ** (job.attempt_count - 1)), 300))
            job.error_message = message
        finally:
            if job.status not in {"QUEUED", "RUNNING"}:
                job.completed_at = datetime.now(timezone.utc)
            lease_stop.set(); lease_thread.join(timeout=2)
        owns_lease = db.execute(update(ScanJob).where(
            ScanJob.id == parsed_job_id, ScanJob.lease_token == lease_token
        ).values(lease_token=None, lease_expires_at=None)).rowcount
        if owns_lease != 1:
            db.rollback()
            return {"status": "lease_lost"}
        db.commit()
        return {"status": job.status, "items_found": job.items_found, "error": job.error_message}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.scan_authorized_sources")
def scan_authorized_sources():
    """Enqueue due, enabled Page sources; actual authorization is checked by the worker."""
    db = SessionLocal()
    queued = 0
    try:
        now = datetime.now(timezone.utc)
        sources = db.query(Source).filter(
            Source.enabled.is_(True),
            Source.source_type.in_(["facebook_page", "external"]),
            Source.access_method == "meta_graph_api",
            Source.status.notin_(["UNSUPPORTED", "DISCONNECTED"]),
        ).all()
        for candidate in sources:
            # The API scan endpoint takes the same row lock so concurrent
            # periodic/manual admissions see the first committed active job.
            source = db.query(Source).filter(Source.id == candidate.id).with_for_update().populate_existing().first()
            if not source or not source.enabled:
                continue
            # An external Page must not be polled until PPCA is approved. Managed
            # Pages are still eligible because their Page tokens are separately checked.
            if source.source_type == "external" and not (
                settings.meta_public_page_access_enabled and settings.meta_public_content_system_user_token
            ):
                continue
            if source.source_type == "facebook_page":
                page_id = page_id_for_source(source)
                linked = db.query(Page.id).filter(
                    Page.external_id == page_id,
                    Page.owner_user_id == source.owner_user_id if source.owner_user_id else Page.owner_user_id.is_not(None),
                    Page.is_connected.is_(True),
                    Page.connection_status == "CONNECTED",
                ).first() if page_id else None
                if not linked:
                    continue
            last = source.last_successful_collection
            if last and (now - as_aware_utc(last)).total_seconds() < source.collection_frequency_minutes * 60:
                continue
            # Don't hammer the queue if a previous scan is still pending/running.
            active = db.query(ScanJob.id).filter(
                ScanJob.source_id == source.id, ScanJob.status.in_(["QUEUED", "RUNNING", "NEEDS_REVIEW"])
            ).first()
            if active:
                continue
            job = ScanJob(source_id=source.id, status="QUEUED", items_found=0)
            db.add(job)
            db.flush()
            job_id = str(job.id)
            job.last_enqueued_at = datetime.now(timezone.utc)
            # Persist before enqueue: a fast worker must never observe a task
            # whose ScanJob row is still uncommitted.
            db.commit()
            try:
                scan_source_job.delay(job_id)
            except Exception:
                queued_job = db.get(ScanJob, UUID(job_id))
                if queued_job:
                    queued_job.status = "QUEUED"
                    queued_job.error_message = "Could not enqueue source scan; verify Redis and the worker service."
                    queued_job.last_enqueued_at = None
                    db.commit()
                continue
            queued += 1
        return {"queued": queued}
    finally:
        db.close()
