"""Page 3: Import Staging — copy-only local folder & Immich Read-Only API staging with preview, cancel, resume, and safe cleanup."""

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
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import (
    ElidedLabel,
    format_bytes,
    format_eta,
    open_folder_in_finder,
    tint_status_item,
)
from photography_wrapped.ingestion.immich_client import ImmichClientError, ImmichConnectionConfig
from photography_wrapped.ingestion.importer import ImportSafetyError
from photography_wrapped.services.immich_service import (
    apply_immich_labels_for_batch,
    create_immich_staging_batch,
    list_immich_albums,
    load_immich_config,
    preview_immich_import,
    save_immich_config,
    test_immich_connection,
)
from photography_wrapped.services.sources_service import add_or_update_source
from photography_wrapped.services.staging_service import (
    cleanup_incomplete_staging_batch,
    create_staging_batch,
    get_staging_batch,
    list_staging_batches,
    preview_staging_import,
)
from photography_wrapped.workers.immich_worker import (
    run_immich_metadata_sync_worker,
    run_immich_staging_worker,
)
from photography_wrapped.workers.job_control import JobEvent
from photography_wrapped.workers.staging_worker import run_staging_worker


class StagingPage(QWidget):
    """Copy-only Import Staging page for iPhone/Takeout folders AND self-hosted Immich servers.

    NEVER offers Move or Delete on original export folders or Immich server assets.
    """

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._last_preview: dict[str, Any] | None = None
        self._last_immich_preview: dict[str, Any] | None = None
        self._batches: list[dict[str, Any]] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        outer.addWidget(scroll)

        body = QWidget()
        scroll.setWidget(body)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(24, 18, 24, 20)
        lay.setSpacing(12)

        title = QLabel("匯入與 Immich 同步")
        title.setObjectName("PageTitle")
        lay.addWidget(title)

        banner = QLabel(
            "💡 省空間優先：Immich 與本機資料夾皆支援「純 Metadata / EXIF 唯讀索引」（不下載、不複製照片本體）；下方亦保留選用之 Copy-Only 暫存複製。"
        )
        banner.setObjectName("ReadOnlyBanner")
        banner.setWordWrap(True)
        lay.addWidget(banner)

        # Dual-source input tabs: Local Folder vs Immich Read-Only API
        self.source_tabs = QTabWidget()
        self.local_tab = self._build_local_tab()
        self.immich_tab = self._build_immich_tab()
        self.source_tabs.addTab(self.local_tab, "📁 本機資料夾（iPhone / Google Takeout）")
        self.source_tabs.addTab(self.immich_tab, "☁️ Immich 伺服器（Tailscale / 自簽 HTTPS / Cloudflare）")
        lay.addWidget(self.source_tabs)

        # Shared Preview Summary & Collisions Card
        preview_card = QFrame()
        preview_card.setObjectName("Card")
        p_lay = QVBoxLayout(preview_card)
        p_lay.setContentsMargins(14, 8, 14, 8)
        p_lay.setSpacing(5)
        p_title = QLabel("唯讀預覽摘要（按下開始複製前不會寫入任何檔案）")
        p_title.setObjectName("SectionTitle")
        self.preview_summary_lbl = QLabel("尚未執行預覽。請選擇本機資料夾或設定 Immich 連線後點擊「唯讀預覽」。")
        self.preview_summary_lbl.setWordWrap(True)
        p_lay.addWidget(p_title)
        p_lay.addWidget(self.preview_summary_lbl)

        self.collisions_table = QTableWidget(0, 2)
        self.collisions_table.setHorizontalHeaderLabels(["衝突檔案路徑 (不會被覆蓋)", "衝突原因"])
        self.collisions_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.collisions_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.collisions_table.setMaximumHeight(85)
        self.collisions_table.setVisible(False)
        p_lay.addWidget(self.collisions_table)
        lay.addWidget(preview_card)

        # Live Progress Card
        prog_card = QFrame()
        prog_card.setObjectName("Card")
        pr_lay = QVBoxLayout(prog_card)
        pr_lay.setContentsMargins(14, 8, 14, 8)
        pr_lay.setSpacing(5)
        pr_top = QHBoxLayout()
        self.current_file_lbl = ElidedLabel("目前無執行中的複製／下載任務")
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

        # Staging Batches History & Recovery Actions
        hist_hdr = QHBoxLayout()
        hist_title = QLabel("Staging 批次紀錄與安全恢復")
        hist_title.setObjectName("SectionTitle")
        hist_hdr.addWidget(hist_title)
        hist_hdr.addStretch(1)

        self.resume_batch_btn = QPushButton("繼續未完成批次 (Resume)")
        self.resume_batch_btn.clicked.connect(self.resume_selected_batch)
        self.sync_immich_labels_btn = QPushButton("同步 Immich 收藏／相簿標籤")
        self.sync_immich_labels_btn.clicked.connect(self.sync_selected_immich_labels)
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
            self.sync_immich_labels_btn,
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

        self._load_saved_immich_config()

        self.ctx.worker.job_started.connect(self._on_job_started)
        self.ctx.worker.job_event.connect(self._on_job_event)
        self.ctx.worker.job_control_changed.connect(self._on_job_control_changed)
        self.ctx.worker.job_finished.connect(self._on_job_finished)
        self.ctx.worker.data_changed.connect(lambda _: self.refresh_batches())
        self.refresh_batches()

    # ------------------------------------------------------------------
    # Tab 1: Local folder (iPhone / Google Takeout)
    # ------------------------------------------------------------------
    def _build_local_tab(self) -> QWidget:
        w = QWidget()
        s1_lay = QVBoxLayout(w)
        s1_lay.setContentsMargins(12, 10, 12, 10)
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
        self.local_direct_scan_btn = QPushButton("免複製直接唯讀掃描（省空間）→")
        self.local_direct_scan_btn.setObjectName("PrimaryButton")
        self.local_direct_scan_btn.clicked.connect(self.register_local_folder_direct_scan)
        self.copy_btn = QPushButton("2. 複製至 Staging（選用）")
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self.start_copy_to_staging)

        row2.addWidget(self.label_combo)
        row2.addWidget(self.verify_sha_chk)
        row2.addStretch(1)
        row2.addWidget(self.local_direct_scan_btn)
        row2.addWidget(self.preview_btn)
        row2.addWidget(self.copy_btn)
        s1_lay.addLayout(row2)
        return w

    # ------------------------------------------------------------------
    # Tab 2: Immich Read-Only API (Tailscale / Self-Signed HTTPS / Cloudflare)
    # ------------------------------------------------------------------
    def _build_immich_tab(self) -> QWidget:
        w = QWidget()
        vlay = QVBoxLayout(w)
        vlay.setContentsMargins(14, 12, 14, 12)
        vlay.setSpacing(10)

        # Row 1: Essential Connection Inputs (URL + API Key with eye toggle)
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        r1.addWidget(QLabel("Immich 網址："))
        self.immich_url_edit = QLineEdit()
        self.immich_url_edit.setPlaceholderText("例如 https://immich.your-domain.com 或 https://100.x.y.z:2283")
        r1.addWidget(self.immich_url_edit, 3)

        r1.addWidget(QLabel("唯讀 API Key："))
        self.immich_key_edit = QLineEdit()
        self.immich_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.immich_key_edit.setPlaceholderText("僅需唯讀權限 asset.read / album.read / server.read")
        r1.addWidget(self.immich_key_edit, 2)

        self._immich_key_eye_btn = QPushButton("👁")
        self._immich_key_eye_btn.setFixedWidth(36)
        self._immich_key_eye_btn.setToolTip("顯示 / 隱藏 API Key")
        self._immich_key_eye_btn.clicked.connect(self._toggle_immich_key_visibility)
        r1.addWidget(self._immich_key_eye_btn)
        vlay.addLayout(r1)

        # Row 2: Self-signed toggle + Test/Save/Albums + Advanced Disclosure Toggle
        conn_row = QHBoxLayout()
        conn_row.setSpacing(8)
        self.immich_insecure_chk = QCheckBox("允許自簽憑證（跳過 TLS 驗證）")
        self.immich_insecure_chk.setToolTip("透過自簽憑證 HTTPS 連線（例如 Tailscale 直連或代理主機）時請勾選。")
        conn_row.addWidget(self.immich_insecure_chk)

        self.immich_adv_toggle_btn = QPushButton("▸ 進階：自訂 CA / Cloudflare Access")
        self.immich_adv_toggle_btn.setObjectName("GhostButton")
        self.immich_adv_toggle_btn.clicked.connect(self._toggle_immich_advanced)
        conn_row.addWidget(self.immich_adv_toggle_btn)

        conn_row.addStretch(1)
        self.immich_save_cfg_btn = QPushButton("💾 儲存連線")
        self.immich_save_cfg_btn.setToolTip("安全儲存至本機（權限 0600，不進 Git）")
        self.immich_save_cfg_btn.clicked.connect(self.save_immich_settings)
        self.immich_test_btn = QPushButton("🔌 測試唯讀連線")
        self.immich_test_btn.clicked.connect(self.run_immich_test_connection)
        self.immich_load_albums_btn = QPushButton("📚 載入相簿")
        self.immich_load_albums_btn.clicked.connect(self.load_immich_albums_into_combo)
        conn_row.addWidget(self.immich_save_cfg_btn)
        conn_row.addWidget(self.immich_test_btn)
        conn_row.addWidget(self.immich_load_albums_btn)
        vlay.addLayout(conn_row)

        # Collapsible Advanced Network Panel (Custom CA + Cloudflare Access Service Token)
        self.immich_adv_box = QFrame()
        self.immich_adv_box.setObjectName("Card")
        adv_lay = QGridLayout(self.immich_adv_box)
        adv_lay.setContentsMargins(12, 8, 12, 8)
        adv_lay.setSpacing(8)
        adv_lay.addWidget(QLabel("自訂 CA 憑證 (.pem)："), 0, 0)
        self.immich_ca_edit = QLineEdit()
        self.immich_ca_edit.setPlaceholderText("選填：若想驗證自簽憑證可指定 CA .pem 檔")
        ca_btn = QPushButton("瀏覽…")
        ca_btn.clicked.connect(self._browse_immich_ca)
        ca_row = QHBoxLayout()
        ca_row.addWidget(self.immich_ca_edit, 1)
        ca_row.addWidget(ca_btn)
        adv_lay.addLayout(ca_row, 0, 1, 1, 3)

        adv_lay.addWidget(QLabel("CF-Access-Client-Id："), 1, 0)
        self.immich_cf_id_edit = QLineEdit()
        self.immich_cf_id_edit.setPlaceholderText("選填：Cloudflare Zero Trust Service Token ID")
        adv_lay.addWidget(self.immich_cf_id_edit, 1, 1)

        adv_lay.addWidget(QLabel("CF-Access-Client-Secret："), 1, 2)
        self.immich_cf_secret_edit = QLineEdit()
        self.immich_cf_secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.immich_cf_secret_edit.setPlaceholderText("選填：Cloudflare Zero Trust Secret")
        adv_lay.addWidget(self.immich_cf_secret_edit, 1, 3)

        self.immich_adv_box.setVisible(False)
        vlay.addWidget(self.immich_adv_box)

        # Connection feedback label
        self.immich_conn_lbl = ElidedLabel("尚未測試 Immich 連線（100% 唯讀，絕不修改伺服器資料）")
        self.immich_conn_lbl.setObjectName("InfoHint")
        vlay.addWidget(self.immich_conn_lbl)

        # Row 3: Filter options
        flt_row = QHBoxLayout()
        flt_row.setSpacing(8)
        flt_row.addWidget(QLabel("年份："))
        self.immich_year_spin = QSpinBox()
        self.immich_year_spin.setRange(0, 2100)
        self.immich_year_spin.setSpecialValueText("全部")
        self.immich_year_spin.setValue(2026)
        flt_row.addWidget(self.immich_year_spin)

        flt_row.addWidget(QLabel("相簿："))
        self.immich_album_combo = QComboBox()
        self.immich_album_combo.addItem("全部相簿", "")
        self.immich_album_combo.setMinimumWidth(140)
        flt_row.addWidget(self.immich_album_combo)

        self.immich_fav_only_chk = QCheckBox("僅收藏")
        self.immich_videos_chk = QCheckBox("含影片")
        self.immich_videos_chk.setChecked(True)
        self.immich_tags_chk = QCheckBox("保留收藏 / 相簿標籤")
        self.immich_tags_chk.setChecked(True)
        flt_row.addWidget(self.immich_fav_only_chk)
        flt_row.addWidget(self.immich_videos_chk)
        flt_row.addWidget(self.immich_tags_chk)

        flt_row.addWidget(QLabel("來源標籤："))
        self.immich_label_edit = QLineEdit("Immich_2026")
        self.immich_label_edit.setMaximumWidth(130)
        flt_row.addWidget(self.immich_label_edit)
        flt_row.addStretch(1)
        vlay.addLayout(flt_row)

        # Row 4: Primary Zero-Copy Sync CTA + Optional Staging Download
        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.immich_meta_sync_btn = QPushButton("✨ 僅同步 Metadata / EXIF（不下載照片・0 B）")
        self.immich_meta_sync_btn.setObjectName("PrimaryButton")
        self.immich_meta_sync_btn.setToolTip(
            "只從 Immich API 讀取 EXIF、拍攝時間、相機鏡頭、相簿與收藏寫入 SQLite，下載照片本體為 0 bytes！"
        )
        self.immich_meta_sync_btn.clicked.connect(self.start_immich_metadata_only_sync)

        self.immich_preview_btn = QPushButton("1. 唯讀預覽數量")
        self.immich_preview_btn.clicked.connect(self.run_immich_preview)
        self.immich_copy_btn = QPushButton("下載原檔至 Staging（選用）")
        self.immich_copy_btn.setEnabled(False)
        self.immich_copy_btn.clicked.connect(self.start_immich_copy_to_staging)

        act_row.addWidget(self.immich_meta_sync_btn)
        act_row.addStretch(1)
        act_row.addWidget(self.immich_preview_btn)
        act_row.addWidget(self.immich_copy_btn)
        vlay.addLayout(act_row)

        # Next-step banner shown after metadata-only sync completes
        self.immich_next_row = QWidget()
        nx_lay = QHBoxLayout(self.immich_next_row)
        nx_lay.setContentsMargins(0, 2, 0, 0)
        nx_lay.setSpacing(8)
        nx_lbl = QLabel("🎉 同步完成！下一步：")
        nx_lbl.setObjectName("KpiLabel")
        btn_nx_ins = QPushButton("✨ 前往年度洞察與統計 →")
        btn_nx_ins.setObjectName("SuccessButton")
        btn_nx_ins.clicked.connect(lambda: self.ctx.navigate_to("insights"))
        btn_nx_lib = QPushButton("🖼️ 瀏覽媒體庫")
        btn_nx_lib.clicked.connect(lambda: self.ctx.navigate_to("library"))
        btn_nx_out = QPushButton("🎁 輸出 Web / PDF 報告")
        btn_nx_out.clicked.connect(lambda: self.ctx.navigate_to("outputs"))
        nx_lay.addWidget(nx_lbl)
        nx_lay.addWidget(btn_nx_ins)
        nx_lay.addWidget(btn_nx_lib)
        nx_lay.addWidget(btn_nx_out)
        nx_lay.addStretch(1)
        self.immich_next_row.setVisible(False)
        vlay.addWidget(self.immich_next_row)

        return w

    def _toggle_immich_key_visibility(self) -> None:
        is_pw = self.immich_key_edit.echoMode() == QLineEdit.EchoMode.Password
        self.immich_key_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if is_pw else QLineEdit.EchoMode.Password
        )

    def _toggle_immich_advanced(self) -> None:
        show = not self.immich_adv_box.isVisible()
        self.immich_adv_box.setVisible(show)
        self.immich_adv_toggle_btn.setText(
            "▾ 隱藏進階網路設定" if show else "▸ 進階：自訂 CA / Cloudflare Access"
        )

    def _immich_config_path(self) -> Path:
        return self.ctx.home_dir / "immich_connection.json"

    def _load_saved_immich_config(self) -> None:
        cfg = load_immich_config(self._immich_config_path())
        if cfg is None:
            return
        self.immich_url_edit.setText(cfg.base_url)
        self.immich_key_edit.setText(cfg.api_key)
        self.immich_insecure_chk.setChecked(not cfg.verify_tls)
        self.immich_ca_edit.setText(cfg.ca_bundle_path or "")
        self.immich_cf_id_edit.setText(cfg.cf_access_client_id or "")
        self.immich_cf_secret_edit.setText(cfg.cf_access_client_secret or "")
        if cfg.ca_bundle_path or cfg.cf_access_client_id or cfg.cf_access_client_secret:
            self.immich_adv_box.setVisible(True)
            self.immich_adv_toggle_btn.setText("▾ 隱藏進階網路設定")

    def current_immich_config(self) -> ImmichConnectionConfig:
        return ImmichConnectionConfig(
            base_url=self.immich_url_edit.text().strip(),
            api_key=self.immich_key_edit.text().strip(),
            verify_tls=not self.immich_insecure_chk.isChecked(),
            ca_bundle_path=self.immich_ca_edit.text().strip() or None,
            cf_access_client_id=self.immich_cf_id_edit.text().strip() or None,
            cf_access_client_secret=self.immich_cf_secret_edit.text().strip() or None,
        )

    def _browse_immich_ca(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "選擇自訂 CA 憑證檔 (.pem / .crt)", "", "Certificates (*.pem *.crt *.cer)")
        if p:
            self.immich_ca_edit.setText(p)

    def save_immich_settings(self) -> Path:
        cfg = self.current_immich_config()
        saved_path = save_immich_config(self._immich_config_path(), cfg)
        self.immich_conn_lbl.setText(f"✓ 已安全儲存本機連線設定（權限 0600，不進 Git）：{saved_path.name}")
        self.ctx.notify("已儲存 Immich 連線設定 (0600)", "success")
        return saved_path

    def run_immich_test_connection(self) -> dict[str, Any] | None:
        try:
            cfg = self.current_immich_config()
            res = test_immich_connection(cfg)
        except ImmichClientError as exc:
            self.immich_conn_lbl.setText(f"✕ 連線失敗：{exc}")
            self.ctx.notify("Immich 連線失敗，請檢查網址、憑證或 API Key", "error")
            return None
        tls_note = "已驗證 TLS" if res["verify_tls"] else "自簽憑證（跳過驗證）"
        self.immich_conn_lbl.setText(
            f"✓ 唯讀連線成功！Immich v{res['version']} ｜ 使用者：{res['user_name']} ｜ {tls_note}"
        )
        self.ctx.notify(f"Immich v{res['version']} 唯讀連線成功", "success")
        return res

    def load_immich_albums_into_combo(self) -> list[dict[str, Any]]:
        try:
            albums = list_immich_albums(self.current_immich_config())
        except ImmichClientError as exc:
            self.immich_conn_lbl.setText(f"讀取相簿失敗：{exc}")
            return []
        self.immich_album_combo.clear()
        self.immich_album_combo.addItem("全部相簿", "")
        for a in albums:
            self.immich_album_combo.addItem(f"{a['albumName']} ({a['assetCount']})", a["id"])
        self.immich_conn_lbl.setText(f"已載入 {len(albums)} 個 Immich 相簿（唯讀）")
        return albums

    def run_immich_preview(self) -> dict[str, Any] | None:
        try:
            cfg = self.current_immich_config()
            year_val = self.immich_year_spin.value()
            preview = preview_immich_import(
                cfg,
                self.ctx.paths.staging_path,
                label=self.immich_label_edit.text().strip() or "Immich_2026",
                year=year_val if year_val > 0 else None,
                album_id=self.immich_album_combo.currentData() or None,
                favorites_only=self.immich_fav_only_chk.isChecked(),
                include_videos=self.immich_videos_chk.isChecked(),
                include_album_tags=self.immich_tags_chk.isChecked(),
            )
        except (ImmichClientError, ImportSafetyError, ValueError) as exc:
            self.immich_conn_lbl.setText(f"預覽失敗：{exc}")
            return None

        self._last_immich_preview = preview
        self.collisions_table.setVisible(False)
        self.preview_summary_lbl.setText(
            f"Immich 來源：{preview['source_root']} → 目的地：{preview['destination_root']}\n"
            f"總項目數：{preview['files_total']}（相片 {preview['photos_count']} ｜ 影片 {preview['videos_count']} ｜ 收藏 {preview['favorites_count']}）｜ "
            f"預估容量：{format_bytes(preview['bytes_total'])}\n"
            f"本地已存在同名檔（將比對 SHA-256，相同跳過、不同絕不覆蓋）：{preview['existing_on_disk']}\n"
            f"Manifest 檔名：{preview['manifest_name']}"
        )
        self.immich_copy_btn.setEnabled(preview["files_total"] > 0 and not self.ctx.worker.is_busy())
        return preview

    def start_immich_metadata_only_sync(self) -> bool:
        """Zero-copy metadata & EXIF sync directly from Immich API into SQLite (0 media bytes downloaded)."""
        if self.ctx.worker.is_busy():
            QMessageBox.information(self, "背景任務執行中", "請先等待目前任務結束或取消。")
            return False
        try:
            cfg = self.current_immich_config()
            cfg.normalized_api_base()
            if not cfg.api_key:
                raise ImmichClientError("請先輸入 Immich 唯讀 API Key。")
            save_immich_config(self._immich_config_path(), cfg)
        except ImmichClientError as exc:
            self.immich_conn_lbl.setText(f"無法啟動同步：{exc}")
            return False

        year_val = self.immich_year_spin.value()
        year = year_val if year_val > 0 else None
        raw_lbl = self.immich_label_edit.text().strip() or f"immich-{year or 'all'}"
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", raw_lbl.lower()).strip("-") or "immich-meta"
        self.ctx.worker.start_job(
            job_type="scan",
            title=f"Immich 純 Metadata/EXIF 同步（不下載照片：{raw_lbl}）",
            target=run_immich_metadata_sync_worker,
            args=(str(self.ctx.paths.db_path), cfg.to_worker_dict()),
            kwargs={
                "source_id": slug,
                "source_name": f"Immich Metadata - {raw_lbl}",
                "year": year,
                "album_id": self.immich_album_combo.currentData() or None,
                "favorites_only": self.immich_fav_only_chk.isChecked(),
                "include_videos": self.immich_videos_chk.isChecked(),
                "tag_favorites": self.immich_tags_chk.isChecked(),
                "tag_albums": self.immich_tags_chk.isChecked(),
            },
        )
        return True

    def register_local_folder_direct_scan(self) -> str | None:
        """Register local export folder directly as read-only source without copying any media files."""
        src = self.source_dir_edit.text().strip()
        label = self.label_combo.currentText().strip() or "local-media"
        if not src:
            QMessageBox.warning(self, "尚未選擇資料夾", "請先選擇要唯讀掃描的本機或外接資料夾。")
            return None
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", label.lower()).strip("-") or "local-media"
        src_id = f"direct-{slug}"
        add_or_update_source(
            self.ctx.paths.db_path,
            source_id=src_id,
            name=f"{label}（免複製唯讀）",
            source_type="local_folder",
            path=src,
            sources_config_path=self.ctx.paths.sources_config_path,
        )
        self.ctx.worker.data_changed.emit("sources")
        self.ctx.navigate_to("scanner", {"select_source_id": src_id})
        return src_id

    def start_immich_copy_to_staging(self) -> int | None:
        if self.ctx.worker.is_busy():
            QMessageBox.information(self, "背景任務執行中", "請先等待目前任務結束或取消。")
            return None
        try:
            cfg = self.current_immich_config()
            save_immich_config(self._immich_config_path(), cfg)
            year_val = self.immich_year_spin.value()
            created = create_immich_staging_batch(
                self.ctx.paths.db_path,
                cfg,
                self.ctx.paths.staging_path,
                label=self.immich_label_edit.text().strip() or "Immich_2026",
                year=year_val if year_val > 0 else None,
                album_id=self.immich_album_combo.currentData() or None,
                favorites_only=self.immich_fav_only_chk.isChecked(),
                include_videos=self.immich_videos_chk.isChecked(),
                include_album_tags=self.immich_tags_chk.isChecked(),
            )
        except (ImmichClientError, ImportSafetyError, ValueError) as exc:
            self.immich_conn_lbl.setText(f"建立 Immich 批次失敗：{exc}")
            return None

        batch_id = int(created["batch_id"])
        self.refresh_batches()
        self.launch_immich_staging_batch(batch_id, created["label"], cfg=cfg)
        return batch_id

    def launch_immich_staging_batch(
        self,
        batch_id: int,
        label: str = "",
        *,
        cfg: ImmichConnectionConfig | None = None,
        retry_errors: bool = False,
    ) -> None:
        eff_cfg = cfg or load_immich_config(self._immich_config_path()) or self.current_immich_config()
        self.ctx.worker.start_job(
            job_type="import_staging",
            title=f"從 Immich 下載至 Staging #{batch_id} ({label})",
            target=run_immich_staging_worker,
            args=(str(self.ctx.paths.db_path), batch_id, eff_cfg.to_worker_dict()),
            kwargs={"retry_errors": retry_errors},
        )

    # ------------------------------------------------------------------
    # Local folder actions (preserved 100%)
    # ------------------------------------------------------------------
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
        # Automatically route Immich batches to the Immich download worker!
        try:
            b = get_staging_batch(self.ctx.paths.db_path, batch_id)
            if str(b.get("source_root", "")).startswith("immich://"):
                self.launch_immich_staging_batch(
                    batch_id,
                    label or str(b.get("label", "")),
                    retry_errors=(b.get("status") == "completed_with_errors"),
                )
                return
        except Exception:
            pass
        self.ctx.worker.start_job(
            job_type="import_staging",
            title=f"複製至 Staging #{batch_id} ({label})",
            target=run_staging_worker,
            args=(str(self.ctx.paths.db_path), batch_id),
        )

    # ------------------------------------------------------------------
    # Shared Worker Signals & Batch Table
    # ------------------------------------------------------------------
    def _on_job_started(self, _jid: str, job_type: str, title: str) -> None:
        is_stage = job_type == "import_staging"
        is_immich_meta = job_type == "scan" and "Immich 純 Metadata" in title
        # Immich metadata-only sync is idempotent (cancel & re-run), so only staging copy enables Pause
        self.pause_btn.setEnabled(is_stage)
        self.cancel_btn.setEnabled(is_stage or is_immich_meta)
        self.copy_btn.setEnabled(False)
        self.immich_copy_btn.setEnabled(False)
        self.immich_meta_sync_btn.setEnabled(False)
        if is_stage or is_immich_meta:
            self.immich_next_row.setVisible(False)
            self.current_file_lbl.setText(title)

    def _on_job_control_changed(self, _jid: str, state: str) -> None:
        if state == "pausing":
            self.pause_btn.setEnabled(False)
            self.current_file_lbl.setText("⏳ 正在安全暫停…")
        elif state == "cancelling":
            self.pause_btn.setEnabled(False)
            self.cancel_btn.setEnabled(False)
            self.current_file_lbl.setText("⏳ 正在安全取消…")

    def _on_job_event(self, ev: JobEvent) -> None:
        p = ev.payload or {}
        if ev.job_type == "scan" and ev.event_type == "progress" and "Immich metadata-only" in ev.message:
            idx = int(p.get("indexed", 0))
            disc = max(1, int(p.get("discovered", 1)))
            self.progress_bar.setRange(0, disc)
            self.progress_bar.setValue(min(idx, disc))
            self.current_file_lbl.setText(f"純 Metadata 同步中（0 B 媒體下載）：{p.get('current_file', '')}")
            self.metrics_lbl.setText(f"已寫入 SQLite Metadata：{idx}/{disc} 筆 ｜ 下載照片本體：0 B")
            return
        if ev.job_type != "import_staging":
            return
        if ev.event_type == "progress":
            done = int(p.get("files_done", 0))
            total = max(1, int(p.get("files_total", 1)))
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(min(done, total))
            self.current_file_lbl.setText(f"進行中：{p.get('current_file', '')}")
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
        self.immich_meta_sync_btn.setEnabled(True)
        if self._last_preview and self._last_preview.get("files_total", 0) > 0:
            self.copy_btn.setEnabled(True)
        if self._last_immich_preview and self._last_immich_preview.get("files_total", 0) > 0:
            self.immich_copy_btn.setEnabled(True)
        if isinstance(result, dict) and result.get("mode") == "metadata_only":
            if error:
                first_err = str(error).splitlines()[0]
                self.current_file_lbl.setText(f"純 Metadata 同步錯誤：{first_err}")
                self.immich_conn_lbl.setText(f"純 Metadata 同步錯誤：{first_err}")
                self.immich_next_row.setVisible(False)
            elif result.get("status") in ("cancelled", "paused"):
                msg = (
                    f"⏸ Immich 純 Metadata 同步已中止（已索引 {result.get('files_processed', 0)} 筆，"
                    f"下載照片 0 B；再次點擊同步將自動冪等補齊剩餘項目）"
                )
                self.current_file_lbl.setText(msg)
                self.immich_conn_lbl.setText(msg)
                self.immich_next_row.setVisible(False)
            else:
                msg = (
                    f"✓ Immich 純 Metadata 同步完成（下載照片 0 B）："
                    f"共索引 {result.get('files_processed', 0)} 筆"
                    f"（相片 {result.get('photos_indexed', 0)} / 影片 {result.get('videos_indexed', 0)} / "
                    f"收藏 {result.get('favorites_tagged', 0)} / 相簿標籤 {result.get('album_tags_applied', 0)}）"
                )
                self.current_file_lbl.setText(msg)
                self.immich_conn_lbl.setText(msg)
                self.immich_next_row.setVisible(True)
                self.ctx.notify(
                    f"Immich 純 Metadata 同步完成：{result.get('files_processed', 0)} 筆（0 B 下載）",
                    "success",
                )
            return
        if job_type == "scan" and error:
            first_err = str(error).splitlines()[0]
            self.current_file_lbl.setText(f"同步 / 掃描錯誤：{first_err}")
            if self.source_tabs.currentIndex() == 1:
                self.immich_conn_lbl.setText(f"純 Metadata 同步錯誤：{first_err}")
            return
        if job_type != "import_staging":
            return
        if error:
            self.current_file_lbl.setText(f"匯入錯誤：{str(error).splitlines()[0]}")
        elif isinstance(result, dict):
            self.current_file_lbl.setText(
                f"批次 #{result.get('id')} 結束：{result.get('status')}（已複製 {result.get('files_copied', 0)} 檔）"
            )
        self.refresh_batches()

    def apply_params(self, params: dict[str, Any]) -> None:
        self.refresh()
        if params.get("tab") == "immich":
            self.source_tabs.setCurrentIndex(1)
        elif params.get("tab") == "local":
            self.source_tabs.setCurrentIndex(0)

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
                if c == 2:
                    st_str = str(b["status"])
                    lvl = "ok" if st_str == "completed" else ("warning" if "paused" in st_str or "collision" in st_str else ("error" if "error" in st_str or "fail" in st_str else "muted"))
                    tint_status_item(item, lvl)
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
        is_immich = bool(b and str(b.get("source_root", "")).startswith("immich://"))
        can_resume = (
            has
            and status in ("paused", "cancelled", "previewed", "completed_with_errors")
            and not self.ctx.worker.is_busy()
        )
        can_cleanup = has and status in ("paused", "cancelled", "failed") and not self.ctx.worker.is_busy()
        self.resume_batch_btn.setEnabled(can_resume)
        self.sync_immich_labels_btn.setEnabled(has and is_immich and status != "cleaned_up")
        self.cleanup_batch_btn.setEnabled(can_cleanup)
        self.manifest_btn.setEnabled(has)
        self.open_dest_btn.setEnabled(has)
        self.add_source_btn.setEnabled(has and status != "cleaned_up")

    def resume_selected_batch(self) -> None:
        b = self._selected_batch()
        if b is None:
            return
        self.launch_staging_batch(int(b["id"]), str(b["label"]))

    def sync_selected_immich_labels(self) -> dict[str, Any] | None:
        b = self._selected_batch()
        if b is None:
            return None
        try:
            res = apply_immich_labels_for_batch(self.ctx.paths.db_path, int(b["id"]))
        except Exception as exc:
            self.immich_conn_lbl.setText(f"標籤同步失敗：{exc}")
            return None
        self.immich_conn_lbl.setText(
            f"Immich 標籤同步完成：配對 {res['matched_assets']} 筆資產 ｜ "
            f"收藏 {res['favorites_tagged']} ｜ 相簿標籤 {res['album_tags_applied']}（尚未掃描：{res['unmatched_assets']}）"
        )
        self.ctx.worker.data_changed.emit("labels")
        return res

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
                "您的原始匯出資料夾、Immich 伺服器與既有的衝突檔案絕不會被修改或刪除。確定要繼續嗎？",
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
