"""Run Alembic only when every database revision is known to this image."""
from __future__ import annotations

import subprocess
import sys
import os
import time
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from app.db import engine

MIGRATION_LOCK_ID = 72618420261213


def unknown_revisions(applied: list[str], scripts: ScriptDirectory) -> list[str]:
    return [revision for revision in applied if scripts.get_revision(revision) is None]


def acquire_migration_lock(connection, *, timeout_seconds: int = 120) -> bool:
    deadline = time.monotonic() + timeout_seconds
    while True:
        acquired = connection.execute(
            text("SELECT pg_try_advisory_lock(:lock_id)"), {"lock_id": MIGRATION_LOCK_ID}
        ).scalar()
        connection.commit()
        if acquired:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(1)


def main() -> None:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    scripts = ScriptDirectory.from_config(config)
    with engine.connect() as connection:
        if not acquire_migration_lock(connection):
            raise SystemExit("Timed out waiting for the PostgreSQL migration lock; services were not started")
        try:
            if inspect(connection).has_table("alembic_version"):
                applied = list(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())
            else:
                applied = []
            unknown = unknown_revisions(applied, scripts)
            if unknown:
                # Fail closed before invoking Alembic. Never attempt to downgrade
                # or overwrite a revision this image cannot interpret.
                raise SystemExit(
                    "Database contains Alembic revision(s) unknown to this image; "
                    "migration was not attempted. Deploy a revision-compatible image."
                )
            if os.getenv("RUN_ALEMBIC_UPGRADE", "true").strip().lower() not in {"1", "true", "yes", "on"}:
                print("Alembic upgrade is gated off; revisions were recognized and schema is unchanged.", flush=True)
                return
            result = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=False)
            if result.returncode:
                raise SystemExit(f"Alembic startup failed with exit code {result.returncode}; services were not started")
        finally:
            try:
                connection.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": MIGRATION_LOCK_ID})
                connection.commit()
            except Exception:
                # Closing the DB session below releases its session-level lock.
                pass


if __name__ == "__main__":
    main()
