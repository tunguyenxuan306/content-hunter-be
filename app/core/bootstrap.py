from sqlalchemy import text
from sqlalchemy.orm import Session

# Shared between HTTP registration and the operator's create_admin command.
SIGNUP_ROLE_LOCK_ID = 702_612_090_001


def lock_signup_role_assignment(db: Session) -> None:
    """Serialize registration role assignment until its transaction commits."""
    if db.get_bind().dialect.name != "postgresql":
        raise RuntimeError("PostgreSQL is required for account registration.")
    db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": SIGNUP_ROLE_LOCK_ID})
