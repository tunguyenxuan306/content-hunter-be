"""Fail-closed validation for the PostgreSQL database the test fixture resets."""

from sqlalchemy.engine import make_url


def validate_test_database_url(
    test_database_url: str,
    configured_app_database_url: str | None,
    reset_confirmation: str,
) -> str:
    candidate = (test_database_url or "").strip()
    if not candidate:
        raise RuntimeError(
            "Set TEST_DATABASE_URL to a dedicated PostgreSQL test database ending in '_test'."
        )
    try:
        test_database = make_url(candidate)
    except Exception:
        raise RuntimeError("TEST_DATABASE_URL must be a valid PostgreSQL URL ending in '_test'.") from None
    if (
        test_database.get_backend_name() != "postgresql"
        or not test_database.database
        or not test_database.database.lower().endswith("_test")
    ):
        raise RuntimeError("Tests only run against a dedicated PostgreSQL database ending in '_test'.")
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
    return candidate
