"""Grouped left Sidebar Navigation with live badges, 1-click theme toggle, and keyboard shortcuts."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

NAV_ITEMS: list[tuple[str, str, str]] = [
    ("dashboard", "🏠  總覽 Dashboard", "⌘1"),
    ("sources", "📁  素材來源 Sources", "⌘2"),
    ("staging", "☁️  匯入與 Immich", "⌘3"),
    ("scanner", "🔍  掃描引擎 Scanner", "⌘4"),
    ("library", "🖼️  媒體庫 Library", "⌘5"),
    ("duplicates", "📑  重複檢視 Duplicates", "⌘6"),
    ("insights", "✨  年度洞察與精選", "⌘7"),
    ("outputs", "🎁  輸出中心 Outputs", "⌘8"),
    ("settings", "⚙️  系統設定 Settings", "⌘9"),
]

NAV_GROUPS: list[tuple[str, tuple[str, ...]]] = [
    ("來源與同步", ("dashboard", "sources", "staging", "scanner")),
    ("探索與整理", ("library", "duplicates", "insights")),
    ("產出與系統", ("outputs", "settings")),
]


class SidebarNav(QFrame):
    """Fixed left sidebar navigation with workflow grouping, live count badges, and theme toggle."""

    page_selected = Signal(str)
    theme_toggle_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(238)

        self._base_labels: dict[str, str] = {k: lbl for k, lbl, _ in NAV_ITEMS}
        self._hints: dict[str, str] = {k: hint for k, _, hint in NAV_ITEMS}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 18, 14, 14)
        lay.setSpacing(4)

        title = QLabel("Photography Wrapped")
        title.setObjectName("BrandTitle")
        sub = QLabel("2026 Desktop Studio")
        sub.setObjectName("BrandSubtitle")
        lay.addWidget(title)
        lay.addWidget(sub)

        ro_badge = QLabel("🔒 原始素材嚴格唯讀")
        ro_badge.setObjectName("ReadOnlyBanner")
        ro_badge.setToolTip("本 App 絕不修改、搬移、改名或刪除任何原始照片與影片")
        lay.addSpacing(4)
        lay.addWidget(ro_badge)
        lay.addSpacing(6)

        self.buttons: dict[str, QPushButton] = {}
        for group_idx, (group_title, keys) in enumerate(NAV_GROUPS):
            if group_idx > 0:
                lay.addSpacing(4)
            hdr = QLabel(group_title)
            hdr.setObjectName("NavGroupHeader")
            lay.addWidget(hdr)
            for key in keys:
                label = self._base_labels[key]
                hint = self._hints[key]
                btn = QPushButton(label)
                btn.setObjectName("NavButton")
                btn.setProperty("page_key", key)
                btn.setProperty("active", False)
                btn.setToolTip(f"{label}（快捷鍵 {hint}）")
                btn.setAccessibleName(label)
                btn.clicked.connect(lambda _checked=False, k=key: self.page_selected.emit(k))
                self.buttons[key] = btn
                lay.addWidget(btn)

        lay.addStretch(1)

        self.theme_btn = QPushButton("☀️  切換淺色模式")
        self.theme_btn.setObjectName("GhostButton")
        self.theme_btn.setToolTip("一鍵切換深色 / 淺色高對比介面主題")
        self.theme_btn.clicked.connect(self.theme_toggle_requested.emit)
        lay.addWidget(self.theme_btn)

        footer = QLabel("100% 本機離線運作\n純 Metadata 優先・零自動刪檔")
        footer.setObjectName("BrandSubtitle")
        lay.addWidget(footer)

    def set_theme_label(self, theme: str) -> None:
        if theme == "light":
            self.theme_btn.setText("🌙  切換深色模式")
        else:
            self.theme_btn.setText("☀️  切換淺色模式")

    def set_active_page(self, page_key: str) -> None:
        for key, btn in self.buttons.items():
            is_active = key == page_key
            btn.setProperty("active", is_active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def update_badges(self, counts: dict[str, int]) -> None:
        """Show subtle inline counts next to key pages (e.g. sources, library, duplicates)."""
        for key, btn in self.buttons.items():
            base = self._base_labels[key]
            val = counts.get(key)
            if val is not None and val > 0:
                btn.setText(f"{base}  ({val:,})")
            else:
                btn.setText(base)
