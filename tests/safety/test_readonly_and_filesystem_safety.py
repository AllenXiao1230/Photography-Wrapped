"""Mandatory safety baseline tests (Master Plan §17.3 & §19 Task 2)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from photography_wrapped.config import ConfigError, load_config
from photography_wrapped.db import connect_db
from photography_wrapped.ingestion.importer import ImportSafetyError, import_folder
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


def test_scan_is_strictly_readonly_hashes_mtimes_and_file_tree_unchanged(
    tmp_path: Path, temp_db_path: Path
) -> None:
    source_dir = tmp_path / "source_readonly"
    nested = source_dir / "2026" / "台北 📷"
    nested.mkdir(parents=True)
    (nested / "DSCF0001.RAF").write_bytes(make_raf_bytes(b"xm5-raf"))
    (nested / "DSCF0001.JPG").write_bytes(make_jpeg_with_exif())
    (nested / "DSCF0001.xmp").write_bytes(make_xmp_bytes())
    (nested / "CLIP0001.MOV").write_bytes(make_mov_bytes())

    before = snapshot_directory(source_dir)
    source = make_source_config("xm5-sd", source_dir, source_type="camera_card")

    # Use real MetadataExtractor (which invokes real ExifTool if installed) to prove
    # neither Python code nor external metadata tools alter the source directory.
    summary = scan_source(temp_db_path, source, extractor=MetadataExtractor())
    assert summary.files_discovered == 4
    assert summary.files_processed == 4

    after = snapshot_directory(source_dir)
    assert after == before


def test_scan_succeeds_on_os_enforced_readonly_source_directory(
    tmp_path: Path, temp_db_path: Path
) -> None:
    source_dir = tmp_path / "chmod_ro"
    source_dir.mkdir()
    photo = source_dir / "immutable.jpg"
    photo.write_bytes(make_jpeg_with_exif())

    os.chmod(photo, 0o444)
    os.chmod(source_dir, 0o555)
    try:
        source = make_source_config("ro-test", source_dir)
        summary = scan_source(temp_db_path, source, extractor=MetadataExtractor())
        assert summary.files_discovered == 1
        assert summary.files_processed == 1
        assert summary.status == "completed"
    finally:
        os.chmod(source_dir, 0o755)
        os.chmod(photo, 0o644)


def test_symlinks_never_escape_source_root_or_loop(
    tmp_path: Path, temp_db_path: Path
) -> None:
    outside_dir = tmp_path / "outside_secret"
    outside_dir.mkdir()
    secret_file = outside_dir / "secret.jpg"
    secret_file.write_bytes(make_jpeg_bytes(b"outside-secret"))

    source_dir = tmp_path / "source_with_symlinks"
    source_dir.mkdir()
    inside_file = source_dir / "inside.jpg"
    inside_file.write_bytes(make_jpeg_bytes(b"inside-only"))

    # Create file symlink, directory escape symlink, and self-loop symlink.
    os.symlink(secret_file, source_dir / "link_to_secret.jpg")
    os.symlink(outside_dir, source_dir / "link_to_outside_dir")
    os.symlink(source_dir, source_dir / "self_loop_dir")

    before_outside = snapshot_directory(outside_dir)
    source = make_source_config("symlink-test", source_dir)
    summary = scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())

    assert summary.files_discovered == 1
    assert summary.files_processed == 1
    assert summary.assets_created == 1

    with connect_db(temp_db_path, read_only=True) as conn:
        paths = [
            r["relative_path"]
            for r in conn.execute("SELECT relative_path FROM file_locations;").fetchall()
        ]
    assert paths == ["inside.jpg"]
    assert snapshot_directory(outside_dir) == before_outside


def test_unmounted_source_unavailable_preserves_existing_db_records(
    tmp_path: Path, temp_db_path: Path
) -> None:
    drive_dir = tmp_path / "fake_storejet"
    drive_dir.mkdir()
    (drive_dir / "a.jpg").write_bytes(make_jpeg_bytes(b"archive-a"))
    (drive_dir / "b.raf").write_bytes(make_raf_bytes(b"archive-b"))

    source = make_source_config("storejet", drive_dir, source_type="external_drive")
    first = scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())
    assert first.status == "completed"
    assert first.locations_created == 2

    # Simulate external drive being unmounted.
    unmounted_path = tmp_path / "unmounted_storejet_volume"
    unmounted_source = make_source_config("storejet", unmounted_path, source_type="external_drive")
    second = scan_source(temp_db_path, unmounted_source, extractor=FakeMetadataExtractor())
    assert second.status == "source_unavailable"
    assert second.errors_count == 1

    with connect_db(temp_db_path, read_only=True) as conn:
        loc_rows = conn.execute(
            "SELECT relative_path, is_available FROM file_locations WHERE source_id = 'storejet' ORDER BY relative_path;"
        ).fetchall()
        asset_count = conn.execute("SELECT COUNT(*) FROM media_assets;").fetchone()[0]
        err_row = conn.execute(
            "SELECT error_type, retryable FROM scan_errors WHERE scan_run_id = ?;",
            (second.scan_run_id,),
        ).fetchone()

    assert [(r["relative_path"], r["is_available"]) for r in loc_rows] == [
        ("a.jpg", 1),
        ("b.raf", 1),
    ]
    assert asset_count == 2
    assert err_row["error_type"] == "source_unavailable"
    assert err_row["retryable"] == 1


def test_incomplete_directory_discovery_does_not_mark_existing_files_missing(
    tmp_path: Path, temp_db_path: Path
) -> None:
    source_dir = tmp_path / "partial_perm_source"
    dir_a = source_dir / "dir_a"
    dir_b = source_dir / "dir_b"
    dir_a.mkdir(parents=True)
    dir_b.mkdir(parents=True)
    (dir_a / "a.jpg").write_bytes(make_jpeg_bytes(b"a"))
    (dir_b / "b.jpg").write_bytes(make_jpeg_bytes(b"b"))

    source = make_source_config("mac-library", source_dir)
    first = scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())
    assert first.status == "completed"

    # Make dir_b unreadable so traversal is incomplete.
    os.chmod(dir_b, 0o000)
    try:
        second = scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())
        assert second.status == "completed_with_errors"
        assert second.locations_marked_missing == 0

        with connect_db(temp_db_path, read_only=True) as conn:
            avail = {
                r["relative_path"]: r["is_available"]
                for r in conn.execute("SELECT relative_path, is_available FROM file_locations;").fetchall()
            }
        assert avail == {"dir_a/a.jpg": 1, "dir_b/b.jpg": 1}
    finally:
        os.chmod(dir_b, 0o755)


def test_failed_scan_never_marks_source_files_missing(
    tmp_path: Path, temp_db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_dir = tmp_path / "crash_mid_scan"
    source_dir.mkdir()
    (source_dir / "01.jpg").write_bytes(make_jpeg_bytes(b"one"))
    (source_dir / "02.jpg").write_bytes(make_jpeg_bytes(b"two"))

    source = make_source_config("mac-library", source_dir)
    first = scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())
    assert first.status == "completed"

    # Force a fatal exception midway through discovery on a second scan.
    import photography_wrapped.scanner.scanner as scanner_mod

    orig_iter = scanner_mod.iter_discovered_files

    def failing_iter(*args, **kwargs):
        gen = orig_iter(*args, **kwargs)
        yield next(gen)
        raise RuntimeError("simulated disk disconnect mid-scan")

    monkeypatch.setattr(scanner_mod, "iter_discovered_files", failing_iter)

    with pytest.raises(RuntimeError, match="simulated disk disconnect"):
        scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())

    with connect_db(temp_db_path, read_only=True) as conn:
        avail = {
            r["relative_path"]: r["is_available"]
            for r in conn.execute("SELECT relative_path, is_available FROM file_locations;").fetchall()
        }
        latest_run = conn.execute(
            "SELECT status FROM scan_runs ORDER BY id DESC LIMIT 1;"
        ).fetchone()

    assert latest_run["status"] == "failed"
    assert avail == {"01.jpg": 1, "02.jpg": 1}


def test_dry_run_makes_zero_db_or_filesystem_changes(tmp_path: Path) -> None:
    source_dir = tmp_path / "dry_run_src"
    source_dir.mkdir()
    (source_dir / "photo.jpg").write_bytes(make_jpeg_bytes(b"dry"))

    db_path = tmp_path / "never_created.db"
    before_src = snapshot_directory(source_dir)

    source = make_source_config("dry-src", source_dir)
    summary = scan_source(db_path, source, dry_run=True)

    assert summary.dry_run is True
    assert summary.files_discovered == 1
    assert summary.estimated_bytes > 0
    assert not db_path.exists()
    assert snapshot_directory(source_dir) == before_src

    # Also verify dry-run does not alter an already existing DB.
    real_run = scan_source(db_path, source, extractor=FakeMetadataExtractor())
    assert real_run.status == "completed"
    # Force WAL checkpoint by running a read-only check on exact counts and scan_runs count.
    with connect_db(db_path, read_only=True) as conn:
        runs_before = conn.execute("SELECT COUNT(*) FROM scan_runs;").fetchone()[0]
    dry_again = scan_source(db_path, source, dry_run=True)
    assert dry_again.dry_run is True
    with connect_db(db_path, read_only=True) as conn:
        runs_after = conn.execute("SELECT COUNT(*) FROM scan_runs;").fetchone()[0]
    assert runs_after == runs_before


def test_config_rejects_unsafe_read_only_or_follow_symlinks(tmp_path: Path) -> None:
    bad_ro = tmp_path / "bad_ro.json"
    bad_ro.write_text(
        json.dumps(
            {
                "sources": [
                    {
                        "id": "unsafe1",
                        "name": "Unsafe",
                        "type": "local_folder",
                        "path": str(tmp_path),
                        "read_only": False,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="read_only must be true"):
        load_config(bad_ro)

    bad_sym = tmp_path / "bad_sym.json"
    bad_sym.write_text(
        json.dumps(
            {
                "sources": [
                    {
                        "id": "unsafe2",
                        "name": "Unsafe Symlink",
                        "type": "local_folder",
                        "path": str(tmp_path),
                        "follow_symlinks": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="follow_symlinks must be false"):
        load_config(bad_sym)


def test_import_folder_copy_only_collision_protection_and_manifest_excluded_by_scanner(
    tmp_path: Path, temp_db_path: Path
) -> None:
    export_dir = tmp_path / "iphone_export"
    export_dir.mkdir()
    photo_bytes_v1 = make_jpeg_bytes(b"iphone-original-v1")
    src_photo = export_dir / "IMG_1001.JPG"
    src_photo.write_bytes(photo_bytes_v1)

    staging_root = tmp_path / "staging"
    before_export = snapshot_directory(export_dir)

    # Dry-run writes nothing to staging.
    dry = import_folder(export_dir, staging_root, label="iPhone", dry_run=True)
    assert dry.files_copied == 1
    assert not (staging_root / "iPhone").exists()

    # First real copy import.
    res1 = import_folder(export_dir, staging_root, label="iPhone", verify_sha256=True)
    assert res1.files_copied == 1
    assert res1.collisions == 0
    assert res1.errors == 0
    assert res1.manifest_path is not None
    assert Path(res1.manifest_path).exists()
    # Original export folder is completely untouched (copy-only, never moved!).
    assert snapshot_directory(export_dir) == before_export

    dest_file = staging_root / "iPhone" / "IMG_1001.JPG"
    orig_dest_hash = hashlib.sha256(dest_file.read_bytes()).hexdigest()
    assert orig_dest_hash == hashlib.sha256(photo_bytes_v1).hexdigest()

    # Re-importing identical file skips cleanly without overwriting.
    res2 = import_folder(export_dir, staging_root, label="iPhone", verify_sha256=True)
    assert res2.files_copied == 0
    assert res2.files_skipped_duplicate == 1
    assert res2.collisions == 0

    # Collision test: same filename, DIFFERENT content -> MUST NOT overwrite destination!
    export_dir_v2 = tmp_path / "iphone_export_conflict"
    export_dir_v2.mkdir()
    (export_dir_v2 / "IMG_1001.JPG").write_bytes(make_jpeg_bytes(b"DIFFERENT-CONTENT-V2"))
    res3 = import_folder(export_dir_v2, staging_root, label="iPhone", verify_sha256=True)
    assert res3.collisions == 1
    assert res3.files_copied == 0
    assert res3.collision_paths == ["IMG_1001.JPG"]
    # Destination content MUST still be original v1 bytes!
    assert hashlib.sha256(dest_file.read_bytes()).hexdigest() == orig_dest_hash

    # Overlapping source/dest rejected.
    with pytest.raises(ImportSafetyError, match="overlap"):
        import_folder(staging_root / "iPhone", staging_root, label="iPhone")

    # Scanner scanning the staging directory MUST exclude import_manifest_*.json!
    staging_source = make_source_config("iphone-staging", staging_root / "iPhone", source_type="staging")
    scan_res = scan_source(temp_db_path, staging_source, extractor=FakeMetadataExtractor())
    assert scan_res.files_discovered == 1
    with connect_db(temp_db_path, read_only=True) as conn:
        names = [r["file_name"] for r in conn.execute("SELECT file_name FROM file_locations;").fetchall()]
    assert names == ["IMG_1001.JPG"]
