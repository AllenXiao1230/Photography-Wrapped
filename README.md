# Photography Wrapped 2026

本機優先（Local-first）、原始素材唯讀（Read-only source）的個人攝影素材盤點、去重、Metadata 索引與年度統計系統。

核心原則：**先確保原始素材絕對安全、索引正確、統計口徑透明可追溯，再逐步擴展年度網頁、PDF 報告、年度影片與精選照片集。**

---

## 安全與隱私不變原則

- **原始素材一律唯讀**：Scanner 絕不修改、改名、移動、刪除原始照片／影片，也不在來源目錄建立任何縮圖、lock 或 sidecar 檔。
- **不跟隨符號連結（symlink）**：`follow_symlinks` 強制為 `false`，防止目錄越界掃描或迴圈。
- **全來源零複製純 Metadata / EXIF 模式（省空間預設）**：
  - **Immich 伺服器（Tailscale / 自簽 HTTPS / Cloudflare）**：直接以純 JSON API 拉取完整 EXIF／Metadata、愛心收藏、相簿標籤與 Live Photo 關聯寫入 SQLite，**下載照片與影片本體 0 B**。
  - **本機／SD 卡／外接硬碟／iPhone／Google Takeout 資料夾**：直接登錄為唯讀來源原地掃描，不複製任何照片或影片副本；僅在使用者明確需要本機暫存備份時，才使用可選的 Copy-only Staging。
- **不自動刪除重複檔**：SHA-256 精確去重僅用來區分「唯一素材數（`unique_assets`）」與「實體檔案數（`physical_files`）」。
- **Copy-only staging 匯入（可選）**：僅於需要離線副本或影片輸出時才將來源複製至 staging，保留來源不變；同名不同 hash 觸發 collision 錯誤且絕不覆蓋。
- **外接磁碟未掛載保護**：來源不存在或不可讀時記錄 `source_unavailable`，絕不清空既有資料庫紀錄。
- **保守分類原則**：未確認來源或編輯狀態的 JPEG 一律保留為 `jpeg_unclassified`，人工分類（`classification_method='user'`）絕不被後續掃描覆蓋。
- **隱私預設關閉**：CSV／JSON 匯出預設排除精確 GPS 座標、相機序號（`SerialNumber`）與本機完整絕對路徑；不自動上傳照片或呼叫外部服務。

---

## 系統需求（macOS）

- **Python 3.11+**（注意：macOS 內建 `/usr/bin/python3` 可能為 3.9，請使用 Homebrew 或 python.org 的 Python 3.11+，例如 `/usr/local/bin/python3`）
- **SQLite 3**（隨 Python 內建）
- **ExifTool**（照片 EXIF metadata）：`brew install exiftool`
- **FFmpeg / FFprobe**（影片 metadata）：`brew install ffmpeg`

> 即使尚未安裝 ExifTool 或 FFprobe，Scanner 仍可安全建立檔案清冊與 SHA-256 索引，並將缺失工具的素材標記為可重試狀態（`metadata_status='tool_missing', retryable=1`），日後安裝工具後執行 `photo-wrapped scan --retry-errors` 即可補齊。

---

## 安裝步驟

一鍵安裝（macOS）：

```bash
./scripts/setup_macos.sh
source .venv/bin/activate
```

或手動安裝：

```bash
# 請確認使用 Python 3.11+（必要時改用 /usr/local/bin/python3 或 /opt/homebrew/bin/python3）
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[test]"

# 安裝外部 metadata 與影片工具（macOS Homebrew）
brew install exiftool ffmpeg
```

---

## 快速開始：啟動原生 macOS 桌面 GUI App（主要操作介面）

本專案以 **原生 PySide6 macOS 桌面 App** 作為主要操作介面（內建 9 大核心頁面：Dashboard、Sources、Import Staging、Scanner、Library & Inspector、Duplicates、Insights & 2026 Picks、Output Center、Settings & Doctor），無需透過 Terminal 或瀏覽器即可完成所有流程：

```bash
# 1. 直接以開發環境啟動桌面 GUI
source .venv/bin/activate
photo-wrapped-gui

# 2. 封裝為可雙擊啟動之 Apple Silicon macOS `.app` bundle（並自動執行啟動煙霧測試）
./scripts/build_macos_app.sh
open "dist/Photography Wrapped 2026.app"
```

> 預設 App 資料路徑位於 `~/Library/Application Support/PhotographyWrapped2026/`（可於 Settings 頁變更，或以 `--home` / `PW2026_HOME` 指定），與任何原始照片／影片來源目錄完全隔離。

---

## CLI 輔助與開發診斷指令（共用同一 Application Service 層）

### 1. 初始化資料庫與檢查環境

```bash
photo-wrapped init
photo-wrapped doctor
```

### 2. 建立並確認來源設定（勿提交至 Git）

```bash
cp config/sources.example.json config/sources.json
```

編輯 `config/sources.json`（已列入 `.gitignore`）：
- 將 placeholder 路徑（`REPLACE_WITH_REAL_VOLUME`）改為你確認過的真實路徑。
- 確認路徑無誤後才將該來源的 `"enabled"` 設為 `true`。
- 維持 `"read_only": true` 與 `"follow_symlinks": false`（系統亦會強制驗證）。

### 3. 全來源「零複製純 Metadata / EXIF」同步（預設推薦，最省空間）

不需複製任何照片或影片本體即可取得所有 EXIF／Metadata 與完整年度統計：

```bash
# A. 自架 Immich 伺服器（支援 Tailscale、自簽 HTTPS 與 Cloudflare Proxy / Access；100% 唯讀）
#    僅拉取純 JSON Metadata / EXIF、收藏與相簿標籤，下載照片本體 0 B！
export IMMICH_API_KEY="your-readonly-api-key"
photo-wrapped immich test --url "https://immich.your-domain.com" --insecure
photo-wrapped immich sync-metadata --url "https://immich.your-domain.com" --year 2026 --source-id immich-2026 --insecure

# B. 本機／外接硬碟／SD 卡／iPhone 匯出／Google Takeout 資料夾：
#    於桌面 App 的 Sources 頁或 Import Staging → 本機分頁點擊「免複製直接唯讀掃描（省空間）」，
#    或直接寫入 config/sources.json 後執行 photo-wrapped scan，完全不複製原始照片！
```

> 桌面 App 內的 **Import Staging → Immich 伺服器唯讀匯入** 分頁預設主按鈕為 **「2. 僅同步 Metadata/EXIF（不下載照片）」**（含自簽憑證開關、自訂 CA `.pem`、Cloudflare Access Service Token、相簿與年份篩選）；本機分頁亦提供 **「免複製直接唯讀掃描（省空間）→」**。

#### （可選）僅在需要下載本機原圖副本（例如要輸出年度影片或精選相片副本）時使用 Copy-only Staging：

```bash
# 本機匯出資料夾複製至 staging
photo-wrapped import-folder "/path/to/iphone-export" --label iPhone
photo-wrapped import-folder "/path/to/google-takeout" --label GooglePhotos

# Immich 原圖下載至 staging（可選，會佔用磁碟空間）
photo-wrapped immich import --url "https://immich.your-domain.com" --year 2026 --label Immich_2026 --insecure --dry-run
photo-wrapped immich import --url "https://immich.your-domain.com" --year 2026 --label Immich_2026 --insecure
photo-wrapped immich sync-labels <batch_id>
```

可先加 `--dry-run` 預覽；匯入後會於 staging 目錄產生 `import_manifest_*.json`（Scanner 會自動排除 manifest 本身）。

### 4. 驗證來源、Dry-Run 預覽與唯讀掃描

```bash
photo-wrapped sources list
photo-wrapped sources validate
photo-wrapped scan --dry-run
photo-wrapped scan
```

常用掃描選項：

```bash
photo-wrapped scan --source xm5-sd       # 僅掃描單一來源
photo-wrapped scan --verify-hashes       # 略過增量快取，強制重算所有 SHA-256
photo-wrapped scan --retry-errors        # 重試先前可重試的 metadata 錯誤（如 tool_missing / timeout）
```

### 5. 素材關聯配對、Google Takeout 補齊與人工覆核（Phase 2 & 3）

```bash
# 查看 staging 匯入歷史
photo-wrapped imports list

# 建立 RAW/JPEG、XMP、Google Takeout JSON、Live Photo 與原始／成品關聯
photo-wrapped relations build
photo-wrapped relations list
photo-wrapped relations confirm <relation_id>
photo-wrapped relations reject <relation_id>
photo-wrapped relations link <from_asset_id> <to_asset_id> --type user_grouped

# 人工覆寫分類、拍攝時間或強制隱藏單筆素材 GPS（永不被後續掃描覆蓋）
photo-wrapped review override set <asset_id> --role edited_export --edit-status edited --reason "Lightroom export"
photo-wrapped review override set <asset_id> --hide-gps --reason "Home address privacy"
photo-wrapped review override list
photo-wrapped review provenance <asset_id>
photo-wrapped review override clear <asset_id>
```

### 6. 年度統計、本機瀏覽器與四種年度成果（Phase 4–9）

```bash
# 年度統計與版本化快照
photo-wrapped status
photo-wrapped stats
photo-wrapped analytics --year 2026
photo-wrapped export --format analytics --year 2026
photo-wrapped export --format csv
photo-wrapped export --format json

# 縮圖快取（僅寫入 app cache）與標籤／年度精選照片集
photo-wrapped thumbnails generate
photo-wrapped labels tag <asset_id> "年度代表" --category favorite
photo-wrapped collections create best-2026 --title "2026 年度精選" --year 2026
photo-wrapped collections add best-2026 <asset_id> --title "作品標題" --caption "說明文字"
photo-wrapped collections reorder best-2026 <id1> <id2>
photo-wrapped collections cover best-2026 <id1>

# 成果 1：互動式年度網頁（本機 127.0.0.1 瀏覽器 + 離線靜態封裝）
photo-wrapped serve --year 2026
photo-wrapped web-build --year 2026

# 成果 2：繁體中文 A4 PDF 年度報告
photo-wrapped pdf-build --year 2026 --closing-note "我的 2026 攝影結語"

# 成果 3：年度回顧影片（先低解析度預覽，確認後再正式輸出 1080p）
photo-wrapped video-build best-2026 --year 2026 --aspect 16:9 --fps 24 --preview
photo-wrapped video-build best-2026 --year 2026 --aspect 16:9 --fps 24 --audio "/path/to/licensed.m4a"

# 成果 4：年度精選照片集（copy-only 原始或縮放副本 + manifest）
photo-wrapped collections export best-2026 --mode original
photo-wrapped collections export best-2026 --mode resized --max-edge 2048

# 匯出歷史、線上備份與完整性還原
photo-wrapped exports list
photo-wrapped backup
photo-wrapped restore "/path/to/backup.db"
```

> 預設匯出不包含精確 GPS 與相機序號。如需於本機匯出中包含 GPS，需明確加上 `--include-gps`（已被標記 `--hide-gps` 的素材仍會維持隱藏）。

### 7. 真實 Fujifilm X-M5 RAF / JPEG / MOV 唯讀驗證

請參閱 [docs/REAL_MEDIA_VALIDATION.md](docs/REAL_MEDIA_VALIDATION.md)，使用 `photo-wrapped validate-media` 在不修改、不複製、不寫入 DB 的前提下驗證真實素材 metadata。

---

## 執行測試

```bash
pytest
```

測試分層：
- `tests/safety/`：原始素材唯讀保護（hash／mtime／目錄不變、OS `chmod 0o555/0o444`）、symlink 防越界與防迴圈、未掛載來源保護、不完整目錄遍歷與失敗掃描不誤標 missing、`--dry-run` 無副作用、copy-only staging collision 保護。
- `tests/unit/`：副檔名與 magic signature 檢查、streaming SHA-256、時間戳與時區正規化、ExifTool／FFprobe payload 解析、保守分類規則、SQLite 版本化 migration／自動備份／失敗回滾／integrity-checked restore。
- `tests/integration/`：完整合成素材矩陣（精確重複、同名不同內容、RAW+JPEG、MOV/MP4、XMP/JSON sidecar、中文與 emoji 檔名、損壞檔、不可讀檔）、增量掃描冪等性、檔案變更孤兒清理、人工分類保護、`tool_missing` 重試恢復、Analytics 雙口徑統計、隱私安全匯出與 CLI 端對端流程。

---

## 專案文件

- [docs/IMPLEMENTATION_AUDIT.md](docs/IMPLEMENTATION_AUDIT.md)：Repository 盤點、環境檢查與安全風險稽核
- [docs/ROADMAP.md](docs/ROADMAP.md)：Phase 0–9 完整開發路線圖與完成狀態
- [docs/DATA_DICTIONARY.md](docs/DATA_DICTIONARY.md)：SQLite Schema v3 資料字典、欄位隱私分級與分類規則
- [docs/REAL_MEDIA_VALIDATION.md](docs/REAL_MEDIA_VALIDATION.md)：真實相機／手機素材唯讀驗證流程與記錄
- [docs/UPGRADE_AND_RECOVERY.md](docs/UPGRADE_AND_RECOVERY.md)：資料庫備份、還原與跨版本升級指南
- [docs/RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md)：對照主規格 §22 之發佈前驗收清單
