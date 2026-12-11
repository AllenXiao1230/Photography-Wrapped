"""Core read-only Scanner Engine with streaming hashing, deduplication, and safe reconciliation."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Callable

from photography_wrapped import __version__
from photography_wrapped.config import validate_source
from photography_wrapped.db import connect_db, table_exists, upsert_source, utc_now_iso
from photography_wrapped.ingestion.discovery import DiscoveryState, iter_discovered_files
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.models import (
    AppConfig,
    FileTypeInfo,
    PhotoMetadataRecord,
    ScanRunSummary,
    SourceConfig,
    VideoMetadataRecord,
)
from photography_wrapped.scanner.classify import classify_asset
from photography_wrapped.scanner.file_types import (
    detect_file_type_by_name,
    verify_file_signature,
)
from photography_wrapped.scanner.hashing import DEFAULT_CHUNK_SIZE, sha256_file
from photography_wrapped.scanner.metadata import MetadataExtractor
from photography_wrapped.workers.job_control import (
    JobController,
    JobEvent,
    record_job_event,
)

ProgressCallback = Callable[[ScanRunSummary], None]


def _record_scan_error(
    conn: sqlite3.Connection,
    *,
    scan_run_id: int,
    source_id: str,
    path: str,
    stage: str,
    error_type: str,
    message: str,
    retryable: bool,
) -> None:
    conn.execute(
        """
        INSERT INTO scan_errors (
            scan_run_id, source_id, path, stage, error_type, message, created_at, retryable
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?);
        """,
        (
            scan_run_id,
            source_id,
            path,
            stage,
            error_type,
            message[:1000],
            utc_now_iso(),
            1 if retryable else 0,
        ),
    )


def _should_extract_metadata(
    conn: sqlite3.Connection,
    asset_id: int,
    media_type: str,
    *,
    retry_errors: bool,
    extractor: MetadataExtractor,
) -> bool:
    if media_type == "photo":
        row = conn.execute(
            "SELECT metadata_status, retryable FROM photo_metadata WHERE asset_id = ?;",
            (asset_id,),
        ).fetchone()
        if row is None:
            return True
        if retry_errors and int(row["retryable"]) == 1:
            return True
        if row["metadata_status"] == "tool_missing" and extractor.exiftool_path is not None:
            return True
        return False

    if media_type == "video":
        row = conn.execute(
            "SELECT metadata_status, retryable FROM video_metadata WHERE asset_id = ?;",
            (asset_id,),
        ).fetchone()
        if row is None:
            return True
        if retry_errors and int(row["retryable"]) == 1:
            return True
        if row["metadata_status"] == "tool_missing" and extractor.ffprobe_path is not None:
            return True
        return False

    return False


def _upsert_metadata_provenance(
    conn: sqlite3.Connection,
    *,
    asset_id: int,
    source_kind: str,
    field_group: str,
    captured_at_raw: str | None = None,
    captured_at_local: str | None = None,
    captured_at_utc: str | None = None,
    timezone_status: str = "unknown",
    gps_latitude: float | None = None,
    gps_longitude: float | None = None,
    confidence: float | None = None,
    source_asset_id: int | None = None,
    details: dict | None = None,
    extracted_at: str | None = None,
) -> None:
    if not table_exists(conn, "metadata_provenance"):
        return
    conn.execute(
        """
        INSERT INTO metadata_provenance (
            asset_id, source_kind, source_asset_id, field_group,
            captured_at_raw, captured_at_local, captured_at_utc, timezone_status,
            gps_latitude, gps_longitude, confidence, details_json, extracted_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(asset_id, source_kind, field_group) DO UPDATE SET
            source_asset_id = excluded.source_asset_id,
            captured_at_raw = excluded.captured_at_raw,
            captured_at_local = excluded.captured_at_local,
            captured_at_utc = excluded.captured_at_utc,
            timezone_status = excluded.timezone_status,
            gps_latitude = excluded.gps_latitude,
            gps_longitude = excluded.gps_longitude,
            confidence = excluded.confidence,
            details_json = excluded.details_json,
            extracted_at = excluded.extracted_at;
        """,
        (
            asset_id,
            source_kind,
            source_asset_id,
            field_group,
            captured_at_raw,
            captured_at_local,
            captured_at_utc,
            timezone_status,
            gps_latitude,
            gps_longitude,
            confidence,
            json.dumps(details, ensure_ascii=False) if details is not None else None,
            extracted_at or utc_now_iso(),
        ),
    )


def _get_user_timestamp_override(
    conn: sqlite3.Connection, asset_id: int
) -> tuple[str | None, str | None, str | None] | None:
    """Return `(captured_at_local, captured_at_utc, timezone_status)` if user manually overrode capture time."""
    if not table_exists(conn, "user_overrides"):
        return None
    ov = conn.execute(
        """
        SELECT captured_at_local, captured_at_utc, timezone_status
        FROM user_overrides
        WHERE asset_id = ?;
        """,
        (asset_id,),
    ).fetchone()
    if ov is not None and (ov["captured_at_local"] is not None or ov["captured_at_utc"] is not None):
        return (ov["captured_at_local"], ov["captured_at_utc"], ov["timezone_status"] or "unknown")
    return None


def _upsert_photo_metadata(
    conn: sqlite3.Connection, asset_id: int, record: PhotoMetadataRecord
) -> None:
    ts_ov = _get_user_timestamp_override(conn, asset_id)
    eff_raw = record.captured_at_raw
    eff_local = ts_ov[0] if ts_ov else record.captured_at_local
    eff_utc = ts_ov[1] if ts_ov else record.captured_at_utc
    eff_source = "user_override" if ts_ov else record.captured_at_source
    eff_tz = ts_ov[2] if ts_ov else record.timezone_status
    conn.execute(
        """
        INSERT INTO photo_metadata (
            asset_id, captured_at_raw, captured_at_local, captured_at_utc,
            captured_at_source, timezone_status,
            camera_make, camera_model, lens_make, lens_model,
            focal_length_mm, focal_length_35mm_mm, aperture, shutter_seconds,
            iso, exposure_compensation, flash_fired, orientation,
            gps_latitude, gps_longitude, software,
            tool_name, tool_version, extracted_at,
            metadata_status, retryable, metadata_json, content_identifier
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(asset_id) DO UPDATE SET
            captured_at_raw = CASE WHEN photo_metadata.captured_at_source = 'user_override' AND excluded.captured_at_source = 'user_override' THEN photo_metadata.captured_at_raw ELSE excluded.captured_at_raw END,
            captured_at_local = excluded.captured_at_local,
            captured_at_utc = excluded.captured_at_utc,
            captured_at_source = excluded.captured_at_source,
            timezone_status = excluded.timezone_status,
            camera_make = excluded.camera_make,
            camera_model = excluded.camera_model,
            lens_make = excluded.lens_make,
            lens_model = excluded.lens_model,
            focal_length_mm = excluded.focal_length_mm,
            focal_length_35mm_mm = excluded.focal_length_35mm_mm,
            aperture = excluded.aperture,
            shutter_seconds = excluded.shutter_seconds,
            iso = excluded.iso,
            exposure_compensation = excluded.exposure_compensation,
            flash_fired = excluded.flash_fired,
            orientation = excluded.orientation,
            gps_latitude = excluded.gps_latitude,
            gps_longitude = excluded.gps_longitude,
            software = excluded.software,
            tool_name = excluded.tool_name,
            tool_version = excluded.tool_version,
            extracted_at = excluded.extracted_at,
            metadata_status = excluded.metadata_status,
            retryable = excluded.retryable,
            metadata_json = excluded.metadata_json,
            content_identifier = excluded.content_identifier;
        """,
        (
            asset_id,
            eff_raw,
            eff_local,
            eff_utc,
            eff_source,
            eff_tz,
            record.camera_make,
            record.camera_model,
            record.lens_make,
            record.lens_model,
            record.focal_length_mm,
            record.focal_length_35mm_mm,
            record.aperture,
            record.shutter_seconds,
            record.iso,
            record.exposure_compensation,
            None if record.flash_fired is None else (1 if record.flash_fired else 0),
            record.orientation,
            record.gps_latitude,
            record.gps_longitude,
            record.software,
            record.tool_name,
            record.tool_version,
            record.extracted_at,
            record.metadata_status,
            1 if record.retryable else 0,
            record.metadata_json,
            record.content_identifier,
        ),
    )
    if record.metadata_status == "ok":
        _upsert_metadata_provenance(
            conn,
            asset_id=asset_id,
            source_kind="exiftool",
            field_group="full",
            captured_at_raw=record.captured_at_raw,
            captured_at_local=record.captured_at_local,
            captured_at_utc=record.captured_at_utc,
            timezone_status=record.timezone_status,
            gps_latitude=record.gps_latitude,
            gps_longitude=record.gps_longitude,
            confidence=1.0,
            details={
                "tool_version": record.tool_version,
                "captured_at_source": record.captured_at_source,
                "camera_make": record.camera_make,
                "camera_model": record.camera_model,
                "has_content_identifier": record.content_identifier is not None,
            },
            extracted_at=record.extracted_at,
        )


def _upsert_video_metadata(
    conn: sqlite3.Connection, asset_id: int, record: VideoMetadataRecord
) -> None:
    ts_ov = _get_user_timestamp_override(conn, asset_id)
    eff_raw = record.captured_at_raw
    eff_local = ts_ov[0] if ts_ov else record.captured_at_local
    eff_utc = ts_ov[1] if ts_ov else record.captured_at_utc
    eff_source = "user_override" if ts_ov else record.captured_at_source
    eff_tz = ts_ov[2] if ts_ov else record.timezone_status
    conn.execute(
        """
        INSERT INTO video_metadata (
            asset_id, captured_at_raw, captured_at_local, captured_at_utc,
            captured_at_source, timezone_status,
            duration_seconds, video_codec, audio_codec,
            audio_sample_rate, audio_channels,
            width, height, frame_rate, bit_rate,
            pixel_format, color_space, color_transfer, color_primaries, rotation,
            tool_name, tool_version, extracted_at,
            metadata_status, retryable, metadata_json,
            camera_make, camera_model, software,
            gps_latitude, gps_longitude, content_identifier
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(asset_id) DO UPDATE SET
            captured_at_raw = CASE WHEN video_metadata.captured_at_source = 'user_override' AND excluded.captured_at_source = 'user_override' THEN video_metadata.captured_at_raw ELSE excluded.captured_at_raw END,
            captured_at_local = excluded.captured_at_local,
            captured_at_utc = excluded.captured_at_utc,
            captured_at_source = excluded.captured_at_source,
            timezone_status = excluded.timezone_status,
            duration_seconds = excluded.duration_seconds,
            video_codec = excluded.video_codec,
            audio_codec = excluded.audio_codec,
            audio_sample_rate = excluded.audio_sample_rate,
            audio_channels = excluded.audio_channels,
            width = excluded.width,
            height = excluded.height,
            frame_rate = excluded.frame_rate,
            bit_rate = excluded.bit_rate,
            pixel_format = excluded.pixel_format,
            color_space = excluded.color_space,
            color_transfer = excluded.color_transfer,
            color_primaries = excluded.color_primaries,
            rotation = excluded.rotation,
            tool_name = excluded.tool_name,
            tool_version = excluded.tool_version,
            extracted_at = excluded.extracted_at,
            metadata_status = excluded.metadata_status,
            retryable = excluded.retryable,
            metadata_json = excluded.metadata_json,
            camera_make = excluded.camera_make,
            camera_model = excluded.camera_model,
            software = excluded.software,
            gps_latitude = excluded.gps_latitude,
            gps_longitude = excluded.gps_longitude,
            content_identifier = excluded.content_identifier;
        """,
        (
            asset_id,
            eff_raw,
            eff_local,
            eff_utc,
            eff_source,
            eff_tz,
            record.duration_seconds,
            record.video_codec,
            record.audio_codec,
            record.audio_sample_rate,
            record.audio_channels,
            record.width,
            record.height,
            record.frame_rate,
            record.bit_rate,
            record.pixel_format,
            record.color_space,
            record.color_transfer,
            record.color_primaries,
            record.rotation,
            record.tool_name,
            record.tool_version,
            record.extracted_at,
            record.metadata_status,
            1 if record.retryable else 0,
            record.metadata_json,
            record.camera_make,
            record.camera_model,
            record.software,
            record.gps_latitude,
            record.gps_longitude,
            record.content_identifier,
        ),
    )
    if record.metadata_status == "ok":
        source_kind = (
            "iphone_quicktime"
            if (
                record.captured_at_source == "apple_quicktime_creationdate"
                or (record.camera_make and "apple" in record.camera_make.lower())
            )
            else "ffprobe"
        )
        _upsert_metadata_provenance(
            conn,
            asset_id=asset_id,
            source_kind=source_kind,
            field_group="full",
            captured_at_raw=record.captured_at_raw,
            captured_at_local=record.captured_at_local,
            captured_at_utc=record.captured_at_utc,
            timezone_status=record.timezone_status,
            gps_latitude=record.gps_latitude,
            gps_longitude=record.gps_longitude,
            confidence=1.0,
            details={
                "tool_version": record.tool_version,
                "captured_at_source": record.captured_at_source,
                "camera_make": record.camera_make,
                "camera_model": record.camera_model,
                "video_codec": record.video_codec,
                "has_content_identifier": record.content_identifier is not None,
            },
            extracted_at=record.extracted_at,
        )


def _update_asset_classification_if_not_user(
    conn: sqlite3.Connection,
    asset_id: int,
    file_type: FileTypeInfo,
    *,
    source: SourceConfig,
    photo_metadata: PhotoMetadataRecord | None = None,
    video_metadata: VideoMetadataRecord | None = None,
    width: int | None = None,
    height: int | None = None,
    duration_seconds: float | None = None,
    now: str,
) -> None:
    row = conn.execute(
        "SELECT classification_method, width, height, duration_seconds FROM media_assets WHERE id = ?;",
        (asset_id,),
    ).fetchone()
    if row is None:
        return

    new_width = width if width is not None else row["width"]
    new_height = height if height is not None else row["height"]
    new_duration = duration_seconds if duration_seconds is not None else row["duration_seconds"]

    has_user_override = False
    if table_exists(conn, "user_overrides"):
        ov = conn.execute(
            "SELECT asset_role, edit_status FROM user_overrides WHERE asset_id = ?;",
            (asset_id,),
        ).fetchone()
        has_user_override = ov is not None and (
            ov["asset_role"] is not None or ov["edit_status"] is not None
        )

    # Manual user classification ALWAYS takes precedence and is never overwritten.
    if row["classification_method"] == "user" or has_user_override:
        conn.execute(
            """
            UPDATE media_assets
            SET width = ?, height = ?, duration_seconds = ?, updated_at = ?
            WHERE id = ?;
            """,
            (new_width, new_height, new_duration, now, asset_id),
        )
        return

    cls = classify_asset(
        file_type,
        source_type=source.source_type,
        source_id=source.id,
        photo_metadata=photo_metadata,
        video_metadata=video_metadata,
    )
    conn.execute(
        """
        UPDATE media_assets
        SET width = ?, height = ?, duration_seconds = ?,
            asset_role = ?, edit_status = ?,
            classification_method = ?, classification_confidence = ?,
            classification_reason = ?, updated_at = ?
        WHERE id = ?;
        """,
        (
            new_width,
            new_height,
            new_duration,
            cls.asset_role,
            cls.edit_status,
            cls.classification_method,
            cls.classification_confidence,
            cls.classification_reason,
            now,
            asset_id,
        ),
    )


def _cleanup_orphan_asset_if_unreferenced(conn: sqlite3.Connection, old_asset_id: int) -> bool:
    """Delete an asset only when its file location changed content and zero locations remain.

    Never deletes an asset that has been manually classified by the user.
    """
    ref_row = conn.execute(
        "SELECT COUNT(*) AS cnt FROM file_locations WHERE asset_id = ?;",
        (old_asset_id,),
    ).fetchone()
    if ref_row is None or int(ref_row["cnt"]) > 0:
        return False

    asset_row = conn.execute(
        "SELECT classification_method FROM media_assets WHERE id = ?;",
        (old_asset_id,),
    ).fetchone()
    if asset_row is None or asset_row["classification_method"] == "user":
        return False

    conn.execute("DELETE FROM media_assets WHERE id = ?;", (old_asset_id,))
    return True


def _dry_run_source(
    source: SourceConfig,
    *,
    excluded_paths: frozenset[Path] = frozenset(),
) -> ScanRunSummary:
    """Strictly read-only preview scan that never opens or modifies the database."""
    validation = validate_source(source)
    summary = ScanRunSummary(source_id=source.id, status="completed", dry_run=True)

    if validation.is_placeholder or not validation.available or not validation.readable:
        summary.status = "source_unavailable"
        summary.errors_count = 1
        summary.warnings.extend(validation.errors or validation.warnings)
        return summary

    discovery_state = DiscoveryState()
    for item in iter_discovered_files(
        source.resolved_path,
        include_hidden=source.include_hidden,
        supported_only=True,
        excluded_paths=excluded_paths,
        state=discovery_state,
    ):
        summary.files_discovered += 1
        try:
            st = os.stat(item.absolute_path, follow_symlinks=False)
            summary.estimated_bytes += st.st_size
            summary.files_processed += 1
        except OSError as exc:
            summary.errors_count += 1
            summary.warnings.append(f"{item.relative_path}: {exc}")

    if discovery_state.issues:
        summary.errors_count += len(discovery_state.issues)
        for issue in discovery_state.issues:
            summary.warnings.append(f"{issue.relative_path}: {issue.message}")

    if summary.errors_count > 0:
        summary.status = "completed_with_errors"
    return summary


def _upsert_scan_checkpoint(
    conn: sqlite3.Connection,
    *,
    scan_run_id: int,
    source_id: str,
    state: str,
    last_relative_path: str | None,
    files_discovered: int,
    files_processed: int,
    bytes_read: int,
    verify_hashes: bool,
    retry_errors: bool,
) -> None:
    if not table_exists(conn, "scan_checkpoints"):
        return
    conn.execute(
        """
        INSERT INTO scan_checkpoints (
            scan_run_id, source_id, state, last_relative_path,
            files_discovered, files_processed, bytes_read,
            verify_hashes, retry_errors, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(scan_run_id) DO UPDATE SET
            state = excluded.state,
            last_relative_path = excluded.last_relative_path,
            files_discovered = excluded.files_discovered,
            files_processed = excluded.files_processed,
            bytes_read = excluded.bytes_read,
            verify_hashes = excluded.verify_hashes,
            retry_errors = excluded.retry_errors,
            updated_at = excluded.updated_at;
        """,
        (
            scan_run_id,
            source_id,
            state,
            last_relative_path,
            files_discovered,
            files_processed,
            bytes_read,
            1 if verify_hashes else 0,
            1 if retry_errors else 0,
            utc_now_iso(),
        ),
    )


def _bfs_path_key(rel_path: str) -> tuple[int, tuple[str, ...]]:
    """Return a strictly monotonic comparison key matching `iter_discovered_files` BFS order.

    `iter_discovered_files` traverses directories breadth-first with entries sorted by name
    at every directory level, so every yielded relative_path has a strictly increasing
    `(depth, path_parts)` key — unlike plain lexicographical string comparison where
    `'sub/a.jpg' < 'z_root.jpg'` even though `'z_root.jpg'` is visited first.
    """
    parts = tuple(rel_path.split("/"))
    return (len(parts), parts)


def _supersede_paused_checkpoints(
    conn: sqlite3.Connection,
    source_id: str,
    *,
    keep_scan_run_id: int | None = None,
    new_state: str = "cancelled",
) -> int:
    """Clear stale `paused` checkpoints for a source when superseded by a newer scan."""
    if not table_exists(conn, "scan_checkpoints"):
        return 0
    now = utc_now_iso()
    if keep_scan_run_id is not None:
        rows = conn.execute(
            """
            SELECT scan_run_id FROM scan_checkpoints
            WHERE source_id = ? AND state = 'paused' AND scan_run_id != ?;
            """,
            (source_id, keep_scan_run_id),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT scan_run_id FROM scan_checkpoints WHERE source_id = ? AND state = 'paused';",
            (source_id,),
        ).fetchall()
    stale_ids = [int(r["scan_run_id"]) for r in rows]
    for old_id in stale_ids:
        conn.execute(
            "UPDATE scan_checkpoints SET state = ?, updated_at = ? WHERE scan_run_id = ?;",
            (new_state, now, old_id),
        )
        _update_scan_control_state(conn, old_id, "cancelled" if new_state == "cancelled" else "normal")
        conn.execute(
            "UPDATE scan_runs SET finished_at = COALESCE(finished_at, ?) WHERE id = ?;",
            (now, old_id),
        )
    return len(stale_ids)


def create_paused_scan_checkpoint(
    db_path: Path,
    source: SourceConfig,
    *,
    verify_hashes: bool = False,
    retry_errors: bool = False,
) -> ScanRunSummary:
    """Create a pending `paused` scan checkpoint for an unstarted source in a multi-source batch."""
    resolved_db = Path(db_path).expanduser()
    if not resolved_db.exists() or resolved_db.stat().st_size == 0:
        apply_migrations(resolved_db, backup_before_migration=False)
    now = utc_now_iso()
    config_snapshot = {
        "source_id": source.id,
        "source_type": source.source_type,
        "include_hidden": source.include_hidden,
        "follow_symlinks": source.follow_symlinks,
        "verify_hashes": verify_hashes,
        "retry_errors": retry_errors,
        "queued_on_pause": True,
    }
    with connect_db(resolved_db, read_only=False) as conn:
        upsert_source(conn, source, now=now)
        _supersede_paused_checkpoints(conn, source.id, new_state="cancelled")
        cur = conn.execute(
            """
            INSERT INTO scan_runs (
                source_id, started_at, finished_at, status,
                files_discovered, files_processed, assets_created, locations_created,
                errors_count, scanner_version, config_snapshot_json
            )
            VALUES (?, ?, NULL, 'interrupted', 0, 0, 0, 0, 0, ?, ?);
            """,
            (source.id, now, __version__, json.dumps(config_snapshot, ensure_ascii=False)),
        )
        scan_run_id = int(cur.lastrowid)
        _update_scan_control_state(conn, scan_run_id, "paused")
        _upsert_scan_checkpoint(
            conn,
            scan_run_id=scan_run_id,
            source_id=source.id,
            state="paused",
            last_relative_path=None,
            files_discovered=0,
            files_processed=0,
            bytes_read=0,
            verify_hashes=verify_hashes,
            retry_errors=retry_errors,
        )
        record_job_event(
            conn,
            job_type="scan",
            job_ref_id=scan_run_id,
            event_type="paused",
            message=f"Queued source '{source.id}' as paused scan #{scan_run_id} (awaiting resume)",
        )
        conn.commit()
    return ScanRunSummary(source_id=source.id, status="paused", scan_run_id=scan_run_id)


def _update_scan_control_state(
    conn: sqlite3.Connection, scan_run_id: int, control_state: str
) -> None:
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(scan_runs);").fetchall()}
    if "control_state" in cols:
        conn.execute(
            "UPDATE scan_runs SET control_state = ? WHERE id = ?;",
            (control_state, scan_run_id),
        )


def scan_source(
    db_path: Path,
    source: SourceConfig,
    *,
    extractor: MetadataExtractor | None = None,
    dry_run: bool = False,
    verify_hashes: bool = False,
    retry_errors: bool = False,
    hash_chunk_bytes: int = DEFAULT_CHUNK_SIZE,
    commit_batch_size: int = 100,
    excluded_paths: frozenset[Path] = frozenset(),
    progress_callback: ProgressCallback | None = None,
    control: JobController | None = None,
    resume_scan_run_id: int | None = None,
) -> ScanRunSummary:
    """Scan a single configured source in strictly read-only mode.

    Safety guarantees:
    - Never modifies, moves, renames, or deletes source files or writes into source dirs.
    - Never follows symlinks.
    - Never clears existing DB records when a source is unavailable/unmounted.
    - Only marks unseen file_locations as is_available=0 after a 100% clean full walk.
    - `--dry-run` performs zero DB or filesystem writes.
    """
    if not source.read_only or source.follow_symlinks:
        raise ValueError(
            f"Safety violation: source {source.id!r} must enforce read_only=True and follow_symlinks=False."
        )

    if dry_run:
        return _dry_run_source(source, excluded_paths=excluded_paths)

    resolved_db = Path(db_path).expanduser()
    if not resolved_db.exists() or resolved_db.stat().st_size == 0:
        apply_migrations(resolved_db, backup_before_migration=False)
    else:
        with connect_db(resolved_db, read_only=True) as check_conn:
            if not table_exists(check_conn, "sources"):
                apply_migrations(resolved_db, backup_before_migration=False)

    meta_extractor = extractor or MetadataExtractor()
    summary = ScanRunSummary(source_id=source.id, status="running", dry_run=False)

    config_snapshot = {
        "source_id": source.id,
        "source_type": source.source_type,
        "include_hidden": source.include_hidden,
        "follow_symlinks": source.follow_symlinks,
        "verify_hashes": verify_hashes,
        "retry_errors": retry_errors,
        "exiftool_available": meta_extractor.exiftool_path is not None,
        "exiftool_version": meta_extractor.exiftool_version,
        "ffprobe_available": meta_extractor.ffprobe_path is not None,
        "ffprobe_version": meta_extractor.ffprobe_version,
    }

    with connect_db(resolved_db, read_only=False) as conn:
        started_at = utc_now_iso()
        upsert_source(conn, source, now=started_at)

        resume_after_path: str | None = None
        resume_after_key: tuple[int, tuple[str, ...]] | None = None
        prev_files_discovered = 0
        prev_files_processed = 0
        prev_bytes_read = 0
        already_indexed_paths: set[str] = set()

        if resume_scan_run_id is not None and table_exists(conn, "scan_checkpoints"):
            cp_row = conn.execute(
                """
                SELECT scan_run_id, source_id, state, last_relative_path,
                       files_discovered, files_processed, bytes_read,
                       verify_hashes, retry_errors
                FROM scan_checkpoints
                WHERE scan_run_id = ? AND source_id = ? AND state = 'paused';
                """,
                (resume_scan_run_id, source.id),
            ).fetchone()
            if cp_row is None:
                raise ValueError(
                    f"No paused scan checkpoint found for scan_run #{resume_scan_run_id} ({source.id})."
                )
            scan_run_id = int(cp_row["scan_run_id"])
            resume_after_path = cp_row["last_relative_path"]
            if resume_after_path is not None:
                resume_after_key = _bfs_path_key(resume_after_path)
            prev_files_discovered = int(cp_row["files_discovered"] or 0)
            prev_files_processed = int(cp_row["files_processed"] or 0)
            prev_bytes_read = int(cp_row["bytes_read"] or 0)
            verify_hashes = bool(cp_row["verify_hashes"])
            retry_errors = bool(cp_row["retry_errors"])
            summary.scan_run_id = scan_run_id

            # Validate source BEFORE mutating checkpoint state so an unplugged drive
            # NEVER destroys a resumable paused checkpoint!
            validation = validate_source(source)
            if validation.is_placeholder or not validation.available or not validation.readable:
                reason = "; ".join(validation.errors or validation.warnings) or "Source unavailable"
                _record_scan_error(
                    conn,
                    scan_run_id=scan_run_id,
                    source_id=source.id,
                    path=source.id,
                    stage="source_validation",
                    error_type="source_unavailable",
                    message=f"Resume blocked (checkpoint preserved as paused): {reason}",
                    retryable=True,
                )
                record_job_event(
                    conn,
                    job_type="scan",
                    job_ref_id=scan_run_id,
                    level="warning",
                    event_type="source_unavailable",
                    message=f"Cannot resume scan #{scan_run_id} ({source.id}): {reason}",
                )
                conn.commit()
                summary.status = "source_unavailable"
                summary.errors_count = 1
                summary.warnings.append(reason)
                return summary

            run_row = conn.execute(
                "SELECT assets_created, locations_created, errors_count FROM scan_runs WHERE id = ?;",
                (scan_run_id,),
            ).fetchone()
            if run_row:
                summary.assets_created = int(run_row["assets_created"])
                summary.locations_created = int(run_row["locations_created"])
                summary.errors_count = int(run_row["errors_count"])
            summary.estimated_bytes = prev_bytes_read

            if resume_after_key is not None:
                already_indexed_paths = {
                    str(r["relative_path"])
                    for r in conn.execute(
                        "SELECT relative_path FROM file_locations WHERE source_id = ?;",
                        (source.id,),
                    ).fetchall()
                }

            conn.execute(
                "UPDATE scan_runs SET status = 'running', finished_at = NULL WHERE id = ?;",
                (scan_run_id,),
            )
            _update_scan_control_state(conn, scan_run_id, "normal")
            _upsert_scan_checkpoint(
                conn,
                scan_run_id=scan_run_id,
                source_id=source.id,
                state="active",
                last_relative_path=resume_after_path,
                files_discovered=prev_files_discovered,
                files_processed=prev_files_processed,
                bytes_read=prev_bytes_read,
                verify_hashes=verify_hashes,
                retry_errors=retry_errors,
            )
            record_job_event(
                conn,
                job_type="scan",
                job_ref_id=scan_run_id,
                event_type="resumed",
                message=f"Resumed scan #{scan_run_id} for {source.id} after '{resume_after_path}'",
            )
            conn.commit()
        else:
            # Starting a fresh scan supersedes any stale paused checkpoints for this source
            _supersede_paused_checkpoints(conn, source.id, new_state="cancelled")
            cur = conn.execute(
                """
                INSERT INTO scan_runs (
                    source_id, started_at, finished_at, status,
                    files_discovered, files_processed, assets_created, locations_created,
                    errors_count, scanner_version, config_snapshot_json
                )
                VALUES (?, ?, NULL, 'running', 0, 0, 0, 0, 0, ?, ?);
                """,
                (source.id, started_at, __version__, json.dumps(config_snapshot, ensure_ascii=False)),
            )
            scan_run_id = int(cur.lastrowid)
            summary.scan_run_id = scan_run_id
            record_job_event(
                conn,
                job_type="scan",
                job_ref_id=scan_run_id,
                event_type="started",
                message=f"Started read-only scan #{scan_run_id} for source '{source.id}'",
            )

            validation = validate_source(source)
            if validation.is_placeholder or not validation.available or not validation.readable:
                reason = "; ".join(validation.errors or validation.warnings) or "Source unavailable"
                _record_scan_error(
                    conn,
                    scan_run_id=scan_run_id,
                    source_id=source.id,
                    path=source.id,
                    stage="source_validation",
                    error_type="source_unavailable",
                    message=reason,
                    retryable=True,
                )
                summary.status = "source_unavailable"
                summary.errors_count = 1
                summary.warnings.append(reason)
                conn.execute(
                    """
                    UPDATE scan_runs
                    SET finished_at = ?, status = 'source_unavailable', errors_count = 1
                    WHERE id = ?;
                    """,
                    (utc_now_iso(), scan_run_id),
                )
                conn.commit()
                return summary

            _upsert_scan_checkpoint(
                conn,
                scan_run_id=scan_run_id,
                source_id=source.id,
                state="active",
                last_relative_path=None,
                files_discovered=0,
                files_processed=0,
                bytes_read=0,
                verify_hashes=verify_hashes,
                retry_errors=retry_errors,
            )
            conn.commit()

        conn.execute("CREATE TEMP TABLE IF NOT EXISTS _seen_paths (relative_path TEXT PRIMARY KEY);")
        conn.execute("DELETE FROM _seen_paths;")

        discovery_state = DiscoveryState()
        pending_ops = 0
        hashed_count = 0
        last_processed_rel: str | None = resume_after_path
        past_checkpoint = resume_after_key is None
        was_paused = False
        was_cancelled = False
        scan_start_mono = time.monotonic()
        emitted_progress_count = 0
        last_progress_emit_mono = 0.0

        try:
            for item in iter_discovered_files(
                source.resolved_path,
                include_hidden=source.include_hidden,
                supported_only=True,
                excluded_paths=excluded_paths,
                state=discovery_state,
            ):
                # Safe file-boundary Pause / Cancel check BEFORE starting next file.
                if control is not None:
                    if control.is_cancelled():
                        was_cancelled = True
                        break
                    if control.is_paused():
                        was_paused = True
                        break

                summary.files_discovered += 1
                # Always mark path as seen BEFORE stat/hashing (including pre-checkpoint paths on resume!).
                conn.execute(
                    "INSERT OR IGNORE INTO _seen_paths (relative_path) VALUES (?);",
                    (item.relative_path,),
                )

                # Safe BFS-monotonic checkpoint fast-forward:
                # 1. Uses `(depth, parts)` matching `iter_discovered_files` BFS traversal order,
                #    so nested subdirectory files are NEVER falsely skipped.
                # 2. Only skips files already present in `file_locations`, so newly added or
                #    previously-unindexed files before the checkpoint are still safely scanned.
                if resume_after_key is not None and not past_checkpoint:
                    item_key = _bfs_path_key(item.relative_path)
                    if item_key <= resume_after_key:
                        if item.relative_path in already_indexed_paths:
                            summary.files_skipped_unchanged += 1
                            summary.files_processed += 1
                            continue
                    else:
                        past_checkpoint = True

                try:
                    st = os.stat(item.absolute_path, follow_symlinks=False)
                except PermissionError as exc:
                    summary.errors_count += 1
                    _record_scan_error(
                        conn,
                        scan_run_id=scan_run_id,
                        source_id=source.id,
                        path=item.relative_path,
                        stage="stat",
                        error_type="permission_denied",
                        message=str(exc),
                        retryable=True,
                    )
                    continue
                except OSError as exc:
                    summary.errors_count += 1
                    _record_scan_error(
                        conn,
                        scan_run_id=scan_run_id,
                        source_id=source.id,
                        path=item.relative_path,
                        stage="stat",
                        error_type="io_error",
                        message=str(exc),
                        retryable=True,
                    )
                    continue

                now = utc_now_iso()
                summary.estimated_bytes += st.st_size
                file_type = detect_file_type_by_name(item.file_name)

                existing_loc = conn.execute(
                    """
                    SELECT id, asset_id, mtime_ns, size_bytes
                    FROM file_locations
                    WHERE source_id = ? AND relative_path = ?;
                    """,
                    (source.id, item.relative_path),
                ).fetchone()

                unchanged_fast_path = (
                    existing_loc is not None
                    and not verify_hashes
                    and int(existing_loc["size_bytes"]) == st.st_size
                    and int(existing_loc["mtime_ns"]) == st.st_mtime_ns
                )

                if unchanged_fast_path:
                    asset_id = int(existing_loc["asset_id"])
                    conn.execute(
                        """
                        UPDATE file_locations
                        SET absolute_path_snapshot = ?, is_available = 1, last_seen_at = ?
                        WHERE id = ?;
                        """,
                        (str(item.absolute_path), now, int(existing_loc["id"])),
                    )
                    conn.execute(
                        "UPDATE media_assets SET last_seen_at = ? WHERE id = ?;",
                        (now, asset_id),
                    )
                    summary.files_skipped_unchanged += 1
                    summary.files_processed += 1
                else:
                    try:
                        file_type = verify_file_signature(item.absolute_path, file_type)
                    except PermissionError as exc:
                        summary.errors_count += 1
                        _record_scan_error(
                            conn,
                            scan_run_id=scan_run_id,
                            source_id=source.id,
                            path=item.relative_path,
                            stage="file_type",
                            error_type="permission_denied",
                            message=str(exc),
                            retryable=True,
                        )
                        continue
                    except OSError as exc:
                        summary.errors_count += 1
                        _record_scan_error(
                            conn,
                            scan_run_id=scan_run_id,
                            source_id=source.id,
                            path=item.relative_path,
                            stage="file_type",
                            error_type="io_error",
                            message=str(exc),
                            retryable=True,
                        )
                        continue

                    if not file_type.signature_ok:
                        sig_error_type = (
                            "corrupt_file"
                            if file_type.signature_note == "empty_file"
                            else "signature_mismatch"
                        )
                        summary.errors_count += 1
                        _record_scan_error(
                            conn,
                            scan_run_id=scan_run_id,
                            source_id=source.id,
                            path=item.relative_path,
                            stage="file_type",
                            error_type=sig_error_type,
                            message=(
                                f"Extension '.{file_type.extension}' failed signature check: "
                                f"{file_type.signature_note}"
                            ),
                            retryable=False,
                        )

                    try:
                        digest = sha256_file(item.absolute_path, chunk_size=hash_chunk_bytes)
                        hashed_count += 1
                    except PermissionError as exc:
                        summary.errors_count += 1
                        _record_scan_error(
                            conn,
                            scan_run_id=scan_run_id,
                            source_id=source.id,
                            path=item.relative_path,
                            stage="hashing",
                            error_type="permission_denied",
                            message=str(exc),
                            retryable=True,
                        )
                        continue
                    except OSError as exc:
                        summary.errors_count += 1
                        _record_scan_error(
                            conn,
                            scan_run_id=scan_run_id,
                            source_id=source.id,
                            path=item.relative_path,
                            stage="hashing",
                            error_type="io_error",
                            message=str(exc),
                            retryable=True,
                        )
                        continue

                    existing_asset = conn.execute(
                        "SELECT id FROM media_assets WHERE sha256 = ?;",
                        (digest,),
                    ).fetchone()

                    if existing_asset is None:
                        initial_cls = classify_asset(
                            file_type,
                            source_type=source.source_type,
                            source_id=source.id,
                            photo_metadata=None,
                        )
                        asset_cur = conn.execute(
                            """
                            INSERT INTO media_assets (
                                sha256, media_type, file_format, file_size,
                                asset_role, edit_status,
                                classification_method, classification_confidence,
                                classification_reason,
                                first_seen_at, last_seen_at, created_at, updated_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                            """,
                            (
                                digest,
                                file_type.media_type,
                                file_type.file_format,
                                st.st_size,
                                initial_cls.asset_role,
                                initial_cls.edit_status,
                                initial_cls.classification_method,
                                initial_cls.classification_confidence,
                                initial_cls.classification_reason,
                                now,
                                now,
                                now,
                                now,
                            ),
                        )
                        asset_id = int(asset_cur.lastrowid)
                        summary.assets_created += 1
                    else:
                        asset_id = int(existing_asset["id"])
                        conn.execute(
                            "UPDATE media_assets SET last_seen_at = ?, updated_at = ? WHERE id = ?;",
                            (now, now, asset_id),
                        )

                    if existing_loc is None:
                        conn.execute(
                            """
                            INSERT INTO file_locations (
                                asset_id, source_id, relative_path, absolute_path_snapshot,
                                file_name, extension, mtime_ns, size_bytes,
                                is_available, first_seen_at, last_seen_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?);
                            """,
                            (
                                asset_id,
                                source.id,
                                item.relative_path,
                                str(item.absolute_path),
                                item.file_name,
                                file_type.extension,
                                st.st_mtime_ns,
                                st.st_size,
                                now,
                                now,
                            ),
                        )
                        summary.locations_created += 1
                    else:
                        old_asset_id = int(existing_loc["asset_id"])
                        conn.execute(
                            """
                            UPDATE file_locations
                            SET asset_id = ?, absolute_path_snapshot = ?,
                                file_name = ?, extension = ?,
                                mtime_ns = ?, size_bytes = ?,
                                is_available = 1, last_seen_at = ?
                            WHERE id = ?;
                            """,
                            (
                                asset_id,
                                str(item.absolute_path),
                                item.file_name,
                                file_type.extension,
                                st.st_mtime_ns,
                                st.st_size,
                                now,
                                int(existing_loc["id"]),
                            ),
                        )
                        if old_asset_id != asset_id:
                            if _cleanup_orphan_asset_if_unreferenced(conn, old_asset_id):
                                summary.orphan_assets_cleaned += 1

                    summary.files_processed += 1

                # Metadata extraction (photos -> ExifTool, videos -> FFprobe)
                if _should_extract_metadata(
                    conn,
                    asset_id,
                    file_type.media_type,
                    retry_errors=retry_errors,
                    extractor=meta_extractor,
                ):
                    if file_type.media_type == "photo":
                        photo_rec = meta_extractor.extract_photo(item.absolute_path)
                        _upsert_photo_metadata(conn, asset_id, photo_rec)
                        _update_asset_classification_if_not_user(
                            conn,
                            asset_id,
                            file_type,
                            source=source,
                            photo_metadata=photo_rec,
                            width=photo_rec.width,
                            height=photo_rec.height,
                            now=now,
                        )
                        if photo_rec.metadata_status == "ok":
                            summary.metadata_extracted += 1
                        elif photo_rec.metadata_status != "metadata_empty":
                            summary.metadata_errors += 1
                            summary.errors_count += 1
                            _record_scan_error(
                                conn,
                                scan_run_id=scan_run_id,
                                source_id=source.id,
                                path=item.relative_path,
                                stage="metadata",
                                error_type=photo_rec.metadata_status,
                                message=photo_rec.error_message or photo_rec.metadata_status,
                                retryable=photo_rec.retryable,
                            )

                    elif file_type.media_type == "video":
                        video_rec = meta_extractor.extract_video(item.absolute_path)
                        _upsert_video_metadata(conn, asset_id, video_rec)
                        _update_asset_classification_if_not_user(
                            conn,
                            asset_id,
                            file_type,
                            source=source,
                            video_metadata=video_rec,
                            width=video_rec.width,
                            height=video_rec.height,
                            duration_seconds=video_rec.duration_seconds,
                            now=now,
                        )
                        if video_rec.metadata_status == "ok":
                            summary.metadata_extracted += 1
                        elif video_rec.metadata_status != "metadata_empty":
                            summary.metadata_errors += 1
                            summary.errors_count += 1
                            _record_scan_error(
                                conn,
                                scan_run_id=scan_run_id,
                                source_id=source.id,
                                path=item.relative_path,
                                stage="metadata",
                                error_type=video_rec.metadata_status,
                                message=video_rec.error_message or video_rec.metadata_status,
                                retryable=video_rec.retryable,
                            )

                if past_checkpoint:
                    last_processed_rel = item.relative_path
                pending_ops += 1
                should_flush = pending_ops >= commit_batch_size or (
                    control is not None and (control.is_paused() or control.is_cancelled())
                )
                if should_flush:
                    _upsert_scan_checkpoint(
                        conn,
                        scan_run_id=scan_run_id,
                        source_id=source.id,
                        state="active",
                        last_relative_path=last_processed_rel,
                        files_discovered=max(summary.files_discovered, prev_files_discovered)
                        if not past_checkpoint
                        else summary.files_discovered,
                        files_processed=max(summary.files_processed, prev_files_processed)
                        if not past_checkpoint
                        else summary.files_processed,
                        bytes_read=max(summary.estimated_bytes, prev_bytes_read)
                        if not past_checkpoint
                        else summary.estimated_bytes,
                        verify_hashes=verify_hashes,
                        retry_errors=retry_errors,
                    )
                    conn.commit()
                    pending_ops = 0
                    if progress_callback:
                        progress_callback(summary)

                if control is not None:
                    now_mono = time.monotonic()
                    should_emit = (
                        emitted_progress_count < 5
                        or (now_mono - last_progress_emit_mono) >= 0.08
                        or control.is_paused()
                        or control.is_cancelled()
                    )
                    if should_emit:
                        elapsed = max(0.001, now_mono - scan_start_mono)
                        rate_bps = max(0, summary.estimated_bytes - prev_bytes_read) / elapsed
                        control.emit(
                            JobEvent(
                                job_type="scan",
                                job_ref_id=scan_run_id,
                                event_type="progress",
                                message=f"Scanning {item.relative_path}",
                                payload={
                                    "scan_run_id": scan_run_id,
                                    "source_id": source.id,
                                    "current_file": item.relative_path,
                                    "discovered": summary.files_discovered,
                                    "hashed": hashed_count,
                                    "metadata_parsed": summary.metadata_extracted,
                                    "indexed": summary.files_processed,
                                    "skipped": summary.files_skipped_unchanged,
                                    "failed": summary.errors_count,
                                    "bytes_read": summary.estimated_bytes,
                                    "bytes_per_sec": round(rate_bps, 1),
                                    "elapsed_seconds": round(elapsed, 2),
                                },
                            )
                        )
                        emitted_progress_count += 1
                        last_progress_emit_mono = now_mono
                    if control.is_cancelled():
                        was_cancelled = True
                        break
                    if control.is_paused():
                        was_paused = True
                        break

            # Handle cooperative Pause or Cancel at clean file boundary:
            # NEVER reconcile/mark unseen files missing on paused or cancelled runs!
            if was_paused or was_cancelled:
                ctrl_state = "cancelled" if was_cancelled else "paused"
                summary.status = ctrl_state
                if not past_checkpoint:
                    # Paused again during pre-checkpoint fast-forward: never regress saved counters!
                    summary.files_discovered = max(summary.files_discovered, prev_files_discovered)
                    summary.files_processed = max(summary.files_processed, prev_files_processed)
                    summary.estimated_bytes = max(summary.estimated_bytes, prev_bytes_read)
                    last_processed_rel = resume_after_path
                _upsert_scan_checkpoint(
                    conn,
                    scan_run_id=scan_run_id,
                    source_id=source.id,
                    state=ctrl_state,
                    last_relative_path=last_processed_rel,
                    files_discovered=summary.files_discovered,
                    files_processed=summary.files_processed,
                    bytes_read=summary.estimated_bytes,
                    verify_hashes=verify_hashes,
                    retry_errors=retry_errors,
                )
                _update_scan_control_state(conn, scan_run_id, ctrl_state)
                conn.execute(
                    """
                    UPDATE scan_runs
                    SET finished_at = ?,
                        status = 'interrupted',
                        files_discovered = ?,
                        files_processed = ?,
                        assets_created = ?,
                        locations_created = ?,
                        errors_count = ?
                    WHERE id = ?;
                    """,
                    (
                        utc_now_iso() if was_cancelled else None,
                        summary.files_discovered,
                        summary.files_processed,
                        summary.assets_created,
                        summary.locations_created,
                        summary.errors_count,
                        scan_run_id,
                    ),
                )
                record_job_event(
                    conn,
                    job_type="scan",
                    job_ref_id=scan_run_id,
                    event_type=ctrl_state,
                    message=f"Scan #{scan_run_id} ({source.id}) {ctrl_state} safely at '{last_processed_rel}'",
                    payload={"last_relative_path": last_processed_rel},
                )
                conn.commit()
                if control is not None:
                    control.emit(
                        JobEvent(
                            job_type="scan",
                            job_ref_id=scan_run_id,
                            event_type=ctrl_state,
                            message=f"Scan #{scan_run_id} {ctrl_state}",
                            payload=summary.__dict__,
                        )
                    )
                return summary

            # Record any discovery-level directory errors.
            for issue in discovery_state.issues:
                summary.errors_count += 1
                summary.warnings.append(f"{issue.relative_path}: {issue.message}")
                _record_scan_error(
                    conn,
                    scan_run_id=scan_run_id,
                    source_id=source.id,
                    path=issue.relative_path,
                    stage="discovery",
                    error_type=issue.error_type,
                    message=issue.message,
                    retryable=issue.retryable,
                )

            # SAFETY RULE (§10.2 & §17.3): ONLY reconcile missing file_locations
            # after a 100% clean, complete directory walk without traversal errors.
            if not discovery_state.incomplete:
                missing_cur = conn.execute(
                    """
                    UPDATE file_locations
                    SET is_available = 0
                    WHERE source_id = ?
                      AND is_available = 1
                      AND relative_path NOT IN (SELECT relative_path FROM _seen_paths);
                    """,
                    (source.id,),
                )
                summary.locations_marked_missing = max(0, missing_cur.rowcount)
            else:
                summary.warnings.append(
                    "Directory traversal was incomplete; skipped marking unseen files as missing."
                )

            summary.status = (
                "completed_with_errors" if summary.errors_count > 0 else "completed"
            )
            conn.execute(
                """
                UPDATE scan_runs
                SET finished_at = ?,
                    status = ?,
                    files_discovered = ?,
                    files_processed = ?,
                    assets_created = ?,
                    locations_created = ?,
                    errors_count = ?
                WHERE id = ?;
                """,
                (
                    utc_now_iso(),
                    summary.status,
                    summary.files_discovered,
                    summary.files_processed,
                    summary.assets_created,
                    summary.locations_created,
                    summary.errors_count,
                    scan_run_id,
                ),
            )
            _upsert_scan_checkpoint(
                conn,
                scan_run_id=scan_run_id,
                source_id=source.id,
                state="completed",
                last_relative_path=last_processed_rel,
                files_discovered=summary.files_discovered,
                files_processed=summary.files_processed,
                bytes_read=summary.estimated_bytes,
                verify_hashes=verify_hashes,
                retry_errors=retry_errors,
            )
            _supersede_paused_checkpoints(
                conn, source.id, keep_scan_run_id=scan_run_id, new_state="completed"
            )
            _update_scan_control_state(conn, scan_run_id, "normal")
            record_job_event(
                conn,
                job_type="scan",
                job_ref_id=scan_run_id,
                event_type=summary.status,
                message=(
                    f"Scan #{scan_run_id} ({source.id}) finished: "
                    f"processed={summary.files_processed}, new_assets={summary.assets_created}, errors={summary.errors_count}"
                ),
            )
            conn.commit()
            if progress_callback:
                progress_callback(summary)
            if control is not None:
                control.emit(
                    JobEvent(
                        job_type="scan",
                        job_ref_id=scan_run_id,
                        event_type=summary.status,
                        message=f"Scan #{scan_run_id} finished ({summary.status})",
                        payload=summary.__dict__,
                    )
                )
            return summary

        except KeyboardInterrupt:
            conn.rollback()
            summary.status = "interrupted"
            _upsert_scan_checkpoint(
                conn,
                scan_run_id=scan_run_id,
                source_id=source.id,
                state="cancelled",
                last_relative_path=last_processed_rel,
                files_discovered=summary.files_discovered,
                files_processed=summary.files_processed,
                bytes_read=summary.estimated_bytes,
                verify_hashes=verify_hashes,
                retry_errors=retry_errors,
            )
            _update_scan_control_state(conn, scan_run_id, "cancelled")
            conn.execute(
                """
                UPDATE scan_runs
                SET finished_at = ?, status = 'interrupted',
                    files_discovered = ?, files_processed = ?,
                    assets_created = ?, locations_created = ?, errors_count = ?
                WHERE id = ?;
                """,
                (
                    utc_now_iso(),
                    summary.files_discovered,
                    summary.files_processed,
                    summary.assets_created,
                    summary.locations_created,
                    summary.errors_count,
                    scan_run_id,
                ),
            )
            conn.commit()
            raise
        except Exception as exc:
            conn.rollback()
            summary.status = "failed"
            summary.errors_count += 1
            _upsert_scan_checkpoint(
                conn,
                scan_run_id=scan_run_id,
                source_id=source.id,
                state="failed",
                last_relative_path=last_processed_rel,
                files_discovered=summary.files_discovered,
                files_processed=summary.files_processed,
                bytes_read=summary.estimated_bytes,
                verify_hashes=verify_hashes,
                retry_errors=retry_errors,
            )
            _record_scan_error(
                conn,
                scan_run_id=scan_run_id,
                source_id=source.id,
                path=source.id,
                stage="reconcile",
                error_type="unexpected_error",
                message=str(exc),
                retryable=True,
            )
            conn.execute(
                """
                UPDATE scan_runs
                SET finished_at = ?, status = 'failed',
                    files_discovered = ?, files_processed = ?,
                    assets_created = ?, locations_created = ?, errors_count = ?
                WHERE id = ?;
                """,
                (
                    utc_now_iso(),
                    summary.files_discovered,
                    summary.files_processed,
                    summary.assets_created,
                    summary.locations_created,
                    summary.errors_count,
                    scan_run_id,
                ),
            )
            conn.commit()
            raise


def scan_sources(
    config: AppConfig,
    *,
    source_ids: list[str] | None = None,
    dry_run: bool = False,
    verify_hashes: bool = False,
    retry_errors: bool = False,
    extractor: MetadataExtractor | None = None,
    progress_callback: ProgressCallback | None = None,
) -> list[ScanRunSummary]:
    """Scan enabled configured sources (or a specific list of source IDs)."""
    if source_ids:
        by_id = {s.id: s for s in config.sources}
        missing_ids = [sid for sid in source_ids if sid not in by_id]
        if missing_ids:
            raise ValueError(f"Unknown source id(s): {', '.join(missing_ids)}")
        targets = [by_id[sid] for sid in source_ids]
    else:
        targets = [s for s in config.sources if s.enabled]

    if not dry_run:
        apply_migrations(
            config.database_path,
            backup_dir=config.backup_path,
            backup_before_migration=config.backup_before_migration,
            keep_last_backups=config.backup_keep_last,
        )

    meta_extractor = extractor or MetadataExtractor(
        exiftool_path=config.exiftool_path,
        ffprobe_path=config.ffprobe_path,
        exiftool_timeout_seconds=config.exiftool_timeout_seconds,
        ffprobe_timeout_seconds=config.ffprobe_timeout_seconds,
    )

    internal_excluded = frozenset(
        {
            config.output_path,
            config.backup_path,
            config.log_path,
            config.database_path.parent,
        }
    )

    results: list[ScanRunSummary] = []
    for source in targets:
        res = scan_source(
            config.database_path,
            source,
            extractor=meta_extractor,
            dry_run=dry_run,
            verify_hashes=verify_hashes,
            retry_errors=retry_errors,
            hash_chunk_bytes=config.hash_chunk_bytes,
            commit_batch_size=config.commit_batch_size,
            excluded_paths=internal_excluded,
            progress_callback=progress_callback,
        )
        results.append(res)
    return results


def list_scan_errors(
    db_path: Path,
    *,
    source_id: str | None = None,
    stage: str | None = None,
    error_type: str | None = None,
    retryable_only: bool = False,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Query scan_errors with GUI-ready filters (source, stage, error_type, retryable)."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    clauses: list[str] = []
    params: list[Any] = []
    if source_id:
        clauses.append("source_id = ?")
        params.append(source_id)
    if stage:
        clauses.append("stage = ?")
        params.append(stage)
    if error_type:
        clauses.append("error_type = ?")
        params.append(error_type)
    if retryable_only:
        clauses.append("retryable = 1")
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(max(1, int(limit)))
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "scan_errors"):
            return []
        rows = conn.execute(
            f"""
            SELECT id, scan_run_id, source_id, path, stage, error_type, message, created_at, retryable
            FROM scan_errors
            {where_sql}
            ORDER BY id DESC
            LIMIT ?;
            """,
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def list_scan_runs(db_path: Path, *, source_id: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
    """Query recent scan runs including effective GUI control state."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "scan_runs"):
            return []
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(scan_runs);").fetchall()}
        ctrl_expr = "control_state" if "control_state" in cols else "'normal' AS control_state"
        where = "WHERE source_id = ?" if source_id else ""
        params: list[Any] = [source_id] if source_id else []
        params.append(max(1, int(limit)))
        rows = conn.execute(
            f"""
            SELECT id, source_id, started_at, finished_at, status, {ctrl_expr},
                   files_discovered, files_processed, assets_created, locations_created,
                   errors_count, scanner_version
            FROM scan_runs
            {where}
            ORDER BY id DESC
            LIMIT ?;
            """,
            params,
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        if item["status"] == "interrupted" and item.get("control_state") in ("paused", "cancelled"):
            item["effective_status"] = item["control_state"]
        else:
            item["effective_status"] = item["status"]
        out.append(item)
    return out
