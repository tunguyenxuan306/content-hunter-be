"""Create a safe SQLite and media backup without reading or copying secrets."""

from __future__ import annotations

import argparse
import hashlib
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = Path(__file__).resolve().parents[1]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description="Back up the local Content Hunter database and media.")
    parser.add_argument("--output", type=Path, default=REPO_ROOT / "backups")
    parser.add_argument("--database", type=Path, default=BACKEND_ROOT / "content_hunter.db")
    parser.add_argument("--media", type=Path, default=BACKEND_ROOT / "private_media")
    args = parser.parse_args()

    source_db = args.database.resolve()
    if not source_db.is_file():
        raise SystemExit("Local SQLite database file was not found.")

    media_root = args.media.resolve()
    if not media_root.is_dir():
        raise SystemExit("Local media storage directory was not found.")

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    db_target = output / f"content-hunter-{stamp}.sqlite3"
    media_target = output / f"content-hunter-media-{stamp}.zip"
    db_temp = db_target.with_suffix(".sqlite3.tmp")
    media_temp = media_target.with_suffix(".zip.tmp")

    try:
        with sqlite3.connect(source_db) as source, sqlite3.connect(db_temp) as destination:
            source.backup(destination)
            check = destination.execute("PRAGMA integrity_check").fetchone()
            if not check or check[0] != "ok":
                raise RuntimeError("SQLite backup integrity check failed.")
        db_temp.replace(db_target)

        with zipfile.ZipFile(media_temp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            files = sorted(path for path in media_root.rglob("*") if path.is_file())
            for path in files:
                archive.write(path, path.relative_to(media_root))
        with zipfile.ZipFile(media_temp) as archive:
            if archive.testzip():
                raise RuntimeError("Media archive integrity check failed.")
        media_temp.replace(media_target)
    except Exception:
        db_temp.unlink(missing_ok=True)
        media_temp.unlink(missing_ok=True)
        raise

    print(f"Database backup: {db_target} ({db_target.stat().st_size} bytes, SHA-256 {sha256(db_target)})")
    print(f"Media backup: {media_target} ({media_target.stat().st_size} bytes, SHA-256 {sha256(media_target)})")
    print("Store these backups securely. They do not contain .env or application secrets.")


if __name__ == "__main__":
    main()
