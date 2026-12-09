"""Integration tests for Analytics Foundation, Privacy-Safe Exports, Real ExifTool, and CLI."""

from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from photography_wrapped.analytics.summary import build_analytics_summary
from photography_wrapped.cli import main as cli_main
from photography_wrapped.db import connect_db
from photography_wrapped.exports.csv_export import export_inventory_csv
from photography_wrapped.exports.json_export import (
    export_inventory_json,
    export_summary_json,
)
from photography_wrapped.scanner.exiftool import find_exiftool
from photography_wrapped.scanner.ffprobe import find_ffprobe
from photography_wrapped.scanner.metadata import MetadataExtractor
from photography_wrapped.scanner.scanner import scan_source
from tests.conftest import (
    FakeMetadataExtractor,
    make_jpeg_bytes,
    make_jpeg_with_exif,
    make_mov_bytes,
    make_raf_bytes,
    make_source_config,
    make_xmp_bytes,
    snapshot_directory,
)


def test_analytics_summary_and_privacy_safe_exports(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "analytics_src"
    src_dir.mkdir()
    dup_jpg = make_jpeg_bytes(b"dup-photo-content")
    (src_dir / "a.jpg").write_bytes(dup_jpg)
    (src_dir / "a_copy.jpg").write_bytes(dup_jpg)
    (src_dir / "raw1.RAF").write_bytes(make_raf_bytes(b"raw1"))
    (src_dir / "clip1.MOV").write_bytes(make_mov_bytes(b"clip1"))
    (src_dir / "raw1.xmp").write_bytes(make_xmp_bytes())

    source = make_source_config("xm5-sd", src_dir, source_type="camera_card")
    scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())

    summary = build_analytics_summary(temp_db_path)
    ov = summary["overview"]
    # 5 physical files: a.jpg, a_copy.jpg (same sha), raw1.RAF, clip1.MOV, raw1.xmp -> 4 unique assets
    assert ov["physical_files"] == 5
    assert ov["unique_assets"] == 4
    assert ov["exact_duplicate_extra_files"] == 1
    assert ov["exact_duplicate_theoretical_savings_bytes"] == len(dup_jpg)

    assert summary["by_media_type"]["photo"]["unique_assets"] == 2
    assert summary["by_media_type"]["photo"]["physical_files"] == 3
    assert summary["by_media_type"]["video"]["unique_assets"] == 1
    assert summary["by_media_type"]["sidecar"]["unique_assets"] == 1

    assert summary["raw_vs_jpeg"]["raw"] == {"unique_assets": 1, "physical_files": 1}
    assert summary["raw_vs_jpeg"]["jpeg"] == {"unique_assets": 1, "physical_files": 2}
    assert summary["classification"]["jpeg_unclassified"] == {
        "unique_assets": 1,
        "physical_files": 2,
    }
    assert summary["metadata_coverage"]["photos"]["ok"] == 2
    assert summary["metadata_coverage"]["photos"]["ok_rate"] == 1.0
    assert summary["metadata_coverage"]["videos"]["ok"] == 1

    # Privacy-default CSV export omits GPS, serial numbers, and absolute paths
    csv_default = tmp_path / "out_default.csv"
    count = export_inventory_csv(temp_db_path, csv_default)
    assert count == 5
    csv_text = csv_default.read_text(encoding="utf-8")
    assert "SECRET12345" not in csv_text
    assert str(src_dir) not in csv_text
    with csv_default.open("r", encoding="utf-8") as fh:
        headers = next(csv.reader(fh))
    assert "gps_latitude" not in headers
    assert "gps_longitude" not in headers

    # Explicit opt-in GPS CSV export includes GPS
    csv_gps = tmp_path / "out_gps.csv"
    export_inventory_csv(temp_db_path, csv_gps, include_gps=True)
    with csv_gps.open("r", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert "gps_latitude" in rows[0]
    assert any(r["gps_latitude"] == "25.033" for r in rows)

    # Privacy-default JSON export omits GPS and serial numbers
    json_default = tmp_path / "out_default.json"
    payload = export_inventory_json(temp_db_path, json_default)
    raw_json_text = json_default.read_text(encoding="utf-8")
    assert "SECRET12345" not in raw_json_text
    assert str(src_dir) not in raw_json_text
    assert payload["privacy"]["gps_included"] is False
    photo_assets = [a for a in payload["assets"] if a["media_type"] == "photo"]
    assert all("gps_latitude" not in a["photo_metadata"] for a in photo_assets)

    # Summary snapshot JSON
    summary_file = tmp_path / "summary.json"
    export_summary_json(temp_db_path, summary_file)
    loaded_summary = json.loads(summary_file.read_text(encoding="utf-8"))
    assert loaded_summary["overview"]["unique_assets"] == 4


def test_real_exiftool_reads_synthetic_exif_jpeg_readonly(
    tmp_path: Path, temp_db_path: Path
) -> None:
    exiftool = find_exiftool()
    if not exiftool:
        pytest.skip("exiftool is not installed in this environment")

    src_dir = tmp_path / "real_exif_src"
    src_dir.mkdir()
    photo = src_dir / "XM5_SYNTH.JPG"
    photo.write_bytes(
        make_jpeg_with_exif(
            make="FUJIFILM",
            model="X-M5",
            datetime_original="2026:05:10 14:30:00",
        )
    )
    before = snapshot_directory(src_dir)

    source = make_source_config("xm5-real-exif", src_dir, source_type="camera_card")
    res = scan_source(temp_db_path, source, extractor=MetadataExtractor(exiftool_path=exiftool))
    assert res.status == "completed"
    assert res.metadata_extracted == 1
    assert snapshot_directory(src_dir) == before

    summary = build_analytics_summary(temp_db_path)
    assert summary["cameras"] == [
        {"camera_make": "FUJIFILM", "camera_model": "X-M5", "unique_photos": 1}
    ]
    assert summary["metadata_coverage"]["photos"]["with_utc_time"] == 1


def test_real_ffprobe_reads_synthetic_mov_readonly(
    tmp_path: Path, temp_db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ffprobe = find_ffprobe()
    ffmpeg = shutil.which("ffmpeg") or (
        "/opt/homebrew/bin/ffmpeg"
        if os.path.isfile("/opt/homebrew/bin/ffmpeg") and os.access("/opt/homebrew/bin/ffmpeg", os.X_OK)
        else None
    )
    if not ffprobe or not ffmpeg:
        pytest.skip("ffmpeg/ffprobe not installed in this environment")

    src_dir = tmp_path / "real_ffprobe_src"
    src_dir.mkdir()
    mov_path = src_dir / "SYNTH_CLIP.MOV"

    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=160x120:r=24:d=0.5",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo",
            "-t",
            "0.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-metadata",
            "creation_time=2026-08-15T09:50:00Z",
            str(mov_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"ffmpeg failed generating synthetic MOV: {proc.stderr}"

    before = snapshot_directory(src_dir)
    source = make_source_config("xm5-real-ffprobe", src_dir, source_type="camera_card")
    res = scan_source(temp_db_path, source, extractor=MetadataExtractor(ffprobe_path=ffprobe))
    assert res.status == "completed"
    assert res.metadata_extracted == 1
    assert snapshot_directory(src_dir) == before

    with connect_db(temp_db_path, read_only=True) as conn:
        vm = conn.execute("SELECT * FROM video_metadata;").fetchone()
    assert vm["metadata_status"] == "ok"
    assert vm["video_codec"] == "h264"
    assert vm["audio_codec"] == "aac"
    assert vm["width"] == 160
    assert vm["height"] == 120
    assert round(vm["frame_rate"], 1) == 24.0
    assert vm["duration_seconds"] is not None and vm["duration_seconds"] > 0
    assert vm["captured_at_utc"] == "2026-08-15T09:50:00Z"
    assert vm["timezone_status"] == "utc"

    # Also verify CLI validate-media works read-only on the synthetic MOV
    assert cli_main(["validate-media", str(mov_path), "--json"]) == 0
    val_out = json.loads(capsys.readouterr().out)
    assert val_out["results"][0]["read_only_verified"] is True
    assert val_out["results"][0]["metadata"]["video_codec"] == "h264"
    assert snapshot_directory(src_dir) == before


def test_cli_end_to_end_workflow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src_dir = tmp_path / "cli_photos"
    src_dir.mkdir()
    (src_dir / "shot1.jpg").write_bytes(make_jpeg_with_exif())
    (src_dir / "shot2.jpg").write_bytes(make_jpeg_with_exif())  # identical content
    (src_dir / "raw1.RAF").write_bytes(make_raf_bytes())

    db_path = tmp_path / "db" / "cli.db"
    out_dir = tmp_path / "outputs"
    backup_dir = tmp_path / "backups"
    staging_dir = tmp_path / "staging"

    cfg_file = tmp_path / "sources.json"
    cfg_file.write_text(
        json.dumps(
            {
                "database_path": str(db_path),
                "staging_path": str(staging_dir),
                "output_path": str(out_dir),
                "backup_path": str(backup_dir),
                "sources": [
                    {
                        "id": "cli-src",
                        "name": "CLI Test Source",
                        "type": "local_folder",
                        "path": str(src_dir),
                        "enabled": True,
                        "read_only": True,
                        "include_hidden": False,
                        "follow_symlinks": False,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    assert cli_main(["--config", str(cfg_file), "init"]) == 0
    capsys.readouterr()

    assert cli_main(["--config", str(cfg_file), "doctor", "--json"]) == 0
    doctor_out = json.loads(capsys.readouterr().out)
    assert doctor_out["healthy"] is True

    assert cli_main(["--config", str(cfg_file), "sources", "list"]) == 0
    assert cli_main(["--config", str(cfg_file), "sources", "validate"]) == 0
    capsys.readouterr()

    # Dry-run scan
    assert cli_main(["--config", str(cfg_file), "scan", "--dry-run"]) == 0
    dry_out = capsys.readouterr().out
    assert "[DRY-RUN]" in dry_out

    # Real scan
    assert cli_main(["--config", str(cfg_file), "scan"]) == 0
    capsys.readouterr()

    # Status & Stats
    assert cli_main(["--config", str(cfg_file), "status"]) == 0
    capsys.readouterr()
    assert cli_main(["--config", str(cfg_file), "stats", "--json"]) == 0
    stats_out = json.loads(capsys.readouterr().out)
    assert stats_out["overview"]["physical_files"] == 3
    assert stats_out["overview"]["unique_assets"] == 2

    # Exports
    csv_out = out_dir / "inv.csv"
    json_out = out_dir / "inv.json"
    sum_out = out_dir / "sum.json"
    assert cli_main(["--config", str(cfg_file), "export", "--format", "csv", "--output", str(csv_out)]) == 0
    assert cli_main(["--config", str(cfg_file), "export", "--format", "json", "--output", str(json_out)]) == 0
    assert cli_main(["--config", str(cfg_file), "export", "--format", "summary", "--output", str(sum_out)]) == 0
    assert csv_out.is_file() and json_out.is_file() and sum_out.is_file()

    # Backup
    assert cli_main(["--config", str(cfg_file), "backup"]) == 0
    assert len(list(backup_dir.glob("*.db"))) == 1

    # Import-folder copy-only
    assert (
        cli_main(
            [
                "--config",
                str(cfg_file),
                "import-folder",
                str(src_dir),
                "--label",
                "TestExport",
            ]
        )
        == 0
    )
    assert (staging_dir / "TestExport" / "shot1.jpg").is_file()

    # validate-media read-only
    if find_exiftool():
        capsys.readouterr()
        assert cli_main(["validate-media", str(src_dir / "shot1.jpg"), "--json"]) == 0
        val_out = json.loads(capsys.readouterr().out)
        assert val_out["results"][0]["read_only_verified"] is True
        assert val_out["results"][0]["metadata"]["camera_model"] == "X-M5"


def test_cli_exit_codes_for_errors_collisions_and_unavailable_sources(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "db" / "err.db"
    missing_dir = tmp_path / "does_not_exist"
    cfg_file = tmp_path / "sources.json"
    cfg_file.write_text(
        json.dumps(
            {
                "database_path": str(db_path),
                "staging_path": str(tmp_path / "staging"),
                "output_path": str(tmp_path / "outputs"),
                "backup_path": str(tmp_path / "backups"),
                "sources": [
                    {
                        "id": "offline-drive",
                        "name": "Offline Drive",
                        "type": "external_drive",
                        "path": str(missing_dir),
                        "enabled": True,
                        "read_only": True,
                        "include_hidden": False,
                        "follow_symlinks": False,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # Validation fails with exit code 1 for enabled unavailable source
    assert cli_main(["--config", str(cfg_file), "sources", "validate"]) == 1
    # Unknown --source fails with exit code 1
    assert cli_main(["--config", str(cfg_file), "scan", "--source", "nonexistent"]) == 1
    # All targeted sources unavailable returns exit code 2
    assert cli_main(["--config", str(cfg_file), "scan"]) == 2

    # Import collision returns exit code 2 and preserves original file
    exp1 = tmp_path / "exp1"
    exp2 = tmp_path / "exp2"
    exp1.mkdir()
    exp2.mkdir()
    (exp1 / "a.jpg").write_bytes(make_jpeg_bytes(b"v1"))
    (exp2 / "a.jpg").write_bytes(make_jpeg_bytes(b"v2-conflict"))
    assert cli_main(["--config", str(cfg_file), "import-folder", str(exp1), "--label", "Phone"]) == 0
    assert cli_main(["--config", str(cfg_file), "import-folder", str(exp2), "--label", "Phone"]) == 2
    capsys.readouterr()

