"""Safe SQLite online backup and integrity-checked restore utilities."""

from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from photography_wrapped.db import check_integrity, open_connection


class BackupError(RuntimeError):
    """Raised when SQLite backup or restore fails validation."""


def backup_database(
    db_path: Path,
    backup_dir: Path | None = None,
    *,
    reason: str = "manual",
    keep_last: int = 10,
) -> Path:
    """Create a consistent online backup using SQLite's backup API.

    Never copies a live database file via raw filesystem copy.
    """
    source_path = Path(db_path).expanduser().resolve()
    if not source_path.exists():
        raise BackupError(f"Cannot backup missing database: {source_path}")

    ok, messages = check_integrity(source_path)
    if not ok:
        raise BackupError(f"Source database failed integrity_check before backup: {messages}")

    dest_dir = (Path(backup_dir).expanduser() if backup_dir else source_path.parent / "backups")
    dest_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    safe_reason = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in reason)
    final_path = dest_dir / f"{source_path.stem}_{safe_reason}_{stamp}.db"
    tmp_path = dest_dir / f".{final_path.name}.tmp"

    src_conn = open_connection(source_path, read_only=True)
    dst_conn: sqlite3.Connection | None = None
    try:
        dst_conn = sqlite3.connect(str(tmp_path))
        src_conn.backup(dst_conn)
        dst_conn.commit()
    except Exception as exc:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise BackupError(f"SQLite online backup failed: {exc}") from exc
    finally:
        if dst_conn is not None:
            dst_conn.close()
        src_conn.close()

    ok_backup, backup_msgs = check_integrity(tmp_path)
    if not ok_backup:
        tmp_path.unlink(missing_ok=True)
        raise BackupError(f"Backup failed integrity_check: {backup_msgs}")

    os.replace(tmp_path, final_path)

    if keep_last > 0:
        _prune_old_backups(dest_dir, prefix=f"{source_path.stem}_", keep_last=keep_last)

    return final_path


_BACKUP_STAMP_RE = re.compile(r"_(\d{8}T\d{6}\d*Z)\.db$")


def _backup_sort_key(path: Path) -> tuple[str, int]:
    m = _BACKUP_STAMP_RE.search(path.name)
    stamp = m.group(1) if m else ""
    try:
        mtime_ns = path.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    return (stamp, mtime_ns)


def _prune_old_backups(dest_dir: Path, *, prefix: str, keep_last: int) -> None:
    candidates = sorted(
        (p for p in dest_dir.glob(f"{prefix}*.db") if p.is_file() and not p.is_symlink()),
        key=_backup_sort_key,
        reverse=True,
    )
    for stale in candidates[keep_last:]:
        stale.unlink(missing_ok=True)


def restore_database(
    backup_path: Path,
    target_db_path: Path,
    *,
    safety_backup_dir: Path | None = None,
) -> Path | None:
    """Verify backup integrity and restore it safely into target_db_path.

    Returns the path to the pre-restore safety backup if target_db_path already existed.
    """
    src_backup = Path(backup_path).expanduser().resolve()
    if not src_backup.exists():
        raise BackupError(f"Backup file not found: {src_backup}")

    ok, messages = check_integrity(src_backup)
    if not ok:
        raise BackupError(f"Refusing to restore corrupt backup ({messages}).")

    target = Path(target_db_path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)

    pre_restore_backup: Path | None = None
    if target.exists():
        pre_restore_backup = backup_database(
            target,
            backup_dir=safety_backup_dir or target.parent / "backups",
            reason="pre_restore",
        )

    src_conn = open_connection(src_backup, read_only=True)
    dst_conn: sqlite3.Connection | None = None
    try:
        dst_conn = open_connection(target, read_only=False)
        src_conn.backup(dst_conn)
        dst_conn.commit()
    except Exception as exc:
        raise BackupError(f"SQLite restore failed: {exc}") from exc
    finally:
        if dst_conn is not None:
            dst_conn.close()
        src_conn.close()

    ok_target, target_msgs = check_integrity(target)
    if not ok_target:
        raise BackupError(f"Restored database failed integrity_check: {target_msgs}")

    return pre_restore_backup
