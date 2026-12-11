"""Fail-closed validation for the PostgreSQL database the test fixture resets."""

from sqlalchemy.engine import make_url
from pathlib import Path
from dotenv import dotenv_values


def resolve_test_database_url(process_environment: dict[str, str], env_file: Path) -> str:
    """Read only TEST_DATABASE_URL; never substitute the application URL."""
    if "TEST_DATABASE_URL" in process_environment:
        return process_environment["TEST_DATABASE_URL"].strip()
    return (dotenv_values(env_file).get("TEST_DATABASE_URL") or "").strip()


def validate_test_database_url(
    test_database_url: str,
    configured_app_database_url: str | None,
    reset_confirmation: str,
) -> str:
    candidate = (test_database_url or "").strip()
    if not candidate:
        raise RuntimeError(
            "Set TEST_DATABASE_URL to the dedicated PostgreSQL database named content_hunter_test."
        )
    try:
        test_database = make_url(candidate)
    except Exception:
        raise RuntimeError("TEST_DATABASE_URL must be a valid PostgreSQL URL for content_hunter_test.") from None
    if (
        test_database.get_backend_name() != "postgresql"
        or not test_database.database
        or test_database.database.lower() != "content_hunter_test"
        or not test_database.host
    ):
        raise RuntimeError("Tests only run against a PostgreSQL host and database named content_hunter_test.")
    if reset_confirmation != "1":
        raise RuntimeError(
            "Set CONTENT_HUNTER_ALLOW_TEST_DB_RESET=1 to confirm that TEST_DATABASE_URL is disposable."
        )

    if configured_app_database_url:
        try:
            app_database = make_url(configured_app_database_url)
        except Exception:
            raise RuntimeError(
                "DATABASE_URL is invalid; refusing to reset a test database until its target can be checked."
            ) from None
        # Database names are compared even if host aliases differ (for example,
        # localhost versus 127.0.0.1). A conservative false positive is safer
        # than resetting a production database through an alternate hostname.
        if app_database.database and app_database.database.lower() == test_database.database.lower():
            raise RuntimeError(
                "TEST_DATABASE_URL uses the same database name as DATABASE_URL; refusing to reset it."
            )
        test_host = (test_database.host or "").rstrip(".").lower()
        app_host = (app_database.host or "").rstrip(".").lower()
        loopback_hosts = {"localhost", "127.0.0.1", "::1"}
        if test_host and test_host == app_host and test_host not in loopback_hosts:
            raise RuntimeError(
                "TEST_DATABASE_URL points to the same non-local PostgreSQL host as DATABASE_URL; refusing to reset it."
            )
    return candidate
