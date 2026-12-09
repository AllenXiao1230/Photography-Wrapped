# Photography Wrapped 2026 — Release Checklist（對照主規格 v1.1 GUI Core §22）

更新日期：2026-12-09

## 程式碼、Desktop GUI 與安全驗收（已完成自動化驗證）

- [x] 原生 macOS PySide6 桌面 App（`photo-wrapped-gui`）與可雙擊 Apple Silicon `.app` bundle（`./scripts/build_macos_app.sh` → `dist/Photography Wrapped 2026.app`，通過 `--smoke-test` 乾淨啟動與全 9 頁切換驗證）
- [x] 九大桌面核心畫面與全域任務狀態列（Dashboard 空資料庫零假數字、Sources 唯讀管理、Import Staging copy-only 預覽／取消／續傳／安全清理、Scanner Pause／Resume／Cancel 與可篩選錯誤重試、Library 格狀／清單與 Inspector 覆寫／關聯、Duplicates 人工檢視且無刪除按鈕、Insights drill-down 與 2026 Picks 重啟持久、Output Center 四項成果與隱私預覽、Settings 路徑／Doctor／Backup／Restore／深淺色主題）
- [x] 獨立背景 `spawn` Worker 進程與隔離 SQLite 連線，GUI 主執行緒不阻塞
- [x] 一鍵 macOS 安裝腳本（`scripts/setup_macos.sh`）與 `.venv`（Python 3.14.6、PySide6 6.11.1、PyInstaller 6.19.0）
- [x] `photo-wrapped doctor` 與 GUI Settings 內建 Doctor 檢查 macOS、Python、PySide6、SQLite、ExifTool、FFprobe、FFmpeg、`sips`、PDF headless browser、DB 完整性與 App 自有目錄可寫性
- [x] SQLite `PRAGMA foreign_keys = ON`、`busy_timeout`、`WAL`、`synchronous = FULL`、版本化遷移（Schema v1 → v2 → v3 → v4）與失敗交易回滾
- [x] SQLite online `backup` / `restore` 與 `PRAGMA integrity_check` 驗證通過（CLI + GUI Settings 雙驗證）
- [x] 原始素材唯讀保護與全域禁用來源寫入斷言全數通過（hash／mtime／目錄樹不變、OS `chmod 0o555/0o444`、symlink 隔離、未掛載來源保護、不完整遍歷／暫停／取消／失敗掃描不誤標 missing、`--dry-run` 無副作用、全 9 頁無任何原始素材改名／搬移／刪除按鈕）
- [x] Copy-only staging importer（read-only preview、manifest、hash 去重、collision 不覆蓋、pause/cancel/resume、`import_batches`／`import_runs` 記錄與安全清理）測試通過
- [x] Google Takeout JSON 多命名變體配對、歧義拒絕、provenance 與優先權測試通過
- [x] iPhone QuickTime `creationdate` 時區、`ISO6709` GPS、`ContentIdentifier` Live Photo 配對測試通過
- [x] 保守分類（`jpeg_unclassified`）、`user_overrides` 稽核軌跡與 `hide_gps` 強制隱藏保護測試通過
- [x] 四種年度成果皆可由 GUI Output Center（及 CLI）從同一 SQLite DB 與統一 Phase 4 Analytics Snapshot 產出，並寫入 `export_runs`（含 `analytics_sha256` 與 `output_checksum_sha256`）：
  - [x] 互動式年度網頁（離線 bundle + `127.0.0.1` 本機伺服器，拒絕非 localhost 綁定）
  - [x] 繁體中文 A4 PDF 年度報告（9 大章節、內嵌 SVG 圖表、`%PDF-`／`%%EOF` 完整性驗證）
  - [x] 年度回顧影片（FFmpeg 16:9 / 9:16 / 1:1、24/25/30 fps、Ken Burns、月份章節、預覽與 1080p、選用合法音軌、render manifest／log 與 FFprobe 驗證）
  - [x] 年度精選照片集（copy-only 原始／縮放副本匯出 + manifest，拒絕輸出至來源目錄）

## 待使用者以真實素材執行的最終 Release 前項目

- [ ] **真實 Fujifilm X-M5 RAF / JPEG / MOV 唯讀驗證**（見 `docs/REAL_MEDIA_VALIDATION.md`，可於桌面 App Sources/Scanner 或 `photo-wrapped validate-media` 實測）
- [ ] **真實 iPhone 匯出檔 copy-only staging 實測**（於桌面 App Import Staging 頁或 `photo-wrapped import-folder ... --label iPhone`）
- [ ] **真實 Google Takeout 解壓目錄 staging 實測與 JSON 配對檢查**（於桌面 App Import Staging + Scanner 或 `photo-wrapped import-folder ... --label GooglePhotos`）
- [ ] **確認真實來源路徑並初始化 Git repository**（確認 `git status` 不含任何照片、DB、設定、`dist/` 或輸出檔）
