"""Page 9: Settings & Doctor — App paths, diagnostics, privacy defaults, backup/restore, and theme."""

from __future__ import annotations

import json
import os
import platform
import sqlite3
import sys
from pathlib import Path
from typing import Any

from PySide6 import __version__ as pyside_version
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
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

from photography_wrapped.backup import BackupError, backup_database, restore_database
from photography_wrapped.db import assert_path_outside_sources, check_integrity
from photography_wrapped.exports.pdf_report import find_headless_browser
from photography_wrapped.gui.context import AppContext, AppPaths
from photography_wrapped.gui.utils import tint_status_item
from photography_wrapped.media.thumbnails import ThumbnailSafetyError, find_ffmpeg, find_sips
from photography_wrapped.migrations import get_schema_version
from photography_wrapped.scanner.exiftool import find_exiftool, get_exiftool_version
from photography_wrapped.scanner.ffprobe import find_ffprobe, get_ffprobe_version
from photography_wrapped.services.library_service import (
    clear_app_thumbnail_cache,
    validate_single_media_readonly,
)


def collect_doctor_checks(paths: AppPaths) -> list[tuple[str, str, str]]:
    """Run strictly read-only system & toolchain diagnostics (never writes into source dirs)."""
    checks: list[tuple[str, str, str]] = []
    checks.append(
        ("作業系統", "ok", f"{platform.system()} {platform.mac_ver()[0] or platform.release()} ({platform.machine()})")
    )
    py_v = sys.version_info
    checks.append(
        ("Python", "ok" if py_v >= (3, 11) else "error", f"{py_v.major}.{py_v.minor}.{py_v.micro} (需求 >= 3.11)")
    )
    checks.append(("PySide6 GUI", "ok", f"PySide6 {pyside_version}"))
    checks.append(("SQLite 引擎", "ok", f"SQLite {sqlite3.sqlite_version}"))

    if paths.db_path.is_file():
        ok, msgs = check_integrity(paths.db_path)
        ver = get_schema_version(paths.db_path)
        checks.append(
            (
                "本機資料庫",
                "ok" if ok else "error",
                f"Schema v{ver} ｜ integrity_check={msgs[0] if msgs else 'unknown'} ({paths.db_path})",
            )
        )
    else:
        checks.append(("本機資料庫", "warning", f"尚未初始化（將於首次新增來源或掃描時自動建立）：{paths.db_path}"))

    ex = find_exiftool()
    checks.append(
        (
            "ExifTool",
            "ok" if ex else "warning",
            f"{ex} (v{get_exiftool_version(ex)})" if ex else "未找到（相片 EXIF 解析將降級）",
        )
    )
    fp = find_ffprobe()
    checks.append(
        (
            "FFprobe",
            "ok" if fp else "warning",
            f"{fp} ({get_ffprobe_version(fp)})" if fp else "未找到（影片 metadata 解析將降級）",
        )
    )
    ff = find_ffmpeg()
    checks.append(("FFmpeg", "ok" if ff else "warning", ff or "未找到（年度影片與影片海報將不可用）"))
    sips = find_sips()
    checks.append(("macOS sips", "ok" if sips else "warning", sips or "未找到"))
    chrome = find_headless_browser()
    checks.append(
        ("Headless Chrome (PDF/字卡)", "ok" if chrome else "warning", chrome or "未找到（PDF 列印需要 Chromium）")
    )

    # Writable check strictly on App's own parent directories
    for label, p in (
        ("Staging 目錄", paths.staging_path),
        ("Cache 目錄", paths.cache_dir),
        ("Outputs 目錄", paths.output_path),
        ("Backups 目錄", paths.backup_path),
    ):
        probe = p if p.exists() else p.parent
        writable = os.access(probe, os.W_OK) if probe.exists() else True
        checks.append((label, "ok" if writable else "error", str(p)))

    return checks


class SettingsPage(QWidget):
    """Settings & Diagnostics page: App paths, Doctor, Privacy defaults, Backup/Restore, and Theme."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(14)

        title = QLabel("系統設定與環境診斷 Settings & Doctor")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        # Appearance & Accessibility Card
        theme_card = QFrame()
        theme_card.setObjectName("Card")
        tl = QHBoxLayout(theme_card)
        tl.setContentsMargins(14, 12, 14, 12)
        tl.addWidget(QLabel("介面主題（深色 / 淺色高對比）："))
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("深色模式 (Dark)", "dark")
        self.theme_combo.addItem("淺色模式 (Light)", "light")
        self.theme_combo.setCurrentIndex(0 if self.ctx.theme == "dark" else 1)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        self.ctx.theme_changed.connect(self._sync_theme_combo)
        tl.addWidget(self.theme_combo)
        tl.addSpacing(20)
        tl.addWidget(QLabel("快捷鍵：⌘1 ～ ⌘9 切換頁面 ｜ ⌘F 快速搜尋媒體庫"))
        tl.addStretch(1)
        lay.addWidget(theme_card)

        # App Paths Card
        paths_card = QFrame()
        paths_card.setObjectName("Card")
        pl = QVBoxLayout(paths_card)
        pl.setContentsMargins(14, 12, 14, 12)
        pl.setSpacing(8)
        pl_title = QLabel("App 自有資料目錄設定（建議全部位於本機內接 SSD，絕不可指向原始素材來源目錄）")
        pl_title.setObjectName("SectionTitle")
        pl.addWidget(pl_title)

        form = QFormLayout()
        self._path_edits: dict[str, QLineEdit] = {}
        for key, label, is_file in (
            ("db_path", "SQLite 資料庫：", True),
            ("staging_path", "Staging 暫存目錄：", False),
            ("cache_dir", "縮圖快取目錄：", False),
            ("output_path", "成果輸出目錄：", False),
            ("backup_path", "資料庫備份目錄：", False),
            ("log_path", "日誌目錄：", False),
            ("sources_config_path", "sources.json 同步檔：", True),
        ):
            row = QHBoxLayout()
            ed = QLineEdit()
            btn = QPushButton("變更…")
            btn.clicked.connect(lambda _c=False, k=key, f=is_file: self._browse_path(k, f))
            row.addWidget(ed, 1)
            row.addWidget(btn)
            form.addRow(label, row)
            self._path_edits[key] = ed
        pl.addLayout(form)

        p_btns = QHBoxLayout()
        self.save_paths_btn = QPushButton("儲存路徑設定")
        self.save_paths_btn.setObjectName("PrimaryButton")
        self.save_paths_btn.clicked.connect(self.save_paths)
        self.reset_paths_btn = QPushButton("重設為預設路徑")
        self.reset_paths_btn.clicked.connect(self.reset_paths)
        p_btns.addWidget(self.save_paths_btn)
        p_btns.addWidget(self.reset_paths_btn)
        p_btns.addStretch(1)
        pl.addLayout(p_btns)
        lay.addWidget(paths_card)

        # Privacy Defaults Card
        priv_card = QFrame()
        priv_card.setObjectName("Card")
        prl = QVBoxLayout(priv_card)
        prl.setContentsMargins(14, 12, 14, 12)
        prl.addWidget(QLabel("隱私與離線安全預設（全數預設保護開啟）"))
        priv_desc = QLabel(
            "• 精確 GPS 座標：預設於 Web / PDF / 影片 / CSV / JSON 省略（僅輸出 0.1° 粗粒度區格）\n"
            "• 相機機身序號與本機絕對路徑：預設於分享輸出與日誌遮罩省略\n"
            "• Reverse Geocoding / 雲端同步 / 外部 API 上傳：預設完全關閉，100% 離線本機運作\n"
            "• 原始素材目錄：永遠以 read_only=true、follow_symlinks=false 唯讀存取"
        )
        priv_desc.setObjectName("ReadOnlyBanner")
        priv_desc.setWordWrap(True)
        prl.addWidget(priv_desc)
        lay.addWidget(priv_card)

        # Backup & Restore Card
        bk_card = QFrame()
        bk_card.setObjectName("Card")
        bkl = QVBoxLayout(bk_card)
        bkl.setContentsMargins(14, 12, 14, 12)
        bkl.setSpacing(8)
        bkl_title = QLabel("SQLite 資料庫線上備份與完整性驗證還原")
        bkl_title.setObjectName("SectionTitle")
        bkl.addWidget(bkl_title)

        bk_row = QHBoxLayout()
        self.backup_btn = QPushButton("立即建立線上備份 (Online Backup)")
        self.backup_btn.setObjectName("PrimaryButton")
        self.backup_btn.clicked.connect(self.run_backup)
        self.restore_btn = QPushButton("從備份還原資料庫 (Restore)…")
        self.restore_btn.clicked.connect(self.open_restore_dialog)
        bk_row.addWidget(self.backup_btn)
        bk_row.addWidget(self.restore_btn)
        bk_row.addStretch(1)
        bkl.addLayout(bk_row)

        self.backup_status_lbl = QLabel("尚未於本次執行備份或還原。")
        self.backup_status_lbl.setObjectName("KpiLabel")
        self.backup_status_lbl.setWordWrap(True)
        bkl.addWidget(self.backup_status_lbl)

        # Safe App-Cache Maintenance & Real Media Read-Only Validator (§14.7 & §19 Task 6)
        maint_row = QHBoxLayout()
        self.clear_cache_btn = QPushButton("清理 App 縮圖快取（僅限快取目錄）")
        self.clear_cache_btn.setObjectName("DangerButton")
        self.clear_cache_btn.clicked.connect(self.clear_cache_with_confirm)
        self.validate_media_btn = QPushButton("單檔真實素材唯讀驗證（X-M5 RAF/JPG/MOV）…")
        self.validate_media_btn.clicked.connect(self.open_validate_media_dialog)
        maint_row.addWidget(self.clear_cache_btn)
        maint_row.addWidget(self.validate_media_btn)
        maint_row.addStretch(1)
        bkl.addLayout(maint_row)

        self.maint_status_lbl = QLabel("")
        self.maint_status_lbl.setObjectName("KpiLabel")
        self.maint_status_lbl.setWordWrap(True)
        bkl.addWidget(self.maint_status_lbl)
        lay.addWidget(bk_card)

        # Doctor Diagnostics Table
        doc_hdr = QHBoxLayout()
        doc_title = QLabel("環境診斷 Doctor")
        doc_title.setObjectName("SectionTitle")
        self.run_doctor_btn = QPushButton("重新執行 Doctor 診斷")
        self.run_doctor_btn.clicked.connect(self.run_doctor)
        doc_hdr.addWidget(doc_title)
        doc_hdr.addStretch(1)
        doc_hdr.addWidget(self.run_doctor_btn)
        lay.addLayout(doc_hdr)

        self.doctor_table = QTableWidget(0, 3)
        self.doctor_table.setHorizontalHeaderLabels(["檢查項目", "狀態", "詳情"])
        self.doctor_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.doctor_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.doctor_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.doctor_table.setAlternatingRowColors(True)
        self.doctor_table.setMinimumHeight(260)
        lay.addWidget(self.doctor_table)

        self.refresh()

    def refresh(self) -> None:
        self._load_path_fields()
        self.run_doctor()

    def _load_path_fields(self) -> None:
        d = self.ctx.paths.to_dict()
        for k, ed in self._path_edits.items():
            ed.setText(d.get(k, ""))

    def _browse_path(self, key: str, is_file: bool) -> None:
        cur = self._path_edits[key].text()
        if is_file:
            p, _ = QFileDialog.getSaveFileName(self, f"選擇 {key}", cur)
            if p:
                self._path_edits[key].setText(p)
        else:
            d = QFileDialog.getExistingDirectory(self, f"選擇 {key}", cur)
            if d:
                self._path_edits[key].setText(d)

    def save_paths(self) -> bool:
        raw_vals = {k: ed.text().strip() for k, ed in self._path_edits.items()}
        missing = [k for k, v in raw_vals.items() if not v]
        if missing:
            QMessageBox.warning(
                self,
                "路徑設定無效",
                f"以下 App 路徑不可留空：{', '.join(missing)}",
            )
            return False

        new_paths = AppPaths(
            db_path=Path(raw_vals["db_path"]).expanduser(),
            staging_path=Path(raw_vals["staging_path"]).expanduser(),
            cache_dir=Path(raw_vals["cache_dir"]).expanduser(),
            output_path=Path(raw_vals["output_path"]).expanduser(),
            backup_path=Path(raw_vals["backup_path"]).expanduser(),
            log_path=Path(raw_vals["log_path"]).expanduser(),
            sources_config_path=Path(raw_vals["sources_config_path"]).expanduser(),
        )
        # Refuse any App-owned path that overlaps a configured read-only source directory!
        for label, candidate in (
            ("資料庫路徑", new_paths.db_path),
            ("Staging 目錄", new_paths.staging_path),
            ("Cache 目錄", new_paths.cache_dir),
            ("Outputs 目錄", new_paths.output_path),
            ("Backups 目錄", new_paths.backup_path),
            ("Logs 目錄", new_paths.log_path),
            ("Sources 設定檔", new_paths.sources_config_path),
        ):
            try:
                assert_path_outside_sources(
                    self.ctx.paths.db_path,
                    candidate,
                    label=label,
                    check_ancestor_overlap=True,
                )
            except ValueError as exc:
                QMessageBox.warning(self, "拒絕不安全的路徑設定", str(exc))
                return False

        self.ctx.update_paths(new_paths)
        self.ctx.notify("已儲存 App 目錄設定", "success")
        self.run_doctor()
        return True

    def reset_paths(self) -> None:
        self.ctx.update_paths(AppPaths.from_home(self.ctx.home_dir))
        self._load_path_fields()
        self.run_doctor()

    def _on_theme_changed(self) -> None:
        mode = str(self.theme_combo.currentData() or "dark")
        if mode != self.ctx.theme:
            self.ctx.set_theme(mode)

    def _sync_theme_combo(self, mode: str) -> None:
        idx = self.theme_combo.findData(mode)
        if idx >= 0 and self.theme_combo.currentIndex() != idx:
            self.theme_combo.blockSignals(True)
            self.theme_combo.setCurrentIndex(idx)
            self.theme_combo.blockSignals(False)

    def run_backup(self) -> Path | None:
        if not self.ctx.paths.db_path.is_file():
            self.backup_status_lbl.setText("尚未建立資料庫檔案，無法備份。")
            return None
        try:
            dest = backup_database(
                self.ctx.paths.db_path,
                backup_dir=self.ctx.paths.backup_path,
                reason="gui_manual",
            )
        except BackupError as exc:
            self.backup_status_lbl.setText(f"備份失敗：{exc}")
            return None
        self.backup_status_lbl.setText(f"備份成功且通過 integrity_check：{dest}")
        return dest

    def restore_from_file(self, backup_file: Path, *, skip_confirm_for_test: bool = False) -> Path | None:
        if not skip_confirm_for_test:
            reply = QMessageBox.question(
                self,
                "確認還原 SQLite 資料庫",
                f"將從以下備份檔驗證完整性後還原資料庫：\n{backup_file}\n\n"
                "系統在覆蓋前會先自動建立一份 safety backup。確定要還原嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return None
        try:
            safety = restore_database(
                backup_file,
                self.ctx.paths.db_path,
                safety_backup_dir=self.ctx.paths.backup_path,
            )
        except Exception as exc:
            self.backup_status_lbl.setText(f"還原失敗：{exc}")
            return None
        self.backup_status_lbl.setText(
            f"還原成功！還原前安全備份：{safety or '無（原 DB 不存在）'}"
        )
        self.ctx.worker.data_changed.emit("restore")
        self.run_doctor()
        return safety

    def open_restore_dialog(self) -> None:
        p, _ = QFileDialog.getOpenFileName(
            self, "選擇 SQLite 備份檔", str(self.ctx.paths.backup_path), "SQLite DB (*.db)"
        )
        if p:
            self.restore_from_file(Path(p))

    def clear_cache_with_confirm(self, *, skip_confirm_for_test: bool = False) -> dict[str, Any] | None:
        cache_path = str(self.ctx.paths.cache_dir.expanduser().resolve())
        if not skip_confirm_for_test:
            reply = QMessageBox.question(
                self,
                "確認清理 App 縮圖快取",
                f"此動作只會刪除本 App 記錄在以下快取目錄的縮圖快取檔案：\n\n{cache_path}\n\n"
                "您的任何原始素材來源目錄絕不會受到影響。確定要清理嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return None
        try:
            res = clear_app_thumbnail_cache(
                self.ctx.paths.db_path,
                self.ctx.paths.cache_dir,
                confirm_cache_dir=cache_path,
            )
        except ThumbnailSafetyError as exc:
            self.maint_status_lbl.setText(f"快取清理遭拒：{exc}")
            return None
        self.maint_status_lbl.setText(
            f"已安全清理 App 快取：移除 {res['files_removed']} 個縮圖檔（清除 {res['rows_cleared']} 筆紀錄）"
        )
        self.ctx.worker.data_changed.emit("cache")
        return res

    def validate_real_media_file(self, file_path: Path) -> dict[str, Any]:
        res = validate_single_media_readonly(file_path)
        meta = res.get("metadata") or {}
        self.maint_status_lbl.setText(
            f"唯讀驗證完成：{res['file_name']} ({res['file_format'].upper()} / signature_ok={res['signature_ok']}) ｜ "
            f"狀態={meta.get('status')} ｜ 機身={meta.get('camera_make') or ''} {meta.get('camera_model') or '—'} ｜ "
            f"時間={meta.get('captured_at_local') or meta.get('captured_at_utc') or '—'}"
        )
        return res

    def open_validate_media_dialog(self) -> None:
        p, _ = QFileDialog.getOpenFileName(
            self, "選擇要唯讀驗證的真實媒體檔案（絕不修改或複製）", ""
        )
        if not p:
            return
        try:
            res = self.validate_real_media_file(Path(p))
            QMessageBox.information(
                self,
                f"單檔唯讀驗證結果 — {res['file_name']}",
                json.dumps(res, indent=2, ensure_ascii=False),
            )
        except Exception as exc:
            QMessageBox.warning(self, "唯讀驗證失敗", str(exc))

    def run_doctor(self) -> list[tuple[str, str, str]]:
        checks = collect_doctor_checks(self.ctx.paths)
        self.doctor_table.setRowCount(len(checks))
        status_labels = {"ok": "✓ 正常", "warning": "⚠ 留意", "error": "✕ 異常"}
        for i, (name, st, detail) in enumerate(checks):
            self.doctor_table.setItem(i, 0, QTableWidgetItem(name))
            st_item = QTableWidgetItem(status_labels.get(st, st.upper()))
            tint_status_item(st_item, st if st in ("ok", "warning", "error") else "muted")
            self.doctor_table.setItem(i, 1, st_item)
            it = QTableWidgetItem(detail)
            it.setToolTip(detail)
            self.doctor_table.setItem(i, 2, it)
        return checks
