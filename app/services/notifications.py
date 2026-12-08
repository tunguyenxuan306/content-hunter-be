import uuid
from sqlalchemy.orm import Session
from ..models import Notification


def notify_user(
    db: Session,
    user_id: uuid.UUID | None,
    notification_type: str,
    message_key: str,
    details: dict,
    *,
    entity_id: uuid.UUID | None = None,
    dedupe_key: str,
) -> None:
    if user_id is None:
        return
    if db.query(Notification.id).filter_by(dedupe_key=dedupe_key).first():
        return
    db.add(Notification(
        user_id=user_id,
        notification_type=notification_type,
        message_key=message_key,
        details=details,
        entity_id=entity_id,
        dedupe_key=dedupe_key,
    ))


def audit(
    db: Session,
    user_id: uuid.UUID | None,
    action: str,
    entity_type: str,
    entity_id: uuid.UUID | None,
    details: dict | None = None,
) -> None:
    from ..models import AuditLog

    db.add(AuditLog(
        user_id=user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        details=details or {},
    ))
