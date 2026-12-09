# Photography Wrapped 2026 — Repository Implementation Audit

- **Audit 日期**：2026-12-09
- **Workspace 路徑**：`/Users/xuan/Code/PW2026`
- **依據規格**：`Photography_Wrapped_2026_Master_Plan.md`（v1.0，2026-12-09）
- **Audit 狀態**：Phase 0 初始基線檢查與 Phase 0／Phase 1 核心實作後複核完成

---

## 1. Repository 實際現況盤點

### 1.1 檔案與目錄結構

執行 `ls -la` 與目錄掃描後，目前 workspace 內**僅包含 1 個檔案**：

- `Photography_Wrapped_2026_Master_Plan.md`（37,298 bytes）

目前**不存在**以下項目：

- 程式碼套件（`src/` 或任何 `.py` 檔案）
- 測試套件（`tests/`）
- 設定範例檔（`config/sources.example.json`、`config/app.example.toml`）
- 資料庫與 schema／migration 檔案（`database/schema.sql`、`database/migrations/`、`*.db`）
- 套件與依賴設定（`pyproject.toml`、`requirements.txt`）
- 說明文件（`README.md`、`docs/*`）
- `.gitignore`

### 1.2 Git 狀態

- 執行 `git status -sb` 回傳：`fatal: not a git repository (or any of the parent directories): .git`。
- 目前尚未建立 Git repository，也尚未設定 `.gitignore` 防護規則。

### 1.3 與主規格第 21 節「現有 Scanner MVP 交接資訊」的差異

`Photography_Wrapped_2026_Master_Plan.md` 第 21 節曾提及先前環境存在 Python + SQLite Scanner MVP 與 `pytest`（`5 passed`），並明確要求必須重新檢查實際 repository、不可僅依賴交接描述。

**實測結論**：

- 目前 `/Users/xuan/Code/PW2026` 為乾淨起始目錄（greenfield），沒有既有程式碼可沿用或需避免覆寫。
- 因此本專案將在不影響任何外部原始照片／影片的前提下，直接依照主規格從 Phase 0 與 Phase 1 建立可驗證、可測試、具備安全基線的實作。

---

## 2. 本機開發與執行環境檢查

| 檢查項目 | 實測結果 | 與規格相容性 | 備註 |
|---|---|---|---|
| 作業系統 | macOS 27.2.1（Build 26B131） | 符合 | 預設目標平台為 macOS |
| `/usr/bin/python3` | Python 3.9.6（sqlite3 3.54.0） | **不符合**（低於 3.11+） | 不可作為專案執行環境 |
| `/usr/local/bin/python3` | Python 3.14.6（sqlite3 3.50.4） | **符合**（3.11+） | 支援 `venv`、`tomllib`、`sqlite3`、`pip 26.1.2` |
| `exiftool` | `/opt/homebrew/bin/exiftool`（v13.55） | **符合**（但須注意 `PATH`） | 非登入 shell 預設 `PATH` 未包含 `/opt/homebrew/bin`，工具探索須同時支援 `PATH` 與常見 Homebrew 路徑 |
| `ffprobe` / `ffmpeg` | **未安裝**（`PATH`、`/opt/homebrew/bin`、`/usr/local/bin` 皆無） | **缺口** | 須依規格第 10.4 節優雅降級為 `tool_missing`（`retryable=1`），並由 `doctor` 提示安裝 `brew install ffmpeg` |
| `pytest` | 尚未於系統或專案 `.venv` 安裝 | 待安裝 | 將於專案 `.venv`（Python 3.14.6）安裝 |
| `git` | `/usr/bin/git`（2.54.0） | 符合 | workspace 尚未執行 `git init` |

---

## 3. 安全風險與防護缺口清單（基線）

依據主規格第 0、5、6、8、9、10、15、17 節，目前存在以下風險與必須優先補齊的基線：

| 風險編號 | 風險類別 | 現況描述 | 目標控制措施（Phase 0 / Phase 1） |
|---|---|---|---|
| SEC-01 | 機敏與私人資料誤提交 Git | 尚無 `.gitignore` | 建立完整 `.gitignore`，排除 `config/sources.json`、`*.db`、`*.sqlite*`、`outputs/`、`.venv/`、logs、cache、縮圖與暫存檔 |
| SEC-02 | 原始素材遭修改或污染 | 尚未建立唯讀掃描與安全測試 | Scanner 僅以唯讀方式開啟來源檔；禁止寫入來源目錄；建立 Safety Tests 驗證掃描前後來源檔案 hash、mtime、檔案清冊完全不變 |
| SEC-03 | Symlink 越界掃描或迴圈 | 尚未實作目錄走訪控制 | `follow_symlinks=False` 預設強制啟用；先檢查 `is_symlink()` 直接略過，並驗證 resolved path 位於來源根目錄內 |
| SEC-04 | 外接硬碟未掛載誤清資料 | 尚未實作 `source_unavailable` 處理 | 來源目錄不存在或不可讀時，記錄 `source_unavailable` 並完整保留既有 `file_locations` 與 `media_assets` |
| SEC-05 | 掃描失敗誤標檔案失蹤 | 尚未實作 `is_available` 原子收斂邏輯 | 僅在單一來源 100% 完整且無目錄遍歷中斷時，才將未見到的 `file_locations` 標記為 `is_available=0` |
| SEC-06 | `--dry-run` 副作用 | 尚未實作 dry-run 模式 | `--dry-run` 嚴禁修改 DB 或檔案系統，並由 Safety Test 驗證 DB 檔案未建立／未變更 |
| SEC-07 | 匯入碰撞覆蓋既有檔案 | 尚未建立 staging importer | 預設 copy-only（禁止 move）；同路徑同 hash 跳過記錄；同名不同 hash 報 collision error 且不覆蓋；產出 manifest 且 Scanner 自動排除 manifest |
| SEC-08 | SQLite 並發／毀損／無版本管理 | 尚未建立 DB layer 與 migration 機制 | 強制啟用 `PRAGMA foreign_keys=ON`、`busy_timeout`、`WAL`、`synchronous=FULL`；版本化 `schema_migrations`；migration 前自動以 SQLite `backup()` API 備份；提供 `PRAGMA integrity_check` |
| SEC-09 | JPEG／未知檔過度推論分類 | 尚未實作保守分類器 | JPEG 預設維持 `jpeg_unclassified` + `edit_status=unknown`；不以檔名猜測原始／成品；保留 `classification_method='user'` 不被後續掃描覆蓋 |
| SEC-10 | 私人 metadata 外洩 | 尚未建立匯出與 log 過濾 | 預設匯出排除 GPS 與相機序號（`SerialNumber`）；log 預設不輸出完整私人路徑、GPS 與序號 |
| SEC-11 | 檔名特殊字元注入外部工具參數 | 尚未實作 ExifTool／FFprobe wrapper | 嚴禁 shell interpolation（一律使用 argv list）；ExifTool 加上 `--` 分隔符且僅使用唯讀參數；檔案路徑傳遞前正規化為絕對路徑；設定 subprocess timeout |

---

## 4. 功能缺口分析（對照 Phase 0 與 Phase 1 規格）

| 模組 | 規格章節 | 現況 | Phase 0 / 1 目標實作 |
|---|---|---|---|
| Source Registry 與設定驗證 | §5.1, §11 | 未實作 | `config.py` + `config/sources.example.json` + `config/app.example.toml` + `sources list/validate` |
| SQLite Schema 與 Migration | §9.1, §9.3 | 未實作 | `database/schema.sql` + `database/migrations/0001_initial_schema.sql` + `db.py` + `migrations.py` + `backup.py` |
| Discovery 與 File Types | §6.1, §10.2 | 未實作 | `ingestion/discovery.py` + `scanner/file_types.py`（副檔名 + magic signature 檢查） |
| Streaming SHA-256 與精確去重 | §7.1, §10.3 | 未實作 | `scanner/hashing.py` + `scanner/scanner.py`（chunk streaming、重複內容共資產、檔案變更後孤兒資產清理） |
| ExifTool / FFprobe Metadata | §8, §10.4 | 未實作 | `scanner/exiftool.py` + `scanner/ffprobe.py` + `scanner/normalize.py` + `scanner/metadata.py`（含 `tool_missing` 重試） |
| 保守分類引擎 | §6.2 | 未實作 | `scanner/classify.py`（分離 `media_type` / `file_format` / `asset_role` / `edit_status`，保留 `jpeg_unclassified`） |
| Staging Copy Importer | §5.2–5.4 | 未實作 | `ingestion/importer.py`（copy-only、hash 去重、collision 保護、manifest、SHA-256 驗證） |
| Analytics 統計基礎層 | §12, §19 Task 6 | 未實作 | `analytics/summary.py`（雙口徑 `unique_assets` / `physical_files`、分類統計、metadata 覆蓋率） |
| CSV / JSON / Summary 匯出 | §11, §17.4 | 未實作 | `exports/csv_export.py` + `exports/json_export.py`（預設排除 GPS 與序號） |
| CLI 與健康檢查 | §11, §20 | 未實作 | `cli.py`（`init`, `doctor`, `sources`, `import-folder`, `scan`, `status`, `stats`, `export`, `backup`, `validate-media`） |
| Unit / Integration / Safety Tests | §17 | 未實作 | `tests/unit/`, `tests/integration/`, `tests/safety/`（合成 fixtures，涵蓋 Unicode／emoji／損壞檔／不可讀檔／symlink） |
| 真實媒體驗證（X-M5 RAF/JPEG/MOV） | §17.4 #6, §19 Task 5 | **未完成** | 提供 `docs/REAL_MEDIA_VALIDATION.md` 與唯讀 `validate-media` CLI；因 repo 不含真實照片，須待使用者於本機對真實檔驗證後才能標記完成，**不可用 fixture 冒充** |

---

## 5. Audit 結論與第一階段行動

1. 確認 workspace 乾淨無既有程式碼衝突，無外部素材遭觸碰。
2. 優先採用 `/usr/local/bin/python3`（Python 3.14.6）建立專案 `.venv`，並以 Python 標準函式庫為核心，避免不必要依賴。
3. 立即依序推進：
   - **Step A（Phase 0 安全基線）**：`.gitignore`、套件設定、SQLite schema/migration/backup、唯讀 discovery、copy-only staging importer、完整 Safety Tests。
   - **Step B（Phase 1 Scanner MVP 核心）**：streaming SHA-256、去重與檔案內容變更孤兒清理、ExifTool／FFprobe 整合與可重試錯誤機制、時間戳正規化、保守分類、Analytics 基礎層、CSV/JSON 匯出與 CLI。
   - **Step C（驗證與文件同步）**：執行完整 `pytest`（unit + integration + safety）、執行真實 ExifTool CLI 驗證、更新本文件與 `ROADMAP.md`／`README.md`，並清楚標示尚未完成的項目（例如 `ffprobe` 未安裝與真實 X-M5 RAF/MOV 素材驗證）。

---

## 6. Phase 0 / Phase 1 實作後複核結果（2026-12-09）

### 6.1 已關閉之安全風險與控制驗證

| 風險編號 | 狀態 | 對應實作與驗證測試 |
|---|---|---|
| SEC-01 | **已關閉** | `.gitignore` 排除 `config/sources.json`、`config/app.toml`、`*.db`、`outputs/*`、`.venv/` 與 RAW／影片檔；`test_shipped_example_configs_and_gitignore_are_safe` 通過 |
| SEC-02 | **已關閉** | 唯讀掃描與唯讀 ExifTool／FFprobe 參數；`test_scan_is_strictly_readonly_hashes_mtimes_and_file_tree_unchanged`、`test_scan_succeeds_on_os_enforced_readonly_source_directory` 通過 |
| SEC-03 | **已關閉** | `config.py` 強制 `follow_symlinks=False`；`discovery.py` 先檢查 `is_symlink()` 並驗證 resolved containment；`test_symlinks_never_escape_source_root_or_loop` 通過 |
| SEC-04 | **已關閉** | `scanner.py` 於來源不可用時寫入 `source_unavailable` 並不觸碰既有 `file_locations`／`media_assets`；`test_unmounted_source_unavailable_preserves_existing_db_records` 通過 |
| SEC-05 | **已關閉** | 僅在 `not discovery_state.incomplete` 且無致命例外時才更新 `is_available=0`；`test_incomplete_directory_discovery_does_not_mark_existing_files_missing`、`test_failed_scan_never_marks_source_files_missing` 通過 |
| SEC-06 | **已關閉** | `--dry-run` 不開啟寫入連線、不建立 DB；`test_dry_run_makes_zero_db_or_filesystem_changes` 通過 |
| SEC-07 | **已關閉** | `importer.py` 僅複製不搬移，支援 SHA-256 驗證、重複跳過、collision 禁止覆蓋與 manifest（Scanner 自動排除）；`test_import_folder_copy_only_collision_protection_and_manifest_excluded_by_scanner` 通過 |
| SEC-08 | **已關閉** | `db.py`、`migrations.py`、`backup.py` 實作 `PRAGMA foreign_keys=ON`、`busy_timeout=30000`、`WAL`、`synchronous=FULL`、版本化交易 migration、migration 前線上備份與 `PRAGMA integrity_check`；`tests/unit/test_migrations_and_backup.py` 全數通過 |
| SEC-09 | **已關閉** | `classify.py` 保留 `jpeg_unclassified` 與 `classification_method='user'` 保護；`test_conservative_classification_policy`、`test_user_manual_classification_never_overwritten_by_rescan` 通過 |
| SEC-10 | **已關閉** | 預設匯出排除 GPS、`SerialNumber`、原始 `metadata_json` 與本機絕對路徑；log 預設遮罩私人路徑；`test_analytics_summary_and_privacy_safe_exports`、`test_sanitize_path_for_log_redacts_private_parents` 通過 |
| SEC-11 | **已關閉** | 外部工具全採 argv list、`--` 分隔與 timeout 保護；`test_exiftool_wrapper_handles_missing_timeout_corrupt_and_bad_json`、`test_ffprobe_wrapper_handles_missing_timeout_corrupt_and_valid` 通過 |

### 6.2 測試執行結果

- 指令：`.venv/bin/pytest -vv`（Python 3.14.6、pytest 8.3.5、ExifTool 13.55、FFprobe/FFmpeg 9.1、`sips`、Headless Chrome，Schema v3）
- 結果：**`63 passed`（0 failed, 0 skipped）**，包含：
  - Safety tests：9 passed（唯讀來源保護、OS `chmod` 唯讀、symlink 隔離、未掛載磁碟保護、不完整遍歷／失敗掃描不誤標 missing、`--dry-run`、staging collision 保護）
  - Unit tests：34 passed（含 Schema v1 → v2 → v3 增量遷移與自動備份、回滾測試、Takeout 命名變體與歧義拒絕、iPhone QuickTime metadata、ExifTool／FFprobe 錯誤處理）
  - Integration tests：20 passed（完整掃描矩陣、Phase 2–3 關聯與人工覆寫、Phase 4 年度分析引擎、Phase 5 縮圖快取隔離／精選集 copy-only 匯出／`127.0.0.1` 本機伺服器與拒絕 `0.0.0.0`、Phase 6 離線互動網頁、Phase 7 繁體中文 A4 PDF 完整性驗證、Phase 8 FFmpeg 影片渲染與 FFprobe 驗證、Phase 9 備份還原 roundtrip）

### 6.3 尚待處理的已知限制與未完成項

1. **真實個人素材實測（Release 前最後關卡）**：真實 Fujifilm X-M5 RAF／JPEG／MOV、真實 iPhone 匯出與真實 Google Takeout 解壓目錄尚未由使用者於本機實測，依規格 §17.4 #6 不得以合成測試冒充，詳見 `docs/REAL_MEDIA_VALIDATION.md` 與 `docs/RELEASE_CHECKLIST.md`。
2. **Git repository 尚未初始化**：workspace 尚未執行 `git init`，已備妥 `.gitignore` 防止私人設定、DB 與媒體檔誤提交。
3. **可選進階項**：近似重複（pHash／dHash）候選清單保留於 `asset_relations.relation_type = 'near_duplicate'`，待需要時再以可選模組啟用。

---

## 7. v1.1 GUI Core 規格修訂稽核與缺口分析（2026-12-09）

主規格已更新為 **`Photography_Wrapped_2026_Master_Plan.md` v1.1 GUI Core（桌面 GUI 核心版）**。對照新規格重新盤點現有專案如下：

### 7.1 本機 GUI 技術環境實測

| 工具／套件 | 實測結果 | 相容性 | 備註 |
|---|---|---|---|
| `/usr/local/bin/python3` | Python 3.14.6 | 符合（3.11+） | 全域 site-packages 已預裝 `PySide6 6.11.1` 與 `PyInstaller 6.19.0` |
| `PySide6`（offscreen Qt） | `6.11.1`（`QT_QPA_PLATFORM=offscreen` 實測通過） | **就緒** | 可執行自動化無頭 GUI 測試 |
| `PyInstaller` | `6.19.0` | **就緒** | 可建置 Apple Silicon macOS `.app` bundle |
| `.venv` | 目前未啟用 `include-system-site-packages` | **待調整** | 啟用後即可零下載直接共用本機 PySide6 與 PyInstaller |

### 7.2 現有實作對照 v1.1 GUI Core 的缺口盤點

- **已具備且可直接復用（不可重寫）**：完整唯讀 Scanner、SQLite Schema v3 遷移與線上備份還原、Google Takeout／iPhone 正規化與關聯引擎、Phase 4 Analytics Engine、App-cache 縮圖產生器、四項成果核心引擎（Web Wrapped、A4 PDF、FFmpeg Video、Copy-only Collection）與 `63 passed` 測試基線。
- **v1.1 新增之必要缺口（詳見 `docs/GUI_ARCHITECTURE_PLAN.md`）**：
  1. **桌面 GUI 尚未實作**：缺少 `src/photography_wrapped/gui/`（9 個核心畫面：Dashboard、Sources、Import Staging、Scanner、Library & Inspector、Duplicates、Insights & Picks、Output Center、Settings）與全域狀態列。
  2. **Schema v4 尚未建立**：缺少 §9.2 要求之 `import_batches`、`import_manifest_entries`、`scan_checkpoints`、`job_events`、`duplicate_reviews`、`analytics_snapshots` 及 `scan_runs` 的 `paused`/`cancelled` 狀態與 `export_runs.output_checksum_sha256`。
  3. **受控背景 Worker 與 Pause/Resume/Cancel 尚未實作**：缺少 `src/photography_wrapped/workers/`（獨立 worker process、檔案邊界 checkpoint、即時進度／bytes/ETA 事件流）與共用 GUI/CLI Sources CRUD service。
  4. **GUI 自動化測試尚未建立**：缺少 `tests/gui/` 驗證 §17.5 九大 GUI 驗收條件與禁用來源寫入斷言。
  5. **macOS 可雙擊 `.app` bundle 尚未封裝**：缺少 PyInstaller `.spec` 與建置／啟動驗證腳本。

### 7.3 v1.1 GUI Core 實作完成結案紀錄（Sprint 1–4 全部達標）

上述 5 項缺口已依序完成並通過完整自動化驗收：
1. **Schema v4 增量遷移**（`database/migrations/0004_gui_core_tables.sql`）：新增 6 張 GUI 核心表與 `scan_runs.control_state`、`export_runs.output_checksum_sha256` 等欄位，且完整保留既有資料與 v1→v4 升級備份測試。
2. **共用 Application Services 與受控背景 Workers**：完成 `src/photography_wrapped/services/` 與 `src/photography_wrapped/workers/`（`multiprocessing` `spawn` 隔離行程 + SQLite 獨立連線 + Pause/Resume/Cancel 安全檔案邊界斷點）。
3. **原生 PySide6 九大核心桌面畫面**：完成 `src/photography_wrapped/gui/`（Dashboard、Sources、Import Staging、Scanner、Library & Inspector、Duplicates、Insights & 2026 Picks、Output Center、Settings & Doctor）與全域狀態列、深淺色高對比主題、⌘1–⌘9 鍵盤導覽。
4. **全套自動化測試**：`QT_QPA_PLATFORM=offscreen .venv/bin/pytest -vv` 共 **78 passed**（涵蓋 unit、integration、safety 與 11 項完整 GUI 端對端流程、真實 `spawn` 非阻塞互動、快照與隱私選項稽核及全域安全斷言）。
5. **macOS 可雙擊 `.app` 封裝**：透過 `packaging/PhotographyWrapped.spec` 與 `scripts/build_macos_app.sh` 產出原生 Apple Silicon `dist/Photography Wrapped 2026.app`（102 MB）並通過離線 `--smoke-test` 驗證。



