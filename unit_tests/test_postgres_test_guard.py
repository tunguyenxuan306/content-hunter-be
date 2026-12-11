import pytest

from pathlib import Path

from scripts.test_database_safety import resolve_test_database_url, validate_test_database_url


def test_test_database_url_loads_from_backend_env_when_process_value_is_absent(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("DATABASE_URL=postgresql://app/db\nTEST_DATABASE_URL=postgresql://test/db_test\n", encoding="utf-8")
    assert resolve_test_database_url({}, env_file) == "postgresql://test/db_test"


def test_explicit_process_test_database_url_takes_precedence(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("TEST_DATABASE_URL=postgresql://file/db_test\n", encoding="utf-8")
    assert resolve_test_database_url({"TEST_DATABASE_URL": "postgresql://env/env_test"}, env_file) == "postgresql://env/env_test"


def test_explicit_empty_process_test_url_does_not_fall_back_to_dotenv(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("TEST_DATABASE_URL=postgresql://file/db_test\n", encoding="utf-8")
    assert resolve_test_database_url({"TEST_DATABASE_URL": ""}, env_file) == ""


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


def test_guard_rejects_same_nonlocal_host_even_when_database_names_differ():
    with pytest.raises(RuntimeError, match="same non-local PostgreSQL host"):
        validate_test_database_url(
            "postgresql+psycopg://test@production.example:5432/content_hunter_test",
            "postgresql+psycopg://app@production.example:5432/content_hunter",
            "1",
        )


def test_guard_allows_different_database_names_on_a_local_test_server():
    assert validate_test_database_url(
        "postgresql+psycopg://test@localhost:5432/content_hunter_test",
        "postgresql+psycopg://app@localhost:5432/content_hunter",
        "1",
    ).endswith("content_hunter_test")


def test_guard_rejects_test_database_without_reset_confirmation():
    with pytest.raises(RuntimeError, match="CONTENT_HUNTER_ALLOW_TEST_DB_RESET=1"):
        validate_test_database_url(TEST_DATABASE_URL, None, "")


def test_guard_rejects_database_name_other_than_content_hunter_test():
    with pytest.raises(RuntimeError, match="content_hunter_test"):
        validate_test_database_url(
            "postgresql+psycopg://test@127.0.0.1:5432/another_test",
            None,
            "1",
        )


def test_guard_rejects_missing_test_host():
    with pytest.raises(RuntimeError, match="PostgreSQL host"):
        validate_test_database_url("postgresql+psycopg:///content_hunter_test", None, "1")


def test_guard_fails_closed_if_configured_database_url_is_unparseable():
    with pytest.raises(RuntimeError, match="target can be checked"):
        validate_test_database_url(TEST_DATABASE_URL, "not-a-postgresql-url", "1")
