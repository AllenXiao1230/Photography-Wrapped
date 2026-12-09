"""Persistent versioned analytics_snapshots service for Insights and Output Center."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.exports.report_data import build_annual_analytics_snapshot
from photography_wrapped.migrations import apply_migrations


def create_and_save_snapshot(
    db_path: Path,
    *,
    year: int | None = None,
    gps_grid_deg: float = 0.1,
) -> dict[str, Any]:
    """Compute a reproducible Phase 4 analytics snapshot and persist it in SQLite."""
    resolved = Path(db_path).expanduser()
    apply_migrations(resolved, backup_before_migration=False)
    snap = build_annual_analytics_snapshot(resolved, year=year, gps_grid_deg=gps_grid_deg)
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        cur = conn.execute(
            """
            INSERT INTO analytics_snapshots (
                year, content_sha256, db_schema_version, gps_grid_deg, snapshot_json, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?);
            """,
            (
                year,
                snap["content_sha256"],
                int(snap["db_schema_version"]),
                float(gps_grid_deg),
                json.dumps(snap, ensure_ascii=False),
                now,
            ),
        )
        snap_id = int(cur.lastrowid)
        conn.commit()
    return {
        "id": snap_id,
        "year": year,
        "content_sha256": snap["content_sha256"],
        "db_schema_version": snap["db_schema_version"],
        "gps_grid_deg": gps_grid_deg,
        "created_at": now,
        "snapshot": snap,
    }


def list_analytics_snapshots(
    db_path: Path,
    *,
    year: int | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "analytics_snapshots"):
            return []
        if year is not None:
            rows = conn.execute(
                """
                SELECT id, year, content_sha256, db_schema_version, gps_grid_deg, created_at
                FROM analytics_snapshots
                WHERE year = ?
                ORDER BY id DESC LIMIT ?;
                """,
                (year, max(1, int(limit))),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, year, content_sha256, db_schema_version, gps_grid_deg, created_at
                FROM analytics_snapshots
                ORDER BY id DESC LIMIT ?;
                """,
                (max(1, int(limit)),),
            ).fetchall()
    return [dict(r) for r in rows]


def get_analytics_snapshot(db_path: Path, snapshot_id: int) -> dict[str, Any]:
    resolved = Path(db_path).expanduser()
    with connect_db(resolved, read_only=True) as conn:
        row = conn.execute(
            "SELECT * FROM analytics_snapshots WHERE id = ?;", (snapshot_id,)
        ).fetchone()
    if row is None:
        raise ValueError(f"Analytics snapshot #{snapshot_id} not found.")
    data = dict(row)
    data["snapshot"] = json.loads(data.pop("snapshot_json"))
    return data
