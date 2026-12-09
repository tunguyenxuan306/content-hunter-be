import logging
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.orm import Session
from ..core.bootstrap import AdminBootstrapError, lock_signup_role_assignment, registration_role
from ..core.config import settings
from ..core.limiter import limiter
from ..db import get_db
from ..models import AuditLog, PasswordResetToken, User
from ..schemas import AccountStatusUpdate, LoginRequest, PasswordRecoveryComplete, PasswordRecoveryRequest, TokenResponse, UserCreate
from ..core.security import create_access_token, hash_password, verify_password
from ..core.auth import get_current_user, require_roles
from ..services.notifications import audit
from ..services.password_recovery import create_recovery_secret, email_provider_configured, recovery_token_digest, send_recovery_email

router = APIRouter(prefix="/api/auth", tags=["auth"])
logger = logging.getLogger(__name__)


def _is_test_environment() -> bool:
    return settings.environment.lower() == "test"


@router.post("/register", status_code=status.HTTP_201_CREATED)
@limiter.limit("10/minute", exempt_when=_is_test_environment)
def register(request: Request, payload: UserCreate, db: Session = Depends(get_db)):
    # The advisory transaction lock makes the first-user admin decision safe
    # when Render runs multiple API workers or two signups arrive together.
    lock_signup_role_assignment(db)
    if db.query(User).filter(User.email == payload.email).first():
        db.rollback()
        raise HTTPException(400, "Email already registered")
    try:
        role = registration_role(
            users_exist=db.query(User.id).limit(1).first() is not None,
            environment=settings.environment,
            configured_code=settings.admin_bootstrap_secret,
            submitted_code=payload.admin_bootstrap_code,
        )
    except AdminBootstrapError as exc:
        db.rollback()
        if exc.code == "admin_bootstrap_not_configured":
            raise HTTPException(503, {"code": exc.code, "message": "Administrator bootstrap is not configured on this server."}) from exc
        raise HTTPException(403, {"code": exc.code, "message": "A valid administrator bootstrap code is required for initial production setup."}) from exc
    user = User(
        email=str(payload.email),
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        language=payload.language,
        timezone=payload.timezone,
        role=role,
    )
    db.add(user)
    try:
        db.commit()
        db.refresh(user)
    except Exception:
        db.rollback()
        raise
    return {"id": str(user.id), "email": user.email}


@router.post("/login", response_model=TokenResponse)
@limiter.limit("10/minute", exempt_when=_is_test_environment)
def login(request: Request, payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    return TokenResponse(access_token=create_access_token(str(user.id), user.role, user.session_version))


@router.post("/password-recovery", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit("5/hour")
def request_password_recovery(
    request: Request,
    payload: PasswordRecoveryRequest,
    db: Session = Depends(get_db),
):
    if not email_provider_configured():
        raise HTTPException(503, {
            "code": "password_recovery_email_unavailable",
            "message": "Password recovery is unavailable because email delivery is not configured.",
        })
    user = db.query(User).filter(User.email == str(payload.email), User.is_active.is_(True)).with_for_update().first()
    if user:
        recent_requests = db.query(PasswordResetToken.id).filter(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.created_at >= datetime.now(timezone.utc) - timedelta(hours=1),
        ).count()
        if recent_requests >= 3:
            return {"message": "Request received. If an active account matches and delivery succeeds, instructions will arrive by email."}
        token, digest = create_recovery_secret()
        reset = PasswordResetToken(
            user_id=user.id,
            token_digest=digest,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=30),
        )
        db.add(reset)
        db.flush()
        audit(db, user.id, "password_recovery_requested", "password_reset_token", reset.id)
        db.commit()
        try:
            send_recovery_email(user.email, token, user.language)
        except Exception as exc:
            # Do not log recipient, message body, URL, or token.
            logger.warning("Password recovery email delivery failed (%s)", type(exc).__name__)
            reset.consumed_at = datetime.now(timezone.utc)
            db.commit()
    return {"message": "Request received. If an active account matches and delivery succeeds, instructions will arrive by email."}


@router.post("/password-recovery/complete")
@limiter.limit("10/hour")
def complete_password_recovery(
    request: Request,
    payload: PasswordRecoveryComplete,
    db: Session = Depends(get_db),
):
    reset = db.query(PasswordResetToken).filter_by(
        token_digest=recovery_token_digest(payload.token),
    ).with_for_update().first()
    now = datetime.now(timezone.utc)
    if not reset or reset.consumed_at is not None:
        raise HTTPException(400, "Recovery token is invalid or expired")
    expires_at = reset.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        reset.consumed_at = now
        db.commit()
        raise HTTPException(400, "Recovery token is invalid or expired")
    user = db.get(User, reset.user_id)
    if not user or not user.is_active:
        raise HTTPException(400, "Recovery token is invalid or expired")
    reset.consumed_at = now
    user.password_hash = hash_password(payload.new_password)
    user.session_version += 1
    db.query(PasswordResetToken).filter(
        PasswordResetToken.user_id == user.id,
        PasswordResetToken.consumed_at.is_(None),
        PasswordResetToken.id != reset.id,
    ).update({PasswordResetToken.consumed_at: now}, synchronize_session=False)
    audit(db, user.id, "password_recovered", "user", user.id)
    db.commit()
    return {"message": "Password updated. Please sign in again on your devices."}


@router.get("/me")
def me(user: User = Depends(get_current_user)):
    return {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "language": user.language,
        "timezone": user.timezone,
    }


@router.post("/logout-all")
def logout_all_sessions(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Revoke every outstanding access token issued before this request."""
    user.session_version += 1
    audit(db, user.id, "all_sessions_revoked", "user", user.id)
    db.commit()
    return {"revoked": "all_sessions", "reauthentication_required": True}


@router.get("/activity")
def own_activity(
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=10000),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    rows = db.query(AuditLog).filter(AuditLog.user_id == user.id).order_by(
        AuditLog.created_at.desc(), AuditLog.id.desc()
    ).offset(offset).limit(limit).all()
    return [{
        "id": str(row.id),
        "action": row.action,
        "entity_type": row.entity_type,
        "entity_id": str(row.entity_id) if row.entity_id else None,
        "created_at": row.created_at,
    } for row in rows]


@router.patch("/users/{user_id}/status")
def update_account_status(
    user_id: str,
    payload: AccountStatusUpdate,
    db: Session = Depends(get_db),
    admin: User = Depends(require_roles("admin")),
):
    try:
        target_id = uuid.UUID(user_id)
    except ValueError:
        raise HTTPException(404, "User not found") from None
    target = db.get(User, target_id)
    if not target:
        raise HTTPException(404, "User not found")
    if target.id == admin.id and not payload.is_active:
        raise HTTPException(409, "Administrators cannot lock their own account")
    if target.is_active != payload.is_active:
        target.is_active = payload.is_active
        if not payload.is_active:
            target.session_version += 1
        audit(db, admin.id, "account_status_changed", "user", target.id, {
            "is_active": payload.is_active,
        })
        db.commit()
    return {"id": str(target.id), "is_active": target.is_active}
