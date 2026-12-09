from pathlib import Path
import subprocess

from sqlalchemy.engine import make_url

from scripts import backup_postgres


def test_backup_keeps_database_password_out_of_process_arguments(monkeypatch, tmp_path):
    password = "test-secret-that-must-stay-out-of-argv"
    monkeypatch.setattr(
        backup_postgres.settings,
        "database_url",
        f"postgresql+psycopg://backup_user:{password}@db.example.test:5432/content_hunter_test?sslmode=require",
    )
    monkeypatch.setattr(backup_postgres.shutil, "which", lambda name: name)
    captured = []

    def fake_run(command, **kwargs):
        captured.append((command, kwargs))
        if command[0] == "pg_dump":
            dump_path = Path(command[command.index("--file") + 1])
            dump_path.write_bytes(b"mock custom-format PostgreSQL dump")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(backup_postgres.subprocess, "run", fake_run)
    result = backup_postgres.create_database_backup(tmp_path)

    assert result.is_file()
    assert result.read_bytes() == b"mock custom-format PostgreSQL dump"
    pg_dump_command, kwargs = captured[0]
    assert password not in " ".join(pg_dump_command)
    assert kwargs["env"]["PGPASSWORD"] == password
    assert kwargs["env"]["PGSSLMODE"] == "require"


def test_backup_targets_do_not_overwrite_existing_files(tmp_path):
    existing = tmp_path / "content-hunter-20261209T000000000000Z.dump"
    existing.write_bytes(b"preserve-me")

    target = backup_postgres._unused_target(tmp_path, existing.name)

    assert target != existing
    assert not target.exists()
    assert existing.read_bytes() == b"preserve-me"


def test_database_backup_urls_are_postgresql():
    url = make_url("postgresql+psycopg://backup_user:password@db.example.test/content_hunter_test")
    assert url.get_backend_name() == "postgresql"
