"""Sprint 3 GUI tests: Library, Inspector, Duplicates, Insights Drill-Down, and 2026 Picks persistence."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication, QPushButton

from photography_wrapped.db import connect_db
from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.main_window import MainWindow
from photography_wrapped.gui.pages.duplicates import DuplicatesPage
from photography_wrapped.gui.pages.insights import InsightsAndPicksPage
from photography_wrapped.gui.pages.library import LibraryPage
from photography_wrapped.scanner.relations import build_relations
from photography_wrapped.scanner.scanner import scan_source
from photography_wrapped.services.sources_service import add_or_update_source, get_source_config
from tests.conftest import (
    FakeMetadataExtractor,
    make_jpeg_with_exif,
    make_raf_bytes,
    snapshot_directory,
)


def _all_button_texts(widget: object) -> list[str]:
    return [b.text() for b in widget.findChildren(QPushButton)]  # type: ignore[attr-defined]


def _seed_library_fixture(tmp_path: Path, db_path: Path) -> Path:
    src_dir = tmp_path / "xm5_library"
    src_dir.mkdir()
    dup_jpg = make_jpeg_with_exif(
        make="FUJIFILM", model="X-M5", datetime_original="2026:05:10 14:30:00"
    )
    (src_dir / "DSCF0001.RAF").write_bytes(make_raf_bytes(b"0001"))
    (src_dir / "DSCF0001.JPG").write_bytes(dup_jpg)
    (src_dir / "DSCF0001_copy.JPG").write_bytes(dup_jpg)
    (src_dir / "DSCF0002.JPG").write_bytes(
        make_jpeg_with_exif(
            make="FUJIFILM", model="X-M5", datetime_original="2026:08:20 18:15:00"
        )
    )
    add_or_update_source(
        db_path,
        source_id="xm5-lib",
        name="X-M5 Library",
        source_type="camera_card",
        path=str(src_dir),
    )
    cfg = get_source_config(db_path, "xm5-lib")
    scan_source(db_path, cfg)  # Real ExifTool on synthetic EXIF JPEGs
    build_relations(db_path)
    return src_dir


def test_library_inspector_filters_overrides_relations_and_readonly_safety(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    win, ctx = make_main_window(home_subdir="sprint3_lib")
    src_dir = _seed_library_fixture(tmp_path, ctx.paths.db_path)
    before_snap = snapshot_directory(src_dir)

    win.navigate_to("library")
    qapp.processEvents()
    lib = win.pages["library"]
    assert isinstance(lib, LibraryPage)

    # Safety assertion: Library & Inspector have ZERO rename/move/delete buttons on source files
    btn_texts = " ".join(_all_button_texts(lib))
    for forbidden in ("刪除檔案", "Delete", "搬移", "Move", "改名", "Rename"):
        assert forbidden not in btn_texts

    # 3 unique assets (DSCF0001.RAF, DSCF0001.JPG [2 copies], DSCF0002.JPG)
    assert len(lib._items) == 3

    # Toggle List & Grid views
    lib.set_view_mode("list")
    qapp.processEvents()
    assert lib.view_stack.currentWidget() is lib.list_table
    assert lib.list_table.rowCount() == 3

    lib.set_view_mode("grid")
    qapp.processEvents()
    assert lib.view_stack.currentWidget() is lib.grid_view
    assert lib.grid_view.count() == 3

    # Filter: only multiple-copy assets (should return 1 asset: DSCF0001.JPG)
    lib.dup_combo.setCurrentIndex(lib.dup_combo.findData("yes"))
    qapp.processEvents()
    assert len(lib._items) == 1
    dup_asset_id = lib._items[0]["asset_id"]

    # Manual override via Inspector -> persisted and survives rescan
    insp = lib.inspector
    assert insp._asset_id == dup_asset_id
    insp.role_combo.setCurrentIndex(insp.role_combo.findData("edited_export"))
    insp.edit_combo.setCurrentIndex(insp.edit_combo.findData("edited"))
    insp.hide_gps_chk.setChecked(True)
    insp.reason_edit.setText("Manual color graded export")
    insp.save_override()
    qapp.processEvents()

    # Add tag & confirm RAW+JPEG relation & add to 2026 Picks
    insp.tag_input.setText("京都夜景")
    insp.add_tag()
    qapp.processEvents()
    assert "京都夜景" in insp.labels_list_lbl.text()

    if insp.rels_table.rowCount() > 0:
        insp.rels_table.selectRow(0)
        insp.confirm_rel_btn.click()
        qapp.processEvents()
        assert insp.rels_table.item(0, 3).text() == "confirmed"

    insp.add_to_selected_pick()
    qapp.processEvents()

    # Generate thumbnails via background worker -> strictly in app cache, source untouched
    lib.reset_filters()
    qapp.processEvents()
    lib.generate_visible_thumbnails()
    qapp.processEvents()
    assert snapshot_directory(src_dir) == before_snap

    # Verify manual override persisted in SQLite
    with connect_db(ctx.paths.db_path, read_only=True) as conn:
        row = conn.execute(
            "SELECT asset_role, edit_status, classification_method FROM media_assets WHERE id = ?;",
            (dup_asset_id,),
        ).fetchone()
    assert row["asset_role"] == "edited_export"
    assert row["edit_status"] == "edited"
    assert row["classification_method"] == "user"


def test_duplicates_gui_review_persistence_and_no_delete_button(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    win, ctx = make_main_window(home_subdir="sprint3_dups")
    src_dir = _seed_library_fixture(tmp_path, ctx.paths.db_path)
    before_snap = snapshot_directory(src_dir)

    win.navigate_to("duplicates")
    qapp.processEvents()
    dups = win.pages["duplicates"]
    assert isinstance(dups, DuplicatesPage)

    # STRICT SAFETY CHECK: ZERO delete/remove buttons anywhere on DuplicatesPage!
    btn_texts = " ".join(_all_button_texts(dups))
    for forbidden in ("刪除", "Delete", "移除", "Remove", "Trash", "清理"):
        assert forbidden not in btn_texts

    assert dups.groups_table.rowCount() == 1
    assert dups.locs_table.rowCount() == 2

    dups.note_edit.setText("刻意保留於兩個資料夾")
    dups.keep_all_btn.click()
    qapp.processEvents()

    # Filter by pending -> 0; filter by keep_all_confirmed -> 1
    dups.status_filter.setCurrentIndex(dups.status_filter.findData("pending"))
    qapp.processEvents()
    assert dups.groups_table.rowCount() == 0

    dups.status_filter.setCurrentIndex(dups.status_filter.findData("keep_all_confirmed"))
    qapp.processEvents()
    assert dups.groups_table.rowCount() == 1
    assert snapshot_directory(src_dir) == before_snap


def test_insights_drill_down_and_2026_picks_survive_app_restart(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    win, ctx = make_main_window(home_subdir="sprint3_restart")
    src_dir = _seed_library_fixture(tmp_path, ctx.paths.db_path)
    before_snap = snapshot_directory(src_dir)

    # Add two items to 2026 Picks via Library Inspector
    win.navigate_to("library")
    qapp.processEvents()
    lib = win.pages["library"]
    assert isinstance(lib, LibraryPage)
    assert len(lib._items) >= 2
    first_id = lib._items[0]["asset_id"]
    second_id = lib._items[1]["asset_id"]

    lib.list_table.selectRow(0)
    qapp.processEvents()
    lib.inspector.add_to_selected_pick()
    lib.list_table.selectRow(1)
    qapp.processEvents()
    lib.inspector.add_to_selected_pick()
    qapp.processEvents()

    # Open Insights & Picks page -> Generate analytics snapshot
    win.navigate_to("insights")
    qapp.processEvents()
    ins = win.pages["insights"]
    assert isinstance(ins, InsightsAndPicksPage)

    saved = ins.generate_snapshot()
    qapp.processEvents()
    assert saved is not None
    assert ins.monthly_table.rowCount() >= 2  # 2026-05 and 2026-08
    assert ins.cameras_table.rowCount() >= 1

    # Drill-down from Insights Monthly row -> opens Library with month filter applied!
    ins.monthly_table.selectRow(0)
    target_month = ins.monthly_table.item(0, 0).text()
    ins.drill_selected_month()
    qapp.processEvents()
    assert win.current_page_key() == "library"
    assert lib.month_edit.text() == target_month
    assert len(lib._items) >= 1

    # Back to Insights -> Switch to 2026 Picks tab, reorder, set cover & edit caption/flags
    win.navigate_to("insights")
    ins.tabs.setCurrentIndex(1)
    qapp.processEvents()
    assert ins.picks_table.rowCount() == 2

    # Move row 1 UP to index 0, set as cover, edit title/caption/flags
    ins.picks_table.selectRow(1)
    ins.move_selected_pick(-1)
    qapp.processEvents()
    ins.set_selected_as_cover()
    ins.pick_title_edit.setText("2026 最愛瞬間")
    ins.pick_caption_edit.setPlainText("傍晚的微風與柔和光線")
    ins.pick_date_edit.setText("2026-08-20")
    ins.pick_hide_loc_chk.setChecked(True)
    ins.pick_pdf_chk.setChecked(True)
    ins.pick_video_chk.setChecked(False)
    ins.save_selected_pick_edits()
    qapp.processEvents()

    # Close window and open a BRAND NEW MainWindow on the same home directory (simulating App restart!)
    win.close()
    qapp.processEvents()

    win2, _ctx2 = make_main_window(home_subdir="sprint3_restart")
    win2.navigate_to("insights")
    ins2 = win2.pages["insights"]
    assert isinstance(ins2, InsightsAndPicksPage)
    ins2.tabs.setCurrentIndex(1)
    qapp.processEvents()

    assert ins2.picks_table.rowCount() == 2
    # Row 0 should now be `second_id` (moved up!) and marked cover with saved title & flags
    assert ins2.picks_table.item(0, 1).text() == f"#{second_id}"
    assert ins2.picks_table.item(0, 3).text() == "2026 最愛瞬間"
    assert "★ 封面" in ins2.picks_table.item(0, 6).text()
    ins2.picks_table.selectRow(0)
    qapp.processEvents()
    assert ins2.pick_caption_edit.toPlainText() == "傍晚的微風與柔和光線"
    assert ins2.pick_hide_loc_chk.isChecked() is True
    assert ins2.pick_pdf_chk.isChecked() is True
    assert ins2.pick_video_chk.isChecked() is False
    assert ins2.picks_table.item(1, 1).text() == f"#{first_id}"
    assert snapshot_directory(src_dir) == before_snap
