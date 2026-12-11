"""Run Celery Beat only while holding its PostgreSQL session advisory lock."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
import uuid

from scripts.runtime_lock import monitor_locked_process, runtime_engine, try_acquire_lock as _try_acquire_lock

LOCK_ID = 72618420261211
STOP = False


def try_acquire_lock(connection) -> bool:
    return _try_acquire_lock(connection, LOCK_ID)


def stop(_sig, _frame):
    global STOP
    STOP = True


def monitor_beat(connection, instance: str, process) -> None:
    monitor_locked_process(connection, LOCK_ID, "beat", instance, process, poll_seconds=1, should_stop=lambda: STOP)


def main():
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    engine = runtime_engine()
    while not STOP:
        proc = None
        try:
            with engine.connect() as connection:
                if not try_acquire_lock(connection):
                    time.sleep(2)
                    continue
                instance = os.getenv("RENDER_INSTANCE_ID", str(uuid.uuid4()))
                proc = subprocess.Popen([
                    sys.executable, "-m", "celery", "-A",
                    "app.workers.celery_app.celery_app", "beat", "-l", "INFO",
                ], env={**os.environ, "CONTENT_HUNTER_PROCESS_INSTANCE_ID": instance})
                monitor_beat(connection, instance, proc)
                if not STOP:
                    raise SystemExit(f"Celery Beat exited with status {proc.returncode}")
        except SystemExit:
            raise
        except Exception as exc:
            print(f"Beat lock/connection unavailable ({type(exc).__name__}); scheduler stopped and will retry.", flush=True)
            time.sleep(2)
        finally:
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    engine.dispose()


if __name__ == "__main__":
    main()
