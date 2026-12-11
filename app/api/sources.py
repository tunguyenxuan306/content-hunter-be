from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy import update
from sqlalchemy.orm import Session
from ..db import get_db
from ..core.auth import get_current_user
from ..core.config import settings
from ..models import ScanJob, Source, SourcePermission
from ..services.access import require_owned_record, scope_to_user
from ..services.notifications import audit
from ..schemas import ScanJobRecoveryResponse, SourceCreate, SourceResponse, SourceUpdate
from ..workers.tasks import scan_source_job

router = APIRouter(prefix="/api/sources", tags=["sources"])


@router.get("", response_model=list[SourceResponse])
def list_sources(
    status_filter: str | None = Query(default=None, alias="status"),
    enabled: bool | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = scope_to_user(db.query(Source), Source, user)
    if status_filter:
        query = query.filter(Source.status == status_filter.upper())
    if enabled is not None:
        query = query.filter(Source.enabled.is_(enabled))
    return query.order_by(Source.created_at.desc()).all()


@router.post("", status_code=201, response_model=SourceResponse)
def create_source(payload: SourceCreate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    source_type = payload.source_type
    access_method = payload.access_method.lower()
    if source_type == "facebook_group" and access_method != "manual_import":
        status_value = "UNSUPPORTED"
    elif source_type == "facebook_page":
        status_value = "PENDING_AUTHORIZATION"
    elif source_type == "external" and access_method == "meta_graph_api":
        status_value = "PENDING_PPCA"
    else:
        status_value = "CONNECTED"
    source = Source(
        **payload.model_dump(exclude={"source_url"}),
        source_url=str(payload.source_url),
        status=status_value,
        owner_user_id=user.id,
    )
    db.add(source)
    if source_type == "facebook_page":
        db.flush()
        db.add_all([
            SourcePermission(source_id=source.id, permission="pages_show_list", granted=False),
            SourcePermission(source_id=source.id, permission="pages_read_engagement", granted=False),
            SourcePermission(source_id=source.id, permission="pages_read_user_content", granted=False),
        ])
    db.flush()
    audit(db, user.id, "source_created", "source", source.id, {"source_type": source.source_type})
    db.commit()
    db.refresh(source)
    return source


@router.get("/jobs")
def list_scan_jobs(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = db.query(ScanJob, Source).join(Source, Source.id == ScanJob.source_id)
    if user.role != "admin":
        query = query.filter(Source.owner_user_id == user.id)
    return [{
        "id": str(job.id),
        "source_id": str(source.id),
        "source_name": source.name,
        "status": job.status,
        "items_found": job.items_found,
        "error_message": job.error_message,
        "started_at": job.started_at,
        "queued_at": job.queued_at,
        "attempt_count": job.attempt_count,
        "next_retry_at": job.next_retry_at,
        "completed_at": job.completed_at,
    } for job, source in query.order_by(ScanJob.started_at.desc()).offset(offset).limit(limit).all()]


@router.get("/{source_id}")
def source_detail(source_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    source = require_owned_record(db, Source, source_id, user)
    return {
        "source": SourceResponse.model_validate(source),
        "permissions": db.query(SourcePermission).filter_by(source_id=source.id).all(),
        "scan_jobs": db.query(ScanJob).filter_by(source_id=source.id).order_by(ScanJob.started_at.desc()).limit(20).all(),
    }


@router.patch("/{source_id}", response_model=SourceResponse)
def update_source(source_id: UUID, payload: SourceUpdate, db: Session = Depends(get_db), user=Depends(get_current_user)):
    source = require_owned_record(db, Source, source_id, user)
    values = payload.model_dump(exclude_unset=True, exclude_none=True)
    if "source_url" in values and values["source_url"] is not None:
        values["source_url"] = str(values["source_url"])
    for key, value in values.items():
        setattr(source, key, value)
    if source.source_type == "facebook_page":
        for permission in ("pages_show_list", "pages_read_engagement", "pages_read_user_content"):
            if not db.query(SourcePermission).filter_by(source_id=source.id, permission=permission).first():
                db.add(SourcePermission(source_id=source.id, permission=permission, granted=False))
    if source.source_type == "facebook_group" and source.access_method.lower() != "manual_import":
        source.status = "UNSUPPORTED"
    elif source.source_type == "facebook_page":
        source.status = "PENDING_AUTHORIZATION"
    elif source.source_type == "external" and source.access_method.lower() == "meta_graph_api":
        source.status = "PENDING_PPCA"
        source.error_message = "Nguồn Page công khai cần Meta phê duyệt PPCA và System User token trước khi quét."
    elif source.status != "ERROR":
        source.status = "CONNECTED" if source.access_method.lower() == "manual_import" else "PENDING_AUTHORIZATION"
    audit(db, user.id, "source_updated", "source", source.id, {"changed_fields": sorted(values)})
    db.commit()
    db.refresh(source)
    return source


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(source_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    source = require_owned_record(db, Source, source_id, user)
    source.enabled = False
    source.status = "DISCONNECTED"
    audit(db, user.id, "source_disconnected", "source", source.id)
    db.commit()


@router.post("/{source_id}/scan", status_code=202)
def request_scan(source_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    source = require_owned_record(db, Source, source_id, user)
    # Serialize scan admission against concurrent API requests and Beat jobs.
    source = db.query(Source).filter(Source.id == source.id).with_for_update().populate_existing().first()
    if source is None:
        raise HTTPException(404, "Source not found")
    if not source.enabled:
        raise HTTPException(409, "Disabled sources cannot be scanned")
    if source.source_type == "facebook_group" or source.access_method.lower() == "manual_import":
        reason = (
            "Không hỗ trợ thu thập tự động Facebook Group."
            if source.source_type == "facebook_group"
            else "Nguồn nhập thủ công không hỗ trợ quét tự động. Hãy chọn Meta Graph API và chỉ quét khi có quyền phù hợp."
        )
        job = ScanJob(
            source_id=source.id, status="BLOCKED", items_found=0,
            error_message=reason,
            completed_at=datetime.now(timezone.utc),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job
    if source.source_type == "external" and (
        not settings.meta_public_page_access_enabled or not settings.meta_public_content_system_user_token
    ):
        source.status = "PENDING_PPCA"
        source.error_message = "Page công khai đang chờ PPCA và System User token được cấu hình an toàn trên backend."
        job = ScanJob(
            source_id=source.id,
            status="BLOCKED",
            items_found=0,
            error_message=source.error_message,
            completed_at=datetime.now(timezone.utc),
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job
    active = db.query(ScanJob).filter(
        ScanJob.source_id == source.id, ScanJob.status.in_(["QUEUED", "RUNNING", "NEEDS_REVIEW"])
    ).first()
    if active:
        return active
    job = ScanJob(source_id=source.id, status="QUEUED", items_found=0)
    db.add(job)
    db.commit()
    db.refresh(job)
    try:
        job.last_enqueued_at = datetime.now(timezone.utc)
        db.commit()
        scan_source_job.delay(str(job.id))
    except Exception as exc:
        job.status = "QUEUED"
        job.error_message = "Could not enqueue source scan; verify Redis and the worker service."
        job.last_enqueued_at = None
        audit(db, user.id, "source_scan_enqueue_failed", "scan_job", job.id, {"error_type": type(exc).__name__})
        db.commit()
        raise HTTPException(503, "Không thể đưa tác vụ quét vào hàng đợi. Hãy kiểm tra Redis và Celery Worker.") from exc
    audit(db, user.id, "source_scan_requested", "scan_job", job.id, {"source_id": str(source.id)})
    db.commit()
    return job


@router.post("/jobs/{job_id}/recover", response_model=ScanJobRecoveryResponse)
def recover_legacy_scan_job(
    job_id: UUID,
    confirm_worker_stopped: bool = Body(default=False, embed=True),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    row = db.query(ScanJob, Source).join(Source, Source.id == ScanJob.source_id).filter(
        ScanJob.id == job_id
    ).with_for_update().first()
    if not row or (user.role != "admin" and row[1].owner_user_id != user.id):
        raise HTTPException(404, "Collection job not found")
    job, source = row
    if (
        job.status != "NEEDS_REVIEW"
        or job.lease_token is not None
        or job.lease_expires_at is not None
        or job.completed_at is not None
    ):
        raise HTTPException(409, "Only a lease-less legacy job awaiting review can be recovered")
    if not source.enabled:
        raise HTTPException(409, "A scan job cannot be recovered while its source is disabled")
    if not confirm_worker_stopped:
        raise HTTPException(422, "Confirm that the previous Worker process has stopped before retrying")
    if job.attempt_count >= 3:
        job.status = "FAILED"
        job.completed_at = datetime.now(timezone.utc)
        job.error_message = "Legacy scan reached the retry limit; request a new scan after confirming its old worker stopped."
        audit(db, user.id, "legacy_scan_recovery_retry_limit_reached", "scan_job", job.id, {
            "source_id": str(source.id), "attempt_count": job.attempt_count,
        })
        db.commit()
        return {"id": job.id, "status": job.status, "enqueued": False}
    now = datetime.now(timezone.utc)
    changed = db.execute(update(ScanJob).where(
        ScanJob.id == job.id,
        ScanJob.status == "NEEDS_REVIEW",
        ScanJob.lease_expires_at.is_(None),
        ScanJob.lease_token.is_(None),
        ScanJob.completed_at.is_(None),
        ScanJob.attempt_count == job.attempt_count,
        ScanJob.attempt_count < 3,
    ).values(
        status="QUEUED", queued_at=now, next_retry_at=None, last_enqueued_at=now,
        completed_at=None, error_message=None,
    ))
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(409, "Scan job changed while it was being recovered")
    audit(db, user.id, "legacy_scan_recovery_confirmed", "scan_job", job.id, {
        "source_id": str(source.id), "attempt_count": job.attempt_count,
    })
    db.commit()
    try:
        # Recovery only re-enqueues source collection. Publishing tasks remain
        # separately guarded by the global Emergency Stop in their own paths.
        scan_source_job.delay(str(job.id))
    except Exception as exc:
        db.execute(update(ScanJob).where(
            ScanJob.id == job.id, ScanJob.status == "QUEUED"
        ).values(last_enqueued_at=None, error_message="Redis unavailable; the confirmed scan remains pending."))
        db.commit()
        raise HTTPException(503, "Scan remains pending; Redis could not accept the task.") from exc
    return {"id": job.id, "status": "QUEUED", "enqueued": True}


@router.get("/jobs/{job_id}")
def scan_job_status(job_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    row = db.query(ScanJob, Source).join(Source, Source.id == ScanJob.source_id).filter(
        ScanJob.id == job_id
    ).first()
    if not row or (user.role != "admin" and row[1].owner_user_id != user.id):
        raise HTTPException(404, "Collection job not found")
    return row[0]
