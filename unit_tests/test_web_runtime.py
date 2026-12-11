from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from scripts import run_web_stack, run_beat_with_lock
from app.workers import celery_app as worker_runtime
from scripts import runtime_lock, safe_migrate, run_worker_with_lock


def test_supervisor_migration_failure_starts_no_children():
    with patch.object(run_web_stack.subprocess, "run", return_value=SimpleNamespace(returncode=2)), \
         patch.object(run_web_stack, "spawn") as spawn:
        with pytest.raises(SystemExit, match="Safe migration gate failed"):
            run_web_stack.main()
    spawn.assert_not_called()


def test_worker_and_beat_wrappers_get_process_groups_for_orphan_cleanup():
    child = Mock()
    with patch.object(run_web_stack.subprocess, "Popen", return_value=child) as popen:
        run_web_stack.spawn("worker", ["python", "worker-wrapper"])
    kwargs = popen.call_args.kwargs
    if run_web_stack.os.name != "nt":
        assert kwargs["start_new_session"] is True
    assert kwargs["env"] is not None


def test_orphaned_wrapper_process_group_is_killed_before_restart(monkeypatch):
    if run_web_stack.os.name == "nt":
        pytest.skip("Render process-group cleanup uses POSIX process groups")
    child = SimpleNamespace(pid=12345)
    killpg = Mock()
    monkeypatch.setattr(run_web_stack.os, "killpg", killpg)
    run_web_stack.kill_process_group(child)
    killpg.assert_called_once_with(12345, run_web_stack.signal.SIGKILL)


def test_supervisor_stops_all_processes_when_web_exits():
    class Child:
        def __init__(self, role): self.role, self.returncode = role, None
        def poll(self):
            if self.role == "web": self.returncode = 1
            return self.returncode
        def terminate(self): self.returncode = -15
        def wait(self, timeout=None): return self.returncode
        def kill(self): self.returncode = -9
    children = {}
    def fake_spawn(role, _command):
        children[role] = Child(role); return children[role]
    with patch.object(run_web_stack.subprocess, "run", return_value=SimpleNamespace(returncode=0)), \
         patch.object(run_web_stack, "spawn", side_effect=fake_spawn), \
         patch.object(run_web_stack.signal, "signal"), \
         pytest.raises(SystemExit, match="Uvicorn exited"):
        run_web_stack.main()
    assert all(child.returncode is not None for child in children.values())


def test_only_one_beat_lock_contender_can_acquire_session_lock():
    first, second = Mock(), Mock()
    first.execute.return_value.scalar.return_value = True
    second.execute.return_value.scalar.return_value = False
    assert run_beat_with_lock.try_acquire_lock(first)
    assert not run_beat_with_lock.try_acquire_lock(second)
    first.commit.assert_called_once(); second.commit.assert_called_once()


def test_only_one_worker_lock_contender_can_acquire_session_lock():
    first, second = Mock(), Mock()
    first.execute.return_value.scalar.return_value = True
    second.execute.return_value.scalar.return_value = False
    assert run_worker_with_lock.try_acquire_lock(first)
    assert not run_worker_with_lock.try_acquire_lock(second)


def test_runtime_lock_uses_same_session_and_stops_child_when_ownership_is_lost():
    connection = Mock()
    connection.execute.return_value.scalar.side_effect = [True, False]
    assert runtime_lock.try_acquire_lock(connection, run_worker_with_lock.LOCK_ID)
    child = Mock()
    child.poll.side_effect = [None, None, -15]
    runtime_lock.monitor_locked_process(
        connection, run_worker_with_lock.LOCK_ID, "worker", "instance", child,
    )
    assert all(call.args[0] is not None for call in connection.execute.call_args_list)
    assert connection.execute.call_count == 2
    child.kill.assert_called_once()


def test_runtime_lock_connection_and_statement_timeouts_are_bounded():
    assert runtime_lock.CONNECT_ARGS["connect_timeout"] == 5
    assert runtime_lock.CONNECT_ARGS["options"] == "-c statement_timeout=1500"
    assert runtime_lock.CONNECT_ARGS["keepalives"] == 1


def test_worker_database_connection_failure_stops_scheduler_child():
    child = Mock()
    child.poll.side_effect = [None, None, -15]
    connection = Mock()
    connection.execute.side_effect = ConnectionError("connection lost")
    run_beat_with_lock.STOP = False
    run_beat_with_lock.monitor_beat(connection, "test", child)
    child.kill.assert_called_once()


def test_worker_reenqueues_persisted_scan_job_without_relying_on_redis_history(monkeypatch):
    job = SimpleNamespace(id="persisted-job", last_enqueued_at=None)
    class Query:
        def __init__(self, rows): self.rows = rows
        def filter(self, *_): return self
        def order_by(self, *_): return self
        def limit(self, *_): return self
        def all(self): return self.rows
    class DB:
        def __init__(self): self.queries = 0
        def query(self, *_):
            self.queries += 1
            return Query([] if self.queries % 2 else [job])
        def commit(self): pass
        def close(self): pass
        def execute(self, *_): return SimpleNamespace(scalars=lambda: [])
    db = DB(); stop_calls = 0; dispatched = []; delay_calls = 0
    class StopAfterOnePass:
        def wait(self, _):
            nonlocal stop_calls
            stop_calls += 1
            return stop_calls > 1
    class Task:
        @staticmethod
        def delay(job_id):
            nonlocal delay_calls
            delay_calls += 1
            if delay_calls == 1: raise ConnectionError("Redis unavailable")
            dispatched.append(job_id)
    monkeypatch.setattr(worker_runtime, "SessionLocal", lambda: db)
    monkeypatch.setattr(worker_runtime, "heartbeat", lambda *_: None)
    monkeypatch.setattr(worker_runtime, "_runtime_stop", StopAfterOnePass())
    # The runtime imports the task module function; replace it at the source module boundary.
    from app.workers import tasks
    monkeypatch.setattr(tasks, "scan_source_job", Task())
    worker_runtime._worker_runtime("worker-test")
    stop_calls = 0; db.queries = 0
    worker_runtime._runtime_stop = StopAfterOnePass()
    worker_runtime._worker_runtime("worker-test")
    assert dispatched == ["persisted-job"]
    assert job.last_enqueued_at is not None


def test_legacy_running_without_lease_is_quarantined_not_enqueued():
    from datetime import datetime, timezone
    db = Mock()
    db.execute.return_value.scalars.return_value = ["legacy-scan-id"]
    ids = worker_runtime.mark_lease_less_legacy_jobs_for_review(
        db, cutoff=datetime.now(timezone.utc),
    )
    assert ids == ["legacy-scan-id"]
    statement = db.execute.call_args.args[0]
    values = statement._values
    assert "NEEDS_REVIEW" in repr(values)
    assert "lease_expires_at" in str(statement)


def test_old_unknown_alembic_revision_is_rejected_by_safe_migrator():
    scripts = Mock()
    scripts.get_revision.return_value = None
    assert safe_migrate.unknown_revisions(["revision_from_newer_image"], scripts) == ["revision_from_newer_image"]
    scripts.get_revision.assert_called_once_with("revision_from_newer_image")


def test_migration_lock_waits_for_another_safe_migrator(monkeypatch):
    connection = Mock()
    connection.execute.return_value.scalar.side_effect = [False, True]
    monkeypatch.setattr(safe_migrate.time, "sleep", lambda _: None)
    assert safe_migrate.acquire_migration_lock(connection, timeout_seconds=2)
    assert connection.execute.call_count == 2


def test_runtime_migration_downgrade_is_forward_only():
    import ast
    from pathlib import Path
    migration = Path(__file__).resolve().parents[1] / "migrations/versions/20261211_background_runtime.py"
    tree = ast.parse(migration.read_text(encoding="utf-8"))
    downgrade = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "downgrade")
    calls = [node for node in ast.walk(downgrade) if isinstance(node, ast.Call)]
    assert len(calls) == 1
    assert isinstance(calls[0].func, ast.Name) and calls[0].func.id == "RuntimeError"
