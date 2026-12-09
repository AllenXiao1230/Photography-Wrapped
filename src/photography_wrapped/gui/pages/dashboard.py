"""Page 1: Dashboard — truthful empty-DB onboarding, KPI overview, source health, and recent outputs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import (
    KpiCard,
    format_bytes,
    format_percent,
    open_folder_in_finder,
)
from photography_wrapped.gui.pages.settings import collect_doctor_checks
from photography_wrapped.services.dashboard_service import ANNUAL_OUTPUT_TYPES, get_dashboard_state

OUTPUT_LABELS = {
    "web_wrapped": "互動式 Web Wrapped",
    "pdf_report": "A4 繁體中文 PDF 報告",
    "annual_video": "年度回顧影片 (FFmpeg)",
    "collection_photos": "年度精選相片集",
}


class DashboardPage(QWidget):
    """Unified Dashboard showing truthful DB state (never shows fake stats on empty DB)."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._state: dict[str, Any] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        self.main_layout = QVBoxLayout(body)
        self.main_layout.setContentsMargins(24, 20, 24, 24)
        self.main_layout.setSpacing(16)

        # Header
        hdr = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("總覽 Dashboard")
        title.setObjectName("PageTitle")
        subtitle = QLabel("單一可追溯事實來源：所有數據均即時查自本機 SQLite 資料庫，絕不使用假資料。")
        subtitle.setObjectName("PageSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        hdr.addLayout(title_box, 1)

        self.refresh_btn = QPushButton("重新整理")
        self.refresh_btn.clicked.connect(self.refresh)
        hdr.addWidget(self.refresh_btn)
        self.main_layout.addLayout(hdr)

        # Empty DB Onboarding Card (shown ONLY when DB is empty)
        self.empty_card = QFrame()
        self.empty_card.setObjectName("Card")
        empty_lay = QVBoxLayout(self.empty_card)
        empty_lay.setContentsMargins(20, 18, 20, 18)
        empty_lay.setSpacing(10)
        empty_title = QLabel("歡迎使用 Photography Wrapped 2026 — 本機隱私安全引導")
        empty_title.setObjectName("SectionTitle")
        empty_desc = QLabel(
            "所有資料預設皆保存在您的 Mac 本機（SQLite、Staging、Cache 與 Outputs 均位於 App 自有目錄，與原始素材完全隔離）。\n"
            "目前本機資料庫尚無已索引素材，系統在掃描完成前絕不顯示任何假統計數字。"
        )
        empty_desc.setWordWrap(True)
        self.welcome_env_lbl = QLabel("")
        self.welcome_env_lbl.setWordWrap(True)
        self.welcome_env_lbl.setObjectName("KpiLabel")
        empty_lay.addWidget(empty_title)
        empty_lay.addWidget(empty_desc)
        empty_lay.addWidget(self.welcome_env_lbl)

        empty_btns = QHBoxLayout()
        btn_go_sources = QPushButton("步驟 1：加入唯讀來源（免複製照片）")
        btn_go_sources.setObjectName("PrimaryButton")
        btn_go_sources.clicked.connect(lambda: self.ctx.navigate_to("sources"))
        btn_go_immich = QPushButton("同步 Immich 純 Metadata/EXIF（不下載照片）")
        btn_go_immich.clicked.connect(lambda: self.ctx.navigate_to("staging", {"tab": "immich"}))
        btn_go_scanner = QPushButton("前往掃描引擎")
        btn_go_scanner.clicked.connect(lambda: self.ctx.navigate_to("scanner"))
        btn_go_settings = QPushButton("檢視詳細環境診斷 (Doctor)")
        btn_go_settings.clicked.connect(lambda: self.ctx.navigate_to("settings"))
        empty_btns.addWidget(btn_go_sources)
        empty_btns.addWidget(btn_go_immich)
        empty_btns.addWidget(btn_go_scanner)
        empty_btns.addWidget(btn_go_settings)
        empty_btns.addStretch(1)
        empty_lay.addLayout(empty_btns)
        self.main_layout.addWidget(self.empty_card)

        # In-progress indicator banner (§14.4: numbers during active scan must be clearly marked)
        self.in_progress_banner = QLabel(
            "背景任務進行中 — 下方顯示之統計數據為目前已提交紀錄（進行中），任務結束後將自動更新為最終結果。"
        )
        self.in_progress_banner.setObjectName("WarningBanner")
        self.in_progress_banner.setWordWrap(True)
        self.in_progress_banner.setVisible(False)
        self.main_layout.addWidget(self.in_progress_banner)

        # Resumable Tasks Alert Banner
        self.resume_banner = QFrame()
        self.resume_banner.setObjectName("Card")
        res_lay = QHBoxLayout(self.resume_banner)
        res_lay.setContentsMargins(14, 10, 14, 10)
        self.resume_banner_lbl = QLabel("")
        self.resume_banner_lbl.setWordWrap(True)
        self.resume_action_btn = QPushButton("繼續任務")
        self.resume_action_btn.setObjectName("PrimaryButton")
        self.resume_action_btn.clicked.connect(self._on_resume_banner_clicked)
        res_lay.addWidget(self.resume_banner_lbl, 1)
        res_lay.addWidget(self.resume_action_btn)
        self.resume_banner.setVisible(False)
        self.main_layout.addWidget(self.resume_banner)
        self._banner_resume_target: tuple[str, dict[str, Any]] | None = None

        # Populated KPI Grid
        self.kpi_container = QWidget()
        kpi_grid = QGridLayout(self.kpi_container)
        kpi_grid.setContentsMargins(0, 0, 0, 0)
        kpi_grid.setSpacing(12)

        self.kpi_unique = KpiCard("唯一媒體資產 (SHA-256 去重)")
        self.kpi_physical = KpiCard("實體檔案總數 (含複本)")
        self.kpi_orig_edited = KpiCard("原始檔 / 已確認成品")
        self.kpi_unclassified = KpiCard("待分類 / 未確認 JPEG")
        self.kpi_size = KpiCard("唯一容量 / 實體容量")
        self.kpi_quality = KpiCard("Metadata 與日期覆蓋率")
        self.kpi_dups = KpiCard("待檢視重複檔案群組")

        kpi_grid.addWidget(self.kpi_unique, 0, 0)
        kpi_grid.addWidget(self.kpi_physical, 0, 1)
        kpi_grid.addWidget(self.kpi_orig_edited, 0, 2)
        kpi_grid.addWidget(self.kpi_unclassified, 0, 3)
        kpi_grid.addWidget(self.kpi_size, 1, 0)
        kpi_grid.addWidget(self.kpi_quality, 1, 1, 1, 2)
        kpi_grid.addWidget(self.kpi_dups, 1, 3)
        self.main_layout.addWidget(self.kpi_container)

        # Quick links row
        quick_row = QHBoxLayout()
        for label, key in (
            ("管理來源", "sources"),
            ("開始掃描", "scanner"),
            ("檢視媒體庫", "library"),
            ("檢視重複群組", "duplicates"),
            ("年度洞察與精選", "insights"),
            ("輸出中心", "outputs"),
        ):
            b = QPushButton(label)
            b.clicked.connect(lambda _c=False, k=key: self.ctx.navigate_to(k))
            quick_row.addWidget(b)
        quick_row.addStretch(1)
        self.main_layout.addLayout(quick_row)

        # Sources Health Section
        src_title = QLabel("各素材來源健康度與上次掃描")
        src_title.setObjectName("SectionTitle")
        self.main_layout.addWidget(src_title)

        self.sources_table = QTableWidget(0, 6)
        self.sources_table.setHorizontalHeaderLabels(
            ["來源名稱", "類型", "掛載狀態", "已索引檔案", "待重試錯誤", "上次掃描狀態"]
        )
        self.sources_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.sources_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sources_table.setAlternatingRowColors(True)
        self.sources_table.setMinimumHeight(140)
        self.main_layout.addWidget(self.sources_table)

        # Four Annual Outputs Summary Section
        out_title = QLabel("四項年度成果最近產出狀態")
        out_title.setObjectName("SectionTitle")
        self.main_layout.addWidget(out_title)

        out_grid = QGridLayout()
        out_grid.setSpacing(10)
        self._output_cards: dict[str, tuple[QLabel, QPushButton]] = {}
        for idx, otype in enumerate(ANNUAL_OUTPUT_TYPES):
            card = QFrame()
            card.setObjectName("Card")
            clay = QVBoxLayout(card)
            clay.setContentsMargins(12, 10, 12, 10)
            clay.setSpacing(6)
            lbl_name = QLabel(OUTPUT_LABELS[otype])
            lbl_name.setObjectName("SectionTitle")
            lbl_status = QLabel("尚未產出")
            lbl_status.setObjectName("KpiLabel")
            lbl_status.setWordWrap(True)
            btn_open = QPushButton("前往輸出中心")
            btn_open.clicked.connect(lambda _c=False, t=otype: self._on_output_card_btn(t))
            clay.addWidget(lbl_name)
            clay.addWidget(lbl_status)
            clay.addWidget(btn_open)
            self._output_cards[otype] = (lbl_status, btn_open)
            out_grid.addWidget(card, idx // 2, idx % 2)
        self.main_layout.addLayout(out_grid)
        self.main_layout.addStretch(1)

        self.ctx.worker.job_started.connect(lambda *_: self.in_progress_banner.setVisible(True))
        self.ctx.worker.job_finished.connect(lambda *_: self.in_progress_banner.setVisible(False))
        self.ctx.worker.data_changed.connect(lambda _: self.refresh())
        self.refresh()

    def _update_welcome_env_summary(self) -> None:
        checks = collect_doctor_checks(self.ctx.paths)
        missing = [f"{name}（{detail}）" for name, st, detail in checks if st in ("warning", "error") and name != "本機資料庫"]
        ok_tools = [name for name, st, _ in checks if st == "ok" and name in ("Python", "ExifTool", "FFprobe", "FFmpeg", "Headless Chrome (PDF/字卡)")]
        lines = [
            f"App 自有路徑：DB={self.ctx.paths.db_path} ｜ Staging={self.ctx.paths.staging_path} ｜ Outputs={self.ctx.paths.output_path}",
            f"已就緒工具：{', '.join(ok_tools) if ok_tools else '檢查中'}",
        ]
        if missing:
            lines.append("需留意工具：" + "；".join(missing))
        self.welcome_env_lbl.setText("\n".join(lines))

    def refresh(self) -> None:
        self._state = get_dashboard_state(self.ctx.paths.db_path)
        self.in_progress_banner.setVisible(self.ctx.worker.is_busy())
        is_empty = bool(self._state.get("is_empty", True))
        self.empty_card.setVisible(is_empty)
        self.kpi_container.setVisible(not is_empty)
        if is_empty:
            self._update_welcome_env_summary()

        if not is_empty:
            ov = self._state["overview"]
            cls = self._state["classification"]
            mc = self._state["metadata_coverage"]
            self.kpi_unique.set_metric(
                f"{ov['unique_assets']:,}",
                f"相片/影片依 SHA-256 去重",
            )
            self.kpi_physical.set_metric(
                f"{ov['physical_files']:,}",
                f"重複複本：{ov['exact_duplicate_extra_files']:,} 份",
            )
            self.kpi_orig_edited.set_metric(
                f"{cls['confirmed_original']['unique_assets']:,} / {cls['confirmed_edited']['unique_assets']:,}",
                f"疑似成品：{cls['possibly_edited']['unique_assets']:,}",
            )
            self.kpi_unclassified.set_metric(
                f"{cls['unclassified']['unique_assets']:,}",
                f"其中 jpeg_unclassified：{cls['jpeg_unclassified']['unique_assets']:,}",
            )
            self.kpi_size.set_metric(
                format_bytes(ov["unique_bytes"]),
                f"實體總佔用：{format_bytes(ov['physical_bytes'])}",
            )
            self.kpi_quality.set_metric(
                f"相片 EXIF {format_percent(mc['photos']['ok_rate'])} ｜ 影片 {format_percent(mc['videos']['ok_rate'])}",
                f"具可信拍攝日期：{format_percent(mc['photos']['with_capture_time_rate'])}",
            )
            unrev = int(self._state.get("unreviewed_duplicates_count", 0))
            self.kpi_dups.set_metric(
                f"{unrev:,} 組",
                "僅供人工檢視（永不自動刪除）",
            )

        # Resumable banner
        paused_scans = self._state.get("paused_scans") or []
        incomplete_batches = [
            b
            for b in (self._state.get("incomplete_staging_batches") or [])
            if b.get("status") in ("paused", "cancelled")
        ]
        self._banner_resume_target = None
        if paused_scans:
            cp = paused_scans[0]
            self._banner_resume_target = ("scan", cp)
            self.resume_banner_lbl.setText(
                f"偵測到已暫停的掃描任務 #{cp['scan_run_id']}（來源：{cp['source_id']}，已處理 {cp['files_processed']} 檔）"
            )
            self.resume_banner.setVisible(True)
        elif incomplete_batches:
            b = incomplete_batches[0]
            self._banner_resume_target = ("import_staging", b)
            self.resume_banner_lbl.setText(
                f"偵測到未完成的 Import Staging 批次 #{b['id']}（{b['label']}，狀態：{b['status']}，已複製 {b['files_copied']}/{b['files_total']}）"
            )
            self.resume_banner.setVisible(True)
        else:
            self.resume_banner.setVisible(False)

        # Sources table
        sources = self._state.get("sources") or []
        self.sources_table.setRowCount(len(sources))
        for row_idx, s in enumerate(sources):
            val = s.get("validation") or {}
            if not s.get("enabled"):
                st_text = "已停用（保留紀錄）"
            elif val.get("offline"):
                st_text = "離線 Offline"
            elif val.get("available") and val.get("readable"):
                st_text = "在線可讀（唯讀）"
            else:
                st_text = "需檢查權限/路徑"
            last_run = s.get("last_scan_run")
            last_txt = (
                f"{last_run['status']} ({str(last_run.get('finished_at') or last_run.get('started_at') or '')[:19]})"
                if last_run
                else "尚未掃描"
            )
            vals = [
                f"{s['name']} ({s['id']})",
                s["source_type"],
                st_text,
                f"{s['available_files']} 可用 / {s['missing_files']} 缺漏",
                str(s["pending_retryable_errors"]),
                last_txt,
            ]
            for col_idx, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.sources_table.setItem(row_idx, col_idx, item)

        # Recent outputs cards
        recent = self._state.get("recent_outputs") or {}
        for otype in ANNUAL_OUTPUT_TYPES:
            lbl, btn = self._output_cards[otype]
            rec = recent.get(otype)
            if rec:
                out_path = str(rec.get("output_path") or "")
                exists = Path(out_path).exists() if out_path else False
                lbl.setText(
                    f"狀態：{rec['status']} ｜ 項目：{rec['items_count']} ｜ 時間：{str(rec['created_at'])[:19]}\n"
                    f"位置：{out_path}"
                )
                btn.setText("在 Finder 開啟" if exists else "前往輸出中心")
            else:
                lbl.setText("尚未產出")
                btn.setText("前往輸出中心")

    def _on_resume_banner_clicked(self) -> None:
        if self._banner_resume_target is not None:
            job_type, ref = self._banner_resume_target
            self.ctx.request_resume(job_type, ref)

    def _on_output_card_btn(self, otype: str) -> None:
        rec = (self._state.get("recent_outputs") or {}).get(otype)
        if rec and rec.get("output_path") and Path(str(rec["output_path"])).exists():
            open_folder_in_finder(str(rec["output_path"]))
        else:
            self.ctx.navigate_to("outputs", {"output_type": otype})
