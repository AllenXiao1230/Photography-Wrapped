"""Shared Immich Read-Only API -> Local Staging service (Tailscale, self-signed HTTPS, Cloudflare)."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from photography_wrapped import __version__
from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.ingestion.immich_client import (
    ImmichClientError,
    ImmichConnectionConfig,
    ImmichReadOnlyClient,
)
from photography_wrapped.ingestion.importer import ImportSafetyError, _sanitize_label
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.review.labels import tag_asset
from photography_wrapped.scanner.hashing import sha256_file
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
