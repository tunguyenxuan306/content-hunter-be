from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..core.auth import get_current_user, require_roles
from ..db import get_db
from ..models import AutomationControl, User
from ..schemas import AutomationControlResponse, EmergencyStopUpdate
from ..core.config import settings
from ..services.automation_control import automation_control
from ..services.notifications import audit
from ..services.background_runtime import heartbeat_snapshot

router = APIRouter(prefix="/api/automation", tags=["automation"])
RESUME_CONFIRMATION = "RESUME PUBLISHING"


@router.get("/control", response_model=AutomationControlResponse)
def read_automation_control(
    db: Session = Depends(get_db),
    _user: User = Depends(get_current_user),
):
    row = automation_control(db)
    heartbeats = heartbeat_snapshot(db.connection())
    # Missing migration/control row must never appear as an enabled system.
    if row is None:
        return {"available": False, "emergency_stop": True, "publishing_enabled": settings.meta_publishing_enabled, "updated_at": None, **heartbeats}
    return {"available": True, "emergency_stop": row.emergency_stop, "publishing_enabled": settings.meta_publishing_enabled, "updated_at": row.updated_at, **heartbeats}


@router.put("/emergency-stop")
def set_emergency_stop(
    payload: EmergencyStopUpdate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("admin")),
):
    row = automation_control(db, lock=True)
    if row is None:
        raise HTTPException(503, {
            "code": "automation_control_migration_required",
            "message": "Automation control is unavailable until database migrations are applied.",
        })
    if row.emergency_stop and not payload.enabled and payload.resume_confirmation != RESUME_CONFIRMATION:
        raise HTTPException(422, {
            "code": "resume_confirmation_required",
            "message": f"Enter {RESUME_CONFIRMATION} to resume publishing.",
        })
    if row.emergency_stop != payload.enabled:
        row.emergency_stop = payload.enabled
        row.updated_by_user_id = admin.id
        audit(db, admin.id, "publishing_emergency_stop_enabled" if payload.enabled else "publishing_emergency_stop_cleared", "automation_control", None, {
            "emergency_stop": payload.enabled,
            "in_flight_requests_may_complete": True,
        })
        db.commit()
        db.refresh(row)
    return {
        "available": True,
        "emergency_stop": row.emergency_stop,
        "publishing_enabled": settings.meta_publishing_enabled,
        "updated_at": row.updated_at,
        "in_flight_requests_may_complete": True,
    }
