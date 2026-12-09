from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError

from ..models import AutomationControl


def automation_control(db: Session, *, lock: bool = False) -> AutomationControl | None:
    try:
        query = db.query(AutomationControl).filter(AutomationControl.id == 1)
        if lock:
            query = query.with_for_update()
        return query.first()
    except SQLAlchemyError:
        db.rollback()
        return None


def publishing_is_stopped(db: Session) -> bool:
    """Fail closed if the singleton control row is missing or enabled."""
    control = automation_control(db)
    return control is None or control.emergency_stop
