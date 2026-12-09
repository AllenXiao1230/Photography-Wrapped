"""Page 3: Import Staging — copy-only preview, copy to staging, progress/cancel/resume, and safe cleanup."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import (
    ElidedLabel,
    format_bytes,
    format_eta,
    open_folder_in_finder,
)
from photography_wrapped.ingestion.importer import ImportSafetyError
from photography_wrapped.services.sources_service import add_or_update_source
from photography_wrapped.services.staging_service import (
    cleanup_incomplete_staging_batch,
    create_staging_batch,
    get_staging_batch,
    list_staging_batches,
    preview_staging_import,
)
from photography_wrapped.workers.job_control import JobEvent
from photography_wrapped.workers.staging_worker import run_staging_worker


class StagingPage(QWidget):
    """Copy-only Import Staging page for iPhone exports and Google Takeout folders.

    NEVER offers Move or Delete on original export folders.
    """

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._last_preview: dict[str, Any] | None = None
        self._batches: list[dict[str, Any]] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        title = QLabel("暫存匯入 Import Staging")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        banner = QLabel(
            "僅限複製（Copy-Only）：絕不搬移或刪除您的原始 iPhone 匯出或 Google Takeout 資料夾；同名異檔絕不覆蓋。"
        )
        banner.setObjectName("ReadOnlyBanner")
        lay.addWidget(banner)

        # Step 1: Select export folder & label
        step1 = QFrame()
        step1.setObjectName("Card")
        s1_lay = QVBoxLayout(step1)
        s1_lay.setContentsMargins(14, 12, 14, 12)
        s1_lay.setSpacing(8)

        row1 = QHBoxLayout()
        row1.addWidget(QLabel("來源匯出資料夾："))
        self.source_dir_edit = QLineEdit()
        self.source_dir_edit.setPlaceholderText("選擇已匯出的 iPhone 資料夾或已解壓的 Google Takeout 資料夾")
        browse_btn = QPushButton("選擇資料夾…")
        browse_btn.clicked.connect(self._browse_source_dir)
        row1.addWidget(self.source_dir_edit, 1)
        row1.addWidget(browse_btn)
        s1_lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Staging 標籤："))
        self.label_combo = QComboBox()
        self.label_combo.setEditable(True)
        self.label_combo.addItems(["iPhone", "GooglePhotos", "Takeout_2026"])
        self.verify_sha_chk = QCheckBox("複製後驗證 SHA-256（強烈建議開啟）")
        self.verify_sha_chk.setChecked(True)
        self.preview_btn = QPushButton("1. 唯讀預覽 (Preview)")
        self.preview_btn.clicked.connect(self.run_preview)
        self.copy_btn = QPushButton("2. 開始複製至 Staging (Copy to Staging)")
        self.copy_btn.setObjectName("PrimaryButton")
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self.start_copy_to_staging)

        row2.addWidget(self.label_combo)
        row2.addWidget(self.verify_sha_chk)
        row2.addStretch(1)
        row2.addWidget(self.preview_btn)
        row2.addWidget(self.copy_btn)
        s1_lay.addLayout(row2)
        lay.addWidget(step1)

        # Step 2: Read-only Preview Summary & Collisions
        preview_card = QFrame()
        preview_card.setObjectName("Card")
        p_lay = QVBoxLayout(preview_card)
        p_lay.setContentsMargins(14, 10, 14, 10)
        p_lay.setSpacing(6)
        p_title = QLabel("唯讀預覽摘要（按下 Copy to Staging 前不會複製任何位元組）")
        p_title.setObjectName("SectionTitle")
        self.preview_summary_lbl = QLabel("尚未執行預覽。請選擇來源資料夾後點擊「唯讀預覽」。")
        self.preview_summary_lbl.setWordWrap(True)
        p_lay.addWidget(p_title)
        p_lay.addWidget(self.preview_summary_lbl)

        self.collisions_table = QTableWidget(0, 2)
        self.collisions_table.setHorizontalHeaderLabels(["衝突檔案路徑 (不會被覆蓋)", "衝突原因"])
        self.collisions_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.collisions_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.collisions_table.setMaximumHeight(95)
        self.collisions_table.setVisible(False)
        p_lay.addWidget(self.collisions_table)
        lay.addWidget(preview_card)

        # Step 3: Live Progress Card
        prog_card = QFrame()
        prog_card.setObjectName("Card")
        pr_lay = QVBoxLayout(prog_card)
        pr_lay.setContentsMargins(14, 10, 14, 10)
        pr_lay.setSpacing(6)
        pr_top = QHBoxLayout()
        self.current_file_lbl = ElidedLabel("目前無執行中的複製任務")
        self.pause_btn = QPushButton("暫停")
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self.ctx.worker.request_pause)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.ctx.worker.request_cancel)
        pr_top.addWidget(self.current_file_lbl, 1)
        pr_top.addWidget(self.pause_btn)
        pr_top.addWidget(self.cancel_btn)
        pr_lay.addLayout(pr_top)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        pr_lay.addWidget(self.progress_bar)

        self.metrics_lbl = QLabel("已複製：0 ｜ 跳過重複：0 ｜ 衝突：0 ｜ 錯誤：0 ｜ 速度：— ｜ ETA：—")
        self.metrics_lbl.setObjectName("KpiLabel")
        pr_lay.addWidget(self.metrics_lbl)
        lay.addWidget(prog_card)

        # Step 4: Staging Batches History & Recovery Actions
        hist_hdr = QHBoxLayout()
        hist_title = QLabel("Staging 批次紀錄與安全恢復")
        hist_title.setObjectName("SectionTitle")
        hist_hdr.addWidget(hist_title)
        hist_hdr.addStretch(1)

        self.resume_batch_btn = QPushButton("繼續未完成批次 (Resume)")
        self.resume_batch_btn.clicked.connect(self.resume_selected_batch)
        self.cleanup_batch_btn = QPushButton("清理 App 未完成暫存檔")
        self.cleanup_batch_btn.setObjectName("DangerButton")
        self.cleanup_batch_btn.clicked.connect(self.cleanup_selected_batch)
        self.manifest_btn = QPushButton("檢視 Manifest")
        self.manifest_btn.clicked.connect(self.view_selected_manifest)
        self.open_dest_btn = QPushButton("開啟 Staging 資料夾")
        self.open_dest_btn.clicked.connect(self._open_selected_dest)
        self.add_source_btn = QPushButton("加入 Sources 並前往掃描")
        self.add_source_btn.setObjectName("PrimaryButton")
        self.add_source_btn.clicked.connect(self.register_selected_batch_as_source)

        for b in (
            self.resume_batch_btn,
            self.cleanup_batch_btn,
            self.manifest_btn,
            self.open_dest_btn,
            self.add_source_btn,
        ):
            hist_hdr.addWidget(b)
        lay.addLayout(hist_hdr)

        self.batches_table = QTableWidget(0, 7)
        self.batches_table.setHorizontalHeaderLabels(
            ["批次 #", "標籤", "狀態", "已複製 / 總數", "跳過 / 衝突 / 錯誤", "已複製容量", "Staging 目的地"]
        )
        self.batches_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.batches_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.batches_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.batches_table.setAlternatingRowColors(True)
        self.batches_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.batches_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.batches_table.itemSelectionChanged.connect(self._update_batch_buttons)
        lay.addWidget(self.batches_table, 1)

        self.ctx.worker.job_started.connect(self._on_job_started)
        self.ctx.worker.job_event.connect(self._on_job_event)
        self.ctx.worker.job_finished.connect(self._on_job_finished)
        self.ctx.worker.data_changed.connect(lambda _: self.refresh_batches())
        self.refresh_batches()

    def _browse_source_dir(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "選擇要複製至 Staging 的來源資料夾", self.source_dir_edit.text() or ""
        )
        if chosen:
            self.source_dir_edit.setText(chosen)
            self._last_preview = None
            self.copy_btn.setEnabled(False)

    def run_preview(self) -> dict[str, Any] | None:
        src = self.source_dir_edit.text().strip()
        label = self.label_combo.currentText().strip()
        if not src:
            QMessageBox.warning(self, "尚未選擇來源", "請先選擇 iPhone 或 Google Takeout 匯出資料夾。")
            return None
        if not label:
            QMessageBox.warning(self, "尚未輸入標籤", "請輸入 Staging 標籤名稱（例如 iPhone 或 GooglePhotos）。")
            return None
        try:
            preview = preview_staging_import(
                Path(src),
                self.ctx.paths.staging_path,
                label=label,
            )
        except (ImportSafetyError, ValueError) as exc:
            QMessageBox.warning(self, "預覽失敗", str(exc))
            return None

        self._last_preview = preview
        self.preview_summary_lbl.setText(
            f"目的地：{preview['destination_root']}\n"
            f"總檔案數：{preview['files_total']}（媒體 {preview['media_count']} ｜ Sidecar {preview['sidecar_count']}）｜ "
            f"總容量：{format_bytes(preview['bytes_total'])}\n"
            f"已存在相同檔（將跳過）：{preview['existing_duplicates']} ｜ 衝突檔（絕不覆蓋）：{preview['collisions_count']}\n"
            f"Manifest 檔名：{preview['manifest_name']}\n"
            f"衝突政策：{preview['collision_policy']}"
        )
        colls = preview.get("collisions") or []
        self.collisions_table.setVisible(bool(colls))
        self.collisions_table.setRowCount(len(colls))
        for idx, c in enumerate(colls):
            self.collisions_table.setItem(idx, 0, QTableWidgetItem(str(c["relative_path"])))
            self.collisions_table.setItem(idx, 1, QTableWidgetItem(str(c["reason"])))

        self.copy_btn.setEnabled(preview["files_total"] > 0 and not self.ctx.worker.is_busy())
        return preview

    def start_copy_to_staging(self) -> int | None:
        if self._last_preview is None:
            if self.run_preview() is None:
                return None
        if self.ctx.worker.is_busy():
            QMessageBox.information(self, "背景任務執行中", "請先等待目前任務結束或取消。")
            return None
        assert self._last_preview is not None
        try:
            created = create_staging_batch(
                self.ctx.paths.db_path,
                Path(self._last_preview["source_root"]),
                self.ctx.paths.staging_path,
                label=self._last_preview["label"],
                verify_sha256=self.verify_sha_chk.isChecked(),
            )
        except (ImportSafetyError, ValueError) as exc:
            QMessageBox.warning(self, "建立批次失敗", str(exc))
            return None

        batch_id = int(created["batch_id"])
        self.refresh_batches()
        self.launch_staging_batch(batch_id, created["label"])
        return batch_id

    def launch_staging_batch(self, batch_id: int, label: str = "") -> None:
        self.ctx.worker.start_job(
            job_type="import_staging",
            title=f"複製至 Staging #{batch_id} ({label})",
            target=run_staging_worker,
            args=(str(self.ctx.paths.db_path), batch_id),
        )

    def _on_job_started(self, _jid: str, job_type: str, title: str) -> None:
        is_stage = job_type == "import_staging"
        self.pause_btn.setEnabled(is_stage)
        self.cancel_btn.setEnabled(is_stage)
        self.copy_btn.setEnabled(False)
        if is_stage:
            self.current_file_lbl.setText(title)

    def _on_job_event(self, ev: JobEvent) -> None:
        if ev.job_type != "import_staging":
            return
        p = ev.payload or {}
        if ev.event_type == "progress":
            done = int(p.get("files_done", 0))
            total = max(1, int(p.get("files_total", 1)))
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(min(done, total))
            self.current_file_lbl.setText(f"正在複製：{p.get('current_file', '')}")
            speed = format_bytes(p.get("speed_bps", 0)) + "/s"
            eta = format_eta(p.get("eta_seconds"))
            self.metrics_lbl.setText(
                f"已複製：{p.get('files_copied', 0)} ｜ 跳過重複：{p.get('files_skipped', 0)} ｜ "
                f"衝突：{p.get('collisions', 0)} ｜ 錯誤：{p.get('errors', 0)} ｜ "
                f"已複製 {format_bytes(p.get('bytes_copied', 0))}/{format_bytes(p.get('bytes_total', 0))} ｜ "
                f"速度：{speed} ｜ ETA：{eta}"
            )

    def _on_job_finished(self, _jid: str, job_type: str, result: Any, error: Any) -> None:
        self.pause_btn.setEnabled(False)
        self.cancel_btn.setEnabled(False)
        if self._last_preview and self._last_preview.get("files_total", 0) > 0:
            self.copy_btn.setEnabled(True)
        if job_type != "import_staging":
            return
        if error:
            self.current_file_lbl.setText(f"匯入錯誤：{str(error).splitlines()[0]}")
        elif isinstance(result, dict):
            self.current_file_lbl.setText(
                f"批次 #{result.get('id')} 結束：{result.get('status')}（已複製 {result.get('files_copied', 0)} 檔）"
            )
        self.refresh_batches()

    def refresh(self) -> None:
        self.refresh_batches()

    def refresh_batches(self) -> None:
        self._batches = list_staging_batches(self.ctx.paths.db_path, limit=30)
        self.batches_table.setRowCount(len(self._batches))
        for idx, b in enumerate(self._batches):
            vals = [
                f"#{b['id']}",
                str(b["label"]),
                str(b["status"]),
                f"{b['files_copied']} / {b['files_total']}",
                f"{b['files_skipped']} / {b['collisions']} / {b['errors']}",
                f"{format_bytes(b['bytes_copied'])} / {format_bytes(b['bytes_total'])}",
                str(b["destination_root"]),
            ]
            for c, text in enumerate(vals):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.batches_table.setItem(idx, c, item)
        if self._batches and self.batches_table.currentRow() < 0:
            self.batches_table.selectRow(0)
        self._update_batch_buttons()

    def _selected_batch(self) -> dict[str, Any] | None:
        row = self.batches_table.currentRow()
        if 0 <= row < len(self._batches):
            return self._batches[row]
        return None

    def _update_batch_buttons(self) -> None:
        b = self._selected_batch()
        has = b is not None
        status = str(b["status"]) if b else ""
        can_resume = has and status in ("paused", "cancelled", "previewed") and not self.ctx.worker.is_busy()
        can_cleanup = has and status in ("paused", "cancelled", "failed") and not self.ctx.worker.is_busy()
        self.resume_batch_btn.setEnabled(can_resume)
        self.cleanup_batch_btn.setEnabled(can_cleanup)
        self.manifest_btn.setEnabled(has)
        self.open_dest_btn.setEnabled(has)
        self.add_source_btn.setEnabled(has and status != "cleaned_up")

    def resume_selected_batch(self) -> None:
        b = self._selected_batch()
        if b is None:
            return
        self.launch_staging_batch(int(b["id"]), str(b["label"]))

    def cleanup_selected_batch(self, *, skip_confirm_for_test: bool = False) -> dict[str, Any] | None:
        b = self._selected_batch()
        if b is None:
            return None
        dest = str(b["destination_root"])
        if not skip_confirm_for_test:
            reply = QMessageBox.question(
                self,
                "確認清理 App 未完成暫存檔",
                f"此操作只會刪除本 App 在批次 #{b['id']} 複製到以下 staging 目錄中的未完成檔案：\n\n"
                f"{dest}\n\n"
                "您的原始匯出資料夾與既有的衝突檔案絕不會被修改或刪除。確定要繼續嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return None
        try:
            res = cleanup_incomplete_staging_batch(
                self.ctx.paths.db_path,
                int(b["id"]),
                confirm_destination_root=dest,
            )
        except ImportSafetyError as exc:
            QMessageBox.warning(self, "清理遭拒", str(exc))
            return None
        self.refresh_batches()
        self.ctx.worker.data_changed.emit("import_staging")
        return res

    def view_selected_manifest(self) -> None:
        b = self._selected_batch()
        if b is None:
            return
        detail = get_staging_batch(self.ctx.paths.db_path, int(b["id"]))
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Staging Manifest — 批次 #{b['id']} ({b['label']})")
        dlg.resize(680, 480)
        dlay = QVBoxLayout(dlg)
        txt = QPlainTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText(json.dumps(detail, indent=2, ensure_ascii=False))
        dlay.addWidget(txt)
        close_btn = QPushButton("關閉")
        close_btn.clicked.connect(dlg.accept)
        dlay.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)
        dlg.exec()

    def _open_selected_dest(self) -> None:
        b = self._selected_batch()
        if b:
            open_folder_in_finder(str(b["destination_root"]))

    def register_selected_batch_as_source(self) -> str | None:
        b = self._selected_batch()
        if b is None:
            return None
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(b["label"]).lower()).strip("-") or "staging"
        src_id = f"staging-{slug}"
        add_or_update_source(
            self.ctx.paths.db_path,
            source_id=src_id,
            name=f"Staging - {b['label']}",
            source_type="staging",
            path=str(b["destination_root"]),
            sources_config_path=self.ctx.paths.sources_config_path,
        )
        self.ctx.worker.data_changed.emit("sources")
        self.ctx.navigate_to("scanner", {"select_source_id": src_id})
        return src_id
