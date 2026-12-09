# Photography Wrapped 2026 — Desktop GUI Core 架構與開發規劃（對照 v1.1 GUI Core）

- **文件版本**：1.0（對照 `Photography_Wrapped_2026_Master_Plan.md` v1.1 GUI Core）
- **建立日期**：2026-12-09
- **目標平台**：macOS（Apple Silicon，可雙擊啟動之原生桌面 App）
- **GUI 技術棧**：**PySide6 6.11.1**（已確認安裝於本機 `/usr/local/bin/python3`，支援 `QT_QPA_PLATFORM=offscreen` 自動化測試）+ **PyInstaller 6.19.0**（已安裝，用於 `.app` 封裝）

---

## 1. 核心定位與不變原則

1. **Desktop GUI 是唯一核心控制平面**：使用者無需開啟 Terminal 或瀏覽器，即可在 macOS App 內完成「來源設定 → Import Staging → Scanner 控制 → Library／Inspector → Duplicates 檢視 → Insights & Picks → 四項輸出 → 備份／還原」。
2. **CLI 與 GUI 共用同一 Application Service 層**：CLI 僅作為開發、測試與診斷輔助入口，GUI 不得透過呼叫 CLI 子行程拼湊功能，兩者不維護第二套業務邏輯。
3. **Interactive Web Wrapped 是四項輸出之一，不是產品 UI**：不可取代任何桌面 GUI 畫面。
4. **嚴格原始素材唯讀**：
   - 所有來源目錄僅提供「在 Finder 顯示（Reveal in Finder）」與「複製路徑（Copy Path）」。
   - 介面中**嚴禁**出現對原始素材的 Rename、Move、Delete 或一鍵刪除重複檔按鈕。
   - 任何清理／刪除動作僅限 App 自有 `staging`（未完成批次）、`cache` 或 `outputs`，且須顯示精確路徑與二次確認。
5. **非阻塞 Worker Process 與 SQLite 隔離**：
   - GUI Main Thread 絕不直接執行 SHA-256、ExifTool／FFprobe、縮圖產生、PDF 列印或 FFmpeg 渲染。
   - 長時間任務透過獨立受控 Worker Process（`multiprocessing` spawn context）執行，使用獨立 SQLite 連線（WAL 模式），並透過事件流與 `job_events`／`scan_checkpoints` 回報 GUI。

---

## 2. 系統分層與資料流架構

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                    macOS Desktop App (PySide6 6.11)                     │
│  Fixed Sidebar Navigation + Global Job Status Bar (Pause/Resume/Cancel) │
│  ├── 1. Dashboard            ├── 6. Duplicates (Review only, NO delete) │
│  ├── 2. Sources (Read-only)  ├── 7. Insights & 2026 Picks               │
│  ├── 3. Import Staging       ├── 8. Output Center (4 Outputs + History) │
│  ├── 4. Scanner              └── 9. Settings (Paths, Doctor, Backup)    │
│  └── 5. Library & Inspector                                             │
└───────────────────────────────┬─────────────────────────────────────────┘
                                │ Qt Signals / ViewModels (read-only queries)
                                ▼
┌─────────────────────────────────────────────────────────────────────────┐
│             Shared Application Services (GUI + CLI 共用)                 │
│  sources_service / staging_service / scan_service / library_service     │
│  duplicates_service / insights_service / picks_service / output_service │
└───────────────┬─────────────────────────────────────┬───────────────────┘
                │ Spawn / Control (Pause/Resume/Cancel)│ Read-only SQLite (?mode=ro)
                ▼                                     ▼
┌────────────────────────────────────────┐  ┌─────────────────────────────┐
│  Controlled Background Worker Processes│  │   SQLite DB (Internal SSD)  │
│  - scan_worker (checkpoints + events)  │──▶   WAL + FK ON + busy_timeout│
│  - staging_worker (copy + manifest)    │  │   Schema v4 (migrations)    │
│  - thumbnail_worker (app cache only)   │  └─────────────────────────────┘
│  - output_worker (Web/PDF/Video/Col)   │
└───────────────┬────────────────────────┘
                │
                ├── READ-ONLY ────────▶ X-M5 SD / Mac Folders / StoreJet
                ├── COPY-ONLY IN ─────▶ iPhone Export / Google Takeout → Staging
                └── WRITE-ONLY OWN ───▶ App Support (DB/Backups) / Cache / Outputs / Logs
```

---

## 3. 資料庫增量遷移設計（Schema v3 → v4：`0004_gui_core_tables.sql`）

延續既有 Schema v3（已具備 `sources`, `scan_runs`, `media_assets`, `file_locations`, `photo_metadata`, `video_metadata`, `scan_errors`, `import_runs`, `metadata_provenance`, `user_overrides`, `user_override_audit`, `asset_relations`, `user_labels`, `asset_labels`, `collections`, `collection_items`, `thumbnails`, `export_runs`），新增 v1.1 §9.2 要求的 GUI 首版必備表與欄位：

| 資料表／變更 | 用途 | 關鍵欄位 |
|---|---|---|
| `import_batches` | GUI Import Staging 批次狀態、預覽與安全續傳／取消 | `id`, `label`, `source_root`, `destination_root`, `manifest_path`, `status` (`previewed`/`running`/`paused`/`cancelled`/`completed`/`completed_with_collisions`/`failed`), `files_total`, `files_copied`, `files_skipped`, `collisions`, `errors`, `bytes_total`, `bytes_copied`, `verify_sha256`, `created_at`, `updated_at`, `finished_at` |
| `import_manifest_entries` | 每個 staging 檔案之 hash、碰撞與續傳進度 | `id`, `batch_id` FK, `relative_path`, `source_path`, `destination_path`, `size_bytes`, `source_sha256`, `existing_sha256`, `status` (`pending`/`copied`/`skipped_duplicate`/`collision`/`error`), `error_message`, `updated_at`, `UNIQUE(batch_id, relative_path)` |
| `scan_checkpoints` | Scanner Pause／Resume／Cancel 安全檔案邊界斷點 | `scan_run_id` PK FK, `source_id` FK, `state` (`active`/`paused`/`cancelled`/`completed`/`failed`), `last_relative_path`, `files_discovered`, `files_processed`, `bytes_read`, `verify_hashes`, `retry_errors`, `updated_at` |
| `job_events` | 全域任務事件串流（進度、警告、錯誤，重啟後仍可查） | `id`, `job_type`, `job_ref_id`, `level`, `event_type`, `message`, `payload_json`, `created_at` |
| `duplicate_reviews` | SHA-256 重複群組之人工檢視狀態（**非刪除佇列**） | `asset_id` PK FK, `review_status` (`pending`/`reviewed`/`keep_all_confirmed`), `note`, `updated_at` |
| `analytics_snapshots` | 持久化 Phase 4 年度分析快照供 Insights 與 Output Center 選用 | `id`, `year`, `content_sha256`, `db_schema_version`, `gps_grid_deg`, `snapshot_json`, `created_at` |
| `scan_runs` 狀態支援 | 支援 `paused` 與 `cancelled`（無損遷移保留所有既有列與索引） | `status` 擴充包含 `'paused'`, `'cancelled'` |
| `export_runs` 增量欄位 | 補齊 §14.6 輸出稽核需求 | `output_checksum_sha256`, `privacy_options_json`, `analytics_snapshot_id` |

---

## 4. 九大核心桌面畫面規劃（對照 §14.1–14.7）

| # | 頁面模組 | 核心功能與安全規範 |
|---|---|---|
| 0 | `main_window.py` + `navigation.py` + `global_status_bar.py` | 固定左側導覽欄（9 頁）、全域任務狀態列（切換頁面仍可看進度與 Pause／Resume／Cancel）、深色／淺色主題切換、鍵盤導覽快捷鍵 |
| 1 | `pages/dashboard.py` | 空資料庫引導畫面（絕不顯示假統計）；年度唯一／實體／原始／成品／未分類／容量 KPI；各來源健康度與上次掃描；進行中任務控制；metadata／日期覆蓋率與未檢視重複群組；四項輸出最近狀態與開啟資料夾 |
| 2 | `pages/sources.py` | 新增（原生資料夾選擇器）／編輯／停用（保留既有 DB 紀錄）／Validate（唯讀檢查路徑、掛載、卷宗 UUID、可用空間、抽樣可讀，絕不建立測試檔）；清楚標示「唯讀掃描」與外接碟 `offline` 狀態；權限不足時引導重新選擇資料夾 |
| 3 | `pages/staging.py` | 選擇 iPhone 匯出或 Google Takeout 解壓資料夾 → 唯讀 Preview（媒體數、sidecar 數、總容量、碰撞清單、manifest 名稱）→ 明確按下 `Copy to Staging` → 顯示檔案數／位元組／速度／ETA／錯誤 → Cancel／Resume／僅清理 App 自建未完成 staging batch（二次確認）→ 一鍵加入 Scanner |
| 4 | `pages/scanner.py` | 勾選來源、增量／`--verify-hashes`／`--retry-errors` 選項、Start／Pause（寫入 checkpoint）／Resume／Cancel；即時顯示 `discovered`、`hashed`、`metadata_parsed`、`indexed`、`skipped`、`failed`、`bytes_read`、`ETA`；可依 source／stage／retryable／error_type 篩選錯誤並一鍵 `Retry Failed Items` |
| 5 | `pages/library.py` + `widgets/inspector.py` | 縮圖格狀／清單雙模式；全欄位篩選（年／月、媒體、格式、分類、相機／鏡頭、來源、metadata 狀態、是否精選、多副本、搜尋）；右側 Inspector 顯示完整 metadata、分類理由、手動覆寫（分類／時間／`hide_gps`）、全部 `file_locations`（僅 Reveal in Finder／Copy Path）、RAW/JPEG／sidecar／export 關聯覆核、標籤與加入 Picks |
| 6 | `pages/duplicates.py` | 依 SHA-256 群組列出所有實體位置與理論空間提示；可標記 `reviewed`／`pending`／`keep_all_confirmed`（寫入 `duplicate_reviews`）、Reveal in Finder、Copy Path；**完全不提供刪除按鈕** |
| 7 | `pages/insights.py` | 雙分頁：**Insights**（由 `analytics_snapshots` 繪製月度節奏、器材／鏡頭／焦距／曝光、粗粒度地點、原始 vs 成品、資料完整度，點擊統計項目直接 drill down 至對應篩選的 Library）與 **2026 Picks**（管理精選集、上下／拖曳排序、編輯標題／說明／日期／地點隱藏／納入 PDF 與影片、設封面，重啟後持久保留） |
| 8 | `pages/output_center.py` | 四項輸出唯一發動中心：選取 `analytics_snapshot`、精選集、版型與隱私選項 → 開始前預覽素材數、缺漏、GPS 與路徑揭露摘要 → 各自顯示進度、取消、錯誤、完成路徑、檔案 checksum 與開啟資料夾；底部顯示完整 `export_runs` 歷史 |
| 9 | `pages/settings.py` | 設定 DB／Staging／Cache／Outputs／Backups／Logs 路徑；內建 `Doctor` 環境診斷面板（Python、ExifTool、FFprobe、FFmpeg、`sips`、Chrome）；隱私開關（預設全關）；線上 Backup 與完整性檢查 Restore 介面；深淺色主題切換 |

---

## 5. 分階段實作計畫（可驗證小步驟 Sprint 拆解）

### Sprint 1 — GUI 環境打通、Schema v4、Application Services 與 Worker 核心（對齊 Phase 0 + Phase 1 地基）
1. 調整 `.venv` 啟用 PySide6 6.11.1 + PyInstaller 6.19.0（並更新 `pyproject.toml` optional deps `[gui]` 與 `[packaging]`），確認 `QT_QPA_PLATFORM=offscreen` 下可於 `.venv/bin/pytest` 直接執行 GUI 測試。
2. 實作 Migration `0004_gui_core_tables.sql`（含 `import_batches`、`import_manifest_entries`、`scan_checkpoints`、`job_events`、`duplicate_reviews`、`analytics_snapshots`、`scan_runs` `paused`/`cancelled` 與 `export_runs` checksum 擴充），補齊 v3 → v4 升級、備份與回滾測試。
3. 實作共用 Application Services（`services/sources_service.py`、`services/staging_service.py`、`services/scan_service.py`、`services/duplicates_service.py`、`services/snapshot_service.py`）並讓 `scanner.py`／`importer.py` 原生支援 **file-boundary Pause/Resume/Cancel checkpoint 與進度回呼**。
4. 實作受控背景 Worker 模組（`workers/job_runner.py`、`workers/scan_worker.py`、`workers/staging_worker.py`、`workers/thumbnail_worker.py`、`workers/output_worker.py`），驗證 GUI thread 零阻塞、獨立 SQLite 連線與乾淨取消。
5. **驗收閘門**：既有 `63 passed` 全數維持通過 + 新增 Schema v4 遷移測試 + Pause/Resume/Cancel checkpoint 與 staging resume 安全測試通過。

### Sprint 2 — 第一輪核心 GUI（App Shell、Dashboard、Sources、Import Staging、Scanner）（滿足 §0 第一輪 GUI 門檻）
1. 建立 `gui/app.py`、`gui/main_window.py`、`gui/navigation.py`、`gui/theme.py`（深淺色樣式與高對比）、`gui/widgets/global_status_bar.py`，註冊 `photo-wrapped-gui` 啟動入口。
2. 實作 **Dashboard**（含空資料庫引導狀態、來源健康度、任務狀態與四項輸出摘要）。
3. 實作 **Sources GUI**（新增／編輯／停用／唯讀 Validate、卷宗與 offline 狀態、唯讀警示、權限重選）。
4. 實作 **Import Staging GUI**（唯讀 Preview、衝突明細、Copy to Staging、即時進度／速度／ETA、Cancel、Resume、僅清未完成 staging batch 之二次確認、manifest 檢視）。
5. 實作 **Scanner GUI**（多來源選擇、即時統計與進度、Pause／Resume／Cancel、可篩選錯誤面板與 Retry Failed Items、完成總結）。
6. **驗收閘門**：`tests/gui/test_sprint2_core_workflows.py`（`QT_QPA_PLATFORM=offscreen`）全數通過，驗證 §0 全部第一輪 GUI 門檻與來源唯讀不被寫入。

### Sprint 3 — Library、Inspector、Duplicates 與 Insights / 2026 Picks GUI（對齊 Phase 3–5 桌面體驗）
1. 實作 **Library GUI**（縮圖格狀／清單模式、全部 §14.5 篩選與排序、非阻塞背景縮圖載入）與 **Inspector**（完整 metadata、分類理由、手動覆寫、全部 locations 與僅限 Finder／Copy Path、RAW+JPEG／sidecar／export 關聯確認／拒絕、標籤、加入 Picks）。
2. 實作 **Duplicates GUI**（SHA-256 群組、人工檢視狀態持久化、Reveal in Finder／Copy Path，自動化測試斷言介面中不存在任何刪除動作）。
3. 實作 **Insights & Picks GUI**（基於 `analytics_snapshots` 之互動統計視覺化 + 點擊 drill down 切換至對應篩選之 Library；2026 Picks 排序、標題／說明／日期／地點隱藏／PDF 與影片勾選／封面設定，驗證 App 重啟後完整保留）。
4. **驗收閘門**：`tests/gui/test_sprint3_library_duplicates_insights.py` 全數通過。

### Sprint 4 — Output Center、Settings、macOS `.app` 雙擊封裝與全套 GUI 驗收（對齊 Phase 6–9）
1. 實作 **Output Center GUI**（四項成果設定、開始前隱私與素材缺漏預覽、背景 worker 進度／取消／錯誤、完成開啟位置、檔案 checksum 與 `export_runs` 歷史表）。
2. 實作 **Settings GUI**（路徑設定、Doctor 診斷面板、隱私預設、Backup／Restore 對話框、主題與鍵盤導覽）。
3. 補齊 GUI 可用性與無障礙測試（深／淺色模式、焦點順序、長檔名截斷、禁用來源寫入動作斷言）。
4. 建立 PyInstaller macOS `.app` 封裝設定（`packaging/PhotographyWrapped.spec`、`scripts/build_macos_app.sh`），產生可雙擊啟動之 Apple Silicon `Photography Wrapped 2026.app` 並執行乾淨啟動 smoke test。
5. 全面更新 `README.md`、`docs/DATA_DICTIONARY.md`、`docs/ROADMAP.md`、`docs/IMPLEMENTATION_AUDIT.md`、`docs/RELEASE_CHECKLIST.md`。
6. **驗收閘門**：完整 `pytest`（`unit` + `integration` + `safety` + `gui`）全數通過 + macOS `.app` bundle 建置與啟動驗證通過（僅剩使用者本機真實 X-M5／iPhone／Takeout 素材實測維持明確標記待執行）。

---

## 6. 需確認的關鍵設計決策（皆已有預設推薦方案）

1. **`.venv` 與 PySide6 整合方式**：
   - **推薦**：於現有 `.venv` 啟用 `include-system-site-packages = true`（直接使用已安裝的 PySide6 6.11.1 與 PyInstaller 6.19.0），避免重下載 >200 MB wheel，同時於 `pyproject.toml` 固定 `[gui]` 與 `[packaging]` 依賴聲明供乾淨機器安裝。
2. **Worker Process 實作機制**：
   - **推薦**：使用 Python `multiprocessing.get_context("spawn")` + `Queue` 事件流 + 檔案邊界 checkpoint（寫入 SQLite `scan_checkpoints` / `import_batches` / `job_events`），搭配 `QTimer` 輪詢轉發為 Qt Signals；兼顧真正的 GIL 隔離、SQLite 連線隔離與 PyInstaller `.app` 相容性（`freeze_support()`）。
3. **GUI 測試工具**：
   - **推薦**：以 PySide6 內建 `PySide6.QtTest.QTest` + `pytest` fixture（搭配 `QT_QPA_PLATFORM=offscreen`）實作完整 GUI 自動化測試（零額外下載風險，且與 `pytest-qt` 相容）。
