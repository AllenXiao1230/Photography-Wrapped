# 資料庫備份、還原與跨版本升級指南（Phase 9）

- **適用版本**：Photography Wrapped 2026（Schema v3）
- **資料庫引擎**：SQLite 3（WAL 模式、`PRAGMA foreign_keys = ON`、`PRAGMA synchronous = FULL`）

---

## 1. 安全備份原則

**嚴禁**在程式寫入期間直接以 `cp` 或 Finder 複製正在開啟的 `.db` 檔案（WAL 模式下可能遺漏 `-wal` 內容導致損毀）。

請一律使用內建的線上備份指令（底層採用 SQLite `sqlite3.Connection.backup()` API 並自動執行 `PRAGMA integrity_check`）：

```bash
source .venv/bin/activate
photo-wrapped backup
# 或指定備份目錄與保留份數
photo-wrapped backup --dest "/path/to/backups" --keep 10
```

---

## 2. 安全還原流程

`photo-wrapped restore` 會依序執行：

1. 對指定備份檔執行 `PRAGMA integrity_check`（若備份檔損毀則直接拒絕還原）。
2. 若目標資料庫已存在，先自動建立一份 `*_pre_restore_*.db` 安全備份。
3. 使用 SQLite online `backup()` API 寫入目標資料庫。
4. 還原後再次執行 `PRAGMA integrity_check` 確認資料庫健康。

```bash
photo-wrapped restore "/path/to/backups/photography_manual_20261209T150000Z.db"
photo-wrapped doctor
```

---

## 3. 跨版本 Schema 升級規則

1. 所有結構變更一律以 `database/migrations/NNNN_*.sql` 增量實作，絕不直接刪除舊表或舊欄位。
2. 執行 `photo-wrapped init` 或 `photo-wrapped scan` 時，Migration 引擎會先比對 `schema_migrations` 的 SHA-256 校驗碼，確認既有遷移未被竄改。
3. 若偵測到既有非空資料庫需要升級，系統會先自動建立 `*_pre_migration_*.db` 線上備份，再以 `BEGIN IMMEDIATE ... COMMIT` 單一交易套用遷移；若任一語句失敗則自動 `ROLLBACK` 維持原版本。
4. 升級完成後建議執行：
   ```bash
   photo-wrapped doctor
   photo-wrapped status
   ```
