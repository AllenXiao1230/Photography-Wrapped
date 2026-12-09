"""Page 6: Duplicates Review — SHA-256 duplicate groups, human review status, ZERO delete buttons."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import (
    copy_to_clipboard,
    format_bytes,
    reveal_in_finder,
)
from photography_wrapped.services.duplicates_service import (
    list_duplicate_groups,
    set_duplicate_review,
)

STATUS_LABELS = {
    "pending": "待檢視 (pending)",
    "reviewed": "已檢視 (reviewed)",
    "keep_all_confirmed": "確認全部保留 (keep_all_confirmed)",
}


class DuplicatesPage(QWidget):
    """SHA-256 Exact Duplicates Review page.

    SAFETY GUARANTEE: NEVER offers auto-delete or one-click delete buttons.
    """

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._groups: list[dict[str, Any]] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)

        title = QLabel("重複檔案檢視 Duplicates")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        safety_banner = QLabel(
            "安全聲明：此頁面僅列出 SHA-256 完全相同之實體副本供人工檢視，絕不提供自動或一鍵移除功能；"
            "「理論可節省空間」僅供參考，請於確認後在 Finder 自行決定是否處理。"
        )
        safety_banner.setObjectName("ReadOnlyBanner")
        safety_banner.setWordWrap(True)
        lay.addWidget(safety_banner)

        # Filter bar
        bar = QHBoxLayout()
        bar.addWidget(QLabel("檢視狀態篩選："))
        self.status_filter = QComboBox()
        self.status_filter.addItem("全部狀態", "")
        self.status_filter.addItem("待檢視 (pending)", "pending")
        self.status_filter.addItem("已檢視 (reviewed)", "reviewed")
        self.status_filter.addItem("確認全部保留 (keep_all_confirmed)", "keep_all_confirmed")
        self.status_filter.currentIndexChanged.connect(self.refresh)
        bar.addWidget(self.status_filter)

        self.summary_lbl = QLabel("0 組重複群組")
        self.summary_lbl.setObjectName("PageSubtitle")
        bar.addSpacing(12)
        bar.addWidget(self.summary_lbl, 1)

        refresh_btn = QPushButton("重新整理")
        refresh_btn.clicked.connect(self.refresh)
        bar.addWidget(refresh_btn)
        lay.addLayout(bar)

        # Split view: Left = Duplicate Groups, Right = Locations + Review Actions
        splitter = QSplitter(Qt.Orientation.Horizontal)

        self.groups_table = QTableWidget(0, 7)
        self.groups_table.setHorizontalHeaderLabels(
            ["Asset #", "SHA-256", "格式", "份數", "單檔容量", "理論額外佔用", "檢視狀態"]
        )
        self.groups_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.groups_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.groups_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.groups_table.setAlternatingRowColors(True)
        self.groups_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.groups_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.groups_table.itemSelectionChanged.connect(self._on_group_selected)
        splitter.addWidget(self.groups_table)

        right_card = QFrame()
        right_card.setObjectName("Card")
        r_lay = QVBoxLayout(right_card)
        r_lay.setContentsMargins(14, 12, 14, 12)
        r_lay.setSpacing(8)

        self.detail_hdr = QLabel("所有實體檔案位置（唯讀檢視）")
        self.detail_hdr.setObjectName("SectionTitle")
        r_lay.addWidget(self.detail_hdr)

        self.locs_table = QTableWidget(0, 3)
        self.locs_table.setHorizontalHeaderLabels(["來源 ID", "檔名", "相對路徑"])
        self.locs_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.locs_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.locs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.locs_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.locs_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        r_lay.addWidget(self.locs_table, 1)

        loc_actions = QHBoxLayout()
        self.reveal_btn = QPushButton("在 Finder 顯示")
        self.reveal_btn.clicked.connect(self._reveal_selected_location)
        self.copy_path_btn = QPushButton("複製路徑")
        self.copy_path_btn.clicked.connect(self._copy_selected_location)
        loc_actions.addWidget(self.reveal_btn)
        loc_actions.addWidget(self.copy_path_btn)
        loc_actions.addStretch(1)
        r_lay.addLayout(loc_actions)

        # Human Review Status controls (strictly non-destructive status tagging)
        rev_title = QLabel("人工檢視標記（僅更新資料庫狀態，不會影響檔案）")
        rev_title.setObjectName("SectionTitle")
        r_lay.addWidget(rev_title)

        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("備註（例如：SD 卡與硬碟各保留一份備份）")
        r_lay.addWidget(self.note_edit)

        rev_btns = QHBoxLayout()
        self.mark_reviewed_btn = QPushButton("標記為已檢視")
        self.mark_reviewed_btn.setObjectName("PrimaryButton")
        self.mark_reviewed_btn.clicked.connect(lambda: self.apply_review_status("reviewed"))

        self.keep_all_btn = QPushButton("確認全部保留")
        self.keep_all_btn.clicked.connect(lambda: self.apply_review_status("keep_all_confirmed"))

        self.mark_pending_btn = QPushButton("重設為待檢視")
        self.mark_pending_btn.clicked.connect(lambda: self.apply_review_status("pending"))

        rev_btns.addWidget(self.mark_reviewed_btn)
        rev_btns.addWidget(self.keep_all_btn)
        rev_btns.addWidget(self.mark_pending_btn)
        r_lay.addLayout(rev_btns)

        splitter.addWidget(right_card)
        splitter.setSizes([580, 440])
        lay.addWidget(splitter, 1)

        self.ctx.worker.data_changed.connect(lambda _: self.refresh())
        self.refresh()

    def refresh(self) -> None:
        prev_aid = self._selected_asset_id()
        flt = self.status_filter.currentData() or None
        self._groups = list_duplicate_groups(
            self.ctx.paths.db_path, review_status=flt, limit=500
        )
        total_extra = sum(int(g["theoretical_extra_bytes"]) for g in self._groups)
        self.summary_lbl.setText(
            f"共 {len(self._groups)} 組完全相同群組 ｜ 理論額外佔用（僅供參考）：{format_bytes(total_extra)}"
        )

        self.groups_table.setRowCount(len(self._groups))
        reselect = -1
        for idx, g in enumerate(self._groups):
            if g["asset_id"] == prev_aid:
                reselect = idx
            vals = [
                f"#{g['asset_id']}",
                str(g["sha256_short"]),
                str(g["file_format"]).upper(),
                f"{g['copy_count']} 份",
                format_bytes(g["file_size"]),
                format_bytes(g["theoretical_extra_bytes"]),
                STATUS_LABELS.get(str(g["review_status"]), str(g["review_status"])),
            ]
            for c, txt in enumerate(vals):
                item = QTableWidgetItem(txt)
                item.setToolTip(txt)
                self.groups_table.setItem(idx, c, item)

        if reselect >= 0:
            self.groups_table.selectRow(reselect)
        elif self._groups:
            self.groups_table.selectRow(0)
        self._on_group_selected()

    def _selected_group(self) -> dict[str, Any] | None:
        row = self.groups_table.currentRow()
        if 0 <= row < len(self._groups):
            return self._groups[row]
        return None

    def _selected_asset_id(self) -> int | None:
        g = self._selected_group()
        return int(g["asset_id"]) if g else None

    def _on_group_selected(self) -> None:
        g = self._selected_group()
        has = g is not None
        for b in (
            self.reveal_btn,
            self.copy_path_btn,
            self.mark_reviewed_btn,
            self.keep_all_btn,
            self.mark_pending_btn,
            self.note_edit,
        ):
            b.setEnabled(has)
        if not g:
            self.detail_hdr.setText("目前無選取重複群組")
            self.locs_table.setRowCount(0)
            self.note_edit.clear()
            return

        self.detail_hdr.setText(
            f"Asset #{g['asset_id']} — SHA-256 {g['sha256_short']}… ({g['copy_count']} 份實體位置)"
        )
        self.note_edit.setText(str(g.get("review_note") or ""))
        locs = g["locations"]
        self.locs_table.setRowCount(len(locs))
        for i, l in enumerate(locs):
            self.locs_table.setItem(i, 0, QTableWidgetItem(str(l["source_id"])))
            self.locs_table.setItem(i, 1, QTableWidgetItem(str(l["file_name"])))
            it = QTableWidgetItem(str(l["relative_path"]))
            it.setToolTip(str(l["absolute_path_snapshot"]))
            self.locs_table.setItem(i, 2, it)
        if locs:
            self.locs_table.selectRow(0)

    def apply_review_status(self, status: str) -> None:
        g = self._selected_group()
        if not g:
            return
        set_duplicate_review(
            self.ctx.paths.db_path,
            int(g["asset_id"]),
            status,
            note=self.note_edit.text().strip() or None,
        )
        self.refresh()
        self.ctx.worker.data_changed.emit("duplicates")
        self.ctx.notify(f"已更新重複群組檢視狀態：{STATUS_LABELS.get(status, status)}", "success")

    def _selected_location(self) -> dict[str, Any] | None:
        g = self._selected_group()
        if not g:
            return None
        row = self.locs_table.currentRow()
        locs = g["locations"]
        if 0 <= row < len(locs):
            return locs[row]
        return None

    def _reveal_selected_location(self) -> None:
        loc = self._selected_location()
        if loc:
            if not reveal_in_finder(str(loc["absolute_path_snapshot"])):
                self.ctx.notify("此位置為遠端或目前未掛載，無法在 Finder 開啟", "warning")

    def _copy_selected_location(self) -> None:
        loc = self._selected_location()
        if loc:
            copy_to_clipboard(str(loc["absolute_path_snapshot"]))
            self.ctx.notify("已複製檔案路徑至剪貼簿", "success")
