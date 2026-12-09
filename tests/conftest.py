import os
from pathlib import Path
from dotenv import dotenv_values
from sqlalchemy.engine import make_url

test_database_url = os.environ.get("TEST_DATABASE_URL", "").strip()
reset_confirmation = os.environ.get("CONTENT_HUNTER_ALLOW_TEST_DB_RESET", "")
configured_app_database_url = os.environ.get("DATABASE_URL")
if not configured_app_database_url:
    configured_app_database_url = dotenv_values(Path(__file__).resolve().parents[1] / ".env").get("DATABASE_URL")
if not test_database_url:
    raise RuntimeError(
        "Set TEST_DATABASE_URL to a dedicated PostgreSQL test database ending in '_test'."
    )
try:
    parsed_test_database_url = make_url(test_database_url)
except Exception:
    raise RuntimeError("TEST_DATABASE_URL must be a valid PostgreSQL URL ending in '_test'.") from None
if (
    parsed_test_database_url.get_backend_name() != "postgresql"
    or not parsed_test_database_url.database
    or not parsed_test_database_url.database.lower().endswith("_test")
):
    raise RuntimeError("Tests only run against a dedicated PostgreSQL database ending in '_test'.")
if reset_confirmation != "1":
    raise RuntimeError(
        "Set CONTENT_HUNTER_ALLOW_TEST_DB_RESET=1 to confirm that TEST_DATABASE_URL is disposable."
    )
if configured_app_database_url:
    try:
        configured_app_database = make_url(configured_app_database_url)
    except Exception:
        configured_app_database = None
    if configured_app_database and (
        configured_app_database.host,
        configured_app_database.port,
        configured_app_database.database,
    ) == (
        parsed_test_database_url.host,
        parsed_test_database_url.port,
        parsed_test_database_url.database,
    ):
        raise RuntimeError("TEST_DATABASE_URL matches DATABASE_URL; tests will not reset the configured application database.")

os.environ["DATABASE_URL"] = test_database_url
os.environ["ENVIRONMENT"] = "test"
os.environ["MEDIA_STORAGE_PATH"] = "./phase2_test_media"
os.environ["JWT_SECRET"] = "test-only-signing-secret"

import app.models  # noqa: F401,E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from app.db import engine  # noqa: E402
from sqlalchemy import text  # noqa: E402

with engine.begin() as connection:
    connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
    connection.execute(text("CREATE SCHEMA public"))
alembic_config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
command.upgrade(alembic_config, "head")
