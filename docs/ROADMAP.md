# Photography Wrapped 2026 — Development Roadmap

- **文件版本**：2.0（v1.1 GUI Core 規格重校，日期：2026-12-09）
- **對齊規格**：`Photography_Wrapped_2026_Master_Plan.md`（**v1.1 GUI Core**，§0、§3、§4、§9.2、§14、§17.5、§18、§19、§22）
- **核心準則**：桌面 PySide6 GUI 為產品唯一核心控制平面；CLI 僅為輔助入口，Interactive Web Wrapped 僅為四項輸出之一，皆不得替代桌面 GUI。
- **詳細 GUI 設計與 Sprint 拆解**：請見 `docs/GUI_ARCHITECTURE_PLAN.md`。

---

## 總體狀態摘要（v1.1 GUI Core 完工狀態）

- **Domain / Storage / CLI / Outputs 引擎基線**：已完成 Schema v4、安全測試、掃描／關聯／分析／四項輸出核心。
- **Desktop GUI Core 主線（Sprint 1–4 + v1.1 規格對齊強化 + 全來源零複製純 Metadata/EXIF 與 Immich 唯讀 API + 全程式資安與健壯性強化）**：**全部完成並通過自動化驗收（96 passed + macOS `.app` 建置與啟動 smoke test 通過）** — 涵蓋 Schema v4、獨立 `spawn` Worker Process（Pause/Resume/Cancel/Checkpoints、非阻塞跨頁驗證）、PySide6 九大核心畫面、**全來源零複製純 Metadata/EXIF 模式（Immich 純 JSON 同步下載照片 0 B + 本機／外接／匯出資料夾免複製直接唯讀掃描，支援 Tailscale、自簽 HTTPS、自訂 CA、Cloudflare Proxy 重試與 Access Token、愛心收藏與相簿標籤同步）**、**13 項資安／隱私／唯讀邊界與邏輯強化（本機 HTTP Server XSS/CSRF/DNS Rebinding/快取越界防護、Immich 跨源導向憑證防洩漏與 ±14h 時區查詢窗、FFmpeg/FFprobe `protocol_whitelist`、全輸出器 `mkdir` 前唯讀隔離檢查、symlink 預解引用守衛、CSV 公式中和、時間戳備份清理排序、人工時間覆寫保留、精選欄位清空與 LIKE 跳脫）**與 Apple Silicon 雙擊 `.app` 封裝；僅剩使用者本機真實素材實測待執行。

---

## GUI Core 增量執行主線（Sprint 1 → Sprint 4）

### Sprint 1 — GUI 環境、Schema v4、Application Services 與 Background Workers
- [x] `.venv` 啟用 PySide6 6.11.1 + PyInstaller 6.19.0（同步 `pyproject.toml` `[gui]` / `[packaging]` 與 `photo-wrapped-gui`）
- [x] Migration `0004_gui_core_tables.sql`：`import_batches`、`import_manifest_entries`、`scan_checkpoints`、`job_events`、`duplicate_reviews`、`analytics_snapshots`、`scan_runs.control_state` 與 `export_runs` checksum／privacy 欄位
- [x] 共用 Application Service 層（`sources_service`, `staging_service`, `duplicates_service`, `snapshot_service`, `dashboard_service`, `library_service`）
- [x] 受控背景 Worker 進程層（`src/photography_wrapped/workers/`：獨立 `spawn` SQLite 連線 + 即時事件流 + Pause/Resume/Cancel）
- [x] Schema v1 → v4 遷移測試 + Pause/Resume/Cancel 與 Staging Resume 安全測試通過

### Sprint 2 — 第一輪核心桌面 GUI（滿足 §0 第一輪 GUI 完成門檻）
- [x] PySide6 App Shell（`main_window.py`、`navigation.py`、全域 Job Status Bar、深淺色主題、`photo-wrapped-gui` 入口）
- [x] Dashboard 頁面（空 DB 引導零假數字、KPI、來源健康度、進行中／暫停任務控制、四項輸出最近紀錄）
- [x] Sources GUI（新增／編輯／停用保留 DB 紀錄／唯讀 Validate、卷宗與 offline 狀態、唯讀標示、權限重選）
- [x] Import Staging GUI（唯讀 Preview、碰撞明細、Copy to Staging、即時進度／速度／ETA、Pause／Cancel／Resume、安全清除 App 未完成批次二次確認、manifest 檢視、加入 Sources）
- [x] Scanner GUI（來源勾選、即時指標、Pause／Resume／Cancel、可篩選錯誤面板與 Retry Failed Items）
- [x] GUI 自動化測試（`tests/gui/test_sprint2_core_workflows.py`，`QT_QPA_PLATFORM=offscreen`）全數通過

### Sprint 3 — Library、Inspector、Duplicates、Insights 與 2026 Picks GUI
- [x] Library GUI（縮圖格狀／清單雙模式、全部 §14.5 篩選與排序、背景縮圖快取載入）
- [x] Inspector 面板（完整 metadata、分類理由、手動覆寫、全部 locations 僅限 Finder／Copy Path、關聯確認／拒絕、標籤、加入 Picks）
- [x] Duplicates GUI（SHA-256 群組、人工檢視標記、Reveal in Finder／Copy Path、**自動化斷言無任何刪除按鈕**）
- [x] Insights GUI（由 `analytics_snapshots` 渲染統計並支援點擊 drill down 至對應篩選的 Library）
- [x] 2026 Picks GUI（建立／排序／標題／說明／日期／地點隱藏／PDF 與影片納入／封面，驗證 App 重啟後完整保留）
- [x] GUI 自動化測試（`tests/gui/test_sprint3_library_duplicates_insights.py`）全數通過

### Sprint 4 — Output Center、Settings、macOS `.app` 封裝與最終驗收
- [x] Output Center GUI（四項輸出設定、開始前隱私與缺漏預覽、背景進度／取消／錯誤、檔案 checksum、開啟位置與 `export_runs` 歷史）
- [x] Settings GUI（路徑設定持久化、Doctor 診斷、隱私預設、Backup／Restore 介面、深淺色主題）
- [x] GUI 可用性與無障礙測試（深／淺色、鍵盤導覽快捷鍵、長檔名截斷、全域禁用來源寫入動作斷言）
- [x] macOS Apple Silicon 雙擊 `.app` bundle 封裝（`packaging/PhotographyWrapped.spec` + `scripts/build_macos_app.sh`）與乾淨啟動 smoke test 通過（`dist/Photography Wrapped 2026.app`）
- [ ] **[待使用者本機以真實素材執行]** 真實 X-M5 RAF/JPEG/MOV、iPhone 匯出與 Google Takeout 實測

---

## 各 Phase 引擎層完成紀錄（保留歷史進度供對照）

---

## Phase 0 — Repository Audit 與安全基線

**目標**：建立安全邊界、文件基線與不可妥協的唯讀／資料庫安全測試。

- [x] Audit repository、程式、測試、環境工具與 Git 狀態
- [x] 建立 `docs/IMPLEMENTATION_AUDIT.md`
- [x] 建立 `docs/ROADMAP.md`
- [x] 建立 `docs/DATA_DICTIONARY.md`
- [x] 建立 `.gitignore` 與安全範例設定（`config/sources.example.json`、`config/app.example.toml`）
- [x] 建立 SQLite 安全連線（`foreign_keys=ON`、`busy_timeout`、`WAL`、`synchronous=FULL`）、版本化 migration 與 `sqlite3.Connection.backup()` 備份機制
- [x] 檢查並實作唯讀掃描、不跟隨 symlink、hidden／internal 檔排除、manifest 排除
- [x] 實作 `source_unavailable` 保護與「僅完整成功掃描後更新 `is_available`」規則
- [x] 實作 copy-only Staging Importer 與 collision 保護（不覆蓋既有檔案）
- [x] 補齊並通過全部 Safety Tests（`tests/safety/`：9 passed）

**完成條件**：**已達成** — 所有安全風險已列管，原始素材唯讀、symlink 越界、未掛載磁碟保護、dry-run 無副作用、import collision 保護測試全數通過。

---

## Phase 1 — Scanner MVP 穩定化與統計基礎

**目標**：完成可重複執行、可恢復、可驗證的本機素材索引核心與統計匯出。

- [x] Source Registry 與 `sources list` / `sources validate`
- [x] File discovery 與副檔名／magic signature 類型偵測
- [x] Chunk streaming SHA-256 與精確去重（同內容共 `media_assets`，多路徑獨立 `file_locations`）
- [x] 增量掃描（`size_bytes` + `mtime_ns` 快速路徑）與 `--verify-hashes` 強制驗證
- [x] 檔案內容變更時舊孤兒 asset 安全清理（僅清理已無任何 `file_locations` 參照且非人工鎖定的資產）
- [x] ExifTool JSON 整合（唯讀參數、timeout、UTF-8 檔名支援，本機 ExifTool 13.55 驗證通過）
- [x] FFprobe JSON 整合（唯讀參數、timeout、未安裝時優雅降級為 `tool_missing`，本機 FFprobe 9.1 驗證通過）
- [x] Metadata 錯誤分類（`tool_missing`, `corrupt_file`, `permission_denied`, `timeout`, `metadata_empty`, `parse_error`, `unsupported_format`, `source_unavailable`）與 `--retry-errors` 重試流程
- [x] 時間戳正規化基礎（分開保存 `raw` / `local` / `utc` / `source` / `timezone_status`，無時區不推定 UTC）
- [x] 保守分類器（分離 `media_type` / `file_format` / `asset_role` / `edit_status`，保留 `jpeg_unclassified`，絕不覆蓋人工修正）
- [x] 統一 Analytics 查詢層（雙口徑 `unique_assets` / `physical_files`、原始／成品／未分類、metadata 覆蓋率、JSON snapshot）
- [x] CSV／JSON／summary 匯出（預設排除 GPS 與相機序號）
- [x] CLI 命令完成：`init`、`doctor`、`sources`、`import-folder`、`scan`、`status`、`stats`、`export`、`backup`、`validate-media`
- [x] 完整單元、整合、遷移與安全測試通過（50 passed）
- [x] 建立真實媒體唯讀驗證指南（`docs/REAL_MEDIA_VALIDATION.md`）
- [ ] **[待使用者本機執行]** 使用真實 Fujifilm X-M5 RAF/JPEG 與真實 MOV 驗證 metadata 擷取

**完成條件**：ExifTool 13.55 與 FFprobe 9.1 皆已就緒且合成素材核心與安全測試全數通過；僅待以真實 X-M5 RAF/JPEG/MOV 執行 `photo-wrapped validate-media` 完成最終真實素材勾選。

---

## Phase 2 — 匯入與 Metadata 正規化強化

- [x] Google Takeout JSON sidecar 配對引擎（支援 `.json`、`.supplemental-metadata.json` 含截斷變體、編號重複檔 `(1)`、`title` 前綴驗證與歧義拒絕，保留信心度與配對依據）
- [x] iPhone 匯出檔（HEIC／MOV／Live Photo `ContentIdentifier` 配對、QuickTime `com.apple.quicktime.creationdate` 時區偏移與 `ISO6709` GPS）metadata 映射
- [x] `import_runs` 資料表與 `imports list` 匯入歷史查詢（Migration `0002`）
- [x] `metadata_provenance` 資料表與 `review provenance` 可查證時間／GPS 來源追蹤（整合 Takeout JSON `photoTakenTime` 並嚴守 EXIF 優先權）
- [x] `user_overrides` + `user_override_audit` 資料表與 `review override` CLI（分類、拍攝時間、單筆 `hide_gps` 覆蓋，優先權高於自動推斷）
- [x] GPS 粗粒度轉換工具（`coarsen_gps` 離線網格模糊化；reverse geocoding 預設關閉）

**完成條件**：**已達成** — 匯入完全可追溯、不覆蓋，metadata 來源具 provenance 可查證，Migration v1 → v2 自動備份與升級測試通過。

---

## Phase 3 — 保守分類與素材關聯

- [x] 建立 `asset_relations` 資料表（`raw_to_jpeg`, `original_to_export`, `video_to_thumbnail`, `sidecar_for`, `live_photo_pair`, `near_duplicate`, `user_grouped`）
- [x] RAW + 同名 JPEG 候選配對（含 EXIF 時間衝突保護，不混為精確重複，保留 `jpeg_unclassified` 保守政策）
- [x] Sidecar（XMP／Google Takeout JSON）關聯建立（XMP 優先關聯同名 RAW）
- [x] 原始檔與編輯輸出成品關聯候選（Apple `IMG_E1234` 編輯配對與編輯軟體輸出 stem 配對）
- [x] Apple Live Photo 配對（`ContentIdentifier` 高信心配對與同名短影片備援）
- [x] 人工覆核與修正介面（`relations build/list/confirm/reject/link`、`review override`、`user_override_audit` 稽核紀錄）
- [ ] *(可選進階)* 近似重複（pHash／dHash）候選清單（嚴禁自動合併；預留 `near_duplicate` 關聯類型待後續依需求啟用）

**完成條件**：**核心已達成**（57 passed）— 未知素材不誤分類，人工分類與人工確認／拒絕的關聯皆不被後續掃描或重跑覆蓋。

---

## Phase 4 — Analytics Engine

- [x] 年度總覽（Overview）完整指標與版本化 snapshot（含決定性 `content_sha256`、`analytics` / `export --format analytics`）
- [x] 時間軸分析（每月／每週／每日、星期分布、僅限本地時區之時段分布、活躍日、明確定義之最長連續拍攝日、檔案系統 mtime 分開另列）
- [x] 設備與曝光參數統計（機身、合併同型號鏡頭、焦距、光圈、快門、ISO、閃光燈、RAW/JPEG 比例、影片編碼／解析度與各欄位覆蓋率）
- [x] 地點聚集與粗粒度區域統計（GPS 隱私預設開啟、遵守 `user_overrides.hide_gps`、關閉 reverse geocoding）
- [x] 資料品質報告與 Selected Works 統計（未分類、metadata 缺失、錯誤統計、重複副本統計與方法論口徑）

**完成條件**：**已達成** — 所有統計皆源自 SQLite analytics layer，統計口徑與缺漏率完全透明。

---

## Phase 5 — 素材瀏覽器與精選管理

- [x] 縮圖／proxy 產生至 app cache（嚴禁寫入來源目錄，強制隔離驗證）與 `thumbnails` 索引表
- [x] 本機素材瀏覽器 UI（`photo-wrapped serve`，強制僅綁定 `127.0.0.1`／`localhost`，拒絕 `0.0.0.0`）
- [x] 多維度篩選與排序（`browser_api.query_assets`）
- [x] `user_labels`、`asset_labels`、`collections`、`collection_items` 管理與 CLI／HTTP API
- [x] 人工分類修正與 RAW/JPEG 關聯覆核 API
- [x] 年度精選照片集排序、封面、說明與 copy-only 原始／縮放副本匯出（`collections export`）

**完成條件**：**已達成** — 可於本機安全瀏覽素材、修正分類並管理與匯出年度精選清單。

---

## Phase 6 — Interactive Web Wrapped

- [x] 本機互動式年度網頁（Cover、Overview、Timeline、Gear、Places、Selected Works、Data Quality）
- [x] 月份互動 drill-down、切換 `unique_assets` / `physical_files`
- [x] GPS 隱私控制與統計口徑說明
- [x] 本機靜態封裝匯出（`photo-wrapped web-build`，預設不自動部署公開，寫入 `export_runs`）

**完成條件**：**已達成** — 所有頁面共用同一份 Phase 4 analytics snapshot，前端不直接掃描磁碟。

---

## Phase 7 — PDF 年度報告

- [x] 9 大章節繁體中文 A4 報告模板與 macOS 繁體中文字型（`PingFang TC` / `STHeiti`）
- [x] 內嵌 SVG 圖表與精選照片排版（A4、`photo-wrapped pdf-build`）
- [x] 隱私匯出選項（排除精確 GPS 與相機序號、遵守 `hide_location` 與 `hide_gps`）
- [x] `export_runs` 追蹤與 PDF 完整性驗證測試（`%PDF-`／`%%EOF`）

**完成條件**：**已達成** — 繁體中文、圖片與圖表正常輸出並通過完整性測試。

---

## Phase 8 — 年度回顧影片

- [x] 精選清單轉時間軸設定（16:9 / 9:16 / 1:1、1080p、24/25/30 fps，`photo-wrapped video-build`）
- [x] 低解析度 `--preview` 預覽與 FFmpeg `zoompan`／`concat` 管線
- [x] 繁體中文片頭字卡、年度統計字卡、月份章節、淡入淡出與 Ken Burns 動態效果
- [x] 合法授權／使用者自備音軌支援（`--audio`，唯讀輸入）
- [x] Render manifest、render log、FFprobe 驗證與 `export_runs` 紀錄

**完成條件**：**已達成** — 可由精選清單輸出可重現並通過 FFprobe 驗證之年度影片。

---

## Phase 9 — Packaging、Backup、Release

- [x] 單一指令安裝與環境初始化流程（`scripts/setup_macos.sh`）
- [x] 完整備份／完整性還原 CLI（`photo-wrapped backup` / `photo-wrapped restore`）與升級復原指南（`docs/UPGRADE_AND_RECOVERY.md`）
- [x] 完整環境診斷工具（`photo-wrapped doctor`）與 Release checklist（`docs/RELEASE_CHECKLIST.md`）
- [x] 自動化端對端測試全部通過（`63 passed`，涵蓋四種年度成果共用同一 `analytics_sha256` 與備份還原 roundtrip）
- [ ] **[待使用者本機以真實素材執行]** 真實 X-M5 RAF/JPEG/MOV、iPhone 匯出與 Google Takeout 實測驗收（見 `docs/RELEASE_CHECKLIST.md`）
