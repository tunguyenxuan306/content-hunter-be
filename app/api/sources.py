from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session
from ..db import get_db
from ..core.auth import get_current_user, require_roles
from ..core.config import settings
from ..models import ScanJob, Source, SourcePermission
from ..schemas import SourceCreate, SourceResponse, SourceUpdate
from ..workers.tasks import scan_source_job

router = APIRouter(prefix="/api/sources", tags=["sources"])


@router.get("", response_model=list[SourceResponse])
def list_sources(
    status_filter: str | None = Query(default=None, alias="status"),
    enabled: bool | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = db.query(Source)
    if status_filter:
        query = query.filter(Source.status == status_filter.upper())
    if enabled is not None:
        query = query.filter(Source.enabled.is_(enabled))
    return query.order_by(Source.created_at.desc()).all()


@router.post("", status_code=201)
def create_source(payload: SourceCreate, db: Session = Depends(get_db), user=Depends(require_roles("admin"))):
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
    source = Source(**payload.model_dump(exclude={"source_url"}), source_url=str(payload.source_url), status=status_value)
    db.add(source)
    if source_type == "facebook_page":
        db.flush()
        db.add_all([
            SourcePermission(source_id=source.id, permission="pages_show_list", granted=False),
            SourcePermission(source_id=source.id, permission="pages_read_engagement", granted=False),
            SourcePermission(source_id=source.id, permission="pages_read_user_content", granted=False),
        ])
    db.commit()
    db.refresh(source)
    return source


@router.get("/{source_id}")
def source_detail(source_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    source = db.get(Source, source_id)
    if not source:
        raise HTTPException(404, "Source not found")
    return {
        "source": SourceResponse.model_validate(source),
        "permissions": db.query(SourcePermission).filter_by(source_id=source.id).all(),
        "scan_jobs": db.query(ScanJob).filter_by(source_id=source.id).order_by(ScanJob.started_at.desc()).limit(20).all(),
    }


@router.patch("/{source_id}", response_model=SourceResponse)
def update_source(source_id: UUID, payload: SourceUpdate, db: Session = Depends(get_db), user=Depends(require_roles("admin"))):
    source = db.get(Source, source_id)
    if not source:
        raise HTTPException(404, "Source not found")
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
    db.commit()
    db.refresh(source)
    return source


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(source_id: UUID, db: Session = Depends(get_db), user=Depends(require_roles("admin"))):
    source = db.get(Source, source_id)
    if not source:
        raise HTTPException(404, "Source not found")
    source.enabled = False
    source.status = "DISCONNECTED"
    db.commit()


@router.post("/{source_id}/scan", status_code=202)
def request_scan(source_id: UUID, db: Session = Depends(get_db), user=Depends(require_roles("admin"))):
    source = db.get(Source, source_id)
    if not source:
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
        ScanJob.source_id == source.id, ScanJob.status.in_(["QUEUED", "RUNNING"])
    ).first()
    if active:
        return active
    job = ScanJob(source_id=source.id, status="QUEUED", items_found=0)
    db.add(job)
    db.commit()
    db.refresh(job)
    try:
        scan_source_job.delay(str(job.id))
    except Exception as exc:
        job.status = "FAILED"
        job.error_message = f"Không gửi được tác vụ tới Celery: {str(exc)[:500]}"
        job.completed_at = datetime.now(timezone.utc)
        db.commit()
        raise HTTPException(503, "Không thể đưa tác vụ quét vào hàng đợi. Hãy kiểm tra Redis và Celery Worker.") from exc
    return job


@router.get("/jobs/{job_id}")
def scan_job_status(job_id: UUID, db: Session = Depends(get_db), user=Depends(get_current_user)):
    job = db.get(ScanJob, job_id)
    if not job:
        raise HTTPException(404, "Collection job not found")
    return job
