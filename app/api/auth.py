from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from ..core.bootstrap import lock_signup_role_assignment
from ..db import get_db
from ..models import User
from ..schemas import LoginRequest, TokenResponse, UserCreate
from ..core.security import create_access_token, hash_password, verify_password
from ..core.auth import get_current_user

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(payload: UserCreate, db: Session = Depends(get_db)):
    # The advisory transaction lock makes the first-user admin decision safe
    # when Render runs multiple API workers or two signups arrive together.
    lock_signup_role_assignment(db)
    if db.query(User).filter(User.email == payload.email).first():
        db.rollback()
        raise HTTPException(400, "Email already registered")
    role = "admin" if db.query(User.id).limit(1).first() is None else "editor"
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
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    return TokenResponse(access_token=create_access_token(str(user.id), user.role))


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
