"""Bounded PostgreSQL session-lock helpers shared by Worker and Beat wrappers."""
from __future__ import annotations

import logging
import subprocess
import time

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.config import settings
from app.services.background_runtime import heartbeat

logger = logging.getLogger(__name__)
CONNECT_ARGS = {
    "connect_timeout": 5,
    "keepalives": 1,
    "keepalives_idle": 3,
    "keepalives_interval": 1,
    "keepalives_count": 3,
    "options": "-c statement_timeout=1500",
}


def runtime_engine():
    database_url = make_url(settings.database_url)
    if database_url.host and "-pooler" in database_url.host.lower():
        raise RuntimeError(
            "Worker/Beat session advisory locks require a direct PostgreSQL connection; "
            "a transaction-pooled Neon endpoint cannot guarantee lock ownership."
        )
    return create_engine(database_url, pool_pre_ping=True, connect_args=CONNECT_ARGS)


def try_acquire_lock(connection, lock_id: int) -> bool:
    acquired = connection.execute(
        text("SELECT pg_try_advisory_lock(:lock_id)"), {"lock_id": lock_id}
    ).scalar()
    connection.commit()
    return bool(acquired)


def lock_is_held(connection, lock_id: int) -> bool:
    high = (lock_id >> 32) & 0xFFFFFFFF
    low = lock_id & 0xFFFFFFFF
    held = connection.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM pg_locks
            WHERE locktype = 'advisory'
              AND pid = pg_backend_pid()
              AND classid::bigint = :high
              AND objid::bigint = :low
              AND objsubid = 1
              AND mode = 'ExclusiveLock'
              AND granted
        )
    """), {"high": high, "low": low}).scalar()
    connection.commit()
    return bool(held)


def monitor_locked_process(connection, lock_id: int, role: str, instance_id: str, process, *, poll_seconds: float = 1.0, should_stop=lambda: False) -> str:
    """Stop child on any lock-check failure; heartbeat on the lock-owning session."""
    next_heartbeat = 0.0
    lock_lost = False
    while process.poll() is None and not should_stop():
        try:
            if not lock_is_held(connection, lock_id):
                raise ConnectionError("session advisory lock is no longer held")
            if role == "beat" and time.monotonic() >= next_heartbeat:
                heartbeat(role, instance_id, connection=connection)
                next_heartbeat = time.monotonic() + 15
        except Exception as exc:
            logger.error("%s lock could not be confirmed (%s); stopping child", role, type(exc).__name__)
            # Do not allow an unowned Worker to admit a publish request or an
            # unowned Beat to emit more scheduled tasks during warm shutdown.
            process.kill()
            lock_lost = True
            break
        time.sleep(poll_seconds)
    if process.poll() is None and not lock_lost:
        process.terminate()
    if process.poll() is None:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    return "lock_lost" if lock_lost else "child_exited"
