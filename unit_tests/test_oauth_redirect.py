import pytest

from app.services.frontend_redirect import (
    LOCAL_FRONTEND_BASE_URL,
    PRODUCTION_FRONTEND_BASE_URL,
    facebook_settings_redirect_url,
    resolve_frontend_base_url,
)


@pytest.mark.parametrize(
    "configured_url",
    [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://[::1]:3000",
        "",
    ],
)
def test_production_oauth_redirect_never_uses_a_local_frontend(configured_url):
    location = facebook_settings_redirect_url(
        "production",
        configured_url,
        "vi",
        status="connected",
    )

    assert location == (
        "https://content-hunter-fe.vercel.app/vi/settings/facebook?status=connected"
    )
    assert "localhost" not in location


def test_local_development_keeps_local_frontend_redirect():
    location = facebook_settings_redirect_url(
        "development",
        LOCAL_FRONTEND_BASE_URL,
        "vi",
        status="connected",
    )

    assert location == "http://localhost:3000/vi/settings/facebook?status=connected"


def test_production_error_redirect_uses_safe_query_parameters():
    location = facebook_settings_redirect_url(
        "production",
        "http://localhost:3000",
        "vi",
        status="error",
        reason="invalid_oauth_state",
    )

    assert location == (
        f"{PRODUCTION_FRONTEND_BASE_URL}/vi/settings/facebook"
        "?status=error&reason=invalid_oauth_state"
    )


def test_production_keeps_a_configured_https_frontend():
    configured = "https://staging.example.com/"

    assert resolve_frontend_base_url("production", configured) == configured.rstrip("/")
