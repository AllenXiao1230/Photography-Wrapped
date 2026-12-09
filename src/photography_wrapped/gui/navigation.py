"""Fixed left Sidebar Navigation for all 9 core desktop pages."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

NAV_ITEMS: list[tuple[str, str, str]] = [
    ("dashboard", "1. 總覽 Dashboard", "⌘1"),
    ("sources", "2. 素材來源 Sources", "⌘2"),
    ("staging", "3. 暫存匯入 Staging", "⌘3"),
    ("scanner", "4. 掃描引擎 Scanner", "⌘4"),
    ("library", "5. 媒體庫 Library", "⌘5"),
    ("duplicates", "6. 重複檔案 Duplicates", "⌘6"),
    ("insights", "7. 年度洞察與精選", "⌘7"),
    ("outputs", "8. 輸出中心 Outputs", "⌘8"),
    ("settings", "9. 系統設定 Settings", "⌘9"),
]


class SidebarNav(QFrame):
    """Fixed left sidebar navigation with active highlight and accessible keyboard focus."""

    page_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(226)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 18, 14, 14)
        lay.setSpacing(6)

        title = QLabel("Photography Wrapped")
        title.setObjectName("BrandTitle")
        sub = QLabel("2026 Desktop Studio")
        sub.setObjectName("BrandSubtitle")
        lay.addWidget(title)
        lay.addWidget(sub)

        ro_badge = QLabel("原始素材嚴格唯讀")
        ro_badge.setObjectName("ReadOnlyBanner")
        lay.addSpacing(4)
        lay.addWidget(ro_badge)
        lay.addSpacing(10)

        self.buttons: dict[str, QPushButton] = {}
        for key, label, shortcut_hint in NAV_ITEMS:
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setProperty("page_key", key)
            btn.setProperty("active", False)
            btn.setToolTip(f"{label} ({shortcut_hint})")
            btn.setAccessibleName(label)
            btn.clicked.connect(lambda _checked=False, k=key: self.page_selected.emit(k))
            self.buttons[key] = btn
            lay.addWidget(btn)

        lay.addStretch(1)

        footer = QLabel("100% 本機離線運作\n零自動刪檔・零私密上傳")
        footer.setObjectName("BrandSubtitle")
        lay.addWidget(footer)

    def set_active_page(self, page_key: str) -> None:
        for key, btn in self.buttons.items():
            is_active = key == page_key
            btn.setProperty("active", is_active)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
