"""Copy-only staging importer with SHA-256 verification, collision protection, and manifests."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from photography_wrapped import __version__
from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.ingestion.discovery import DiscoveryState, iter_discovered_files
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.models import ImportSummary
from photography_wrapped.scanner.hashing import DEFAULT_CHUNK_SIZE, sha256_file

SAFE_LABEL_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class ImportSafetyError(ValueError):
    """Raised when import parameters violate safety invariants."""


def _sanitize_label(label: str) -> str:
    cleaned = label.strip()
    if not cleaned or not SAFE_LABEL_RE.match(cleaned):
        raise ImportSafetyError(
            f"Invalid import label {label!r}: use letters, digits, '.', '_', or '-'."
        )
    return cleaned


def _paths_overlap(src: Path, dst: Path) -> bool:
    src_r = src.resolve()
    dst_r = dst.resolve()
    if src_r == dst_r:
        return True
    try:
        dst_r.relative_to(src_r)
        return True
    except ValueError:
        pass
    try:
        src_r.relative_to(dst_r)
        return True
    except ValueError:
        pass
    return False


def import_folder(
    source_dir: Path,
    staging_root: Path,
    *,
    label: str,
    verify_sha256: bool = True,
    dry_run: bool = False,
    include_hidden: bool = False,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    db_path: Path | None = None,
) -> ImportSummary:
    """Copy supported media and sidecar files from source_dir into staging_root/<label>.

    Safety guarantees:
    - Strictly COPY-ONLY; never moves, modifies, or deletes source files.
    - Existing destination file with identical SHA-256: skipped and recorded.
    - Existing destination file with different SHA-256: collision error; NEVER overwritten.
    - Optionally verifies copied destination SHA-256 matches source before committing.
    - Writes an import manifest JSON excluded automatically by the scanner.
    """
    safe_label = _sanitize_label(label)
    src_root = Path(source_dir).expanduser()
    if not src_root.exists() or not src_root.is_dir():
        raise ImportSafetyError(f"Import source directory does not exist: {src_root}")

    src_real = src_root.resolve(strict=True)
    dest_root = Path(staging_root).expanduser().resolve() / safe_label

    if _paths_overlap(src_real, dest_root):
        raise ImportSafetyError(
            "Source directory and staging destination overlap; refusing to import."
        )

    summary = ImportSummary(
        label=safe_label,
        source_root=str(src_real),
        destination_root=str(dest_root),
        dry_run=dry_run,
    )

    if not dry_run:
        dest_root.mkdir(parents=True, exist_ok=True)

    discovery_state = DiscoveryState()
    manifest_entries: list[dict[str, Any]] = []

    for item in iter_discovered_files(
        src_real,
        include_hidden=include_hidden,
        supported_only=True,
        state=discovery_state,
    ):
        summary.files_scanned += 1
        rel_parts = Path(*item.relative_path.split("/"))
        dest_file = dest_root / rel_parts

        try:
            src_stat = item.absolute_path.stat()
            src_hash = sha256_file(item.absolute_path, chunk_size=chunk_size)
        except OSError as exc:
            summary.errors += 1
            msg = f"{item.relative_path}: failed reading source: {exc}"
            summary.error_messages.append(msg)
            manifest_entries.append(
                {
                    "relative_path": item.relative_path,
                    "source_path": str(item.absolute_path),
                    "destination_path": str(dest_file),
                    "status": "error",
                    "error": str(exc),
                }
            )
            continue

        if dest_file.exists():
            if dest_file.is_symlink() or dest_file.is_dir():
                summary.collisions += 1
                summary.collision_paths.append(item.relative_path)
                manifest_entries.append(
                    {
                        "relative_path": item.relative_path,
                        "source_size_bytes": src_stat.st_size,
                        "source_sha256": src_hash,
                        "status": "collision",
                        "error": "destination_is_not_regular_file",
                    }
                )
                continue

            try:
                dst_hash = sha256_file(dest_file, chunk_size=chunk_size)
            except OSError as exc:
                summary.errors += 1
                summary.error_messages.append(
                    f"{item.relative_path}: failed hashing existing destination: {exc}"
                )
                manifest_entries.append(
                    {
                        "relative_path": item.relative_path,
                        "source_size_bytes": src_stat.st_size,
                        "source_sha256": src_hash,
                        "status": "error",
                        "error": str(exc),
                    }
                )
                continue

            if dst_hash == src_hash:
                summary.files_skipped_duplicate += 1
                manifest_entries.append(
                    {
                        "relative_path": item.relative_path,
                        "source_path": str(item.absolute_path),
                        "destination_path": str(dest_file),
                        "size_bytes": src_stat.st_size,
                        "sha256": src_hash,
                        "status": "skipped_duplicate",
                    }
                )
            else:
                summary.collisions += 1
                summary.collision_paths.append(item.relative_path)
                manifest_entries.append(
                    {
                        "relative_path": item.relative_path,
                        "source_path": str(item.absolute_path),
                        "destination_path": str(dest_file),
                        "source_size_bytes": src_stat.st_size,
                        "source_sha256": src_hash,
                        "existing_sha256": dst_hash,
                        "status": "collision",
                        "error": "destination_exists_with_different_sha256",
                    }
                )
            continue

        if dry_run:
            summary.files_copied += 1
            summary.total_bytes_copied += src_stat.st_size
            manifest_entries.append(
                {
                    "relative_path": item.relative_path,
                    "size_bytes": src_stat.st_size,
                    "sha256": src_hash,
                    "status": "would_copy",
                }
            )
            continue

        tmp_path: Path | None = None
        try:
            dest_file.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{dest_file.name}.",
                suffix=".pwtmp",
                dir=str(dest_file.parent),
            )
            os.close(fd)
            tmp_path = Path(tmp_name)

            shutil.copy2(item.absolute_path, tmp_path)

            if verify_sha256:
                copied_hash = sha256_file(tmp_path, chunk_size=chunk_size)
                if copied_hash != src_hash:
                    tmp_path.unlink(missing_ok=True)
                    raise IOError(
                        f"Post-copy SHA-256 mismatch: expected {src_hash}, got {copied_hash}"
                    )

            # Final non-overwrite guard before moving temp file into place.
            if dest_file.exists():
                tmp_path.unlink(missing_ok=True)
                summary.collisions += 1
                summary.collision_paths.append(item.relative_path)
                manifest_entries.append(
                    {
                        "relative_path": item.relative_path,
                        "source_sha256": src_hash,
                        "status": "collision",
                        "error": "destination_appeared_during_copy",
                    }
                )
                continue

            os.replace(tmp_path, dest_file)
            tmp_path = None

            summary.files_copied += 1
            summary.total_bytes_copied += src_stat.st_size
            manifest_entries.append(
                {
                    "relative_path": item.relative_path,
                    "source_path": str(item.absolute_path),
                    "destination_path": str(dest_file),
                    "size_bytes": src_stat.st_size,
                    "sha256": src_hash,
                    "status": "copied",
                }
            )
        except Exception as exc:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            summary.errors += 1
            summary.error_messages.append(f"{item.relative_path}: copy failed: {exc}")
            manifest_entries.append(
                {
                    "relative_path": item.relative_path,
                    "source_sha256": src_hash,
                    "status": "error",
                    "error": str(exc),
                }
            )

    for issue in discovery_state.issues:
        summary.errors += 1
        summary.error_messages.append(f"{issue.relative_path}: {issue.message}")

    if not dry_run:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        manifest_path = dest_root / f"import_manifest_{stamp}.json"
        # Avoid overwriting an earlier manifest created within the same second.
        counter = 1
        while manifest_path.exists():
            manifest_path = dest_root / f"import_manifest_{stamp}_{counter}.json"
            counter += 1

        manifest_payload = {
            "manifest_version": 1,
            "tool_name": "photography-wrapped",
            "tool_version": __version__,
            "imported_at": utc_now_iso(),
            "label": safe_label,
            "source_root": str(src_real),
            "destination_root": str(dest_root),
            "verify_sha256": verify_sha256,
            "summary": {
                "files_scanned": summary.files_scanned,
                "files_copied": summary.files_copied,
                "files_skipped_duplicate": summary.files_skipped_duplicate,
                "collisions": summary.collisions,
                "errors": summary.errors,
                "total_bytes_copied": summary.total_bytes_copied,
                "skipped_symlinks": discovery_state.skipped_symlinks,
            },
            "entries": manifest_entries,
        }
        manifest_path.write_text(
            json.dumps(manifest_payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        summary.manifest_path = str(manifest_path)

        if db_path is not None:
            resolved_db = Path(db_path).expanduser()
            apply_migrations(resolved_db, backup_before_migration=False)
            if summary.errors > 0:
                status = "completed_with_errors"
            elif summary.collisions > 0:
                status = "completed_with_collisions"
            else:
                status = "completed"
            with connect_db(resolved_db, read_only=False) as conn:
                cur = conn.execute(
                    """
                    INSERT INTO import_runs (
                        label, source_root, destination_root, manifest_path,
                        imported_at, verify_sha256,
                        files_scanned, files_copied, files_skipped_duplicate,
                        collisions, errors, total_bytes_copied,
                        tool_version, status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        safe_label,
                        str(src_real),
                        str(dest_root),
                        str(manifest_path),
                        manifest_payload["imported_at"],
                        1 if verify_sha256 else 0,
                        summary.files_scanned,
                        summary.files_copied,
                        summary.files_skipped_duplicate,
                        summary.collisions,
                        summary.errors,
                        summary.total_bytes_copied,
                        __version__,
                        status,
                    ),
                )
                summary.import_run_id = int(cur.lastrowid)
                conn.commit()

    return summary


def list_import_runs(db_path: Path, *, limit: int = 20) -> list[dict[str, Any]]:
    """Return recent staging import runs recorded in SQLite."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "import_runs"):
            return []
        rows = conn.execute(
            """
            SELECT id, label, manifest_path, imported_at, verify_sha256,
                   files_scanned, files_copied, files_skipped_duplicate,
                   collisions, errors, total_bytes_copied, tool_version, status
            FROM import_runs
            ORDER BY id DESC
            LIMIT ?;
            """,
            (max(1, int(limit)),),
        ).fetchall()
    return [dict(r) for r in rows]
