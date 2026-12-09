"""Integration tests for Scanner Engine correctness, deduplication, orphans, and retries."""

from __future__ import annotations

import os
from pathlib import Path

from photography_wrapped.db import connect_db
from photography_wrapped.scanner.scanner import scan_source
from tests.conftest import (
    FakeMetadataExtractor,
    make_jpeg_bytes,
    make_mov_bytes,
    make_mp4_bytes,
    make_raf_bytes,
    make_source_config,
    make_takeout_json_bytes,
    make_xmp_bytes,
)


def test_full_synthetic_fixture_matrix_dedup_unicode_errors_and_idempotency(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "synthetic_library"
    (src_dir / "dup_a").mkdir(parents=True)
    (src_dir / "dup_b").mkdir(parents=True)
    (src_dir / "trip1").mkdir(parents=True)
    (src_dir / "trip2").mkdir(parents=True)
    (src_dir / "台北 2026 📷").mkdir(parents=True)

    # 1. Identical content in two different paths -> 1 unique asset, 2 file locations
    dup_bytes = make_jpeg_bytes(b"exact-duplicate-photo")
    (src_dir / "dup_a" / "copy_one.jpg").write_bytes(dup_bytes)
    (src_dir / "dup_b" / "copy_two.JPG").write_bytes(dup_bytes)

    # 2. Same filename, DIFFERENT content -> 2 unique assets, 2 file locations
    (src_dir / "trip1" / "IMG_0001.JPG").write_bytes(make_jpeg_bytes(b"trip1-photo"))
    (src_dir / "trip2" / "IMG_0001.JPG").write_bytes(make_jpeg_bytes(b"trip2-photo"))

    # 3. RAW + JPEG pair + XMP sidecar + Google Takeout JSON
    (src_dir / "DSCF0001.RAF").write_bytes(make_raf_bytes(b"xm5-raw-1"))
    (src_dir / "DSCF0001.JPG").write_bytes(make_jpeg_bytes(b"xm5-jpg-1"))
    (src_dir / "DSCF0001.xmp").write_bytes(make_xmp_bytes())
    (src_dir / "DSCF0001.JPG.json").write_bytes(make_takeout_json_bytes("DSCF0001.JPG"))

    # 4. Videos (MOV + MP4)
    (src_dir / "clip1.MOV").write_bytes(make_mov_bytes(b"v1"))
    (src_dir / "clip2.mp4").write_bytes(make_mp4_bytes(b"v2"))

    # 5. Unicode / Chinese / spaces / emoji / special characters
    (src_dir / "台北 2026 📷" / "夜市 (1) - 測試 [ok].jpg").write_bytes(
        make_jpeg_bytes(b"unicode-night-market")
    )

    # 6. Hidden & AppleDouble files (must be skipped by default)
    (src_dir / ".hidden.jpg").write_bytes(make_jpeg_bytes(b"hidden"))
    (src_dir / "._DSCF0001.JPG").write_bytes(make_jpeg_bytes(b"appledouble"))

    # 7. Corrupt JPEG (invalid magic bytes; must not crash scan)
    (src_dir / "corrupt.jpg").write_bytes(b"THIS IS NOT A JPEG")

    # 8. Unreadable file (must record permission_denied without aborting scan)
    unreadable = src_dir / "locked.jpg"
    unreadable.write_bytes(make_jpeg_bytes(b"locked"))
    os.chmod(unreadable, 0o000)

    # 9. Symlink (must be skipped)
    os.symlink(src_dir / "DSCF0001.JPG", src_dir / "symlink_alias.jpg")

    try:
        source = make_source_config("test-lib", src_dir, source_type="local_folder")
        extractor = FakeMetadataExtractor()
        first = scan_source(temp_db_path, source, extractor=extractor)

        # Discovered: 2 dup jpg + 2 same-name jpg + 1 raf + 1 jpg + 1 xmp + 1 json + 2 videos + 1 unicode jpg + 1 corrupt + 1 locked = 13
        assert first.files_discovered == 13
        # Processed: 12 readable files (locked.jpg fails with permission_denied)
        assert first.files_processed == 12
        # Unique assets: 12 readable files minus 1 duplicate = 11 unique assets
        assert first.assets_created == 11
        assert first.locations_created == 12
        # Errors: 1 permission_denied + 1 signature_mismatch (corrupt.jpg)
        assert first.errors_count >= 2
        assert first.status == "completed_with_errors"

        with connect_db(temp_db_path, read_only=True) as conn:
            # Verify exact duplicate shares one asset across 2 locations
            dup_rows = conn.execute(
                """
                SELECT asset_id, relative_path
                FROM file_locations
                WHERE relative_path IN ('dup_a/copy_one.jpg', 'dup_b/copy_two.JPG')
                ORDER BY relative_path;
                """
            ).fetchall()
            assert len(dup_rows) == 2
            assert dup_rows[0]["asset_id"] == dup_rows[1]["asset_id"]

            # Verify same filename different content has 2 distinct assets
            same_name_rows = conn.execute(
                """
                SELECT asset_id, relative_path
                FROM file_locations
                WHERE file_name = 'IMG_0001.JPG'
                ORDER BY relative_path;
                """
            ).fetchall()
            assert len(same_name_rows) == 2
            assert same_name_rows[0]["asset_id"] != same_name_rows[1]["asset_id"]

            # Verify JPEG stays jpeg_unclassified and RAF is camera_original
            roles = {
                r["relative_path"]: (r["asset_role"], r["edit_status"])
                for r in conn.execute(
                    """
                    SELECT fl.relative_path, a.asset_role, a.edit_status
                    FROM file_locations fl JOIN media_assets a ON a.id = fl.asset_id;
                    """
                ).fetchall()
            }
            assert roles["DSCF0001.RAF"] == ("camera_original", "original")
            assert roles["DSCF0001.JPG"] == ("jpeg_unclassified", "unknown")
            assert roles["DSCF0001.xmp"] == ("sidecar", "unknown")
            assert roles["DSCF0001.JPG.json"] == ("sidecar", "unknown")
            assert "台北 2026 📷/夜市 (1) - 測試 [ok].jpg" in roles

            # Verify error types recorded
            err_types = {
                r["error_type"]
                for r in conn.execute(
                    "SELECT error_type FROM scan_errors WHERE scan_run_id = ?;",
                    (first.scan_run_id,),
                ).fetchall()
            }
            assert "permission_denied" in err_types
            assert "signature_mismatch" in err_types

        # Second scan (idempotent incremental fast-path): zero duplicate records created
        second = scan_source(temp_db_path, source, extractor=extractor)
        assert second.assets_created == 0
        assert second.locations_created == 0
        assert second.files_skipped_unchanged == 12
    finally:
        os.chmod(unreadable, 0o644)


def test_file_content_change_cleans_unreferenced_orphan_but_preserves_shared_asset(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "orphan_test"
    src_dir.mkdir()

    solo = src_dir / "solo.jpg"
    solo.write_bytes(make_jpeg_bytes(b"solo-v1"))

    shared_bytes = make_jpeg_bytes(b"shared-v1")
    shared1 = src_dir / "shared1.jpg"
    shared2 = src_dir / "shared2.jpg"
    shared1.write_bytes(shared_bytes)
    shared2.write_bytes(shared_bytes)

    source = make_source_config("orphan-src", src_dir)
    first = scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())
    assert first.assets_created == 2
    assert first.locations_created == 3

    with connect_db(temp_db_path, read_only=True) as conn:
        old_solo_id = conn.execute(
            "SELECT asset_id FROM file_locations WHERE relative_path = 'solo.jpg';"
        ).fetchone()["asset_id"]
        old_shared_id = conn.execute(
            "SELECT asset_id FROM file_locations WHERE relative_path = 'shared1.jpg';"
        ).fetchone()["asset_id"]

    # Overwrite solo.jpg (becomes orphan) AND shared1.jpg (shared2 still holds old_shared_id).
    solo.write_bytes(make_jpeg_bytes(b"solo-v2-longer-content"))
    shared1.write_bytes(make_jpeg_bytes(b"shared1-diverged-v2"))

    second = scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())
    assert second.assets_created == 2
    assert second.orphan_assets_cleaned == 1

    with connect_db(temp_db_path, read_only=True) as conn:
        # old_solo_id was orphaned and cleaned up
        assert (
            conn.execute("SELECT 1 FROM media_assets WHERE id = ?;", (old_solo_id,)).fetchone()
            is None
        )
        # old_shared_id is STILL referenced by shared2.jpg so it MUST remain
        assert (
            conn.execute("SELECT 1 FROM media_assets WHERE id = ?;", (old_shared_id,)).fetchone()
            is not None
        )
        total_assets = conn.execute("SELECT COUNT(*) FROM media_assets;").fetchone()[0]
    assert total_assets == 3


def test_user_manual_classification_never_overwritten_by_rescan(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "user_override"
    src_dir.mkdir()
    (src_dir / "final_edit.jpg").write_bytes(make_jpeg_bytes(b"edited-master"))

    source = make_source_config("mac-lib", src_dir)
    scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())

    with connect_db(temp_db_path, read_only=False) as conn:
        conn.execute(
            """
            UPDATE media_assets
            SET asset_role = 'edited_export',
                edit_status = 'edited',
                classification_method = 'user',
                classification_confidence = 1.0,
                classification_reason = 'user_confirmed_final';
            """
        )
        conn.commit()

    # Re-scan with verify_hashes + retry_errors
    scan_source(
        temp_db_path,
        source,
        extractor=FakeMetadataExtractor(),
        verify_hashes=True,
        retry_errors=True,
    )

    with connect_db(temp_db_path, read_only=True) as conn:
        row = conn.execute(
            "SELECT asset_role, edit_status, classification_method, classification_reason FROM media_assets;"
        ).fetchone()
    assert row["asset_role"] == "edited_export"
    assert row["edit_status"] == "edited"
    assert row["classification_method"] == "user"
    assert row["classification_reason"] == "user_confirmed_final"


def test_tool_missing_degrades_gracefully_and_recovers_on_retry(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "missing_tools"
    src_dir.mkdir()
    (src_dir / "photo.jpg").write_bytes(make_jpeg_bytes(b"p1"))
    (src_dir / "clip.mov").write_bytes(make_mov_bytes(b"v1"))

    source = make_source_config("local", src_dir)

    # First scan without exiftool or ffprobe
    first = scan_source(
        temp_db_path,
        source,
        extractor=FakeMetadataExtractor(exiftool_available=False, ffprobe_available=False),
    )
    assert first.assets_created == 2
    assert first.locations_created == 2
    assert first.metadata_errors == 2

    with connect_db(temp_db_path, read_only=True) as conn:
        pm = conn.execute("SELECT metadata_status, retryable FROM photo_metadata;").fetchone()
        vm = conn.execute("SELECT metadata_status, retryable FROM video_metadata;").fetchone()
    assert pm["metadata_status"] == "tool_missing" and pm["retryable"] == 1
    assert vm["metadata_status"] == "tool_missing" and vm["retryable"] == 1

    # Second scan once tools become available + --retry-errors
    second = scan_source(
        temp_db_path,
        source,
        extractor=FakeMetadataExtractor(exiftool_available=True, ffprobe_available=True),
        retry_errors=True,
    )
    assert second.metadata_extracted == 2
    assert second.metadata_errors == 0

    with connect_db(temp_db_path, read_only=True) as conn:
        pm2 = conn.execute(
            "SELECT metadata_status, retryable, camera_model FROM photo_metadata;"
        ).fetchone()
        vm2 = conn.execute(
            "SELECT metadata_status, retryable, video_codec FROM video_metadata;"
        ).fetchone()
    assert pm2["metadata_status"] == "ok" and pm2["retryable"] == 0 and pm2["camera_model"] == "X-M5"
    assert vm2["metadata_status"] == "ok" and vm2["retryable"] == 0 and vm2["video_codec"] == "hevc"


def test_clean_scan_reconciles_deleted_and_restored_file_availability(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "avail_test"
    src_dir.mkdir()
    keep = src_dir / "keep.jpg"
    gone = src_dir / "gone.jpg"
    gone_bytes = make_jpeg_bytes(b"temporary")
    keep.write_bytes(make_jpeg_bytes(b"permanent"))
    gone.write_bytes(gone_bytes)

    source = make_source_config("local", src_dir)
    scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())

    # Remove gone.jpg and run a clean full scan -> marked is_available = 0, asset kept
    gone.unlink()
    res2 = scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())
    assert res2.locations_marked_missing == 1

    with connect_db(temp_db_path, read_only=True) as conn:
        avail = {
            r["relative_path"]: r["is_available"]
            for r in conn.execute("SELECT relative_path, is_available FROM file_locations;").fetchall()
        }
        asset_count = conn.execute("SELECT COUNT(*) FROM media_assets;").fetchone()[0]
    assert avail == {"keep.jpg": 1, "gone.jpg": 0}
    assert asset_count == 2

    # Restore gone.jpg -> marked back to is_available = 1
    gone.write_bytes(gone_bytes)
    scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())
    with connect_db(temp_db_path, read_only=True) as conn:
        is_back = conn.execute(
            "SELECT is_available FROM file_locations WHERE relative_path = 'gone.jpg';"
        ).fetchone()["is_available"]
    assert is_back == 1


def test_verify_hashes_detects_silent_content_change_even_when_size_and_mtime_match(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "verify_hash_test"
    src_dir.mkdir()
    photo = src_dir / "bitrot.jpg"
    photo.write_bytes(make_jpeg_bytes(b"AAAA"))
    orig_st = photo.stat()

    source = make_source_config("local", src_dir)
    scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())

    with connect_db(temp_db_path, read_only=True) as conn:
        old_sha = conn.execute("SELECT sha256 FROM media_assets;").fetchone()["sha256"]

    # Overwrite with SAME length bytes and restore original mtime_ns
    photo.write_bytes(make_jpeg_bytes(b"BBBB"))
    os.utime(photo, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))

    # Incremental fast-path skips unchanged size+mtime
    fast = scan_source(temp_db_path, source, extractor=FakeMetadataExtractor(), verify_hashes=False)
    assert fast.files_skipped_unchanged == 1

    # --verify-hashes recomputes SHA-256, updates asset, and cleans up old orphan
    verified = scan_source(
        temp_db_path, source, extractor=FakeMetadataExtractor(), verify_hashes=True
    )
    assert verified.files_skipped_unchanged == 0
    assert verified.assets_created == 1
    assert verified.orphan_assets_cleaned == 1

    with connect_db(temp_db_path, read_only=True) as conn:
        new_sha = conn.execute("SELECT sha256 FROM media_assets;").fetchone()["sha256"]
    assert new_sha != old_sha

