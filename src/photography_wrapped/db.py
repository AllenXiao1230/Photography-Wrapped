"""Safe SQLite connection management and common DB helpers."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator
from urllib.parse import quote

from photography_wrapped.models import SourceConfig

DEFAULT_BUSY_TIMEOUT_MS = 30_000


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format with Z suffix."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def open_connection(
    db_path: Path,
    *,
    read_only: bool = False,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    isolation_level: str | None = "",
) -> sqlite3.Connection:
    """Open a SQLite connection configured with strict safety PRAGMAs."""
    resolved = Path(db_path).expanduser()
    if read_only:
        if not resolved.exists():
            raise FileNotFoundError(f"Database file does not exist: {resolved}")
        encoded = quote(str(resolved.resolve()), safe="/:")
        uri = f"file:{encoded}?mode=ro"
        conn = sqlite3.connect(
            uri,
            uri=True,
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=isolation_level,
        )
    else:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(resolved),
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=isolation_level,
        )

    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)};")
    if not read_only:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = FULL;")
    return conn


@contextmanager
def connect_db(
    db_path: Path,
    *,
    read_only: bool = False,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    isolation_level: str | None = "",
) -> Iterator[sqlite3.Connection]:
    """Context manager yielding a safely configured SQLite connection."""
    conn = open_connection(
        db_path,
        read_only=read_only,
        busy_timeout_ms=busy_timeout_ms,
        isolation_level=isolation_level,
    )
    try:
        yield conn
    finally:
        conn.close()


def check_integrity(db_path: Path) -> tuple[bool, list[str]]:
    """Run SQLite PRAGMA integrity_check in read-only mode."""
    with connect_db(db_path, read_only=True) as conn:
        rows = conn.execute("PRAGMA integrity_check;").fetchall()
    messages = [str(row[0]) for row in rows]
    is_ok = messages == ["ok"]
    return is_ok, messages


def upsert_source(conn: sqlite3.Connection, source: SourceConfig, *, now: str | None = None) -> None:
    """Insert or update a configured source in the sources table."""
    ts = now or utc_now_iso()
    conn.execute(
        """
        INSERT INTO sources (
            id, name, source_type, configured_path, volume_uuid,
            enabled, read_only, include_hidden, follow_symlinks,
            created_at, updated_at
        )
        VALUES (?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            name = excluded.name,
            source_type = excluded.source_type,
            configured_path = excluded.configured_path,
            enabled = excluded.enabled,
            read_only = excluded.read_only,
            include_hidden = excluded.include_hidden,
            follow_symlinks = excluded.follow_symlinks,
            updated_at = excluded.updated_at
        """,
        (
            source.id,
            source.name,
            source.source_type,
            source.configured_path,
            1 if source.enabled else 0,
            1 if source.read_only else 0,
            1 if source.include_hidden else 0,
            1 if source.follow_symlinks else 0,
            ts,
            ts,
        ),
    )


def table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    """Return True if a table exists in the connected SQLite database."""
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?;",
        (table_name,),
    ).fetchone()
    return row is not None
