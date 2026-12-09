from jose import jwt
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from types import SimpleNamespace

from app.core.auth import get_current_user
from app.core.config import settings
from app.core.security import create_access_token


def test_access_token_contains_session_version_and_defaults_to_zero():
    token = create_access_token("00000000-0000-0000-0000-000000000001", "editor")
    claims = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    assert claims["ver"] == 0


def test_access_token_uses_current_user_session_version():
    token = create_access_token("00000000-0000-0000-0000-000000000001", "editor", 4)
    claims = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    assert claims["ver"] == 4


class FakeUserStore:
    def __init__(self, user):
        self.user = user

    def get(self, model, user_id):
        return self.user


def test_revoked_session_version_is_rejected():
    user = SimpleNamespace(is_active=True, session_version=5)
    token = create_access_token("00000000-0000-0000-0000-000000000001", "editor", 4)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

    try:
        get_current_user(credentials=credentials, db=FakeUserStore(user))
    except HTTPException as exc:
        assert exc.status_code == 401
    else:
        raise AssertionError("A revoked access token was accepted")


def test_inactive_account_rejects_existing_session():
    user = SimpleNamespace(is_active=False, session_version=0)
    token = create_access_token("00000000-0000-0000-0000-000000000001", "editor", 0)
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

    try:
        get_current_user(credentials=credentials, db=FakeUserStore(user))
    except HTTPException as exc:
        assert exc.status_code == 401
    else:
        raise AssertionError("An inactive account's access token was accepted")
