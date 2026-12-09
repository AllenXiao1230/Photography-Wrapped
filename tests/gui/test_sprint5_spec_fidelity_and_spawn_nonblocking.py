"""Sprint 5 GUI tests: §14.2 Welcome, real spawn non-blocking UI, Inspector provenance/scan_run,
Insights full drill-down, Output Center snapshot_id/privacy_options persistence, safe cache cleanup & real-media check."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication

from photography_wrapped.db import connect_db
from photography_wrapped.exports.export_runs import list_export_runs
from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.main_window import MainWindow
from photography_wrapped.media.thumbnails import generate_asset_thumbnail
from tests.conftest import make_jpeg_with_exif, snapshot_directory


def test_welcome_env_real_spawn_nonblocking_scan_and_inspector_provenance(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    src_dir = tmp_path / "spawn_gui_src"
    src_dir.mkdir()
    for i in range(1, 5):
        (src_dir / f"DSCF0{i:03d}.JPG").write_bytes(
            make_jpeg_with_exif(
                make="FUJIFILM",
                model="X-M5",
                datetime_original=f"2026:05:1{i} 14:30:00",
            )
        )
    before_snap = snapshot_directory(src_dir)

    # IMPORTANT: in_process_workers=False -> runs actual macOS multiprocessing `spawn` child process!
    win, ctx = make_main_window(in_process_workers=False, home_subdir="sprint5_spawn")

    # §14.2 Welcome card shows App local paths & environment readiness
    assert not win.dashboard_page.empty_card.isHidden()
    assert "App 自有路徑" in win.dashboard_page.welcome_env_lbl.text()
    assert "Python" in win.dashboard_page.welcome_env_lbl.text()

    # Add source and launch real spawn worker from Scanner GUI
    win.sources_page.save_source(
        source_id="xm5-spawn",
        name="X-M5 Spawn Test",
        source_type="camera_card",
        path=str(src_dir),
    )
    win.navigate_to("scanner", {"select_source_id": "xm5-spawn"})
    qapp.processEvents()
    win.scanner_page.start_scan()

    # While real worker child process runs, prove GUI stays responsive by switching pages & pumping Qt events
    saw_busy_dashboard_banner = False
    deadline = time.monotonic() + 45.0
    while ctx.worker.is_busy() and time.monotonic() < deadline:
        win.navigate_to("dashboard")
        qapp.processEvents()
        if not win.dashboard_page.in_progress_banner.isHidden():
            saw_busy_dashboard_banner = True
        win.navigate_to("library")
        qapp.processEvents()
        win.navigate_to("scanner")
        qapp.processEvents()
        time.sleep(0.05)

    assert not ctx.worker.is_busy(), "Real spawn worker timed out!"
    qapp.processEvents()
    assert saw_busy_dashboard_banner is True
    assert not win.scanner_page.next_steps_row.isHidden()
    assert "資料庫累計" in win.scanner_page.summary_lbl.text()

    # Verify Inspector displays Scan Run & Provenance (§14.5 & §17.5 #6)
    win.navigate_to("library")
    qapp.processEvents()
    assert len(win.library_page._items) == 4
    prov_txt = win.library_page.inspector.provenance_lbl.text()
    assert "Scan Run #" in prov_txt
    assert "xm5-spawn" in prov_txt
    assert snapshot_directory(src_dir) == before_snap


def test_insights_exposure_cls_drilldown_output_snapshot_binding_cache_clear_and_media_validator(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    src_dir = tmp_path / "sprint5_full_src"
    src_dir.mkdir()
    sample_jpg = src_dir / "DSCF1001.JPG"
    sample_jpg.write_bytes(
        make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original="2026:07:04 16:00:00")
    )
    before_snap = snapshot_directory(src_dir)

    win, ctx = make_main_window(in_process_workers=True, home_subdir="sprint5_full")
    win.sources_page.save_source(
        source_id="xm5-s5",
        name="X-M5 Sprint 5",
        source_type="camera_card",
        path=str(src_dir),
    )
    win.navigate_to("scanner", {"select_source_id": "xm5-s5"})
    win.scanner_page.start_scan()
    qapp.processEvents()

    # 1. Insights: generate snapshot, inspect exposure & classification tables, drill down to Library
    win.navigate_to("insights")
    saved_snap = win.insights_page.generate_snapshot()
    qapp.processEvents()
    assert saved_snap is not None
    assert win.insights_page.exposure_table.rowCount() >= 1  # ISO 400 bucket
    assert win.insights_page.cls_table.rowCount() == 4

    # Drill down on jpeg_unclassified row (row index 3)
    win.insights_page.cls_table.selectRow(3)
    win.insights_page.drill_selected_classification()
    qapp.processEvents()
    assert win.current_page_key() == "library"
    assert win.library_page.role_combo.currentData() == "jpeg_unclassified"
    assert len(win.library_page._items) == 1

    # 2. Output Center: explicitly bind saved analytics_snapshot_id and verify export_runs persistence
    win.navigate_to("outputs")
    qapp.processEvents()
    oc = win.output_center_page
    idx = oc.snapshot_combo.findData(saved_snap["id"])
    assert idx >= 0
    oc.snapshot_combo.setCurrentIndex(idx)
    oc.gps_grid_spin.setValue(0.25)
    qapp.processEvents()
    assert "0.25°" in oc.prerun_preview_lbl.text()

    oc.start_web_wrapped()
    qapp.processEvents()

    runs = list_export_runs(ctx.paths.db_path, export_type="web_wrapped", limit=5)
    assert len(runs) == 1
    assert runs[0]["analytics_snapshot_id"] == saved_snap["id"]
    assert runs[0]["analytics_sha256"] == saved_snap["content_sha256"]
    assert runs[0]["output_checksum_sha256"]
    priv = json.loads(runs[0]["privacy_options_json"])
    assert priv["omit_exact_gps"] is True
    assert priv["gps_grid_deg"] == 0.25

    # 3. Settings: safe App-cache cleanup + single real-media read-only validator
    with connect_db(ctx.paths.db_path, read_only=True) as conn:
        aid = int(conn.execute("SELECT id FROM media_assets LIMIT 1;").fetchone()[0])
    thumb_res = generate_asset_thumbnail(
        ctx.paths.db_path, aid, cache_dir=ctx.paths.cache_dir, variant="thumb_400"
    )
    assert thumb_res["status"] == "ok"
    thumb_file = Path(thumb_res["cache_path"])
    assert thumb_file.is_file()

    win.navigate_to("settings")
    qapp.processEvents()
    cleared = win.settings_page.clear_cache_with_confirm(skip_confirm_for_test=True)
    assert cleared is not None
    assert cleared["files_removed"] == 1
    assert not thumb_file.exists()

    val = win.settings_page.validate_real_media_file(sample_jpg)
    assert val["signature_ok"] is True
    assert val["metadata"]["camera_model"] == "X-M5"
    assert val["read_only"] is True
    assert snapshot_directory(src_dir) == before_snap
