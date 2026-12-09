"""Unified versioned annual analytics snapshot builder (single source of truth for Web/PDF/Video)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from photography_wrapped import __version__
from photography_wrapped.analytics.equipment import build_equipment_analytics
from photography_wrapped.analytics.locations import build_location_analytics
from photography_wrapped.analytics.summary import build_analytics_summary
from photography_wrapped.analytics.timeline import build_timeline_analytics
from photography_wrapped.db import utc_now_iso
from photography_wrapped.migrations import get_schema_version
from photography_wrapped.review.collections import build_selected_works_analytics


def build_annual_analytics_snapshot(
    db_path: Path,
    *,
    year: int | None = None,
    gps_grid_deg: float = 0.1,
) -> dict[str, Any]:
    """Assemble the complete, reproducible Phase 4 analytics snapshot from SQLite.

    All downstream outputs (Interactive Web Wrapped, PDF Report, Video Builder,
    and Photo Collections) MUST read from this unified data contract rather than
    rescanning directories.
    """
    resolved = Path(db_path).expanduser()
    overview_bundle = build_analytics_summary(resolved)
    timeline = build_timeline_analytics(resolved, year=year)
    equipment = build_equipment_analytics(resolved, year=year)
    locations = build_location_analytics(resolved, year=year, precision_deg=gps_grid_deg)
    selected_works = build_selected_works_analytics(resolved, year=year)

    ov = overview_bundle["overview"]
    cls = overview_bundle["classification"]
    mc = overview_bundle["metadata_coverage"]

    total_non_sidecar_unique = (
        cls["confirmed_original"]["unique_assets"]
        + cls["confirmed_edited"]["unique_assets"]
        + cls["possibly_edited"]["unique_assets"]
        + cls["unclassified"]["unique_assets"]
    )
    unclassified_unique = cls["unclassified"]["unique_assets"]

    data_quality = {
        "unclassified_unique_assets": unclassified_unique,
        "jpeg_unclassified_unique_assets": cls["jpeg_unclassified"]["unique_assets"],
        "unclassified_rate": (
            round(unclassified_unique / total_non_sidecar_unique, 4)
            if total_non_sidecar_unique > 0
            else None
        ),
        "photo_metadata_ok_rate": mc["photos"]["ok_rate"],
        "photo_capture_time_rate": mc["photos"]["with_capture_time_rate"],
        "video_metadata_ok_rate": mc["videos"]["ok_rate"],
        "retryable_photo_metadata_errors": mc["photos"]["retryable_errors"],
        "retryable_video_metadata_errors": mc["videos"]["retryable_errors"],
        "missing_file_locations": ov["missing_file_locations"],
        "exact_duplicate_extra_files": ov["exact_duplicate_extra_files"],
        "exact_duplicate_theoretical_savings_bytes": ov[
            "exact_duplicate_theoretical_savings_bytes"
        ],
        "latest_scan_errors": overview_bundle["latest_scan_errors"],
        "methodology_notes": [
            "All counts report unique_assets (SHA-256 deduplicated) alongside physical_files.",
            "Sidecar files (XMP / JSON) are indexed and linked via asset_relations but excluded from photo/video totals.",
            "Primary timeline analytics include only trusted capture timestamps; filesystem mtime is reported separately as fallback.",
            "Missing timezones are never assumed to be UTC; hour-of-day distributions use only assets with local timestamps.",
            "JPEG assets without user confirmation remain conservatively classified as jpeg_unclassified.",
            "Exact GPS coordinates and camera serial numbers are omitted by default; locations are aggregated on a coarse grid.",
        ],
    }

    body = {
        "analytics_snapshot_version": 1,
        "year": year,
        "scanner_version": __version__,
        "db_schema_version": get_schema_version(resolved),
        "generated_at": utc_now_iso(),
        "overview": overview_bundle["overview"],
        "by_media_type": overview_bundle["by_media_type"],
        "by_file_format": overview_bundle["by_file_format"],
        "classification": overview_bundle["classification"],
        "metadata_coverage": overview_bundle["metadata_coverage"],
        "relations": overview_bundle["relations"],
        "user_overrides_count": overview_bundle["user_overrides_count"],
        "import_runs_count": overview_bundle["import_runs_count"],
        "by_source": overview_bundle["by_source"],
        "timeline": timeline,
        "equipment": equipment,
        "locations": locations,
        "selected_works": selected_works,
        "data_quality": data_quality,
    }

    # Deterministic content hash (excluding volatile generated_at) for export traceability
    hash_material = {k: v for k, v in body.items() if k != "generated_at"}
    canonical = json.dumps(hash_material, sort_keys=True, ensure_ascii=False).encode("utf-8")
    body["content_sha256"] = hashlib.sha256(canonical).hexdigest()
    return body


def export_annual_analytics_json(
    db_path: Path,
    output_path: Path,
    *,
    year: int | None = None,
    gps_grid_deg: float = 0.1,
) -> dict[str, Any]:
    """Write versioned Phase 4 annual analytics snapshot JSON to output_path."""
    snapshot = build_annual_analytics_snapshot(
        db_path, year=year, gps_grid_deg=gps_grid_deg
    )
    out = Path(output_path).expanduser()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return snapshot
