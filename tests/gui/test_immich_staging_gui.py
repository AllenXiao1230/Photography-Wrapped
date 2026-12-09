"""GUI tests for Import Staging -> Immich Read-Only API Tab (self-signed HTTPS / Cloudflare / sync labels)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.main_window import MainWindow
from tests.integration.test_immich_staging import (
    _make_sample_immich_state,
    start_mock_immich_server,
)


def test_staging_gui_immich_tab_connect_preview_download_scan_and_sync_labels(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    state = _make_sample_immich_state()
    srv, base_url = start_mock_immich_server(state)
    try:
        win, ctx = make_main_window(in_process_workers=True, home_subdir="gui_immich")
        win.navigate_to("staging")
        st = win.staging_page
        st.source_tabs.setCurrentIndex(1)  # Switch to Immich tab
        qapp.processEvents()

        # Fill Immich connection fields (including self-signed toggle)
        st.immich_url_edit.setText(base_url)
        st.immich_key_edit.setText(state.api_key)
        st.immich_insecure_chk.setChecked(True)
        st.immich_label_edit.setText("Immich_2026")
        qapp.processEvents()

        # 1. Test read-only connection & load albums
        conn_res = st.run_immich_test_connection()
        assert conn_res is not None and conn_res["ok"] is True
        assert "唯讀連線成功" in st.immich_conn_lbl.fullText()

        albums = st.load_immich_albums_into_combo()
        assert len(albums) == 1
        assert st.immich_album_combo.count() == 2  # "全部相簿" + "京都 2026"

        # 2. Read-only Preview
        prev = st.run_immich_preview()
        qapp.processEvents()
        assert prev is not None and prev["files_total"] == 3
        assert st.immich_copy_btn.isEnabled()

        # 3. Copy from Immich to Staging via GUI worker
        batch_id = st.start_immich_copy_to_staging()
        qapp.processEvents()
        assert batch_id is not None
        assert st.batches_table.rowCount() == 1
        assert st.batches_table.item(0, 2).text() == "completed"

        # 4. Register staging batch into Sources -> Scan via Scanner GUI
        st.batches_table.selectRow(0)
        qapp.processEvents()
        src_id = st.register_selected_batch_as_source()
        qapp.processEvents()
        assert src_id == "staging-immich_2026"
        assert win.current_page_key() == "scanner"

        win.scanner_page.start_scan()
        qapp.processEvents()

        # 5. Back to Staging -> Sync Immich Favorites & Album labels onto scanned assets!
        win.navigate_to("staging")
        st.batches_table.selectRow(0)
        qapp.processEvents()
        assert st.sync_immich_labels_btn.isEnabled()
        sync_res = st.sync_selected_immich_labels()
        qapp.processEvents()
        assert sync_res is not None
        assert sync_res["matched_assets"] == 3
        assert sync_res["favorites_tagged"] == 2
        assert sync_res["album_tags_applied"] == 2

        # 6. Verify Dashboard reflects the 3 Immich assets!
        win.navigate_to("dashboard")
        qapp.processEvents()
        assert win.dashboard_page.kpi_unique.value_lbl.text() == "3"
    finally:
        srv.shutdown()
        srv.server_close()


def test_staging_gui_immich_metadata_only_zero_download_end_to_end(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    state = _make_sample_immich_state()
    srv, base_url = start_mock_immich_server(state)
    try:
        win, ctx = make_main_window(in_process_workers=True, home_subdir="gui_immich_meta_only")
        win.navigate_to("staging", {"tab": "immich"})
        st = win.staging_page
        assert st.source_tabs.currentIndex() == 1

        st.immich_url_edit.setText(base_url)
        st.immich_key_edit.setText(state.api_key)
        st.immich_insecure_chk.setChecked(True)
        st.immich_label_edit.setText("Immich_Meta_2026")
        qapp.processEvents()

        # Run ZERO-DOWNLOAD metadata-only sync directly from GUI
        ok = st.start_immich_metadata_only_sync()
        qapp.processEvents()
        assert ok is True
        assert "下載照片 0 B" in st.immich_conn_lbl.fullText()

        # Assert ZERO /original downloads happened AND staging dir has zero downloaded files!
        assert not any(path.endswith("/original") for _, path in state.methods_seen)
        assert not ctx.paths.staging_path.exists()

        # Dashboard, Sources, Library, and Insights all reflect the 3 metadata-only assets!
        win.navigate_to("dashboard")
        qapp.processEvents()
        assert win.dashboard_page.kpi_unique.value_lbl.text() == "3"

        win.navigate_to("sources")
        qapp.processEvents()
        assert win.sources_page.table.rowCount() == 1

        win.navigate_to("library")
        qapp.processEvents()
        assert len(win.library_page._items) == 3

        # Also test Local Tab's zero-copy "免複製直接唯讀掃描" button
        local_dir = tmp_path / "direct_local"
        local_dir.mkdir()
        win.navigate_to("staging", {"tab": "local"})
        st.source_dir_edit.setText(str(local_dir))
        st.label_combo.setCurrentText("DirectLocal")
        sid = st.register_local_folder_direct_scan()
        qapp.processEvents()
        assert sid == "direct-directlocal"
        assert win.current_page_key() == "scanner"
    finally:
        srv.shutdown()
        srv.server_close()
