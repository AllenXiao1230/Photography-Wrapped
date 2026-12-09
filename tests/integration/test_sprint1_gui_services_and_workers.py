"""Sprint 1 integration & safety tests for GUI Core services, checkpoints, and spawn workers."""

from __future__ import annotations

from pathlib import Path

import pytest

from photography_wrapped.db import connect_db
from photography_wrapped.ingestion.importer import ImportSafetyError
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.scanner.scanner import list_scan_errors, list_scan_runs, scan_source
from photography_wrapped.services.dashboard_service import get_dashboard_state
from photography_wrapped.services.duplicates_service import (
    list_duplicate_groups,
    set_duplicate_review,
)
from photography_wrapped.services.snapshot_service import (
    create_and_save_snapshot,
    get_analytics_snapshot,
    list_analytics_snapshots,
)
from photography_wrapped.services.sources_service import (
    add_or_update_source,
    get_source_config,
    list_sources_with_status,
    set_source_enabled,
    validate_source_readonly,
)
from photography_wrapped.services.staging_service import (
    cleanup_incomplete_staging_batch,
    create_staging_batch,
    execute_staging_batch,
    get_staging_batch,
    list_staging_batches,
    preview_staging_import,
)
from photography_wrapped.workers.job_control import JobController, JobEvent
from photography_wrapped.workers.scan_worker import run_scan_worker
from photography_wrapped.workers.staging_worker import run_staging_worker
from photography_wrapped.workers.worker_manager import start_background_job
from tests.conftest import (
    FakeMetadataExtractor,
    make_jpeg_bytes,
    make_jpeg_with_exif,
    make_raf_bytes,
    make_source_config,
    make_takeout_json_bytes,
    snapshot_directory,
)


def test_sources_service_crud_readonly_validate_and_disable_preserves_db(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "xm5_card"
    src_dir.mkdir()
    (src_dir / "DSCF0001.RAF").write_bytes(make_raf_bytes(b"0001"))
    (src_dir / "DSCF0001.JPG").write_bytes(make_jpeg_bytes(b"0001"))
    before_snap = snapshot_directory(src_dir)

    cfg_path = tmp_path / "config" / "sources.json"
    row = add_or_update_source(
        temp_db_path,
        source_id="xm5-sd",
        name="Fujifilm X-M5 SD",
        source_type="camera_card",
        path=str(src_dir),
        sources_config_path=cfg_path,
    )
    assert row["id"] == "xm5-sd"
    assert row["read_only"] == 1
    assert row["follow_symlinks"] == 0
    assert row["validation"]["available"] is True
    assert row["validation"]["readable"] is True
    assert row["validation"]["sample_entries_count"] == 2
    assert cfg_path.is_file()

    # Read-only validation leaves source directory 100% untouched
    val = validate_source_readonly(str(src_dir))
    assert val["available"] is True
    assert val["offline"] is False
    assert val["free_bytes"] is not None and val["free_bytes"] >= 0
    assert snapshot_directory(src_dir) == before_snap

    # Offline path validation reports offline without erroring
    offline_val = validate_source_readonly(str(tmp_path / "does_not_exist"))
    assert offline_val["available"] is False
    assert offline_val["offline"] is True
    assert offline_val["errors"]

    # Scan source, then disable it -> existing DB assets & locations are strictly preserved!
    src_cfg = get_source_config(temp_db_path, "xm5-sd")
    res = scan_source(temp_db_path, src_cfg, extractor=FakeMetadataExtractor())
    assert res.status == "completed"
    assert res.assets_created == 2

    disabled = set_source_enabled(
        temp_db_path, "xm5-sd", False, sources_config_path=cfg_path
    )
    assert disabled["enabled"] == 0

    listed = list_sources_with_status(temp_db_path, validate_live=True)
    assert len(listed) == 1
    assert listed[0]["enabled"] is False
    assert listed[0]["available_files"] == 2
    assert listed[0]["unique_assets"] == 2
    assert snapshot_directory(src_dir) == before_snap


def test_staging_service_preview_pause_resume_collision_and_safe_cleanup(
    tmp_path: Path, temp_db_path: Path
) -> None:
    export_dir = tmp_path / "google_takeout"
    export_dir.mkdir()
    (export_dir / "A_001.JPG").write_bytes(make_jpeg_bytes(b"img-1"))
    (export_dir / "A_002.JPG").write_bytes(make_jpeg_bytes(b"img-2"))
    (export_dir / "A_003.JPG").write_bytes(make_jpeg_bytes(b"img-3"))
    (export_dir / "A_001.JPG.json").write_bytes(make_takeout_json_bytes("A_001.JPG"))
    before_export = snapshot_directory(export_dir)

    staging_root = tmp_path / "staging"

    # Pre-seed an existing conflicting file in staging so collision protection is exercised
    dest_dir = staging_root / "GooglePhotos"
    dest_dir.mkdir(parents=True)
    collision_bytes = make_jpeg_bytes(b"DIFFERENT-PREEXISTING-CONTENT")
    (dest_dir / "A_002.JPG").write_bytes(collision_bytes)

    # 1. Read-only preview writes zero bytes to staging or source
    preview = preview_staging_import(export_dir, staging_root, label="GooglePhotos")
    assert preview["files_total"] == 4
    assert preview["media_count"] == 3
    assert preview["sidecar_count"] == 1
    assert preview["collisions_count"] == 1
    assert not (dest_dir / "A_001.JPG").exists()
    assert snapshot_directory(export_dir) == before_export

    # 2. Persist batch and pause after copying 1st file
    created = create_staging_batch(temp_db_path, export_dir, staging_root, label="GooglePhotos")
    batch_id = created["batch_id"]

    seen_events: list[JobEvent] = []
    ctrl = JobController()

    def on_event(ev: JobEvent) -> None:
        seen_events.append(ev)
        if ev.event_type == "progress":
            ctrl.request_pause()

    ctrl = JobController(event_callback=on_event)
    paused_batch = execute_staging_batch(temp_db_path, batch_id, control=ctrl)
    assert paused_batch["status"] == "paused"
    assert paused_batch["files_copied"] == 1
    assert Path(paused_batch["manifest_path"]).is_file()

    # 3. Resume batch to completion -> collision must NOT overwrite pre-existing A_002.JPG
    resumed_batch = execute_staging_batch(temp_db_path, batch_id)
    assert resumed_batch["status"] == "completed_with_collisions"
    assert resumed_batch["files_copied"] == 3  # A_001.JPG, A_001.JPG.json, A_003.JPG
    assert resumed_batch["collisions"] == 1
    assert (dest_dir / "A_002.JPG").read_bytes() == collision_bytes
    assert snapshot_directory(export_dir) == before_export

    # Completed batch cannot be cleaned up
    with pytest.raises(ImportSafetyError, match="僅允許清理未完成或已取消"):
        cleanup_incomplete_staging_batch(
            temp_db_path, batch_id, confirm_destination_root=str(dest_dir)
        )

    # 4. Cancelled batch safe cleanup removes ONLY App-copied files, never pre-existing or source files
    batch2_created = create_staging_batch(temp_db_path, export_dir, staging_root, label="Batch2")
    batch2_id = batch2_created["batch_id"]
    b2_dest = staging_root / "Batch2"
    b2_dest.mkdir(parents=True, exist_ok=True)
    preexisting_unrelated = b2_dest / "KEEP_ME.JPG"
    preexisting_unrelated.write_bytes(make_jpeg_bytes(b"user-existing"))

    cancel_ctrl = JobController()

    def on_b2_event(ev: JobEvent) -> None:
        if ev.event_type == "progress":
            cancel_ctrl.request_cancel()

    cancel_ctrl = JobController(event_callback=on_b2_event)
    cancelled_b2 = execute_staging_batch(temp_db_path, batch2_id, control=cancel_ctrl)
    assert cancelled_b2["status"] == "cancelled"
    assert cancelled_b2["files_copied"] == 1

    # Wrong confirm path rejected
    with pytest.raises(ImportSafetyError, match="確認路徑"):
        cleanup_incomplete_staging_batch(
            temp_db_path, batch2_id, confirm_destination_root=str(tmp_path)
        )

    cleaned = cleanup_incomplete_staging_batch(
        temp_db_path, batch2_id, confirm_destination_root=str(b2_dest)
    )
    assert cleaned["status"] == "cleaned_up"
    assert cleaned["files_removed"] == 1
    assert preexisting_unrelated.is_file()  # Untouched!
    assert snapshot_directory(export_dir) == before_export
    assert len(list_staging_batches(temp_db_path)) == 2
    assert get_staging_batch(temp_db_path, batch2_id)["status"] == "cleaned_up"


def test_scanner_pause_resume_and_cancel_preserve_availability_and_reconcile(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "photos"
    src_dir.mkdir()
    (src_dir / "01_first.jpg").write_bytes(make_jpeg_bytes(b"p1"))
    (src_dir / "02_second.jpg").write_bytes(make_jpeg_bytes(b"p2"))
    (src_dir / "03_third.jpg").write_bytes(make_jpeg_bytes(b"p3"))
    before_snap = snapshot_directory(src_dir)

    source = make_source_config("cam1", src_dir)
    extractor = FakeMetadataExtractor()

    # Initial full scan establishes all 3 locations as available
    init_res = scan_source(temp_db_path, source, extractor=extractor)
    assert init_res.status == "completed"
    assert init_res.assets_created == 3

    # Add a 4th file and delete nothing; pause scan right after 1st file
    (src_dir / "04_fourth.jpg").write_bytes(make_jpeg_bytes(b"p4"))
    pause_ctrl = JobController()

    def pause_after_first(ev: JobEvent) -> None:
        if ev.event_type == "progress":
            pause_ctrl.request_pause()

    pause_ctrl = JobController(event_callback=pause_after_first)
    paused = scan_source(temp_db_path, source, extractor=extractor, control=pause_ctrl)
    assert paused.status == "paused"
    assert paused.files_processed == 1
    assert paused.locations_marked_missing == 0

    # Verify checkpoint recorded as 'paused' and ALL previously indexed files remain available!
    with connect_db(temp_db_path, read_only=True) as conn:
        cp = conn.execute(
            "SELECT * FROM scan_checkpoints WHERE scan_run_id = ?;", (paused.scan_run_id,)
        ).fetchone()
        assert cp is not None
        assert cp["state"] == "paused"
        assert cp["last_relative_path"] == "01_first.jpg"
        avail_cnt = conn.execute(
            "SELECT COUNT(*) FROM file_locations WHERE source_id = 'cam1' AND is_available = 1;"
        ).fetchone()[0]
        assert avail_cnt == 3

    # Resume from paused checkpoint -> finishes cleanly and indexes 04_fourth.jpg without marking 01_first.jpg missing!
    resumed = scan_source(
        temp_db_path,
        source,
        extractor=extractor,
        resume_scan_run_id=paused.scan_run_id,
    )
    assert resumed.status == "completed"
    assert resumed.scan_run_id == paused.scan_run_id
    assert resumed.assets_created == 1
    assert resumed.locations_marked_missing == 0

    with connect_db(temp_db_path, read_only=True) as conn:
        cp2 = conn.execute(
            "SELECT state FROM scan_checkpoints WHERE scan_run_id = ?;", (paused.scan_run_id,)
        ).fetchone()
        assert cp2["state"] == "completed"
        avail_cnt = conn.execute(
            "SELECT COUNT(*) FROM file_locations WHERE source_id = 'cam1' AND is_available = 1;"
        ).fetchone()[0]
        assert avail_cnt == 4

    # Cancel midway also preserves all existing availability and sets control_state='cancelled'
    cancel_ctrl = JobController()

    def cancel_after_first(ev: JobEvent) -> None:
        if ev.event_type == "progress":
            cancel_ctrl.request_cancel()

    cancel_ctrl = JobController(event_callback=cancel_after_first)
    cancelled = scan_source(temp_db_path, source, extractor=extractor, control=cancel_ctrl)
    assert cancelled.status == "cancelled"
    assert cancelled.locations_marked_missing == 0

    runs = list_scan_runs(temp_db_path, source_id="cam1")
    assert runs[0]["effective_status"] == "cancelled"
    assert runs[0]["control_state"] == "cancelled"
    assert list_scan_errors(temp_db_path, source_id="cam1") == []

    # Cleanup added file snapshot check on first 3 files untouched
    assert (src_dir / "01_first.jpg").read_bytes() == make_jpeg_bytes(b"p1")
    assert (src_dir / "02_second.jpg").read_bytes() == make_jpeg_bytes(b"p2")
    assert (src_dir / "03_third.jpg").read_bytes() == make_jpeg_bytes(b"p3")


def test_duplicates_snapshots_dashboard_and_real_spawn_worker(
    tmp_path: Path, temp_db_path: Path
) -> None:
    # 1. Empty DB dashboard must honestly report empty state (zero fake stats)
    empty_state = get_dashboard_state(temp_db_path)
    assert empty_state["is_empty"] is True
    assert empty_state["db_initialized"] is False
    assert empty_state["overview"] is None

    # 2. Populate a source with an exact duplicate pair (using valid EXIF JPEGs for real spawn worker)
    src_dir = tmp_path / "real_spawn_source"
    src_dir.mkdir()
    dup_bytes = make_jpeg_with_exif(make="FUJIFILM", model="X-M5")
    (src_dir / "DSCF0100.JPG").write_bytes(dup_bytes)
    (src_dir / "DSCF0100_copy.JPG").write_bytes(dup_bytes)
    (src_dir / "DSCF0101.JPG").write_bytes(
        make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original="2026:06:15 09:00:00")
    )
    before_snap = snapshot_directory(src_dir)

    apply_migrations(temp_db_path)
    add_or_update_source(
        temp_db_path,
        source_id="spawn-src",
        name="Spawn Test Source",
        source_type="local_folder",
        path=str(src_dir),
    )

    # 3. Execute real multiprocessing `spawn` worker process (isolated OS process & SQLite connection)
    handle = start_background_job(
        job_id="scan-spawn-1",
        job_type="scan",
        title="Spawn Scan",
        target=run_scan_worker,
        args=(str(temp_db_path), ["spawn-src"]),
        kwargs={"run_relations_after": True},
        in_process=False,
    )
    result, error = handle.wait(timeout=60.0)
    events = handle.drain_events()
    assert error is None, f"Spawn worker failed: {error}"
    assert isinstance(result, list) and len(result) == 1
    assert result[0]["status"] == "completed"
    assert result[0]["assets_created"] == 2  # 3 files -> 2 unique assets (1 dup pair)
    assert any(ev.event_type == "progress" for ev in events)
    assert snapshot_directory(src_dir) == before_snap

    # 4. Duplicates review service
    groups = list_duplicate_groups(temp_db_path)
    assert len(groups) == 1
    assert groups[0]["copy_count"] == 2
    assert groups[0]["review_status"] == "pending"

    dup_asset_id = groups[0]["asset_id"]
    updated = set_duplicate_review(
        temp_db_path, dup_asset_id, "keep_all_confirmed", note="Intentionally kept in two folders"
    )
    assert updated["review_status"] == "keep_all_confirmed"
    assert list_duplicate_groups(temp_db_path, review_status="pending") == []
    assert len(list_duplicate_groups(temp_db_path, review_status="keep_all_confirmed")) == 1

    # 5. Analytics snapshot persistence
    saved = create_and_save_snapshot(temp_db_path, year=2026)
    assert saved["id"] >= 1
    assert saved["content_sha256"]
    snaps = list_analytics_snapshots(temp_db_path, year=2026)
    assert len(snaps) == 1
    loaded = get_analytics_snapshot(temp_db_path, saved["id"])
    assert loaded["content_sha256"] == saved["content_sha256"]
    assert loaded["snapshot"]["overview"]["unique_assets"] == 2

    # 6. Populated Dashboard reflects real DB state
    dash = get_dashboard_state(temp_db_path)
    assert dash["is_empty"] is False
    assert dash["overview"]["unique_assets"] == 2
    assert dash["overview"]["physical_files"] == 3
    assert dash["unreviewed_duplicates_count"] == 0
    assert len(dash["sources"]) == 1

    # 7. Also verify staging worker in_process=True mode
    staging_root = tmp_path / "staging_worker_out"
    b = create_staging_batch(temp_db_path, src_dir, staging_root, label="TestStage")
    st_handle = start_background_job(
        job_id="stage-1",
        job_type="import_staging",
        title="Stage Worker",
        target=run_staging_worker,
        args=(str(temp_db_path), b["batch_id"]),
        in_process=True,
    )
    st_res, st_err = st_handle.wait(timeout=15.0)
    assert st_err is None
    assert st_res["status"] == "completed"
    assert st_res["files_copied"] == 3
    assert snapshot_directory(src_dir) == before_snap
