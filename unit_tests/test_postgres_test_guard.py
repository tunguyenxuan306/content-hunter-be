import pytest

from scripts.test_database_safety import validate_test_database_url


TEST_DATABASE_URL = "postgresql+psycopg://test@127.0.0.1:5432/content_hunter_test"


def test_guard_accepts_dedicated_test_database_when_explicitly_confirmed():
    assert validate_test_database_url(TEST_DATABASE_URL, None, "1") == TEST_DATABASE_URL


@pytest.mark.parametrize(
    "configured_url",
    [
        "postgresql+psycopg://prod@localhost:5432/content_hunter_test",
        "postgresql+psycopg://prod@production.example:5432/content_hunter_test",
    ],
)
def test_guard_rejects_same_database_name_even_when_host_differs(configured_url):
    with pytest.raises(RuntimeError, match="same database name"):
        validate_test_database_url(TEST_DATABASE_URL, configured_url, "1")


def test_guard_rejects_test_database_without_reset_confirmation():
    with pytest.raises(RuntimeError, match="CONTENT_HUNTER_ALLOW_TEST_DB_RESET=1"):
        validate_test_database_url(TEST_DATABASE_URL, None, "")


def test_guard_rejects_non_test_database_name():
    with pytest.raises(RuntimeError, match="ending in '_test'"):
        validate_test_database_url(
            "postgresql+psycopg://test@127.0.0.1:5432/production",
            None,
            "1",
        )


def test_guard_fails_closed_if_configured_database_url_is_unparseable():
    with pytest.raises(RuntimeError, match="target can be checked"):
        validate_test_database_url(TEST_DATABASE_URL, "not-a-postgresql-url", "1")
