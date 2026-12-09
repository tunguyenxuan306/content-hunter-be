from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Query, Session


def scope_to_user(query: Query, model, user) -> Query:
    """Admins can administer legacy/unowned records; editors see only their records."""
    if user.role != "admin":
        query = query.filter(model.owner_user_id == user.id)
    return query


def get_owned_record(db: Session, model, record_id: UUID, user, *, include_deleted: bool = False):
    query = db.query(model).filter(model.id == record_id)
    if not include_deleted and hasattr(model, "deleted_at"):
        query = query.filter(model.deleted_at.is_(None))
    return scope_to_user(query, model, user).first()


def require_owned_record(db: Session, model, record_id: UUID, user, *, include_deleted: bool = False):
    record = get_owned_record(db, model, record_id, user, include_deleted=include_deleted)
    if record is None:
        raise HTTPException(404, "Resource not found")
    return record
