"""Shared Import Staging service supporting read-only preview, copy, cancel, resume, and safe batch cleanup."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from photography_wrapped import __version__
from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.ingestion.discovery import DiscoveryState, iter_discovered_files
from photography_wrapped.ingestion.importer import (
    ImportSafetyError,
    _paths_overlap,
    _sanitize_label,
)
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.scanner.file_types import detect_file_type_by_name
from photography_wrapped.scanner.hashing import DEFAULT_CHUNK_SIZE, sha256_file
from photography_wrapped.workers.job_control import JobController, JobEvent, record_job_event


def preview_staging_import(
    source_dir: Path,
    staging_root: Path,
    *,
    label: str,
    include_hidden: bool = False,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> dict[str, Any]:
    """Strictly read-only preview of a staging import before copying a single byte.

    Detects media count, sidecar count, total size, identical duplicates, and collisions.
    """
    safe_label = _sanitize_label(label)
    src_root = Path(source_dir).expanduser()
    if not src_root.exists() or not src_root.is_dir():
        raise ImportSafetyError(f"來源資料夾不存在：{src_root}")

    src_real = src_root.resolve(strict=True)
    dest_root = Path(staging_root).expanduser().resolve() / safe_label
    if _paths_overlap(src_real, dest_root):
        raise ImportSafetyError("來源資料夾與 staging 目的地重疊，已拒絕匯入。")

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    manifest_name = f"import_manifest_{stamp}.json"

    state = DiscoveryState()
    entries: list[dict[str, Any]] = []
    media_count = 0
    sidecar_count = 0
    total_bytes = 0
    existing_duplicates = 0
    collisions: list[dict[str, Any]] = []

    for item in iter_discovered_files(
        src_real, include_hidden=include_hidden, supported_only=True, state=state
    ):
        ft = detect_file_type_by_name(item.file_name)
        if ft.media_type == "sidecar":
            sidecar_count += 1
        else:
            media_count += 1

        try:
            st = item.absolute_path.stat()
            size = int(st.st_size)
        except OSError:
            size = 0
        total_bytes += size

        rel_parts = Path(*item.relative_path.split("/"))
        dest_file = dest_root / rel_parts
        planned_status = "pending"
        src_hash: str | None = None
        dst_hash: str | None = None

        if dest_file.exists():
            if dest_file.is_symlink() or dest_file.is_dir():
                planned_status = "collision"
                collisions.append(
                    {"relative_path": item.relative_path, "reason": "destination_is_not_regular_file"}
                )
            else:
                try:
                    src_hash = sha256_file(item.absolute_path, chunk_size=chunk_size)
                    dst_hash = sha256_file(dest_file, chunk_size=chunk_size)
                    if src_hash == dst_hash:
                        planned_status = "skipped_duplicate"
                        existing_duplicates += 1
                    else:
                        planned_status = "collision"
                        collisions.append(
                            {
                                "relative_path": item.relative_path,
                                "reason": "destination_exists_with_different_sha256",
                            }
                        )
                except OSError as exc:
                    planned_status = "error"
                    collisions.append({"relative_path": item.relative_path, "reason": str(exc)})

        entries.append(
            {
                "relative_path": item.relative_path,
                "source_path": str(item.absolute_path),
                "destination_path": str(dest_file),
                "size_bytes": size,
                "media_type": ft.media_type,
                "planned_status": planned_status,
                "source_sha256": src_hash,
                "existing_sha256": dst_hash,
            }
        )

    return {
        "label": safe_label,
        "source_root": str(src_real),
        "destination_root": str(dest_root),
        "manifest_name": manifest_name,
        "collision_policy": "同名且 SHA-256 相同 → 跳過；同名但 SHA-256 不同 → 停止該項並報 collision（絕不覆蓋）",
        "files_total": len(entries),
        "media_count": media_count,
        "sidecar_count": sidecar_count,
        "bytes_total": total_bytes,
        "existing_duplicates": existing_duplicates,
        "collisions_count": len(collisions),
        "collisions": collisions,
        "skipped_symlinks": state.skipped_symlinks,
        "discovery_issues": [i.message for i in state.issues],
        "entries": entries,
    }


def create_staging_batch(
    db_path: Path,
    source_dir: Path,
    staging_root: Path,
    *,
    label: str,
    verify_sha256: bool = True,
    include_hidden: bool = False,
) -> dict[str, Any]:
    """Create a persisted `import_batches` + `import_manifest_entries` plan (zero files copied yet)."""
    preview = preview_staging_import(
        source_dir, staging_root, label=label, include_hidden=include_hidden
    )
    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)
    now = utc_now_iso()
    manifest_path = str(Path(preview["destination_root"]) / preview["manifest_name"])

    with connect_db(resolved_db, read_only=False) as conn:
        cur = conn.execute(
            """
            INSERT INTO import_batches (
                label, source_root, destination_root, manifest_path, status,
                files_total, files_copied, files_skipped, collisions, errors,
                bytes_total, bytes_copied, verify_sha256, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'previewed', ?, 0, 0, 0, 0, ?, 0, ?, ?, ?);
            """,
            (
                preview["label"],
                preview["source_root"],
                preview["destination_root"],
                manifest_path,
                preview["files_total"],
                preview["bytes_total"],
                1 if verify_sha256 else 0,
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
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?);
                """,
                (
                    batch_id,
                    ent["relative_path"],
                    ent["source_path"],
                    ent["destination_path"],
                    ent["size_bytes"],
                    ent["source_sha256"],
                    ent["existing_sha256"],
                    now,
                ),
            )
        record_job_event(
            conn,
            job_type="import_staging",
            job_ref_id=batch_id,
            event_type="previewed",
            message=f"Previewed {preview['files_total']} files for staging '{preview['label']}'",
            payload={"files_total": preview["files_total"], "bytes_total": preview["bytes_total"]},
        )
        conn.commit()

    preview["batch_id"] = batch_id
    preview["manifest_path"] = manifest_path
    return preview


def _write_batch_manifest(conn: Any, batch_row: dict[str, Any]) -> str:
    dest_root = Path(batch_row["destination_root"])
    dest_root.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(batch_row["manifest_path"])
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


def execute_staging_batch(
    db_path: Path,
    batch_id: int,
    *,
    control: JobController | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> dict[str, Any]:
    """Execute or resume a persisted staging batch (copy-only, collision-safe, cancellable).

    Each completed file updates `import_manifest_entries` and the on-disk manifest atomically.
    """
    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)
    start_ts = time.monotonic()

    with connect_db(resolved_db, read_only=False) as conn:
        batch_row = conn.execute(
            "SELECT * FROM import_batches WHERE id = ?;", (batch_id,)
        ).fetchone()
        if batch_row is None:
            raise ImportSafetyError(f"找不到 staging batch #{batch_id}")
        batch = dict(batch_row)
        if batch["status"] == "cleaned_up":
            raise ImportSafetyError(f"Staging batch #{batch_id} 已被清除，無法恢復。")

        dest_root = Path(batch["destination_root"])
        dest_root.mkdir(parents=True, exist_ok=True)

        conn.execute(
            "UPDATE import_batches SET status = 'running', updated_at = ? WHERE id = ?;",
            (utc_now_iso(), batch_id),
        )
        record_job_event(
            conn,
            job_type="import_staging",
            job_ref_id=batch_id,
            event_type="started",
            message=f"Starting/resuming copy batch #{batch_id} ({batch['label']})",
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

        verify_sha = bool(batch["verify_sha256"])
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
            src_file = Path(entry["source_path"])
            dest_file = Path(entry["destination_path"])
            now = utc_now_iso()

            try:
                src_stat = src_file.stat()
                src_hash = sha256_file(src_file, chunk_size=chunk_size)
            except OSError as exc:
                conn.execute(
                    """
                    UPDATE import_manifest_entries
                    SET status = 'error', error_message = ?, updated_at = ?
                    WHERE id = ?;
                    """,
                    (str(exc), now, entry_id),
                )
                conn.execute(
                    "UPDATE import_batches SET errors = errors + 1, updated_at = ? WHERE id = ?;",
                    (now, batch_id),
                )
                conn.commit()
                continue

            if dest_file.exists():
                if dest_file.is_symlink() or dest_file.is_dir():
                    conn.execute(
                        """
                        UPDATE import_manifest_entries
                        SET source_sha256 = ?, status = 'collision',
                            error_message = 'destination_is_not_regular_file', updated_at = ?
                        WHERE id = ?;
                        """,
                        (src_hash, now, entry_id),
                    )
                    conn.execute(
                        "UPDATE import_batches SET collisions = collisions + 1, updated_at = ? WHERE id = ?;",
                        (now, batch_id),
                    )
                    conn.commit()
                    continue

                dst_hash = sha256_file(dest_file, chunk_size=chunk_size)
                if dst_hash == src_hash:
                    conn.execute(
                        """
                        UPDATE import_manifest_entries
                        SET source_sha256 = ?, existing_sha256 = ?, status = 'skipped_duplicate', updated_at = ?
                        WHERE id = ?;
                        """,
                        (src_hash, dst_hash, now, entry_id),
                    )
                    conn.execute(
                        "UPDATE import_batches SET files_skipped = files_skipped + 1, updated_at = ? WHERE id = ?;",
                        (now, batch_id),
                    )
                    conn.commit()
                else:
                    conn.execute(
                        """
                        UPDATE import_manifest_entries
                        SET source_sha256 = ?, existing_sha256 = ?, status = 'collision',
                            error_message = 'destination_exists_with_different_sha256', updated_at = ?
                        WHERE id = ?;
                        """,
                        (src_hash, dst_hash, now, entry_id),
                    )
                    conn.execute(
                        "UPDATE import_batches SET collisions = collisions + 1, updated_at = ? WHERE id = ?;",
                        (now, batch_id),
                    )
                    conn.commit()
            else:
                tmp_path: Path | None = None
                try:
                    dest_file.parent.mkdir(parents=True, exist_ok=True)
                    fd, tmp_name = tempfile.mkstemp(
                        prefix=f".{dest_file.name}.", suffix=".pwtmp", dir=str(dest_file.parent)
                    )
                    os.close(fd)
                    tmp_path = Path(tmp_name)
                    shutil.copy2(src_file, tmp_path)

                    if verify_sha:
                        copied_hash = sha256_file(tmp_path, chunk_size=chunk_size)
                        if copied_hash != src_hash:
                            tmp_path.unlink(missing_ok=True)
                            raise IOError("Post-copy SHA-256 verification failed")

                    if dest_file.exists():
                        tmp_path.unlink(missing_ok=True)
                        conn.execute(
                            """
                            UPDATE import_manifest_entries
                            SET source_sha256 = ?, status = 'collision',
                                error_message = 'destination_appeared_during_copy', updated_at = ?
                            WHERE id = ?;
                            """,
                            (src_hash, now, entry_id),
                        )
                        conn.execute(
                            "UPDATE import_batches SET collisions = collisions + 1, updated_at = ? WHERE id = ?;",
                            (now, batch_id),
                        )
                    else:
                        os.replace(tmp_path, dest_file)
                        tmp_path = None
                        bytes_this_run += src_stat.st_size
                        conn.execute(
                            """
                            UPDATE import_manifest_entries
                            SET source_sha256 = ?, size_bytes = ?, status = 'copied', updated_at = ?
                            WHERE id = ?;
                            """,
                            (src_hash, src_stat.st_size, now, entry_id),
                        )
                        conn.execute(
                            """
                            UPDATE import_batches
                            SET files_copied = files_copied + 1,
                                bytes_copied = bytes_copied + ?,
                                updated_at = ?
                            WHERE id = ?;
                            """,
                            (src_stat.st_size, now, batch_id),
                        )
                    conn.commit()
                except Exception as exc:
                    if tmp_path is not None:
                        tmp_path.unlink(missing_ok=True)
                    conn.execute(
                        """
                        UPDATE import_manifest_entries
                        SET source_sha256 = ?, status = 'error', error_message = ?, updated_at = ?
                        WHERE id = ?;
                        """,
                        (src_hash, str(exc), now, entry_id),
                    )
                    conn.execute(
                        "UPDATE import_batches SET errors = errors + 1, updated_at = ? WHERE id = ?;",
                        (now, batch_id),
                    )
                    conn.commit()

            # Refresh batch state, update manifest incrementally, emit progress
            cur_batch = dict(
                conn.execute("SELECT * FROM import_batches WHERE id = ?;", (batch_id,)).fetchone()
            )
            _write_batch_manifest(conn, cur_batch)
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
                        message=f"Copying {rel_path}",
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

        # Finalize status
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
        _write_batch_manifest(conn, final_batch)

        # Also log completed runs into legacy import_runs table for unified CLI visibility
        if final_status in ("completed", "completed_with_collisions", "completed_with_errors"):
            conn.execute(
                """
                INSERT INTO import_runs (
                    label, source_root, destination_root, manifest_path, imported_at,
                    verify_sha256, files_scanned, files_copied, files_skipped_duplicate,
                    collisions, errors, total_bytes_copied, tool_version, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    final_batch["label"],
                    final_batch["source_root"],
                    final_batch["destination_root"],
                    final_batch["manifest_path"],
                    now,
                    int(final_batch["verify_sha256"]),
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
            message=f"Staging batch #{batch_id} finished with status '{final_status}'",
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
                    message=f"Staging batch #{batch_id}: {final_status}",
                    payload=final_batch,
                )
            )
        return final_batch


def cleanup_incomplete_staging_batch(
    db_path: Path,
    batch_id: int,
    *,
    confirm_destination_root: str,
) -> dict[str, Any]:
    """Safely remove ONLY files copied by this App in an incomplete/cancelled staging batch.

    NEVER touches original export folders or pre-existing files in staging.
    """
    resolved_db = Path(db_path).expanduser()
    now = utc_now_iso()
    with connect_db(resolved_db, read_only=False) as conn:
        row = conn.execute("SELECT * FROM import_batches WHERE id = ?;", (batch_id,)).fetchone()
        if row is None:
            raise ImportSafetyError(f"找不到 staging batch #{batch_id}")
        batch = dict(row)
        if batch["status"] not in ("cancelled", "paused", "failed"):
            raise ImportSafetyError(
                f"僅允許清理未完成或已取消的批次，目前狀態為 {batch['status']!r}。"
            )
        dest_root = Path(batch["destination_root"]).resolve()
        if Path(confirm_destination_root).expanduser().resolve() != dest_root:
            raise ImportSafetyError("確認路徑與 staging batch 目的地不符，已中止清理。")

        copied_entries = conn.execute(
            """
            SELECT id, destination_path FROM import_manifest_entries
            WHERE batch_id = ? AND status = 'copied';
            """,
            (batch_id,),
        ).fetchall()

        removed = 0
        for ent in copied_entries:
            raw_target = Path(ent["destination_path"])
            # Check symlink BEFORE `.resolve()` so symlinks are NEVER followed or unlinked!
            if not raw_target.is_symlink():
                target = raw_target.resolve()
                if target.is_relative_to(dest_root) and target.is_file():
                    target.unlink()
                    removed += 1
            conn.execute(
                "UPDATE import_manifest_entries SET status = 'cleaned_up', updated_at = ? WHERE id = ?;",
                (now, int(ent["id"])),
            )

        manifest_p = Path(batch["manifest_path"]) if batch.get("manifest_path") else None
        if (
            manifest_p
            and not manifest_p.is_symlink()
            and manifest_p.resolve().is_relative_to(dest_root)
            and manifest_p.is_file()
        ):
            manifest_p.unlink(missing_ok=True)

        conn.execute(
            "UPDATE import_batches SET status = 'cleaned_up', updated_at = ? WHERE id = ?;",
            (now, batch_id),
        )
        record_job_event(
            conn,
            job_type="import_staging",
            job_ref_id=batch_id,
            event_type="cleaned_up",
            message=f"Cleaned up {removed} App-copied files from incomplete staging batch #{batch_id}",
        )
        conn.commit()

    return {"batch_id": batch_id, "files_removed": removed, "status": "cleaned_up"}


def list_staging_batches(db_path: Path, *, limit: int = 20) -> list[dict[str, Any]]:
    resolved_db = Path(db_path).expanduser()
    if not resolved_db.exists():
        return []
    with connect_db(resolved_db, read_only=True) as conn:
        if not table_exists(conn, "import_batches"):
            return []
        rows = conn.execute(
            "SELECT * FROM import_batches ORDER BY id DESC LIMIT ?;", (max(1, int(limit)),)
        ).fetchall()
    return [dict(r) for r in rows]


def get_staging_batch(db_path: Path, batch_id: int) -> dict[str, Any]:
    resolved_db = Path(db_path).expanduser()
    with connect_db(resolved_db, read_only=True) as conn:
        row = conn.execute("SELECT * FROM import_batches WHERE id = ?;", (batch_id,)).fetchone()
        if row is None:
            raise ImportSafetyError(f"找不到 staging batch #{batch_id}")
        batch = dict(row)
        batch["entries"] = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM import_manifest_entries WHERE batch_id = ? ORDER BY id ASC;",
                (batch_id,),
            ).fetchall()
        ]
    return batch
