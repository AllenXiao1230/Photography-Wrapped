# Photography Wrapped 2026 — SQLite Data Dictionary

- **文件版本**：1.2（Schema Version `3`）
- **建立日期**：2026-12-09（更新：Phase 5–9 Schema v3）
- **資料庫引擎**：SQLite 3（強制啟用 `PRAGMA foreign_keys = ON`、`PRAGMA journal_mode = WAL`、`PRAGMA synchronous = FULL`、`PRAGMA busy_timeout = 30000`）
- **對齊規格**：`Photography_Wrapped_2026_Master_Plan.md`（§6、§7、§8、§9、§10、§12、§15）

---

## 1. 核心資料模型原則

1. **內容與位置分離**：
   - `media_assets` 以 `sha256` 為唯一鍵，代表一份「唯一檔案內容（unique asset）」。
   - `file_locations` 以 `(source_id, relative_path)` 為唯一鍵，代表磁碟上的一個「實體檔案位置（physical file）」。
   - 相同內容出現在多個目錄或硬碟時，共用 1 筆 `media_assets`，並保留多筆 `file_locations`。
2. **媒體類型與編輯狀態分離**：
   - 嚴禁將檔案格式、資產角色、編輯狀態混為單一欄位。
   - 透過 `media_type`、`file_format`、`asset_role`、`edit_status`、`classification_method`、`classification_confidence`、`classification_reason` 分開記錄。
3. **不猜測原則**：
   - 無法確認來源／後製狀態的 JPEG 保持 `asset_role = 'jpeg_unclassified'`、`edit_status = 'unknown'`。
   - 無明確時區的拍攝時間不得推定 UTC，維持 `captured_at_utc = NULL`、`timezone_status = 'unknown'`。
4. **雙統計口徑**：
   - 所有統計與匯出清楚區分 `unique_assets`（依 `media_assets` 去重計算）與 `physical_files`（依可用 `file_locations` 計算）。
5. **隱私分級**：
   - 標記為 `SENSITIVE` 的欄位（如精確 GPS、相機序號、完整本機路徑）可保存於本機 SQLite，但**預設不輸出於公開報告、摘要匯出與一般日誌**。

---

## 2. Phase 0 / Phase 1 核心資料表（Schema Version 1）

### 2.1 `schema_migrations`

記錄已套用的資料庫結構遷移版本與校驗雜湊。

| 欄位名稱 | 型別 | 約束 | 說明 |
|---|---|---|---|
| `version` | `INTEGER` | `PRIMARY KEY` | 嚴格遞增之整數版本號（例：`1`） |
| `name` | `TEXT` | `NOT NULL` | 遷移檔名／描述（例：`0001_initial_schema`） |
| `checksum` | `TEXT` | `NOT NULL` | 遷移 SQL 內容的 SHA-256 雜湊值 |
| `applied_at` | `TEXT` | `NOT NULL` | 套用時間（UTC ISO-8601，`YYYY-MM-DDTHH:MM:SSZ`） |

---

### 2.2 `sources`

已註冊的素材來源（Source Registry）。每個來源使用穩定 `id`，不以路徑作為主鍵。

| 欄位名稱 | 型別 | 約束 | 隱私級別 | 說明 |
|---|---|---|---|---|
| `id` | `TEXT` | `PRIMARY KEY` | Internal | 穩定來源識別碼（例：`xm5-sd`, `mac-library`, `storejet`, `iphone-staging`） |
| `name` | `TEXT` | `NOT NULL` | Internal | 人類可讀顯示名稱 |
| `source_type` | `TEXT` | `NOT NULL`, `CHECK` | Internal | 來源類型：`camera_card`, `local_folder`, `external_drive`, `staging` |
| `configured_path` | `TEXT` | `NOT NULL` | SENSITIVE | 設定檔中的來源路徑（展開前或標準化後快照） |
| `volume_uuid` | `TEXT` | Nullable | Internal | 磁碟 Volume UUID（若可安全唯讀偵測，否則為 `NULL`） |
| `enabled` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK(0,1)` | Internal | 是否啟用掃描（`0`=停用，`1`=啟用） |
| `read_only` | `INTEGER` | `NOT NULL DEFAULT 1`, `CHECK(0,1)` | Internal | 是否為唯讀來源（規格要求維持 `1`） |
| `include_hidden` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK(0,1)` | Internal | 是否包含隱藏檔（預設 `0`） |
| `follow_symlinks` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK(0,1)` | Internal | 是否跟隨符號連結（安全規則強制預設 `0`） |
| `created_at` | `TEXT` | `NOT NULL` | Internal | 建立時間（UTC ISO-8601） |
| `updated_at` | `TEXT` | `NOT NULL` | Internal | 最後更新時間（UTC ISO-8601） |

---

### 2.3 `scan_runs`

每次針對單一來源執行的掃描批次稽核紀錄。

| 欄位名稱 | 型別 | 約束 | 說明 |
|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | 掃描批次 ID |
| `source_id` | `TEXT` | `NOT NULL`, `FK -> sources(id)` | 掃描目標來源 ID |
| `started_at` | `TEXT` | `NOT NULL` | 開始時間（UTC ISO-8601） |
| `finished_at` | `TEXT` | Nullable | 結束時間（執行中或異常中斷前為 `NULL`） |
| `status` | `TEXT` | `NOT NULL`, `CHECK` | `running`, `completed`, `completed_with_errors`, `failed`, `source_unavailable`, `interrupted` |
| `files_discovered` | `INTEGER` | `NOT NULL DEFAULT 0` | 探索到的支援檔案數 |
| `files_processed` | `INTEGER` | `NOT NULL DEFAULT 0` | 成功處理（hash／位置更新）的檔案數 |
| `assets_created` | `INTEGER` | `NOT NULL DEFAULT 0` | 本次新建的唯一 `media_assets` 數 |
| `locations_created` | `INTEGER` | `NOT NULL DEFAULT 0` | 本次新建的 `file_locations` 數 |
| `errors_count` | `INTEGER` | `NOT NULL DEFAULT 0` | 本次寫入 `scan_errors` 的錯誤總數 |
| `scanner_version` | `TEXT` | `NOT NULL` | Scanner 套件版本（例：`0.1.0`） |
| `config_snapshot_json` | `TEXT` | `NOT NULL` | 本次掃描參數與非機敏設定快照（JSON） |

**索引**：`idx_scan_runs_source_started (source_id, started_at DESC)`、`idx_scan_runs_status (status)`。

---

### 2.4 `media_assets`

每份唯一內容（相同 SHA-256）一筆紀錄。

| 欄位名稱 | 型別 | 約束 | 說明 |
|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | 唯一素材 ID |
| `sha256` | `TEXT` | `NOT NULL UNIQUE` | 64 字元小寫十六進位 SHA-256 內容雜湊 |
| `media_type` | `TEXT` | `NOT NULL`, `CHECK` | `photo`, `video`, `audio`, `sidecar`, `unknown` |
| `file_format` | `TEXT` | `NOT NULL` | 標準化小寫格式（例：`raf`, `jpg`, `heic`, `mov`, `mp4`, `xmp`, `json`；`jpeg` 正規化為 `jpg`，`tif` 正規化為 `tiff`） |
| `file_size` | `INTEGER` | `NOT NULL`, `CHECK(>=0)` | 檔案位元組大小 |
| `width` | `INTEGER` | Nullable | 影像／影片寬度（px，來自 metadata） |
| `height` | `INTEGER` | Nullable | 影像／影片高度（px，來自 metadata） |
| `duration_seconds` | `REAL` | Nullable | 影片／音訊長度（秒） |
| `asset_role` | `TEXT` | `NOT NULL DEFAULT 'unknown'`, `CHECK` | `camera_original`, `edited_export`, `phone_original`, `downloaded_copy`, `sidecar`, `jpeg_unclassified`, `unknown` |
| `edit_status` | `TEXT` | `NOT NULL DEFAULT 'unknown'`, `CHECK` | `original`, `edited`, `possibly_edited`, `unknown` |
| `classification_method` | `TEXT` | `NOT NULL DEFAULT 'rule'`, `CHECK` | `rule`, `metadata`, `user`, `ai_suggestion`（當為 `user` 時後續掃描不可覆蓋） |
| `classification_confidence` | `REAL` | Nullable, `CHECK(0.0..1.0)` | 分類信心分數（`0.0`–`1.0` 或 `NULL`） |
| `classification_reason` | `TEXT` | Nullable | 判斷依據簡述（例：`raw_camera_extension`, `jpeg_ambiguous_no_edit_provenance`, `jpeg_software_tag_candidate:Adobe Lightroom`） |
| `first_seen_at` | `TEXT` | `NOT NULL` | 首次發現時間（UTC ISO-8601） |
| `last_seen_at` | `TEXT` | `NOT NULL` | 最近一次掃描見到的時間（UTC ISO-8601） |
| `created_at` | `TEXT` | `NOT NULL` | 紀錄建立時間（UTC ISO-8601） |
| `updated_at` | `TEXT` | `NOT NULL` | 紀錄更新時間（UTC ISO-8601） |

**索引**：
- `idx_media_assets_media_type (media_type)`
- `idx_media_assets_file_format (file_format)`
- `idx_media_assets_role_edit (asset_role, edit_status)`

**孤兒資產清理規則**：
- 當某個既有的 `file_locations` 路徑檔案內容改變，使其 `asset_id` 由 `old_asset_id` 改指為 `new_asset_id` 時，若 `old_asset_id` 已無任何其他 `file_locations` 參照且非人工修正鎖定資產，則於同一 transaction 內安全刪除該孤兒 `media_assets`（連帶清除其 `photo_metadata`／`video_metadata`）。
- 檔案單純從磁碟消失（或外接硬碟拔除）時，**絕不**刪除 `media_assets`；僅在完整掃描成功時將對應 `file_locations.is_available` 更新為 `0`。

---

### 2.5 `file_locations`

每個來源目錄下的實體檔案路徑一筆紀錄。

| 欄位名稱 | 型別 | 約束 | 隱私級別 | 說明 |
|---|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Internal | 檔案位置 ID |
| `asset_id` | `INTEGER` | `NOT NULL`, `FK -> media_assets(id) ON DELETE RESTRICT` | Internal | 對應唯一內容 ID |
| `source_id` | `TEXT` | `NOT NULL`, `FK -> sources(id) ON DELETE RESTRICT` | Internal | 來源 ID |
| `relative_path` | `TEXT` | `NOT NULL` | Internal | 相對於來源根目錄之 POSIX 風格路徑（以 `/` 分隔） |
| `absolute_path_snapshot` | `TEXT` | `NOT NULL` | SENSITIVE | 掃描當時的完整路徑快照（預設不輸出於公開摘要或非 verbose log） |
| `file_name` | `TEXT` | `NOT NULL` | Internal | 檔案名稱（含副檔名） |
| `extension` | `TEXT` | `NOT NULL` | Internal | 原始小寫副檔名（不含 `.`，如 `jpeg`, `jpg`, `raf`） |
| `mtime_ns` | `INTEGER` | `NOT NULL` | Internal | 檔案系統修改時間（nanoseconds，用於增量比對，不直接當作拍攝時間） |
| `size_bytes` | `INTEGER` | `NOT NULL`, `CHECK(>=0)` | Internal | 檔案大小（bytes） |
| `is_available` | `INTEGER` | `NOT NULL DEFAULT 1`, `CHECK(0,1)` | Internal | 該位置於最近一次**完整成功掃描**中是否仍存在（`1`=存在，`0`=失蹤） |
| `first_seen_at` | `TEXT` | `NOT NULL` | Internal | 首次見到時間（UTC ISO-8601） |
| `last_seen_at` | `TEXT` | `NOT NULL` | Internal | 最後見到時間（UTC ISO-8601） |

**唯一鍵與索引**：
- `UNIQUE (source_id, relative_path)`
- `idx_file_locations_asset_id (asset_id)`
- `idx_file_locations_source_avail (source_id, is_available)`

---

### 2.6 `photo_metadata`

照片類素材（`media_type = 'photo'`）的正規化與原始 ExifTool metadata。

| 欄位名稱 | 型別 | 約束 | 隱私級別 | 說明 |
|---|---|---|---|---|
| `asset_id` | `INTEGER` | `PRIMARY KEY`, `FK -> media_assets(id) ON DELETE CASCADE` | Internal | 對應照片資產 ID |
| `captured_at_raw` | `TEXT` | Nullable | Standard | 原始 EXIF 日期字串（未轉換） |
| `captured_at_local` | `TEXT` | Nullable | Standard | 正規化本地拍攝時間（ISO-8601，無時區時為 naive `YYYY-MM-DDTHH:MM:SS`） |
| `captured_at_utc` | `TEXT` | Nullable | Standard | 明確已知時區時換算之 UTC 時間（ISO-8601 `...Z`）；無時區時必為 `NULL` |
| `captured_at_source` | `TEXT` | Nullable | Standard | 時間來源：`exif_datetime_original`, `exif_create_date`, `exif_modify_date`, `google_takeout_json`, `unknown` |
| `timezone_status` | `TEXT` | `NOT NULL DEFAULT 'unknown'`, `CHECK` | Standard | `explicit_offset`, `utc`, `unknown` |
| `camera_make` | `TEXT` | Nullable | Standard | 相機製造商（例：`FUJIFILM`, `Apple`） |
| `camera_model` | `TEXT` | Nullable | Standard | 相機型號（例：`X-M5`） |
| `lens_make` | `TEXT` | Nullable | Standard | 鏡頭製造商 |
| `lens_model` | `TEXT` | Nullable | Standard | 鏡頭型號 |
| `focal_length_mm` | `REAL` | Nullable | Standard | 實體焦距（mm） |
| `focal_length_35mm_mm` | `REAL` | Nullable | Standard | 等效 35mm 焦距（mm） |
| `aperture` | `REAL` | Nullable | Standard | 光圈值（FNumber） |
| `shutter_seconds` | `REAL` | Nullable | Standard | 快門秒數（ExposureTime） |
| `iso` | `INTEGER` | Nullable | Standard | ISO 感光度 |
| `exposure_compensation` | `REAL` | Nullable | Standard | 曝光補償（EV） |
| `flash_fired` | `INTEGER` | Nullable, `CHECK(0,1)` | Standard | 閃光燈是否觸發（`0`/`1`/`NULL`） |
| `orientation` | `INTEGER` | Nullable | Standard | EXIF 旋轉方向值（1–8） |
| `gps_latitude` | `REAL` | Nullable | SENSITIVE | 精確緯度（預設不匯出） |
| `gps_longitude` | `REAL` | Nullable | SENSITIVE | 精確經度（預設不匯出） |
| `software` | `TEXT` | Nullable | Standard | 處理／編輯軟體名稱 |
| `tool_name` | `TEXT` | Nullable | Internal | 擷取工具名稱（`exiftool`） |
| `tool_version` | `TEXT` | Nullable | Internal | 擷取工具版本（例：`13.55`） |
| `extracted_at` | `TEXT` | Nullable | Internal | 擷取時間（UTC ISO-8601） |
| `metadata_status` | `TEXT` | `NOT NULL`, `CHECK` | Standard | `ok`, `metadata_empty`, `tool_missing`, `timeout`, `corrupt_file`, `permission_denied`, `parse_error`, `unsupported_format`, `pending` |
| `retryable` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK(0,1)` | Internal | 是否可透過 `--retry-errors` 重新擷取 |
| `metadata_json` | `TEXT` | Nullable | SENSITIVE | 原始 ExifTool JSON（可能含 `SerialNumber` 與精確 GPS，預設不匯出） |
| `content_identifier` | `TEXT` | Nullable | Internal | *(v2 新增)* Apple Live Photo `ContentIdentifier`／`MediaGroupUUID` |

**索引**：
- `idx_photo_metadata_status (metadata_status, retryable)`
- `idx_photo_metadata_captured_local (captured_at_local)`
- `idx_photo_metadata_camera (camera_make, camera_model)`

---

### 2.7 `video_metadata`

影片類素材（`media_type = 'video'`）的正規化與原始 FFprobe metadata。

| 欄位名稱 | 型別 | 約束 | 隱私級別 | 說明 |
|---|---|---|---|---|
| `asset_id` | `INTEGER` | `PRIMARY KEY`, `FK -> media_assets(id) ON DELETE CASCADE` | Internal | 對應影片資產 ID |
| `captured_at_raw` | `TEXT` | Nullable | Standard | FFprobe `creation_time` 原始字串 |
| `captured_at_local` | `TEXT` | Nullable | Standard | 正規化本地時間（若有時區資訊） |
| `captured_at_utc` | `TEXT` | Nullable | Standard | 正規化 UTC 時間（若原值為 UTC 或含明確時區） |
| `captured_at_source` | `TEXT` | Nullable | Standard | `ffprobe_creation_time`, `unknown` |
| `timezone_status` | `TEXT` | `NOT NULL DEFAULT 'unknown'`, `CHECK` | Standard | `explicit_offset`, `utc`, `unknown` |
| `duration_seconds` | `REAL` | Nullable | Standard | 影片時長（秒） |
| `video_codec` | `TEXT` | Nullable | Standard | 視訊編碼（例：`hevc`, `h264`, `prores`） |
| `audio_codec` | `TEXT` | Nullable | Standard | 音訊編碼（例：`aac`, `pcm_s16le`） |
| `audio_sample_rate` | `INTEGER` | Nullable | Standard | 音訊取樣率（Hz） |
| `audio_channels` | `INTEGER` | Nullable | Standard | 聲道數 |
| `width` | `INTEGER` | Nullable | Standard | 視訊寬度（px） |
| `height` | `INTEGER` | Nullable | Standard | 視訊高度（px） |
| `frame_rate` | `REAL` | Nullable | Standard | 影格率（fps） |
| `bit_rate` | `INTEGER` | Nullable | Standard | 總位元率（bps） |
| `pixel_format` | `TEXT` | Nullable | Standard | 像素格式（例：`yuv420p10le`） |
| `color_space` | `TEXT` | Nullable | Standard | 色彩空間（例：`bt709`, `bt2020nc`） |
| `color_transfer` | `TEXT` | Nullable | Standard | 轉換曲線（例：`bt709`, `arib-std-b67`, `smpte2084`） |
| `color_primaries` | `TEXT` | Nullable | Standard | 原色標準 |
| `rotation` | `INTEGER` | Nullable | Standard | 旋轉角度（來自 display matrix 或 side data） |
| `tool_name` | `TEXT` | Nullable | Internal | 擷取工具名稱（`ffprobe`） |
| `tool_version` | `TEXT` | Nullable | Internal | 擷取工具版本 |
| `extracted_at` | `TEXT` | Nullable | Internal | 擷取時間（UTC ISO-8601） |
| `metadata_status` | `TEXT` | `NOT NULL`, `CHECK` | Standard | 同 `photo_metadata.metadata_status` |
| `retryable` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK(0,1)` | Internal | 是否可重試 |
| `metadata_json` | `TEXT` | Nullable | SENSITIVE | 原始 FFprobe JSON（可能含位置 tag，預設不匯出） |
| `camera_make` | `TEXT` | Nullable | Standard | *(v2 新增)* 攝影裝置製造商（如 Apple QuickTime `com.apple.quicktime.make`） |
| `camera_model` | `TEXT` | Nullable | Standard | *(v2 新增)* 攝影裝置型號（如 `iPhone 16 Pro`） |
| `software` | `TEXT` | Nullable | Standard | *(v2 新增)* 影片錄製或轉檔軟體 |
| `gps_latitude` | `REAL` | Nullable | SENSITIVE | *(v2 新增)* 影片精確緯度（來自 QuickTime ISO 6709 或 Takeout JSON，預設不匯出） |
| `gps_longitude` | `REAL` | Nullable | SENSITIVE | *(v2 新增)* 影片精確經度（預設不匯出） |
| `content_identifier` | `TEXT` | Nullable | Internal | *(v2 新增)* Apple Live Photo `com.apple.quicktime.content.identifier` |

**索引**：
- `idx_video_metadata_status (metadata_status, retryable)`
- `idx_video_metadata_captured_utc (captured_at_utc)`

---

### 2.8 `scan_errors`

掃描過程中的所有錯誤、異常與警告（單一檔案失敗不中斷整體掃描）。

| 欄位名稱 | 型別 | 約束 | 說明 |
|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | 錯誤紀錄 ID |
| `scan_run_id` | `INTEGER` | `NOT NULL`, `FK -> scan_runs(id) ON DELETE CASCADE` | 所屬掃描批次 ID |
| `source_id` | `TEXT` | `NOT NULL`, `FK -> sources(id) ON DELETE RESTRICT` | 所屬來源 ID |
| `path` | `TEXT` | `NOT NULL` | 發生錯誤的相對路徑（或來源識別，避免無必要暴露完整私人路徑） |
| `stage` | `TEXT` | `NOT NULL`, `CHECK` | `source_validation`, `discovery`, `stat`, `file_type`, `hashing`, `db_upsert`, `metadata`, `classification`, `reconcile` |
| `error_type` | `TEXT` | `NOT NULL`, `CHECK` | `tool_missing`, `unsupported_format`, `corrupt_file`, `permission_denied`, `timeout`, `metadata_empty`, `parse_error`, `source_unavailable`, `signature_mismatch`, `io_error`, `unexpected_error` |
| `message` | `TEXT` | `NOT NULL` | 錯誤訊息（不含 GPS 或序號） |
| `created_at` | `TEXT` | `NOT NULL` | 紀錄時間（UTC ISO-8601） |
| `retryable` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK(0,1)` | 是否可透過重試排除 |

**索引**：
- `idx_scan_errors_run (scan_run_id)`
- `idx_scan_errors_source_type (source_id, error_type, retryable)`

---

## 3. Phase 2 & Phase 3 資料表（Schema Version 2，`0002_phase2_phase3_tables.sql`）

### 3.1 `import_runs`

記錄 iPhone／Google Takeout staging 匯入批次與 manifest 稽核紀錄。

| 欄位名稱 | 型別 | 約束 | 隱私級別 | 說明 |
|---|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | Internal | 匯入批次 ID |
| `label` | `TEXT` | `NOT NULL` | Internal | Staging 子目錄標籤（例：`iPhone`, `GooglePhotos`） |
| `source_root` | `TEXT` | `NOT NULL` | SENSITIVE | 匯入來源目錄快照 |
| `destination_root` | `TEXT` | `NOT NULL` | SENSITIVE | Staging 目的目錄快照 |
| `manifest_path` | `TEXT` | Nullable | SENSITIVE | 該批次產生的 `import_manifest_*.json` 路徑 |
| `imported_at` | `TEXT` | `NOT NULL` | Internal | 匯入時間（UTC ISO-8601） |
| `verify_sha256` | `INTEGER` | `NOT NULL DEFAULT 1`, `CHECK(0,1)` | Internal | 是否於 copy 後驗證 SHA-256 |
| `files_scanned` / `files_copied` / `files_skipped_duplicate` / `collisions` / `errors` / `total_bytes_copied` | `INTEGER` | `NOT NULL DEFAULT 0`, `CHECK(>=0)` | Standard | 匯入統計計數 |
| `tool_version` | `TEXT` | `NOT NULL` | Internal | 執行時工具版本 |
| `status` | `TEXT` | `NOT NULL`, `CHECK` | Standard | `completed`, `completed_with_collisions`, `completed_with_errors`, `failed` |

### 3.2 `metadata_provenance`

記錄每份素材不同 metadata 來源的可查證依據（ExifTool、FFprobe、iPhone QuickTime、Google Takeout JSON、使用者覆寫）。

| 欄位名稱 | 型別 | 約束 | 說明 |
|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | 紀錄 ID |
| `asset_id` | `INTEGER` | `NOT NULL`, `FK -> media_assets(id) ON DELETE CASCADE` | 目標素材 ID |
| `source_kind` | `TEXT` | `NOT NULL`, `CHECK` | `exiftool`, `ffprobe`, `google_takeout_json`, `iphone_quicktime`, `xmp_sidecar`, `user_override` |
| `source_asset_id` | `INTEGER` | Nullable, `FK -> media_assets(id) ON DELETE SET NULL` | 提供該 metadata 的 sidecar 資產 ID（如 Takeout JSON） |
| `field_group` | `TEXT` | `NOT NULL`, `CHECK` | `timestamp`, `gps`, `camera`, `live_photo`, `classification`, `full` |
| `captured_at_raw` / `captured_at_local` / `captured_at_utc` / `timezone_status` | `TEXT` | Nullable / `CHECK` | 該來源提供之時間欄位與時區狀態 |
| `gps_latitude` / `gps_longitude` | `REAL` | Nullable | `SENSITIVE`；該來源提供之座標 |
| `confidence` | `REAL` | Nullable, `CHECK(0..1)` | 配對／來源信心度 |
| `details_json` | `TEXT` | Nullable | 額外非敏感佐證（工具版本、配對方式、Takeout title 等） |
| `extracted_at` | `TEXT` | `NOT NULL` | 紀錄時間（UTC ISO-8601） |

**唯一鍵**：`UNIQUE (asset_id, source_kind, field_group)`。

### 3.3 `user_overrides` 與 `user_override_audit`

保存人工修正（優先權高於任何自動分類與 Takeout／EXIF 補齊）與完整稽核歷程。

- **`user_overrides`**：`asset_id`（PK, FK）、`asset_role`、`edit_status`、`captured_at_local`、`captured_at_utc`、`timezone_status`、`hide_gps`（`0`/`1`，設為 `1` 時即使匯出加上 `--include-gps` 仍強制隱藏該素材 GPS）、`reason`、`created_at`、`updated_at`。
- **`user_override_audit`**：`id`（PK）、`asset_id`（FK）、`action`（`set`, `update`, `clear`）、`previous_json`、`new_json`、`reason`、`created_at`。

### 3.4 `asset_relations`

記錄素材之間的非重複關聯（RAW+JPEG、sidecar、Live Photo、原始／成品、人工群組）。

| 欄位名稱 | 型別 | 約束 | 說明 |
|---|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` | 關聯 ID |
| `from_asset_id` | `INTEGER` | `NOT NULL`, `FK -> media_assets(id) ON DELETE CASCADE` | 來源／原始／sidecar 資產 ID |
| `to_asset_id` | `INTEGER` | `NOT NULL`, `FK -> media_assets(id) ON DELETE CASCADE` | 目標／成品／主媒體資產 ID（`CHECK(from_asset_id != to_asset_id)`） |
| `relation_type` | `TEXT` | `NOT NULL`, `CHECK` | `raw_to_jpeg`, `original_to_export`, `video_to_thumbnail`, `sidecar_for`, `live_photo_pair`, `near_duplicate`, `user_grouped` |
| `detection_method` | `TEXT` | `NOT NULL`, `CHECK` | `filename_stem`, `takeout_json`, `apple_content_id`, `xmp_sidecar`, `iphone_edited_pair`, `export_software_stem`, `user` |
| `confidence` | `REAL` | Nullable, `CHECK(0..1)` | 推斷信心分數（人工建立為 `1.0`） |
| `review_status` | `TEXT` | `NOT NULL DEFAULT 'proposed'`, `CHECK` | `proposed`, `confirmed`, `rejected`（`confirmed`/`rejected` 永不被自動重跑覆蓋） |
| `evidence_json` | `TEXT` | Nullable | 配對依據（目錄、檔名、時間差、ContentIdentifier、Takeout 配對規則） |
| `created_at` / `updated_at` | `TEXT` | `NOT NULL` | 建立與更新時間（UTC ISO-8601） |

**唯一鍵**：`UNIQUE (from_asset_id, to_asset_id, relation_type)`。

---

## 4. Phase 5–9 資料表（Schema Version 3，`0003_phase5_curations_and_cache.sql`）

### 4.1 `user_labels` 與 `asset_labels`

- **`user_labels`**：`id`（PK）、`name`（UNIQUE）、`category`（`general`, `theme`, `project`, `trip`, `favorite`）、`color`、`created_at`。
- **`asset_labels`**：`asset_id`（FK `ON DELETE CASCADE`）、`label_id`（FK `ON DELETE CASCADE`）、`created_at`；複合主鍵 `(asset_id, label_id)`。

### 4.2 `collections` 與 `collection_items`

- **`collections`**：`id`（PK）、`slug`（UNIQUE）、`title`、`year`、`description`、`cover_asset_id`（FK `ON DELETE SET NULL`）、`created_at`、`updated_at`。
- **`collection_items`**：`id`（PK）、`collection_id`（FK `ON DELETE CASCADE`）、`asset_id`（FK `ON DELETE CASCADE`）、`sort_order`、`title`、`caption`、`display_date`、`display_location`、`hide_location`（預設 `1`，隱私預設隱藏）、`include_in_pdf`（預設 `1`）、`include_in_video`（預設 `1`）、`created_at`、`updated_at`；唯一鍵 `UNIQUE (collection_id, asset_id)`。

### 4.3 `thumbnails`

縮圖與影片預覽／代理快取索引（實體檔案一律存放於 app cache 目錄，嚴禁寫入任何唯讀來源目錄）。

- 欄位：`id`（PK）、`asset_id`（FK `ON DELETE CASCADE`）、`variant`（`thumb_400`, `preview_1600`, `video_poster`, `video_proxy_720p`）、`cache_path`（`SENSITIVE`）、`width`、`height`、`size_bytes`、`format`（`jpg`/`mp4`）、`generator`（`sips`/`ffmpeg`）、`status`（`ok`/`failed`/`unsupported`）、`error_message`、`created_at`、`updated_at`；唯一鍵 `UNIQUE (asset_id, variant)`。

### 4.4 `export_runs`

記錄所有年度成果與資料匯出的可追溯版本歷程。

- 欄位：`id`（PK）、`export_type`（`collection_photos`, `web_wrapped`, `pdf_report`, `annual_video`, `analytics_snapshot`, `csv`, `json`）、`target_name`、`output_path`（`SENSITIVE`）、`db_schema_version`、`analytics_sha256`（對應 Phase 4 年度分析快照內容雜湊）、`items_count`、`config_json`、`status`（`completed`/`failed`）、`error_message`、`created_at`。

### 4.5 Schema Version 4 — GUI Core 資料表（已實作：`0004_gui_core_tables.sql`）

依主規格 v1.1 §9.2 增量建立（100% 增量遷移，不刪除既有資料表或欄位；完整架構見 `docs/GUI_ARCHITECTURE_PLAN.md`）：

- **`scan_runs.control_state`**：新增欄位 `TEXT NOT NULL DEFAULT 'normal' CHECK (control_state IN ('normal', 'paused', 'cancelled'))`，搭配 `status='interrupted'` 無損區分 Pause 與 Cancel。
- **`import_batches`**：GUI Import Staging 批次狀態與續傳管理（`id`, `label`, `source_root`, `destination_root`, `manifest_path`, `status`, `files_total`, `files_copied`, `files_skipped`, `collisions`, `errors`, `bytes_total`, `bytes_copied`, `verify_sha256`, `created_at`, `updated_at`, `finished_at`）。
- **`import_manifest_entries`**：每個 staging 檔案之 hash、碰撞與續傳進度（`id`, `batch_id` FK `ON DELETE CASCADE`, `relative_path`, `source_path`, `destination_path`, `size_bytes`, `source_sha256`, `existing_sha256`, `status` [`pending`/`copied`/`skipped_duplicate`/`collision`/`error`/`cleaned_up`], `error_message`, `updated_at`, `UNIQUE(batch_id, relative_path)`）。
- **`scan_checkpoints`**：Scanner Pause／Resume／Cancel 安全檔案邊界斷點（`scan_run_id` PK FK, `source_id` FK, `state` [`active`/`paused`/`cancelled`/`completed`/`failed`], `last_relative_path`, `files_discovered`, `files_processed`, `bytes_read`, `verify_hashes`, `retry_errors`, `updated_at`）。
- **`job_events`**：全域背景 worker 事件串流（`id`, `job_type`, `job_ref_id`, `level`, `event_type`, `message`, `payload_json`, `created_at`）。
- **`duplicate_reviews`**：SHA-256 重複群組人工檢視標記（`asset_id` PK FK, `review_status` [`pending`/`reviewed`/`keep_all_confirmed`], `note`, `updated_at`；**絕非刪除佇列**）。
- **`analytics_snapshots`**：持久化版本化 Phase 4 年度分析快照（`id`, `year`, `content_sha256`, `db_schema_version`, `gps_grid_deg`, `snapshot_json`, `created_at`），供 Insights 與 Output Center 選用與追溯。
- **`export_runs` 增量欄位**：`output_checksum_sha256`、`privacy_options_json`、`analytics_snapshot_id`（FK `ON DELETE SET NULL`）。

---

## 5. 關鍵狀態與分類列舉規範

### 4.1 `media_type` 對應副檔名

- `photo`：
  - RAW：`raf`, `dng`, `arw`, `cr2`, `cr3`, `nef`, `nrw`, `orf`, `rw2`, `pef`, `srw`
  - Raster：`jpg`, `jpeg`, `png`, `tiff`, `tif`, `bmp`, `gif`, `webp`, `heic`, `heif`, `avif`
- `video`：`mov`, `mp4`, `m4v`, `avi`, `mkv`, `mts`, `m2ts`, `3gp`, `webm`
- `audio`：`wav`, `mp3`, `m4a`, `aac`, `aiff`, `flac`, `ogg`
- `sidecar`：`xmp`, `json`（**不計入照片或影片總數**）

### 4.2 保守分類對應規則（Phase 1）

| 條件 | `asset_role` | `edit_status` | `classification_method` | 備註 |
|---|---|---|---|---|
| 相機 RAW（`raf`, `arw`, `cr3`, `nef` 等） | `camera_original` | `original` | `rule` | 高機率相機原始檔，保留理由供後續確認 |
| `sidecar`（`xmp`, `json`） | `sidecar` | `unknown` | `rule` | 附屬描述檔，不計入照片／影片數 |
| `jpg` / `jpeg`（無編輯軟體標記） | `jpeg_unclassified` | `unknown` | `rule` | 絕不單憑副檔名判斷為原始檔或成品 |
| `jpg` / `jpeg`（具明確編輯軟體 metadata） | `jpeg_unclassified` | `possibly_edited` | `metadata` | 標記為可能後製候選，待人工或 Phase 3 確認，不直接歸類為已確認成品 |
| `heic` / `heif`（來自 `staging` iPhone 或具 Apple 相機 EXIF 且無編輯軟體標記） | `phone_original` | `original` | `metadata` / `rule` | 仍保留來源／EXIF 依據 |
| `tiff` / `png` / `webp` / `avif` / 其他 | `unknown` | `possibly_edited`（若具編輯軟體標記）或 `unknown` | `metadata` / `rule` | 保守留待確認 |
| 已有 `classification_method = 'user'` | *維持使用者設定* | *維持使用者設定* | `user` | **任何後續掃描不可覆蓋** |
