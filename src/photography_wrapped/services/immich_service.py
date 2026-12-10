"""Shared Immich Read-Only API -> Local Staging service (Tailscale, self-signed HTTPS, Cloudflare)."""

from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from photography_wrapped import __version__
from photography_wrapped.db import connect_db, table_exists, upsert_source, utc_now_iso
from photography_wrapped.ingestion.immich_client import (
    ImmichClientError,
    ImmichConnectionConfig,
    ImmichReadOnlyClient,
)
from photography_wrapped.ingestion.importer import ImportSafetyError, _sanitize_label
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.models import (
    PhotoMetadataRecord,
    SourceConfig,
    VideoMetadataRecord,
)
from photography_wrapped.review.labels import tag_asset
from photography_wrapped.scanner.classify import classify_asset
from photography_wrapped.scanner.file_types import detect_file_type_by_name
from photography_wrapped.scanner.hashing import sha256_file
from photography_wrapped.scanner.normalize import normalize_timestamp
from photography_wrapped.workers.job_control import JobController, JobEvent, record_job_event

SAFE_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def save_immich_config(config_path: Path, cfg: ImmichConnectionConfig) -> Path:
    """Persist Immich connection settings locally with strict owner-only permissions (0600)."""
    target = Path(config_path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".immich_cfg_", suffix=".json", dir=str(target.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        tmp_path.write_text(
            json.dumps(cfg.to_worker_dict(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, target)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return target


def load_immich_config(config_path: Path) -> ImmichConnectionConfig | None:
    """Load saved Immich connection settings if present."""
    target = Path(config_path).expanduser()
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("base_url"):
            return None
        return ImmichConnectionConfig.from_dict(data)
    except Exception:
        return None


def test_immich_connection(cfg: ImmichConnectionConfig) -> dict[str, Any]:
    client = ImmichReadOnlyClient(cfg)
    return client.test_connection()


test_immich_connection.__test__ = False  # type: ignore[attr-defined]


def list_immich_albums(cfg: ImmichConnectionConfig) -> list[dict[str, Any]]:
    client = ImmichReadOnlyClient(cfg)
    return client.list_albums()


def _sanitize_filename(name: str, fallback_id: str, media_type: str) -> str:
    clean = SAFE_NAME_RE.sub("_", Path(name).name).strip(" .")
    if not clean:
        ext = ".mp4" if media_type == "video" else ".jpg"
        clean = f"immich_{fallback_id[:12]}{ext}"
    return clean


def _extract_year_month(asset: dict[str, Any]) -> tuple[str, str]:
    raw = str(
        asset.get("localDateTime")
        or (asset.get("exifInfo") or {}).get("dateTimeOriginal")
        or asset.get("fileCreatedAt")
        or ""
    )
    m = re.match(r"^(\d{4})[-:](\d{2})", raw)
    if m:
        return m.group(1), m.group(2)
    return "unknown_year", "unknown_month"


def _estimate_asset_size(asset: dict[str, Any]) -> int:
    exif = asset.get("exifInfo") or {}
    val = exif.get("fileSizeInByte")
    if isinstance(val, (int, float)) and val > 0:
        return int(val)
    return 0


def _collect_album_map(
    client: ImmichReadOnlyClient,
    *,
    album_id: str | None,
    include_album_tags: bool,
) -> dict[str, list[str]]:
    """Map Immich asset_id -> list of album names (read-only)."""
    if not include_album_tags:
        return {}
    mapping: dict[str, list[str]] = {}
    if album_id:
        alb = client.get_album(album_id)
        name = str(alb.get("albumName") or "").strip()
        if name:
            for a in alb.get("assets") or []:
                if isinstance(a, dict) and a.get("id"):
                    mapping.setdefault(str(a["id"]), []).append(name)
        return mapping

    try:
        albums = client.list_albums()
    except ImmichClientError:
        return {}
    for alb_summary in albums:
        if alb_summary.get("assetCount", 0) <= 0:
            continue
        try:
            detail = client.get_album(alb_summary["id"])
        except ImmichClientError:
            continue
        name = str(detail.get("albumName") or alb_summary["albumName"]).strip()
        if not name:
            continue
        for a in detail.get("assets") or []:
            if isinstance(a, dict) and a.get("id"):
                lst = mapping.setdefault(str(a["id"]), [])
                if name not in lst:
                    lst.append(name)
    return mapping


def preview_immich_import(
    cfg: ImmichConnectionConfig,
    staging_root: Path,
    *,
    label: str = "Immich_2026",
    year: int | None = 2026,
    album_id: str | None = None,
    favorites_only: bool = False,
    include_videos: bool = True,
    include_album_tags: bool = True,
) -> dict[str, Any]:
    """Strictly read-only preview of an Immich API staging import (writes zero files)."""
    safe_label = _sanitize_label(label)
    dest_root = Path(staging_root).expanduser().resolve() / safe_label

    client = ImmichReadOnlyClient(cfg)
    assets = client.search_assets(
        year=year,
        album_id=album_id,
        favorites_only=favorites_only,
        include_videos=include_videos,
    )
    album_map = _collect_album_map(
        client, album_id=album_id, include_album_tags=include_album_tags
    )

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    manifest_name = f"import_manifest_immich_{stamp}.json"

    used_rel_paths: set[str] = set()
    entries: list[dict[str, Any]] = []
    photos_count = 0
    videos_count = 0
    favorites_count = 0
    existing_on_disk = 0
    total_estimated_bytes = 0

    for asset in assets:
        aid = str(asset["id"])
        atype = str(asset.get("type") or "IMAGE").upper()
        media_type = "video" if atype == "VIDEO" else "photo"
        if media_type == "video":
            videos_count += 1
        else:
            photos_count += 1
        is_fav = bool(asset.get("isFavorite"))
        if is_fav:
            favorites_count += 1

        size_est = _estimate_asset_size(asset)
        total_estimated_bytes += size_est

        yr, mo = _extract_year_month(asset)
        orig_name = _sanitize_filename(
            str(asset.get("originalFileName") or ""), aid, media_type
        )
        rel_path = f"{yr}/{mo}/{orig_name}"
        if rel_path.lower() in used_rel_paths:
            p_obj = Path(orig_name)
            rel_path = f"{yr}/{mo}/{p_obj.stem}_{aid[:8]}{p_obj.suffix}"
        used_rel_paths.add(rel_path.lower())

        dest_file = dest_root / Path(*rel_path.split("/"))
        already_exists = dest_file.exists()
        if already_exists:
            existing_on_disk += 1

        entries.append(
            {
                "immich_asset_id": aid,
                "relative_path": rel_path,
                "source_path": f"immich://{aid}",
                "destination_path": str(dest_file),
                "size_bytes": size_est,
                "media_type": media_type,
                "original_file_name": str(asset.get("originalFileName") or orig_name),
                "local_date_time": asset.get("localDateTime") or asset.get("fileCreatedAt"),
                "is_favorite": is_fav,
                "albums": album_map.get(aid, []),
                "already_exists_on_disk": already_exists,
            }
        )

    return {
        "source_kind": "immich_api",
        "label": safe_label,
        "source_root": f"immich://{cfg.sanitized_host()}",
        "destination_root": str(dest_root),
        "manifest_name": manifest_name,
        "connection": cfg.to_safe_dict(),
        "filters": {
            "year": year,
            "album_id": album_id,
            "favorites_only": favorites_only,
            "include_videos": include_videos,
            "include_album_tags": include_album_tags,
        },
        "files_total": len(entries),
        "photos_count": photos_count,
        "videos_count": videos_count,
        "favorites_count": favorites_count,
        "existing_on_disk": existing_on_disk,
        "bytes_total": total_estimated_bytes,
        "collision_policy": "同名且 SHA-256 相同 → 跳過；同名但 SHA-256 不同 → 記錄 collision 絕不覆蓋",
        "entries": entries,
    }


def _write_immich_batch_manifest(
    conn: Any,
    batch_row: dict[str, Any],
    *,
    immich_meta: dict[str, Any] | None = None,
) -> str:
    dest_root = Path(batch_row["destination_root"])
    dest_root.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(batch_row["manifest_path"])

    # Preserve existing immich_meta block when updating progress incrementally
    if immich_meta is None and manifest_path.is_file():
        try:
            old = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(old, dict):
                immich_meta = old.get("immich_metadata")
        except Exception:
            immich_meta = None

    entries = [
        dict(r)
        for r in conn.execute(
            """
            SELECT relative_path, source_path, destination_path, size_bytes,
                   source_sha256, existing_sha256, status, error_message, updated_at
            FROM import_manifest_entries
            WHERE batch_id = ?
            ORDER BY id ASC;
            """,
            (int(batch_row["id"]),),
        ).fetchall()
    ]
    payload = {
        "manifest_version": 2,
        "source_kind": "immich_api",
        "batch_id": int(batch_row["id"]),
        "tool_name": "photography-wrapped",
        "tool_version": __version__,
        "updated_at": utc_now_iso(),
        "label": batch_row["label"],
        "source_root": batch_row["source_root"],
        "destination_root": batch_row["destination_root"],
        "verify_sha256": bool(batch_row["verify_sha256"]),
        "status": batch_row["status"],
        "summary": {
            "files_total": int(batch_row["files_total"]),
            "files_copied": int(batch_row["files_copied"]),
            "files_skipped": int(batch_row["files_skipped"]),
            "collisions": int(batch_row["collisions"]),
            "errors": int(batch_row["errors"]),
            "bytes_total": int(batch_row["bytes_total"]),
            "bytes_copied": int(batch_row["bytes_copied"]),
        },
        "immich_metadata": immich_meta or {},
        "entries": entries,
    }
    fd, tmp_name = tempfile.mkstemp(prefix=".manifest_", suffix=".json", dir=str(dest_root))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        os.replace(tmp_path, manifest_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return str(manifest_path)


def create_immich_staging_batch(
    db_path: Path,
    cfg: ImmichConnectionConfig,
    staging_root: Path,
    *,
    label: str = "Immich_2026",
    year: int | None = 2026,
    album_id: str | None = None,
    favorites_only: bool = False,
    include_videos: bool = True,
    include_album_tags: bool = True,
) -> dict[str, Any]:
    """Create a persisted Immich staging batch in SQLite (`import_batches` + `import_manifest_entries`)."""
    preview = preview_immich_import(
        cfg,
        staging_root,
        label=label,
        year=year,
        album_id=album_id,
        favorites_only=favorites_only,
        include_videos=include_videos,
        include_album_tags=include_album_tags,
    )
    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)
    now = utc_now_iso()
    manifest_path = str(Path(preview["destination_root"]) / preview["manifest_name"])

    immich_meta = {
        "connection": preview["connection"],
        "filters": preview["filters"],
        "assets_by_relative_path": {
            ent["relative_path"]: {
                "immich_asset_id": ent["immich_asset_id"],
                "original_file_name": ent["original_file_name"],
                "local_date_time": ent["local_date_time"],
                "is_favorite": ent["is_favorite"],
                "albums": ent["albums"],
                "media_type": ent["media_type"],
            }
            for ent in preview["entries"]
        },
    }

    with connect_db(resolved_db, read_only=False) as conn:
        cur = conn.execute(
            """
            INSERT INTO import_batches (
                label, source_root, destination_root, manifest_path, status,
                files_total, files_copied, files_skipped, collisions, errors,
                bytes_total, bytes_copied, verify_sha256, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'previewed', ?, 0, 0, 0, 0, ?, 0, 1, ?, ?);
            """,
            (
                preview["label"],
                preview["source_root"],
                preview["destination_root"],
                manifest_path,
                preview["files_total"],
                preview["bytes_total"],
                now,
                now,
            ),
        )
        batch_id = int(cur.lastrowid)
        for ent in preview["entries"]:
            conn.execute(
                """
                INSERT INTO import_manifest_entries (
                    batch_id, relative_path, source_path, destination_path,
                    size_bytes, source_sha256, existing_sha256, status, updated_at
                )
                VALUES (?, ?, ?, ?, ?, NULL, NULL, 'pending', ?);
                """,
                (
                    batch_id,
                    ent["relative_path"],
                    ent["source_path"],
                    ent["destination_path"],
                    ent["size_bytes"],
                    now,
                ),
            )
        record_job_event(
            conn,
            job_type="import_staging",
            job_ref_id=batch_id,
            event_type="previewed",
            message=f"Previewed {preview['files_total']} Immich assets for staging '{preview['label']}'",
            payload={"files_total": preview["files_total"], "bytes_total": preview["bytes_total"]},
        )
        conn.commit()
        batch_row = dict(
            conn.execute("SELECT * FROM import_batches WHERE id = ?;", (batch_id,)).fetchone()
        )
        _write_immich_batch_manifest(conn, batch_row, immich_meta=immich_meta)

    preview["batch_id"] = batch_id
    preview["manifest_path"] = manifest_path
    return preview


def execute_immich_staging_batch(
    db_path: Path,
    batch_id: int,
    cfg: ImmichConnectionConfig,
    *,
    retry_errors: bool = False,
    control: JobController | None = None,
) -> dict[str, Any]:
    """Download or resume an Immich staging batch (strictly read-only on server, collision-safe locally)."""
    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)
    client = ImmichReadOnlyClient(cfg)
    start_ts = time.monotonic()

    with connect_db(resolved_db, read_only=False) as conn:
        row = conn.execute("SELECT * FROM import_batches WHERE id = ?;", (batch_id,)).fetchone()
        if row is None:
            raise ImportSafetyError(f"找不到 Immich staging batch #{batch_id}")
        batch = dict(row)
        if not str(batch["source_root"]).startswith("immich://"):
            raise ImportSafetyError(f"批次 #{batch_id} 不是 Immich API 匯入批次。")
        if batch["status"] == "cleaned_up":
            raise ImportSafetyError(f"批次 #{batch_id} 已被清除，無法恢復。")

        dest_root = Path(batch["destination_root"])
        dest_root.mkdir(parents=True, exist_ok=True)

        if retry_errors:
            # Reset errored entries back to pending and adjust error counter accurately
            err_reset = conn.execute(
                """
                UPDATE import_manifest_entries
                SET status = 'pending', error_message = NULL, updated_at = ?
                WHERE batch_id = ? AND status = 'error';
                """,
                (utc_now_iso(), batch_id),
            ).rowcount
            if err_reset > 0:
                conn.execute(
                    "UPDATE import_batches SET errors = MAX(0, errors - ?), updated_at = ? WHERE id = ?;",
                    (err_reset, utc_now_iso(), batch_id),
                )

        conn.execute(
            "UPDATE import_batches SET status = 'running', updated_at = ? WHERE id = ?;",
            (utc_now_iso(), batch_id),
        )
        record_job_event(
            conn,
            job_type="import_staging",
            job_ref_id=batch_id,
            event_type="started",
            message=f"Starting/resuming Immich staging batch #{batch_id} ({batch['label']})",
        )
        conn.commit()

        pending_rows = conn.execute(
            """
            SELECT * FROM import_manifest_entries
            WHERE batch_id = ? AND status = 'pending'
            ORDER BY id ASC;
            """,
            (batch_id,),
        ).fetchall()

        bytes_this_run = 0
        was_cancelled = False
        was_paused = False

        for entry in pending_rows:
            if control is not None:
                if control.is_cancelled():
                    was_cancelled = True
                    break
                if control.is_paused():
                    was_paused = True
                    break

            entry_id = int(entry["id"])
            rel_path = str(entry["relative_path"])
            src_uri = str(entry["source_path"])
            asset_id = src_uri.removeprefix("immich://")
            dest_file = Path(entry["destination_path"])
            now = utc_now_iso()

            dest_file.parent.mkdir(parents=True, exist_ok=True)
            tmp_path: Path | None = None
            try:
                fd, tmp_name = tempfile.mkstemp(
                    prefix=f".{dest_file.name}.", suffix=".pwtmp", dir=str(dest_file.parent)
                )
                os.close(fd)
                tmp_path = Path(tmp_name)

                dl_bytes, dl_sha = client.download_original_to_path(
                    asset_id,
                    tmp_path,
                    cancel_check=(control.is_cancelled if control is not None else None),
                )

                if dest_file.exists():
                    if dest_file.is_symlink() or dest_file.is_dir():
                        tmp_path.unlink(missing_ok=True)
                        tmp_path = None
                        conn.execute(
                            """
                            UPDATE import_manifest_entries
                            SET source_sha256 = ?, size_bytes = ?, status = 'collision',
                                error_message = 'destination_is_not_regular_file', updated_at = ?
                            WHERE id = ?;
                            """,
                            (dl_sha, dl_bytes, now, entry_id),
                        )
                        conn.execute(
                            "UPDATE import_batches SET collisions = collisions + 1, updated_at = ? WHERE id = ?;",
                            (now, batch_id),
                        )
                    else:
                        existing_sha = sha256_file(dest_file)
                        tmp_path.unlink(missing_ok=True)
                        tmp_path = None
                        if existing_sha == dl_sha:
                            conn.execute(
                                """
                                UPDATE import_manifest_entries
                                SET source_sha256 = ?, existing_sha256 = ?, size_bytes = ?,
                                    status = 'skipped_duplicate', updated_at = ?
                                WHERE id = ?;
                                """,
                                (dl_sha, existing_sha, dl_bytes, now, entry_id),
                            )
                            conn.execute(
                                "UPDATE import_batches SET files_skipped = files_skipped + 1, updated_at = ? WHERE id = ?;",
                                (now, batch_id),
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE import_manifest_entries
                                SET source_sha256 = ?, existing_sha256 = ?, size_bytes = ?,
                                    status = 'collision',
                                    error_message = 'destination_exists_with_different_sha256',
                                    updated_at = ?
                                WHERE id = ?;
                                """,
                                (dl_sha, existing_sha, dl_bytes, now, entry_id),
                            )
                            conn.execute(
                                "UPDATE import_batches SET collisions = collisions + 1, updated_at = ? WHERE id = ?;",
                                (now, batch_id),
                            )
                else:
                    os.replace(tmp_path, dest_file)
                    tmp_path = None
                    bytes_this_run += dl_bytes
                    conn.execute(
                        """
                        UPDATE import_manifest_entries
                        SET source_sha256 = ?, size_bytes = ?, status = 'copied', updated_at = ?
                        WHERE id = ?;
                        """,
                        (dl_sha, dl_bytes, now, entry_id),
                    )
                    conn.execute(
                        """
                        UPDATE import_batches
                        SET files_copied = files_copied + 1,
                            bytes_copied = bytes_copied + ?,
                            updated_at = ?
                        WHERE id = ?;
                        """,
                        (dl_bytes, now, batch_id),
                    )
                conn.commit()
            except InterruptedError:
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
                was_cancelled = True
                break
            except Exception as exc:
                if tmp_path is not None:
                    tmp_path.unlink(missing_ok=True)
                conn.execute(
                    """
                    UPDATE import_manifest_entries
                    SET status = 'error', error_message = ?, updated_at = ?
                    WHERE id = ?;
                    """,
                    (str(exc)[:1000], now, entry_id),
                )
                conn.execute(
                    "UPDATE import_batches SET errors = errors + 1, updated_at = ? WHERE id = ?;",
                    (now, batch_id),
                )
                conn.commit()

            cur_batch = dict(
                conn.execute("SELECT * FROM import_batches WHERE id = ?;", (batch_id,)).fetchone()
            )
            _write_immich_batch_manifest(conn, cur_batch)
            if control is not None:
                elapsed = max(0.001, time.monotonic() - start_ts)
                speed_bps = bytes_this_run / elapsed
                done_files = (
                    int(cur_batch["files_copied"])
                    + int(cur_batch["files_skipped"])
                    + int(cur_batch["collisions"])
                    + int(cur_batch["errors"])
                )
                rem_bytes = max(0, int(cur_batch["bytes_total"]) - int(cur_batch["bytes_copied"]))
                eta = (rem_bytes / speed_bps) if speed_bps > 1 else None
                control.emit(
                    JobEvent(
                        job_type="import_staging",
                        job_ref_id=batch_id,
                        event_type="progress",
                        message=f"Downloading from Immich: {rel_path}",
                        payload={
                            "batch_id": batch_id,
                            "current_file": rel_path,
                            "files_done": done_files,
                            "files_total": int(cur_batch["files_total"]),
                            "files_copied": int(cur_batch["files_copied"]),
                            "files_skipped": int(cur_batch["files_skipped"]),
                            "collisions": int(cur_batch["collisions"]),
                            "errors": int(cur_batch["errors"]),
                            "bytes_copied": int(cur_batch["bytes_copied"]),
                            "bytes_total": int(cur_batch["bytes_total"]),
                            "speed_bps": round(speed_bps, 1),
                            "eta_seconds": round(eta, 1) if eta is not None else None,
                        },
                    )
                )

        # Finalize batch state
        final_batch = dict(
            conn.execute("SELECT * FROM import_batches WHERE id = ?;", (batch_id,)).fetchone()
        )
        now = utc_now_iso()
        if was_cancelled:
            final_status = "cancelled"
            finished_at = now
        elif was_paused:
            final_status = "paused"
            finished_at = None
        elif int(final_batch["errors"]) > 0:
            final_status = "completed_with_errors"
            finished_at = now
        elif int(final_batch["collisions"]) > 0:
            final_status = "completed_with_collisions"
            finished_at = now
        else:
            final_status = "completed"
            finished_at = now

        conn.execute(
            """
            UPDATE import_batches
            SET status = ?, updated_at = ?, finished_at = ?
            WHERE id = ?;
            """,
            (final_status, now, finished_at, batch_id),
        )
        final_batch["status"] = final_status
        final_batch["finished_at"] = finished_at
        _write_immich_batch_manifest(conn, final_batch)

        if final_status in ("completed", "completed_with_collisions", "completed_with_errors"):
            conn.execute(
                """
                INSERT INTO import_runs (
                    label, source_root, destination_root, manifest_path, imported_at,
                    verify_sha256, files_scanned, files_copied, files_skipped_duplicate,
                    collisions, errors, total_bytes_copied, tool_version, status
                )
                VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    final_batch["label"],
                    final_batch["source_root"],
                    final_batch["destination_root"],
                    final_batch["manifest_path"],
                    now,
                    int(final_batch["files_total"]),
                    int(final_batch["files_copied"]),
                    int(final_batch["files_skipped"]),
                    int(final_batch["collisions"]),
                    int(final_batch["errors"]),
                    int(final_batch["bytes_copied"]),
                    __version__,
                    final_status,
                ),
            )

        record_job_event(
            conn,
            job_type="import_staging",
            job_ref_id=batch_id,
            event_type=final_status,
            message=f"Immich staging batch #{batch_id} finished: {final_status}",
            payload={
                "files_copied": int(final_batch["files_copied"]),
                "collisions": int(final_batch["collisions"]),
                "errors": int(final_batch["errors"]),
            },
        )
        conn.commit()

        if control is not None:
            control.emit(
                JobEvent(
                    job_type="import_staging",
                    job_ref_id=batch_id,
                    event_type=final_status,
                    message=f"Immich staging batch #{batch_id}: {final_status}",
                    payload=final_batch,
                )
            )
        return final_batch


def apply_immich_labels_for_batch(
    db_path: Path,
    batch_id: int,
    *,
    tag_favorites: bool = True,
    tag_albums: bool = True,
) -> dict[str, Any]:
    """Attach Immich Favorites & Album names as SQLite `user_labels` onto scanned assets via SHA-256."""
    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)

    with connect_db(resolved_db, read_only=True) as conn:
        row = conn.execute("SELECT * FROM import_batches WHERE id = ?;", (batch_id,)).fetchone()
        if row is None:
            raise ImportSafetyError(f"找不到 staging batch #{batch_id}")
        manifest_path = Path(str(row["manifest_path"] or ""))
        if not manifest_path.is_file():
            raise ImportSafetyError(f"找不到批次 #{batch_id} 的 Immich manifest 檔：{manifest_path}")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assets_meta = (manifest.get("immich_metadata") or {}).get("assets_by_relative_path") or {}

        entries = conn.execute(
            """
            SELECT relative_path, source_sha256, status
            FROM import_manifest_entries
            WHERE batch_id = ? AND source_sha256 IS NOT NULL
              AND status IN ('copied', 'skipped_duplicate');
            """,
            (batch_id,),
        ).fetchall()

        sha_to_asset_id: dict[str, int] = {}
        shas = sorted({str(e["source_sha256"]) for e in entries if e["source_sha256"]})
        if shas and table_exists(conn, "media_assets"):
            ph = ",".join("?" for _ in shas)
            for ar in conn.execute(
                f"SELECT id, sha256 FROM media_assets WHERE sha256 IN ({ph});", shas
            ).fetchall():
                sha_to_asset_id[str(ar["sha256"])] = int(ar["id"])

    matched_assets = 0
    unmatched_assets = 0
    favorites_tagged = 0
    album_tags_applied = 0

    for ent in entries:
        sha = str(ent["source_sha256"])
        aid = sha_to_asset_id.get(sha)
        if aid is None:
            unmatched_assets += 1
            continue
        matched_assets += 1
        meta = assets_meta.get(str(ent["relative_path"])) or {}
        if tag_favorites and meta.get("is_favorite"):
            tag_asset(resolved_db, aid, "Immich:Favorite", category="favorite")
            favorites_tagged += 1
        if tag_albums:
            for album_name in meta.get("albums") or []:
                clean_alb = str(album_name).strip()
                if clean_alb:
                    tag_asset(resolved_db, aid, f"Immich:{clean_alb}", category="theme")
                    album_tags_applied += 1

    return {
        "batch_id": batch_id,
        "matched_assets": matched_assets,
        "unmatched_assets": unmatched_assets,
        "favorites_tagged": favorites_tagged,
        "album_tags_applied": album_tags_applied,
    }


def _parse_immich_content_key(raw_checksum: Any, asset_id: str) -> str:
    """Build deterministic content dedup key from Immich base64 SHA-1 checksum without downloading media."""
    if isinstance(raw_checksum, str) and raw_checksum.strip():
        s = raw_checksum.strip()
        try:
            decoded = base64.b64decode(s, validate=True)
            if decoded:
                return f"immich:sha1:{decoded.hex()}"
        except Exception:
            if re.fullmatch(r"[0-9a-fA-F]{40,64}", s):
                return f"immich:hash:{s.lower()}"
    return f"immich:id:{asset_id}"


def _parse_exposure_seconds(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw) if float(raw) > 0 else None
    text = str(raw).strip()
    if not text:
        return None
    if "/" in text:
        parts = text.split("/", 1)
        try:
            num = float(parts[0].strip())
            den = float(parts[1].strip())
            if den > 0 and num > 0:
                return num / den
        except ValueError:
            return None
    try:
        val = float(text)
        return val if val > 0 else None
    except ValueError:
        return None


def _parse_immich_duration(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if val > 0 else None
    text = str(raw).strip()
    if not text or text == "0:00:00.00000" or text == "0:00:00.000":
        return None
    parts = text.split(":")
    try:
        if len(parts) == 3:
            total = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
            return total if total > 0 else None
        if len(parts) == 2:
            total = int(parts[0]) * 60 + float(parts[1])
            return total if total > 0 else None
        val = float(text)
        return val if val > 0 else None
    except ValueError:
        return None


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _safe_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(round(float(val)))
    except (TypeError, ValueError):
        return None


def sync_immich_metadata_only(
    db_path: Path,
    cfg: ImmichConnectionConfig,
    *,
    source_id: str = "immich-metadata",
    source_name: str | None = None,
    year: int | None = 2026,
    album_id: str | None = None,
    favorites_only: bool = False,
    include_videos: bool = True,
    tag_favorites: bool = True,
    tag_albums: bool = True,
    control: JobController | None = None,
) -> dict[str, Any]:
    """Zero-copy read-only metadata & EXIF sync directly from Immich API into SQLite.

    NEVER downloads photo or video media bytes to disk — uses ~1-3 KB per asset in SQLite only.
    Preserves manual user classifications (`classification_method='user'`) and `user_overrides`.
    """
    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)

    client = ImmichReadOnlyClient(cfg)
    if control is not None:
        control.emit(
            JobEvent(
                job_type="scan",
                event_type="started",
                message=f"Fetching metadata & EXIF from Immich ({cfg.sanitized_host()})...",
            )
        )

    assets = client.search_assets(
        year=year,
        album_id=album_id,
        favorites_only=favorites_only,
        include_videos=include_videos,
    )
    album_map = _collect_album_map(
        client, album_id=album_id, include_album_tags=tag_albums
    )

    host = cfg.sanitized_host()
    clean_source_id = re.sub(r"[^A-Za-z0-9._-]+", "-", source_id.strip()).strip("-") or "immich-metadata"
    eff_source_name = (
        source_name.strip()
        if source_name and source_name.strip()
        else f"Immich Metadata ({year or 'All'})"
    )
    configured_uri = f"immich://{host}"
    now = utc_now_iso()

    src_cfg = SourceConfig(
        id=clean_source_id,
        name=eff_source_name,
        source_type="external_drive",
        configured_path=configured_uri,
        resolved_path=Path(configured_uri),
        enabled=True,
        read_only=True,
        include_hidden=False,
        follow_symlinks=False,
    )

    stats: dict[str, Any] = {
        "mode": "metadata_only",
        "media_bytes_downloaded": 0,
        "source_id": clean_source_id,
        "host": host,
        "year": year,
        "scan_run_id": None,
        "status": "completed",
        "files_discovered": len(assets),
        "files_processed": 0,
        "assets_created": 0,
        "locations_created": 0,
        "photos_indexed": 0,
        "videos_indexed": 0,
        "favorites_tagged": 0,
        "album_tags_applied": 0,
        "live_photo_relations_created": 0,
        "errors_count": 0,
    }

    with connect_db(resolved_db, read_only=False) as conn:
        upsert_source(conn, src_cfg, now=now)
        cur = conn.execute(
            """
            INSERT INTO scan_runs (
                source_id, started_at, finished_at, status,
                files_discovered, files_processed, assets_created, locations_created,
                errors_count, scanner_version, config_snapshot_json
            )
            VALUES (?, ?, NULL, 'running', ?, 0, 0, 0, 0, ?, ?);
            """,
            (
                clean_source_id,
                now,
                len(assets),
                __version__,
                json.dumps(
                    {
                        "mode": "immich_metadata_only",
                        "connection": cfg.to_safe_dict(),
                        "year": year,
                        "album_id": album_id,
                        "favorites_only": favorites_only,
                        "include_videos": include_videos,
                    },
                    ensure_ascii=False,
                ),
            ),
        )
        scan_run_id = int(cur.lastrowid)
        stats["scan_run_id"] = scan_run_id
        record_job_event(
            conn,
            job_type="scan",
            job_ref_id=scan_run_id,
            event_type="started",
            message=f"Immich metadata-only sync #{scan_run_id} ({len(assets)} assets, 0 media bytes downloaded)",
        )
        conn.commit()

        used_rel_paths: set[str] = set()
        immich_id_to_db_asset_id: dict[str, int] = {}
        live_photo_links: list[tuple[str, str]] = []
        tags_to_apply: list[tuple[int, str, str]] = []

        was_cancelled = False
        was_paused = False
        for idx, asset in enumerate(assets, start=1):
            if control is not None:
                if control.is_cancelled():
                    was_cancelled = True
                    break
                if control.is_paused():
                    was_paused = True
                    break

            im_id = str(asset["id"])
            atype = str(asset.get("type") or "IMAGE").upper()
            is_video = atype == "VIDEO"
            orig_name = _sanitize_filename(
                str(asset.get("originalFileName") or ""), im_id, "video" if is_video else "photo"
            )
            ft = detect_file_type_by_name(orig_name)
            media_type = "video" if is_video else (ft.media_type if ft.media_type == "photo" else "photo")
            file_format = ft.file_format if ft.file_format != "unknown" else ("mp4" if is_video else "jpg")
            ext = ft.extension or file_format

            yr, mo = _extract_year_month(asset)
            rel_path = f"{yr}/{mo}/{orig_name}"
            if rel_path.lower() in used_rel_paths:
                p_obj = Path(orig_name)
                rel_path = f"{yr}/{mo}/{p_obj.stem}_{im_id[:8]}{p_obj.suffix}"
            used_rel_paths.add(rel_path.lower())

            exif = asset.get("exifInfo") or {}
            file_size = _estimate_asset_size(asset)
            width = _safe_int(exif.get("exifImageWidth"))
            height = _safe_int(exif.get("exifImageHeight"))
            duration_sec = _parse_immich_duration(asset.get("duration")) if is_video else None

            raw_dt = (
                exif.get("dateTimeOriginal")
                or asset.get("localDateTime")
                or asset.get("fileCreatedAt")
            )
            tz_hint = exif.get("timeZone")
            norm_ts = normalize_timestamp(
                str(raw_dt) if raw_dt else None,
                offset_value=str(tz_hint)
                if (tz_hint and re.match(r"^[+-]\d{2}:?\d{2}$", str(tz_hint)))
                else None,
                source="immich_exif" if exif.get("dateTimeOriginal") else "immich_local_datetime",
            )
            camera_make = (str(exif["make"]).strip() or None) if exif.get("make") else None
            camera_model = (str(exif["model"]).strip() or None) if exif.get("model") else None
            lens_model = (str(exif["lensModel"]).strip() or None) if exif.get("lensModel") else None
            focal_mm = _safe_float(exif.get("focalLength"))
            aperture = _safe_float(exif.get("fNumber"))
            shutter_sec = _parse_exposure_seconds(exif.get("exposureTime"))
            iso_val = _safe_int(exif.get("iso"))
            gps_lat = _safe_float(exif.get("latitude"))
            gps_lon = _safe_float(exif.get("longitude"))
            if gps_lat == 0.0 and gps_lon == 0.0:
                gps_lat, gps_lon = None, None
            orientation = _safe_int(exif.get("orientation"))

            has_any_meta = any(
                x is not None
                for x in (
                    norm_ts.local,
                    norm_ts.utc,
                    camera_make,
                    camera_model,
                    lens_model,
                    focal_mm,
                    aperture,
                    iso_val,
                    duration_sec,
                    width,
                )
            )
            meta_status = "ok" if has_any_meta else "metadata_empty"

            photo_rec: PhotoMetadataRecord | None = None
            video_rec: VideoMetadataRecord | None = None
            if is_video:
                video_rec = VideoMetadataRecord(
                    metadata_status=meta_status,
                    retryable=False,
                    captured_at_raw=norm_ts.raw,
                    captured_at_local=norm_ts.local,
                    captured_at_utc=norm_ts.utc,
                    captured_at_source=norm_ts.source,
                    timezone_status=norm_ts.timezone_status,
                    duration_seconds=duration_sec,
                    width=width,
                    height=height,
                    camera_make=camera_make,
                    camera_model=camera_model,
                    gps_latitude=gps_lat,
                    gps_longitude=gps_lon,
                    tool_name="immich_api",
                    tool_version=__version__,
                    extracted_at=now,
                )
            else:
                photo_rec = PhotoMetadataRecord(
                    metadata_status=meta_status,
                    retryable=False,
                    captured_at_raw=norm_ts.raw,
                    captured_at_local=norm_ts.local,
                    captured_at_utc=norm_ts.utc,
                    captured_at_source=norm_ts.source,
                    timezone_status=norm_ts.timezone_status,
                    camera_make=camera_make,
                    camera_model=camera_model,
                    lens_model=lens_model,
                    focal_length_mm=focal_mm,
                    aperture=aperture,
                    shutter_seconds=shutter_sec,
                    iso=iso_val,
                    width=width,
                    height=height,
                    orientation=orientation,
                    gps_latitude=gps_lat,
                    gps_longitude=gps_lon,
                    tool_name="immich_api",
                    tool_version=__version__,
                    extracted_at=now,
                )

            cls_res = classify_asset(
                ft,
                source_type="external_drive",
                source_id=clean_source_id,
                photo_metadata=photo_rec,
                video_metadata=video_rec,
            )

            content_key = _parse_immich_content_key(asset.get("checksum"), im_id)
            existing_asset = conn.execute(
                "SELECT id, classification_method FROM media_assets WHERE sha256 = ?;",
                (content_key,),
            ).fetchone()

            if existing_asset is None:
                acur = conn.execute(
                    """
                    INSERT INTO media_assets (
                        sha256, media_type, file_format, file_size, width, height, duration_seconds,
                        asset_role, edit_status, classification_method, classification_confidence,
                        classification_reason, first_seen_at, last_seen_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        content_key,
                        media_type,
                        file_format,
                        file_size,
                        width,
                        height,
                        duration_sec,
                        cls_res.asset_role,
                        cls_res.edit_status,
                        cls_res.classification_method,
                        cls_res.classification_confidence,
                        cls_res.classification_reason,
                        now,
                        now,
                        now,
                        now,
                    ),
                )
                db_asset_id = int(acur.lastrowid)
                stats["assets_created"] += 1
            else:
                db_asset_id = int(existing_asset["id"])
                if existing_asset["classification_method"] != "user":
                    conn.execute(
                        """
                        UPDATE media_assets
                        SET width = COALESCE(?, width),
                            height = COALESCE(?, height),
                            duration_seconds = COALESCE(?, duration_seconds),
                            asset_role = ?,
                            edit_status = ?,
                            classification_method = ?,
                            classification_confidence = ?,
                            classification_reason = ?,
                            last_seen_at = ?,
                            updated_at = ?
                        WHERE id = ?;
                        """,
                        (
                            width,
                            height,
                            duration_sec,
                            cls_res.asset_role,
                            cls_res.edit_status,
                            cls_res.classification_method,
                            cls_res.classification_confidence,
                            cls_res.classification_reason,
                            now,
                            now,
                            db_asset_id,
                        ),
                    )
                else:
                    conn.execute(
                        "UPDATE media_assets SET last_seen_at = ? WHERE id = ?;",
                        (now, db_asset_id),
                    )

            immich_id_to_db_asset_id[im_id] = db_asset_id
            if asset.get("livePhotoVideoId"):
                live_photo_links.append((im_id, str(asset["livePhotoVideoId"])))

            # Upsert remote metadata-only file_location
            remote_uri = f"immich://{host}/assets/{im_id}"
            loc_exists = conn.execute(
                "SELECT id FROM file_locations WHERE source_id = ? AND relative_path = ?;",
                (clean_source_id, rel_path),
            ).fetchone()
            if loc_exists is None:
                conn.execute(
                    """
                    INSERT INTO file_locations (
                        asset_id, source_id, relative_path, absolute_path_snapshot,
                        file_name, extension, mtime_ns, size_bytes, is_available,
                        first_seen_at, last_seen_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?, 1, ?, ?);
                    """,
                    (
                        db_asset_id,
                        clean_source_id,
                        rel_path,
                        remote_uri,
                        orig_name,
                        ext,
                        file_size,
                        now,
                        now,
                    ),
                )
                stats["locations_created"] += 1
            else:
                conn.execute(
                    """
                    UPDATE file_locations
                    SET asset_id = ?, absolute_path_snapshot = ?, size_bytes = ?,
                        is_available = 1, last_seen_at = ?
                    WHERE id = ?;
                    """,
                    (db_asset_id, remote_uri, file_size, now, int(loc_exists["id"])),
                )

            # Respect user_overrides timestamp if already overridden
            has_ts_override = False
            if table_exists(conn, "user_overrides"):
                ov = conn.execute(
                    "SELECT captured_at_local, captured_at_utc FROM user_overrides WHERE asset_id = ?;",
                    (db_asset_id,),
                ).fetchone()
                has_ts_override = bool(ov and (ov["captured_at_local"] or ov["captured_at_utc"]))

            # Sanitize exifInfo snapshot (strip serial numbers if present)
            safe_exif_json = json.dumps(
                {
                    k: v
                    for k, v in exif.items()
                    if "serial" not in str(k).lower()
                },
                ensure_ascii=False,
            )

            if is_video and video_rec is not None:
                stats["videos_indexed"] += 1
                if not has_ts_override:
                    conn.execute(
                        """
                        INSERT INTO video_metadata (
                            asset_id, captured_at_raw, captured_at_local, captured_at_utc,
                            captured_at_source, timezone_status, duration_seconds,
                            width, height, camera_make, camera_model,
                            gps_latitude, gps_longitude, tool_name, tool_version,
                            extracted_at, metadata_status, retryable, metadata_json
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                        ON CONFLICT(asset_id) DO UPDATE SET
                            captured_at_raw = excluded.captured_at_raw,
                            captured_at_local = excluded.captured_at_local,
                            captured_at_utc = excluded.captured_at_utc,
                            captured_at_source = excluded.captured_at_source,
                            timezone_status = excluded.timezone_status,
                            duration_seconds = excluded.duration_seconds,
                            width = excluded.width,
                            height = excluded.height,
                            camera_make = excluded.camera_make,
                            camera_model = excluded.camera_model,
                            gps_latitude = excluded.gps_latitude,
                            gps_longitude = excluded.gps_longitude,
                            tool_name = excluded.tool_name,
                            tool_version = excluded.tool_version,
                            extracted_at = excluded.extracted_at,
                            metadata_status = excluded.metadata_status,
                            metadata_json = excluded.metadata_json;
                        """,
                        (
                            db_asset_id,
                            video_rec.captured_at_raw,
                            video_rec.captured_at_local,
                            video_rec.captured_at_utc,
                            video_rec.captured_at_source,
                            video_rec.timezone_status,
                            video_rec.duration_seconds,
                            video_rec.width,
                            video_rec.height,
                            video_rec.camera_make,
                            video_rec.camera_model,
                            video_rec.gps_latitude,
                            video_rec.gps_longitude,
                            video_rec.tool_name,
                            video_rec.tool_version,
                            now,
                            video_rec.metadata_status,
                            safe_exif_json,
                        ),
                    )
            elif photo_rec is not None:
                stats["photos_indexed"] += 1
                if not has_ts_override:
                    conn.execute(
                        """
                        INSERT INTO photo_metadata (
                            asset_id, captured_at_raw, captured_at_local, captured_at_utc,
                            captured_at_source, timezone_status, camera_make, camera_model,
                            lens_model, focal_length_mm, aperture, shutter_seconds, iso,
                            orientation, gps_latitude, gps_longitude,
                            tool_name, tool_version, extracted_at, metadata_status, retryable, metadata_json
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                        ON CONFLICT(asset_id) DO UPDATE SET
                            captured_at_raw = excluded.captured_at_raw,
                            captured_at_local = excluded.captured_at_local,
                            captured_at_utc = excluded.captured_at_utc,
                            captured_at_source = excluded.captured_at_source,
                            timezone_status = excluded.timezone_status,
                            camera_make = excluded.camera_make,
                            camera_model = excluded.camera_model,
                            lens_model = excluded.lens_model,
                            focal_length_mm = excluded.focal_length_mm,
                            aperture = excluded.aperture,
                            shutter_seconds = excluded.shutter_seconds,
                            iso = excluded.iso,
                            orientation = excluded.orientation,
                            gps_latitude = excluded.gps_latitude,
                            gps_longitude = excluded.gps_longitude,
                            tool_name = excluded.tool_name,
                            tool_version = excluded.tool_version,
                            extracted_at = excluded.extracted_at,
                            metadata_status = excluded.metadata_status,
                            metadata_json = excluded.metadata_json;
                        """,
                        (
                            db_asset_id,
                            photo_rec.captured_at_raw,
                            photo_rec.captured_at_local,
                            photo_rec.captured_at_utc,
                            photo_rec.captured_at_source,
                            photo_rec.timezone_status,
                            photo_rec.camera_make,
                            photo_rec.camera_model,
                            photo_rec.lens_model,
                            photo_rec.focal_length_mm,
                            photo_rec.aperture,
                            photo_rec.shutter_seconds,
                            photo_rec.iso,
                            photo_rec.orientation,
                            photo_rec.gps_latitude,
                            photo_rec.gps_longitude,
                            photo_rec.tool_name,
                            photo_rec.tool_version,
                            now,
                            photo_rec.metadata_status,
                            safe_exif_json,
                        ),
                    )

            if table_exists(conn, "metadata_provenance"):
                conn.execute(
                    """
                    INSERT INTO metadata_provenance (
                        asset_id, source_kind, source_asset_id, field_group,
                        captured_at_raw, captured_at_local, captured_at_utc, timezone_status,
                        gps_latitude, gps_longitude, confidence, details_json, extracted_at
                    )
                    VALUES (?, ?, NULL, 'full', ?, ?, ?, ?, ?, ?, 0.95, ?, ?)
                    ON CONFLICT(asset_id, source_kind, field_group) DO UPDATE SET
                        captured_at_raw = excluded.captured_at_raw,
                        captured_at_local = excluded.captured_at_local,
                        captured_at_utc = excluded.captured_at_utc,
                        timezone_status = excluded.timezone_status,
                        gps_latitude = excluded.gps_latitude,
                        gps_longitude = excluded.gps_longitude,
                        details_json = excluded.details_json,
                        extracted_at = excluded.extracted_at;
                    """,
                    (
                        db_asset_id,
                        "ffprobe" if is_video else "exiftool",
                        norm_ts.raw,
                        norm_ts.local,
                        norm_ts.utc,
                        norm_ts.timezone_status,
                        gps_lat,
                        gps_lon,
                        json.dumps(
                            {
                                "via": "immich_api_metadata_only",
                                "immich_asset_id": im_id,
                                "host": host,
                            },
                            ensure_ascii=False,
                        ),
                        now,
                    ),
                )

            if tag_favorites and asset.get("isFavorite"):
                tags_to_apply.append((db_asset_id, "Immich:Favorite", "favorite"))
            if tag_albums:
                for alb_name in album_map.get(im_id, []):
                    if alb_name.strip():
                        tags_to_apply.append((db_asset_id, f"Immich:{alb_name.strip()}", "theme"))

            stats["files_processed"] += 1
            if idx % 50 == 0:
                conn.commit()
            if control is not None and (idx == 1 or idx % 20 == 0 or idx == len(assets)):
                control.emit(
                    JobEvent(
                        job_type="scan",
                        job_ref_id=scan_run_id,
                        event_type="progress",
                        message=f"Immich metadata-only: {rel_path}",
                        payload={
                            "scan_run_id": scan_run_id,
                            "source_id": clean_source_id,
                            "current_file": rel_path,
                            "discovered": len(assets),
                            "hashed": 0,
                            "metadata_parsed": stats["files_processed"],
                            "indexed": stats["files_processed"],
                            "skipped": 0,
                            "failed": 0,
                            "bytes_read": 0,
                        },
                    )
                )

        # Link Immich Live Photo pairs cleanly
        if table_exists(conn, "asset_relations"):
            for photo_im_id, vid_im_id in live_photo_links:
                p_db = immich_id_to_db_asset_id.get(photo_im_id)
                v_db = immich_id_to_db_asset_id.get(vid_im_id)
                if p_db and v_db and p_db != v_db:
                    rcur = conn.execute(
                        """
                        INSERT OR IGNORE INTO asset_relations (
                            from_asset_id, to_asset_id, relation_type,
                            detection_method, confidence, review_status,
                            evidence_json, created_at, updated_at
                        )
                        VALUES (?, ?, 'live_photo_pair', 'apple_content_id', 0.98, 'proposed', ?, ?, ?);
                        """,
                        (
                            p_db,
                            v_db,
                            json.dumps(
                                {
                                    "via": "immich_livePhotoVideoId",
                                    "photo_immich_id": photo_im_id,
                                    "video_immich_id": vid_im_id,
                                },
                                ensure_ascii=False,
                            ),
                            now,
                            now,
                        ),
                    )
                    if rcur.rowcount > 0:
                        stats["live_photo_relations_created"] += 1

        interrupted = was_cancelled or was_paused
        final_status = "interrupted" if interrupted else "completed"
        stats["status"] = "cancelled" if was_cancelled else ("paused" if was_paused else "completed")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(scan_runs);").fetchall()}
        if "control_state" in cols:
            conn.execute(
                """
                UPDATE scan_runs
                SET finished_at = ?, status = ?, control_state = ?,
                    files_discovered = ?, files_processed = ?,
                    assets_created = ?, locations_created = ?, errors_count = ?
                WHERE id = ?;
                """,
                (
                    utc_now_iso(),
                    final_status,
                    "cancelled" if was_cancelled else ("paused" if was_paused else "normal"),
                    stats["files_discovered"],
                    stats["files_processed"],
                    stats["assets_created"],
                    stats["locations_created"],
                    stats["errors_count"],
                    scan_run_id,
                ),
            )
        else:
            conn.execute(
                """
                UPDATE scan_runs
                SET finished_at = ?, status = ?,
                    files_discovered = ?, files_processed = ?,
                    assets_created = ?, locations_created = ?, errors_count = ?
                WHERE id = ?;
                """,
                (
                    utc_now_iso(),
                    final_status,
                    stats["files_discovered"],
                    stats["files_processed"],
                    stats["assets_created"],
                    stats["locations_created"],
                    stats["errors_count"],
                    scan_run_id,
                ),
            )
        record_job_event(
            conn,
            job_type="scan",
            job_ref_id=scan_run_id,
            event_type=stats["status"],
            message=(
                f"Immich metadata-only sync #{scan_run_id} {stats['status']}: "
                f"{stats['files_processed']} assets indexed (0 bytes of media downloaded)"
            ),
            payload=stats,
        )
        conn.commit()

    # Apply Immich Favorites & Album tags
    for db_aid, label_name, category in tags_to_apply:
        tag_asset(resolved_db, db_aid, label_name, category=category)
        if category == "favorite":
            stats["favorites_tagged"] += 1
        else:
            stats["album_tags_applied"] += 1

    if control is not None:
        end_msg = (
            f"Immich 純 Metadata 同步已取消：已索引 {stats['files_processed']} 筆（可隨時重跑冪等補齊）"
            if was_cancelled
            else (
                f"Immich 純 Metadata 同步已暫停：已索引 {stats['files_processed']} 筆（重跑將冪等補齊剩餘項目）"
                if was_paused
                else f"Immich 純 Metadata 同步完成：{stats['files_processed']} 筆（下載照片 0 B）"
            )
        )
        control.emit(
            JobEvent(
                job_type="scan",
                job_ref_id=scan_run_id,
                event_type=stats["status"],
                message=end_msg,
                payload=stats,
            )
        )
    return stats
