"""Batch-streamed CSV exporter with privacy-by-default redaction."""

from __future__ import annotations

import csv
from pathlib import Path

from photography_wrapped.db import assert_path_outside_sources, connect_db, table_exists

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _neutralize_csv_formula(value: object) -> object:
    """Prevent CSV/DDE formula injection when opened in Excel or Numbers."""
    if isinstance(value, str) and value and value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value

BASE_LOCATION_COLUMNS = [
    "location_id",
    "asset_id",
    "sha256",
    "source_id",
    "relative_path",
    "file_name",
    "extension",
    "media_type",
    "file_format",
    "size_bytes",
    "is_available",
    "asset_role",
    "edit_status",
    "classification_method",
    "classification_confidence",
    "classification_reason",
    "width",
    "height",
    "duration_seconds",
    "captured_at_local",
    "captured_at_utc",
    "captured_at_source",
    "timezone_status",
    "camera_make",
    "camera_model",
    "lens_model",
    "focal_length_mm",
    "aperture",
    "shutter_seconds",
    "iso",
    "software",
    "video_codec",
    "audio_codec",
    "frame_rate",
    "metadata_status",
    "first_seen_at",
    "last_seen_at",
]

GPS_COLUMNS = ["gps_latitude", "gps_longitude"]


def export_inventory_csv(
    db_path: Path,
    output_path: Path,
    *,
    include_gps: bool = False,
    include_missing: bool = False,
    batch_size: int = 500,
) -> int:
    """Export indexed file locations and normalized metadata to CSV.

    Privacy defaults (Master Plan §8.1, §8.4, §15):
    - GPS coordinates are omitted unless include_gps=True.
    - Full private absolute paths, raw metadata JSON, and camera serial numbers are never exported.
    """
    out = assert_path_outside_sources(db_path, Path(output_path), label="CSV export path")
    out.parent.mkdir(parents=True, exist_ok=True)

    columns = list(BASE_LOCATION_COLUMNS)
    if include_gps:
        columns.extend(GPS_COLUMNS)

    where_clause = "" if include_missing else "WHERE fl.is_available = 1"

    rows_written = 0
    with connect_db(db_path, read_only=True) as conn:
        has_overrides = table_exists(conn, "user_overrides")
        override_join = "LEFT JOIN user_overrides uo ON uo.asset_id = a.id" if has_overrides else ""
        gps_lat_expr = (
            "CASE WHEN COALESCE(uo.hide_gps, 0) = 1 THEN NULL ELSE COALESCE(pm.gps_latitude, vm.gps_latitude) END"
            if has_overrides
            else "pm.gps_latitude"
        )
        gps_lon_expr = (
            "CASE WHEN COALESCE(uo.hide_gps, 0) = 1 THEN NULL ELSE COALESCE(pm.gps_longitude, vm.gps_longitude) END"
            if has_overrides
            else "pm.gps_longitude"
        )
        query = f"""
            SELECT
                fl.id AS location_id,
                a.id AS asset_id,
                a.sha256,
                fl.source_id,
                fl.relative_path,
                fl.file_name,
                fl.extension,
                a.media_type,
                a.file_format,
                fl.size_bytes,
                fl.is_available,
                a.asset_role,
                a.edit_status,
                a.classification_method,
                a.classification_confidence,
                a.classification_reason,
                a.width,
                a.height,
                a.duration_seconds,
                COALESCE(pm.captured_at_local, vm.captured_at_local) AS captured_at_local,
                COALESCE(pm.captured_at_utc, vm.captured_at_utc) AS captured_at_utc,
                COALESCE(pm.captured_at_source, vm.captured_at_source) AS captured_at_source,
                COALESCE(pm.timezone_status, vm.timezone_status, 'unknown') AS timezone_status,
                pm.camera_make,
                pm.camera_model,
                pm.lens_model,
                pm.focal_length_mm,
                pm.aperture,
                pm.shutter_seconds,
                pm.iso,
                pm.software,
                vm.video_codec,
                vm.audio_codec,
                vm.frame_rate,
                COALESCE(pm.metadata_status, vm.metadata_status) AS metadata_status,
                fl.first_seen_at,
                fl.last_seen_at,
                {gps_lat_expr} AS gps_latitude,
                {gps_lon_expr} AS gps_longitude
            FROM file_locations fl
            JOIN media_assets a ON a.id = fl.asset_id
            LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
            LEFT JOIN video_metadata vm ON vm.asset_id = a.id
            {override_join}
            {where_clause}
            ORDER BY fl.source_id ASC, fl.relative_path ASC;
        """
        cursor = conn.execute(query)
        with out.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=columns)
            writer.writeheader()
            while True:
                batch = cursor.fetchmany(batch_size)
                if not batch:
                    break
                for row in batch:
                    record = {col: _neutralize_csv_formula(row[col]) for col in columns}
                    writer.writerow(record)
                    rows_written += 1
    return rows_written
