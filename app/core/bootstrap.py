import hmac
from sqlalchemy import text
from sqlalchemy.orm import Session

# Shared between HTTP registration and the operator's create_admin command.
SIGNUP_ROLE_LOCK_ID = 702_612_090_001


def lock_signup_role_assignment(db: Session) -> None:
    """Serialize registration role assignment until its transaction commits."""
    if db.get_bind().dialect.name != "postgresql":
        raise RuntimeError("PostgreSQL is required for account registration.")
    db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": SIGNUP_ROLE_LOCK_ID})


class AdminBootstrapError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def registration_role(
    *, users_exist: bool, environment: str, configured_code: str, submitted_code: str | None,
) -> str:
    if users_exist:
        return "editor"
    if environment.lower() in {"prod", "production"}:
        if not configured_code:
            raise AdminBootstrapError("admin_bootstrap_not_configured")
        if not submitted_code or not hmac.compare_digest(
            submitted_code.encode("utf-8"), configured_code.encode("utf-8")
        ):
            raise AdminBootstrapError("invalid_admin_bootstrap_code")
    return "admin"
