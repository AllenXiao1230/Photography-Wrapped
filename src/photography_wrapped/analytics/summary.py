"""Unified SQLite analytics foundation layer (Master Plan §12 & §19 Task 6)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped import __version__
from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.migrations import get_schema_version
from photography_wrapped.scanner.file_types import RAW_EXTENSIONS


def _rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(numerator / denominator, 4)


def build_analytics_summary(db_path: Path) -> dict[str, Any]:
    """Build a reproducible, versioned analytics snapshot directly from SQLite.

    Always reports `unique_assets` alongside `physical_files` so duplicates never
    inflate unique asset counts, and separates sidecars from photo/video totals.
    """
    resolved = Path(db_path).expanduser()
    schema_version = get_schema_version(resolved)
    raw_placeholders = ",".join("?" for _ in RAW_EXTENSIONS)
    raw_params = tuple(sorted(RAW_EXTENSIONS))

    with connect_db(resolved, read_only=True) as conn:
        # Overall counts (available physical locations vs unique assets with >=1 available location)
        physical_avail = int(
            conn.execute(
                "SELECT COUNT(*) FROM file_locations WHERE is_available = 1;"
            ).fetchone()[0]
        )
        physical_missing = int(
            conn.execute(
                "SELECT COUNT(*) FROM file_locations WHERE is_available = 0;"
            ).fetchone()[0]
        )
        physical_bytes_avail = int(
            conn.execute(
                "SELECT COALESCE(SUM(size_bytes), 0) FROM file_locations WHERE is_available = 1;"
            ).fetchone()[0]
        )

        unique_avail_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt, COALESCE(SUM(file_size), 0) AS bytes
            FROM media_assets
            WHERE id IN (SELECT DISTINCT asset_id FROM file_locations WHERE is_available = 1);
            """
        ).fetchone()
        unique_avail = int(unique_avail_row["cnt"])
        unique_bytes_avail = int(unique_avail_row["bytes"])

        unique_total = int(conn.execute("SELECT COUNT(*) FROM media_assets;").fetchone()[0])

        # Media type breakdown (unique_assets + physical_files)
        media_type_rows = conn.execute(
            """
            SELECT
                a.media_type,
                COUNT(DISTINCT a.id) AS unique_assets,
                COUNT(fl.id) AS physical_files,
                COALESCE(SUM(fl.size_bytes), 0) AS physical_bytes
            FROM file_locations fl
            JOIN media_assets a ON a.id = fl.asset_id
            WHERE fl.is_available = 1
            GROUP BY a.media_type
            ORDER BY a.media_type;
            """
        ).fetchall()

        unique_bytes_by_type = {
            row["media_type"]: int(row["bytes"])
            for row in conn.execute(
                """
                SELECT media_type, COALESCE(SUM(file_size), 0) AS bytes
                FROM media_assets
                WHERE id IN (SELECT DISTINCT asset_id FROM file_locations WHERE is_available = 1)
                GROUP BY media_type;
                """
            ).fetchall()
        }

        by_media_type: dict[str, dict[str, int]] = {}
        for row in media_type_rows:
            mtype = str(row["media_type"])
            by_media_type[mtype] = {
                "unique_assets": int(row["unique_assets"]),
                "physical_files": int(row["physical_files"]),
                "unique_bytes": unique_bytes_by_type.get(mtype, 0),
                "physical_bytes": int(row["physical_bytes"]),
            }

        # File format breakdown
        format_rows = conn.execute(
            """
            SELECT
                a.file_format,
                a.media_type,
                COUNT(DISTINCT a.id) AS unique_assets,
                COUNT(fl.id) AS physical_files
            FROM file_locations fl
            JOIN media_assets a ON a.id = fl.asset_id
            WHERE fl.is_available = 1
            GROUP BY a.file_format, a.media_type
            ORDER BY unique_assets DESC, a.file_format ASC;
            """
        ).fetchall()
        by_file_format = [
            {
                "file_format": str(r["file_format"]),
                "media_type": str(r["media_type"]),
                "unique_assets": int(r["unique_assets"]),
                "physical_files": int(r["physical_files"]),
            }
            for r in format_rows
        ]

        # RAW vs JPEG counts (photos only)
        raw_row = conn.execute(
            f"""
            SELECT COUNT(DISTINCT a.id) AS u, COUNT(fl.id) AS p
            FROM file_locations fl
            JOIN media_assets a ON a.id = fl.asset_id
            WHERE fl.is_available = 1
              AND a.media_type = 'photo'
              AND a.file_format IN ({raw_placeholders});
            """,
            raw_params,
        ).fetchone()
        jpeg_row = conn.execute(
            """
            SELECT COUNT(DISTINCT a.id) AS u, COUNT(fl.id) AS p
            FROM file_locations fl
            JOIN media_assets a ON a.id = fl.asset_id
            WHERE fl.is_available = 1
              AND a.media_type = 'photo'
              AND a.file_format = 'jpg';
            """
        ).fetchone()

        # Classification breakdown (excluding sidecars from original/edited/unclassified totals)
        cls_rows = conn.execute(
            """
            SELECT
                a.asset_role,
                a.edit_status,
                COUNT(DISTINCT a.id) AS unique_assets,
                COUNT(fl.id) AS physical_files
            FROM file_locations fl
            JOIN media_assets a ON a.id = fl.asset_id
            WHERE fl.is_available = 1
            GROUP BY a.asset_role, a.edit_status
            ORDER BY a.asset_role, a.edit_status;
            """
        ).fetchall()

        classification_summary = {
            "confirmed_original": {"unique_assets": 0, "physical_files": 0},
            "confirmed_edited": {"unique_assets": 0, "physical_files": 0},
            "possibly_edited": {"unique_assets": 0, "physical_files": 0},
            "jpeg_unclassified": {"unique_assets": 0, "physical_files": 0},
            "unclassified": {"unique_assets": 0, "physical_files": 0},
            "sidecar": {"unique_assets": 0, "physical_files": 0},
            "detail": [],
        }
        for row in cls_rows:
            role = str(row["asset_role"])
            edit = str(row["edit_status"])
            u = int(row["unique_assets"])
            p = int(row["physical_files"])
            classification_summary["detail"].append(
                {
                    "asset_role": role,
                    "edit_status": edit,
                    "unique_assets": u,
                    "physical_files": p,
                }
            )
            if role == "sidecar":
                classification_summary["sidecar"]["unique_assets"] += u
                classification_summary["sidecar"]["physical_files"] += p
            else:
                if role == "jpeg_unclassified":
                    classification_summary["jpeg_unclassified"]["unique_assets"] += u
                    classification_summary["jpeg_unclassified"]["physical_files"] += p
                if edit == "original":
                    classification_summary["confirmed_original"]["unique_assets"] += u
                    classification_summary["confirmed_original"]["physical_files"] += p
                elif edit == "edited":
                    classification_summary["confirmed_edited"]["unique_assets"] += u
                    classification_summary["confirmed_edited"]["physical_files"] += p
                elif edit == "possibly_edited":
                    classification_summary["possibly_edited"]["unique_assets"] += u
                    classification_summary["possibly_edited"]["physical_files"] += p
                else:
                    classification_summary["unclassified"]["unique_assets"] += u
                    classification_summary["unclassified"]["physical_files"] += p

        # Metadata coverage (unique available photos & videos)
        photo_cov = conn.execute(
            """
            SELECT
                COUNT(a.id) AS total,
                SUM(CASE WHEN pm.metadata_status = 'ok' THEN 1 ELSE 0 END) AS status_ok,
                SUM(CASE WHEN pm.metadata_status = 'metadata_empty' THEN 1 ELSE 0 END) AS status_empty,
                SUM(CASE WHEN pm.metadata_status = 'tool_missing' THEN 1 ELSE 0 END) AS status_tool_missing,
                SUM(CASE WHEN pm.retryable = 1 THEN 1 ELSE 0 END) AS retryable_errors,
                SUM(CASE WHEN pm.captured_at_local IS NOT NULL THEN 1 ELSE 0 END) AS with_capture_time,
                SUM(CASE WHEN pm.captured_at_utc IS NOT NULL THEN 1 ELSE 0 END) AS with_utc_time,
                SUM(CASE WHEN pm.camera_model IS NOT NULL THEN 1 ELSE 0 END) AS with_camera_model,
                SUM(CASE WHEN pm.gps_latitude IS NOT NULL AND pm.gps_longitude IS NOT NULL THEN 1 ELSE 0 END) AS with_gps
            FROM media_assets a
            LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
            WHERE a.media_type = 'photo'
              AND a.id IN (SELECT DISTINCT asset_id FROM file_locations WHERE is_available = 1);
            """
        ).fetchone()

        video_cov = conn.execute(
            """
            SELECT
                COUNT(a.id) AS total,
                SUM(CASE WHEN vm.metadata_status = 'ok' THEN 1 ELSE 0 END) AS status_ok,
                SUM(CASE WHEN vm.metadata_status = 'metadata_empty' THEN 1 ELSE 0 END) AS status_empty,
                SUM(CASE WHEN vm.metadata_status = 'tool_missing' THEN 1 ELSE 0 END) AS status_tool_missing,
                SUM(CASE WHEN vm.retryable = 1 THEN 1 ELSE 0 END) AS retryable_errors,
                SUM(CASE WHEN vm.captured_at_local IS NOT NULL OR vm.captured_at_utc IS NOT NULL THEN 1 ELSE 0 END) AS with_capture_time
            FROM media_assets a
            LEFT JOIN video_metadata vm ON vm.asset_id = a.id
            WHERE a.media_type = 'video'
              AND a.id IN (SELECT DISTINCT asset_id FROM file_locations WHERE is_available = 1);
            """
        ).fetchone()

        photos_total = int(photo_cov["total"] or 0)
        photos_ok = int(photo_cov["status_ok"] or 0)
        videos_total = int(video_cov["total"] or 0)
        videos_ok = int(video_cov["status_ok"] or 0)

        # Per-source summary
        source_rows = conn.execute(
            """
            SELECT
                s.id,
                s.name,
                s.source_type,
                s.enabled,
                COUNT(CASE WHEN fl.is_available = 1 THEN 1 END) AS available_files,
                COUNT(CASE WHEN fl.is_available = 0 THEN 1 END) AS missing_files,
                COUNT(DISTINCT CASE WHEN fl.is_available = 1 THEN fl.asset_id END) AS unique_assets,
                COALESCE(SUM(CASE WHEN fl.is_available = 1 THEN fl.size_bytes ELSE 0 END), 0) AS physical_bytes
            FROM sources s
            LEFT JOIN file_locations fl ON fl.source_id = s.id
            GROUP BY s.id
            ORDER BY s.id;
            """
        ).fetchall()

        by_source: list[dict[str, Any]] = []
        for row in source_rows:
            last_run = conn.execute(
                """
                SELECT id, status, started_at, finished_at, errors_count
                FROM scan_runs
                WHERE source_id = ?
                ORDER BY id DESC
                LIMIT 1;
                """,
                (row["id"],),
            ).fetchone()
            by_source.append(
                {
                    "source_id": str(row["id"]),
                    "name": str(row["name"]),
                    "source_type": str(row["source_type"]),
                    "enabled": bool(row["enabled"]),
                    "available_files": int(row["available_files"]),
                    "missing_files": int(row["missing_files"]),
                    "unique_assets": int(row["unique_assets"]),
                    "physical_bytes": int(row["physical_bytes"]),
                    "last_scan_run": (
                        {
                            "id": int(last_run["id"]),
                            "status": str(last_run["status"]),
                            "started_at": str(last_run["started_at"]),
                            "finished_at": last_run["finished_at"],
                            "errors_count": int(last_run["errors_count"]),
                        }
                        if last_run
                        else None
                    ),
                }
            )

        # Scan errors summary (latest scan run per source)
        err_rows = conn.execute(
            """
            SELECT error_type, retryable, COUNT(*) AS cnt
            FROM scan_errors
            WHERE scan_run_id IN (
                SELECT MAX(id) FROM scan_runs GROUP BY source_id
            )
            GROUP BY error_type, retryable
            ORDER BY cnt DESC, error_type ASC;
            """
        ).fetchall()
        latest_errors = [
            {
                "error_type": str(r["error_type"]),
                "retryable": bool(r["retryable"]),
                "count": int(r["cnt"]),
            }
            for r in err_rows
        ]

        # Top cameras (unique available photos)
        camera_rows = conn.execute(
            """
            SELECT
                COALESCE(pm.camera_make, 'Unknown') AS camera_make,
                COALESCE(pm.camera_model, 'Unknown') AS camera_model,
                COUNT(*) AS unique_photos
            FROM media_assets a
            JOIN photo_metadata pm ON pm.asset_id = a.id
            WHERE a.media_type = 'photo'
              AND pm.metadata_status = 'ok'
              AND (pm.camera_make IS NOT NULL OR pm.camera_model IS NOT NULL)
              AND a.id IN (SELECT DISTINCT asset_id FROM file_locations WHERE is_available = 1)
            GROUP BY pm.camera_make, pm.camera_model
            ORDER BY unique_photos DESC, camera_model ASC;
            """
        ).fetchall()
        cameras = [
            {
                "camera_make": str(r["camera_make"]),
                "camera_model": str(r["camera_model"]),
                "unique_photos": int(r["unique_photos"]),
            }
            for r in camera_rows
        ]

        relations_summary: dict[str, dict[str, int]] = {}
        if table_exists(conn, "asset_relations"):
            rel_rows = conn.execute(
                """
                SELECT relation_type, review_status, COUNT(*) AS cnt
                FROM asset_relations
                GROUP BY relation_type, review_status
                ORDER BY relation_type, review_status;
                """
            ).fetchall()
            for r in rel_rows:
                rtype = str(r["relation_type"])
                bucket = relations_summary.setdefault(
                    rtype, {"total": 0, "proposed": 0, "confirmed": 0, "rejected": 0}
                )
                cnt = int(r["cnt"])
                bucket["total"] += cnt
                bucket[str(r["review_status"])] += cnt

        user_overrides_count = (
            int(conn.execute("SELECT COUNT(*) FROM user_overrides;").fetchone()[0])
            if table_exists(conn, "user_overrides")
            else 0
        )
        import_runs_count = (
            int(conn.execute("SELECT COUNT(*) FROM import_runs;").fetchone()[0])
            if table_exists(conn, "import_runs")
            else 0
        )

    return {
        "snapshot_version": 1,
        "scanner_version": __version__,
        "schema_version": schema_version,
        "generated_at": utc_now_iso(),
        "overview": {
            "unique_assets": unique_avail,
            "unique_assets_total_including_missing": unique_total,
            "physical_files": physical_avail,
            "missing_file_locations": physical_missing,
            "unique_bytes": unique_bytes_avail,
            "physical_bytes": physical_bytes_avail,
            "exact_duplicate_extra_files": max(0, physical_avail - unique_avail),
            "exact_duplicate_theoretical_savings_bytes": max(
                0, physical_bytes_avail - unique_bytes_avail
            ),
            "duplicate_savings_note": (
                "Theoretical storage difference between physical copies and unique SHA-256 assets; "
                "informational only — duplicates are never auto-deleted."
            ),
        },
        "by_media_type": by_media_type,
        "by_file_format": by_file_format,
        "raw_vs_jpeg": {
            "raw": {"unique_assets": int(raw_row["u"]), "physical_files": int(raw_row["p"])},
            "jpeg": {"unique_assets": int(jpeg_row["u"]), "physical_files": int(jpeg_row["p"])},
        },
        "classification": classification_summary,
        "metadata_coverage": {
            "photos": {
                "total": photos_total,
                "ok": photos_ok,
                "empty": int(photo_cov["status_empty"] or 0),
                "tool_missing": int(photo_cov["status_tool_missing"] or 0),
                "retryable_errors": int(photo_cov["retryable_errors"] or 0),
                "ok_rate": _rate(photos_ok, photos_total),
                "with_capture_time": int(photo_cov["with_capture_time"] or 0),
                "with_capture_time_rate": _rate(
                    int(photo_cov["with_capture_time"] or 0), photos_total
                ),
                "with_utc_time": int(photo_cov["with_utc_time"] or 0),
                "with_camera_model": int(photo_cov["with_camera_model"] or 0),
                "with_gps": int(photo_cov["with_gps"] or 0),
                "with_gps_rate": _rate(int(photo_cov["with_gps"] or 0), photos_total),
            },
            "videos": {
                "total": videos_total,
                "ok": videos_ok,
                "empty": int(video_cov["status_empty"] or 0),
                "tool_missing": int(video_cov["status_tool_missing"] or 0),
                "retryable_errors": int(video_cov["retryable_errors"] or 0),
                "ok_rate": _rate(videos_ok, videos_total),
                "with_capture_time": int(video_cov["with_capture_time"] or 0),
                "with_capture_time_rate": _rate(
                    int(video_cov["with_capture_time"] or 0), videos_total
                ),
            },
        },
        "cameras": cameras,
        "relations": relations_summary,
        "user_overrides_count": user_overrides_count,
        "import_runs_count": import_runs_count,
        "by_source": by_source,
        "latest_scan_errors": latest_errors,
        "methodology": {
            "sidecars_excluded_from_photo_video_counts": True,
            "filesystem_mtime_excluded_from_capture_time": True,
            "missing_timezone_never_assumed_utc": True,
            "gps_coordinates_omitted_from_summary": True,
            "camera_serial_numbers_omitted": True,
        },
    }
