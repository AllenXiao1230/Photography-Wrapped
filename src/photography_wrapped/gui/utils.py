"""UI formatting helpers, semantic labels, safe Finder/Clipboard utilities, ElidedLabel, and interactive KpiCard."""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QSizePolicy,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

# Human-friendly Traditional Chinese display names for canonical domain enums
SOURCE_TYPE_LABELS: dict[str, str] = {
    "camera_card": "相機記憶卡 (SD/CF)",
    "local_folder": "本機資料夾",
    "external_drive": "外接硬碟 / 遠端",
    "staging": "暫存目錄 (Staging)",
}

ASSET_ROLE_LABELS: dict[str, str] = {
    "camera_original": "相機原檔",
    "phone_original": "手機原檔",
    "edited_export": "後製成品",
    "jpeg_unclassified": "待分類 JPEG",
    "downloaded_copy": "下載複本",
    "sidecar": "附屬檔 (Sidecar)",
    "unknown": "未知類型",
}

EDIT_STATUS_LABELS: dict[str, str] = {
    "original": "原始未編修",
    "edited": "已確認成品",
    "possibly_edited": "疑似成品",
    "unknown": "未知狀態",
}

SCAN_STATUS_LABELS: dict[str, str] = {
    "completed": "已完成",
    "running": "進行中",
    "paused": "已暫停",
    "interrupted": "已中斷",
    "cancelled": "已取消",
    "failed": "失敗",
    "completed_with_errors": "完成（含錯誤）",
    "completed_with_collisions": "完成（含衝突）",
    "previewed": "已預覽",
    "cleaned_up": "已清理",
}


def friendly_source_type(source_type: str) -> str:
    return SOURCE_TYPE_LABELS.get(source_type, source_type)


def friendly_asset_role(role: str) -> str:
    return ASSET_ROLE_LABELS.get(role, role)


def friendly_edit_status(status: str) -> str:
    return EDIT_STATUS_LABELS.get(status, status)


def friendly_scan_status(status: str) -> str:
    return SCAN_STATUS_LABELS.get(status, status)


def slugify_identifier(text: str, *, fallback: str = "source") -> str:
    """Turn a user-friendly folder or display name into a clean lowercase slug."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", (text or "").strip().lower()).strip("-._")
    return cleaned[:48] or fallback


def tint_status_item(item: QTableWidgetItem, level: str) -> QTableWidgetItem:
    """Apply high-contrast semantic foreground color to a status cell (works in Dark & Light themes)."""
    palette = {
        "ok": "#34d399",       # emerald
        "info": "#60a5fa",     # sky blue
        "warning": "#f59e0b",  # amber
        "error": "#f87171",    # rose red
        "muted": "#94a3b8",    # slate
    }
    color_hex = palette.get(level)
    if color_hex:
        item.setForeground(QBrush(QColor(color_hex)))
    return item


def format_bytes(num_bytes: int | float | None) -> str:
    if num_bytes is None:
        return "—"
    val = float(num_bytes)
    if val < 0:
        return "—"
    units = ("B", "KB", "MB", "GB", "TB")
    idx = 0
    while val >= 1024.0 and idx < len(units) - 1:
        val /= 1024.0
        idx += 1
    if idx == 0:
        return f"{int(val)} B"
    return f"{val:.1f} {units[idx]}"


def format_eta(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "計算中…"
    sec = int(round(seconds))
    if sec < 60:
        return f"{sec} 秒"
    mins, rem = divmod(sec, 60)
    if mins < 60:
        return f"{mins} 分 {rem} 秒"
    hrs, mins = divmod(mins, 60)
    return f"{hrs} 時 {mins} 分"


def format_percent(rate: float | None) -> str:
    if rate is None:
        return "—"
    return f"{rate * 100:.1f}%"


def reveal_in_finder(path_str: str) -> bool:
    """Strictly read-only reveal in macOS Finder (`open -R`). Never modifies files."""
    if not path_str or path_str.startswith(("immich://", "http://", "https://")):
        return False
    p = Path(path_str).expanduser()
    if not p.exists():
        return False
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", "-R", str(p)])
        return True
    return False


def open_folder_in_finder(path_str: str) -> bool:
    """Open an existing folder (or parent folder of a file) in macOS Finder."""
    if not path_str or path_str.startswith(("immich://", "http://", "https://")):
        return False
    p = Path(path_str).expanduser()
    target = p if p.is_dir() else p.parent
    if not target.exists():
        return False
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", str(target)])
        return True
    return False


def copy_to_clipboard(text: str) -> None:
    app = QApplication.instance()
    if app is not None and hasattr(app, "clipboard"):
        cb = app.clipboard()
        if cb is not None:
            cb.setText(text)


class ElidedLabel(QLabel):
    """QLabel that gracefully elides long filenames/paths while preserving full text in tooltip."""

    def __init__(
        self,
        text: str = "",
        *,
        elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideMiddle,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._full_text = text
        self._elide_mode = elide_mode
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)
        self.setText(text)

    def fullText(self) -> str:
        return self._full_text

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text or ""
        self.setToolTip(self._full_text)
        self._update_elided()

    def resizeEvent(self, event: object) -> None:  # noqa: N802
        super().resizeEvent(event)  # type: ignore[arg-type]
        self._update_elided()

    def _update_elided(self) -> None:
        width = max(40, self.width() - 4)
        fm = QFontMetrics(self.font())
        elided = fm.elidedText(self._full_text, self._elide_mode, width)
        super().setText(elided)


class KpiCard(QFrame):
    """Compact elevated KPI metric card with optional click drill-down."""

    clicked = Signal()

    def __init__(
        self,
        label: str,
        value: str = "—",
        hint: str = "",
        *,
        on_click: Callable[[], None] | None = None,
        click_tooltip: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        self._clickable = on_click is not None
        if self._clickable:
            self.setProperty("clickable", True)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.clicked.connect(on_click)  # type: ignore[arg-type]
            if click_tooltip:
                self.setToolTip(click_tooltip)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 13, 16, 13)
        lay.setSpacing(5)
        self.title_lbl = QLabel(label)
        self.title_lbl.setObjectName("KpiLabel")
        self.value_lbl = QLabel(value)
        self.value_lbl.setObjectName("KpiValue")
        self.hint_lbl = QLabel(hint)
        self.hint_lbl.setObjectName("KpiLabel")
        self.hint_lbl.setWordWrap(True)
        lay.addWidget(self.title_lbl)
        lay.addWidget(self.value_lbl)
        lay.addWidget(self.hint_lbl)

    def set_metric(self, value: str, hint: str = "") -> None:
        self.value_lbl.setText(value)
        self.hint_lbl.setText(hint)

    def mouseReleaseEvent(self, event: object) -> None:  # noqa: N802
        if self._clickable:
            self.clicked.emit()
        super().mouseReleaseEvent(event)  # type: ignore[arg-type]
