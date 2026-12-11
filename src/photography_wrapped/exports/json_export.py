"""Privacy-safe JSON exporter for analytics snapshots and full inventory."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from photography_wrapped.analytics.summary import build_analytics_summary
from photography_wrapped.db import assert_path_outside_sources, connect_db, table_exists


def export_summary_json(db_path: Path, output_path: Path) -> dict[str, Any]:
    """Write versioned analytics summary snapshot JSON."""
    out = assert_path_outside_sources(db_path, Path(output_path), label="Summary JSON output path")
    summary = build_analytics_summary(db_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def export_inventory_json(
    db_path: Path,
    output_path: Path,
    *,
    include_gps: bool = False,
    include_missing: bool = False,
) -> dict[str, Any]:
    """Export analytics summary + unique assets with their file locations as JSON.

    Excludes GPS coordinates unless include_gps=True, and never exports raw
    metadata_json, camera serial numbers, or private absolute filesystem paths.
    """
    summary = build_analytics_summary(db_path)
    where_loc = "" if include_missing else "WHERE fl.is_available = 1"

    with connect_db(db_path, read_only=True) as conn:
        loc_rows = conn.execute(
            f"""
            SELECT
                fl.id AS location_id,
                fl.asset_id,
                fl.source_id,
                fl.relative_path,
                fl.file_name,
                fl.extension,
                fl.size_bytes,
                fl.mtime_ns,
                fl.is_available,
                fl.first_seen_at,
                fl.last_seen_at
            FROM file_locations fl
            {where_loc}
            ORDER BY fl.source_id ASC, fl.relative_path ASC;
            """
        ).fetchall()

        locations_by_asset: dict[int, list[dict[str, Any]]] = {}
        for r in loc_rows:
            aid = int(r["asset_id"])
            locations_by_asset.setdefault(aid, []).append(
                {
                    "location_id": int(r["location_id"]),
                    "source_id": str(r["source_id"]),
                    "relative_path": str(r["relative_path"]),
                    "file_name": str(r["file_name"]),
                    "extension": str(r["extension"]),
                    "size_bytes": int(r["size_bytes"]),
                    "mtime_ns": int(r["mtime_ns"]),
                    "is_available": bool(r["is_available"]),
                    "first_seen_at": str(r["first_seen_at"]),
                    "last_seen_at": str(r["last_seen_at"]),
                }
            )

        has_overrides = table_exists(conn, "user_overrides")
        override_join = "LEFT JOIN user_overrides uo ON uo.asset_id = a.id" if has_overrides else ""
        hide_gps_expr = "COALESCE(uo.hide_gps, 0)" if has_overrides else "0"
        video_gps_cols = (
            "vm.gps_latitude AS video_gps_latitude, vm.gps_longitude AS video_gps_longitude,"
            if has_overrides
            else "NULL AS video_gps_latitude, NULL AS video_gps_longitude,"
        )

        asset_rows = conn.execute(
            f"""
            SELECT
                a.id AS asset_id,
                a.sha256,
                a.media_type,
                a.file_format,
                a.file_size,
                a.width,
                a.height,
                a.duration_seconds,
                a.asset_role,
                a.edit_status,
                a.classification_method,
                a.classification_confidence,
                a.classification_reason,
                a.first_seen_at,
                a.last_seen_at,
                {hide_gps_expr} AS hide_gps,
                pm.captured_at_local AS photo_captured_at_local,
                pm.captured_at_utc AS photo_captured_at_utc,
                pm.captured_at_source AS photo_captured_at_source,
                pm.timezone_status AS photo_timezone_status,
                pm.camera_make,
                pm.camera_model,
                pm.lens_make,
                pm.lens_model,
                pm.focal_length_mm,
                pm.focal_length_35mm_mm,
                pm.aperture,
                pm.shutter_seconds,
                pm.iso,
                pm.exposure_compensation,
                pm.flash_fired,
                pm.orientation,
                pm.software,
                pm.gps_latitude,
                pm.gps_longitude,
                pm.metadata_status AS photo_metadata_status,
                vm.captured_at_local AS video_captured_at_local,
                vm.captured_at_utc AS video_captured_at_utc,
                vm.captured_at_source AS video_captured_at_source,
                vm.timezone_status AS video_timezone_status,
                vm.video_codec,
                vm.audio_codec,
                vm.audio_sample_rate,
                vm.audio_channels,
                vm.frame_rate,
                vm.bit_rate,
                vm.pixel_format,
                vm.color_space,
                vm.color_transfer,
                vm.color_primaries,
                vm.rotation,
                {video_gps_cols}
                vm.metadata_status AS video_metadata_status
            FROM media_assets a
            LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
            LEFT JOIN video_metadata vm ON vm.asset_id = a.id
            {override_join}
            ORDER BY a.id ASC;
            """
        ).fetchall()

    assets: list[dict[str, Any]] = []
    for r in asset_rows:
        aid = int(r["asset_id"])
        locs = locations_by_asset.get(aid, [])
        if not include_missing and not locs:
            continue

        entry: dict[str, Any] = {
            "asset_id": aid,
            "sha256": str(r["sha256"]),
            "media_type": str(r["media_type"]),
            "file_format": str(r["file_format"]),
            "file_size": int(r["file_size"]),
            "width": r["width"],
            "height": r["height"],
            "duration_seconds": r["duration_seconds"],
            "asset_role": str(r["asset_role"]),
            "edit_status": str(r["edit_status"]),
            "classification_method": str(r["classification_method"]),
            "classification_confidence": r["classification_confidence"],
            "classification_reason": r["classification_reason"],
            "first_seen_at": str(r["first_seen_at"]),
            "last_seen_at": str(r["last_seen_at"]),
            "locations": locs,
        }

        if r["media_type"] == "photo":
            photo_meta: dict[str, Any] = {
                "metadata_status": r["photo_metadata_status"],
                "captured_at_local": r["photo_captured_at_local"],
                "captured_at_utc": r["photo_captured_at_utc"],
                "captured_at_source": r["photo_captured_at_source"],
                "timezone_status": r["photo_timezone_status"],
                "camera_make": r["camera_make"],
                "camera_model": r["camera_model"],
                "lens_make": r["lens_make"],
                "lens_model": r["lens_model"],
                "focal_length_mm": r["focal_length_mm"],
                "focal_length_35mm_mm": r["focal_length_35mm_mm"],
                "aperture": r["aperture"],
                "shutter_seconds": r["shutter_seconds"],
                "iso": r["iso"],
                "exposure_compensation": r["exposure_compensation"],
                "flash_fired": None if r["flash_fired"] is None else bool(r["flash_fired"]),
                "orientation": r["orientation"],
                "software": r["software"],
            }
            if include_gps:
                if int(r["hide_gps"]) == 1:
                    photo_meta["gps_latitude"] = None
                    photo_meta["gps_longitude"] = None
                else:
                    photo_meta["gps_latitude"] = r["gps_latitude"]
                    photo_meta["gps_longitude"] = r["gps_longitude"]
            entry["photo_metadata"] = photo_meta

        elif r["media_type"] == "video":
            video_meta: dict[str, Any] = {
                "metadata_status": r["video_metadata_status"],
                "captured_at_local": r["video_captured_at_local"],
                "captured_at_utc": r["video_captured_at_utc"],
                "captured_at_source": r["video_captured_at_source"],
                "timezone_status": r["video_timezone_status"],
                "video_codec": r["video_codec"],
                "audio_codec": r["audio_codec"],
                "audio_sample_rate": r["audio_sample_rate"],
                "audio_channels": r["audio_channels"],
                "frame_rate": r["frame_rate"],
                "bit_rate": r["bit_rate"],
                "pixel_format": r["pixel_format"],
                "color_space": r["color_space"],
                "color_transfer": r["color_transfer"],
                "color_primaries": r["color_primaries"],
                "rotation": r["rotation"],
            }
            if include_gps:
                if int(r["hide_gps"]) == 1:
                    video_meta["gps_latitude"] = None
                    video_meta["gps_longitude"] = None
                else:
                    video_meta["gps_latitude"] = r["video_gps_latitude"]
                    video_meta["gps_longitude"] = r["video_gps_longitude"]
            entry["video_metadata"] = video_meta

        assets.append(entry)

    payload = {
        "export_version": 1,
        "privacy": {
            "gps_included": include_gps,
            "serial_numbers_included": False,
            "absolute_paths_included": False,
        },
        "summary": summary,
        "assets": assets,
    }

    out = assert_path_outside_sources(db_path, Path(output_path), label="Inventory JSON output path")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload
