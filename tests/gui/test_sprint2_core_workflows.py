"""Sprint 2 GUI tests: App Shell, Dashboard, Sources, Import Staging, and Scanner."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton

from photography_wrapped.db import connect_db
from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.main_window import MainWindow
from photography_wrapped.scanner.scanner import scan_source
from photography_wrapped.services.sources_service import get_source_config
from photography_wrapped.services.staging_service import create_staging_batch, execute_staging_batch
from photography_wrapped.workers.job_control import JobController, JobEvent
from tests.conftest import (
    FakeMetadataExtractor,
    make_jpeg_bytes,
    make_jpeg_with_exif,
    make_takeout_json_bytes,
    snapshot_directory,
)


def _all_button_texts(widget: object) -> list[str]:
    return [b.text() for b in widget.findChildren(QPushButton)]  # type: ignore[attr-defined]


def test_gui_launch_navigation_and_empty_db_dashboard(
    qapp: QApplication,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    win, _ctx = make_main_window()

    # Empty DB must show onboarding card and hide KPI cards (zero fake metrics)
    assert win.current_page_key() == "dashboard"
    assert not win.dashboard_page.empty_card.isHidden()
    assert win.dashboard_page.kpi_container.isHidden()
    assert win.status_bar.isVisible()

    # Sidebar navigation switches through all 9 pages while keeping GlobalStatusBar visible
    for key in ("sources", "staging", "scanner", "library", "duplicates", "insights", "outputs", "settings", "dashboard"):
        win.sidebar.buttons[key].click()
        qapp.processEvents()
        assert win.current_page_key() == key
        assert win.status_bar.isVisible()


def test_sources_gui_add_validate_offline_disable_and_readonly_safety(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    src_dir = tmp_path / "xm5_sd_gui"
    src_dir.mkdir()
    (src_dir / "DSCF0001.JPG").write_bytes(make_jpeg_with_exif())
    before_snap = snapshot_directory(src_dir)

    win, ctx = make_main_window()
    win.navigate_to("sources")
    qapp.processEvents()

    # Safety assertion: Sources page has ZERO destructive rename/move/delete buttons
    btn_texts = " ".join(_all_button_texts(win.sources_page))
    for forbidden in ("刪除", "Delete", "搬移", "Move", "改名", "Rename"):
        assert forbidden not in btn_texts

    # Add valid source + offline source
    win.sources_page.save_source(
        source_id="xm5-sd",
        name="X-M5 SD",
        source_type="camera_card",
        path=str(src_dir),
    )
    win.sources_page.save_source(
        source_id="offline-hdd",
        name="StoreJet Offline",
        source_type="external_drive",
        path=str(tmp_path / "not_mounted_drive"),
    )
    qapp.processEvents()

    assert win.sources_page.table.rowCount() == 2
    # Select xm5-sd (sorted by id: offline-hdd is row 0, xm5-sd is row 1)
    win.sources_page.table.selectRow(1)
    qapp.processEvents()
    val = win.sources_page.validate_selected_source()
    assert val is not None and val["available"] is True and val["readable"] is True
    assert snapshot_directory(src_dir) == before_snap

    # Scan xm5-sd via Scanner GUI, then disable source and confirm DB records stay intact
    win.navigate_to("scanner", {"select_source_id": "xm5-sd"})
    qapp.processEvents()
    win.scanner_page.start_scan()
    qapp.processEvents()

    win.navigate_to("sources")
    win.sources_page.table.selectRow(1)
    win.sources_page.toggle_selected_source()
    qapp.processEvents()

    with connect_db(ctx.paths.db_path, read_only=True) as conn:
        en = conn.execute("SELECT enabled FROM sources WHERE id = 'xm5-sd';").fetchone()[0]
        cnt = conn.execute(
            "SELECT COUNT(*) FROM file_locations WHERE source_id = 'xm5-sd' AND is_available = 1;"
        ).fetchone()[0]
    assert en == 0
    assert cnt == 1
    assert snapshot_directory(src_dir) == before_snap


def test_staging_gui_preview_copy_collision_resume_cleanup_and_register_source(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    export_dir = tmp_path / "takeout_export"
    export_dir.mkdir()
    (export_dir / "IMG_01.JPG").write_bytes(make_jpeg_bytes(b"t1"))
    (export_dir / "IMG_02.JPG").write_bytes(make_jpeg_bytes(b"t2"))
    (export_dir / "IMG_01.JPG.json").write_bytes(make_takeout_json_bytes("IMG_01.JPG"))
    before_export = snapshot_directory(export_dir)

    win, ctx = make_main_window()
    win.navigate_to("staging")
    qapp.processEvents()

    # Safety: Staging page NEVER offers Move/Delete on source folder
    btn_texts = " ".join(_all_button_texts(win.staging_page))
    assert "Move" not in btn_texts and "搬移" not in btn_texts
    assert "刪除來源" not in btn_texts

    # Pre-create a conflicting file in staging destination
    dest_dir = ctx.paths.staging_path / "GooglePhotos"
    dest_dir.mkdir(parents=True)
    existing_collision = make_jpeg_bytes(b"keep-existing-collision")
    (dest_dir / "IMG_02.JPG").write_bytes(existing_collision)

    # 1. Preview (strictly read-only; zero bytes copied)
    win.staging_page.source_dir_edit.setText(str(export_dir))
    win.staging_page.label_combo.setCurrentText("GooglePhotos")
    preview = win.staging_page.run_preview()
    qapp.processEvents()
    assert preview is not None
    assert preview["files_total"] == 3
    assert preview["collisions_count"] == 1
    assert not (dest_dir / "IMG_01.JPG").exists()
    assert win.staging_page.copy_btn.isEnabled()

    # 2. Explicit Copy to Staging
    batch_id = win.staging_page.start_copy_to_staging()
    qapp.processEvents()
    assert batch_id is not None
    assert (dest_dir / "IMG_01.JPG").is_file()
    assert (dest_dir / "IMG_02.JPG").read_bytes() == existing_collision  # Never overwritten!
    assert snapshot_directory(export_dir) == before_export

    # 3. Register completed staging batch into Sources & navigate straight to Scanner
    win.staging_page.batches_table.selectRow(0)
    src_id = win.staging_page.register_selected_batch_as_source()
    qapp.processEvents()
    assert src_id == "staging-googlephotos"
    assert win.current_page_key() == "scanner"
    assert src_id in win.scanner_page.selected_source_ids()

    # 4. Cancelled incomplete batch -> safe cleanup via Staging GUI removes ONLY App-copied files
    b2 = create_staging_batch(ctx.paths.db_path, export_dir, ctx.paths.staging_path, label="Partial")
    cancel_ctrl = JobController()

    def _cancel_after_one(ev: JobEvent) -> None:
        if ev.event_type == "progress":
            cancel_ctrl.request_cancel()

    cancel_ctrl = JobController(event_callback=_cancel_after_one)
    execute_staging_batch(ctx.paths.db_path, b2["batch_id"], control=cancel_ctrl)

    win.navigate_to("staging")
    qapp.processEvents()
    win.staging_page.batches_table.selectRow(0)  # newest batch (#2)
    qapp.processEvents()
    assert win.staging_page.resume_batch_btn.isEnabled()
    assert win.staging_page.cleanup_batch_btn.isEnabled()

    cleaned = win.staging_page.cleanup_selected_batch(skip_confirm_for_test=True)
    qapp.processEvents()
    assert cleaned is not None and cleaned["status"] == "cleaned_up"
    assert snapshot_directory(export_dir) == before_export


def test_scanner_gui_pause_resume_errors_filter_and_dashboard_sync(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    src_dir = tmp_path / "scan_gui_source"
    src_dir.mkdir()
    (src_dir / "01.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:03:01 10:00:00"))
    (src_dir / "02.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:04:01 11:00:00"))
    (src_dir / "03_bad.jpg").write_bytes(b"corrupt-not-jpeg")
    before_snap = snapshot_directory(src_dir)

    win, ctx = make_main_window()
    win.sources_page.save_source(
        source_id="cam-a",
        name="Camera A",
        source_type="local_folder",
        path=str(src_dir),
    )

    # Create a real paused scan checkpoint after 1 file so GUI Resume flow is verified end-to-end
    src_cfg = get_source_config(ctx.paths.db_path, "cam-a")
    p_ctrl = JobController()

    def _pause_once(ev: JobEvent) -> None:
        if ev.event_type == "progress":
            p_ctrl.request_pause()

    p_ctrl = JobController(event_callback=_pause_once)
    paused = scan_source(ctx.paths.db_path, src_cfg, extractor=FakeMetadataExtractor(), control=p_ctrl)
    assert paused.status == "paused"

    # Dashboard & GlobalStatusBar & Scanner should all detect the paused scan and allow Resume
    win.navigate_to("dashboard")
    qapp.processEvents()
    assert not win.dashboard_page.resume_banner.isHidden()
    assert win.status_bar.resume_btn.isEnabled()

    win.navigate_to("scanner")
    qapp.processEvents()
    assert win.scanner_page.resume_btn.isEnabled()

    # Click Resume via Scanner GUI -> completes remaining files & logs signature error on 03_bad.jpg
    win.scanner_page.resume_latest_paused()
    qapp.processEvents()

    assert win.scanner_page.errors_table.rowCount() >= 1
    # Filter errors by stage = file_type
    idx = win.scanner_page.err_stage_combo.findData("file_type")
    win.scanner_page.err_stage_combo.setCurrentIndex(idx)
    qapp.processEvents()
    assert win.scanner_page.errors_table.rowCount() == 1

    # Dashboard now displays truthful populated KPIs (all 3 files indexed including flagged bad file)
    win.navigate_to("dashboard")
    qapp.processEvents()
    assert win.dashboard_page.empty_card.isHidden()
    assert not win.dashboard_page.kpi_container.isHidden()
    assert win.dashboard_page.kpi_unique.value_lbl.text() == "3"
    assert snapshot_directory(src_dir) == before_snap
