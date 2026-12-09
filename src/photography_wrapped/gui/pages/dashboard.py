"""Page 1: Dashboard — guided 4-step workflow bar, truthful onboarding, clickable KPIs, source health, and recent outputs."""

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
from photography_wrapped.gui.pages.settings import collect_doctor_checks
from photography_wrapped.gui.utils import (
    KpiCard,
    format_bytes,
    format_percent,
    friendly_scan_status,
    friendly_source_type,
    open_folder_in_finder,
    tint_status_item,
)
from photography_wrapped.services.dashboard_service import ANNUAL_OUTPUT_TYPES, get_dashboard_state

OUTPUT_LABELS = {
    "web_wrapped": "🌐 互動式 Web Wrapped",
    "pdf_report": "📄 A4 繁體中文 PDF 報告",
    "annual_video": "🎬 年度回顧影片 (FFmpeg)",
    "collection_photos": "🖼️ 年度精選相片集",
}


class DashboardPage(QWidget):
    """Unified Dashboard showing truthful DB state, guided progress, and clickable drill-down KPIs."""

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
        title_box.setSpacing(2)
        title = QLabel("總覽 Dashboard")
        title.setObjectName("PageTitle")
        subtitle = QLabel("本機單一事實來源：所有數據即時查自 SQLite 資料庫，全來源預設「純 Metadata / EXIF」不複製原圖。")
        subtitle.setObjectName("PageSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        hdr.addLayout(title_box, 1)

        self.refresh_btn = QPushButton("↻ 重新整理")
        self.refresh_btn.clicked.connect(self._on_manual_refresh)
        hdr.addWidget(self.refresh_btn)
        self.main_layout.addLayout(hdr)

        # Guided 4-Step Workflow Progress Bar (always visible, clickable)
        step_row = QHBoxLayout()
        step_row.setSpacing(8)
        self._step_buttons: list[tuple[str, str, QPushButton]] = []
        step_defs = [
            ("sources", "1. 連接來源 / Immich", lambda: self.ctx.navigate_to("staging", {"tab": "immich"})),
            ("scan", "2. 同步 Metadata", lambda: self.ctx.navigate_to("scanner")),
            ("insights", "3. 檢視洞察與精選", lambda: self.ctx.navigate_to("insights")),
            ("outputs", "4. 產出年度回顧", lambda: self.ctx.navigate_to("outputs")),
        ]
        for key, label, handler in step_defs:
            btn = QPushButton(label)
            btn.setObjectName("StepperBtn")
            btn.setProperty("step_state", "todo")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(handler)
            step_row.addWidget(btn, 1)
            self._step_buttons.append((key, label, btn))
        self.main_layout.addLayout(step_row)

        # Empty DB Onboarding Card (shown ONLY when DB is empty)
        self.empty_card = QFrame()
        self.empty_card.setObjectName("AccentCard")
        empty_lay = QVBoxLayout(self.empty_card)
        empty_lay.setContentsMargins(20, 18, 20, 18)
        empty_lay.setSpacing(12)

        empty_title = QLabel("✨ 歡迎使用 Photography Wrapped 2026 — 開始您的年度攝影回顧")
        empty_title.setObjectName("SectionTitle")
        empty_desc = QLabel(
            "所有資料均保存在您的 Mac 本機，且所有來源皆支援「零複製純 Metadata / EXIF 模式」以極大化節省空間。\n"
            "目前尚未索引任何素材，請選擇下方任一方式開始（掃描前絕不顯示假數字）："
        )
        empty_desc.setWordWrap(True)
        empty_lay.addWidget(empty_title)
        empty_lay.addWidget(empty_desc)

        empty_btns = QHBoxLayout()
        empty_btns.setSpacing(10)
        btn_go_immich = QPushButton("☁️ 同步 Immich 純 Metadata / EXIF（不下載照片・0 B）")
        btn_go_immich.setObjectName("PrimaryButton")
        btn_go_immich.clicked.connect(lambda: self.ctx.navigate_to("staging", {"tab": "immich"}))

        btn_go_sources = QPushButton("📁 加入本機 / SD / 外接硬碟（免複製唯讀掃描）")
        btn_go_sources.setObjectName("SuccessButton")
        btn_go_sources.clicked.connect(lambda: self.ctx.navigate_to("sources"))

        btn_go_scanner = QPushButton("🔍 前往掃描引擎")
        btn_go_scanner.clicked.connect(lambda: self.ctx.navigate_to("scanner"))

        btn_go_settings = QPushButton("⚙️ 環境診斷 (Doctor)")
        btn_go_settings.setObjectName("GhostButton")
        btn_go_settings.clicked.connect(lambda: self.ctx.navigate_to("settings"))

        empty_btns.addWidget(btn_go_immich)
        empty_btns.addWidget(btn_go_sources)
        empty_btns.addWidget(btn_go_scanner)
        empty_btns.addWidget(btn_go_settings)
        empty_btns.addStretch(1)
        empty_lay.addLayout(empty_btns)

        self.welcome_env_lbl = QLabel("")
        self.welcome_env_lbl.setWordWrap(True)
        self.welcome_env_lbl.setObjectName("KpiLabel")
        empty_lay.addWidget(self.welcome_env_lbl)
        self.main_layout.addWidget(self.empty_card)

        # In-progress indicator banner (§14.4)
        self.in_progress_banner = QLabel(
            "⏳ 背景任務進行中 — 下方顯示之統計數據為目前已提交紀錄（進行中），任務結束後將自動更新為最終結果。"
        )
        self.in_progress_banner.setObjectName("WarningBanner")
        self.in_progress_banner.setWordWrap(True)
        self.in_progress_banner.setVisible(False)
        self.main_layout.addWidget(self.in_progress_banner)

        # Resumable Tasks Alert Banner
        self.resume_banner = QFrame()
        self.resume_banner.setObjectName("AccentCard")
        res_lay = QHBoxLayout(self.resume_banner)
        res_lay.setContentsMargins(16, 10, 16, 10)
        self.resume_banner_lbl = QLabel("")
        self.resume_banner_lbl.setWordWrap(True)
        self.resume_action_btn = QPushButton("▶ 繼續任務")
        self.resume_action_btn.setObjectName("PrimaryButton")
        self.resume_action_btn.clicked.connect(self._on_resume_banner_clicked)
        res_lay.addWidget(self.resume_banner_lbl, 1)
        res_lay.addWidget(self.resume_action_btn)
        self.resume_banner.setVisible(False)
        self.main_layout.addWidget(self.resume_banner)
        self._banner_resume_target: tuple[str, dict[str, Any]] | None = None

        # Populated Clickable KPI Grid
        self.kpi_container = QWidget()
        kpi_grid = QGridLayout(self.kpi_container)
        kpi_grid.setContentsMargins(0, 0, 0, 0)
        kpi_grid.setSpacing(12)

        self.kpi_unique = KpiCard(
            "唯一媒體資產（SHA-256 去重）",
            on_click=lambda: self.ctx.navigate_to("library"),
            click_tooltip="點擊開啟媒體庫檢視全部資產",
        )
        self.kpi_physical = KpiCard(
            "實體／遠端檔案紀錄總數",
            on_click=lambda: self.ctx.navigate_to("sources"),
            click_tooltip="點擊管理各素材來源",
        )
        self.kpi_orig_edited = KpiCard(
            "原始檔 / 已確認成品",
            on_click=lambda: self.ctx.navigate_to("library"),
            click_tooltip="點擊前往媒體庫依分類篩選",
        )
        self.kpi_unclassified = KpiCard(
            "待分類 / 未確認 JPEG",
            on_click=lambda: self.ctx.navigate_to("library", {"asset_role": "jpeg_unclassified"}),
            click_tooltip="點擊直接檢視所有待分類 JPEG",
        )
        self.kpi_size = KpiCard(
            "索引統計容量（原檔容量）",
            on_click=lambda: self.ctx.navigate_to("insights"),
            click_tooltip="點擊前往年度洞察報告",
        )
        self.kpi_quality = KpiCard(
            "EXIF 與可信日期覆蓋率",
            on_click=lambda: self.ctx.navigate_to("insights"),
            click_tooltip="點擊檢視完整年度洞察與資料品質",
        )
        self.kpi_dups = KpiCard(
            "待檢視重複檔案群組",
            on_click=lambda: self.ctx.navigate_to("duplicates"),
            click_tooltip="點擊進入重複檔案檢視（永不自動刪檔）",
        )

        kpi_grid.addWidget(self.kpi_unique, 0, 0)
        kpi_grid.addWidget(self.kpi_physical, 0, 1)
        kpi_grid.addWidget(self.kpi_orig_edited, 0, 2)
        kpi_grid.addWidget(self.kpi_unclassified, 0, 3)
        kpi_grid.addWidget(self.kpi_size, 1, 0)
        kpi_grid.addWidget(self.kpi_quality, 1, 1, 1, 2)
        kpi_grid.addWidget(self.kpi_dups, 1, 3)
        self.main_layout.addWidget(self.kpi_container)

        # Quick Actions Bar
        quick_row = QHBoxLayout()
        quick_row.setSpacing(8)
        for label, key, params in (
            ("☁️ 同步 Immich Metadata", "staging", {"tab": "immich"}),
            ("📁 管理唯讀來源", "sources", None),
            ("🔍 執行掃描", "scanner", None),
            ("🖼️ 瀏覽媒體庫", "library", None),
            ("✨ 年度洞察與精選", "insights", None),
            ("🎁 前往輸出中心", "outputs", None),
        ):
            b = QPushButton(label)
            b.clicked.connect(lambda _c=False, k=key, p=params: self.ctx.navigate_to(k, p))
            quick_row.addWidget(b)
        quick_row.addStretch(1)
        self.main_layout.addLayout(quick_row)

        # Sources Health Section
        src_hdr = QHBoxLayout()
        src_title = QLabel("各素材來源健康度與上次同步狀態")
        src_title.setObjectName("SectionTitle")
        src_hdr.addWidget(src_title)
        src_hdr.addStretch(1)
        add_src_quick = QPushButton("+ 管理或新增來源 →")
        add_src_quick.setObjectName("GhostButton")
        add_src_quick.clicked.connect(lambda: self.ctx.navigate_to("sources"))
        src_hdr.addWidget(add_src_quick)
        self.main_layout.addLayout(src_hdr)

        self.sources_table = QTableWidget(0, 6)
        self.sources_table.setHorizontalHeaderLabels(
            ["來源名稱", "類型", "連線 / 掛載狀態", "已索引項目", "待重試錯誤", "上次掃描 / 同步"]
        )
        self.sources_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.sources_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sources_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.sources_table.setAlternatingRowColors(True)
        self.sources_table.setMinimumHeight(140)
        self.main_layout.addWidget(self.sources_table)

        # Four Annual Outputs Summary Section
        out_hdr = QHBoxLayout()
        out_title = QLabel("四項年度成果最近產出狀態")
        out_title.setObjectName("SectionTitle")
        out_hdr.addWidget(out_title)
        out_hdr.addStretch(1)
        go_out_quick = QPushButton("前往輸出中心 →")
        go_out_quick.setObjectName("GhostButton")
        go_out_quick.clicked.connect(lambda: self.ctx.navigate_to("outputs"))
        out_hdr.addWidget(go_out_quick)
        self.main_layout.addLayout(out_hdr)

        out_grid = QGridLayout()
        out_grid.setSpacing(12)
        self._output_cards: dict[str, tuple[QLabel, QPushButton]] = {}
        for idx, otype in enumerate(ANNUAL_OUTPUT_TYPES):
            card = QFrame()
            card.setObjectName("Card")
            clay = QVBoxLayout(card)
            clay.setContentsMargins(14, 12, 14, 12)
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

    def _on_manual_refresh(self) -> None:
        self.refresh()
        self.ctx.notify("已更新最新資料庫統計", "info")

    def _update_stepper(self, sources: list[dict[str, Any]], is_empty: bool, recent_outputs: dict[str, Any]) -> None:
        has_sources = len(sources) > 0
        has_assets = not is_empty
        has_outputs = any(bool(recent_outputs.get(t)) for t in ANNUAL_OUTPUT_TYPES)

        states = {
            "sources": "done" if has_sources else "active",
            "scan": "done" if has_assets else ("active" if has_sources else "todo"),
            "insights": "done" if has_outputs else ("active" if has_assets else "todo"),
            "outputs": "done" if has_outputs else ("active" if has_assets else "todo"),
        }
        prefix = {"done": "✓ ", "active": "● ", "todo": "○ "}
        for key, base_label, btn in self._step_buttons:
            st = states[key]
            btn.setText(f"{prefix[st]}{base_label}")
            btn.setProperty("step_state", st)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _update_welcome_env_summary(self) -> None:
        checks = collect_doctor_checks(self.ctx.paths)
        missing = [
            f"{name}（{detail}）"
            for name, st, detail in checks
            if st in ("warning", "error") and name != "本機資料庫"
        ]
        ok_tools = [
            name
            for name, st, _ in checks
            if st == "ok"
            and name in ("Python", "ExifTool", "FFprobe", "FFmpeg", "Headless Chrome (PDF/字卡)")
        ]
        lines = [
            f"已就緒本機工具：{', '.join(ok_tools) if ok_tools else '檢查中'}",
            f"App 自有路徑：DB={self.ctx.paths.db_path} ｜ Staging={self.ctx.paths.staging_path} ｜ Outputs={self.ctx.paths.output_path}",
        ]
        if missing:
            lines.append("⚠ 需留意工具：" + "；".join(missing))
        self.welcome_env_lbl.setText("\n".join(lines))

    def refresh(self) -> None:
        self._state = get_dashboard_state(self.ctx.paths.db_path)
        self.in_progress_banner.setVisible(self.ctx.worker.is_busy())
        is_empty = bool(self._state.get("is_empty", True))
        sources = self._state.get("sources") or []
        recent = self._state.get("recent_outputs") or {}

        self._update_stepper(sources, is_empty, recent)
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
                "點擊瀏覽媒體庫 →",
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
                f"jpeg_unclassified：{cls['jpeg_unclassified']['unique_assets']:,}（點擊分類 →）",
            )
            self.kpi_size.set_metric(
                format_bytes(ov["unique_bytes"]),
                f"總計含複本：{format_bytes(ov['physical_bytes'])}",
            )
            self.kpi_quality.set_metric(
                f"相片 EXIF {format_percent(mc['photos']['ok_rate'])} ｜ 影片 {format_percent(mc['videos']['ok_rate'])}",
                f"具可信拍攝日期：{format_percent(mc['photos']['with_capture_time_rate'])}（點擊看洞察 →）",
            )
            unrev = int(self._state.get("unreviewed_duplicates_count", 0))
            self.kpi_dups.set_metric(
                f"{unrev:,} 組",
                "點擊人工檢視（永不自動刪除）→",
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
                f"⏸ 偵測到已暫停的掃描任務 #{cp['scan_run_id']}（來源：{cp['source_id']}，已處理 {cp['files_processed']} 檔）"
            )
            self.resume_banner.setVisible(True)
        elif incomplete_batches:
            b = incomplete_batches[0]
            self._banner_resume_target = ("import_staging", b)
            self.resume_banner_lbl.setText(
                f"⏸ 偵測到未完成的 Import Staging 批次 #{b['id']}（{b['label']}，狀態：{friendly_scan_status(str(b['status']))}，已複製 {b['files_copied']}/{b['files_total']}）"
            )
            self.resume_banner.setVisible(True)
        else:
            self.resume_banner.setVisible(False)

        # Sources table
        self.sources_table.setRowCount(len(sources))
        for row_idx, s in enumerate(sources):
            val = s.get("validation") or {}
            if not s.get("enabled"):
                st_text, st_lvl = "已停用（保留紀錄）", "muted"
            elif val.get("remote_metadata_only"):
                st_text, st_lvl = "☁️ 遠端純 Metadata（0 B）", "info"
            elif val.get("offline"):
                st_text, st_lvl = "⚠ 離線 Offline", "warning"
            elif val.get("available") and val.get("readable"):
                st_text, st_lvl = "✓ 在線可讀（唯讀）", "ok"
            else:
                st_text, st_lvl = "✕ 需檢查權限/路徑", "error"

            last_run = s.get("last_scan_run")
            if last_run:
                st_raw = str(last_run["status"])
                st_zh = friendly_scan_status(st_raw)
                ts_str = str(last_run.get("finished_at") or last_run.get("started_at") or "")[:19]
                last_txt = f"{st_zh} ({ts_str})"
            else:
                last_txt = "尚未掃描"

            vals = [
                f"{s['name']} ({s['id']})",
                friendly_source_type(str(s["source_type"])),
                st_text,
                f"{s['available_files']:,} 可用 / {s['missing_files']:,} 缺漏",
                str(s["pending_retryable_errors"]),
                last_txt,
            ]
            for col_idx, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                item.setToolTip(txt)
                if col_idx == 2:
                    tint_status_item(item, st_lvl)
                elif col_idx == 4 and int(s["pending_retryable_errors"]) > 0:
                    tint_status_item(item, "warning")
                self.sources_table.setItem(row_idx, col_idx, item)

        # Recent outputs cards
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
                btn.setText("📂 在 Finder 開啟結果" if exists else "前往輸出中心")
            else:
                lbl.setText("尚未產出 — 完成索引後即可於輸出中心一鍵產生")
                btn.setText("前往輸出中心 →")

    def _on_resume_banner_clicked(self) -> None:
        if self._banner_resume_target is None:
            return
        job_type, ref = self._banner_resume_target
        self.ctx.request_resume(job_type, ref)

    def _on_output_card_btn(self, otype: str) -> None:
        rec = (self._state.get("recent_outputs") or {}).get(otype)
        if rec and rec.get("output_path") and Path(str(rec["output_path"])).exists():
            open_folder_in_finder(str(rec["output_path"]))
            return
        self.ctx.navigate_to("outputs", {"output_type": otype})
