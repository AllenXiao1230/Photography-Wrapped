"""Unified read-only Dashboard view model service (Master Plan v1.1 §14.1)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.analytics.summary import build_analytics_summary
from photography_wrapped.db import connect_db, table_exists
from photography_wrapped.services.duplicates_service import list_duplicate_groups
from photography_wrapped.services.sources_service import list_sources_with_status
from photography_wrapped.services.staging_service import list_staging_batches

ANNUAL_OUTPUT_TYPES = ("web_wrapped", "pdf_report", "annual_video", "collection_photos")


def get_dashboard_state(db_path: Path) -> dict[str, Any]:
    """Assemble strictly truthful, DB-traceable Dashboard data (zero fake stats on empty DB)."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return {
            "is_empty": True,
            "db_initialized": False,
            "overview": None,
            "classification": None,
            "metadata_coverage": None,
            "sources": [],
            "unreviewed_duplicates_count": 0,
            "paused_scans": [],
            "incomplete_staging_batches": [],
            "recent_outputs": {t: None for t in ANNUAL_OUTPUT_TYPES},
            "recent_events": [],
        }

    summary = build_analytics_summary(resolved)
    sources = list_sources_with_status(resolved, validate_live=True)
    unreviewed_dups = list_duplicate_groups(resolved, review_status="pending", limit=1000)
    batches = list_staging_batches(resolved, limit=10)
    incomplete_batches = [
        b for b in batches if b["status"] in ("previewed", "running", "paused", "cancelled")
    ]

    with connect_db(resolved, read_only=True) as conn:
        paused_scans: list[dict[str, Any]] = []
        if table_exists(conn, "scan_checkpoints"):
            paused_scans = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT scan_run_id, source_id, state, last_relative_path,
                           files_discovered, files_processed, bytes_read, updated_at
                    FROM scan_checkpoints
                    WHERE state = 'paused'
                    ORDER BY updated_at DESC;
                    """
                ).fetchall()
            ]

        recent_outputs: dict[str, dict[str, Any] | None] = {t: None for t in ANNUAL_OUTPUT_TYPES}
        if table_exists(conn, "export_runs"):
            for otype in ANNUAL_OUTPUT_TYPES:
                row = conn.execute(
                    """
                    SELECT id, export_type, target_name, output_path, status,
                           items_count, analytics_sha256, created_at
                    FROM export_runs
                    WHERE export_type = ?
                    ORDER BY id DESC LIMIT 1;
                    """,
                    (otype,),
                ).fetchone()
                recent_outputs[otype] = dict(row) if row else None

        recent_events: list[dict[str, Any]] = []
        if table_exists(conn, "job_events"):
            recent_events = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM job_events ORDER BY id DESC LIMIT 15;"
                ).fetchall()
            ]

    ov = summary["overview"]
    is_empty = int(ov["unique_assets"]) == 0 and int(ov["physical_files"]) == 0

    return {
        "is_empty": is_empty,
        "db_initialized": True,
        "overview": ov,
        "classification": summary["classification"],
        "metadata_coverage": summary["metadata_coverage"],
        "sources": sources,
        "unreviewed_duplicates_count": len(unreviewed_dups),
        "paused_scans": paused_scans,
        "incomplete_staging_batches": incomplete_batches,
        "recent_outputs": recent_outputs,
        "recent_events": recent_events,
    }
