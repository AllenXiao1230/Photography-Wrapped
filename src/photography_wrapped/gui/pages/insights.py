"""Page 7: Insights & 2026 Picks — Analytics snapshots with Library drill-down + persistent Picks editor."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import KpiCard, format_percent
from photography_wrapped.review.collections import (
    add_to_collection,
    create_collection,
    get_collection,
    list_collections,
    remove_from_collection,
    reorder_collection,
    set_collection_cover,
)
from photography_wrapped.review.labels import get_asset_labels, tag_asset
from photography_wrapped.services.snapshot_service import (
    create_and_save_snapshot,
    get_analytics_snapshot,
    list_analytics_snapshots,
)
from photography_wrapped.web.browser_api import query_assets


def _ascii_bar(value: int, maximum: int, width: int = 16) -> str:
    if maximum <= 0 or value <= 0:
        return ""
    filled = max(1, int(round((value / maximum) * width)))
    return "█" * filled


class _NewCollectionDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("建立新的年度精選集")
        self.setMinimumWidth(400)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.slug_edit = QLineEdit("picks-2026")
        self.title_edit = QLineEdit("2026 年度精選")
        self.year_spin = QSpinBox()
        self.year_spin.setRange(2000, 2100)
        self.year_spin.setValue(2026)
        self.desc_edit = QLineEdit()
        self.desc_edit.setPlaceholderText("精選集簡介（選填）")
        form.addRow("識別代碼 (slug)：", self.slug_edit)
        form.addRow("標題：", self.title_edit)
        form.addRow("年份：", self.year_spin)
        form.addRow("說明：", self.desc_edit)
        lay.addLayout(form)
        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)


class InsightsAndPicksPage(QWidget):
    """Dual-tab page: Tab 1 = Analytics Insights (with Library drill-down), Tab 2 = 2026 Picks."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._current_snapshot: dict[str, Any] | None = None
        self._monthly_rows: list[dict[str, Any]] = []
        self._camera_rows: list[dict[str, Any]] = []
        self._lens_rows: list[dict[str, Any]] = []
        self._current_collection: dict[str, Any] | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)

        title = QLabel("年度洞察與精選 Insights & 2026 Picks")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        self.tabs = QTabWidget()
        self.insights_tab = self._build_insights_tab()
        self.picks_tab = self._build_picks_tab()
        self.tabs.addTab(self.insights_tab, "年度洞察 Insights")
        self.tabs.addTab(self.picks_tab, "2026 Picks 精選管理")
        lay.addWidget(self.tabs, 1)

        self.ctx.worker.data_changed.connect(lambda _: self.refresh())
        self.refresh()

    # ------------------------------------------------------------------
    # Tab 1: Insights
    # ------------------------------------------------------------------
    def _build_insights_tab(self) -> QWidget:
        tab = QWidget()
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(0, 8, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(14, 12, 14, 16)
        lay.setSpacing(12)

        # Snapshot toolbar
        bar = QHBoxLayout()
        bar.addWidget(QLabel("分析快照："))
        self.snapshot_combo = QComboBox()
        self.snapshot_combo.currentIndexChanged.connect(self._on_snapshot_selected)
        bar.addWidget(self.snapshot_combo, 1)

        bar.addWidget(QLabel("年份篩選："))
        self.year_spin = QSpinBox()
        self.year_spin.setRange(0, 2100)
        self.year_spin.setSpecialValueText("全部年份")
        self.year_spin.setValue(2026)
        bar.addWidget(self.year_spin)

        self.gen_snap_btn = QPushButton("產生新分析快照")
        self.gen_snap_btn.setObjectName("PrimaryButton")
        self.gen_snap_btn.clicked.connect(self.generate_snapshot)
        bar.addWidget(self.gen_snap_btn)
        lay.addLayout(bar)

        self.snap_meta_lbl = QLabel("尚未產生分析快照。請先掃描素材後點擊「產生新分析快照」。")
        self.snap_meta_lbl.setObjectName("KpiLabel")
        self.snap_meta_lbl.setWordWrap(True)
        lay.addWidget(self.snap_meta_lbl)

        # KPI Strip
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(10)
        self.ins_kpi_unique = KpiCard("唯一資產總數")
        self.ins_kpi_orig_ed = KpiCard("原始檔 / 已確認成品")
        self.ins_kpi_quality = KpiCard("EXIF / 日期覆蓋率")
        self.ins_kpi_locs = KpiCard("粗粒度地點網格 (0.1°)")
        kpi_grid.addWidget(self.ins_kpi_unique, 0, 0)
        kpi_grid.addWidget(self.ins_kpi_orig_ed, 0, 1)
        kpi_grid.addWidget(self.ins_kpi_quality, 0, 2)
        kpi_grid.addWidget(self.ins_kpi_locs, 0, 3)
        lay.addLayout(kpi_grid)

        # Interactive drill-down tables: Monthly + Cameras + Lenses
        drill_hint = QLabel("提示：雙擊任一月份、機身或鏡頭列（或按右側按鈕），可直接切換至對應篩選的媒體庫 Library。")
        drill_hint.setObjectName("ReadOnlyBanner")
        lay.addWidget(drill_hint)

        tables_grid = QGridLayout()
        tables_grid.setSpacing(12)

        # Monthly table
        m_box = QFrame()
        m_box.setObjectName("Card")
        ml = QVBoxLayout(m_box)
        mh = QHBoxLayout()
        mh.addWidget(QLabel("月度拍攝節奏 (僅計可信拍攝時間)"))
        self.drill_month_btn = QPushButton("檢視此月份作品 →")
        self.drill_month_btn.clicked.connect(self.drill_selected_month)
        mh.addStretch(1)
        mh.addWidget(self.drill_month_btn)
        ml.addLayout(mh)
        self.monthly_table = QTableWidget(0, 4)
        self.monthly_table.setHorizontalHeaderLabels(["月份", "唯一資產", "活躍日數", "分布"])
        self.monthly_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.monthly_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.monthly_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.monthly_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.monthly_table.cellDoubleClicked.connect(lambda _r, _c: self.drill_selected_month())
        self.monthly_table.setMinimumHeight(180)
        ml.addWidget(self.monthly_table)
        tables_grid.addWidget(m_box, 0, 0)

        # Camera table
        c_box = QFrame()
        c_box.setObjectName("Card")
        cl = QVBoxLayout(c_box)
        ch = QHBoxLayout()
        ch.addWidget(QLabel("機身使用排行"))
        self.drill_camera_btn = QPushButton("檢視此機身作品 →")
        self.drill_camera_btn.clicked.connect(self.drill_selected_camera)
        ch.addStretch(1)
        ch.addWidget(self.drill_camera_btn)
        cl.addLayout(ch)
        self.cameras_table = QTableWidget(0, 3)
        self.cameras_table.setHorizontalHeaderLabels(["機身", "唯一資產", "分布"])
        self.cameras_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.cameras_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.cameras_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.cameras_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.cameras_table.cellDoubleClicked.connect(lambda _r, _c: self.drill_selected_camera())
        self.cameras_table.setMinimumHeight(180)
        cl.addWidget(self.cameras_table)
        tables_grid.addWidget(c_box, 0, 1)

        # Lens table
        ln_box = QFrame()
        ln_box.setObjectName("Card")
        lnl = QVBoxLayout(ln_box)
        lnh = QHBoxLayout()
        lnh.addWidget(QLabel("鏡頭使用排行"))
        self.drill_lens_btn = QPushButton("檢視此鏡頭作品 →")
        self.drill_lens_btn.clicked.connect(self.drill_selected_lens)
        lnh.addStretch(1)
        lnh.addWidget(self.drill_lens_btn)
        lnl.addLayout(lnh)
        self.lenses_table = QTableWidget(0, 3)
        self.lenses_table.setHorizontalHeaderLabels(["鏡頭", "唯一資產", "分布"])
        self.lenses_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.lenses_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.lenses_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.lenses_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.lenses_table.cellDoubleClicked.connect(lambda _r, _c: self.drill_selected_lens())
        self.lenses_table.setMinimumHeight(160)
        lnl.addWidget(self.lenses_table)
        tables_grid.addWidget(ln_box, 1, 0)

        # Focal Length & Exposure Distribution Table (§14.6)
        exp_box = QFrame()
        exp_box.setObjectName("Card")
        exl = QVBoxLayout(exp_box)
        exl.addWidget(QLabel("焦段與曝光分布（光圈 / ISO / 焦段區間）"))
        self.exposure_table = QTableWidget(0, 3)
        self.exposure_table.setHorizontalHeaderLabels(["類別 / 區間", "唯一相片數", "分布"])
        self.exposure_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.exposure_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.exposure_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.exposure_table.setMinimumHeight(160)
        exl.addWidget(self.exposure_table)
        tables_grid.addWidget(exp_box, 1, 1)

        # Original vs Edited vs Unclassified Breakdown (with Library drill-down!)
        cls_box = QFrame()
        cls_box.setObjectName("Card")
        csl = QVBoxLayout(cls_box)
        csh = QHBoxLayout()
        csh.addWidget(QLabel("原始檔 vs 成品 vs 未分類（不含 Sidecar）"))
        self.drill_cls_btn = QPushButton("檢視此分類作品 →")
        self.drill_cls_btn.clicked.connect(self.drill_selected_classification)
        csh.addStretch(1)
        csh.addWidget(self.drill_cls_btn)
        csl.addLayout(csh)
        self.cls_table = QTableWidget(0, 3)
        self.cls_table.setHorizontalHeaderLabels(["分類群組", "唯一資產", "分布"])
        self.cls_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.cls_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.cls_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.cls_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.cls_table.cellDoubleClicked.connect(lambda _r, _c: self.drill_selected_classification())
        self.cls_table.setMinimumHeight(150)
        csl.addWidget(self.cls_table)
        tables_grid.addWidget(cls_box, 2, 0)
        self._cls_rows: list[tuple[str, int, dict[str, Any]]] = []

        # Coarse Locations & Data Quality Notes
        dq_box = QFrame()
        dq_box.setObjectName("Card")
        dql = QVBoxLayout(dq_box)
        dql.addWidget(QLabel("粗粒度地點與資料完整度說明（預設不揭露精確 GPS）"))
        self.quality_notes_lbl = QLabel("尚無快照資料")
        self.quality_notes_lbl.setWordWrap(True)
        self.quality_notes_lbl.setObjectName("KpiLabel")
        dql.addWidget(self.quality_notes_lbl, 1)
        tables_grid.addWidget(dq_box, 2, 1)

        lay.addLayout(tables_grid)
        lay.addStretch(1)
        return tab

    def generate_snapshot(self) -> dict[str, Any] | None:
        year_val = self.year_spin.value()
        year = year_val if year_val > 0 else None
        saved = create_and_save_snapshot(self.ctx.paths.db_path, year=year)
        self.refresh_insights(select_snapshot_id=saved["id"])
        self.ctx.worker.data_changed.emit("snapshot")
        return saved

    def refresh_insights(self, *, select_snapshot_id: int | None = None) -> None:
        snaps = list_analytics_snapshots(self.ctx.paths.db_path, limit=30)
        cur_id = select_snapshot_id or self.snapshot_combo.currentData()
        self.snapshot_combo.blockSignals(True)
        self.snapshot_combo.clear()
        for s in snaps:
            yr = s["year"] if s["year"] is not None else "全部"
            label = f"快照 #{s['id']} ({yr} 年) — {str(s['content_sha256'])[:10]} ({str(s['created_at'])[:19]})"
            self.snapshot_combo.addItem(label, int(s["id"]))
        if cur_id is not None:
            idx = self.snapshot_combo.findData(int(cur_id))
            if idx >= 0:
                self.snapshot_combo.setCurrentIndex(idx)
        self.snapshot_combo.blockSignals(False)
        self._on_snapshot_selected()

    def _on_snapshot_selected(self) -> None:
        snap_id = self.snapshot_combo.currentData()
        if snap_id is None:
            self._current_snapshot = None
            self.monthly_table.setRowCount(0)
            self.cameras_table.setRowCount(0)
            self.lenses_table.setRowCount(0)
            return
        loaded = get_analytics_snapshot(self.ctx.paths.db_path, int(snap_id))
        snap = loaded["snapshot"]
        self._current_snapshot = snap

        ov = snap["overview"]
        cls = snap["classification"]
        mc = snap["metadata_coverage"]
        dq = snap["data_quality"]
        locs = snap["locations"]

        self.snap_meta_lbl.setText(
            f"快照 #{loaded['id']} ｜ 年份：{loaded['year'] or '全部'} ｜ "
            f"Analytics SHA-256：{loaded['content_sha256']} ｜ Schema v{loaded['db_schema_version']}"
        )
        self.ins_kpi_unique.set_metric(
            f"{ov['unique_assets']:,}",
            f"實體檔：{ov['physical_files']:,}",
        )
        self.ins_kpi_orig_ed.set_metric(
            f"{cls['confirmed_original']['unique_assets']:,} / {cls['confirmed_edited']['unique_assets']:,}",
            f"未分類：{cls['unclassified']['unique_assets']:,}",
        )
        self.ins_kpi_quality.set_metric(
            f"EXIF {format_percent(mc['photos']['ok_rate'])}",
            f"可信日期：{format_percent(mc['photos']['with_capture_time_rate'])}",
        )
        clusters = locs.get("clusters") or []
        prec = (locs.get("privacy") or {}).get("coarse_grid_precision_deg", 0.1)
        self.ins_kpi_locs.set_metric(
            f"{len(clusters)} 區格",
            f"含 GPS 資產：{locs.get('gps_visible_assets', 0)}（網格 {prec}°）",
        )

        # Monthly table (only show non-zero months when available, or all 12)
        all_monthly = list(snap["timeline"].get("monthly") or [])
        non_zero = [r for r in all_monthly if int(r.get("unique_assets", 0)) > 0]
        self._monthly_rows = non_zero if non_zero else all_monthly
        max_m = max((int(r.get("unique_assets", 0)) for r in self._monthly_rows), default=1)
        self.monthly_table.setRowCount(len(self._monthly_rows))
        for i, r in enumerate(self._monthly_rows):
            u_cnt = int(r.get("unique_assets", 0))
            pv_txt = f"{r.get('photos', 0)} 相 / {r.get('videos', 0)} 影"
            self.monthly_table.setItem(i, 0, QTableWidgetItem(str(r["month"])))
            self.monthly_table.setItem(i, 1, QTableWidgetItem(str(u_cnt)))
            self.monthly_table.setItem(i, 2, QTableWidgetItem(pv_txt))
            self.monthly_table.setItem(i, 3, QTableWidgetItem(_ascii_bar(u_cnt, max_m)))

        # Cameras table
        self._camera_rows = list(snap["equipment"].get("cameras") or [])
        max_c = max(
            (int(r.get("unique_photos", r.get("unique_assets", 0))) for r in self._camera_rows),
            default=1,
        )
        self.cameras_table.setRowCount(len(self._camera_rows))
        for i, r in enumerate(self._camera_rows):
            model = str(r.get("camera_model") or "未知")
            cnt = int(r.get("unique_photos", r.get("unique_assets", 0)))
            self.cameras_table.setItem(i, 0, QTableWidgetItem(model))
            self.cameras_table.setItem(i, 1, QTableWidgetItem(str(cnt)))
            self.cameras_table.setItem(i, 2, QTableWidgetItem(_ascii_bar(cnt, max_c)))

        # Lenses table
        self._lens_rows = list(snap["equipment"].get("lenses") or [])
        max_l = max(
            (int(r.get("unique_photos", r.get("unique_assets", 0))) for r in self._lens_rows),
            default=1,
        )
        self.lenses_table.setRowCount(len(self._lens_rows))
        for i, r in enumerate(self._lens_rows):
            lens = str(r.get("lens_model") or "未知")
            cnt = int(r.get("unique_photos", r.get("unique_assets", 0)))
            self.lenses_table.setItem(i, 0, QTableWidgetItem(lens))
            self.lenses_table.setItem(i, 1, QTableWidgetItem(str(cnt)))
            self.lenses_table.setItem(i, 2, QTableWidgetItem(_ascii_bar(cnt, max_l)))

        # Focal length & Exposure distribution table (§14.6)
        eq = snap["equipment"]
        exp_entries: list[tuple[str, int]] = []
        for b in (eq.get("focal_length", {}).get("buckets") or [])[:5]:
            exp_entries.append((f"焦段 {b['bucket']}", int(b["unique_photos"])))
        for b in (eq.get("aperture_buckets") or [])[:4]:
            exp_entries.append((f"光圈 {b['bucket']}", int(b["unique_photos"])))
        for b in (eq.get("iso_buckets") or [])[:4]:
            exp_entries.append((f"ISO {b['bucket']}", int(b["unique_photos"])))
        max_e = max((c for _, c in exp_entries), default=1)
        self.exposure_table.setRowCount(len(exp_entries))
        for i, (lbl, cnt) in enumerate(exp_entries):
            self.exposure_table.setItem(i, 0, QTableWidgetItem(lbl))
            self.exposure_table.setItem(i, 1, QTableWidgetItem(str(cnt)))
            self.exposure_table.setItem(i, 2, QTableWidgetItem(_ascii_bar(cnt, max_e)))

        # Original vs Edited vs Unclassified breakdown with Library drill-down (§14.6)
        self._cls_rows = [
            ("已確認原始檔 (original)", int(cls["confirmed_original"]["unique_assets"]), {"edit_status": "original"}),
            ("已確認後製成品 (edited)", int(cls["confirmed_edited"]["unique_assets"]), {"edit_status": "edited"}),
            ("可能後製候選 (possibly_edited)", int(cls["possibly_edited"]["unique_assets"]), {"edit_status": "possibly_edited"}),
            ("未確認 JPEG (jpeg_unclassified)", int(cls["jpeg_unclassified"]["unique_assets"]), {"asset_role": "jpeg_unclassified"}),
        ]
        max_cls = max((c for _, c, _ in self._cls_rows), default=1)
        self.cls_table.setRowCount(len(self._cls_rows))
        for i, (lbl, cnt, _flt) in enumerate(self._cls_rows):
            self.cls_table.setItem(i, 0, QTableWidgetItem(lbl))
            self.cls_table.setItem(i, 1, QTableWidgetItem(str(cnt)))
            self.cls_table.setItem(i, 2, QTableWidgetItem(_ascii_bar(cnt, max_cls)))

        # Notes & Coarse locations summary
        cell_lines = [
            f"• 區格 ({c['coarse_latitude']}, {c['coarse_longitude']})：{c['unique_assets']} 筆"
            for c in clusters[:5]
        ]
        notes = [f"• {n}" for n in (dq.get("methodology_notes") or [])[:4]]
        self.quality_notes_lbl.setText(
            ("前 5 大粗粒度拍攝區格：\n" + "\n".join(cell_lines) + "\n\n" if cell_lines else "目前無可見 GPS 拍攝區格。\n\n")
            + "分析方法論：\n"
            + "\n".join(notes)
        )

    def drill_selected_classification(self) -> None:
        row = self.cls_table.currentRow()
        if 0 <= row < len(self._cls_rows):
            _lbl, _cnt, flt = self._cls_rows[row]
            self.ctx.navigate_to("library", flt)

    def drill_selected_month(self) -> None:
        row = self.monthly_table.currentRow()
        if 0 <= row < len(self._monthly_rows):
            month = str(self._monthly_rows[row]["month"])
            self.ctx.navigate_to("library", {"month": month})

    def drill_selected_camera(self) -> None:
        row = self.cameras_table.currentRow()
        if 0 <= row < len(self._camera_rows):
            cam = str(self._camera_rows[row]["camera_model"])
            self.ctx.navigate_to("library", {"camera_model": cam})

    def drill_selected_lens(self) -> None:
        row = self.lenses_table.currentRow()
        if 0 <= row < len(self._lens_rows):
            lens = str(self._lens_rows[row]["lens_model"])
            self.ctx.navigate_to("library", {"lens_model": lens})

    # ------------------------------------------------------------------
    # Tab 2: 2026 Picks Curation Editor
    # ------------------------------------------------------------------
    def _build_picks_tab(self) -> QWidget:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(10)

        top = QHBoxLayout()
        top.addWidget(QLabel("精選集："))
        self.col_combo = QComboBox()
        self.col_combo.currentIndexChanged.connect(self._load_selected_collection)
        top.addWidget(self.col_combo, 1)

        self.new_col_btn = QPushButton("+ 新建精選集")
        self.new_col_btn.setObjectName("PrimaryButton")
        self.new_col_btn.clicked.connect(self.open_new_collection_dialog)
        top.addWidget(self.new_col_btn)
        lay.addLayout(top)

        # Direct add-from-library quick row inside Picks tab (§14.6)
        add_row = QHBoxLayout()
        add_row.addWidget(QLabel("快速加入作品至本精選集："))
        self.quick_asset_combo = QComboBox()
        self.quick_add_asset_btn = QPushButton("加入選定作品")
        self.quick_add_asset_btn.clicked.connect(self.add_quick_asset_to_collection)
        add_row.addWidget(self.quick_asset_combo, 1)
        add_row.addWidget(self.quick_add_asset_btn)
        lay.addLayout(add_row)

        self.col_info_lbl = QLabel("尚未建立精選集。您可以新建精選集，或從媒體庫 Inspector 將作品加入 2026 Picks。")
        self.col_info_lbl.setObjectName("KpiLabel")
        lay.addWidget(self.col_info_lbl)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left: ordered items list + ordering buttons
        left_box = QWidget()
        ll = QVBoxLayout(left_box)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(6)

        self.picks_table = QTableWidget(0, 7)
        self.picks_table.setHorizontalHeaderLabels(
            ["順序", "Asset #", "檔名", "標題", "顯示日期", "PDF / 影片", "封面"]
        )
        self.picks_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.picks_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.picks_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.picks_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.picks_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.picks_table.itemSelectionChanged.connect(self._on_pick_item_selected)
        ll.addWidget(self.picks_table, 1)

        order_row = QHBoxLayout()
        self.move_up_btn = QPushButton("↑ 上移")
        self.move_up_btn.clicked.connect(lambda: self.move_selected_pick(-1))
        self.move_down_btn = QPushButton("↓ 下移")
        self.move_down_btn.clicked.connect(lambda: self.move_selected_pick(1))
        self.set_cover_btn = QPushButton("設為封面")
        self.set_cover_btn.clicked.connect(self.set_selected_as_cover)
        self.remove_pick_btn = QPushButton("移出精選集（不影響原檔）")
        self.remove_pick_btn.clicked.connect(self.remove_selected_pick)
        for b in (self.move_up_btn, self.move_down_btn, self.set_cover_btn, self.remove_pick_btn):
            order_row.addWidget(b)
        order_row.addStretch(1)
        ll.addLayout(order_row)
        splitter.addWidget(left_box)

        # Right: pick metadata editor
        ed_card = QFrame()
        ed_card.setObjectName("Card")
        el = QVBoxLayout(ed_card)
        el.setContentsMargins(14, 12, 14, 12)
        el.setSpacing(8)
        el.addWidget(QLabel("編輯精選作品資訊（自動寫入 SQLite，重啟後保留）"))

        form = QFormLayout()
        self.pick_title_edit = QLineEdit()
        self.pick_caption_edit = QTextEdit()
        self.pick_caption_edit.setMaximumHeight(90)
        self.pick_date_edit = QLineEdit()
        self.pick_date_edit.setPlaceholderText("例如：2026-05-10")
        self.pick_loc_edit = QLineEdit()
        self.pick_loc_edit.setPlaceholderText("例如：京都・鴨川（留空不顯示）")
        self.pick_theme_edit = QLineEdit()
        self.pick_theme_edit.setPlaceholderText("主題標籤（選填，例如：旅行、街拍、人像）")
        self.pick_hide_loc_chk = QCheckBox("隱藏地點資訊／限私人檢視（預設開啟，保護隱私）")
        self.pick_hide_loc_chk.setChecked(True)
        self.pick_pdf_chk = QCheckBox("納入年度 PDF 報告")
        self.pick_pdf_chk.setChecked(True)
        self.pick_video_chk = QCheckBox("納入年度回顧影片")
        self.pick_video_chk.setChecked(True)

        form.addRow("作品標題：", self.pick_title_edit)
        form.addRow("故事說明：", self.pick_caption_edit)
        form.addRow("顯示日期：", self.pick_date_edit)
        form.addRow("顯示地點：", self.pick_loc_edit)
        form.addRow("作品主題：", self.pick_theme_edit)
        form.addRow("", self.pick_hide_loc_chk)
        form.addRow("", self.pick_pdf_chk)
        form.addRow("", self.pick_video_chk)
        el.addLayout(form)

        self.save_pick_btn = QPushButton("儲存作品精選設定")
        self.save_pick_btn.setObjectName("PrimaryButton")
        self.save_pick_btn.clicked.connect(self.save_selected_pick_edits)
        el.addWidget(self.save_pick_btn)
        el.addStretch(1)
        splitter.addWidget(ed_card)
        splitter.setSizes([600, 400])

        lay.addWidget(splitter, 1)
        return tab

    def refresh(self) -> None:
        self.refresh_insights()
        self.refresh_picks()

    def refresh_picks(self, *, select_slug: str | None = None) -> None:
        cols = list_collections(self.ctx.paths.db_path)
        cur_slug = select_slug or self.col_combo.currentData()
        self.col_combo.blockSignals(True)
        self.col_combo.clear()
        for c in cols:
            self.col_combo.addItem(
                f"{c['title']} ({c['slug']}) — {c['item_count']} 件", c["slug"]
            )
        if cur_slug:
            idx = self.col_combo.findData(cur_slug)
            if idx >= 0:
                self.col_combo.setCurrentIndex(idx)
        self.col_combo.blockSignals(False)
        # Refresh quick-add asset selector from SQLite
        self.quick_asset_combo.clear()
        qres = query_assets(self.ctx.paths.db_path, limit=100)
        for it in qres.get("items") or []:
            if it["media_type"] in ("photo", "video"):
                self.quick_asset_combo.addItem(
                    f"#{it['asset_id']} — {it['file_name']} ({it['file_format'].upper()})",
                    int(it["asset_id"]),
                )
        self.quick_add_asset_btn.setEnabled(
            self.quick_asset_combo.count() > 0 and self.col_combo.count() > 0
        )
        self._load_selected_collection()

    def add_quick_asset_to_collection(self) -> None:
        slug = self.col_combo.currentData()
        aid = self.quick_asset_combo.currentData()
        if not slug or aid is None:
            return
        add_to_collection(self.ctx.paths.db_path, str(slug), int(aid))
        self.refresh_picks(select_slug=str(slug))
        self.ctx.worker.data_changed.emit("collections")

    def _load_selected_collection(self) -> None:
        slug = self.col_combo.currentData()
        if not slug:
            self._current_collection = None
            self.picks_table.setRowCount(0)
            self._on_pick_item_selected()
            return
        col = get_collection(self.ctx.paths.db_path, str(slug))
        self._current_collection = col
        cover_id = col.get("cover_asset_id")
        self.col_info_lbl.setText(
            f"精選集：{col['title']} ({col['slug']}) ｜ 年份：{col.get('year') or '—'} ｜ "
            f"作品數：{len(col['items'])} ｜ 封面 Asset：#{cover_id or '未指定'}"
        )

        prev_aid = self._selected_pick_asset_id()
        items = col["items"]
        self.picks_table.setRowCount(len(items))
        reselect = -1
        for i, it in enumerate(items):
            if int(it["asset_id"]) == prev_aid:
                reselect = i
            flags = f"{'PDF✓' if it['include_in_pdf'] else 'PDF✗'} / {'影片✓' if it['include_in_video'] else '影片✗'}"
            vals = [
                str(i + 1),
                f"#{it['asset_id']}",
                str(it.get("file_name") or f"asset_{it['asset_id']}"),
                str(it.get("title") or "—"),
                str(it.get("display_date") or str(it.get("captured_at_local") or "—")[:10]),
                flags,
                "★ 封面" if cover_id == it["asset_id"] else "",
            ]
            for c, txt in enumerate(vals):
                self.picks_table.setItem(i, c, QTableWidgetItem(txt))

        if reselect >= 0:
            self.picks_table.selectRow(reselect)
        elif items:
            self.picks_table.selectRow(0)
        self._on_pick_item_selected()

    def _selected_pick_item(self) -> dict[str, Any] | None:
        if not self._current_collection:
            return None
        row = self.picks_table.currentRow()
        items = self._current_collection["items"]
        if 0 <= row < len(items):
            return items[row]
        return None

    def _selected_pick_asset_id(self) -> int | None:
        it = self._selected_pick_item()
        return int(it["asset_id"]) if it else None

    def _on_pick_item_selected(self) -> None:
        it = self._selected_pick_item()
        has = it is not None
        for w in (
            self.move_up_btn,
            self.move_down_btn,
            self.set_cover_btn,
            self.remove_pick_btn,
            self.pick_title_edit,
            self.pick_caption_edit,
            self.pick_date_edit,
            self.pick_loc_edit,
            self.pick_theme_edit,
            self.pick_hide_loc_chk,
            self.pick_pdf_chk,
            self.pick_video_chk,
            self.save_pick_btn,
        ):
            w.setEnabled(has)
        if not it:
            self.pick_title_edit.clear()
            self.pick_caption_edit.clear()
            self.pick_date_edit.clear()
            self.pick_loc_edit.clear()
            self.pick_theme_edit.clear()
            return
        self.pick_title_edit.setText(str(it.get("title") or ""))
        self.pick_caption_edit.setPlainText(str(it.get("caption") or ""))
        self.pick_date_edit.setText(str(it.get("display_date") or ""))
        self.pick_loc_edit.setText(str(it.get("display_location") or ""))
        theme_labels = [
            str(lb["name"])
            for lb in get_asset_labels(self.ctx.paths.db_path, int(it["asset_id"]))
            if lb.get("category") == "theme"
        ]
        self.pick_theme_edit.setText(theme_labels[0] if theme_labels else "")
        self.pick_hide_loc_chk.setChecked(bool(it.get("hide_location", 1)))
        self.pick_pdf_chk.setChecked(bool(it.get("include_in_pdf", 1)))
        self.pick_video_chk.setChecked(bool(it.get("include_in_video", 1)))

    def open_new_collection_dialog(self) -> None:
        dlg = _NewCollectionDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            col = create_collection(
                self.ctx.paths.db_path,
                slug=dlg.slug_edit.text().strip(),
                title=dlg.title_edit.text().strip(),
                year=dlg.year_spin.value(),
                description=dlg.desc_edit.text().strip() or None,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "建立精選集失敗", str(exc))
            return
        self.refresh_picks(select_slug=col["slug"])
        self.ctx.worker.data_changed.emit("collections")

    def move_selected_pick(self, delta: int) -> None:
        if not self._current_collection:
            return
        row = self.picks_table.currentRow()
        items = self._current_collection["items"]
        target = row + delta
        if not (0 <= row < len(items) and 0 <= target < len(items)):
            return
        order = [int(it["asset_id"]) for it in items]
        order[row], order[target] = order[target], order[row]
        reorder_collection(self.ctx.paths.db_path, self._current_collection["slug"], order)
        self._load_selected_collection()
        self.picks_table.selectRow(target)
        self.ctx.worker.data_changed.emit("collections")

    def set_selected_as_cover(self) -> None:
        it = self._selected_pick_item()
        if not it or not self._current_collection:
            return
        set_collection_cover(
            self.ctx.paths.db_path, self._current_collection["slug"], int(it["asset_id"])
        )
        self._load_selected_collection()
        self.ctx.worker.data_changed.emit("collections")

    def remove_selected_pick(self) -> None:
        it = self._selected_pick_item()
        if not it or not self._current_collection:
            return
        remove_from_collection(
            self.ctx.paths.db_path, self._current_collection["slug"], int(it["asset_id"])
        )
        self.refresh_picks(select_slug=self._current_collection["slug"])
        self.ctx.worker.data_changed.emit("collections")

    def save_selected_pick_edits(self) -> None:
        it = self._selected_pick_item()
        if not it or not self._current_collection:
            return
        add_to_collection(
            self.ctx.paths.db_path,
            self._current_collection["slug"],
            int(it["asset_id"]),
            title=self.pick_title_edit.text().strip() or None,
            caption=self.pick_caption_edit.toPlainText().strip() or None,
            display_date=self.pick_date_edit.text().strip() or None,
            display_location=self.pick_loc_edit.text().strip() or None,
            hide_location=self.pick_hide_loc_chk.isChecked(),
            include_in_pdf=self.pick_pdf_chk.isChecked(),
            include_in_video=self.pick_video_chk.isChecked(),
        )
        theme_txt = self.pick_theme_edit.text().strip()
        if theme_txt:
            tag_asset(self.ctx.paths.db_path, int(it["asset_id"]), theme_txt, category="theme")
        self._load_selected_collection()
        self.ctx.worker.data_changed.emit("collections")
