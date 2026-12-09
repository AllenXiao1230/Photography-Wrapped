"""Integration tests for Phase 4 Analytics Engine (timeline, equipment, locations, snapshots)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from photography_wrapped.analytics.equipment import build_equipment_analytics
from photography_wrapped.analytics.locations import build_location_analytics
from photography_wrapped.analytics.timeline import build_timeline_analytics
from photography_wrapped.cli import main as cli_main
from photography_wrapped.db import connect_db
from photography_wrapped.exports.report_data import (
    build_annual_analytics_snapshot,
    export_annual_analytics_json,
)
from photography_wrapped.models import PhotoMetadataRecord, VideoMetadataRecord
from photography_wrapped.review.corrections import set_user_override
from photography_wrapped.scanner.scanner import scan_source
from tests.conftest import (
    FakeMetadataExtractor,
    make_jpeg_bytes,
    make_mov_bytes,
    make_raf_bytes,
    make_source_config,
    make_xmp_bytes,
)


def _seed_analytics_library(tmp_path: Path, db_path: Path) -> Path:
    src_dir = tmp_path / "year2026"
    src_dir.mkdir()

    # 3 consecutive shooting days in May 2026 (2026-05-10, 11, 12) + 1 day in August 2026
    # Plus a duplicate copy of day1 photo (to test unique_assets vs physical_files!)
    day1_bytes = make_raf_bytes(b"day1-xm5")
    (src_dir / "D1.RAF").write_bytes(day1_bytes)
    (src_dir / "D1_copy.RAF").write_bytes(day1_bytes)
    (src_dir / "D2.JPG").write_bytes(make_jpeg_bytes(b"day2-xm5"))
    (src_dir / "D3.JPG").write_bytes(make_jpeg_bytes(b"day3-iphone"))
    (src_dir / "AUG1.RAF").write_bytes(make_raf_bytes(b"aug1-xm5"))
    (src_dir / "AUG_VID.MOV").write_bytes(make_mov_bytes(b"aug-video"))
    # Photo from 2025 (must be excluded when year=2026!)
    (src_dir / "OLD_2025.JPG").write_bytes(make_jpeg_bytes(b"old-2025"))
    # Photo with NO capture timestamp (excluded from primary timeline, shown in fs fallback)
    (src_dir / "NO_EXIF.JPG").write_bytes(make_jpeg_bytes(b"no-exif"))
    # Sidecar (excluded from shooting timeline!)
    (src_dir / "D1.xmp").write_bytes(make_xmp_bytes())

    extractor = FakeMetadataExtractor(
        photo_records={
            "D1.RAF": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_local="2026-05-10T08:15:00+08:00",
                captured_at_utc="2026-05-10T00:15:00Z",
                timezone_status="explicit_offset",
                camera_make="FUJIFILM",
                camera_model="X-M5",
                lens_make="FUJIFILM",
                lens_model="XF23mmF2 R WR",
                focal_length_mm=23.0,
                focal_length_35mm_mm=35.0,
                aperture=2.0,
                shutter_seconds=1.0 / 500.0,
                iso=200,
                flash_fired=False,
                gps_latitude=25.033964,
                gps_longitude=121.564468,
            ),
            "D1_copy.RAF": PhotoMetadataRecord(metadata_status="ok", retryable=False),
            "D2.JPG": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_local="2026-05-11T19:45:00+08:00",
                captured_at_utc="2026-05-11T11:45:00Z",
                timezone_status="explicit_offset",
                camera_make="FUJIFILM",
                camera_model="X-M5",
                lens_model="XF23mmF2 R WR",
                focal_length_mm=23.0,
                focal_length_35mm_mm=35.0,
                aperture=2.8,
                shutter_seconds=1.0 / 125.0,
                iso=1600,
                flash_fired=True,
                gps_latitude=25.041234,  # Same ~0.1 deg grid as D1 (25.0, 121.6)
                gps_longitude=121.559876,
            ),
            "D3.JPG": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_local="2026-05-12T14:20:00+08:00",
                captured_at_utc="2026-05-12T06:20:00Z",
                timezone_status="explicit_offset",
                camera_make="Apple",
                camera_model="iPhone 16 Pro",
                lens_model="iPhone 16 Pro back camera",
                focal_length_35mm_mm=24.0,
                aperture=1.78,
                shutter_seconds=1.0 / 2000.0,
                iso=100,
                flash_fired=False,
                gps_latitude=35.6762,  # Tokyo cluster!
                gps_longitude=139.6503,
            ),
            "AUG1.RAF": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_utc="2026-08-20T05:00:00Z",  # UTC-only (no local!)
                timezone_status="utc",
                camera_make="FUJIFILM",
                camera_model="X-M5",
                lens_model="XC50-230mm",
                focal_length_35mm_mm=135.0,
                aperture=5.6,
                shutter_seconds=0.5,
                iso=6400,
                flash_fired=False,
                gps_latitude=25.033964,  # Will be hidden via user_override!
                gps_longitude=121.564468,
            ),
            "OLD_2025.JPG": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_local="2025-12-31T23:50:00+08:00",
                captured_at_utc="2025-12-31T15:50:00Z",
                timezone_status="explicit_offset",
                camera_make="FUJIFILM",
                camera_model="X-M5",
            ),
            "NO_EXIF.JPG": PhotoMetadataRecord(
                metadata_status="metadata_empty",
                retryable=False,
            ),
        },
        video_records={
            "AUG_VID.MOV": VideoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_local="2026-08-20T13:10:00+08:00",
                captured_at_utc="2026-08-20T05:10:00Z",
                timezone_status="explicit_offset",
                duration_seconds=18.5,
                video_codec="hevc",
                width=3840,
                height=2160,
                frame_rate=29.97,
                camera_make="Apple",
                camera_model="iPhone 16 Pro",
                gps_latitude=35.6812,  # Tokyo cluster
                gps_longitude=139.7671,
            ),
        },
    )

    source = make_source_config("xm5-2026", src_dir, source_type="local_folder")
    scan_source(db_path, source, extractor=extractor)

    # Hide GPS on AUG1.RAF via user override to verify location privacy filtering
    with connect_db(db_path, read_only=True) as conn:
        aug1_id = conn.execute(
            "SELECT asset_id FROM file_locations WHERE file_name = 'AUG1.RAF';"
        ).fetchone()["asset_id"]
    set_user_override(db_path, aug1_id, hide_gps=True, reason="private_spot")
    return src_dir


def test_phase4_timeline_equipment_locations_and_deterministic_snapshot(
    tmp_path: Path, temp_db_path: Path
) -> None:
    _seed_analytics_library(tmp_path, temp_db_path)

    # 1. Timeline (year=2026)
    tl = build_timeline_analytics(temp_db_path, year=2026)
    # Included unique 2026 media: D1.RAF, D2.JPG, D3.JPG, AUG1.RAF, AUG_VID.MOV = 5 unique, 6 physical (D1 has 2 copies)
    assert tl["trusted_assets_included"] == 5
    assert tl["trusted_physical_files_included"] == 6
    assert tl["timestamp_basis"]["with_local_time"] == 4
    assert tl["timestamp_basis"]["utc_only_no_local"] == 1
    assert tl["timestamp_basis"]["missing_capture_time"] == 1
    assert tl["timestamp_basis"]["outside_selected_year"] == 1
    assert tl["active_shooting_days"] == 4  # May 10, 11, 12 + Aug 20
    assert tl["busiest_month"] == {"month": "2026-05", "unique_assets": 3}
    assert tl["longest_streak"]["days"] == 3
    assert tl["longest_streak"]["start_date"] == "2026-05-10"
    assert tl["longest_streak"]["end_date"] == "2026-05-12"
    assert len(tl["monthly"]) == 12
    # Hour-of-day only samples assets WITH local timestamps (4 assets, excluding UTC-only AUG1)
    assert tl["hour_of_day_sample_size"] == 4
    assert tl["by_day_part"]["morning_06_11"] == 1  # D1 08:15
    assert tl["by_day_part"]["afternoon_12_17"] == 2  # D3 14:20 + AUG_VID 13:10
    assert tl["by_day_part"]["evening_18_23"] == 1  # D2 19:45
    # Filesystem fallback separated cleanly
    assert tl["filesystem_mtime_fallback"]["missing_capture_time_assets"] == 1

    # 2. Equipment (year=2026)
    eq = build_equipment_analytics(temp_db_path, year=2026)
    assert eq["photos_analyzed"] == 4
    assert eq["photos_physical_analyzed"] == 5
    assert eq["metadata_coverage"]["camera"]["rate"] == 1.0
    assert eq["cameras"][0]["camera_model"] == "X-M5"
    assert eq["cameras"][0]["unique_photos"] == 3
    assert eq["cameras"][0]["physical_files"] == 4
    assert eq["lenses"][0]["lens_model"] == "XF23mmF2 R WR"
    assert eq["flash_usage"]["fired"] == 1
    assert eq["flash_usage"]["not_fired"] == 3
    assert eq["raw_vs_jpeg"]["raw_unique"] == 2
    assert eq["raw_vs_jpeg"]["jpeg_unique"] == 2
    assert eq["videos"]["total_unique"] == 1
    assert eq["videos"]["total_duration_seconds"] == 18.5
    assert eq["videos"]["by_resolution"] == [{"resolution": "4K", "count": 1}]

    # 3. Locations (coarse privacy + user hide_gps)
    loc = build_location_analytics(temp_db_path, year=2026, precision_deg=0.1)
    assert loc["privacy"]["exact_coordinates_exposed"] is False
    assert loc["privacy"]["reverse_geocoding_enabled"] is False
    assert loc["gps_present_in_db"] == 5
    assert loc["gps_hidden_by_user"] == 1  # AUG1.RAF hidden!
    assert loc["gps_visible_assets"] == 4
    # Exact raw coordinates MUST NOT appear in serialized location JSON!
    loc_text = json.dumps(loc)
    assert "25.033964" not in loc_text
    assert "121.564468" not in loc_text
    assert loc["clusters_count"] == 3  # Taipei (25.0, 121.6) has 2 assets; Tokyo split across 0.1 deg lon grids

    # 4. Full versioned snapshot reproducibility (content_sha256 identical across runs)
    snap1 = build_annual_analytics_snapshot(temp_db_path, year=2026)
    snap2 = build_annual_analytics_snapshot(temp_db_path, year=2026)
    assert snap1["content_sha256"] == snap2["content_sha256"]
    assert snap1["analytics_snapshot_version"] == 1
    assert snap1["data_quality"]["methodology_notes"]

    out_file = tmp_path / "outputs" / "wrapped_2026.json"
    export_annual_analytics_json(temp_db_path, out_file, year=2026)
    assert out_file.is_file()
    loaded = json.loads(out_file.read_text(encoding="utf-8"))
    assert loaded["content_sha256"] == snap1["content_sha256"]


def test_phase4_cli_analytics_and_export_commands(
    tmp_path: Path, temp_db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_analytics_library(tmp_path, temp_db_path)

    # Human-readable analytics summary
    assert cli_main(["--db", str(temp_db_path), "analytics", "--year", "2026"]) == 0
    txt = capsys.readouterr().out
    assert "longest_streak=3d" in txt
    assert "X-M5" in txt

    # JSON output + snapshot file export
    snap_out = tmp_path / "snap2026.json"
    assert (
        cli_main(
            [
                "--db",
                str(temp_db_path),
                "export",
                "--format",
                "analytics",
                "--year",
                "2026",
                "--output",
                str(snap_out),
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert snap_out.is_file()
    parsed = json.loads(snap_out.read_text(encoding="utf-8"))
    assert parsed["year"] == 2026
    assert parsed["timeline"]["longest_streak"]["days"] == 3
