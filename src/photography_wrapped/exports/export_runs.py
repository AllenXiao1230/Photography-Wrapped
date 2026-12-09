"""Shared export_runs audit trail recording and querying."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.migrations import apply_migrations, get_schema_version
from photography_wrapped.scanner.hashing import sha256_file

VALID_EXPORT_TYPES = frozenset(
    {
        "collection_photos",
        "web_wrapped",
        "pdf_report",
        "annual_video",
        "analytics_snapshot",
        "csv",
        "json",
    }
)


def _compute_output_checksum(path: Path) -> str | None:
    resolved = Path(path).expanduser()
    if resolved.is_file():
        return sha256_file(resolved)
    if resolved.is_dir():
        # Prefer manifest/analytics/index file checksum for directory outputs
        for name in ("analytics.json", "collection_manifest.json", "index.html"):
            candidate = resolved / name
            if candidate.is_file():
                return sha256_file(candidate)
    return None


def record_export_run(
    db_path: Path,
    *,
    export_type: str,
    target_name: str | None,
    output_path: Path,
    items_count: int,
    config: dict[str, Any],
    analytics_sha256: str | None = None,
    privacy_options: dict[str, Any] | None = None,
    analytics_snapshot_id: int | None = None,
    output_checksum_sha256: str | None = None,
    status: str = "completed",
    error_message: str | None = None,
) -> int:
    """Persist an auditable export run record into SQLite."""
    if export_type not in VALID_EXPORT_TYPES:
        raise ValueError(f"Invalid export_type: {export_type!r}")
    resolved = Path(db_path).expanduser()
    apply_migrations(resolved, backup_before_migration=False)
    schema_ver = get_schema_version(resolved)
    resolved_out = Path(output_path).expanduser().resolve()
    checksum = output_checksum_sha256 or _compute_output_checksum(resolved_out)
    with connect_db(resolved, read_only=False) as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(export_runs);").fetchall()}
        if "output_checksum_sha256" in cols:
            cur = conn.execute(
                """
                INSERT INTO export_runs (
                    export_type, target_name, output_path, db_schema_version,
                    analytics_sha256, items_count, config_json, status, error_message, created_at,
                    output_checksum_sha256, privacy_options_json, analytics_snapshot_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    export_type,
                    target_name,
                    str(resolved_out),
                    schema_ver,
                    analytics_sha256,
                    max(0, int(items_count)),
                    json.dumps(config, ensure_ascii=False),
                    status,
                    error_message,
                    utc_now_iso(),
                    checksum,
                    json.dumps(privacy_options, ensure_ascii=False)
                    if privacy_options is not None
                    else None,
                    analytics_snapshot_id,
                ),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO export_runs (
                    export_type, target_name, output_path, db_schema_version,
                    analytics_sha256, items_count, config_json, status, error_message, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    export_type,
                    target_name,
                    str(resolved_out),
                    schema_ver,
                    analytics_sha256,
                    max(0, int(items_count)),
                    json.dumps(config, ensure_ascii=False),
                    status,
                    error_message,
                    utc_now_iso(),
                ),
            )
        run_id = int(cur.lastrowid)
        conn.commit()
    return run_id


def list_export_runs(
    db_path: Path,
    *,
    export_type: str | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """List recent export runs."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    clauses: list[str] = []
    params: list[Any] = []
    if export_type:
        if export_type not in VALID_EXPORT_TYPES:
            raise ValueError(f"Invalid export_type: {export_type!r}")
        clauses.append("export_type = ?")
        params.append(export_type)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(max(1, int(limit)))
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "export_runs"):
            return []
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(export_runs);").fetchall()}
        extra = (
            ", output_checksum_sha256, privacy_options_json, analytics_snapshot_id"
            if "output_checksum_sha256" in cols
            else ""
        )
        rows = conn.execute(
            f"""
            SELECT id, export_type, target_name, output_path, db_schema_version,
                   analytics_sha256, items_count, config_json, status, error_message, created_at{extra}
            FROM export_runs
            {where_sql}
            ORDER BY id DESC
            LIMIT ?;
            """,
            params,
        ).fetchall()
    return [dict(r) for r in rows]
