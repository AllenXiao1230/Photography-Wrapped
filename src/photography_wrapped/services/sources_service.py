"""Shared Source Registry CRUD and strictly read-only source validation service."""

from __future__ import annotations

import json
import os
import plistlib
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from photography_wrapped.config import (
    PLACEHOLDER_MARKER,
    SOURCE_ID_PATTERN,
    ConfigError,
    load_config,
)
from photography_wrapped.db import connect_db, table_exists, upsert_source, utc_now_iso
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.models import VALID_SOURCE_TYPES, SourceConfig

READ_ONLY_GUARANTEE_TEXT = "唯讀掃描：App 不會改名、搬移、刪除或寫入此位置"


def _detect_volume_uuid_readonly(path: Path) -> str | None:
    """Best-effort strictly read-only macOS volume UUID detection (never writes anything)."""
    resolved = path.expanduser().resolve()
    parts = resolved.parts
    if len(parts) < 3 or parts[1] != "Volumes":
        return None
    volume_mount = Path("/Volumes") / parts[2]
    if not volume_mount.exists():
        return None
    try:
        proc = subprocess.run(
            ["/usr/sbin/diskutil", "info", "-plist", str(volume_mount)],
            capture_output=True,
            timeout=3,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            data = plistlib.loads(proc.stdout)
            uuid = data.get("VolumeUUID") or data.get("DiskUUID")
            return str(uuid) if uuid else None
    except Exception:
        return None
    return None


def validate_source_readonly(path_str: str) -> dict[str, Any]:
    """Strictly read-only inspection of path availability, permissions, free space, and sample entries.

    NEVER creates test files, lock files, thumbnails, or modifies any attribute.
    """
    is_placeholder = PLACEHOLDER_MARKER in path_str
    expanded = Path(os.path.expandvars(path_str)).expanduser()
    result: dict[str, Any] = {
        "configured_path": path_str,
        "resolved_path": str(expanded),
        "is_placeholder": is_placeholder,
        "available": False,
        "readable": False,
        "offline": False,
        "free_bytes": None,
        "total_bytes": None,
        "volume_uuid": None,
        "sample_entries_count": 0,
        "read_only_notice": READ_ONLY_GUARANTEE_TEXT,
        "errors": [],
        "warnings": [],
    }

    if path_str.startswith(("immich://", "http://", "https://")):
        result["available"] = True
        result["readable"] = True
        result["offline"] = False
        result["remote_metadata_only"] = True
        result["read_only_notice"] = (
            "遠端純 Metadata 來源（Immich API）：僅擷取 EXIF 與資訊，絕不下載或修改伺服器原檔"
        )
        return result

    if is_placeholder:
        result["warnings"].append("路徑仍為範例 placeholder，請選擇實際資料夾。")
        return result

    if not expanded.exists():
        result["offline"] = True
        result["errors"].append("路徑不存在或外接磁碟尚未掛載（offline）。既有資料庫紀錄將被保留。")
        return result

    if not expanded.is_dir():
        result["errors"].append("指定路徑存在但不是資料夾。")
        return result

    result["available"] = True
    try:
        sample_count = 0
        with os.scandir(expanded) as it:
            for _ in it:
                sample_count += 1
                if sample_count >= 25:
                    break
        result["readable"] = True
        result["sample_entries_count"] = sample_count
    except PermissionError:
        result["errors"].append(
            "沒有此資料夾的讀取權限。請在 macOS 系統設定授權或重新選擇資料夾。"
        )
    except OSError as exc:
        result["errors"].append(f"無法讀取資料夾：{exc}")

    try:
        stv = os.statvfs(expanded)
        result["free_bytes"] = int(stv.f_bavail * stv.f_frsize)
        result["total_bytes"] = int(stv.f_blocks * stv.f_frsize)
    except OSError:
        pass

    result["volume_uuid"] = _detect_volume_uuid_readonly(expanded)
    return result


def _sync_sources_json(db_path: Path, sources_config_path: Path | None) -> None:
    if sources_config_path is None:
        return
    cfg_path = Path(sources_config_path).expanduser()
    existing_data: dict[str, Any] = {}
    if cfg_path.is_file():
        try:
            existing_data = json.loads(cfg_path.read_text(encoding="utf-8"))
        except Exception:
            existing_data = {}

    with connect_db(db_path, read_only=True) as conn:
        rows = conn.execute("SELECT * FROM sources ORDER BY id ASC;").fetchall()

    existing_data.setdefault("database_path", str(Path(db_path).expanduser()))
    existing_data["sources"] = [
        {
            "id": str(r["id"]),
            "name": str(r["name"]),
            "type": str(r["source_type"]),
            "path": str(r["configured_path"]),
            "enabled": bool(r["enabled"]),
            "read_only": True,
            "include_hidden": bool(r["include_hidden"]),
            "follow_symlinks": False,
        }
        for r in rows
    ]

    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".sources_", suffix=".json", dir=str(cfg_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(
            json.dumps(existing_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        os.replace(tmp_path, cfg_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def sync_config_sources_to_db(db_path: Path, sources_config_path: Path) -> int:
    """Import sources from sources.json into SQLite without erasing DB-only sources."""
    cfg = load_config(sources_config_path)
    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)
    now = utc_now_iso()
    with connect_db(resolved_db, read_only=False) as conn:
        for src in cfg.sources:
            upsert_source(conn, src, now=now)
        conn.commit()
    return len(cfg.sources)


def add_or_update_source(
    db_path: Path,
    *,
    source_id: str,
    name: str,
    source_type: str,
    path: str,
    enabled: bool = True,
    include_hidden: bool = False,
    sources_config_path: Path | None = None,
) -> dict[str, Any]:
    """Create or update a read-only source in SQLite (and optionally sources.json)."""
    clean_id = source_id.strip()
    if not clean_id or not SOURCE_ID_PATTERN.match(clean_id):
        raise ConfigError(
            f"來源 ID {clean_id!r} 格式無效：請僅使用英數字、'.'、'_' 或 '-'。"
        )
    clean_name = name.strip()
    if not clean_name:
        raise ConfigError("來源名稱不可為空。")
    if source_type not in VALID_SOURCE_TYPES:
        raise ConfigError(f"不支援的來源類型 {source_type!r}。")
    clean_path = path.strip()
    if not clean_path:
        raise ConfigError("來源路徑不可為空。")

    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)

    validation = validate_source_readonly(clean_path)
    src_cfg = SourceConfig(
        id=clean_id,
        name=clean_name,
        source_type=source_type,
        configured_path=clean_path,
        resolved_path=Path(os.path.expandvars(clean_path)).expanduser(),
        enabled=enabled,
        read_only=True,
        include_hidden=include_hidden,
        follow_symlinks=False,
    )
    now = utc_now_iso()
    with connect_db(resolved_db, read_only=False) as conn:
        upsert_source(conn, src_cfg, now=now)
        if validation.get("volume_uuid"):
            conn.execute(
                "UPDATE sources SET volume_uuid = ?, updated_at = ? WHERE id = ?;",
                (validation["volume_uuid"], now, clean_id),
            )
        conn.commit()
        row = dict(conn.execute("SELECT * FROM sources WHERE id = ?;", (clean_id,)).fetchone())

    _sync_sources_json(resolved_db, sources_config_path)
    row["validation"] = validation
    return row


def set_source_enabled(
    db_path: Path,
    source_id: str,
    enabled: bool,
    *,
    sources_config_path: Path | None = None,
) -> dict[str, Any]:
    """Enable or disable a source WITHOUT deleting any existing SQLite records."""
    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)
    now = utc_now_iso()
    with connect_db(resolved_db, read_only=False) as conn:
        existing = conn.execute("SELECT id FROM sources WHERE id = ?;", (source_id,)).fetchone()
        if existing is None:
            raise ConfigError(f"找不到來源 ID：{source_id!r}")
        conn.execute(
            "UPDATE sources SET enabled = ?, updated_at = ? WHERE id = ?;",
            (1 if enabled else 0, now, source_id),
        )
        conn.commit()
        row = dict(conn.execute("SELECT * FROM sources WHERE id = ?;", (source_id,)).fetchone())
    _sync_sources_json(resolved_db, sources_config_path)
    return row


def get_source_config(db_path: Path, source_id: str) -> SourceConfig:
    """Load a single SourceConfig from SQLite."""
    resolved_db = Path(db_path).expanduser()
    with connect_db(resolved_db, read_only=True) as conn:
        row = conn.execute("SELECT * FROM sources WHERE id = ?;", (source_id,)).fetchone()
    if row is None:
        raise ConfigError(f"找不到來源 ID：{source_id!r}")
    configured = str(row["configured_path"])
    return SourceConfig(
        id=str(row["id"]),
        name=str(row["name"]),
        source_type=str(row["source_type"]),
        configured_path=configured,
        resolved_path=Path(os.path.expandvars(configured)).expanduser(),
        enabled=bool(row["enabled"]),
        read_only=True,
        include_hidden=bool(row["include_hidden"]),
        follow_symlinks=False,
    )


def list_sources_with_status(
    db_path: Path,
    *,
    validate_live: bool = True,
) -> list[dict[str, Any]]:
    """Return all registered sources enriched with live read-only status & scan stats."""
    resolved_db = Path(db_path).expanduser()
    if not resolved_db.exists():
        return []
    with connect_db(resolved_db, read_only=True) as conn:
        if not table_exists(conn, "sources"):
            return []
        rows = conn.execute("SELECT * FROM sources ORDER BY id ASC;").fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            sid = str(r["id"])
            loc_stats = conn.execute(
                """
                SELECT
                    COUNT(CASE WHEN is_available = 1 THEN 1 END) AS available_files,
                    COUNT(CASE WHEN is_available = 0 THEN 1 END) AS missing_files,
                    COUNT(DISTINCT CASE WHEN is_available = 1 THEN asset_id END) AS unique_assets
                FROM file_locations
                WHERE source_id = ?;
                """,
                (sid,),
            ).fetchone()
            last_run = conn.execute(
                """
                SELECT id, status, started_at, finished_at, files_discovered,
                       files_processed, errors_count
                FROM scan_runs
                WHERE source_id = ?
                ORDER BY id DESC LIMIT 1;
                """,
                (sid,),
            ).fetchone()
            pending_errors = 0
            if last_run is not None:
                pending_errors = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM scan_errors WHERE scan_run_id = ? AND retryable = 1;",
                        (int(last_run["id"]),),
                    ).fetchone()[0]
                )
            paused_cp = None
            if table_exists(conn, "scan_checkpoints"):
                cp = conn.execute(
                    """
                    SELECT scan_run_id, state, last_relative_path, files_processed, updated_at
                    FROM scan_checkpoints
                    WHERE source_id = ? AND state = 'paused'
                    ORDER BY updated_at DESC LIMIT 1;
                    """,
                    (sid,),
                ).fetchone()
                paused_cp = dict(cp) if cp else None

            validation = (
                validate_source_readonly(str(r["configured_path"]))
                if validate_live
                else {
                    "available": False,
                    "readable": False,
                    "offline": False,
                    "read_only_notice": READ_ONLY_GUARANTEE_TEXT,
                }
            )
            results.append(
                {
                    "id": sid,
                    "name": str(r["name"]),
                    "source_type": str(r["source_type"]),
                    "configured_path": str(r["configured_path"]),
                    "volume_uuid": validation.get("volume_uuid") or r["volume_uuid"],
                    "enabled": bool(r["enabled"]),
                    "read_only": True,
                    "include_hidden": bool(r["include_hidden"]),
                    "follow_symlinks": False,
                    "available_files": int(loc_stats["available_files"]),
                    "missing_files": int(loc_stats["missing_files"]),
                    "unique_assets": int(loc_stats["unique_assets"]),
                    "pending_retryable_errors": pending_errors,
                    "last_scan_run": dict(last_run) if last_run else None,
                    "paused_checkpoint": paused_cp,
                    "validation": validation,
                }
            )
    return results
