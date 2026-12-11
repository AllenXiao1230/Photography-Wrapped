"""Desktop GUI Library & Inspector read-only detail query service and safe App-Cache maintenance."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db, table_exists
from photography_wrapped.media.thumbnails import ThumbnailSafetyError
from photography_wrapped.review.collections import list_collections
from photography_wrapped.review.corrections import get_asset_provenance
from photography_wrapped.review.labels import get_asset_labels
from photography_wrapped.scanner.file_types import detect_file_type_by_name, verify_file_signature
from photography_wrapped.scanner.metadata import MetadataExtractor
from photography_wrapped.scanner.relations import list_relations


def get_asset_inspector_detail(db_path: Path, asset_id: int) -> dict[str, Any] | None:
    """Return full local Inspector data for a single asset including provenance & scan runs."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return None
    with connect_db(resolved, read_only=True) as conn:
        asset = conn.execute("SELECT * FROM media_assets WHERE id = ?;", (asset_id,)).fetchone()
        if asset is None:
            return None
        photo = conn.execute(
            "SELECT * FROM photo_metadata WHERE asset_id = ?;", (asset_id,)
        ).fetchone()
        video = conn.execute(
            "SELECT * FROM video_metadata WHERE asset_id = ?;", (asset_id,)
        ).fetchone()
        locations = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, source_id, relative_path, absolute_path_snapshot,
                       file_name, extension, size_bytes, is_available,
                       first_seen_at, last_seen_at
                FROM file_locations
                WHERE asset_id = ?
                ORDER BY is_available DESC, source_id ASC, relative_path ASC;
                """,
                (asset_id,),
            ).fetchall()
        ]
        source_ids = sorted({str(l["source_id"]) for l in locations})
        scan_runs: list[dict[str, Any]] = []
        if source_ids and table_exists(conn, "scan_runs"):
            for sid in source_ids:
                sr = conn.execute(
                    """
                    SELECT id, source_id, started_at, finished_at, status,
                           files_processed, errors_count, scanner_version
                    FROM scan_runs
                    WHERE source_id = ?
                    ORDER BY id DESC LIMIT 1;
                    """,
                    (sid,),
                ).fetchone()
                if sr:
                    scan_runs.append(dict(sr))

        override = None
        if table_exists(conn, "user_overrides"):
            ov = conn.execute(
                "SELECT * FROM user_overrides WHERE asset_id = ?;", (asset_id,)
            ).fetchone()
            override = dict(ov) if ov else None

        thumb_path = None
        if table_exists(conn, "thumbnails"):
            tr = conn.execute(
                """
                SELECT cache_path FROM thumbnails
                WHERE asset_id = ? AND status = 'ok'
                ORDER BY CASE variant
                    WHEN 'thumb_400' THEN 1
                    WHEN 'video_poster' THEN 2
                    WHEN 'preview_1600' THEN 3
                    ELSE 4 END
                LIMIT 1;
                """,
                (asset_id,),
            ).fetchone()
            if tr and Path(str(tr["cache_path"])).is_file():
                thumb_path = str(tr["cache_path"])

        in_collections: list[str] = []
        if table_exists(conn, "collection_items"):
            in_collections = [
                str(r["slug"])
                for r in conn.execute(
                    """
                    SELECT c.slug FROM collection_items ci
                    JOIN collections c ON c.id = ci.collection_id
                    WHERE ci.asset_id = ?
                    ORDER BY c.slug ASC;
                    """,
                    (asset_id,),
                ).fetchall()
            ]

    return {
        "asset": dict(asset),
        "photo_metadata": dict(photo) if photo else None,
        "video_metadata": dict(video) if video else None,
        "locations": locations,
        "scan_runs": scan_runs,
        "override": override,
        "thumb_path": thumb_path,
        "labels": get_asset_labels(resolved, asset_id),
        "relations": list_relations(resolved, asset_id=asset_id, limit=50),
        "provenance": get_asset_provenance(resolved, asset_id),
        "in_collections": in_collections,
        "all_collections": list_collections(resolved),
    }


def get_cached_thumbnails_map(db_path: Path, asset_ids: list[int]) -> dict[int, str]:
    """Return {asset_id: cache_path} for already-cached valid thumbnails."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists() or not asset_ids:
        return {}
    ph = ",".join("?" for _ in asset_ids)
    out: dict[int, str] = {}
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "thumbnails"):
            return {}
        rows = conn.execute(
            f"""
            SELECT asset_id, cache_path, variant
            FROM thumbnails
            WHERE status = 'ok' AND asset_id IN ({ph})
            ORDER BY CASE variant WHEN 'thumb_400' THEN 1 WHEN 'video_poster' THEN 2 ELSE 3 END;
            """,
            asset_ids,
        ).fetchall()
    for r in rows:
        aid = int(r["asset_id"])
        if aid not in out and Path(str(r["cache_path"])).is_file():
            out[aid] = str(r["cache_path"])
    return out


def clear_app_thumbnail_cache(
    db_path: Path,
    cache_dir: Path,
    *,
    confirm_cache_dir: str,
) -> dict[str, Any]:
    """Safely clear ONLY App-generated thumbnail cache files inside `cache_dir`.

    Safety guarantees:
    - Requires exact path confirmation (`confirm_cache_dir`).
    - Refuses to touch anything if `cache_dir` overlaps any configured source directory.
    - Only deletes files recorded in SQLite `thumbnails` that reside strictly inside `cache_dir`.
    """
    resolved_cache = Path(cache_dir).expanduser().resolve()
    if Path(confirm_cache_dir).expanduser().resolve() != resolved_cache:
        raise ThumbnailSafetyError("確認的快取目錄路徑不符，已中止清理。")

    resolved_db = Path(db_path).expanduser()
    if not resolved_db.exists():
        return {"files_removed": 0, "rows_cleared": 0, "cache_dir": str(resolved_cache)}

    with connect_db(resolved_db, read_only=False) as conn:
        if table_exists(conn, "sources"):
            for srow in conn.execute("SELECT configured_path FROM sources;").fetchall():
                raw_p = str(srow["configured_path"])
                if raw_p.startswith(("immich://", "http://", "https://")):
                    continue
                src_real = Path(raw_p).expanduser().resolve()
                if (
                    resolved_cache == src_real
                    or resolved_cache.is_relative_to(src_real)
                    or src_real.is_relative_to(resolved_cache)
                ):
                    raise ThumbnailSafetyError(
                        "快取目錄與已設定的唯讀素材來源重疊，已拒絕清理動作！"
                    )
        if not table_exists(conn, "thumbnails"):
            return {"files_removed": 0, "rows_cleared": 0, "cache_dir": str(resolved_cache)}

        rows = conn.execute("SELECT id, cache_path FROM thumbnails;").fetchall()
        removed = 0
        for r in rows:
            raw_p = Path(str(r["cache_path"])).expanduser()
            # Check symlink BEFORE `.resolve()` so a symlink inside cache_dir is never followed!
            if raw_p.is_symlink():
                continue
            p = raw_p.resolve()
            if p.is_relative_to(resolved_cache) and p.is_file():
                p.unlink()
                removed += 1
        cur = conn.execute("DELETE FROM thumbnails;")
        conn.commit()
        cleared = max(0, cur.rowcount)

    return {
        "files_removed": removed,
        "rows_cleared": cleared,
        "cache_dir": str(resolved_cache),
    }


def validate_single_media_readonly(file_path: Path) -> dict[str, Any]:
    """Strictly read-only inspection of a single real media file (X-M5 RAF/JPEG/MOV, iPhone HEIC, etc.).

    Zero copies, zero writes, zero modifications to the source file or its directory.
    """
    target = Path(file_path).expanduser()
    if not target.is_file():
        raise FileNotFoundError(f"找不到指定檔案：{target}")
    ft = verify_file_signature(target, detect_file_type_by_name(target.name))
    extractor = MetadataExtractor()
    result: dict[str, Any] = {
        "file_name": target.name,
        "size_bytes": target.stat().st_size,
        "media_type": ft.media_type,
        "file_format": ft.file_format,
        "is_raw": ft.is_raw,
        "signature_ok": ft.signature_ok,
        "signature_note": ft.signature_note,
        "read_only": True,
    }
    if ft.media_type == "photo":
        rec = extractor.extract_photo(target)
        result["metadata"] = {
            "status": rec.metadata_status,
            "camera_make": rec.camera_make,
            "camera_model": rec.camera_model,
            "lens_model": rec.lens_model,
            "captured_at_local": rec.captured_at_local,
            "captured_at_utc": rec.captured_at_utc,
            "captured_at_source": rec.captured_at_source,
            "timezone_status": rec.timezone_status,
            "focal_length_mm": rec.focal_length_mm,
            "aperture": rec.aperture,
            "iso": rec.iso,
            "width": rec.width,
            "height": rec.height,
            "has_gps": rec.gps_latitude is not None and rec.gps_longitude is not None,
            "tool": f"{rec.tool_name} {rec.tool_version or ''}".strip(),
            "error": rec.error_message,
        }
    elif ft.media_type == "video":
        rec_v = extractor.extract_video(target)
        result["metadata"] = {
            "status": rec_v.metadata_status,
            "camera_make": rec_v.camera_make,
            "camera_model": rec_v.camera_model,
            "captured_at_local": rec_v.captured_at_local,
            "captured_at_utc": rec_v.captured_at_utc,
            "timezone_status": rec_v.timezone_status,
            "duration_seconds": rec_v.duration_seconds,
            "video_codec": rec_v.video_codec,
            "audio_codec": rec_v.audio_codec,
            "width": rec_v.width,
            "height": rec_v.height,
            "frame_rate": rec_v.frame_rate,
            "has_gps": rec_v.gps_latitude is not None and rec_v.gps_longitude is not None,
            "tool": f"{rec_v.tool_name} {rec_v.tool_version or ''}".strip(),
            "error": rec_v.error_message,
        }
    else:
        result["metadata"] = {"status": "non_photo_video", "note": "Sidecar or auxiliary file"}
    return result
