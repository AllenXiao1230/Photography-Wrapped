"""Main Desktop Window combining SidebarNav, 9-page QStackedWidget, and GlobalStatusBar."""

from __future__ import annotations

from typing import Any

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.gui import APP_TITLE
from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.navigation import NAV_ITEMS, SidebarNav
from photography_wrapped.gui.pages.dashboard import DashboardPage
from photography_wrapped.gui.pages.duplicates import DuplicatesPage
from photography_wrapped.gui.pages.insights import InsightsAndPicksPage
from photography_wrapped.gui.pages.library import LibraryPage
from photography_wrapped.gui.pages.output_center import OutputCenterPage
from photography_wrapped.gui.pages.scanner import ScannerPage
from photography_wrapped.gui.pages.settings import SettingsPage
from photography_wrapped.gui.pages.sources import SourcesPage
from photography_wrapped.gui.pages.staging import StagingPage
from photography_wrapped.gui.theme import get_stylesheet
from photography_wrapped.gui.widgets.global_status_bar import GlobalStatusBar
from photography_wrapped.services.dashboard_service import get_dashboard_state


class MainWindow(QMainWindow):
    """Primary macOS Desktop GUI control plane for Photography Wrapped 2026."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle(APP_TITLE)
        self.resize(1320, 840)
        self.setMinimumSize(1024, 680)

        central = QWidget()
        self.setCentralWidget(central)
        root_lay = QVBoxLayout(central)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        body_lay = QHBoxLayout()
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(0)

        self.sidebar = SidebarNav()
        body_lay.addWidget(self.sidebar)

        self.stack = QStackedWidget()
        body_lay.addWidget(self.stack, 1)
        root_lay.addLayout(body_lay, 1)

        self.status_bar = GlobalStatusBar(self.ctx)
        root_lay.addWidget(self.status_bar)

        # Register all 9 pages
        self.pages: dict[str, QWidget] = {}
        self._build_pages()

        self.sidebar.page_selected.connect(lambda key: self.navigate_to(key))
        self.sidebar.theme_toggle_requested.connect(self._toggle_theme)
        self.ctx.navigate_requested.connect(self._on_navigate_requested)
        self.ctx.resume_requested.connect(self._on_resume_requested)
        self.ctx.theme_changed.connect(self.apply_theme)
        self.ctx.worker.data_changed.connect(lambda _: self.refresh_sidebar_badges())

        # Keyboard shortcuts Cmd+1 .. Cmd+9
        self._shortcuts: list[QShortcut] = []
        for idx, (key, _label, _hint) in enumerate(NAV_ITEMS, start=1):
            sc = QShortcut(QKeySequence(f"Ctrl+{idx}"), self)
            sc.activated.connect(lambda k=key: self.navigate_to(k))
            self._shortcuts.append(sc)

        # Quick search shortcut Cmd+F -> jump to Library search box
        self._search_shortcut = QShortcut(QKeySequence("Ctrl+F"), self)
        self._search_shortcut.activated.connect(self._focus_library_search)

        self.apply_theme(self.ctx.theme)
        self.navigate_to("dashboard")

    def _build_pages(self) -> None:
        self.dashboard_page = DashboardPage(self.ctx)
        self.sources_page = SourcesPage(self.ctx)
        self.staging_page = StagingPage(self.ctx)
        self.scanner_page = ScannerPage(self.ctx)
        self.library_page = LibraryPage(self.ctx)
        self.duplicates_page = DuplicatesPage(self.ctx)
        self.insights_page = InsightsAndPicksPage(self.ctx)
        self.output_center_page = OutputCenterPage(self.ctx)
        self.settings_page = SettingsPage(self.ctx)

        page_map: list[tuple[str, QWidget]] = [
            ("dashboard", self.dashboard_page),
            ("sources", self.sources_page),
            ("staging", self.staging_page),
            ("scanner", self.scanner_page),
            ("library", self.library_page),
            ("duplicates", self.duplicates_page),
            ("insights", self.insights_page),
            ("outputs", self.output_center_page),
            ("settings", self.settings_page),
        ]
        for key, widget in page_map:
            self.pages[key] = widget
            self.stack.addWidget(widget)

    def _toggle_theme(self) -> None:
        next_theme = "light" if self.ctx.theme == "dark" else "dark"
        self.ctx.set_theme(next_theme)
        self.ctx.notify(
            "已切換為淺色模式" if next_theme == "light" else "已切換為深色模式",
            "info",
        )

    def _focus_library_search(self) -> None:
        self.navigate_to("library")
        if hasattr(self.library_page, "search_edit"):
            self.library_page.search_edit.setFocus()
            self.library_page.search_edit.selectAll()

    def apply_theme(self, theme: str) -> None:
        self.setStyleSheet(get_stylesheet(theme))
        self.sidebar.set_theme_label(theme)

    def refresh_sidebar_badges(self) -> None:
        try:
            st = get_dashboard_state(self.ctx.paths.db_path)
            ov = st.get("overview") or {}
            self.sidebar.update_badges(
                {
                    "sources": len(st.get("sources") or []),
                    "library": int(ov.get("unique_assets") or 0),
                    "duplicates": int(st.get("unreviewed_duplicates_count") or 0),
                }
            )
        except Exception:
            pass

    def navigate_to(self, page_key: str, params: dict[str, Any] | None = None) -> None:
        widget = self.pages.get(page_key)
        if widget is None:
            return
        self.stack.setCurrentWidget(widget)
        self.sidebar.set_active_page(page_key)
        if params and hasattr(widget, "apply_params"):
            widget.apply_params(params)  # type: ignore[attr-defined]
        elif hasattr(widget, "refresh"):
            widget.refresh()  # type: ignore[attr-defined]
        self.status_bar.refresh_idle_state()
        self.refresh_sidebar_badges()

    def current_page_key(self) -> str:
        cur = self.stack.currentWidget()
        for key, w in self.pages.items():
            if w is cur:
                return key
        return "dashboard"

    def _on_navigate_requested(self, page_key: str, params: object) -> None:
        self.navigate_to(page_key, params if isinstance(params, dict) else None)

    def _on_resume_requested(self, job_type: str, ref: object) -> None:
        info = ref if isinstance(ref, dict) else {}
        if job_type == "scan" and info.get("scan_run_id") and info.get("source_id"):
            self.navigate_to("scanner")
            if len(self.scanner_page._paused_checkpoints) > 1:
                self.scanner_page.resume_latest_paused()
            else:
                self.scanner_page.resume_checkpoint(str(info["source_id"]), int(info["scan_run_id"]))
        elif job_type == "import_staging" and info.get("id"):
            self.navigate_to("staging")
            self.staging_page.launch_staging_batch(int(info["id"]), str(info.get("label", "")))

    def closeEvent(self, event: Any) -> None:  # noqa: N802
        if self.ctx.worker.is_busy():
            reply = QMessageBox.question(
                self,
                "背景任務執行中",
                "目前仍有背景工作執行中。關閉視窗將安全中止目前任務並保留已提交的資料庫紀錄。確定要結束嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.ctx.worker.shutdown()
        event.accept()
