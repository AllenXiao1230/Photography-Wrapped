# 真實素材 Metadata 唯讀驗證指南（Phase 1 / Task 5）

- **目前驗證狀態**：**尚未完成（PENDING — 等待使用者於本機以真實素材執行）**
- **說明**：依據主規格 §17.4 #6 與 §19 Task 5，本專案測試套件僅使用合成 fixtures，**不得以合成測試冒充真實 Fujifilm X-M5 RAF / JPEG / MOV 整合驗證**。

---

## 驗證目標

在**不複製、不修改、不移動、不寫入資料庫**的前提下，確認本機 ExifTool 與 FFprobe 能夠正確讀取並正規化：

1. 至少 1 個真實 Fujifilm X-M5 **RAF** 檔
2. 至少 1 個真實 Fujifilm X-M5 **JPEG** 檔
3. 至少 1 個真實 **MOV** 影片檔（相機或 iPhone）

---

## 前置檢查

1. 確認 ExifTool 與 FFprobe 已安裝：
   ```bash
   source .venv/bin/activate
   photo-wrapped doctor
   ```
   > 若 `ffprobe` 顯示 `WARNING: Not found`，請先執行 `brew install ffmpeg` 再驗證影片檔。

---

## 唯讀驗證步驟

針對你挑選的測試檔案（位於唯讀來源或測試拷貝目錄）執行：

```bash
photo-wrapped validate-media \
  "/path/to/real/DSCF0001.RAF" \
  "/path/to/real/DSCF0001.JPG" \
  "/path/to/real/DSCF0001.MOV"
```

`validate-media` 會對每個檔案依序執行：

1. 記錄讀取前的 `size`、`mtime_ns` 與 streaming `SHA-256`。
2. 檢查副檔名與檔案標頭（magic signature）。
3. 以唯讀參數呼叫 ExifTool（照片）或 FFprobe（影片），並正規化拍攝時間、時區狀態、機身／鏡頭／曝光／視訊編碼欄位。
4. 重新核對 `size`、`mtime_ns` 與 `SHA-256`，輸出 `"read_only_verified": true`。
5. 僅輸出非敏感摘要（不輸出完整 GPS 座標、不輸出相機序號 `SerialNumber`、不寫入任何檔案或資料庫）。

---

## 預期驗收條件

- [ ] **RAF 驗證**：`file_format == "raf"`、`signature_ok == true`、`read_only_verified == true`、`metadata.metadata_status == "ok"`、`camera_model` 正確顯示機身型號、`captured_at_local` 與 `timezone_status` 正確。
- [ ] **JPEG 驗證**：`file_format == "jpg"`、`signature_ok == true`、`read_only_verified == true`、`metadata.metadata_status == "ok"`。
- [ ] **MOV 驗證**：已安裝 `ffprobe`，`file_format == "mov"`、`signature_ok == true`、`read_only_verified == true`、`metadata.metadata_status == "ok"`、`duration_seconds` / `video_codec` / `width` / `height` / `frame_rate` 正常擷取。

---

## 驗證紀錄（待使用者填寫或回報）

| 素材類型 | 測試日期 | 工具與版本 | `read_only_verified` | `metadata_status` | 備註 |
|---|---|---|---|---|---|
| Fujifilm X-M5 RAF | *未執行* | ExifTool 13.55 | - | - | 待使用者提供本機真實檔執行 |
| Fujifilm X-M5 JPEG | *未執行* | ExifTool 13.55 | - | - | 待使用者提供本機真實檔執行 |
| Real MOV 影片 | *未執行* | FFprobe 9.1（已安裝就緒） | - | - | 待使用者提供本機真實檔執行 |
