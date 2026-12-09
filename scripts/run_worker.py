"""Wait for migrated PostgreSQL, then replace this process with Celery."""

from __future__ import annotations

import os
import sys

from scripts.wait_for_migrations import main as wait_for_migrations


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in {"worker", "beat"}:
        raise SystemExit("Usage: python -m scripts.run_worker worker|beat")
    wait_for_migrations()
    mode = sys.argv[1]
    command = [
        sys.executable,
        "-m",
        "celery",
        "-A",
        "app.workers.celery_app.celery_app",
        mode,
        "-l",
        "INFO",
    ]
    if mode == "worker":
        command.append("--concurrency=2")
    os.execv(sys.executable, command)


if __name__ == "__main__":
    main()
