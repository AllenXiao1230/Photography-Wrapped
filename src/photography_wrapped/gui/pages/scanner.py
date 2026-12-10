"""Page 4: Scanner Control Center — multi-source selection, live telemetry, Pause/Resume/Cancel, filterable errors."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.db import connect_db, table_exists
from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import ElidedLabel, format_bytes, tint_status_item
from photography_wrapped.scanner.scanner import list_scan_errors, list_scan_runs
from photography_wrapped.services.sources_service import list_sources_with_status
from photography_wrapped.workers.job_control import JobEvent
from photography_wrapped.workers.scan_worker import run_scan_worker


class ScannerPage(QWidget):
    """Interactive read-only Scanner control plane with Pause/Resume/Cancel and error retry."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._sources: list[dict[str, Any]] = []
        self._paused_checkpoints: list[dict[str, Any]] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        title = QLabel("掃描引擎 Scanner")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        ro_banner = QLabel("唯讀掃描引擎：於獨立背景行程執行雜湊、ExifTool／FFprobe 與關聯建立，絕不修改原始檔案。")
        ro_banner.setObjectName("ReadOnlyBanner")
        lay.addWidget(ro_banner)

        # Source selection & Options card
        top_card = QFrame()
        top_card.setObjectName("Card")
        t_lay = QVBoxLayout(top_card)
        t_lay.setContentsMargins(14, 12, 14, 12)
        t_lay.setSpacing(8)

        src_hdr = QHBoxLayout()
        src_hdr.addWidget(QLabel("選擇要掃描的來源（可複選）："))
        src_hdr.addStretch(1)
        sel_all_btn = QPushButton("全選在線來源")
        sel_all_btn.clicked.connect(self._select_online_sources)
        src_hdr.addWidget(sel_all_btn)
        t_lay.addLayout(src_hdr)

        self.source_table = QTableWidget(0, 5)
        self.source_table.setHorizontalHeaderLabels(
            ["選取", "來源 ID", "名稱", "狀態", "上次掃描 / 斷點"]
        )
        self.source_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.source_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.source_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.source_table.setMaximumHeight(135)
        t_lay.addWidget(self.source_table)

        opts_row = QHBoxLayout()
        self.verify_hashes_chk = QCheckBox("強制重新驗證 SHA-256 (--verify-hashes)")
        self.retry_errors_chk = QCheckBox("僅/優先重試可重試錯誤 (--retry-errors)")
        self.relations_chk = QCheckBox("掃描完成後自動建立 RAW/JPEG/Sidecar 關聯")
        self.relations_chk.setChecked(True)
        opts_row.addWidget(self.verify_hashes_chk)
        opts_row.addWidget(self.retry_errors_chk)
        opts_row.addWidget(self.relations_chk)
        opts_row.addStretch(1)
        t_lay.addLayout(opts_row)

        ctrl_row = QHBoxLayout()
        self.start_btn = QPushButton("開始掃描 (Start)")
        self.start_btn.setObjectName("PrimaryButton")
        self.start_btn.clicked.connect(self.start_scan)

        self.pause_btn = QPushButton("暫停 (Pause)")
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self.ctx.worker.request_pause)

        self.resume_btn = QPushButton("繼續已暫停掃描 (Resume)")
        self.resume_btn.setEnabled(False)
        self.resume_btn.clicked.connect(self.resume_latest_paused)

        self.cancel_btn = QPushButton("取消 (Cancel)")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.ctx.worker.request_cancel)

        self.retry_failed_btn = QPushButton("重試失敗項目 (Retry Failed Items)")
        self.retry_failed_btn.clicked.connect(self.retry_failed_items)

        for b in (
            self.start_btn,
            self.pause_btn,
            self.resume_btn,
            self.cancel_btn,
            self.retry_failed_btn,
        ):
            ctrl_row.addWidget(b)
        ctrl_row.addStretch(1)
        t_lay.addLayout(ctrl_row)
        lay.addWidget(top_card)

        # Live Telemetry Card
        live_card = QFrame()
        live_card.setObjectName("Card")
        l_lay = QVBoxLayout(live_card)
        l_lay.setContentsMargins(14, 10, 14, 10)
        l_lay.setSpacing(6)

        self.current_file_lbl = ElidedLabel("掃描器待命中")
        l_lay.addWidget(self.current_file_lbl)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        l_lay.addWidget(self.progress_bar)

        grid = QGridLayout()
        self._stat_labels: dict[str, QLabel] = {}
        stat_defs = [
            ("discovered", "已探索 discovered"),
            ("hashed", "已雜湊 hashed"),
            ("metadata_parsed", "Metadata 已解析"),
            ("indexed", "已索引 indexed"),
            ("skipped", "略過未變更 skipped"),
            ("failed", "失敗 failed"),
            ("bytes_read", "已讀取容量"),
            ("rate", "速度 / 耗時"),
        ]
        for idx, (k, title_txt) in enumerate(stat_defs):
            box = QVBoxLayout()
            t_lbl = QLabel(title_txt)
            t_lbl.setObjectName("KpiLabel")
            v_lbl = QLabel("0" if k not in ("bytes_read", "rate") else "—")
            v_lbl.setObjectName("SectionTitle")
            box.addWidget(t_lbl)
            box.addWidget(v_lbl)
            grid.addLayout(box, idx // 4, idx % 4)
            self._stat_labels[k] = v_lbl
        l_lay.addLayout(grid)

        self.summary_lbl = QLabel("")
        self.summary_lbl.setWordWrap(True)
        self.summary_lbl.setObjectName("KpiLabel")
        l_lay.addWidget(self.summary_lbl)

        # Next-step completion suggestions (§14.4 #6)
        self.next_steps_row = QWidget()
        ns_lay = QHBoxLayout(self.next_steps_row)
        ns_lay.setContentsMargins(0, 4, 0, 0)
        ns_lbl = QLabel("下一步建議：")
        ns_lbl.setObjectName("KpiLabel")
        btn_ns_lib = QPushButton("前往媒體庫檢視新素材")
        btn_ns_lib.clicked.connect(lambda: self.ctx.navigate_to("library"))
        btn_ns_uncls = QPushButton("檢視未分類素材")
        btn_ns_uncls.clicked.connect(
            lambda: self.ctx.navigate_to("library", {"asset_role": "jpeg_unclassified"})
        )
        btn_ns_dups = QPushButton("檢視重複檔案")
        btn_ns_dups.clicked.connect(lambda: self.ctx.navigate_to("duplicates"))
        btn_ns_ins = QPushButton("產生年度洞察快照")
        btn_ns_ins.clicked.connect(lambda: self.ctx.navigate_to("insights"))
        ns_lay.addWidget(ns_lbl)
        ns_lay.addWidget(btn_ns_lib)
        ns_lay.addWidget(btn_ns_uncls)
        ns_lay.addWidget(btn_ns_dups)
        ns_lay.addWidget(btn_ns_ins)
        ns_lay.addStretch(1)
        self.next_steps_row.setVisible(False)
        l_lay.addWidget(self.next_steps_row)
        lay.addWidget(live_card)

        # Errors Panel with Filters
        err_hdr = QHBoxLayout()
        err_title = QLabel("掃描錯誤清單（支援篩選與重試）")
        err_title.setObjectName("SectionTitle")
        err_hdr.addWidget(err_title)
        err_hdr.addStretch(1)

        err_hdr.addWidget(QLabel("來源："))
        self.err_source_combo = QComboBox()
        self.err_source_combo.addItem("全部", "")
        self.err_source_combo.currentIndexChanged.connect(self.refresh_errors)
        err_hdr.addWidget(self.err_source_combo)

        err_hdr.addWidget(QLabel("階段："))
        self.err_stage_combo = QComboBox()
        self.err_stage_combo.addItem("全部", "")
        for stg in ("discovery", "stat", "file_type", "hash", "exiftool", "ffprobe", "reconcile", "source_validation"):
            self.err_stage_combo.addItem(stg, stg)
        self.err_stage_combo.currentIndexChanged.connect(self.refresh_errors)
        err_hdr.addWidget(self.err_stage_combo)

        self.err_retryable_chk = QCheckBox("僅顯示可重試")
        self.err_retryable_chk.toggled.connect(self.refresh_errors)
        err_hdr.addWidget(self.err_retryable_chk)
        lay.addLayout(err_hdr)

        self.errors_table = QTableWidget(0, 6)
        self.errors_table.setHorizontalHeaderLabels(
            ["來源", "階段", "錯誤類型", "可重試", "檔案路徑", "錯誤訊息"]
        )
        self.errors_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.errors_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.errors_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.errors_table.setAlternatingRowColors(True)
        lay.addWidget(self.errors_table, 1)

        self.ctx.worker.job_started.connect(self._on_job_started)
        self.ctx.worker.job_event.connect(self._on_job_event)
        self.ctx.worker.job_control_changed.connect(self._on_job_control_changed)
        self.ctx.worker.job_finished.connect(self._on_job_finished)
        self.ctx.worker.data_changed.connect(lambda _: self.refresh())
        self.refresh()

    def apply_params(self, params: dict[str, Any]) -> None:
        self.refresh()
        select_id = params.get("select_source_id")
        if select_id:
            for r in range(self.source_table.rowCount()):
                chk_item = self.source_table.item(r, 0)
                id_item = self.source_table.item(r, 1)
                if chk_item and id_item:
                    chk_item.setCheckState(
                        Qt.CheckState.Checked
                        if id_item.text() == str(select_id)
                        else Qt.CheckState.Unchecked
                    )

    def refresh(self) -> None:
        prev_checked = set(self.selected_source_ids())
        self._sources = list_sources_with_status(self.ctx.paths.db_path, validate_live=True)
        self.source_table.setRowCount(len(self._sources))

        # Populate source filter dropdown safely
        cur_err_src = self.err_source_combo.currentData()
        self.err_source_combo.blockSignals(True)
        self.err_source_combo.clear()
        self.err_source_combo.addItem("全部", "")
        for s in self._sources:
            self.err_source_combo.addItem(f"{s['name']} ({s['id']})", s["id"])
        idx = self.err_source_combo.findData(cur_err_src)
        if idx >= 0:
            self.err_source_combo.setCurrentIndex(idx)
        self.err_source_combo.blockSignals(False)

        for row_idx, s in enumerate(self._sources):
            val = s.get("validation") or {}
            is_remote = bool(val.get("remote_metadata_only"))
            online = bool(val.get("available") and val.get("readable") and not is_remote)
            chk = QTableWidgetItem()
            if is_remote:
                chk.setFlags(Qt.ItemFlag.ItemIsEnabled)
                chk.setCheckState(Qt.CheckState.Unchecked)
            else:
                chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                should_check = (
                    (s["id"] in prev_checked)
                    if prev_checked
                    else (bool(s["enabled"]) and online)
                )
                chk.setCheckState(Qt.CheckState.Checked if should_check else Qt.CheckState.Unchecked)
            self.source_table.setItem(row_idx, 0, chk)
            self.source_table.setItem(row_idx, 1, QTableWidgetItem(str(s["id"])))
            self.source_table.setItem(row_idx, 2, QTableWidgetItem(str(s["name"])))
            if is_remote:
                st_txt, st_lvl = "☁️ 遠端純 Metadata（請於 Immich 分頁同步）", "info"
            elif not s["enabled"]:
                st_txt, st_lvl = "已停用", "muted"
            elif val.get("offline"):
                st_txt, st_lvl = "⚠ 離線 Offline", "warning"
            elif online:
                st_txt, st_lvl = "✓ 在線可讀", "ok"
            else:
                st_txt, st_lvl = "✕ 需檢查權限", "error"
            st_item = QTableWidgetItem(st_txt)
            tint_status_item(st_item, st_lvl)
            self.source_table.setItem(row_idx, 3, st_item)
            cp = s.get("paused_checkpoint")
            if cp:
                info = f"已暫停斷點 #{cp['scan_run_id']} (已處理 {cp['files_processed']} 檔)"
            elif s.get("last_scan_run"):
                lr = s["last_scan_run"]
                info = f"上次 #{lr['id']}：{lr['status']} ({lr['files_processed']} 檔，錯誤 {lr['errors_count']})"
            else:
                info = "尚未掃描"
            self.source_table.setItem(row_idx, 4, QTableWidgetItem(info))

        # Check paused checkpoints
        self._paused_checkpoints = []
        if self.ctx.paths.db_path.exists():
            with connect_db(self.ctx.paths.db_path, read_only=True) as conn:
                if table_exists(conn, "scan_checkpoints"):
                    self._paused_checkpoints = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT * FROM scan_checkpoints WHERE state = 'paused' ORDER BY updated_at DESC;"
                        ).fetchall()
                    ]
        busy = self.ctx.worker.is_busy()
        self.resume_btn.setEnabled(bool(self._paused_checkpoints) and not busy)
        self.start_btn.setEnabled(bool(self._sources) and not busy)
        self.refresh_errors()

    def _select_online_sources(self) -> None:
        for r, s in enumerate(self._sources):
            val = s.get("validation") or {}
            online = bool(s["enabled"] and val.get("available") and val.get("readable"))
            item = self.source_table.item(r, 0)
            if item:
                item.setCheckState(Qt.CheckState.Checked if online else Qt.CheckState.Unchecked)

    def selected_source_ids(self) -> list[str]:
        ids: list[str] = []
        for r in range(self.source_table.rowCount()):
            chk = self.source_table.item(r, 0)
            sid = self.source_table.item(r, 1)
            if chk and sid and chk.checkState() == Qt.CheckState.Checked:
                ids.append(sid.text())
        return ids

    def start_scan(self) -> None:
        if self.ctx.worker.is_busy():
            QMessageBox.information(self, "背景任務執行中", "請先等待目前任務結束或取消。")
            return
        ids = self.selected_source_ids()
        if not ids:
            QMessageBox.warning(self, "未選取來源", "請至少勾選一個素材來源。")
            return
        self._reset_live_metrics()
        self.ctx.worker.start_job(
            job_type="scan",
            title=f"唯讀掃描：{', '.join(ids)}",
            target=run_scan_worker,
            args=(str(self.ctx.paths.db_path), ids),
            kwargs={
                "verify_hashes": self.verify_hashes_chk.isChecked(),
                "retry_errors": self.retry_errors_chk.isChecked(),
                "run_relations_after": self.relations_chk.isChecked(),
            },
        )

    def resume_checkpoint(self, source_id: str, scan_run_id: int) -> None:
        if self.ctx.worker.is_busy():
            return
        self._reset_live_metrics()
        # Pre-populate telemetry from saved checkpoint so progress starts cleanly from pause point
        for cp in self._paused_checkpoints:
            if int(cp["scan_run_id"]) == int(scan_run_id):
                self._stat_labels["discovered"].setText(str(cp.get("files_discovered", 0)))
                self._stat_labels["indexed"].setText(str(cp.get("files_processed", 0)))
                self._stat_labels["bytes_read"].setText(format_bytes(cp.get("bytes_read", 0)))
                break
        self.next_steps_row.setVisible(False)
        self.ctx.worker.start_job(
            job_type="scan",
            title=f"繼續掃描 #{scan_run_id} ({source_id})",
            target=run_scan_worker,
            args=(str(self.ctx.paths.db_path), [source_id]),
            kwargs={
                "resume_scan_run_id": int(scan_run_id),
                "run_relations_after": self.relations_chk.isChecked(),
            },
        )

    def resume_latest_paused(self) -> None:
        if not self._paused_checkpoints:
            return
        if len(self._paused_checkpoints) == 1:
            cp = self._paused_checkpoints[0]
            self.resume_checkpoint(str(cp["source_id"]), int(cp["scan_run_id"]))
            return
        # Multi-source paused batch: resume all paused checkpoints in original scan_run_id order
        ordered = sorted(self._paused_checkpoints, key=lambda c: int(c["scan_run_id"]))
        cp_pairs = [(str(c["source_id"]), int(c["scan_run_id"])) for c in ordered]
        first = ordered[0]
        self._reset_live_metrics()
        self._stat_labels["discovered"].setText(str(first.get("files_discovered", 0)))
        self._stat_labels["indexed"].setText(str(first.get("files_processed", 0)))
        self._stat_labels["bytes_read"].setText(format_bytes(first.get("bytes_read", 0)))
        self.next_steps_row.setVisible(False)
        self.ctx.worker.start_job(
            job_type="scan",
            title=f"繼續 {len(cp_pairs)} 個已暫停掃描：{', '.join(s for s, _ in cp_pairs)}",
            target=run_scan_worker,
            args=(str(self.ctx.paths.db_path), [s for s, _ in cp_pairs]),
            kwargs={
                "resume_checkpoints": cp_pairs,
                "run_relations_after": self.relations_chk.isChecked(),
            },
        )

    def retry_failed_items(self) -> None:
        if self.ctx.worker.is_busy():
            return
        errs = list_scan_errors(self.ctx.paths.db_path, retryable_only=True, limit=500)
        source_ids = sorted({str(e["source_id"]) for e in errs})
        if not source_ids:
            source_ids = self.selected_source_ids()
        if not source_ids:
            QMessageBox.information(self, "無可重試項目", "目前沒有標記為可重試的掃描錯誤。")
            return
        self._reset_live_metrics()
        self.ctx.worker.start_job(
            job_type="scan",
            title=f"重試掃描失敗項目：{', '.join(source_ids)}",
            target=run_scan_worker,
            args=(str(self.ctx.paths.db_path), source_ids),
            kwargs={"retry_errors": True, "run_relations_after": True},
        )

    def _reset_live_metrics(self) -> None:
        for k, lbl in self._stat_labels.items():
            lbl.setText("0" if k not in ("bytes_read", "rate") else "—")
        self.summary_lbl.setText("")

    def _on_job_started(self, _jid: str, job_type: str, title: str) -> None:
        is_scan = job_type == "scan" and "Immich 純 Metadata" not in title
        self.start_btn.setEnabled(False)
        self.resume_btn.setEnabled(False)
        self.pause_btn.setEnabled(is_scan)
        self.cancel_btn.setEnabled(is_scan)
        self.retry_failed_btn.setEnabled(False)
        if is_scan:
            self.next_steps_row.setVisible(False)
            self.current_file_lbl.setText(title)
            self.progress_bar.setRange(0, 0)

    def _on_job_control_changed(self, _jid: str, state: str) -> None:
        if state == "pausing":
            self.pause_btn.setEnabled(False)
            self.current_file_lbl.setText("⏳ 正在安全暫停（等待目前檔案完成並寫入斷點）…")
        elif state == "cancelling":
            self.pause_btn.setEnabled(False)
            self.cancel_btn.setEnabled(False)
            self.current_file_lbl.setText("⏳ 正在安全取消掃描（保留已提交紀錄）…")

    def _on_job_event(self, ev: JobEvent) -> None:
        if ev.job_type != "scan":
            return
        p = ev.payload or {}
        if ev.event_type == "progress":
            self.current_file_lbl.setText(f"掃描中：{p.get('current_file', '')}")
            self._stat_labels["discovered"].setText(str(p.get("discovered", 0)))
            self._stat_labels["hashed"].setText(str(p.get("hashed", 0)))
            self._stat_labels["metadata_parsed"].setText(str(p.get("metadata_parsed", 0)))
            self._stat_labels["indexed"].setText(str(p.get("indexed", 0)))
            self._stat_labels["skipped"].setText(str(p.get("skipped", 0)))
            self._stat_labels["failed"].setText(str(p.get("failed", 0)))
            self._stat_labels["bytes_read"].setText(format_bytes(p.get("bytes_read", 0)))
            rate = format_bytes(p.get("bytes_per_sec", 0)) + "/s"
            el = p.get("elapsed_seconds", 0)
            self._stat_labels["rate"].setText(f"{rate} ({el}s)")
        elif ev.event_type == "relations_built":
            self.summary_lbl.setText(ev.message)

    def _on_job_finished(self, _jid: str, job_type: str, result: Any, error: Any) -> None:
        self.pause_btn.setEnabled(False)
        self.cancel_btn.setEnabled(False)
        self.retry_failed_btn.setEnabled(True)
        self.progress_bar.setRange(0, 100)
        if job_type == "scan":
            if error:
                self.progress_bar.setValue(0)
                self.current_file_lbl.setText(f"掃描發生錯誤：{str(error).splitlines()[0]}")
                self.next_steps_row.setVisible(False)
            elif isinstance(result, list) and result:
                statuses = [str(r.get("status", "")) for r in result if isinstance(r, dict)]
                parts = []
                for r in result:
                    parts.append(
                        f"{r.get('source_id')}: {r.get('status')} "
                        f"(處理 {r.get('files_processed', 0)} 檔 / 新資產 {r.get('assets_created', 0)} / "
                        f"略過不變 {r.get('files_skipped_unchanged', 0)} / 錯誤 {r.get('errors_count', 0)})"
                    )
                extra_note = ""
                if self.ctx.paths.db_path.exists():
                    try:
                        from photography_wrapped.analytics.summary import build_analytics_summary

                        snap = build_analytics_summary(self.ctx.paths.db_path)
                        ov = snap["overview"]
                        cls = snap["classification"]
                        mc = snap["metadata_coverage"]
                        extra_note = (
                            f"\n資料庫累計：唯一資產 {ov['unique_assets']} ｜ 重複複本 {ov['exact_duplicate_extra_files']} ｜ "
                            f"待分類 {cls['unclassified']['unique_assets']} ｜ "
                            f"相片 Metadata 缺失/錯誤 {mc['photos']['empty'] + mc['photos']['retryable_errors']}"
                        )
                    except Exception:
                        pass
                if "paused" in statuses:
                    self.progress_bar.setValue(0)
                    self.current_file_lbl.setText("⏸ 掃描已安全暫停 — 可隨時點擊「繼續已暫停掃描」從斷點接續")
                    self.next_steps_row.setVisible(False)
                elif "cancelled" in statuses:
                    self.progress_bar.setValue(0)
                    self.current_file_lbl.setText("✕ 掃描已安全取消（已提交的資料庫紀錄完整保留）")
                    self.next_steps_row.setVisible(False)
                elif statuses and all(s == "source_unavailable" for s in statuses):
                    self.progress_bar.setValue(0)
                    self.current_file_lbl.setText("⚠ 來源離線或不可讀（既有斷點與資料庫紀錄皆完整保留）")
                    self.next_steps_row.setVisible(False)
                else:
                    self.progress_bar.setValue(100)
                    self.current_file_lbl.setText("✓ 掃描任務已完成")
                    self.next_steps_row.setVisible(True)
                self.summary_lbl.setText("；".join(parts) + extra_note)
            else:
                self.progress_bar.setValue(0)
        self.refresh()

    def refresh_errors(self) -> None:
        src_filter = self.err_source_combo.currentData() or None
        stage_filter = self.err_stage_combo.currentData() or None
        retry_only = self.err_retryable_chk.isChecked()
        errs = list_scan_errors(
            self.ctx.paths.db_path,
            source_id=src_filter,
            stage=stage_filter,
            retryable_only=retry_only,
            limit=300,
        )
        self.errors_table.setRowCount(len(errs))
        for idx, e in enumerate(errs):
            vals = [
                str(e["source_id"]),
                str(e["stage"]),
                str(e["error_type"]),
                "是" if e["retryable"] else "否",
                str(e["path"]),
                str(e["message"]),
            ]
            for c, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                item.setToolTip(txt)
                self.errors_table.setItem(idx, c, item)

    def recent_runs(self) -> list[dict[str, Any]]:
        return list_scan_runs(self.ctx.paths.db_path, limit=20)
