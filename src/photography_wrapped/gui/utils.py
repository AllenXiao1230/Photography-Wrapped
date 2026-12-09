"""UI formatting helpers, safe Finder/Clipboard utilities, and ElidedLabel."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget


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
    p = Path(path_str).expanduser()
    if not p.exists():
        return False
    if sys.platform == "darwin":
        subprocess.Popen(["/usr/bin/open", "-R", str(p)])
        return True
    return False


def open_folder_in_finder(path_str: str) -> bool:
    """Open an existing folder (or parent folder of a file) in macOS Finder."""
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
    """Compact elevated KPI metric card."""

    def __init__(self, label: str, value: str = "—", hint: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(4)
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
