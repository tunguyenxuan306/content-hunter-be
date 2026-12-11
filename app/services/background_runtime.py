"""PostgreSQL-backed liveness reporting for the combined web runtime."""
from datetime import datetime, timezone
from sqlalchemy import text
from ..db import engine

def heartbeat(role: str, instance_id: str, state: str = "online", *, connection=None) -> None:
    statement = text("""
            INSERT INTO background_process_heartbeats(role, instance_id, state, started_at, last_seen_at)
            VALUES (:role, :instance_id, :state, now(), now())
            ON CONFLICT (role) DO UPDATE SET instance_id=EXCLUDED.instance_id,
              state=EXCLUDED.state,
              started_at=CASE WHEN background_process_heartbeats.instance_id <> EXCLUDED.instance_id
                              THEN now() ELSE background_process_heartbeats.started_at END,
              last_seen_at=now()
        """)
    params = {"role": role, "instance_id": instance_id, "state": state}
    if connection is not None:
        connection.execute(statement, params)
        connection.commit()
        return
    with engine.begin() as conn:
        conn.execute(statement, params)

def heartbeat_snapshot(conn, stale_seconds: int = 45, offline_seconds: int = 120) -> dict:
    rows = conn.execute(text("SELECT role, instance_id, state, last_seen_at FROM background_process_heartbeats")).mappings()
    now = datetime.now(timezone.utc)
    result = {}
    for row in rows:
        age = max(0, (now - row["last_seen_at"].replace(tzinfo=timezone.utc)).total_seconds())
        status = "offline" if age > offline_seconds or row["state"] != "online" else "stale" if age > stale_seconds else "online"
        result[row["role"]] = {"status": status, "last_seen_at": row["last_seen_at"], "instance_id": row["instance_id"]}
    return {role: result.get(role, {"status": "offline", "last_seen_at": None}) for role in ("worker", "beat")}
