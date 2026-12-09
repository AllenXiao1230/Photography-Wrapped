"""GUI ergonomics tests: sidebar badges & theme toggle, clickable KPIs, auto-slug, collapsible drawers & toast feedback."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication, QLineEdit

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.main_window import MainWindow
from photography_wrapped.gui.pages.sources import SourceEditorDialog
from photography_wrapped.scanner.scanner import scan_source
from photography_wrapped.services.sources_service import add_or_update_source, get_source_config
from tests.conftest import make_jpeg_with_exif


def test_gui_ux_ergonomics_badges_theme_toggle_collapsible_drawers_and_toast(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    win, ctx = make_main_window(in_process_workers=True, home_subdir="ux_ergonomics")

    # 1. Sidebar 1-click theme toggle syncs with SettingsPage combo & fires Toast pill
    assert ctx.theme == "dark"
    win.sidebar.theme_btn.click()
    qapp.processEvents()
    assert ctx.theme == "light"
    assert win.settings_page.theme_combo.currentData() == "light"
    assert not win.status_bar.toast_lbl.isHidden()
    assert "淺色" in win.status_bar.toast_lbl.text()

    win.sidebar.theme_btn.click()
    qapp.processEvents()
    assert ctx.theme == "dark"
    assert win.settings_page.theme_combo.currentData() == "dark"

    # 2. SourceEditorDialog auto-generates clean slug from display name
    dlg = SourceEditorDialog()
    dlg.name_edit.setText("Fujifilm X-M5 SD")
    dlg._on_name_edited(dlg.name_edit.text())
    assert dlg.id_edit.text() == "fujifilm-x-m5-sd"
    dlg.close()

    # 3. Immich tab: advanced CA/CF drawer collapsed by default, toggles cleanly; API key eye toggle works
    win.navigate_to("staging", {"tab": "immich"})
    st = win.staging_page
    assert st.immich_adv_box.isHidden()
    st.immich_adv_toggle_btn.click()
    qapp.processEvents()
    assert not st.immich_adv_box.isHidden()
    assert st.immich_key_edit.echoMode() == QLineEdit.EchoMode.Password
    st._immich_key_eye_btn.click()
    assert st.immich_key_edit.echoMode() == QLineEdit.EchoMode.Normal

    # 4. Seed 2 photos -> verify sidebar live count badges + Dashboard clickable KPI drill-down
    src_dir = tmp_path / "ux_photos"
    src_dir.mkdir()
    for i in (1, 2):
        (src_dir / f"IMG_000{i}.JPG").write_bytes(
            make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original=f"2026:07:0{i} 10:00:00")
        )
    add_or_update_source(
        ctx.paths.db_path,
        source_id="ux-src",
        name="UX Photos",
        source_type="camera_card",
        path=str(src_dir),
    )
    scan_source(ctx.paths.db_path, get_source_config(ctx.paths.db_path, "ux-src"))

    win.navigate_to("dashboard")
    qapp.processEvents()
    assert "(1)" in win.sidebar.buttons["sources"].text()
    assert "(2)" in win.sidebar.buttons["library"].text()

    # Clicking the unclassified KPI card drills straight into Library with advanced filters auto-expanded
    win.dashboard_page.kpi_unclassified.clicked.emit()
    qapp.processEvents()
    assert win.current_page_key() == "library"
    assert not win.library_page.adv_filter_box.isHidden()
    assert "(1)" in win.library_page.adv_filter_btn.text()

    # Resetting filters clears badge count
    win.library_page.reset_filters()
    qapp.processEvents()
    assert "(" not in win.library_page.adv_filter_btn.text()
