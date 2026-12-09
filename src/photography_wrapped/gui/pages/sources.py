"""Page 2: Sources Manager — strictly read-only source CRUD, validation, offline & permission handling."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.config import ConfigError
from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import (
    ElidedLabel,
    copy_to_clipboard,
    format_bytes,
    friendly_source_type,
    reveal_in_finder,
    slugify_identifier,
    tint_status_item,
)
from photography_wrapped.models import VALID_SOURCE_TYPES
from photography_wrapped.services.sources_service import (
    READ_ONLY_GUARANTEE_TEXT,
    add_or_update_source,
    list_sources_with_status,
    set_source_enabled,
    validate_source_readonly,
)


class SourceEditorDialog(QDialog):
    """Modal dialog to add or edit a strictly read-only source entry."""

    def __init__(
        self,
        *,
        existing: dict[str, Any] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("編輯素材來源" if existing else "新增唯讀素材來源")
        self.setMinimumWidth(520)

        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        banner = QLabel(READ_ONLY_GUARANTEE_TEXT)
        banner.setObjectName("ReadOnlyBanner")
        lay.addWidget(banner)

        self._id_manually_edited = bool(existing)
        form = QFormLayout()
        self.id_edit = QLineEdit(str(existing["id"]) if existing else "")
        self.id_edit.setPlaceholderText("自動產生（也可自訂，如 xm5-sd、mac-photos）")
        if existing:
            self.id_edit.setReadOnly(True)
        else:
            self.id_edit.textEdited.connect(self._on_id_manually_edited)
        form.addRow("來源 ID：", self.id_edit)

        self.name_edit = QLineEdit(str(existing["name"]) if existing else "")
        self.name_edit.setPlaceholderText("例如：Fujifilm X-M5 SD 卡（選資料夾會自動帶入）")
        if not existing:
            self.name_edit.textEdited.connect(self._on_name_edited)
        form.addRow("顯示名稱：", self.name_edit)

        self.type_combo = QComboBox()
        for t in sorted(VALID_SOURCE_TYPES):
            self.type_combo.addItem(f"{friendly_source_type(t)} ({t})", t)
        if existing and existing.get("source_type") in VALID_SOURCE_TYPES:
            idx = self.type_combo.findData(str(existing["source_type"]))
            if idx >= 0:
                self.type_combo.setCurrentIndex(idx)
        form.addRow("來源類型：", self.type_combo)

        path_row = QHBoxLayout()
        self.path_edit = QLineEdit(str(existing["configured_path"]) if existing else "")
        self.path_edit.setPlaceholderText("請點擊右側按鈕選擇資料夾或外接碟位置")
        browse_btn = QPushButton("選擇資料夾…")
        browse_btn.clicked.connect(self._browse_folder)
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse_btn)
        form.addRow("資料夾路徑：", path_row)

        self.include_hidden_chk = QCheckBox("包含隱藏檔（預設關閉；永遠略過 ._ 與系統檔）")
        self.include_hidden_chk.setChecked(bool(existing.get("include_hidden")) if existing else False)
        form.addRow("", self.include_hidden_chk)

        # Immutable safety locks displayed transparently to user
        self.ro_chk = QCheckBox("嚴格唯讀模式 (read_only = true，鎖定不可關閉)")
        self.ro_chk.setChecked(True)
        self.ro_chk.setEnabled(False)
        form.addRow("", self.ro_chk)

        self.sym_chk = QCheckBox("拒絕跟隨符號連結 (follow_symlinks = false，鎖定不可開啟)")
        self.sym_chk.setChecked(True)
        self.sym_chk.setEnabled(False)
        form.addRow("", self.sym_chk)

        lay.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _on_id_manually_edited(self, text: str) -> None:
        self._id_manually_edited = bool(text.strip())

    def _on_name_edited(self, text: str) -> None:
        if not self._id_manually_edited and not self.id_edit.isReadOnly():
            self.id_edit.setText(slugify_identifier(text, fallback="source"))

    def _browse_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "選擇唯讀素材來源資料夾", self.path_edit.text() or ""
        )
        if chosen:
            self.path_edit.setText(chosen)
            folder_name = Path(chosen).name
            if folder_name and not self.name_edit.text().strip():
                self.name_edit.setText(folder_name)
            if folder_name and not self._id_manually_edited and not self.id_edit.isReadOnly():
                self.id_edit.setText(slugify_identifier(folder_name, fallback="local-source"))

    def values(self) -> dict[str, Any]:
        return {
            "source_id": self.id_edit.text().strip(),
            "name": self.name_edit.text().strip(),
            "source_type": str(self.type_combo.currentData() or self.type_combo.currentText()),
            "path": self.path_edit.text().strip(),
            "include_hidden": self.include_hidden_chk.isChecked(),
        }


class SourcesPage(QWidget):
    """Sources management page — ZERO rename/move/delete actions on any original source."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._sources: list[dict[str, Any]] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(14)

        title = QLabel("素材來源 Sources")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        ro_banner = QLabel(READ_ONLY_GUARANTEE_TEXT)
        ro_banner.setObjectName("ReadOnlyBanner")
        lay.addWidget(ro_banner)

        # Action toolbar (strictly read-only operations on sources)
        toolbar = QHBoxLayout()
        self.add_btn = QPushButton("+ 新增素材來源")
        self.add_btn.setObjectName("PrimaryButton")
        self.add_btn.clicked.connect(self.open_add_dialog)

        self.edit_btn = QPushButton("編輯來源")
        self.edit_btn.clicked.connect(self.open_edit_dialog)

        self.toggle_btn = QPushButton("停用 / 啟用（保留資料庫紀錄）")
        self.toggle_btn.clicked.connect(self.toggle_selected_source)

        self.validate_btn = QPushButton("唯讀檢查 (Validate)")
        self.validate_btn.clicked.connect(self.validate_selected_source)

        self.reauthorize_btn = QPushButton("重新選擇資料夾（權限修復）")
        self.reauthorize_btn.clicked.connect(self.reselect_selected_folder)

        self.reveal_btn = QPushButton("在 Finder 顯示")
        self.reveal_btn.clicked.connect(self._reveal_selected)

        self.copy_path_btn = QPushButton("複製路徑")
        self.copy_path_btn.clicked.connect(self._copy_selected_path)

        self.scan_now_btn = QPushButton("🔍 前往掃描")
        self.scan_now_btn.setObjectName("SuccessButton")
        self.scan_now_btn.setToolTip("前往掃描引擎並預先勾選此來源")
        self.scan_now_btn.clicked.connect(self._go_scan_selected)

        toolbar.addWidget(self.add_btn)
        toolbar.addWidget(self.edit_btn)
        toolbar.addWidget(self.toggle_btn)
        toolbar.addWidget(self.validate_btn)
        toolbar.addWidget(self.reauthorize_btn)
        toolbar.addWidget(self.scan_now_btn)
        toolbar.addStretch(1)
        toolbar.addWidget(self.reveal_btn)
        toolbar.addWidget(self.copy_path_btn)
        lay.addLayout(toolbar)

        # Sources table
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["ID", "名稱", "類型", "狀態", "啟用", "已索引（可用/缺漏）", "卷宗 UUID", "路徑"]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_detail_panel)
        lay.addWidget(self.table, 1)

        # Read-only validation result card
        detail_card = QFrame()
        detail_card.setObjectName("Card")
        dlay = QVBoxLayout(detail_card)
        dlay.setContentsMargins(14, 12, 14, 12)
        dlay.setSpacing(6)
        sec = QLabel("唯讀檢查詳情（絕不建立測試檔、鎖定檔或縮圖）")
        sec.setObjectName("SectionTitle")
        self.detail_path_lbl = ElidedLabel("請先選擇一個來源以檢視詳細狀態")
        self.detail_info_lbl = QLabel("")
        self.detail_info_lbl.setWordWrap(True)
        dlay.addWidget(sec)
        dlay.addWidget(self.detail_path_lbl)
        dlay.addWidget(self.detail_info_lbl)
        lay.addWidget(detail_card)

        self.ctx.worker.data_changed.connect(lambda _: self.refresh())
        self.refresh()

    def refresh(self) -> None:
        prev_id = self._selected_source_id()
        self._sources = list_sources_with_status(self.ctx.paths.db_path, validate_live=True)
        self.table.setRowCount(len(self._sources))
        reselect_row = -1
        for idx, src in enumerate(self._sources):
            if src["id"] == prev_id:
                reselect_row = idx
            val = src.get("validation") or {}
            if val.get("is_placeholder"):
                status_txt, st_lvl = "範例 Placeholder", "muted"
            elif val.get("remote_metadata_only"):
                status_txt, st_lvl = "☁️ 遠端純 Metadata（0 B）", "info"
            elif val.get("offline"):
                status_txt, st_lvl = "⚠ 離線 Offline", "warning"
            elif val.get("available") and val.get("readable"):
                status_txt, st_lvl = "✓ 在線可讀（唯讀）", "ok"
            else:
                status_txt, st_lvl = "✕ 權限不足／不可讀", "error"
            row_vals = [
                src["id"],
                src["name"],
                friendly_source_type(str(src["source_type"])),
                status_txt,
                "啟用" if src["enabled"] else "已停用",
                f"{src['available_files']} / {src['missing_files']}",
                str(src.get("volume_uuid") or "—"),
                src["configured_path"],
            ]
            for c, text in enumerate(row_vals):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                if c == 3:
                    tint_status_item(item, st_lvl)
                self.table.setItem(idx, c, item)
        if reselect_row >= 0:
            self.table.selectRow(reselect_row)
        elif self._sources:
            self.table.selectRow(0)
        self._update_detail_panel()

    def _selected_source(self) -> dict[str, Any] | None:
        row = self.table.currentRow()
        if 0 <= row < len(self._sources):
            return self._sources[row]
        return None

    def _selected_source_id(self) -> str | None:
        src = self._selected_source()
        return str(src["id"]) if src else None

    def _update_detail_panel(self) -> None:
        src = self._selected_source()
        has_sel = src is not None
        for btn in (
            self.edit_btn,
            self.toggle_btn,
            self.validate_btn,
            self.reauthorize_btn,
            self.scan_now_btn,
            self.reveal_btn,
            self.copy_path_btn,
        ):
            btn.setEnabled(has_sel)
        if not src:
            self.detail_path_lbl.setText("尚未設定或選取素材來源")
            self.detail_info_lbl.setText("點擊「+ 新增素材來源」開始加入相機 SD 卡、Mac 資料夾或外接硬碟。")
            return
        self.toggle_btn.setText(
            "停用來源（保留資料庫紀錄）" if src["enabled"] else "重新啟用來源"
        )
        self._render_validation(src["configured_path"], src.get("validation") or {})

    def _render_validation(self, path_str: str, val: dict[str, Any]) -> None:
        self.detail_path_lbl.setText(f"路徑：{path_str}")
        lines = [
            f"存在：{val.get('available')} ｜ 可讀：{val.get('readable')} ｜ 離線：{val.get('offline')}",
            f"可用空間：{format_bytes(val.get('free_bytes'))} / 總空間：{format_bytes(val.get('total_bytes'))} ｜ "
            f"卷宗 UUID：{val.get('volume_uuid') or '—'} ｜ 抽樣項目數：{val.get('sample_entries_count', 0)}",
        ]
        if val.get("errors"):
            lines.append("錯誤：" + "；".join(val["errors"]))
        if val.get("warnings"):
            lines.append("提醒：" + "；".join(val["warnings"]))
        self.detail_info_lbl.setText("\n".join(lines))

    def save_source(
        self,
        *,
        source_id: str,
        name: str,
        source_type: str,
        path: str,
        enabled: bool = True,
        include_hidden: bool = False,
    ) -> dict[str, Any]:
        """Programmatic & UI entry point to add/update a read-only source."""
        res = add_or_update_source(
            self.ctx.paths.db_path,
            source_id=source_id,
            name=name,
            source_type=source_type,
            path=path,
            enabled=enabled,
            include_hidden=include_hidden,
            sources_config_path=self.ctx.paths.sources_config_path,
        )
        self.refresh()
        self.ctx.worker.data_changed.emit("sources")
        return res

    def open_add_dialog(self) -> None:
        dlg = SourceEditorDialog(parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        vals = dlg.values()
        try:
            self.save_source(**vals)
        except ConfigError as exc:
            QMessageBox.warning(self, "來源設定錯誤", str(exc))

    def open_edit_dialog(self) -> None:
        src = self._selected_source()
        if not src:
            return
        dlg = SourceEditorDialog(existing=src, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        vals = dlg.values()
        try:
            self.save_source(enabled=bool(src["enabled"]), **vals)
        except ConfigError as exc:
            QMessageBox.warning(self, "來源設定錯誤", str(exc))

    def toggle_selected_source(self) -> None:
        src = self._selected_source()
        if not src:
            return
        set_source_enabled(
            self.ctx.paths.db_path,
            src["id"],
            not bool(src["enabled"]),
            sources_config_path=self.ctx.paths.sources_config_path,
        )
        self.refresh()
        self.ctx.worker.data_changed.emit("sources")

    def validate_selected_source(self) -> dict[str, Any] | None:
        src = self._selected_source()
        if not src:
            return None
        val = validate_source_readonly(src["configured_path"])
        self._render_validation(src["configured_path"], val)
        return val

    def reselect_selected_folder(self) -> None:
        src = self._selected_source()
        if not src:
            return
        chosen = QFileDialog.getExistingDirectory(
            self, f"重新選擇 {src['name']} 資料夾", src["configured_path"]
        )
        if not chosen:
            return
        self.save_source(
            source_id=src["id"],
            name=src["name"],
            source_type=src["source_type"],
            path=chosen,
            enabled=bool(src["enabled"]),
            include_hidden=bool(src["include_hidden"]),
        )

    def _go_scan_selected(self) -> None:
        src = self._selected_source()
        if not src:
            return
        if str(src["configured_path"]).startswith(("immich://", "http://", "https://")):
            self.ctx.navigate_to("staging", {"tab": "immich"})
        else:
            self.ctx.navigate_to("scanner", {"select_source_id": src["id"]})

    def _reveal_selected(self) -> None:
        src = self._selected_source()
        if src:
            if not reveal_in_finder(src["configured_path"]):
                self.ctx.notify("此來源為遠端或目前未掛載，無法在 Finder 開啟", "warning")

    def _copy_selected_path(self) -> None:
        src = self._selected_source()
        if src:
            copy_to_clipboard(src["configured_path"])
            self.ctx.notify("已複製來源路徑至剪貼簿", "success")
