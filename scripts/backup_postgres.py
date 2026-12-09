"""Create a PostgreSQL custom-format dump and a separate media archive."""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.engine import URL, make_url

from app.core.config import settings

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _unused_target(output: Path, name: str) -> Path:
    target = output / name
    if not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    counter = 1
    while True:
        candidate = output / f"{stem}-{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def _connection_environment(url: URL) -> dict[str, str]:
    """Pass database credentials through libpq environment, never process args."""
    env = os.environ.copy()
    for key in tuple(env):
        if key.startswith("PG"):
            env.pop(key, None)
    if url.host:
        env["PGHOST"] = url.host
    if url.port:
        env["PGPORT"] = str(url.port)
    if url.username:
        env["PGUSER"] = url.username
    if url.database:
        env["PGDATABASE"] = url.database
    if url.password is not None:
        env["PGPASSWORD"] = url.password
    libpq_env = {
        "sslmode": "PGSSLMODE",
        "sslrootcert": "PGSSLROOTCERT",
        "sslcert": "PGSSLCERT",
        "sslkey": "PGSSLKEY",
        "connect_timeout": "PGCONNECT_TIMEOUT",
        "application_name": "PGAPPNAME",
    }
    for query_key, env_key in libpq_env.items():
        value = url.query.get(query_key)
        if isinstance(value, str):
            env[env_key] = value
    return env


def _verify_dump(dump_path: Path) -> None:
    pg_restore = shutil.which("pg_restore")
    if not pg_restore:
        raise SystemExit("pg_restore was not found; install PostgreSQL client tools to verify the dump archive.")
    result = subprocess.run(
        [pg_restore, "--list", str(dump_path)],
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError("PostgreSQL backup verification failed (pg_restore rejected the dump).")


def create_database_backup(output: Path) -> Path:
    pg_dump = shutil.which("pg_dump")
    if not pg_dump:
        raise SystemExit("pg_dump was not found; install PostgreSQL client tools before creating a database backup.")
    database_url = make_url(settings.database_url)
    if database_url.get_backend_name() != "postgresql":
        raise SystemExit("DATABASE_URL must point to PostgreSQL; no database backup was created.")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = _unused_target(output, f"content-hunter-{stamp}.dump")
    descriptor, temp_name = tempfile.mkstemp(prefix=".content-hunter-", suffix=".dump.tmp", dir=output)
    os.close(descriptor)
    temp = Path(temp_name)
    try:
        os.chmod(temp, 0o600)
        result = subprocess.run(
            [
                pg_dump,
                "--format=custom",
                "--no-owner",
                "--no-privileges",
                "--file",
                str(temp),
            ],
            env=_connection_environment(database_url),
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        if result.returncode != 0 or not temp.is_file() or temp.stat().st_size == 0:
            raise RuntimeError(f"pg_dump failed with exit code {result.returncode}; stderr was suppressed to protect credentials.")
        _verify_dump(temp)

        # O_EXCL ensures that a same-name backup is never silently overwritten.
        descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as destination, temp.open("rb") as source:
                shutil.copyfileobj(source, destination)
                destination.flush()
                os.fsync(destination.fileno())
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return target
    finally:
        temp.unlink(missing_ok=True)


def create_media_backup(media_root: Path, output: Path, stamp: str) -> Path:
    target = _unused_target(output, f"content-hunter-media-{stamp}.zip")
    descriptor, temp_name = tempfile.mkstemp(prefix=".content-hunter-media-", suffix=".zip.tmp", dir=output)
    os.close(descriptor)
    temp = Path(temp_name)
    try:
        with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(item for item in media_root.rglob("*") if item.is_file()):
                archive.write(path, path.relative_to(media_root))
        with zipfile.ZipFile(temp) as archive:
            if archive.testzip():
                raise RuntimeError("Media archive integrity check failed.")
        os.chmod(temp, 0o600)
        descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(descriptor, "wb") as destination, temp.open("rb") as source:
                shutil.copyfileobj(source, destination)
                destination.flush()
                os.fsync(destination.fileno())
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return target
    finally:
        temp.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up the configured PostgreSQL database and media.")
    parser.add_argument("--output", type=Path, default=REPO_ROOT / "backups")
    parser.add_argument("--media", type=Path, default=BACKEND_ROOT / "private_media")
    args = parser.parse_args()

    media_root = args.media.resolve()
    if not media_root.is_dir():
        raise SystemExit("Media storage directory was not found.")

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    database_backup = create_database_backup(output)
    media_backup = create_media_backup(media_root, output, stamp)

    print(f"PostgreSQL backup: {database_backup} ({database_backup.stat().st_size} bytes, SHA-256 {sha256(database_backup)})")
    print(f"Media backup: {media_backup} ({media_backup.stat().st_size} bytes, SHA-256 {sha256(media_backup)})")
    print("Store these archives securely. They do not contain .env or application secrets.")


if __name__ == "__main__":
    main()
