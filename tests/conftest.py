import os
from pathlib import Path
from dotenv import dotenv_values
from scripts.test_database_safety import resolve_test_database_url, validate_test_database_url

backend_env = Path(__file__).resolve().parents[1] / ".env"
test_database_url = resolve_test_database_url(os.environ, backend_env)
reset_confirmation = os.environ.get("CONTENT_HUNTER_ALLOW_TEST_DB_RESET", "")
configured_app_database_url = os.environ.get("DATABASE_URL")
if not configured_app_database_url:
    configured_app_database_url = dotenv_values(backend_env).get("DATABASE_URL")
test_database_url = validate_test_database_url(
    test_database_url,
    configured_app_database_url,
    reset_confirmation,
)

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
