# Photography Wrapped 2026 — Codex 主規格與完整開發計畫（桌面 GUI 核心版）

文件版本：1.1 GUI Core｜日期：2026-12-09｜語言：繁體中文
用途：將本文件交給 Codex，作為產品需求、技術架構、資料模型、開發順序與驗收標準。
核心原則：先交付可操作、可驗證的本機桌面 GUI 與可靠安全的素材索引；年度分析與四種成果必須由同一份 SQLite 資料產生。

**GUI Core Revision：** 圖形桌面介面是第一版必要交付，不是 Scanner 完成後才考慮的選配功能。使用者必須能在 macOS App 內完成來源設定、staging copy、掃描控制、素材瀏覽、重複檢視、年度選片與四項輸出。CLI 僅作開發、自動化及診斷輔助，不能是這些核心工作的唯一入口。

---

# 0. Codex 開工指令

你是本專案的主要工程師。請先檢查 repository 的實際檔案、程式碼、Git 狀態、依賴、資料庫與測試，再依本文件實作。**不要假設既有 MVP 已完全符合規格，也不要直接覆寫可用功能。**

第一個正式產品增量必須同時建立 macOS 桌面 GUI 骨架與安全的 domain service。GUI 使用 PySide6 或同等原生桌面技術，必須可雙擊啟動；不得用只有瀏覽器頁面、靜態 mockup 或 CLI 取代。請從第一個 phase 起，讓 GUI、application service、SQLite migration、測試與文件一起演進。

第一輪必須依序完成：

1. Audit 現有 repository。
2. 建立 `docs/IMPLEMENTATION_AUDIT.md`、`docs/ROADMAP.md`、`docs/DATA_DICTIONARY.md`。
3. 列出安全風險、功能缺口與與本規格不一致處。
4. 補齊原始素材唯讀與資料庫安全測試。
5. 修正 Scanner 核心，再開始擴充功能。

第一輪 GUI 完成門檻：

- App 可在 macOS 開啟並顯示 Dashboard、Sources、Import Staging 與 Scanner 導覽。
- 使用者可透過 Sources GUI 新增與 Validate 唯讀來源，且測試證明來源未被寫入。
- 使用者可透過 Import Staging GUI 預覽、開始、取消及恢復 copy，並看見 manifest 狀態。
- 使用者可透過 Scanner GUI 啟動、暫停、恢復及取消掃描，並看到即時進度與可重試錯誤。
- CLI 只可作為同一 application service 的輔助呼叫；不能被用來宣稱 GUI 已完成。

開發規則：

- 原始素材來源一律唯讀；不得改名、移動、刪除、修改 metadata 或覆寫。
- 匯入 iPhone／Google Photos 一律 copy 至 staging，不得 move。
- 不得自動刪除重複檔；SHA-256 相同只代表內容相同，不代表可刪除副本。
- 不確定的分類、拍攝時間、時區與來源關係必須標記 `unknown`，不可猜測。
- 不得自動上傳照片、呼叫雲端 AI、反向地理編碼 GPS 或部署公開網站。
- 不得將真實使用者照片、資料庫、設定檔、GPS、序號或輸出素材提交至 Git。
- 每個階段完成後執行測試，回報變更檔案、測試結果、限制與下一步。
- 若需求衝突，優先順序：原始素材安全 > 資料正確性 > 可恢復性 > 功能完整度 > 效能 > 視覺效果。
- 不要一次進行大型無法驗證的重構。分階段提交。

---

# 1. 產品概述

## 1.1 目標

建立個人攝影年度回顧系統，將散落在多個裝置與服務的照片、影片與相關素材集中盤點、去重、整理、分析，產生四種成果：

系統的主要使用入口是一個真正可操作的 macOS 桌面 App，而非只提供命令列或輸出後才在瀏覽器查看的報告。App 要讓非技術使用者可安全完成整條工作流，並將任何長時間任務的狀態、錯誤和可恢復性清楚呈現。

1. **互動式年度網頁**：年度統計、時間軸、相機／鏡頭、地點與年度精選。
2. **年度回顧影片**：以照片、影片片段、統計字卡組成可預覽及匯出的影片。
3. **PDF 年度報告**：繁體中文、可保存及列印。
4. **年度精選照片集**：人工挑選、排序、加註說明與匯出。

產品不是單純相簿。核心是先建立可信賴的素材索引與統計資料，再由同一資料來源產生多種成果。

## 1.2 設計原則

- Local-first：掃描、索引、統計與資料庫預設在 Mac 本機完成。
- Read-only source：原始來源只讀。
- Copy-in staging：iPhone 與 Google Photos 匯出資料複製至 staging。
- Single source of truth：SQLite 是素材索引與統計資料的主要來源。
- Reproducible：同一資料與設定應產生可重現結果。
- Auditable：掃描、匯入、錯誤、人工修正與匯出皆留下紀錄。
- Human-in-the-loop：AI／自動分類只能提供候選，關鍵分類與精選由使用者確認。
- Privacy by default：GPS、人物辨識、雲端服務與公開分享預設關閉。

## 1.3 素材範圍

統計範圍涵蓋所有素材，而非只有最終作品：

- 相機 RAW、相機 JPEG、相機影片
- 手機照片與影片
- 編輯後輸出的 JPEG、TIFF、PNG、HEIC 等
- 社群／通訊軟體另存照片與影片
- XMP sidecar、Google Takeout JSON
- 其他可辨識的照片、影片、音訊

**原始檔與成品必須分開統計。** 未能判斷者列為未分類，不可硬塞進原始或成品。

---

# 2. 已確認決策與執行環境

| 項目 | 決策 |
|---|---|
| 主要執行平台 | macOS |
| 資料庫 | SQLite |
| DB 位置 | Mac internal storage |
| Scanner | Python |
| 照片 metadata | ExifTool |
| 影片 metadata | FFprobe（隨 FFmpeg 安裝） |
| 測試 | pytest |
| 來源掃描 | 唯讀 |
| iPhone 匯入 | 匯出後 copy 至 staging |
| Google Photos 匯入 | Google Takeout 解壓後 copy 至 staging |
| 年度統計 | 所有素材 |
| 原始檔／成品 | 分開統計 |
| 主要相機 | Fujifilm X-M5；不可假設全部素材都來自此機身 |

預期來源：

| 來源 | 內容 | 處理方式 |
|---|---|---|
| X-M5 SD Card | RAF、JPG、MOV 等 | 直接唯讀掃描 |
| Mac 本機 | 匯入、編輯、輸出素材 | 指定目錄唯讀掃描 |
| StoreJet 外接硬碟 | 長期保存素材 | 掛載後唯讀掃描 |
| iPhone | HEIC、JPG、MOV、HEVC 等 | 匯出至 staging，再 copy |
| Google Photos | Takeout 媒體與 JSON | 解壓後 copy 至 staging |

路徑必須由使用者在 Mac 上確認，不可猜測磁碟 Volume 名稱。

建議預設路徑：

- DB：`~/Library/Application Support/PhotographyWrapped/photography.db`
- Staging：`~/Pictures/PhotographyWrapped-Staging/`
- Outputs：專案目錄 `outputs/`
- Logs：`~/Library/Logs/PhotographyWrapped/`

以上路徑均需可設定。

---

# 3. 交付範圍

## 3.1 MVP 必須完成

- 可雙擊啟動的 macOS 桌面 GUI App；不依賴 Terminal 才能完成核心工作流
- Dashboard、Sources、Import Staging、Scanner、Library、Duplicates、Insights and Picks、Output Center 八個核心畫面
- GUI 內的來源唯讀提示、權限／可用性驗證、掃描進度、錯誤檢視、Pause、Resume、Cancel 與 Retry
- 多來源設定與驗證
- 遞迴唯讀掃描
- 照片／影片／音訊／sidecar 類型辨識
- SHA-256 串流計算
- 精確去重，同內容多位置保存
- ExifTool／FFprobe metadata 擷取
- metadata 缺失、工具缺失、解析錯誤分開記錄
- 原始／成品／未分類初步分類
- iPhone／Google Photos staging importer
- SQLite 持久化
- CSV、JSON、summary 匯出
- 可重複執行與可恢復掃描
- 單元、整合、安全測試
- 完整安裝與操作文件

## 3.2 完整產品目標

下列桌面 GUI 工作流不是完整產品才做的後續項目；其基礎版本必須隨 MVP 一起交付。後續階段只是在同一個 App 中增加更完整的瀏覽、策展、分析與輸出能力。

- 素材瀏覽器與縮圖
- 精確重複與近似重複分析（分開處理）
- RAW + JPEG 配對
- 原始檔與後製成品關聯
- Google Takeout JSON 配對
- 時間戳／時區正規化
- GPS 地點整理與地圖
- 相機、鏡頭、焦距、曝光參數統計
- 人工標籤、精選集與修正
- 互動式網頁
- PDF 報告
- 年度回顧影片
- 精選照片集輸出
- 備份、還原與版本化輸出

---

# 4. 系統架構

## 4.0 Desktop GUI 為核心控制平面

PySide6 桌面 App 是使用者唯一需要理解的控制平面。GUI 將所有命令交給 application service；Scanner、縮圖、渲染等長時間工作在受控 worker process 執行，再以事件更新 GUI。GUI thread 不可直接做 hash、metadata 擷取或影片渲染，也不可直接共用 worker 的 SQLite connection。

~~~text
macOS Desktop App (PySide6)
  ├── Dashboard / Sources / Import Staging / Scanner
  ├── Library / Duplicates / Insights and Picks / Output Center
  └── Application services and job event stream
          ├── Read-only source validator and scanner workers
          ├── Staging-copy worker and manifest writer
          ├── Metadata, thumbnail, analytics and output workers
          └── SQLite on internal SSD, cache, logs and exports

Read-only sources: X-M5 SD / selected Mac folders / StoreJet
Explicit copy sources: iPhone export / Google Photos Takeout → staging only
~~~

```text
X-M5 SD / Mac / StoreJet / iPhone Export / Google Takeout
                         │
              Source Registry / Importer
                         │
                 File Discovery
                         │
       File Type Detection + SHA-256 + Dedup
                         │
             ExifTool / FFprobe Metadata
                         │
           Normalize + Conservative Classify
                         │
                     SQLite
                         │
                  Analytics Layer
                         │
        ┌────────────────┼────────────────┐
        │                │                │
   Web Wrapped       PDF Report      Video Builder
        │                │                │
        └──────────── Photo Collections ──┘
```

## 4.1 技術選型

核心：

- Python 3.11+（先驗證現有環境相容性）
- Python 3.12 為新開發目標版本；PySide6 為必要的原生 macOS GUI toolkit
- SQLite
- ExifTool
- FFmpeg／FFprobe
- pytest
- Python 標準函式庫優先
- 依賴版本固定，建議使用 lock file
- background worker process 或等效受控 worker，避免掃描、縮圖與渲染阻塞 GUI
- pytest-qt 或等效 GUI 測試工具，用於驗證核心工作流程

GUI 以外的呈現與輸出層：

- Interactive Wrapped：本機靜態 Web 輸出；可評估 React + TypeScript，但不可取代桌面 App
- PDF：HTML/CSS print pipeline 或 Python PDF library，需驗證繁體中文字型
- Video：FFmpeg filter graph／concat pipeline
- Preview：產生 proxy／縮圖至 app cache，不寫入來源目錄

Scanner 正確性仍優先於複雜視覺效果，但不得因此延後桌面 GUI。第一階段應交付精簡但可操作的原生 App shell、Sources、Import Staging 與 Scanner 控制；大型 Interactive Wrapped 視覺模板與影片特效可在可信資料基線後再擴充。

## 4.2 建議 repository 結構

依現有 repository 漸進調整，不要為了符合目錄樹而大規模搬動。

```text
photography-wrapped/
├── README.md
├── pyproject.toml
├── requirements.txt
├── .gitignore
├── config/
│   ├── sources.example.json
│   ├── sources.json
│   └── app.example.toml
├── database/
│   ├── schema.sql
│   └── migrations/
├── src/photography_wrapped/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── config.py
│   ├── db.py
│   ├── models.py
│   ├── logging_config.py
│   ├── ingestion/
│   │   ├── discovery.py
│   │   └── importer.py
│   ├── scanner/
│   │   ├── scanner.py
│   │   ├── hashing.py
│   │   ├── file_types.py
│   │   ├── metadata.py
│   │   ├── exiftool.py
│   │   ├── ffprobe.py
│   │   ├── normalize.py
│   │   └── classify.py
│   ├── analytics/
│   │   ├── summary.py
│   │   ├── timeline.py
│   │   ├── equipment.py
│   │   └── locations.py
│   ├── exports/
│   │   ├── csv_export.py
│   │   ├── json_export.py
│   │   └── report_data.py
│   ├── review/
│   │   ├── labels.py
│   │   ├── collections.py
│   │   └── corrections.py
│   ├── gui/
│   │   ├── main_window.py
│   │   ├── navigation.py
│   │   ├── pages/
│   │   │   ├── dashboard.py
│   │   │   ├── sources.py
│   │   │   ├── staging.py
│   │   │   ├── scanner.py
│   │   │   ├── library.py
│   │   │   ├── duplicates.py
│   │   │   ├── insights.py
│   │   │   └── output_center.py
│   │   ├── widgets/
│   │   ├── dialogs/
│   │   └── viewmodels/
│   ├── workers/
│   │   ├── scan_worker.py
│   │   ├── thumbnail_worker.py
│   │   └── output_worker.py
│   └── web/
├── tests/
│   ├── fixtures/
│   ├── unit/
│   ├── integration/
│   └── safety/
├── docs/
├── scripts/
└── outputs/
```

---

# 5. 來源設定與匯入

## 5.1 Source Registry

每個來源使用穩定 ID，不可只依路徑識別，因為路徑可能改名或掛載點改變。

Sources GUI 必須提供新增、編輯、停用與 Validate 動作，並在每個既有素材來源上顯示「唯讀掃描：App 不會改名、搬移、刪除或寫入此位置」。驗證只能讀取路徑、可用空間、卷宗識別與抽樣檔案資訊；它不得建立測試檔或 lock file。

設定範例：

```json
{
  "database_path": "~/Library/Application Support/PhotographyWrapped/photography.db",
  "staging_path": "~/Pictures/PhotographyWrapped-Staging",
  "output_path": "./outputs",
  "sources": [
    {
      "id": "xm5-sd",
      "name": "X-M5 SD Card",
      "type": "camera_card",
      "path": "/Volumes/REPLACE_WITH_REAL_VOLUME/DCIM",
      "enabled": false,
      "read_only": true,
      "include_hidden": false,
      "follow_symlinks": false
    },
    {
      "id": "mac-library",
      "name": "Mac Photo Library",
      "type": "local_folder",
      "path": "~/Pictures/Photography",
      "enabled": false,
      "read_only": true,
      "include_hidden": false,
      "follow_symlinks": false
    },
    {
      "id": "storejet",
      "name": "StoreJet Archive",
      "type": "external_drive",
      "path": "/Volumes/REPLACE_WITH_REAL_VOLUME",
      "enabled": false,
      "read_only": true,
      "include_hidden": false,
      "follow_symlinks": false
    },
    {
      "id": "iphone-staging",
      "name": "iPhone Import",
      "type": "staging",
      "path": "~/Pictures/PhotographyWrapped-Staging/iPhone",
      "enabled": false,
      "read_only": true,
      "include_hidden": false,
      "follow_symlinks": false
    },
    {
      "id": "google-photos-staging",
      "name": "Google Photos Import",
      "type": "staging",
      "path": "~/Pictures/PhotographyWrapped-Staging/GooglePhotos",
      "enabled": false,
      "read_only": true,
      "include_hidden": false,
      "follow_symlinks": false
    }
  ]
}
```

範例路徑是 placeholder，必須保持 disabled，直到使用者確認真實路徑。

## 5.2 iPhone 匯入

Import Staging GUI 必須在 copy 前顯示來源、目的地、預估檔案數、容量、碰撞策略與 manifest 名稱。只有使用者明確按下 Copy to Staging 才可開始，並必須提供進度、取消與安全續傳。

1. USB 連接 iPhone 與 Mac。
2. 使用 macOS「影像擷取」或可信任工具匯出原始媒體。
3. 優先保留 HEIC／MOV 原始格式，不要自動轉 JPEG／MP4。
4. 將匯出資料 copy 至 `~/Pictures/PhotographyWrapped-Staging/iPhone/`。
5. 建立 manifest，記錄來源、時間、檔案數、大小、hash 與錯誤。
6. 將 staging 目錄加入 Source Registry。

不可在匯入時刪除 iPhone 原始檔。

## 5.3 Google Photos 匯入

Google Photos 的 staging copy 必須使用同一個 GUI 工作流，並保留媒體旁的 JSON sidecar；不得在解壓後來源目錄寫入配對或處理檔案。

1. 使用 Google Takeout 匯出 Google Photos。
2. 解壓至暫存目錄。
3. 保留媒體檔旁 JSON sidecar。
4. copy 至 `~/Pictures/PhotographyWrapped-Staging/GooglePhotos/`。
5. 建立 manifest。
6. Scanner 配對 JSON 與媒體檔，保留原始 JSON 時間欄位。
7. 同名檔、JSON 命名變體或 metadata 不一致時，保留配對依據與信心，不可猜測。

## 5.4 Import Safety

- 預設 copy，不得 move。
- 目的地已有相同 hash：跳過並記錄。
- 同名但 hash 不同：collision error，不覆蓋。
- 可在 copy 後驗證來源與目的地 SHA-256。
- manifest 記錄來源路徑、目的路徑、大小、hash、匯入時間、工具版本。
- Scanner 必須排除 manifest 本身。

---

# 6. 檔案類型與分類

## 6.1 支援格式

照片／影像：

- RAW：RAF、DNG、ARW、CR2、CR3、NEF、NRW、ORF、RW2、PEF、SRW
- Raster：JPG、JPEG、PNG、TIFF、TIF、BMP、GIF、WEBP、HEIC、HEIF、AVIF

影片：

- MOV、MP4、M4V、AVI、MKV、MTS、M2TS、3GP、WEBM

音訊：

- WAV、MP3、M4A、AAC、AIFF、FLAC、OGG

Sidecar：

- XMP、JSON

以副檔名初判，必要時使用 MIME／檔案簽章驗證。副檔名與實際內容不符時記錄異常。Sidecar 不計入照片／影片數，但需建立關聯。

## 6.2 分離媒體類型與編輯狀態

不得將 file type、asset role、edit status 混成單一欄位。

- `media_type`：photo / video / audio / sidecar / unknown
- `file_format`：raf / jpg / mov / heic / ...
- `asset_role`：camera_original / edited_export / phone_original / downloaded_copy / sidecar / unknown
- `edit_status`：original / edited / possibly_edited / unknown
- `classification_method`：rule / metadata / user / ai_suggestion
- `classification_confidence`：0–1 或 null

保守分類規則：

| 條件 | 初步分類 | 原則 |
|---|---|---|
| RAF、ARW、CR3、NEF 等相機 RAW | camera_original 候選 | 仍保留來源與 metadata 證據 |
| RAW + 同名 JPG | 建立候選配對 | 不是重複內容 |
| JPEG | `jpeg_unclassified` | 不可單憑 JPEG 判斷原始／成品 |
| TIFF／PNG | unknown／possibly_edited | 除非有可靠證據 |
| 有編輯軟體輸出 metadata | edited_export 候選 | 記錄判斷依據 |
| iPhone 原生 HEIC | phone_original 候選 | 需來源佐證 |
| 社群下載圖 | downloaded_copy 候選 | 不代表原始拍攝者 |
| XMP／JSON | sidecar | 不計入照片數 |

人工修正優先於自動分類，後續掃描不可覆蓋使用者修正。

---

# 7. 去重與素材關聯

## 7.1 精確去重

使用 SHA-256：

- 相同 SHA-256：同一內容 asset。
- 不同路徑：不同 file location。
- 同名但 hash 不同：不同 asset。
- 不同格式但畫面相同：不是精確重複。

Hash 必須以 chunk streaming 計算，不可將大型影片整個讀入記憶體。

## 7.2 近似重複（後續）

可加入 pHash／dHash，但只用來產生候選：

- 不可自動合併。
- RAW 與 JPEG 可能為同一次拍攝的不同檔案。
- 閾值可設定。
- 必須可人工覆核。

## 7.3 關聯模型

後續建立 `asset_relations`，支援：

- `raw_to_jpeg`
- `original_to_export`
- `video_to_thumbnail`
- `sidecar_for`
- `near_duplicate`
- `user_grouped`

關係應包含判斷方法、信心與人工確認狀態。

---

# 8. Metadata 擷取與正規化

## 8.1 照片 metadata

使用 ExifTool JSON。盡可能擷取：

- DateTimeOriginal、CreateDate、ModifyDate
- OffsetTimeOriginal、SubSecTimeOriginal
- Make、Model、LensMake、LensModel
- FocalLength、FocalLengthIn35mmFormat
- FNumber、ExposureTime、ISO、ExposureCompensation、Flash
- Orientation、ImageWidth、ImageHeight
- GPSLatitude、GPSLongitude
- Software、Artist、Copyright
- SerialNumber（敏感欄位，預設不輸出公開報告）

保留原始 tag、正規化欄位、工具版本、擷取時間與擷取狀態。

## 8.2 影片 metadata

使用 FFprobe JSON，擷取：

- format_name、duration、size、bit_rate
- codec_name、width、height、frame_rate
- pixel_format
- color_space、color_transfer、color_primaries
- audio codec、sample rate、channels
- creation_time
- rotation／display matrix

不可將檔案建立時間直接當成拍攝時間。

## 8.3 時間戳正規化

分開保存：

- `captured_at_raw`
- `captured_at_local`
- `captured_at_utc`
- `captured_at_source`
- `timezone_status`

可信度優先順序：

1. 明確含時區的拍攝時間
2. EXIF DateTimeOriginal + OffsetTimeOriginal
3. Google Takeout JSON 中有時區的時間
4. 其他可信來源時間
5. 檔案系統時間只作 fallback

沒有時區時不可自行推定 UTC，應保留 naive local datetime 並標記 `timezone_status=unknown`。

## 8.4 GPS 隱私

- GPS 原始值可保存在本機 DB。
- 年度報告預設只顯示城市／區域等粗粒度資訊。
- 精確座標預設不出現在公開網頁或影片。
- Reverse geocoding 必須明確啟用並告知第三方資料傳輸。
- 提供匯出時排除 GPS 的選項。

---

# 9. SQLite 資料模型

現有 schema 需先 audit，再透過 migration 漸進擴充。以下是目標模型。

## 9.1 核心表

### `sources`

`id` TEXT PK、`name`、`source_type`、`configured_path`、`volume_uuid`、`enabled`、`created_at`、`updated_at`。

### `scan_runs`

`id` INTEGER PK、`source_id`、`started_at`、`finished_at`、`status`、`files_discovered`、`files_processed`、`assets_created`、`locations_created`、`errors_count`、`scanner_version`、`config_snapshot_json`。

### `media_assets`

每份唯一內容一筆：

`id` INTEGER PK、`sha256` UNIQUE、`media_type`、`file_format`、`file_size`、`width`、`height`、`duration_seconds`、`asset_role`、`edit_status`、`classification_method`、`classification_confidence`、`first_seen_at`、`last_seen_at`、`created_at`、`updated_at`。

### `file_locations`

每個實體路徑一筆：

`id` INTEGER PK、`asset_id` FK、`source_id` FK、`relative_path`、`absolute_path_snapshot`、`file_name`、`extension`、`mtime_ns`、`size_bytes`、`is_available`、`first_seen_at`、`last_seen_at`。

UNIQUE (`source_id`, `relative_path`)。

### `photo_metadata`

`asset_id` PK、`captured_at_raw`、`captured_at_local`、`captured_at_utc`、`captured_at_source`、`timezone_status`、`camera_make`、`camera_model`、`lens_make`、`lens_model`、`focal_length_mm`、`focal_length_35mm_mm`、`aperture`、`shutter_seconds`、`iso`、`exposure_compensation`、`flash_fired`、`orientation`、`gps_latitude`、`gps_longitude`、`software`、`metadata_status`、`metadata_json`。

### `video_metadata`

`asset_id` PK、`captured_at_raw`、`duration_seconds`、`video_codec`、`audio_codec`、`width`、`height`、`frame_rate`、`bit_rate`、`pixel_format`、`color_space`、`color_transfer`、`color_primaries`、`metadata_status`、`metadata_json`。

### `scan_errors`

`id` INTEGER PK、`scan_run_id`、`source_id`、`path`、`stage`、`error_type`、`message`、`created_at`、`retryable`。

## 9.2 GUI 首版必備表

- asset_relations：RAW/JPEG、原始／成品、sidecar、近似重複。
- user_labels、asset_labels：人工標籤。
- collections、collection_items：精選集與排序。
- user_overrides：人工修正，優先於自動推斷。
- thumbnails：proxy／縮圖索引，檔案放 app cache。
- import_batches、import_manifest_entries：staging copy 的來源、檔案、hash、碰撞、進度與恢復狀態。
- scan_checkpoints、job_events：Pause、Resume、Cancel、進度與錯誤在 GUI 中可正確恢復與呈現。
- duplicate_reviews：使用者對相同 SHA-256 群組的檢視狀態；這不是刪除佇列。
- analytics_snapshots：可重現的統計資料快照與 coverage。
- export_runs：網頁、PDF、影片與照片集輸出紀錄、隱私選項、檔案 checksum 與資料快照。

這些不是遙遠的後續資料表。至少 collections、collection_items、user_overrides、import_batches、scan_checkpoints、job_events、duplicate_reviews 和 export_runs 的最小安全版本，必須配合 GUI MVP 以 migration 建立。

## 9.3 Migration 原則

- 明確 schema version。
- migration 前備份 DB。
- 不直接刪除欄位或資料表。
- 每個 migration 有測試。
- 使用 transaction，確保原子性。
- 啟用 SQLite foreign keys 與 busy timeout。
- 常用查詢欄位建立 index。

---

# 10. Scanner Engine

## 10.1 掃描流程

```text
Load Config
  -> Validate Sources
  -> Create Scan Run
  -> Walk Directories (no symlink following)
  -> Filter Hidden / Unsupported / Internal Files
  -> Collect File Stat
  -> Calculate SHA-256
  -> Upsert Asset + File Location
  -> Extract Metadata
  -> Normalize Metadata
  -> Conservative Classification
  -> Commit / Record Errors
  -> Finalize Scan Run
  -> Generate Summary
```

## 10.2 安全要求

- 不跟隨 symlink。
- 排除 `.git`、`.venv`、cache、outputs 等內部目錄，除非明確設定。
- 不修改來源檔案內容、檔名、mtime 或 metadata。
- 不在來源目錄建立 lock、thumbnail、proxy 或 sidecar。
- 不執行刪除、改名、搬移。
- 單一檔案失敗不得中斷整個 scan。
- 掃描中斷可安全重跑。
- 來源不存在／外接磁碟未掛載時，記錄 `source_unavailable`，不可清空舊紀錄。
- 只有來源成功完整掃描後，才可依該次結果更新 `is_available`。

## 10.3 增量掃描

初期可重新 hash 確保正確。後續可用 size、mtime_ns、volume identity 作快速判斷；不能只依檔名判斷未變。提供 `--verify-hashes` 強制重算。

目標命令：

```bash
photo-wrapped scan
photo-wrapped scan --source xm5-sd
photo-wrapped scan --verify-hashes
photo-wrapped scan --retry-errors
photo-wrapped scan --dry-run
```

`--dry-run` 不得修改 DB 或檔案系統。

## 10.4 Metadata 失敗

錯誤分類：

- `tool_missing`
- `unsupported_format`
- `corrupt_file`
- `permission_denied`
- `timeout`
- `metadata_empty`
- `parse_error`
- `source_unavailable`

ExifTool／FFprobe 缺失時仍可建立清冊與 hash。metadata 狀態須可重試，不可因工具缺失永久標記完成。

---

# 11. CLI 規格（輔助工具，不是核心使用入口）

CLI 保留給開發、自動化、測試與診斷。它必須呼叫與 GUI 相同的 application service，不可維護第二套掃描、分類或資料庫規則。使用者不需要透過 CLI 才能新增來源、執行 staging copy、控制掃描、檢視素材、策展或產出四項成果。

目標命令：

```bash
photo-wrapped init
photo-wrapped doctor
photo-wrapped sources list
photo-wrapped sources validate
photo-wrapped import-folder "/path/to/export" --label iPhone
photo-wrapped scan
photo-wrapped scan --source xm5-sd
photo-wrapped scan --verify-hashes
photo-wrapped scan --retry-errors
photo-wrapped status
photo-wrapped stats
photo-wrapped export --format csv
photo-wrapped export --format json
photo-wrapped backup
```

每個命令須提供 `--help`、可讀錯誤訊息、結構化 log、合理 exit code。完整私人路徑只在 verbose mode 顯示。實際參數若與現有 CLI 不同，以實際實作為準並同步更新文件。

---

# 12. 年度統計規格

所有統計由 DB query／analytics layer 產生，不可由前端重新掃描資料夾。

## 12.1 Overview

- 唯一素材數
- 實體檔案位置數
- 照片、影片、音訊、sidecar 數
- RAW、JPEG 數
- 已確認原始檔數
- 已確認成品數
- 未分類數
- 總容量
- 精確重複理論節省空間（只作統計，不代表可刪除）
- metadata 完整率

所有統計同時提供 `unique_assets` 與 `physical_files`，避免副本重複灌水。

## 12.2 Timeline

- 每月拍攝數
- 每週／每日拍攝分布
- 星期幾最常拍攝
- 一天中的拍攝時段
- 活躍拍攝日
- 最密集月份
- 最長連續拍攝日（需定義）
- 各來源時間分布

只有可信拍攝時間納入主要拍攝統計。檔案系統時間另列。

## 12.3 Gear

- 相機型號
- 鏡頭型號
- 焦距分布
- 光圈分布
- 快門速度分布
- ISO 分布
- 閃光燈使用比例
- RAW／JPEG 比例

必須顯示 metadata 覆蓋率。

## 12.4 Location

- GPS 可用素材數與覆蓋率
- 地點聚集區
- 城市／區域統計
- 地圖視覺化

精確 GPS 預設只在本機顯示，匯出報告預設粗粒度化。

## 12.5 Selected Works

- 人工精選數
- 標籤分布
- 主題／專案分類
- 精選照片時間分布
- 設備資訊
- 年度代表作

「最佳照片」以人工選擇為主，AI 只能作候選排序輔助。

---

# 13. 四種年度成果

本章描述由桌面 App 的 Output Center 控制與產生的四項成果。互動式網頁是其中一項本機輸出，不是替代 Sources、Scanner、Library 或 Picks 的產品 UI。

## 13.1 互動式網頁

本機產生與瀏覽，預設不部署公開網站。

頁面：

1. Cover：年度標題、代表照片、使用者可編輯的年度描述。
2. Overview：照片／影片數、RAW／成品／未分類、容量、活躍日。
3. Timeline：月份拍攝量，點擊月份查看素材。
4. Gear：機身、鏡頭、焦距、光圈、快門、ISO。
5. Places：地圖與區域統計，GPS 隱私控制。
6. Selected Works：年度精選、排序與說明。
7. Data Quality：未分類、metadata 缺失、重複檔案與統計口徑。

互動：月份、素材類型、原始／成品、相機／鏡頭篩選；點擊統計可 drill down；切換 unique assets／physical files。

## 13.2 PDF 年度報告

章節：

1. 封面
2. 年度總覽
3. 年度時間軸
4. 相機與鏡頭分析
5. 拍攝習慣
6. 地點分析（粗粒度）
7. 年度精選作品
8. 資料品質與未分類說明
9. 使用者自訂結語

要求：繁體中文正常顯示、字型嵌入或穩定可用、圖表不裁切、照片解析度與 PDF 體積平衡、可選 A4、記錄 export run。

## 13.3 年度回顧影片

流程：

1. 使用者建立精選清單。
2. 產生 proxy／預覽。
3. 設定畫面比例、長度、節奏、轉場、字體與音樂。
4. FFmpeg 產生影片。
5. 先輸出低解析度 preview。
6. 最終輸出後記錄設定、版本與素材清單。

可設定：

- 16:9、9:16、1:1
- 1080p 起步
- 24／25／30 fps
- 照片顯示時間
- Ken Burns pan／zoom
- 淡入淡出
- 年度統計字卡
- 月份章節
- 片尾精選名單

音樂只可使用使用者提供且有權使用的音檔或明確授權素材。

## 13.4 年度精選照片集

- 從素材庫挑選照片
- 多個 collection
- 拖曳排序
- 設封面
- 標題、日期、地點（可隱藏）、說明
- 設定是否加入 PDF／影片
- 匯出清單與照片副本

匯出複製照片至輸出資料夾，不可移動或修改原始照片。可選原始解析度或指定尺寸副本。

---

# 14. 使用者工作流程與桌面 GUI

本章定義第一版必須可實際使用的 macOS 桌面 App，而不是線框圖或未來願景。所有核心動作都應在 GUI 中完成；CLI 只提供同一服務層的輔助入口。

## 14.1 導覽與 Dashboard

App 使用固定側欄：Dashboard、Sources、Import Staging、Scanner、Library、Duplicates、Insights and Picks、Output Center、Settings。頁面名稱與圖示需一致，正在執行的工作應有全域狀態列，讓使用者即使切換頁面仍可看到掃描或輸出的進度。

Dashboard 必須顯示：

- 年度唯一素材、實體檔案位置、原始／成品／未分類、總容量。
- 每個來源的可用性、上次成功掃描時間與待處理錯誤。
- 正在進行的 staging copy、掃描或輸出工作，以及 Pause、Resume、Cancel 的入口。
- metadata coverage、日期 coverage、未確認重複群組與未分類數。
- 四項年度輸出的最近一次產生時間、狀態與開啟位置。

空資料庫必須有清楚的引導狀態：先新增來源，再掃描；不能顯示看似真實的假統計。

## 14.2 首次啟動與 Sources 工作流

1. Welcome 說明所有資料預設留在本機，SQLite、cache、staging 與輸出皆在應用程式自有目錄。
2. App 檢查 Python runtime、ExifTool、FFmpeg 與可用空間，將缺少的工具以可理解的訊息列出。
3. 使用者在 Sources 新增來源，選擇 camera card、Mac folder、external drive 或 staging import 類型。
4. 每個來源列顯示根目錄、卷宗識別、是否掛載、可讀狀態、上次 scan 與唯讀標示。
5. 使用者按 Validate 後，App 只檢查路徑與讀取能力；不建立檔案、不寫入 metadata、不更新來源內容。
6. 權限不足時，提供重新選擇資料夾的動作與原因說明，而不是嘗試擴張未取得授權的檔案存取。

Sources 頁面必須允許停用來源，但停用不可刪除既有 SQLite 紀錄。外接硬碟未掛載時要標示 offline，不能將其中所有 location 直接當作 missing。

## 14.3 Import Staging 工作流

1. 使用者選擇已由影像擷取匯出的 iPhone 資料夾，或已解壓的 Google Takeout 資料夾。
2. GUI 先進行唯讀 preview，列出可複製媒體、sidecar、總檔案數、容量與會發生的 collision。
3. 使用者選定 App staging 目的地並明確按 Copy to Staging。
4. Copy 期間顯示檔案數、位元組、速度、剩餘估計、目前檔案與錯誤；使用者可取消。
5. 每個已完成項目更新 manifest。中斷後，使用者可選擇 Resume 或只清除 App 自己建立的不完整 staging batch。
6. 完成後可直接將該 staging source 加入 Scanner queue。

同名但不同 hash 必須停止該項並顯示 collision；同 hash 可跳過並記錄。GUI 不得提供 move 或 delete 原始匯出資料夾的功能。

## 14.4 Scanner 工作流

1. Scanner 顯示可選來源、上次 scan、來源是否可用與推薦的增量或完整掃描選項。
2. 使用者選擇來源並按 Start Scan，App 為每個來源建立獨立 scan run。
3. 掃描中即時顯示 discovered、hashed、metadata parsed、indexed、skipped、failed、bytes read 與估計剩餘時間。
4. Pause 必須在安全的檔案邊界寫 checkpoint；Resume 從 checkpoint 繼續；Cancel 保留已完成的交易並標示該 scan run 為 cancelled。
5. 錯誤面板能依 source、stage、retryable 與錯誤類型篩選；重新掛載外接磁碟後可 Retry failed items。
6. 完成畫面列出新增 asset、既有重複內容、metadata 缺失、分類不確定和下一步建議。

掃描不能卡住 GUI。使用者可以在掃描期間檢視既有 Library 與 Dashboard；任何尚未完成的數字須標明為進行中。

## 14.5 Library、Inspector 與 Duplicates 工作流

Library 同時提供縮圖格狀與清單模式。每筆素材至少顯示縮圖、檔名、媒體與格式、拍攝時間及可信度、相機／鏡頭、尺寸或時長、大小、原始／成品／未分類、來源數、簡短 hash、metadata 狀態與標籤。

篩選必須包含年份／月份、媒體類型、格式、分類、相機／鏡頭、來源、metadata 狀態、是否精選及是否有多個實體副本。Inspector 顯示完整 metadata、分類理由、使用者覆寫、所有 location、scan run 與日期來源。

Duplicates 頁面依 SHA-256 group 顯示相同內容的多個 location。使用者可以標記已檢視或待處理，也可以在 Finder 開啟位置或複製路徑；不得提供自動或一鍵刪除。

## 14.6 Insights、年度 Picks 與 Output Center 工作流

Insights 用 SQLite analytics snapshot 顯示月度節奏、相機、鏡頭、焦距、曝光、位置摘要、原始與成品比例與資料完整度。每張圖都要能 drill down 到對應 Library 篩選，並顯示其統計口徑與排除項目。

使用者可由 Library 或 Insights 加入 2026 Picks，設定順序、標題、說明、封面、主題與是否可公開。Picks 只寫入 SQLite，不改寫來源檔案。

Output Center 是四項成果的唯一發動處，必須：

1. 選擇 analytics snapshot、精選集合、範本與隱私選項。
2. 在開始前顯示要使用的素材數、缺漏、GPS 及路徑揭露設定。
3. 顯示互動式 Wrapped、PDF、年度影片和精選照片集各自的進度、錯誤、取消與完成檔案。
4. 為每個 output run 保存資料快照、設定、隱私選項、檔案 checksum 與可開啟的本機位置。

## 14.7 GUI 可用性與安全互動要求

- 所有破壞性或可能清理資料的動作只限 App 自有 staging、cache 或 output，且須先顯示精確路徑與二次確認。
- 原始來源上的動作一律以唯讀呈現；Finder 開啟或複製路徑可用，Rename、Move、Delete 一律不可用。
- 長工作使用非阻塞進度、可取消按鈕與可讀錯誤，不以無回應視窗或 terminal log 取代。
- 深色與淺色模式、鍵盤導覽、焦點順序、文字對比與長檔名截斷要列入 GUI 測試。
- UI 所有數字都需可追溯到 scan run、analytics snapshot 或 output run，不使用不可解釋的快取數字。

---

# 15. 隱私、安全與資料保護

不可違反：

- 不修改原始素材。
- 不自動刪除重複檔。
- 不自動上傳照片。
- 不自動公開報告。
- log 不記錄不必要的 GPS、序號或完整私人路徑。
- `sources.json`、DB、輸出照片、縮圖、cache 不提交 Git。

預設關閉：

- GPS 公開
- 相機序號匯出
- 人臉辨識
- 雲端 AI
- Reverse geocoding
- 非 localhost 網站服務
- 自動部署／分享

SQLite 備份：

- 使用 SQLite backup API 或安全 checkpoint，不可在寫入中直接複製可能不完整的 DB。
- schema migration 前備份。
- 可保留最近 N 份。
- 還原前執行 integrity check。
- 備份路徑由使用者設定。

---

# 16. 效能與可靠性

- Hash 使用 chunk streaming。
- 大型影片 metadata 擷取設 timeout。
- DB 批次 transaction。
- 單一檔案失敗不終止全體掃描。
- 掃描可中斷與重跑。
- 顯示 discovered／processed／success／failed 進度。
- 記憶體使用不可隨檔案總數線性成長。
- 縮圖與 proxy 使用 cache。
- 常用查詢建立 index。
- 匯出採分批處理。
- 重要工作記錄開始、結束與結果。

---

# 17. 測試與驗收

## 17.1 Unit Tests

- 副檔名／媒體類型辨識
- SHA-256
- 相同內容去重
- 不同內容不合併
- 路徑正規化
- 時間戳正規化
- 分類規則
- JSON sidecar 配對
- CSV／JSON 匯出
- DB migration

## 17.2 Integration Fixtures

建立合成資料夾，包含：

- 相同內容不同路徑的 JPEG
- 同名不同內容照片
- RAW + JPEG 候選配對
- MOV／MP4
- XMP
- Google Takeout JSON
- hidden file
- symlink
- 不可讀檔案
- 損壞媒體檔
- 中文、空格、emoji 檔名
- 特殊字元路徑

測試不得依賴使用者真實照片。

## 17.3 Safety Tests

必須驗證：

- 掃描前後來源 hash 不變。
- 掃描前後來源 mtime 不變。
- 掃描不新增來源目錄檔案。
- 不刪除、不移動、不改名來源檔。
- symlink 不造成越界掃描。
- 未掛載磁碟不清除舊 DB 紀錄。
- Import collision 不覆蓋既有檔案。
- dry-run 不改變 DB 與檔案系統。
- 失敗 scan 不會將整個來源標記 missing。

## 17.4 Scanner 與資料安全 Acceptance Criteria

1. 乾淨 macOS 環境可依 README 安裝。
2. `doctor` 可檢查必要工具與版本。
3. 可設定多來源並逐一驗證。
4. 可唯讀掃描測試資料夾。
5. 相同 hash 只建立一個 asset，保留所有 locations。
6. 至少用一組真實 Fujifilm RAF/JPEG 與一組真實 MOV 驗證 metadata；若缺真實檔，明確標示未完成，不可用 fixture 冒充。
7. ExifTool／FFprobe 缺失時仍可建立清冊。
8. 可匯出 CSV、JSON、summary。
9. 重複掃描不產生重複 DB 記錄。
10. Safety tests 全部通過。
11. 文件完整。
12. 所有限制清楚列出。

## 17.5 GUI Core Acceptance Criteria

1. 乾淨 Apple Silicon macOS 環境可雙擊啟動 App；核心流程不依賴 Terminal 或瀏覽器。
2. Dashboard、Sources、Import Staging、Scanner、Library、Duplicates、Insights and Picks、Output Center 均有可操作的第一版畫面。
3. Sources GUI 可以新增、Validate、停用來源，並顯示唯讀與 offline 狀態；來源驗證不建立任何來源檔案。
4. Import Staging GUI 可以 preview、copy、cancel、resume，且 manifest 可證明來源未被 move 或改寫。
5. Scanner GUI 能 Start、Pause、Resume、Cancel 與 Retry failed items；長時間 hash 或 metadata 工作不凍結視窗。
6. Library Inspector 可顯示 metadata、分類理由、locations 與 scan run；Duplicates 只提供檢視、標記、開啟位置與複製路徑。
7. Insights 可 drill down 到 Library；Picks 的排序、文字與公開設定在 App 重啟後仍保留。
8. Output Center 可由 GUI 建立四項 output run，顯示隱私設定、進度、錯誤、完成路徑與 checksum。
9. pytest-qt 或等效 GUI 測試須涵蓋上述工作流和禁用的來源寫入動作。
10. Interactive Wrapped 只能被驗收為一項輸出；它不計作桌面 GUI 的替代品。

---

# 18. Roadmap

GUI 是跨 phase 的必要主線：每個 phase 都需交付對應畫面、application service、migration、測試與文件。不得先完成純 CLI Scanner，再將桌面 App 無限期延後。

## Phase 0 — Repository Audit 與安全基線

- [ ] 確認桌面 GUI 技術、App data path、worker process 與 macOS 封裝策略
- [ ] 建立 GUI workflow 文件、資料流圖與來源寫入防護測試
- [ ] Audit repository、程式、測試與 DB
- [ ] 檢查唯讀、symlink、hidden file 行為
- [ ] 檢查 source unavailable 行為
- [ ] 建立 `IMPLEMENTATION_AUDIT.md`
- [ ] 建立 `ROADMAP.md`
- [ ] 建立 `DATA_DICTIONARY.md`
- [ ] 補齊 Safety Tests

完成條件：安全風險列出，來源唯讀測試通過。

## Phase 1 — GUI Shell、Sources、Staging 與 Scanner MVP

- [ ] 可啟動的 PySide6 App、側欄導覽、Dashboard 空狀態與全域 job status
- [ ] Sources GUI：新增、Validate、停用、offline 與唯讀狀態
- [ ] Import Staging GUI：preview、copy、manifest、cancel、resume 與 collision 顯示
- [ ] Scanner GUI：來源選取、即時進度、Pause、Resume、Cancel、Retry 與錯誤面板
- [ ] Source Registry／validation
- [ ] File discovery／type detection
- [ ] SHA-256／exact dedup
- [ ] File location tracking
- [ ] ExifTool integration
- [ ] FFprobe integration
- [ ] Metadata status／error handling
- [ ] CSV／JSON export
- [ ] doctor／status／stats
- [ ] 單元與整合測試

完成條件：使用者可完全透過 GUI 設定來源、執行 staging copy 與控制掃描；可掃描合成素材與少量真實測試素材。

## Phase 2 — 匯入與 metadata 正規化

- [ ] 將 iPhone 與 Google Photos staging workflow 與 GUI manifest／恢復狀態整合
- [ ] 在 GUI 顯示 metadata、時間來源、缺失與可重試錯誤
- [ ] Staging importer
- [ ] Manifest／collision protection
- [ ] Google Takeout JSON pairing
- [ ] iPhone metadata mapping
- [ ] Timestamp／timezone normalization
- [ ] GPS extraction
- [ ] Metadata provenance
- [ ] User overrides 基礎

完成條件：匯入可追溯、不覆蓋，metadata 可查證。

## Phase 3 — 分類與關聯

- [ ] Library 基礎版：縮圖、清單、篩選、Inspector、分類覆寫與來源 location
- [ ] Duplicates 基礎版：SHA-256 群組、人工檢視、開啟 Finder、禁止刪除
- [ ] Conservative classification
- [ ] JPEG unclassified policy
- [ ] RAW/JPEG pairing
- [ ] Original/export relation
- [ ] Sidecar relation
- [ ] Manual correction
- [ ] Confidence／audit trail

完成條件：未知素材不誤分類，人工修正不被覆蓋，且使用者可在 GUI 查出判斷依據與全部 location。

## Phase 4 — Analytics Engine

- [ ] Insights GUI：overview、timeline、gear、location、coverage 與 drill-down
- [ ] Picks GUI：加入／移除、排序、標題、說明、封面與公開設定
- [ ] Overview metrics
- [ ] Monthly timeline
- [ ] Capture date distribution
- [ ] Camera／lens statistics
- [ ] Exposure statistics
- [ ] GPS／location statistics
- [ ] Original vs edited
- [ ] Metadata coverage／data quality
- [ ] Versioned analytics snapshot

完成條件：統計可追溯至 DB query，口徑與缺漏清楚，且從 Insights 可回到對應的 Library 素材。

## Phase 5 — Desktop Library 與年度精選管理完善

- [ ] Thumbnail／proxy generation
- [ ] Asset browser
- [ ] Filters／sorting
- [ ] Labels／collections
- [ ] Manual classification
- [ ] RAW/JPEG relation UI
- [ ] Preview
- [ ] Local-only privacy controls

完成條件：可在桌面 App 建立、排序、註記與儲存人工年度精選清單。

## Phase 6 — Interactive Web Wrapped 輸出（不是產品控制 UI）

- [ ] Output Center 中的 Wrapped 設定、隱私預覽、進度、取消、完成與開啟位置
- [ ] Cover／Overview
- [ ] Timeline
- [ ] Gear
- [ ] Places
- [ ] Selected Works
- [ ] Drill-down filters
- [ ] Data methodology notes
- [ ] Local hosting／static export

完成條件：所有頁面使用同一 analytics data，不自行掃描素材。

## Phase 7 — PDF Report 輸出

- [ ] Output Center 中的 PDF 預覽設定、資料品質提示與 output run 歷程
- [ ] Report template
- [ ] 繁體中文字型驗證
- [ ] Charts／photo layout
- [ ] Privacy options
- [ ] Export history
- [ ] PDF integrity tests

完成條件：繁體中文、圖片與圖表正常。

## Phase 8 — Annual Video 輸出

- [ ] Output Center 中的影片設定、低解析度 preview、render progress、取消與錯誤恢復
- [ ] Selection-to-timeline
- [ ] Proxy generation
- [ ] Template system
- [ ] FFmpeg render pipeline
- [ ] Transitions／motion
- [ ] Titles／statistics
- [ ] Audio track support
- [ ] Preview／final render
- [ ] Render logs／recovery

完成條件：可由精選清單輸出完整且可重現的影片。

## Phase 9 — Packaging、Backup、Release

- [ ] 可雙擊啟動的 macOS App bundle 與乾淨帳號 smoke test
- [ ] One-command setup
- [ ] App packaging strategy
- [ ] Backup／restore
- [ ] Upgrade／migration guide
- [ ] Diagnostics
- [ ] Release checklist
- [ ] Versioned exports
- [ ] User documentation

完成條件：乾淨環境可雙擊啟動 App，並以 GUI 完成來源設定、掃描、分析、四項輸出與還原。

---

# 19. 第一輪 Codex 任務拆解

請按順序完成：

### Task 1 — Audit

檢查 repository，建立：
- `docs/IMPLEMENTATION_AUDIT.md`
- `docs/ROADMAP.md`
- `docs/DATA_DICTIONARY.md`

### Task 2 — GUI Foundation（required）

- 建立可啟動的 PySide6 App、導航、Dashboard 空狀態與 job status。
- 實作 Sources、Import Staging 與 Scanner 的第一版 GUI 工作流。
- 將 GUI 動作接到同一 application service，不可只呼叫 shell command 或 duplicate business rules。
- 用 GUI 測試驗證來源唯讀、copy manifest、掃描 Pause／Resume／Cancel 與錯誤呈現。

### Task 3 — Safety Baseline

- 補齊唯讀測試。
- 來源不存在時不清除既有資料。
- 只有完整成功掃描後才更新 missing 狀態。
- symlink 不得越界。
- Import collision 不覆蓋檔案。

### Task 4 — Scanner Correctness

- 檢查 SHA-256 streaming。
- 檢查 duplicate asset／file location 關係。
- 檢查檔案內容變更後舊 asset 清理。
- metadata error 可重試。
- JPEG 不可直接判定原始或成品。

### Task 5 — Database Migration

- 建立 schema version。
- 安全升級現有 DB。
- 新增欄位以 migration 實作。
- 寫 migration tests。

### Task 6 — Real Media Validation

- 提供使用者自行提供 RAF、JPEG、MOV 的測試流程。
- 驗證 ExifTool／FFprobe。
- 只讀取 metadata，不複製或修改測試來源。
- 若缺真實素材，列為未完成，不得以 fixture 冒充。

### Task 7 — Analytics Foundation

- 建立統一 analytics query layer。
- 分開 unique assets 與 physical locations。
- 加入原始／成品／未分類統計。
- 加入 metadata coverage。
- 輸出 JSON analytics snapshot。

---

# 20. CLI 輔助使用流程（目標）

本節只供開發、測試、自動化與診斷。一般使用者的來源設定、staging copy、掃描控制、素材瀏覽、選片與四項輸出，必須能以第 14 章的桌面 GUI 完成。

安裝：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[test]"
brew install exiftool ffmpeg
```

初始化：

```bash
photo-wrapped init
photo-wrapped doctor
```

設定：

```bash
cp config/sources.example.json config/sources.json
```

編輯 `sources.json`，填入實際路徑，確認後才啟用。

匯入：

```bash
photo-wrapped import-folder "/path/to/iphone-export" --label iPhone
photo-wrapped import-folder "/path/to/google-takeout" --label GooglePhotos
```

掃描：

```bash
photo-wrapped sources validate
photo-wrapped scan --dry-run
photo-wrapped scan
```

查看與匯出：

```bash
photo-wrapped status
photo-wrapped stats
photo-wrapped export --format csv
photo-wrapped export --format json
```

CLI 實際參數若與現有程式不同，以實作為準，並同步更新 README 與本文件。

---

# 21. 現有 Scanner MVP 交接資訊

以下為先前建立與測試過的 MVP 基線。Codex 必須重新檢查程式與 repository，不可只依賴本段。

已知曾存在／驗證：

- Python + SQLite Scanner MVP
- `config/sources.json` 與範例設定
- SQLite schema
- Recursive directory scan
- 不跟隨 symlink
- 隱藏檔預設排除
- SHA-256 精確去重
- 同內容多路徑記錄
- ExifTool／FFprobe metadata 程式架構
- iPhone／Google Photos staging copy importer
- Import manifest
- CSV／JSON／summary export
- pytest 曾通過 `5 passed`
- 合成素材 smoke test 曾驗證 4 個 file locations、3 個 unique assets（其中兩個 JPEG 內容相同）

已知限制／需重新確認：

1. 測試以合成資料為主，未代表真實 X-M5 RAF／MOV 整合完成。
2. 目前可能每次重新 hash 所有支援媒體，增量掃描待實作。
3. `is_available` 更新需檢查，避免未掛載磁碟時誤標 missing。
4. JPEG 刻意分類為 `jpeg_unclassified`，應保留保守原則。
5. Google Takeout JSON 配對尚未完整驗證。
6. 時間戳正規化與時區處理待完善。
7. pHash、RAW/JPEG 關聯、Lightroom Catalog、GPS reverse geocoding、AI 選片尚未實作。
8. ExifTool／FFprobe 缺失時重試流程需確認。
9. schema migration versioning 需實際檢查。
10. 現有 CLI 命令可能與本文件範例不同，以程式碼為準。

---

# 22. Definition of Done

每項功能完成前必須符合：

- [ ] 需求與輸入／輸出明確
- [ ] 有錯誤處理與恢復策略
- [ ] 有 unit tests
- [ ] 涉及檔案系統時有 safety tests
- [ ] 涉及 DB 時有 migration／transaction tests
- [ ] 文件更新
- [ ] 不修改原始素材
- [ ] 不洩漏私人 metadata
- [ ] 測試可重現
- [ ] 已知限制已記錄
- [ ] 對應的桌面 GUI 工作流可實際操作，不以 CLI 或靜態畫面代替
- [ ] 長時間 GUI 工作可呈現進度、錯誤、取消與恢復策略

Release 前：

- [ ] 乾淨 macOS 安裝成功
- [ ] 真實 X-M5 RAF/JPEG/MOV metadata 驗證成功，或明確標示未完成
- [ ] iPhone staging 匯入成功
- [ ] Google Takeout 匯入與 JSON 配對成功
- [ ] SQLite integrity check 通過
- [ ] macOS App 可雙擊開啟，八個核心 GUI 頁面與測試流程通過
- [ ] 全部測試通過
- [ ] 原始素材安全測試通過
- [ ] Web、PDF、Video、Photo Collection 均由同一 DB 產生
- [ ] 備份與還原驗證成功
- [ ] 輸出可追溯至 export run 與資料版本

---

# 23. 最終成功標準

使用者最終能夠：

0. 在不使用 Terminal 的情況下，透過 macOS 桌面 App 完成來源設定、staging copy、掃描控制、素材檢視、年度選片與四項輸出。
1. 將 X-M5 SD 卡、Mac、StoreJet、iPhone、Google Photos 納入同一索引。
2. 區分唯一素材數與實體副本數。
3. 分辨已確認原始檔、成品與未分類素材。
4. 查詢拍攝時間、相機、鏡頭、焦距、曝光與地點。
5. 人工修正分類、建立標籤與挑選年度代表作。
6. 產生互動式網頁、PDF、年度影片與精選照片集。
7. 保有所有原始照片與影片完整性。
8. 可備份、還原並跨版本延續資料庫。

**第一優先不是只做出漂亮的 Wrapped 或 CLI Scanner，而是交付安全可用的桌面 App、正確的素材索引、可信的統計與完整受保護的原始檔。**
