"""Versioned, transactional SQLite schema migration engine."""

from __future__ import annotations

import hashlib
import re
import sqlite3
import sys
from pathlib import Path

from photography_wrapped.backup import backup_database
from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.models import MigrationRecord

MIGRATION_FILENAME_RE = re.compile(r"^(\d{4})_([a-zA-Z0-9_]+)\.sql$")


class MigrationError(RuntimeError):
    """Raised when schema migration validation or execution fails."""


def default_migrations_dir() -> Path:
    """Locate database/migrations directory in source checkout or PyInstaller bundle."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "database" / "migrations"
        if bundled.is_dir():
            return bundled
    # src/photography_wrapped/migrations.py -> repo_root/database/migrations
    repo_root = Path(__file__).resolve().parents[2]
    candidate = repo_root / "database" / "migrations"
    if candidate.is_dir():
        return candidate
    cwd_candidate = Path.cwd() / "database" / "migrations"
    if cwd_candidate.is_dir():
        return cwd_candidate
    raise MigrationError("Could not locate database/migrations directory.")


def discover_migrations(migrations_dir: Path | None = None) -> list[MigrationRecord]:
    """Discover and sort SQL migration files by integer version."""
    root = migrations_dir or default_migrations_dir()
    if not root.is_dir():
        raise MigrationError(f"Migrations directory does not exist: {root}")

    records: list[MigrationRecord] = []
    seen_versions: set[int] = set()
    for path in sorted(root.iterdir(), key=lambda p: p.name):
        if not path.is_file() or path.suffix.lower() != ".sql":
            continue
        match = MIGRATION_FILENAME_RE.match(path.name)
        if not match:
            raise MigrationError(
                f"Invalid migration filename {path.name!r}; expected NNNN_description.sql"
            )
        version = int(match.group(1))
        if version in seen_versions:
            raise MigrationError(f"Duplicate migration version {version}")
        seen_versions.add(version)
        sql_bytes = path.read_bytes()
        checksum = hashlib.sha256(sql_bytes).hexdigest()
        records.append(
            MigrationRecord(
                version=version,
                name=path.stem,
                checksum=checksum,
                path=path,
            )
        )
    return sorted(records, key=lambda r: r.version)


def _split_sql_statements(sql_text: str) -> list[str]:
    """Split SQL text into executable statements using sqlite3.complete_statement."""
    statements: list[str] = []
    buffer: list[str] = []
    for line in sql_text.splitlines():
        stripped = line.strip()
        if not buffer and (not stripped or stripped.startswith("--")):
            continue
        buffer.append(line)
        candidate = "\n".join(buffer)
        if sqlite3.complete_statement(candidate):
            cleaned = candidate.strip()
            if cleaned and not all(
                ln.strip() == "" or ln.strip().startswith("--")
                for ln in cleaned.splitlines()
            ):
                statements.append(cleaned)
            buffer.clear()
    leftover = "\n".join(buffer).strip()
    if leftover and not all(
        ln.strip() == "" or ln.strip().startswith("--") for ln in leftover.splitlines()
    ):
        statements.append(leftover)
    return statements


def get_schema_version(db_path: Path) -> int:
    """Return the highest applied migration version, or 0 if uninitialized."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return 0
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "schema_migrations"):
            return 0
        row = conn.execute("SELECT COALESCE(MAX(version), 0) AS ver FROM schema_migrations;").fetchone()
        return int(row["ver"]) if row else 0


def apply_migrations(
    db_path: Path,
    *,
    migrations_dir: Path | None = None,
    backup_dir: Path | None = None,
    backup_before_migration: bool = True,
    keep_last_backups: int = 10,
) -> list[int]:
    """Apply all pending migrations atomically and return newly applied versions.

    Creates a pre-migration online backup before upgrading an existing non-empty database.
    """
    resolved = Path(db_path).expanduser()
    migrations = discover_migrations(migrations_dir)
    if not migrations:
        return []

    db_existed_with_data = resolved.exists() and resolved.stat().st_size > 0
    applied_map: dict[int, tuple[str, str]] = {}

    if db_existed_with_data:
        with connect_db(resolved, read_only=True) as conn:
            if table_exists(conn, "schema_migrations"):
                rows = conn.execute(
                    "SELECT version, name, checksum FROM schema_migrations ORDER BY version;"
                ).fetchall()
                applied_map = {
                    int(r["version"]): (str(r["name"]), str(r["checksum"])) for r in rows
                }

    # Verify checksums of already-applied migrations have not drifted.
    pending: list[MigrationRecord] = []
    for mig in migrations:
        if mig.version in applied_map:
            recorded_name, recorded_checksum = applied_map[mig.version]
            if recorded_checksum != mig.checksum:
                raise MigrationError(
                    f"Migration {mig.version} ({mig.name}) checksum mismatch: "
                    f"DB has {recorded_checksum[:12]} ({recorded_name}), "
                    f"file has {mig.checksum[:12]}."
                )
        else:
            pending.append(mig)

    if not pending:
        return []

    if db_existed_with_data and backup_before_migration:
        backup_database(
            resolved,
            backup_dir=backup_dir,
            reason="pre_migration",
            keep_last=keep_last_backups,
        )

    newly_applied: list[int] = []
    with connect_db(resolved, read_only=False, isolation_level=None) as conn:
        for mig in pending:
            sql_text = mig.path.read_text(encoding="utf-8")
            statements = _split_sql_statements(sql_text)
            try:
                conn.execute("BEGIN IMMEDIATE;")
                for stmt in statements:
                    conn.execute(stmt)
                conn.execute(
                    """
                    INSERT INTO schema_migrations (version, name, checksum, applied_at)
                    VALUES (?, ?, ?, ?);
                    """,
                    (mig.version, mig.name, mig.checksum, utc_now_iso()),
                )
                conn.execute("COMMIT;")
                newly_applied.append(mig.version)
            except Exception as exc:
                try:
                    conn.execute("ROLLBACK;")
                except sqlite3.Error:
                    pass
                raise MigrationError(
                    f"Failed applying migration {mig.version} ({mig.name}): {exc}"
                ) from exc

    return newly_applied
