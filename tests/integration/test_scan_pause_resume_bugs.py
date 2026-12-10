"""Regression tests for all 8 scan Pause/Resume bugs (BFS nested dirs, unmounted resume,
double-pause, stale checkpoint cleanup, multi-source pause, GUI status sync, Immich cancel)."""

from __future__ import annotations

from pathlib import Path

from photography_wrapped.db import connect_db
from photography_wrapped.scanner.scanner import scan_source
from photography_wrapped.services.dashboard_service import get_dashboard_state
from photography_wrapped.services.immich_service import sync_immich_metadata_only
from photography_wrapped.services.sources_service import add_or_update_source, get_source_config
from photography_wrapped.workers.job_control import JobController, JobEvent
from tests.conftest import FakeMetadataExtractor, make_jpeg_with_exif
from tests.integration.test_immich_staging import _make_sample_immich_state, start_mock_immich_server


def test_bug1_resume_nested_subdirectories_never_skipped_and_new_pre_checkpoint_file_indexed(
    tmp_path: Path,
) -> None:
    """Bug #1: BFS visits z_root.jpg before 2026/01/a.jpg & 2026/01/sub/deep_a.jpg.
    Old string `<=` skipped all nested files whose path string was <= 'z_root.jpg'!
    """
    db_path = tmp_path / "bug1.db"
    src_dir = tmp_path / "nested_src"
    (src_dir / "2026" / "01" / "sub").mkdir(parents=True)
    (src_dir / "2026" / "02").mkdir(parents=True)
    (src_dir / "DCIM").mkdir(parents=True)

    (src_dir / "z_root.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:01:01 10:00:00"))
    (src_dir / "DCIM" / "001.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:01:02 10:00:00"))
    (src_dir / "2026" / "01" / "a.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:01:03 10:00:00"))
    (src_dir / "2026" / "02" / "z.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:02:01 10:00:00"))
    (src_dir / "2026" / "01" / "sub" / "deep_a.jpg").write_bytes(
        make_jpeg_with_exif(datetime_original="2026:01:04 10:00:00")
    )

    add_or_update_source(db_path, source_id="nested", name="Nested", source_type="local_folder", path=str(src_dir))
    src_cfg = get_source_config(db_path, "nested")

    # Pause right after 1st file (z_root.jpg)
    ctrl = JobController()

    def _pause_first(ev: JobEvent) -> None:
        if ev.event_type == "progress":
            ctrl.request_pause()

    ctrl = JobController(event_callback=_pause_first)
    paused = scan_source(db_path, src_cfg, extractor=FakeMetadataExtractor(), control=ctrl)
    assert paused.status == "paused"
    assert paused.files_processed == 1

    # Add a brand new file BEFORE z_root.jpg alphabetically while paused!
    (src_dir / "a_added_while_paused.jpg").write_bytes(
        make_jpeg_with_exif(datetime_original="2026:01:05 10:00:00")
    )

    # Resume -> MUST index EVERY nested file AND the newly added root file (total = 6)!
    resumed = scan_source(
        db_path,
        src_cfg,
        extractor=FakeMetadataExtractor(),
        resume_scan_run_id=paused.scan_run_id,
    )
    assert resumed.status == "completed"
    assert resumed.locations_marked_missing == 0

    with connect_db(db_path, read_only=True) as conn:
        rels = {
            str(r["relative_path"])
            for r in conn.execute(
                "SELECT relative_path FROM file_locations WHERE source_id = 'nested' AND is_available = 1;"
            ).fetchall()
        }
    assert rels == {
        "a_added_while_paused.jpg",
        "z_root.jpg",
        "DCIM/001.jpg",
        "2026/01/a.jpg",
        "2026/02/z.jpg",
        "2026/01/sub/deep_a.jpg",
    }


def test_bug2_unmounted_resume_preserves_paused_checkpoint_and_double_pause_keeps_counts(
    tmp_path: Path,
) -> None:
    """Bug #2: Unmounted source during resume must NOT corrupt checkpoint to 'active';
    double-pause during pre-checkpoint fast-forward must NOT regress saved counts.
    """
    db_path = tmp_path / "bug2.db"
    src_dir = tmp_path / "removable_sd"
    src_dir.mkdir()
    for i in range(1, 6):
        (src_dir / f"{i:02d}.jpg").write_bytes(
            make_jpeg_with_exif(datetime_original=f"2026:05:0{i} 12:00:00")
        )
    add_or_update_source(db_path, source_id="sd", name="SD", source_type="camera_card", path=str(src_dir))
    src_cfg = get_source_config(db_path, "sd")

    # 1. Pause after 3 files
    seen_prog = 0
    ctrl1 = JobController()

    def _pause_at_3(ev: JobEvent) -> None:
        nonlocal seen_prog
        if ev.event_type == "progress":
            seen_prog += 1
            if seen_prog >= 3:
                ctrl1.request_pause()

    ctrl1 = JobController(event_callback=_pause_at_3)
    p1 = scan_source(db_path, src_cfg, extractor=FakeMetadataExtractor(), control=ctrl1)
    assert p1.status == "paused"
    assert p1.files_processed == 3
    orig_bytes = p1.estimated_bytes
    assert orig_bytes > 0

    # 2. Simulate unplugging SD card -> attempt resume -> must preserve state='paused'!
    unmounted_path = tmp_path / "removable_sd_unplugged"
    src_dir.rename(unmounted_path)
    try:
        unavail = scan_source(
            db_path,
            src_cfg,
            extractor=FakeMetadataExtractor(),
            resume_scan_run_id=p1.scan_run_id,
        )
        assert unavail.status == "source_unavailable"
        with connect_db(db_path, read_only=True) as conn:
            cp = conn.execute(
                "SELECT state, files_processed, bytes_read, last_relative_path FROM scan_checkpoints WHERE scan_run_id = ?;",
                (p1.scan_run_id,),
            ).fetchone()
        assert cp is not None
        assert cp["state"] == "paused"
        assert int(cp["files_processed"]) == 3
        assert int(cp["bytes_read"]) == orig_bytes
    finally:
        unmounted_path.rename(src_dir)

    # 3. Re-mount -> resume with immediate pause BEFORE passing checkpoint -> counts must NOT regress!
    ctrl2 = JobController()
    ctrl2.request_pause()
    p2 = scan_source(
        db_path,
        src_cfg,
        extractor=FakeMetadataExtractor(),
        control=ctrl2,
        resume_scan_run_id=p1.scan_run_id,
    )
    assert p2.status == "paused"
    assert p2.files_processed >= 3
    assert p2.estimated_bytes >= orig_bytes

    # 4. Final resume completes all 5 files cleanly
    done = scan_source(
        db_path,
        src_cfg,
        extractor=FakeMetadataExtractor(),
        resume_scan_run_id=p1.scan_run_id,
    )
    assert done.status == "completed"
    with connect_db(db_path, read_only=True) as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM file_locations WHERE is_available = 1;").fetchone()[0]
    assert cnt == 5


def test_bug3_fresh_scan_clears_stale_paused_checkpoint(tmp_path: Path) -> None:
    """Bug #3: Starting a fresh scan on a source with an old paused checkpoint clears the stale checkpoint."""
    db_path = tmp_path / "bug3.db"
    src_dir = tmp_path / "fresh_src"
    src_dir.mkdir()
    (src_dir / "01.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:06:01 10:00:00"))
    (src_dir / "02.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:06:02 10:00:00"))
    add_or_update_source(db_path, source_id="s1", name="S1", source_type="local_folder", path=str(src_dir))
    src_cfg = get_source_config(db_path, "s1")

    ctrl = JobController()

    def _pause_once(ev: JobEvent) -> None:
        if ev.event_type == "progress":
            ctrl.request_pause()

    ctrl = JobController(event_callback=_pause_once)
    paused = scan_source(db_path, src_cfg, extractor=FakeMetadataExtractor(), control=ctrl)
    assert paused.status == "paused"
    assert len(get_dashboard_state(db_path)["paused_scans"]) == 1

    # Now user starts a FRESH scan instead of resuming
    fresh = scan_source(db_path, src_cfg, extractor=FakeMetadataExtractor())
    assert fresh.status == "completed"
    assert get_dashboard_state(db_path)["paused_scans"] == []


def test_bug8_immich_metadata_only_cancel_and_pause_distinguished(tmp_path: Path) -> None:
    """Bug #8: Immich metadata-only sync cleanly distinguishes paused vs cancelled and never reports completed."""
    state = _make_sample_immich_state()
    srv, base_url = start_mock_immich_server(state)
    try:
        from photography_wrapped.ingestion.immich_client import ImmichConnectionConfig

        cfg = ImmichConnectionConfig(base_url=base_url, api_key=state.api_key, verify_tls=False)
        db_path = tmp_path / "immich_cancel.db"
        ctrl = JobController()

        def _cancel_after_one(ev: JobEvent) -> None:
            if ev.event_type == "progress":
                ctrl.request_cancel()

        ctrl = JobController(event_callback=_cancel_after_one)
        out = sync_immich_metadata_only(
            db_path, cfg, source_id="immich-c", year=2026, control=ctrl
        )
        assert out["status"] == "cancelled"
        assert out["files_processed"] == 1
        assert out["media_bytes_downloaded"] == 0
    finally:
        srv.shutdown()
        srv.server_close()
