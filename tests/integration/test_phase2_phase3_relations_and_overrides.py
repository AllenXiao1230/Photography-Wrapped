"""Integration & safety tests for Phase 2 (Takeout, iPhone, Overrides, Import Runs) & Phase 3 (Relations)."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from photography_wrapped.analytics.summary import build_analytics_summary
from photography_wrapped.cli import main as cli_main
from photography_wrapped.db import connect_db
from photography_wrapped.exports.csv_export import export_inventory_csv
from photography_wrapped.exports.json_export import export_inventory_json
from photography_wrapped.ingestion.importer import import_folder, list_import_runs
from photography_wrapped.models import PhotoMetadataRecord, VideoMetadataRecord
from photography_wrapped.review.corrections import (
    clear_user_override,
    get_asset_provenance,
    list_user_overrides,
    set_user_override,
)
from photography_wrapped.scanner.relations import (
    add_user_relation,
    build_relations,
    list_relations,
    review_relation,
)
from photography_wrapped.scanner.scanner import scan_source
from tests.conftest import (
    FakeMetadataExtractor,
    make_jpeg_bytes,
    make_mov_bytes,
    make_raf_bytes,
    make_source_config,
    make_xmp_bytes,
    snapshot_directory,
)


def _make_heic_bytes(tag: bytes) -> bytes:
    return b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic" + tag


def test_phase2_takeout_pairing_provenance_priority_and_readonly_safety(
    tmp_path: Path, temp_db_path: Path
) -> None:
    export_dir = tmp_path / "google_takeout_export"
    export_dir.mkdir()

    # 1. Stripped photo (no EXIF) paired with exact .json -> enriched with Takeout UTC & GPS
    (export_dir / "STRIPPED_01.jpg").write_bytes(make_jpeg_bytes(b"stripped-photo"))
    (export_dir / "STRIPPED_01.jpg.json").write_text(
        json.dumps(
            {
                "title": "STRIPPED_01.jpg",
                "photoTakenTime": {"timestamp": "1778394600"},
                "geoDataExif": {"latitude": 25.033, "longitude": 121.565},
            }
        ),
        encoding="utf-8",
    )

    # 2. Photo WITH EXIF timestamp paired with .supplemental-metadata.json -> EXIF kept, provenance recorded!
    (export_dir / "EXIF_02.jpg").write_bytes(make_jpeg_bytes(b"exif-photo"))
    (export_dir / "EXIF_02.jpg.supplemental-metadata.json").write_text(
        json.dumps(
            {
                "title": "EXIF_02.jpg",
                "photoTakenTime": {"timestamp": "1778300000"},
                "geoData": {"latitude": 24.1477, "longitude": 120.6736},
            }
        ),
        encoding="utf-8",
    )

    # 3. Ambiguous Takeout JSON (unrelated filename pointing to title) -> skipped, never guessed
    (export_dir / "mismatched_mystery.json").write_text(
        json.dumps(
            {
                "title": "EXIF_02.jpg",
                "photoTakenTime": {"timestamp": "1700000000"},
            }
        ),
        encoding="utf-8",
    )

    # Copy-only import into staging AND record in import_runs DB
    staging_root = tmp_path / "staging"
    before_export = snapshot_directory(export_dir)
    imp = import_folder(
        export_dir,
        staging_root,
        label="GooglePhotos",
        verify_sha256=True,
        db_path=temp_db_path,
    )
    assert imp.import_run_id is not None
    assert imp.files_copied == 5
    assert snapshot_directory(export_dir) == before_export

    runs = list_import_runs(temp_db_path)
    assert len(runs) == 1
    assert runs[0]["label"] == "GooglePhotos"
    assert runs[0]["status"] == "completed"

    staging_dir = staging_root / "GooglePhotos"
    before_staging = snapshot_directory(staging_dir)

    extractor = FakeMetadataExtractor(
        photo_records={
            "STRIPPED_01.jpg": PhotoMetadataRecord(
                metadata_status="metadata_empty",
                retryable=False,
                width=1200,
                height=800,
                tool_name="exiftool",
                tool_version="13.55-fake",
                extracted_at="2026-12-09T00:00:00Z",
            ),
            "EXIF_02.jpg": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_raw="2026:05:10 14:30:00",
                captured_at_local="2026-05-10T14:30:00+08:00",
                captured_at_utc="2026-05-10T06:30:00Z",
                captured_at_source="exif_datetime_original",
                timezone_status="explicit_offset",
                camera_make="FUJIFILM",
                camera_model="X-M5",
                tool_name="exiftool",
                tool_version="13.55-fake",
                extracted_at="2026-12-09T00:00:00Z",
            ),
        }
    )

    source = make_source_config("google-photos-staging", staging_dir, source_type="staging")
    scan_res = scan_source(temp_db_path, source, extractor=extractor)
    assert scan_res.files_processed == 5

    rel_res = build_relations(temp_db_path)
    assert rel_res.takeout_sidecars_upserted == 2
    assert rel_res.takeout_ambiguous_skipped == 1
    assert rel_res.takeout_metadata_applied == 2  # stripped got time+gps; exif_02 got fallback gps

    # Verify staging directory is 100% untouched after relation discovery
    assert snapshot_directory(staging_dir) == before_staging

    with connect_db(temp_db_path, read_only=True) as conn:
        stripped = conn.execute(
            """
            SELECT a.id, pm.captured_at_utc, pm.captured_at_source, pm.timezone_status,
                   pm.gps_latitude, pm.metadata_status
            FROM file_locations fl
            JOIN media_assets a ON a.id = fl.asset_id
            JOIN photo_metadata pm ON pm.asset_id = a.id
            WHERE fl.file_name = 'STRIPPED_01.jpg';
            """
        ).fetchone()
        exif02 = conn.execute(
            """
            SELECT a.id, pm.captured_at_local, pm.captured_at_utc, pm.captured_at_source, pm.gps_latitude
            FROM file_locations fl
            JOIN media_assets a ON a.id = fl.asset_id
            JOIN photo_metadata pm ON pm.asset_id = a.id
            WHERE fl.file_name = 'EXIF_02.jpg';
            """
        ).fetchone()

    assert stripped["captured_at_utc"] == "2026-05-10T06:30:00Z"
    assert stripped["captured_at_source"] == "google_takeout_json"
    assert stripped["timezone_status"] == "utc"
    assert stripped["gps_latitude"] == 25.033
    assert stripped["metadata_status"] == "ok"

    # EXIF_02 kept its higher-priority EXIF timestamp, while picking up missing GPS and provenance
    assert exif02["captured_at_source"] == "exif_datetime_original"
    assert exif02["captured_at_utc"] == "2026-05-10T06:30:00Z"
    assert exif02["gps_latitude"] == 24.1477

    prov = get_asset_provenance(temp_db_path, int(exif02["id"]))
    assert {p["source_kind"] for p in prov} == {"exiftool", "google_takeout_json"}


def test_phase3_all_relations_review_preservation_and_user_overrides(
    tmp_path: Path, temp_db_path: Path
) -> None:
    lib_dir = tmp_path / "full_library"
    (lib_dir / "Camera").mkdir(parents=True)
    (lib_dir / "Exports").mkdir(parents=True)
    (lib_dir / "iPhone").mkdir(parents=True)

    # RAW + JPEG pair + XMP sidecar
    (lib_dir / "Camera" / "DSCF0001.RAF").write_bytes(make_raf_bytes(b"raf-1"))
    (lib_dir / "Camera" / "DSCF0001.JPG").write_bytes(make_jpeg_bytes(b"jpg-1"))
    (lib_dir / "Camera" / "DSCF0001.xmp").write_bytes(make_xmp_bytes())

    # Contradicting timestamp RAW + JPEG pair (must NOT pair!)
    (lib_dir / "Camera" / "DSCF0002.RAF").write_bytes(make_raf_bytes(b"raf-2"))
    (lib_dir / "Camera" / "DSCF0002.JPG").write_bytes(make_jpeg_bytes(b"jpg-2-different-day"))

    # Lightroom edited export matching DSCF0001 in Exports subfolder
    (lib_dir / "Exports" / "DSCF0001-edited.jpg").write_bytes(make_jpeg_bytes(b"lr-export-1"))

    # iPhone Live Photo (ContentIdentifier match) + iPhone edited pair (IMG_E1234.JPG)
    (lib_dir / "iPhone" / "IMG_1234.HEIC").write_bytes(_make_heic_bytes(b"live-heic"))
    (lib_dir / "iPhone" / "IMG_1234.MOV").write_bytes(make_mov_bytes(b"live-mov"))
    (lib_dir / "iPhone" / "IMG_E1234.JPG").write_bytes(make_jpeg_bytes(b"iphone-edited"))

    extractor = FakeMetadataExtractor(
        photo_records={
            "DSCF0001.RAF": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_utc="2026-05-10T06:30:00Z",
                captured_at_local="2026-05-10T14:30:00+08:00",
                timezone_status="explicit_offset",
                camera_make="FUJIFILM",
                camera_model="X-M5",
                gps_latitude=25.033,
                gps_longitude=121.565,
            ),
            "DSCF0001.JPG": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_utc="2026-05-10T06:30:01Z",
                captured_at_local="2026-05-10T14:30:01+08:00",
                timezone_status="explicit_offset",
                camera_make="FUJIFILM",
                camera_model="X-M5",
                gps_latitude=25.033,
                gps_longitude=121.565,
            ),
            "DSCF0002.RAF": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_utc="2026-05-10T06:30:00Z",
                timezone_status="utc",
            ),
            "DSCF0002.JPG": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_utc="2026-06-20T10:00:00Z",  # different date -> must not pair!
                timezone_status="utc",
            ),
            "DSCF0001-edited.jpg": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                captured_at_utc="2026-05-10T06:30:00Z",
                timezone_status="utc",
                software="Adobe Photoshop Lightroom Classic 14.0",
            ),
            "IMG_1234.HEIC": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                camera_make="Apple",
                camera_model="iPhone 16 Pro",
                content_identifier="APPLE-LIVE-999",
            ),
            "IMG_E1234.JPG": PhotoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                camera_make="Apple",
                camera_model="iPhone 16 Pro",
            ),
        },
        video_records={
            "IMG_1234.MOV": VideoMetadataRecord(
                metadata_status="ok",
                retryable=False,
                duration_seconds=2.9,
                video_codec="hevc",
                camera_make="Apple",
                camera_model="iPhone 16 Pro",
                gps_latitude=25.033,
                gps_longitude=121.565,
                content_identifier="APPLE-LIVE-999",
            ),
        },
    )

    source = make_source_config("mac-library", lib_dir, source_type="local_folder")
    scan_source(temp_db_path, source, extractor=extractor)

    rel_sum = build_relations(temp_db_path)
    assert rel_sum.raw_to_jpeg_upserted == 1  # DSCF0001 paired; DSCF0002 rejected by timestamp check
    assert rel_sum.xmp_sidecars_upserted == 1  # DSCF0001.xmp -> DSCF0001.RAF
    assert rel_sum.live_photo_pairs_upserted == 1  # IMG_1234.HEIC -> IMG_1234.MOV
    assert rel_sum.original_to_export_upserted == 2  # IMG_1234->IMG_E1234 AND DSCF0001.RAF->DSCF0001-edited.jpg

    all_rels = list_relations(temp_db_path)
    by_type = {r["relation_type"]: r for r in all_rels}
    assert by_type["raw_to_jpeg"]["confidence"] == 0.95
    assert by_type["sidecar_for"]["to_format"] == "raf"  # preferred RAW over JPG
    assert by_type["live_photo_pair"]["detection_method"] == "apple_content_id"
    assert by_type["live_photo_pair"]["confidence"] == 0.98

    # Confirm one relation and reject another; re-running build_relations MUST preserve both!
    rel_raw = by_type["raw_to_jpeg"]
    rel_live = by_type["live_photo_pair"]
    review_relation(temp_db_path, rel_raw["id"], "confirmed")
    review_relation(temp_db_path, rel_live["id"], "rejected")

    rel_sum2 = build_relations(temp_db_path)
    assert rel_sum2.preserved_reviewed_relations == 2
    confirmed = list_relations(temp_db_path, review_status="confirmed")
    rejected = list_relations(temp_db_path, review_status="rejected")
    assert [r["id"] for r in confirmed] == [rel_raw["id"]]
    assert [r["id"] for r in rejected] == [rel_live["id"]]

    # User override: confirm DSCF0001-edited.jpg as edited_export AND hide GPS on DSCF0001.JPG
    with connect_db(temp_db_path, read_only=True) as conn:
        edited_id = conn.execute(
            "SELECT asset_id FROM file_locations WHERE file_name = 'DSCF0001-edited.jpg';"
        ).fetchone()["asset_id"]
        jpg1_id = conn.execute(
            "SELECT asset_id FROM file_locations WHERE file_name = 'DSCF0001.JPG';"
        ).fetchone()["asset_id"]
        raf1_id = conn.execute(
            "SELECT asset_id FROM file_locations WHERE file_name = 'DSCF0001.RAF';"
        ).fetchone()["asset_id"]

    ov_edit = set_user_override(
        temp_db_path,
        edited_id,
        asset_role="edited_export",
        edit_status="edited",
        captured_at="2026-05-10T14:30:00+08:00",
        reason="confirmed_lightroom_master",
    )
    assert ov_edit.asset_role == "edited_export"
    assert ov_edit.captured_at_utc == "2026-05-10T06:30:00Z"

    set_user_override(temp_db_path, jpg1_id, hide_gps=True, reason="private_home_location")
    assert len(list_user_overrides(temp_db_path)) == 2

    # Re-scan + rebuild relations -> user overrides MUST NOT be overwritten!
    scan_source(temp_db_path, source, extractor=extractor, verify_hashes=True, retry_errors=True)
    build_relations(temp_db_path)

    with connect_db(temp_db_path, read_only=True) as conn:
        edited_asset = conn.execute(
            "SELECT asset_role, edit_status, classification_method FROM media_assets WHERE id = ?;",
            (edited_id,),
        ).fetchone()
        audit_cnt = conn.execute("SELECT COUNT(*) FROM user_override_audit;").fetchone()[0]
    assert (
        edited_asset["asset_role"],
        edited_asset["edit_status"],
        edited_asset["classification_method"],
    ) == ("edited_export", "edited", "user")
    assert audit_cnt == 2

    # Export with --include-gps MUST STILL hide GPS for jpg1_id while showing it for raf1_id!
    csv_path = tmp_path / "gps_check.csv"
    export_inventory_csv(temp_db_path, csv_path, include_gps=True)
    with csv_path.open("r", encoding="utf-8") as fh:
        rows_by_name = {r["file_name"]: r for r in csv.DictReader(fh)}
    assert rows_by_name["DSCF0001.JPG"]["gps_latitude"] == ""
    assert rows_by_name["DSCF0001.RAF"]["gps_latitude"] == "25.033"

    json_path = tmp_path / "gps_check.json"
    jpayload = export_inventory_json(temp_db_path, json_path, include_gps=True)
    assets_by_id = {a["asset_id"]: a for a in jpayload["assets"]}
    assert assets_by_id[jpg1_id]["photo_metadata"]["gps_latitude"] is None
    assert assets_by_id[raf1_id]["photo_metadata"]["gps_latitude"] == 25.033

    # Manual user relation link & analytics snapshot check
    add_user_relation(
        temp_db_path,
        from_asset_id=raf1_id,
        to_asset_id=edited_id,
        relation_type="user_grouped",
        reason="favorite_series",
    )
    analytics = build_analytics_summary(temp_db_path)
    assert analytics["user_overrides_count"] == 2
    assert analytics["relations"]["raw_to_jpeg"]["confirmed"] == 1
    assert analytics["relations"]["live_photo_pair"]["rejected"] == 1
    assert analytics["relations"]["user_grouped"]["confirmed"] == 1

    # Clear override logs audit trail
    assert clear_user_override(temp_db_path, jpg1_id, reason="no_longer_hidden") is True
    assert len(list_user_overrides(temp_db_path)) == 1


def test_phase2_phase3_cli_commands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src_dir = tmp_path / "cli_phase23"
    src_dir.mkdir()
    (src_dir / "DSCF0010.RAF").write_bytes(make_raf_bytes(b"cli-raf"))
    (src_dir / "DSCF0010.JPG").write_bytes(make_jpeg_bytes(b"cli-jpg"))
    (src_dir / "DSCF0010.xmp").write_bytes(make_xmp_bytes())

    db_path = tmp_path / "db" / "cli23.db"
    staging_dir = tmp_path / "staging"
    cfg_file = tmp_path / "sources.json"
    cfg_file.write_text(
        json.dumps(
            {
                "database_path": str(db_path),
                "staging_path": str(staging_dir),
                "output_path": str(tmp_path / "outputs"),
                "backup_path": str(tmp_path / "backups"),
                "sources": [
                    {
                        "id": "xm5-cli",
                        "name": "XM5 CLI",
                        "type": "camera_card",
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
    assert cli_main(["--config", str(cfg_file), "import-folder", str(src_dir), "--label", "CameraBackup"]) == 0
    capsys.readouterr()

    assert cli_main(["--config", str(cfg_file), "imports", "list", "--json"]) == 0
    imp_out = json.loads(capsys.readouterr().out)
    assert len(imp_out["import_runs"]) == 1

    assert cli_main(["--config", str(cfg_file), "scan"]) == 0
    capsys.readouterr()

    assert cli_main(["--config", str(cfg_file), "relations", "build", "--json"]) == 0
    rel_build_out = json.loads(capsys.readouterr().out)
    assert rel_build_out["raw_to_jpeg_upserted"] == 1
    assert rel_build_out["xmp_sidecars_upserted"] == 1

    assert cli_main(["--config", str(cfg_file), "relations", "list", "--json"]) == 0
    rel_list_out = json.loads(capsys.readouterr().out)
    assert len(rel_list_out["relations"]) == 2
    first_rel_id = rel_list_out["relations"][0]["id"]
    from_id = rel_list_out["relations"][0]["from_asset_id"]
    to_id = rel_list_out["relations"][0]["to_asset_id"]

    assert cli_main(["--config", str(cfg_file), "relations", "confirm", str(first_rel_id)]) == 0
    assert (
        cli_main(
            [
                "--config",
                str(cfg_file),
                "relations",
                "link",
                str(from_id),
                str(to_id),
                "--type",
                "user_grouped",
                "--reason",
                "cli_link_test",
            ]
        )
        == 0
    )
    assert (
        cli_main(
            [
                "--config",
                str(cfg_file),
                "review",
                "override",
                "set",
                str(to_id),
                "--role",
                "edited_export",
                "--edit-status",
                "edited",
                "--hide-gps",
                "--reason",
                "cli_override_test",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert cli_main(["--config", str(cfg_file), "review", "override", "list", "--json"]) == 0
    ov_list = json.loads(capsys.readouterr().out)
    assert len(ov_list["overrides"]) == 1
    assert ov_list["overrides"][0]["asset_role"] == "edited_export"

    assert cli_main(["--config", str(cfg_file), "review", "provenance", str(to_id), "--json"]) == 0
    prov_out = json.loads(capsys.readouterr().out)
    assert prov_out["asset_id"] == to_id

    assert cli_main(["--config", str(cfg_file), "review", "override", "clear", str(to_id)]) == 0
