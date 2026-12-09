"""Page 8: Output Center — unified control plane for all 4 annual outputs, pre-run privacy preview & export_runs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.db import connect_db
from photography_wrapped.exports.export_runs import list_export_runs
from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import ElidedLabel, open_folder_in_finder
from photography_wrapped.review.collections import get_collection, list_collections
from photography_wrapped.services.snapshot_service import list_analytics_snapshots
from photography_wrapped.workers.job_control import JobEvent
from photography_wrapped.workers.output_worker import run_output_worker


class OutputCenterPage(QWidget):
    """Unified Output Center for Web Wrapped, A4 PDF, Annual Video, and Curated Photo Collection."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._export_runs: list[dict[str, Any]] = []
        self._last_output_path: str | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)

        title = QLabel("輸出中心 Output Center")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        # Shared selectors: Analytics Snapshot, Year, Collection
        sel_card = QFrame()
        sel_card.setObjectName("Card")
        s_lay = QVBoxLayout(sel_card)
        s_lay.setContentsMargins(14, 10, 14, 10)
        s_lay.setSpacing(8)

        sel_row = QHBoxLayout()
        sel_row.addWidget(QLabel("分析快照："))
        self.snapshot_combo = QComboBox()
        self.snapshot_combo.currentIndexChanged.connect(self.update_prerun_preview)
        sel_row.addWidget(self.snapshot_combo, 1)

        sel_row.addWidget(QLabel("年份："))
        self.year_spin = QSpinBox()
        self.year_spin.setRange(0, 2100)
        self.year_spin.setSpecialValueText("全部")
        self.year_spin.setValue(2026)
        self.year_spin.valueChanged.connect(self.update_prerun_preview)
        sel_row.addWidget(self.year_spin)

        sel_row.addWidget(QLabel("精選集："))
        self.collection_combo = QComboBox()
        self.collection_combo.currentIndexChanged.connect(self.update_prerun_preview)
        sel_row.addWidget(self.collection_combo, 1)

        sel_row.addWidget(QLabel("GPS 粗粒度網格："))
        self.gps_grid_spin = QDoubleSpinBox()
        self.gps_grid_spin.setRange(0.05, 1.0)
        self.gps_grid_spin.setSingleStep(0.05)
        self.gps_grid_spin.setValue(0.10)
        self.gps_grid_spin.setSuffix("°")
        self.gps_grid_spin.valueChanged.connect(self.update_prerun_preview)
        sel_row.addWidget(self.gps_grid_spin)
        s_lay.addLayout(sel_row)

        # Pre-run Privacy & Missing-File Preview Banner (§14.6)
        self.prerun_preview_lbl = QLabel("")
        self.prerun_preview_lbl.setObjectName("ReadOnlyBanner")
        self.prerun_preview_lbl.setWordWrap(True)
        s_lay.addWidget(self.prerun_preview_lbl)
        lay.addWidget(sel_card)

        # 4 Output Tabs
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_web_tab(), "1. 互動式 Web Wrapped")
        self.tabs.addTab(self._build_pdf_tab(), "2. A4 繁中 PDF 報告")
        self.tabs.addTab(self._build_video_tab(), "3. 年度回顧影片 (FFmpeg)")
        self.tabs.addTab(self._build_collection_tab(), "4. 年度精選相片集")
        self.tabs.currentChanged.connect(lambda _: self.update_prerun_preview())
        lay.addWidget(self.tabs)

        # Active job status bar inside Output Center
        prog_row = QHBoxLayout()
        self.job_status_lbl = ElidedLabel("輸出中心待命中（所有輸出均只寫入 App outputs 目錄，絕不碰原始素材）")
        self.cancel_output_btn = QPushButton("取消輸出")
        self.cancel_output_btn.setEnabled(False)
        self.cancel_output_btn.clicked.connect(self.ctx.worker.request_cancel)
        self.open_last_btn = QPushButton("開啟上次輸出位置")
        self.open_last_btn.setEnabled(False)
        self.open_last_btn.clicked.connect(self._open_last_output)
        prog_row.addWidget(self.job_status_lbl, 1)
        prog_row.addWidget(self.cancel_output_btn)
        prog_row.addWidget(self.open_last_btn)
        lay.addLayout(prog_row)

        # Export History Table (export_runs)
        hist_hdr = QHBoxLayout()
        hist_lbl = QLabel("輸出稽核歷史 (export_runs)")
        hist_lbl.setObjectName("SectionTitle")
        hist_hdr.addWidget(hist_lbl)
        hist_hdr.addStretch(1)
        self.open_selected_run_btn = QPushButton("在 Finder 開啟所選輸出")
        self.open_selected_run_btn.clicked.connect(self._open_selected_export_run)
        hist_hdr.addWidget(self.open_selected_run_btn)
        lay.addLayout(hist_hdr)

        self.history_table = QTableWidget(0, 8)
        self.history_table.setHorizontalHeaderLabels(
            ["#", "輸出類型", "目標", "狀態", "項目數", "Analytics Hash", "檔案 Checksum", "輸出位置"]
        )
        self.history_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.history_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history_table.setAlternatingRowColors(True)
        self.history_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.history_table.horizontalHeader().setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.history_table, 1)

        self.ctx.worker.job_started.connect(self._on_job_started)
        self.ctx.worker.job_event.connect(self._on_job_event)
        self.ctx.worker.job_finished.connect(self._on_job_finished)
        self.ctx.worker.data_changed.connect(lambda _: self.refresh())
        self.ctx.paths_changed.connect(self._sync_default_output_paths)
        self._sync_default_output_paths()
        self.refresh()

    def _build_web_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(14, 12, 14, 12)
        self.web_title_edit = QLineEdit("Photography Wrapped 2026")
        self.web_subtitle_edit = QLineEdit("2026 年度攝影回顧")
        out_row = QHBoxLayout()
        self.web_out_edit = QLineEdit()
        b = QPushButton("選擇目錄…")
        b.clicked.connect(lambda: self._pick_dir(self.web_out_edit))
        out_row.addWidget(self.web_out_edit, 1)
        out_row.addWidget(b)
        self.run_web_btn = QPushButton("開始產出互動式 Web Wrapped")
        self.run_web_btn.setObjectName("PrimaryButton")
        self.run_web_btn.clicked.connect(self.start_web_wrapped)
        form.addRow("主標題：", self.web_title_edit)
        form.addRow("副標題：", self.web_subtitle_edit)
        form.addRow("輸出資料夾：", out_row)
        form.addRow("", self.run_web_btn)
        return w

    def _build_pdf_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(14, 12, 14, 12)
        self.pdf_title_edit = QLineEdit("Photography Wrapped 2026 — 年度攝影報告")
        self.pdf_closing_edit = QLineEdit("感謝 2026 年的每一道光影。")
        self.pdf_keep_html_chk = QCheckBox("同時保留可除錯之 HTML 原稿")
        out_row = QHBoxLayout()
        self.pdf_out_edit = QLineEdit()
        b = QPushButton("選擇路徑…")
        b.clicked.connect(lambda: self._pick_save_file(self.pdf_out_edit, "PDF (*.pdf)"))
        out_row.addWidget(self.pdf_out_edit, 1)
        out_row.addWidget(b)
        self.run_pdf_btn = QPushButton("開始產出 A4 繁體中文 PDF 報告")
        self.run_pdf_btn.setObjectName("PrimaryButton")
        self.run_pdf_btn.clicked.connect(self.start_pdf_report)
        form.addRow("報告標題：", self.pdf_title_edit)
        form.addRow("結語文字：", self.pdf_closing_edit)
        form.addRow("", self.pdf_keep_html_chk)
        form.addRow("輸出 PDF：", out_row)
        form.addRow("", self.run_pdf_btn)
        return w

    def _build_video_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(14, 12, 14, 12)
        self.vid_title_edit = QLineEdit("2026 年度攝影回顧")
        opt_row = QHBoxLayout()
        self.vid_aspect_combo = QComboBox()
        self.vid_aspect_combo.addItems(["16:9", "9:16", "1:1"])
        self.vid_fps_combo = QComboBox()
        self.vid_fps_combo.addItems(["24", "25", "30"])
        self.vid_ken_burns_chk = QCheckBox("Ken Burns 緩慢推拉運鏡")
        self.vid_ken_burns_chk.setChecked(True)
        self.vid_chapters_chk = QCheckBox("插入月份章節卡")
        self.vid_chapters_chk.setChecked(True)
        self.vid_preview_chk = QCheckBox("低解析快速預覽模式 (Preview)")
        self.vid_preview_chk.setChecked(True)
        opt_row.addWidget(QLabel("比例："))
        opt_row.addWidget(self.vid_aspect_combo)
        opt_row.addWidget(QLabel("FPS："))
        opt_row.addWidget(self.vid_fps_combo)
        opt_row.addWidget(self.vid_ken_burns_chk)
        opt_row.addWidget(self.vid_chapters_chk)
        opt_row.addWidget(self.vid_preview_chk)
        opt_row.addStretch(1)

        audio_row = QHBoxLayout()
        self.vid_audio_edit = QLineEdit()
        self.vid_audio_edit.setPlaceholderText("選填：使用者自有授權音樂檔案（mp3 / m4a / wav）")
        ba = QPushButton("選擇音訊…")
        ba.clicked.connect(self._pick_audio_file)
        audio_row.addWidget(self.vid_audio_edit, 1)
        audio_row.addWidget(ba)

        out_row = QHBoxLayout()
        self.vid_out_edit = QLineEdit()
        bv = QPushButton("選擇路徑…")
        bv.clicked.connect(lambda: self._pick_save_file(self.vid_out_edit, "MP4 Video (*.mp4)"))
        out_row.addWidget(self.vid_out_edit, 1)
        out_row.addWidget(bv)

        self.run_video_btn = QPushButton("開始渲染年度回顧影片")
        self.run_video_btn.setObjectName("PrimaryButton")
        self.run_video_btn.clicked.connect(self.start_annual_video)

        form.addRow("影片標題：", self.vid_title_edit)
        form.addRow("渲染參數：", opt_row)
        form.addRow("授權配樂：", audio_row)
        form.addRow("輸出 MP4：", out_row)
        form.addRow("", self.run_video_btn)
        return w

    def _build_collection_tab(self) -> QWidget:
        w = QWidget()
        form = QFormLayout(w)
        form.setContentsMargins(14, 12, 14, 12)
        self.col_mode_combo = QComboBox()
        self.col_mode_combo.addItem("原檔複製 (original — Copy-Only)", "original")
        self.col_mode_combo.addItem("縮圖分享版 (resized)", "resized")
        self.col_max_edge_spin = QSpinBox()
        self.col_max_edge_spin.setRange(400, 8192)
        self.col_max_edge_spin.setValue(2048)

        out_row = QHBoxLayout()
        self.col_out_edit = QLineEdit()
        bc = QPushButton("選擇目錄…")
        bc.clicked.connect(lambda: self._pick_dir(self.col_out_edit))
        out_row.addWidget(self.col_out_edit, 1)
        out_row.addWidget(bc)

        self.run_col_btn = QPushButton("開始匯出精選相片集（Copy-Only）")
        self.run_col_btn.setObjectName("PrimaryButton")
        self.run_col_btn.clicked.connect(self.start_collection_export)

        form.addRow("匯出模式：", self.col_mode_combo)
        form.addRow("縮圖長邊 (px)：", self.col_max_edge_spin)
        form.addRow("輸出資料夾：", out_row)
        form.addRow("", self.run_col_btn)
        return w

    def _sync_default_output_paths(self) -> None:
        base = self.ctx.paths.output_path
        self.web_out_edit.setText(str(base / "web_wrapped_2026"))
        self.pdf_out_edit.setText(str(base / "Photography_Wrapped_2026.pdf"))
        self.vid_out_edit.setText(str(base / "Photography_Wrapped_2026.mp4"))
        self.col_out_edit.setText(str(base / "curated_collection_2026"))

    def _pick_dir(self, target: QLineEdit) -> None:
        d = QFileDialog.getExistingDirectory(self, "選擇輸出資料夾", target.text() or str(self.ctx.paths.output_path))
        if d:
            target.setText(d)

    def _pick_save_file(self, target: QLineEdit, flt: str) -> None:
        p, _ = QFileDialog.getSaveFileName(self, "選擇輸出檔案路徑", target.text() or str(self.ctx.paths.output_path), flt)
        if p:
            target.setText(p)

    def _pick_audio_file(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "選擇授權配樂檔案", "", "Audio (*.mp3 *.m4a *.wav *.aac)")
        if p:
            self.vid_audio_edit.setText(p)

    def apply_params(self, params: dict[str, Any]) -> None:
        self.refresh()
        otype = params.get("output_type")
        tab_map = {"web_wrapped": 0, "pdf_report": 1, "annual_video": 2, "collection_photos": 3}
        if otype in tab_map:
            self.tabs.setCurrentIndex(tab_map[otype])

    def refresh(self) -> None:
        # Snapshots
        cur_snap = self.snapshot_combo.currentData()
        snaps = list_analytics_snapshots(self.ctx.paths.db_path, limit=20)
        self.snapshot_combo.blockSignals(True)
        self.snapshot_combo.clear()
        self.snapshot_combo.addItem("即時從目前 SQLite 計算最新分析快照", None)
        for s in snaps:
            yr = s["year"] if s["year"] is not None else "全部"
            self.snapshot_combo.addItem(
                f"快照 #{s['id']} ({yr} 年) — {str(s['content_sha256'])[:10]}", int(s["id"])
            )
        if cur_snap is not None:
            idx = self.snapshot_combo.findData(cur_snap)
            if idx >= 0:
                self.snapshot_combo.setCurrentIndex(idx)
        self.snapshot_combo.blockSignals(False)

        # Collections
        cur_col = self.collection_combo.currentData()
        cols = list_collections(self.ctx.paths.db_path)
        self.collection_combo.blockSignals(True)
        self.collection_combo.clear()
        if not cols:
            self.collection_combo.addItem("（尚未建立任何精選集）", "")
        else:
            for c in cols:
                self.collection_combo.addItem(
                    f"{c['title']} ({c['slug']}) — {c['item_count']} 件", c["slug"]
                )
        if cur_col:
            idx = self.collection_combo.findData(cur_col)
            if idx >= 0:
                self.collection_combo.setCurrentIndex(idx)
        self.collection_combo.blockSignals(False)

        self.update_prerun_preview()
        self._refresh_history()

    def update_prerun_preview(self) -> None:
        total_assets = 0
        missing_locs = 0
        if self.ctx.paths.db_path.exists():
            try:
                with connect_db(self.ctx.paths.db_path, read_only=True) as conn:
                    total_assets = int(
                        conn.execute(
                            "SELECT COUNT(DISTINCT asset_id) FROM file_locations WHERE is_available = 1;"
                        ).fetchone()[0]
                    )
                    missing_locs = int(
                        conn.execute(
                            "SELECT COUNT(*) FROM file_locations WHERE is_available = 0;"
                        ).fetchone()[0]
                    )
            except Exception:
                pass

        slug = self.collection_combo.currentData() or ""
        col_count = 0
        col_missing = 0
        if slug and self.ctx.paths.db_path.exists():
            try:
                col = get_collection(self.ctx.paths.db_path, str(slug))
                col_count = len(col["items"])
                col_missing = sum(1 for it in col["items"] if not it.get("file_name"))
            except Exception:
                pass

        year_txt = str(self.year_spin.value()) if self.year_spin.value() > 0 else "全部年份"
        snap_id = self.snapshot_combo.currentData()
        snap_txt = f"快照 #{snap_id}" if snap_id is not None else "即時計算"
        grid_deg = self.gps_grid_spin.value()
        self.prerun_preview_lbl.setText(
            f"開始前預覽（{year_txt}｜{snap_txt}）：可用唯一素材 {total_assets:,} 筆 ｜ 資料庫中缺漏檔案位置 {missing_locs:,} 筆 ｜ "
            f"目前選定精選集：{slug or '無'}（{col_count} 件，其中缺漏 {col_missing} 件）\n"
            f"隱私保護保證：精確 GPS 座標【預設省略（僅輸出 {grid_deg:.2f}° 粗粒度區格）】｜ "
            f"相機序號【省略】｜ 本機絕對路徑【省略】｜ 原始素材【嚴格唯讀不寫入】"
        )

    def _refresh_history(self) -> None:
        self._export_runs = list_export_runs(self.ctx.paths.db_path, limit=40)
        self.history_table.setRowCount(len(self._export_runs))
        for i, r in enumerate(self._export_runs):
            vals = [
                f"#{r['id']}",
                str(r["export_type"]),
                str(r.get("target_name") or "—"),
                str(r["status"]),
                str(r["items_count"]),
                str(r.get("analytics_sha256") or "—")[:12],
                str(r.get("output_checksum_sha256") or "—")[:12],
                str(r["output_path"]),
            ]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setToolTip(txt)
                self.history_table.setItem(i, c, it)

    def _selected_year(self) -> int | None:
        v = self.year_spin.value()
        return v if v > 0 else None

    def _launch_output(self, output_kind: str, title: str, options: dict[str, Any]) -> None:
        if self.ctx.worker.is_busy():
            QMessageBox.information(self, "背景任務執行中", "請先等待目前任務結束或取消。")
            return
        options["cache_dir"] = str(self.ctx.paths.cache_dir)
        options["gps_grid_deg"] = float(self.gps_grid_spin.value())
        snap_id = self.snapshot_combo.currentData()
        if snap_id is not None:
            options["analytics_snapshot_id"] = int(snap_id)
        options["privacy_options"] = {
            "omit_exact_gps": True,
            "gps_grid_deg": float(self.gps_grid_spin.value()),
            "omit_camera_serial": True,
            "omit_private_paths": True,
            "reverse_geocoding": False,
        }
        self._last_output_path = str(options["output_path"])
        self.ctx.worker.start_job(
            job_type=f"output_{output_kind}",
            title=title,
            target=run_output_worker,
            args=(str(self.ctx.paths.db_path), output_kind, options),
        )

    def start_web_wrapped(self) -> None:
        out = self.web_out_edit.text().strip()
        if not out:
            return
        self._launch_output(
            "web_wrapped",
            "產出互動式 Web Wrapped",
            {
                "output_path": out,
                "year": self._selected_year(),
                "title": self.web_title_edit.text().strip() or None,
                "subtitle": self.web_subtitle_edit.text().strip() or None,
            },
        )

    def start_pdf_report(self) -> None:
        out = self.pdf_out_edit.text().strip()
        if not out:
            return
        self._launch_output(
            "pdf_report",
            "產出 A4 繁體中文 PDF 報告",
            {
                "output_path": out,
                "year": self._selected_year(),
                "title": self.pdf_title_edit.text().strip() or None,
                "closing_note": self.pdf_closing_edit.text().strip() or None,
                "keep_html": self.pdf_keep_html_chk.isChecked(),
            },
        )

    def start_annual_video(self) -> None:
        slug = self.collection_combo.currentData() or ""
        if not slug:
            QMessageBox.warning(self, "需要精選集", "年度回顧影片需要至少一個已加入素材的精選集。")
            return
        out = self.vid_out_edit.text().strip()
        if not out:
            return
        self._launch_output(
            "annual_video",
            "渲染年度回顧影片 (FFmpeg)",
            {
                "collection": str(slug),
                "output_path": out,
                "year": self._selected_year(),
                "title": self.vid_title_edit.text().strip() or None,
                "aspect": self.vid_aspect_combo.currentText(),
                "fps": int(self.vid_fps_combo.currentText()),
                "ken_burns": self.vid_ken_burns_chk.isChecked(),
                "month_chapters": self.vid_chapters_chk.isChecked(),
                "preview": self.vid_preview_chk.isChecked(),
                "audio_path": self.vid_audio_edit.text().strip() or None,
            },
        )

    def start_collection_export(self) -> None:
        slug = self.collection_combo.currentData() or ""
        if not slug:
            QMessageBox.warning(self, "需要精選集", "請先在「年度洞察與精選」建立精選集並加入照片。")
            return
        out = self.col_out_edit.text().strip()
        if not out:
            return
        self._launch_output(
            "collection_photos",
            "匯出年度精選相片集 (Copy-Only)",
            {
                "collection": str(slug),
                "output_path": out,
                "mode": self.col_mode_combo.currentData() or "original",
                "max_edge": self.col_max_edge_spin.value(),
            },
        )

    def _on_job_started(self, _jid: str, job_type: str, title: str) -> None:
        is_out = job_type.startswith("output_")
        self.cancel_output_btn.setEnabled(is_out)
        for b in (self.run_web_btn, self.run_pdf_btn, self.run_video_btn, self.run_col_btn):
            b.setEnabled(False)
        if is_out:
            self.job_status_lbl.setText(f"進行中：{title}")

    def _on_job_event(self, ev: JobEvent) -> None:
        if ev.job_type.startswith("output_"):
            self.job_status_lbl.setText(ev.message)

    def _on_job_finished(self, _jid: str, job_type: str, result: Any, error: Any) -> None:
        self.cancel_output_btn.setEnabled(False)
        for b in (self.run_web_btn, self.run_pdf_btn, self.run_video_btn, self.run_col_btn):
            b.setEnabled(True)
        if job_type.startswith("output_"):
            if error:
                self.job_status_lbl.setText(f"輸出失敗：{str(error).splitlines()[0]}")
            else:
                self.job_status_lbl.setText(f"輸出完成：{self._last_output_path or ''}")
                self.open_last_btn.setEnabled(
                    bool(self._last_output_path and Path(self._last_output_path).exists())
                )
        self._refresh_history()

    def _open_last_output(self) -> None:
        if self._last_output_path:
            open_folder_in_finder(self._last_output_path)

    def _open_selected_export_run(self) -> None:
        row = self.history_table.currentRow()
        if 0 <= row < len(self._export_runs):
            open_folder_in_finder(str(self._export_runs[row]["output_path"]))
