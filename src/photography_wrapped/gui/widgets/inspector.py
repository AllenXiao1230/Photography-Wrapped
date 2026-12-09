"""Asset Inspector panel for LibraryPage (strictly read-only on original files)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import (
    ElidedLabel,
    copy_to_clipboard,
    format_bytes,
    reveal_in_finder,
)
from photography_wrapped.models import VALID_ASSET_ROLES, VALID_EDIT_STATUSES
from photography_wrapped.review.collections import add_to_collection, create_collection
from photography_wrapped.review.corrections import clear_user_override, set_user_override
from photography_wrapped.review.labels import tag_asset, untag_asset
from photography_wrapped.scanner.relations import review_relation
from photography_wrapped.services.library_service import get_asset_inspector_detail


class AssetInspectorWidget(QWidget):
    """Right-side Inspector for viewing full metadata, manual overrides, locations, relations & picks."""

    asset_updated = Signal(int)

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._asset_id: int | None = None
        self._detail: dict[str, Any] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(14, 12, 14, 16)
        lay.setSpacing(12)

        hdr = QLabel("資產檢視器 Inspector")
        hdr.setObjectName("SectionTitle")
        lay.addWidget(hdr)

        # Preview image + identity
        self.thumb_lbl = QLabel("請點選左側媒體以檢視詳情")
        self.thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb_lbl.setMinimumHeight(140)
        self.thumb_lbl.setMaximumHeight(200)
        self.thumb_lbl.setObjectName("Card")
        lay.addWidget(self.thumb_lbl)

        self.file_title_lbl = ElidedLabel("—")
        self.file_title_lbl.setObjectName("SectionTitle")
        lay.addWidget(self.file_title_lbl)

        self.meta_summary_lbl = QLabel("")
        self.meta_summary_lbl.setWordWrap(True)
        self.meta_summary_lbl.setObjectName("KpiLabel")
        lay.addWidget(self.meta_summary_lbl)

        # Manual Override Card
        ov_card = QFrame()
        ov_card.setObjectName("Card")
        ov_lay = QVBoxLayout(ov_card)
        ov_lay.setContentsMargins(12, 10, 12, 10)
        ov_lay.setSpacing(6)
        ov_title = QLabel("人工覆寫（掃描重跑時永遠保留）")
        ov_title.setObjectName("SectionTitle")
        ov_lay.addWidget(ov_title)

        form = QFormLayout()
        self.role_combo = QComboBox()
        for r in sorted(VALID_ASSET_ROLES):
            self.role_combo.addItem(r, r)
        form.addRow("角色 (role)：", self.role_combo)

        self.edit_combo = QComboBox()
        for e in sorted(VALID_EDIT_STATUSES):
            self.edit_combo.addItem(e, e)
        form.addRow("編輯狀態：", self.edit_combo)

        self.captured_edit = QLineEdit()
        self.captured_edit.setPlaceholderText("留空不改；例如 2026-05-10T14:30:00+08:00")
        form.addRow("拍攝時間覆寫：", self.captured_edit)

        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("覆寫理由（選填）")
        form.addRow("理由：", self.reason_edit)

        self.hide_gps_chk = QCheckBox("在所有輸出中隱藏地點 (hide_gps)")
        form.addRow("", self.hide_gps_chk)
        ov_lay.addLayout(form)

        ov_btns = QHBoxLayout()
        self.save_override_btn = QPushButton("儲存手動覆寫")
        self.save_override_btn.setObjectName("PrimaryButton")
        self.save_override_btn.clicked.connect(self.save_override)
        self.clear_override_btn = QPushButton("清除覆寫")
        self.clear_override_btn.clicked.connect(self.clear_override)
        ov_btns.addWidget(self.save_override_btn)
        ov_btns.addWidget(self.clear_override_btn)
        ov_lay.addLayout(ov_btns)
        lay.addWidget(ov_card)

        # Tags & 2026 Picks Card
        cur_card = QFrame()
        cur_card.setObjectName("Card")
        cur_lay = QVBoxLayout(cur_card)
        cur_lay.setContentsMargins(12, 10, 12, 10)
        cur_lay.setSpacing(6)
        cur_title = QLabel("標籤與 2026 Picks 精選")
        cur_title.setObjectName("SectionTitle")
        cur_lay.addWidget(cur_title)

        self.labels_list_lbl = QLabel("標籤：無")
        self.labels_list_lbl.setWordWrap(True)
        cur_lay.addWidget(self.labels_list_lbl)

        tag_row = QHBoxLayout()
        self.tag_input = QLineEdit()
        self.tag_input.setPlaceholderText("輸入標籤名稱（例如：京都、人像）")
        self.add_tag_btn = QPushButton("加入標籤")
        self.add_tag_btn.clicked.connect(self.add_tag)
        self.rm_tag_btn = QPushButton("移除標籤")
        self.rm_tag_btn.clicked.connect(self.remove_tag)
        tag_row.addWidget(self.tag_input, 1)
        tag_row.addWidget(self.add_tag_btn)
        tag_row.addWidget(self.rm_tag_btn)
        cur_lay.addLayout(tag_row)

        pick_row = QHBoxLayout()
        self.pick_combo = QComboBox()
        self.add_pick_btn = QPushButton("加入 2026 Picks")
        self.add_pick_btn.setObjectName("PrimaryButton")
        self.add_pick_btn.clicked.connect(self.add_to_selected_pick)
        pick_row.addWidget(self.pick_combo, 1)
        pick_row.addWidget(self.add_pick_btn)
        cur_lay.addLayout(pick_row)
        lay.addWidget(cur_card)

        # Physical File Locations Card (STRICTLY Reveal in Finder & Copy Path ONLY!)
        loc_card = QFrame()
        loc_card.setObjectName("Card")
        loc_lay = QVBoxLayout(loc_card)
        loc_lay.setContentsMargins(12, 10, 12, 10)
        loc_lay.setSpacing(6)
        loc_title = QLabel("實體檔案位置（唯讀：僅供開啟 Finder 或複製路徑）")
        loc_title.setObjectName("SectionTitle")
        loc_lay.addWidget(loc_title)

        self.locs_table = QTableWidget(0, 3)
        self.locs_table.setHorizontalHeaderLabels(["來源", "狀態", "相對路徑"])
        self.locs_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.locs_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.locs_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.locs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.locs_table.setMaximumHeight(110)
        loc_lay.addWidget(self.locs_table)

        loc_btns = QHBoxLayout()
        self.reveal_loc_btn = QPushButton("在 Finder 顯示")
        self.reveal_loc_btn.clicked.connect(self._reveal_selected_location)
        self.copy_loc_btn = QPushButton("複製路徑")
        self.copy_loc_btn.clicked.connect(self._copy_selected_location)
        loc_btns.addWidget(self.reveal_loc_btn)
        loc_btns.addWidget(self.copy_loc_btn)
        loc_btns.addStretch(1)
        loc_lay.addLayout(loc_btns)
        lay.addWidget(loc_card)

        # Relations Card
        rel_card = QFrame()
        rel_card.setObjectName("Card")
        rel_lay = QVBoxLayout(rel_card)
        rel_lay.setContentsMargins(12, 10, 12, 10)
        rel_lay.setSpacing(6)
        rel_title = QLabel("關聯檢視（RAW+JPEG / Sidecar / Export / Live Photo）")
        rel_title.setObjectName("SectionTitle")
        rel_lay.addWidget(rel_title)

        self.rels_table = QTableWidget(0, 4)
        self.rels_table.setHorizontalHeaderLabels(["關聯類型", "對象 Asset", "信心度", "審核狀態"])
        self.rels_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rels_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.rels_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.rels_table.setMaximumHeight(110)
        rel_lay.addWidget(self.rels_table)

        rel_btns = QHBoxLayout()
        self.confirm_rel_btn = QPushButton("確認關聯")
        self.confirm_rel_btn.clicked.connect(lambda: self._review_selected_relation("confirmed"))
        self.reject_rel_btn = QPushButton("拒絕關聯")
        self.reject_rel_btn.clicked.connect(lambda: self._review_selected_relation("rejected"))
        rel_btns.addWidget(self.confirm_rel_btn)
        rel_btns.addWidget(self.reject_rel_btn)
        rel_btns.addStretch(1)
        rel_lay.addLayout(rel_btns)
        lay.addWidget(rel_card)

        # Scan Runs & Metadata Provenance Card (§14.5 & §17.5 #6)
        prov_card = QFrame()
        prov_card.setObjectName("Card")
        pv_lay = QVBoxLayout(prov_card)
        pv_lay.setContentsMargins(12, 10, 12, 10)
        pv_lay.setSpacing(6)
        pv_title = QLabel("掃描批次與日期／Metadata 來源依據 (Scan Run & Provenance)")
        pv_title.setObjectName("SectionTitle")
        self.provenance_lbl = QLabel("—")
        self.provenance_lbl.setWordWrap(True)
        self.provenance_lbl.setObjectName("KpiLabel")
        pv_lay.addWidget(pv_title)
        pv_lay.addWidget(self.provenance_lbl)
        lay.addWidget(prov_card)

        lay.addStretch(1)
        self._set_controls_enabled(False)

    def _set_controls_enabled(self, enabled: bool) -> None:
        for w in (
            self.role_combo,
            self.edit_combo,
            self.captured_edit,
            self.reason_edit,
            self.hide_gps_chk,
            self.save_override_btn,
            self.clear_override_btn,
            self.tag_input,
            self.add_tag_btn,
            self.rm_tag_btn,
            self.pick_combo,
            self.add_pick_btn,
            self.reveal_loc_btn,
            self.copy_loc_btn,
            self.confirm_rel_btn,
            self.reject_rel_btn,
        ):
            w.setEnabled(enabled)

    def load_asset(self, asset_id: int | None) -> None:
        self._asset_id = asset_id
        if asset_id is None:
            self._detail = None
            self.thumb_lbl.setPixmap(QPixmap())
            self.thumb_lbl.setText("請點選左側媒體以檢視詳情")
            self.file_title_lbl.setText("—")
            self.meta_summary_lbl.setText("")
            self.locs_table.setRowCount(0)
            self.rels_table.setRowCount(0)
            self._set_controls_enabled(False)
            return

        detail = get_asset_inspector_detail(self.ctx.paths.db_path, asset_id)
        self._detail = detail
        if detail is None:
            self._set_controls_enabled(False)
            return

        self._set_controls_enabled(True)
        asset = detail["asset"]
        photo = detail["photo_metadata"] or {}
        video = detail["video_metadata"] or {}
        locs = detail["locations"]
        override = detail["override"] or {}

        # Thumbnail preview (strictly from app cache)
        tp = detail.get("thumb_path")
        if tp and Path(tp).is_file():
            pix = QPixmap(tp)
            if not pix.isNull():
                self.thumb_lbl.setPixmap(
                    pix.scaled(280, 180, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                )
            else:
                self.thumb_lbl.setPixmap(QPixmap())
                self.thumb_lbl.setText(f"[{asset['file_format'].upper()}] 尚無縮圖快取")
        else:
            self.thumb_lbl.setPixmap(QPixmap())
            self.thumb_lbl.setText(f"[{asset['file_format'].upper()}] 尚無縮圖快取（可點擊上方產生快取）")

        fname = locs[0]["file_name"] if locs else f"asset_{asset_id}"
        self.file_title_lbl.setText(f"#{asset_id}  {fname}")

        cam = " ".join(
            x for x in (photo.get("camera_make") or video.get("camera_make"), photo.get("camera_model") or video.get("camera_model")) if x
        ) or "未知機身"
        lens = photo.get("lens_model") or "—"
        cap = photo.get("captured_at_local") or video.get("captured_at_local") or photo.get("captured_at_utc") or video.get("captured_at_utc") or "無可信拍攝時間"
        cap_src = photo.get("captured_at_source") or video.get("captured_at_source") or "—"
        tz_st = photo.get("timezone_status") or video.get("timezone_status") or "unknown"
        meta_st = photo.get("metadata_status") or video.get("metadata_status") or "—"
        exp_parts = []
        if photo.get("focal_length_mm"):
            exp_parts.append(f"{photo['focal_length_mm']:.0f}mm")
        if photo.get("aperture"):
            exp_parts.append(f"f/{photo['aperture']:.1f}")
        if photo.get("iso"):
            exp_parts.append(f"ISO {photo['iso']}")
        if video.get("duration_seconds"):
            exp_parts.append(f"{video['duration_seconds']:.1f}s")
        exp_txt = " · ".join(exp_parts) if exp_parts else "—"

        dims = f"{asset['width']}×{asset['height']}" if asset.get("width") and asset.get("height") else "—"
        self.meta_summary_lbl.setText(
            f"SHA-256：{str(asset['sha256'])[:16]}… ｜ 類型：{asset['media_type']} ({asset['file_format']})\n"
            f"容量：{format_bytes(asset['file_size'])} ｜ 尺寸：{dims} ｜ 參數：{exp_txt}\n"
            f"機身：{cam} ｜ 鏡頭：{lens}\n"
            f"拍攝時間：{cap}（來源：{cap_src}，時區：{tz_st}）\n"
            f"分類：{asset['asset_role']} / {asset['edit_status']}（方式：{asset['classification_method']}；理由：{asset.get('classification_reason') or '—'}）\n"
            f"Metadata 狀態：{meta_st} ｜ 實體副本數：{len(locs)}"
        )

        # Populate override fields
        idx_r = self.role_combo.findData(asset["asset_role"])
        if idx_r >= 0:
            self.role_combo.setCurrentIndex(idx_r)
        idx_e = self.edit_combo.findData(asset["edit_status"])
        if idx_e >= 0:
            self.edit_combo.setCurrentIndex(idx_e)
        self.captured_edit.setText(str(override.get("captured_at_local") or ""))
        self.reason_edit.setText(str(override.get("reason") or ""))
        self.hide_gps_chk.setChecked(bool(override.get("hide_gps")))
        self.clear_override_btn.setEnabled(bool(override))

        # Populate labels
        lbl_names = [str(x["name"]) for x in detail["labels"]]
        self.labels_list_lbl.setText("標籤：" + ("、".join(lbl_names) if lbl_names else "無"))

        # Populate Picks selector
        self.pick_combo.clear()
        cols = detail["all_collections"]
        if not cols:
            self.pick_combo.addItem("2026 年度精選 (自動建立 picks-2026)", "picks-2026")
        else:
            for c in cols:
                mark = " ✓" if c["slug"] in detail["in_collections"] else ""
                self.pick_combo.addItem(f"{c['title']} ({c['slug']}){mark}", c["slug"])

        # Populate locations table
        self.locs_table.setRowCount(len(locs))
        for i, l in enumerate(locs):
            self.locs_table.setItem(i, 0, QTableWidgetItem(str(l["source_id"])))
            self.locs_table.setItem(i, 1, QTableWidgetItem("可用" if l["is_available"] else "缺漏"))
            it = QTableWidgetItem(str(l["relative_path"]))
            it.setToolTip(str(l["absolute_path_snapshot"]))
            self.locs_table.setItem(i, 2, it)
        if locs:
            self.locs_table.selectRow(0)

        # Populate relations table
        rels = detail["relations"]
        self.rels_table.setRowCount(len(rels))
        for i, r in enumerate(rels):
            other = r["to_asset_id"] if int(r["from_asset_id"]) == asset_id else r["from_asset_id"]
            self.rels_table.setItem(i, 0, QTableWidgetItem(str(r["relation_type"])))
            self.rels_table.setItem(i, 1, QTableWidgetItem(f"#{other}"))
            self.rels_table.setItem(i, 2, QTableWidgetItem(f"{float(r['confidence']):.2f}"))
            self.rels_table.setItem(i, 3, QTableWidgetItem(str(r["review_status"])))
        if rels:
            self.rels_table.selectRow(0)

        # Populate Scan Run & Provenance traceability (§14.5 & §17.5 #6)
        sr_lines = [
            f"• Scan Run #{sr['id']} ({sr['source_id']}) — {sr['status']} ({str(sr.get('finished_at') or sr.get('started_at') or '')[:19]}, v{sr.get('scanner_version')})"
            for sr in (detail.get("scan_runs") or [])
        ]
        pv_lines = [
            f"• [{p['source_kind']}/{p['field_group']}] 時間={p.get('captured_at_local') or p.get('captured_at_utc') or '—'} (時區={p.get('timezone_status')}, 信心={p.get('confidence')})"
            for p in (detail.get("provenance") or [])
        ]
        blocks: list[str] = []
        if sr_lines:
            blocks.append("最近掃描批次：\n" + "\n".join(sr_lines))
        if pv_lines:
            blocks.append("Metadata 來源紀錄：\n" + "\n".join(pv_lines))
        self.provenance_lbl.setText("\n\n".join(blocks) if blocks else "無額外掃描或來源紀錄")

    def save_override(self) -> None:
        if self._asset_id is None:
            return
        cap = self.captured_edit.text().strip() or None
        reason = self.reason_edit.text().strip() or "gui_manual_override"
        try:
            set_user_override(
                self.ctx.paths.db_path,
                self._asset_id,
                asset_role=self.role_combo.currentData(),
                edit_status=self.edit_combo.currentData(),
                captured_at=cap,
                hide_gps=self.hide_gps_chk.isChecked(),
                reason=reason,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "覆寫格式錯誤", str(exc))
            return
        self.load_asset(self._asset_id)
        self.asset_updated.emit(self._asset_id)
        self.ctx.worker.data_changed.emit("override")
        self.ctx.notify("已儲存人工覆寫（後續掃描永久保留）", "success")

    def clear_override(self) -> None:
        if self._asset_id is None:
            return
        clear_user_override(self.ctx.paths.db_path, self._asset_id, reason="gui_cleared")
        self.load_asset(self._asset_id)
        self.asset_updated.emit(self._asset_id)
        self.ctx.worker.data_changed.emit("override")
        self.ctx.notify("已清除人工覆寫", "info")

    def add_tag(self) -> None:
        if self._asset_id is None:
            return
        name = self.tag_input.text().strip()
        if not name:
            return
        tag_asset(self.ctx.paths.db_path, self._asset_id, name)
        self.tag_input.clear()
        self.load_asset(self._asset_id)
        self.asset_updated.emit(self._asset_id)
        self.ctx.notify(f"已加入標籤：{name}", "success")

    def remove_tag(self) -> None:
        if self._asset_id is None:
            return
        name = self.tag_input.text().strip()
        if not name and self._detail and self._detail["labels"]:
            name = str(self._detail["labels"][-1]["name"])
        if not name:
            return
        untag_asset(self.ctx.paths.db_path, self._asset_id, name)
        self.tag_input.clear()
        self.load_asset(self._asset_id)
        self.asset_updated.emit(self._asset_id)
        self.ctx.notify(f"已移除標籤：{name}", "info")

    def add_to_selected_pick(self) -> None:
        if self._asset_id is None or self._detail is None:
            return
        slug = str(self.pick_combo.currentData() or "picks-2026")
        if not self._detail["all_collections"]:
            create_collection(
                self.ctx.paths.db_path,
                slug=slug,
                title="2026 年度精選",
                year=2026,
            )
        add_to_collection(self.ctx.paths.db_path, slug, self._asset_id)
        self.load_asset(self._asset_id)
        self.asset_updated.emit(self._asset_id)
        self.ctx.worker.data_changed.emit("collections")
        self.ctx.notify(f"已加入精選集：{slug}", "success")

    def _selected_location(self) -> dict[str, Any] | None:
        if not self._detail:
            return None
        row = self.locs_table.currentRow()
        locs = self._detail["locations"]
        if 0 <= row < len(locs):
            return locs[row]
        return None

    def _reveal_selected_location(self) -> None:
        loc = self._selected_location()
        if loc:
            if not reveal_in_finder(str(loc["absolute_path_snapshot"])):
                self.ctx.notify("此資產為遠端純 Metadata 或目前未掛載，無本機檔案可開啟", "warning")

    def _copy_selected_location(self) -> None:
        loc = self._selected_location()
        if loc:
            copy_to_clipboard(str(loc["absolute_path_snapshot"]))
            self.ctx.notify("已複製路徑至剪貼簿", "success")

    def _review_selected_relation(self, status: str) -> None:
        if not self._detail or self._asset_id is None:
            return
        row = self.rels_table.currentRow()
        rels = self._detail["relations"]
        if not (0 <= row < len(rels)):
            return
        review_relation(self.ctx.paths.db_path, int(rels[row]["id"]), status)
        self.load_asset(self._asset_id)
        self.asset_updated.emit(self._asset_id)
