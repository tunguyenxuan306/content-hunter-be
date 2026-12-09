import pytest

from app.core.bootstrap import AdminBootstrapError, registration_role


def test_first_development_user_remains_admin_without_production_secret():
    assert registration_role(
        users_exist=False,
        environment="development",
        configured_code="",
        submitted_code=None,
    ) == "admin"


def test_first_production_signup_requires_operator_configured_secret():
    with pytest.raises(AdminBootstrapError, match="admin_bootstrap_not_configured"):
        registration_role(
            users_exist=False,
            environment="production",
            configured_code="",
            submitted_code="anything",
        )


def test_first_production_signup_rejects_invalid_secret_and_accepts_matching_secret():
    args = {"users_exist": False, "environment": "production", "configured_code": "one-time-code"}
    with pytest.raises(AdminBootstrapError, match="invalid_admin_bootstrap_code"):
        registration_role(**args, submitted_code="wrong")
    assert registration_role(**args, submitted_code="one-time-code") == "admin"


def test_later_production_registrations_are_editors_without_bootstrap_code():
    assert registration_role(
        users_exist=True,
        environment="production",
        configured_code="",
        submitted_code=None,
    ) == "editor"
