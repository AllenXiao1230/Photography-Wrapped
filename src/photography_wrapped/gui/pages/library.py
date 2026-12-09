"""Page 5: Library & Inspector — Grid/List modes, full §14.5 filters, background thumbnails, and drill-down."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import format_bytes
from photography_wrapped.gui.widgets.inspector import AssetInspectorWidget
from photography_wrapped.models import (
    VALID_ASSET_ROLES,
    VALID_EDIT_STATUSES,
    VALID_METADATA_STATUSES,
)
from photography_wrapped.services.library_service import get_cached_thumbnails_map
from photography_wrapped.web.browser_api import query_assets
from photography_wrapped.workers.thumbnail_worker import run_thumbnail_worker


class LibraryPage(QWidget):
    """Media Library browser with Grid/List toggle, all §14.5 filters, and Inspector."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._items: list[dict[str, Any]] = []
        self._total = 0
        self._offset = 0
        self._limit = 60
        self._view_mode = "grid"  # "grid" | "list"
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(260)
        self._search_timer.timeout.connect(self._on_filter_changed)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)

        # Header + View Mode & Thumbnail Cache controls
        hdr = QHBoxLayout()
        title = QLabel("媒體庫 Library")
        title.setObjectName("PageTitle")
        hdr.addWidget(title)
        hdr.addStretch(1)

        self.count_lbl = QLabel("0 筆唯一資產")
        self.count_lbl.setObjectName("PageSubtitle")
        hdr.addWidget(self.count_lbl)

        self.grid_btn = QPushButton("縮圖格狀")
        self.grid_btn.clicked.connect(lambda: self.set_view_mode("grid"))
        self.list_btn = QPushButton("清單模式")
        self.list_btn.clicked.connect(lambda: self.set_view_mode("list"))
        self.gen_thumbs_btn = QPushButton("產生縮圖快取（背景）")
        self.gen_thumbs_btn.clicked.connect(self.generate_visible_thumbnails)
        hdr.addWidget(self.grid_btn)
        hdr.addWidget(self.list_btn)
        hdr.addWidget(self.gen_thumbs_btn)
        lay.addLayout(hdr)

        # Filter Panel (§14.5 complete filter set, progressive disclosure for clean UX)
        filter_card = QFrame()
        filter_card.setObjectName("Card")
        fc_lay = QVBoxLayout(filter_card)
        fc_lay.setContentsMargins(12, 10, 12, 10)
        fc_lay.setSpacing(8)

        primary_row = QHBoxLayout()
        primary_row.setSpacing(8)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("🔍 即時搜尋檔名、相對路徑或 SHA-256（⌘F）…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.returnPressed.connect(self._on_filter_changed)
        self.search_edit.textChanged.connect(lambda _t: self._search_timer.start())

        self.year_edit = QLineEdit()
        self.year_edit.setPlaceholderText("年份 e.g. 2026")
        self.year_edit.setMaximumWidth(105)
        self.year_edit.setClearButtonEnabled(True)
        self.year_edit.returnPressed.connect(self._on_filter_changed)

        self.media_combo = QComboBox()
        self.media_combo.addItem("媒體：全部", "")
        for mt, zh in (("photo", "相片 (photo)"), ("video", "影片 (video)"), ("audio", "音訊 (audio)"), ("sidecar", "附屬檔 (sidecar)")):
            self.media_combo.addItem(zh, mt)

        self.sort_combo = QComboBox()
        self.sort_combo.addItem("排序：拍攝時間（新→舊）", "captured_desc")
        self.sort_combo.addItem("排序：拍攝時間（舊→新）", "captured_asc")
        self.sort_combo.addItem("排序：容量（大→小）", "size_desc")
        self.sort_combo.addItem("排序：容量（小→大）", "size_asc")

        self.adv_filter_btn = QPushButton("▸ 進階篩選")
        self.adv_filter_btn.setObjectName("GhostButton")
        self.adv_filter_btn.clicked.connect(self._toggle_advanced_filters)

        self.apply_btn = QPushButton("篩選")
        self.apply_btn.setObjectName("PrimaryButton")
        self.apply_btn.clicked.connect(self._on_filter_changed)
        self.reset_btn = QPushButton("重設")
        self.reset_btn.clicked.connect(self.reset_filters)

        primary_row.addWidget(self.search_edit, 3)
        primary_row.addWidget(self.year_edit)
        primary_row.addWidget(self.media_combo)
        primary_row.addWidget(self.sort_combo)
        primary_row.addWidget(self.adv_filter_btn)
        primary_row.addWidget(self.apply_btn)
        primary_row.addWidget(self.reset_btn)
        fc_lay.addLayout(primary_row)

        # Collapsible Advanced Filters Grid
        self.adv_filter_box = QWidget()
        fg = QGridLayout(self.adv_filter_box)
        fg.setContentsMargins(0, 4, 0, 0)
        fg.setSpacing(8)

        self.month_edit = QLineEdit()
        self.month_edit.setPlaceholderText("月份 YYYY-MM")
        self.month_edit.setClearButtonEnabled(True)
        self.month_edit.returnPressed.connect(self._on_filter_changed)

        self.format_combo = QComboBox()
        self.format_combo.addItem("格式：全部", "")
        for fmt in ("raf", "dng", "jpg", "heic", "png", "tiff", "mov", "mp4", "xmp", "json"):
            self.format_combo.addItem(fmt.upper(), fmt)

        self.role_combo = QComboBox()
        self.role_combo.addItem("分類角色：全部", "")
        for r in sorted(VALID_ASSET_ROLES):
            self.role_combo.addItem(r, r)

        self.edit_combo = QComboBox()
        self.edit_combo.addItem("編輯狀態：全部", "")
        for e in sorted(VALID_EDIT_STATUSES):
            self.edit_combo.addItem(e, e)

        self.camera_combo = QComboBox()
        self.camera_combo.addItem("相機：全部", "")

        self.lens_combo = QComboBox()
        self.lens_combo.addItem("鏡頭：全部", "")

        self.source_combo = QComboBox()
        self.source_combo.addItem("來源：全部", "")

        self.meta_status_combo = QComboBox()
        self.meta_status_combo.addItem("Metadata：全部", "")
        for ms in sorted(VALID_METADATA_STATUSES):
            self.meta_status_combo.addItem(ms, ms)

        self.curated_combo = QComboBox()
        self.curated_combo.addItem("精選：全部", "")
        self.curated_combo.addItem("僅已精選", "yes")
        self.curated_combo.addItem("僅未精選", "no")

        self.dup_combo = QComboBox()
        self.dup_combo.addItem("副本：全部", "")
        self.dup_combo.addItem("僅多副本重複", "yes")
        self.dup_combo.addItem("僅單一位置", "no")

        fg.addWidget(self.month_edit, 0, 0)
        fg.addWidget(self.format_combo, 0, 1)
        fg.addWidget(self.role_combo, 0, 2)
        fg.addWidget(self.edit_combo, 0, 3)
        fg.addWidget(self.camera_combo, 0, 4)

        fg.addWidget(self.lens_combo, 1, 0)
        fg.addWidget(self.source_combo, 1, 1)
        fg.addWidget(self.meta_status_combo, 1, 2)
        fg.addWidget(self.curated_combo, 1, 3)
        fg.addWidget(self.dup_combo, 1, 4)

        self.adv_filter_box.setVisible(False)
        fc_lay.addWidget(self.adv_filter_box)
        lay.addWidget(filter_card)

        for cb in (
            self.media_combo,
            self.format_combo,
            self.role_combo,
            self.edit_combo,
            self.camera_combo,
            self.lens_combo,
            self.source_combo,
            self.meta_status_combo,
            self.curated_combo,
            self.dup_combo,
            self.sort_combo,
        ):
            cb.currentIndexChanged.connect(self._on_filter_changed)

        # Splitter: Left (Grid / List + Pagination), Right (Inspector)
        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_box = QWidget()
        l_lay = QVBoxLayout(left_box)
        l_lay.setContentsMargins(0, 0, 0, 0)
        l_lay.setSpacing(6)

        self.view_stack = QStackedWidget()

        self.grid_view = QListWidget()
        self.grid_view.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid_view.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid_view.setIconSize(QSize(132, 100))
        self.grid_view.setGridSize(QSize(156, 142))
        self.grid_view.setSpacing(8)
        self.grid_view.setWordWrap(True)
        self.grid_view.currentRowChanged.connect(self._on_grid_selected)
        self.view_stack.addWidget(self.grid_view)

        self.list_table = QTableWidget(0, 8)
        self.list_table.setHorizontalHeaderLabels(
            ["#", "檔名", "格式", "分類 / 狀態", "拍攝時間", "相機 / 鏡頭", "副本", "容量"]
        )
        self.list_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.list_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.list_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.list_table.setAlternatingRowColors(True)
        self.list_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.list_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.list_table.itemSelectionChanged.connect(self._on_list_selected)
        self.view_stack.addWidget(self.list_table)

        l_lay.addWidget(self.view_stack, 1)

        # Pagination row
        pag = QHBoxLayout()
        self.prev_page_btn = QPushButton("← 上一頁")
        self.prev_page_btn.clicked.connect(self._prev_page)
        self.page_lbl = QLabel("第 1 頁")
        self.next_page_btn = QPushButton("下一頁 →")
        self.next_page_btn.clicked.connect(self._next_page)
        pag.addWidget(self.prev_page_btn)
        pag.addWidget(self.page_lbl)
        pag.addWidget(self.next_page_btn)
        pag.addStretch(1)
        l_lay.addLayout(pag)

        self.inspector = AssetInspectorWidget(self.ctx)
        self.inspector.asset_updated.connect(lambda _aid: self.refresh(keep_selection=True))

        splitter.addWidget(left_box)
        splitter.addWidget(self.inspector)
        splitter.setSizes([720, 380])
        lay.addWidget(splitter, 1)

        self.ctx.worker.data_changed.connect(lambda _: self.refresh(keep_selection=True))
        self.set_view_mode("grid")
        self.refresh()

    def _toggle_advanced_filters(self) -> None:
        show = not self.adv_filter_box.isVisible()
        self.adv_filter_box.setVisible(show)
        self._update_adv_filter_label()

    def _active_adv_filter_count(self) -> int:
        cnt = 0
        if self.month_edit.text().strip():
            cnt += 1
        for cb in (
            self.format_combo,
            self.role_combo,
            self.edit_combo,
            self.camera_combo,
            self.lens_combo,
            self.source_combo,
            self.meta_status_combo,
            self.curated_combo,
            self.dup_combo,
        ):
            if cb.currentData():
                cnt += 1
        return cnt

    def _update_adv_filter_label(self) -> None:
        n = self._active_adv_filter_count()
        arrow = "▾" if self.adv_filter_box.isVisible() else "▸"
        suffix = f" ({n})" if n > 0 else ""
        self.adv_filter_btn.setText(f"{arrow} 進階篩選{suffix}")

    def set_view_mode(self, mode: str) -> None:
        self._view_mode = "list" if mode == "list" else "grid"
        self.view_stack.setCurrentWidget(
            self.list_table if self._view_mode == "list" else self.grid_view
        )
        self.grid_btn.setObjectName("PillButton")
        self.list_btn.setObjectName("PillButton")
        self.grid_btn.setProperty("active", self._view_mode == "grid")
        self.list_btn.setProperty("active", self._view_mode == "list")
        for b in (self.grid_btn, self.list_btn):
            b.style().unpolish(b)
            b.style().polish(b)

    def reset_filters(self) -> None:
        self._search_timer.stop()
        self._set_filters_silently({})
        self._offset = 0
        self._update_adv_filter_label()
        self.refresh()

    def apply_params(self, params: dict[str, Any]) -> None:
        """Apply programmatic drill-down filters (e.g. from Insights page)."""
        self.refresh()  # ensure facets (cameras/lenses/sources) are loaded first
        self._set_filters_silently(params)
        if self._active_adv_filter_count() > 0:
            self.adv_filter_box.setVisible(True)
        self._update_adv_filter_label()
        self._offset = 0
        self.refresh()

    def _set_filters_silently(self, params: dict[str, Any]) -> None:
        combos = (
            self.media_combo,
            self.format_combo,
            self.role_combo,
            self.edit_combo,
            self.camera_combo,
            self.lens_combo,
            self.source_combo,
            self.meta_status_combo,
            self.curated_combo,
            self.dup_combo,
            self.sort_combo,
        )
        for c in combos:
            c.blockSignals(True)
        try:
            self.search_edit.setText(str(params.get("search") or ""))
            self.year_edit.setText(str(params["year"]) if params.get("year") else "")
            self.month_edit.setText(str(params.get("month") or ""))

            def _select_combo(cb: QComboBox, val: str | None) -> None:
                target = str(val or "")
                idx = cb.findData(target)
                if idx < 0 and target:
                    cb.addItem(target, target)
                    idx = cb.findData(target)
                cb.setCurrentIndex(max(0, idx))

            _select_combo(self.media_combo, params.get("media_type"))
            _select_combo(self.format_combo, params.get("file_format"))
            _select_combo(self.role_combo, params.get("asset_role"))
            _select_combo(self.edit_combo, params.get("edit_status"))
            _select_combo(self.camera_combo, params.get("camera_model"))
            _select_combo(self.lens_combo, params.get("lens_model"))
            _select_combo(self.source_combo, params.get("source_id"))
            _select_combo(self.meta_status_combo, params.get("metadata_status"))
            if params.get("curated_only") is True:
                _select_combo(self.curated_combo, "yes")
            elif params.get("curated_only") is False:
                _select_combo(self.curated_combo, "no")
            else:
                _select_combo(self.curated_combo, "")
            if params.get("has_duplicates") is True:
                _select_combo(self.dup_combo, "yes")
            elif params.get("has_duplicates") is False:
                _select_combo(self.dup_combo, "no")
            else:
                _select_combo(self.dup_combo, "")
            if params.get("sort_by"):
                _select_combo(self.sort_combo, params.get("sort_by"))
        finally:
            for c in combos:
                c.blockSignals(False)

    def _on_filter_changed(self) -> None:
        self._offset = 0
        self.refresh()

    def _current_filters(self) -> dict[str, Any]:
        year_txt = self.year_edit.text().strip()
        year_val = int(year_txt) if year_txt.isdigit() else None
        cur_val = self.curated_combo.currentData()
        dup_val = self.dup_combo.currentData()
        return {
            "year": year_val,
            "month": self.month_edit.text().strip() or None,
            "media_type": self.media_combo.currentData() or None,
            "file_format": self.format_combo.currentData() or None,
            "asset_role": self.role_combo.currentData() or None,
            "edit_status": self.edit_combo.currentData() or None,
            "camera_model": self.camera_combo.currentData() or None,
            "lens_model": self.lens_combo.currentData() or None,
            "source_id": self.source_combo.currentData() or None,
            "metadata_status": self.meta_status_combo.currentData() or None,
            "curated_only": True if cur_val == "yes" else (False if cur_val == "no" else None),
            "has_duplicates": True if dup_val == "yes" else (False if dup_val == "no" else None),
            "search": self.search_edit.text().strip() or None,
            "sort_by": self.sort_combo.currentData() or "captured_desc",
        }

    def refresh(self, *, keep_selection: bool = False) -> None:
        self._update_adv_filter_label()
        prev_asset_id = self.inspector._asset_id if keep_selection else None
        flt = self._current_filters()
        res = query_assets(
            self.ctx.paths.db_path,
            limit=self._limit,
            offset=self._offset,
            **flt,
        )
        self._total = int(res["total"])
        self._items = res["items"]
        self._sync_facet_combos(res.get("facets") or {})

        self.count_lbl.setText(f"共 {self._total:,} 筆唯一資產（顯示 {len(self._items)} 筆）")
        page_num = (self._offset // self._limit) + 1
        total_pages = max(1, (self._total + self._limit - 1) // self._limit)
        self.page_lbl.setText(f"第 {page_num} / {total_pages} 頁")
        self.prev_page_btn.setEnabled(self._offset > 0)
        self.next_page_btn.setEnabled(self._offset + self._limit < self._total)

        thumbs = get_cached_thumbnails_map(
            self.ctx.paths.db_path, [int(it["asset_id"]) for it in self._items]
        )

        # Populate Grid
        self.grid_view.blockSignals(True)
        self.grid_view.clear()
        for it in self._items:
            aid = int(it["asset_id"])
            title = f"{it['file_name']}\n{it['file_format'].upper()} · {it['asset_role']}"
            li = QListWidgetItem(title)
            li.setData(Qt.ItemDataRole.UserRole, aid)
            li.setToolTip(f"#{aid} {it['file_name']} ({it['relative_path']})")
            tp = thumbs.get(aid)
            if tp:
                pix = QPixmap(tp)
                if not pix.isNull():
                    li.setIcon(QIcon(pix))
            self.grid_view.addItem(li)
        self.grid_view.blockSignals(False)

        # Populate List
        self.list_table.blockSignals(True)
        self.list_table.setRowCount(len(self._items))
        for idx, it in enumerate(self._items):
            gear = " / ".join(x for x in (it.get("camera_model"), it.get("lens_model")) if x) or "—"
            vals = [
                f"#{it['asset_id']}",
                str(it["file_name"]),
                str(it["file_format"]).upper(),
                f"{it['asset_role']} / {it['edit_status']}",
                str(it.get("captured_at") or "—")[:19],
                gear,
                str(it["physical_copy_count"]),
                format_bytes(it["file_size"]),
            ]
            for c, text in enumerate(vals):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                self.list_table.setItem(idx, c, cell)
        self.list_table.blockSignals(False)

        # Restore or pick first asset
        target_row = -1
        if prev_asset_id is not None:
            for idx, it in enumerate(self._items):
                if int(it["asset_id"]) == prev_asset_id:
                    target_row = idx
                    break
        if target_row < 0 and self._items:
            target_row = 0

        if target_row >= 0:
            self.grid_view.setCurrentRow(target_row)
            self.list_table.selectRow(target_row)
            self.inspector.load_asset(int(self._items[target_row]["asset_id"]))
        else:
            self.inspector.load_asset(None)

    def _sync_facet_combos(self, facets: dict[str, Any]) -> None:
        for cb, default_label, values in (
            (self.camera_combo, "相機：全部", facets.get("cameras") or []),
            (self.lens_combo, "鏡頭：全部", facets.get("lenses") or []),
            (self.source_combo, "來源：全部", facets.get("sources") or []),
        ):
            cur = cb.currentData() or ""
            cb.blockSignals(True)
            cb.clear()
            cb.addItem(default_label, "")
            for v in values:
                cb.addItem(str(v), str(v))
            idx = cb.findData(cur)
            if idx >= 0:
                cb.setCurrentIndex(idx)
            elif cur:
                cb.addItem(str(cur), str(cur))
                cb.setCurrentIndex(cb.findData(cur))
            cb.blockSignals(False)

    def _on_grid_selected(self, row: int) -> None:
        if 0 <= row < len(self._items):
            self.list_table.blockSignals(True)
            self.list_table.selectRow(row)
            self.list_table.blockSignals(False)
            self.inspector.load_asset(int(self._items[row]["asset_id"]))

    def _on_list_selected(self) -> None:
        row = self.list_table.currentRow()
        if 0 <= row < len(self._items):
            self.grid_view.blockSignals(True)
            self.grid_view.setCurrentRow(row)
            self.grid_view.blockSignals(False)
            self.inspector.load_asset(int(self._items[row]["asset_id"]))

    def _prev_page(self) -> None:
        self._offset = max(0, self._offset - self._limit)
        self.refresh()

    def _next_page(self) -> None:
        if self._offset + self._limit < self._total:
            self._offset += self._limit
            self.refresh()

    def generate_visible_thumbnails(self) -> None:
        if self.ctx.worker.is_busy() or not self._items:
            return
        ids = [int(it["asset_id"]) for it in self._items if it["media_type"] in ("photo", "video")]
        if not ids:
            return
        self.ctx.worker.start_job(
            job_type="thumbnails",
            title=f"產生 {len(ids)} 筆縮圖至 App 快取",
            target=run_thumbnail_worker,
            args=(str(self.ctx.paths.db_path),),
            kwargs={"cache_dir_str": str(self.ctx.paths.cache_dir), "asset_ids": ids},
        )
