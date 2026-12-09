"""Block a Render worker or Beat process until the API has migrated PostgreSQL."""

from __future__ import annotations

import time
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db import engine


def main() -> None:
    config_path = Path(__file__).resolve().parents[1] / "alembic.ini"
    expected_revision = ScriptDirectory.from_config(Config(str(config_path))).get_current_head()
    deadline = time.monotonic() + 300
    while time.monotonic() < deadline:
        try:
            with engine.connect() as connection:
                revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()
            if revision == expected_revision:
                print("PostgreSQL schema is at the current Alembic head.")
                return
        except SQLAlchemyError:
            pass
        time.sleep(2)
    raise SystemExit("PostgreSQL did not reach the current Alembic head; worker startup stopped.")


if __name__ == "__main__":
    main()
