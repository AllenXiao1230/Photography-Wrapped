"""Curated photo collections, ordering, Selected Works stats, and copy-only export (Master Plan §12.5 & §13.4)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from photography_wrapped import __version__
from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.exports.export_runs import record_export_run
from photography_wrapped.media.thumbnails import find_ffmpeg, find_sips
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.scanner.hashing import sha256_file

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _normalize_slug(raw: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", raw.strip().lower()).strip("-_")
    if not slug or not SLUG_RE.match(slug):
        raise ValueError(f"Invalid collection slug {raw!r}; use lowercase letters, digits, '-', '_'.")
    return slug


def create_collection(
    db_path: Path,
    *,
    slug: str,
    title: str,
    year: int | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """Create a named curated collection."""
    clean_slug = _normalize_slug(slug)
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Collection title must not be empty.")

    resolved = Path(db_path).expanduser()
    apply_migrations(resolved, backup_before_migration=False)
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        existing = conn.execute(
            "SELECT * FROM collections WHERE slug = ?;", (clean_slug,)
        ).fetchone()
        if existing:
            raise ValueError(f"Collection slug {clean_slug!r} already exists.")
        cur = conn.execute(
            """
            INSERT INTO collections (slug, title, year, description, cover_asset_id, created_at, updated_at)
            VALUES (?, ?, ?, ?, NULL, ?, ?);
            """,
            (clean_slug, clean_title, year, description, now, now),
        )
        cid = int(cur.lastrowid)
        conn.commit()
        row = conn.execute("SELECT * FROM collections WHERE id = ?;", (cid,)).fetchone()
    return dict(row)


def list_collections(db_path: Path) -> list[dict[str, Any]]:
    """List all curated collections with item counts."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "collections"):
            return []
        rows = conn.execute(
            """
            SELECT
                c.id, c.slug, c.title, c.year, c.description, c.cover_asset_id,
                c.created_at, c.updated_at,
                COUNT(ci.id) AS item_count
            FROM collections c
            LEFT JOIN collection_items ci ON ci.collection_id = c.id
            GROUP BY c.id
            ORDER BY c.year DESC, c.id ASC;
            """
        ).fetchall()
    return [dict(r) for r in rows]


def _resolve_collection_id(conn: Any, slug_or_id: str | int) -> int:
    if isinstance(slug_or_id, int) or str(slug_or_id).isdigit():
        row = conn.execute(
            "SELECT id FROM collections WHERE id = ?;", (int(slug_or_id),)
        ).fetchone()
        if row:
            return int(row["id"])
    row = conn.execute(
        "SELECT id FROM collections WHERE slug = ?;", (str(slug_or_id).strip().lower(),)
    ).fetchone()
    if row is None:
        raise ValueError(f"Collection {slug_or_id!r} not found.")
    return int(row["id"])


def get_collection(db_path: Path, slug_or_id: str | int) -> dict[str, Any]:
    """Retrieve a collection with its ordered curated items and normalized metadata."""
    resolved = Path(db_path).expanduser()
    with connect_db(resolved, read_only=True) as conn:
        cid = _resolve_collection_id(conn, slug_or_id)
        col = dict(conn.execute("SELECT * FROM collections WHERE id = ?;", (cid,)).fetchone())
        items = conn.execute(
            """
            SELECT
                ci.id AS item_id,
                ci.collection_id,
                ci.asset_id,
                ci.sort_order,
                ci.title,
                ci.caption,
                ci.display_date,
                ci.display_location,
                ci.hide_location,
                ci.include_in_pdf,
                ci.include_in_video,
                a.sha256,
                a.media_type,
                a.file_format,
                a.file_size,
                a.width,
                a.height,
                a.duration_seconds,
                a.asset_role,
                a.edit_status,
                COALESCE(pm.captured_at_local, vm.captured_at_local) AS captured_at_local,
                COALESCE(pm.captured_at_utc, vm.captured_at_utc) AS captured_at_utc,
                COALESCE(pm.camera_make, vm.camera_make) AS camera_make,
                COALESCE(pm.camera_model, vm.camera_model) AS camera_model,
                pm.lens_model,
                pm.focal_length_mm,
                pm.aperture,
                pm.shutter_seconds,
                pm.iso,
                (
                    SELECT fl.file_name FROM file_locations fl
                    WHERE fl.asset_id = a.id AND fl.is_available = 1
                    ORDER BY fl.id ASC LIMIT 1
                ) AS file_name
            FROM collection_items ci
            JOIN media_assets a ON a.id = ci.asset_id
            LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
            LEFT JOIN video_metadata vm ON vm.asset_id = a.id
            WHERE ci.collection_id = ?
            ORDER BY ci.sort_order ASC, ci.id ASC;
            """,
            (cid,),
        ).fetchall()
    col["items"] = [dict(r) for r in items]
    return col


def add_to_collection(
    db_path: Path,
    slug_or_id: str | int,
    asset_id: int,
    *,
    title: str | None = None,
    caption: str | None = None,
    display_date: str | None = None,
    display_location: str | None = None,
    hide_location: bool = True,
    include_in_pdf: bool = True,
    include_in_video: bool = True,
) -> dict[str, Any]:
    """Add an asset to a curated collection (or update its curation metadata)."""
    resolved = Path(db_path).expanduser()
    apply_migrations(resolved, backup_before_migration=False)
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        cid = _resolve_collection_id(conn, slug_or_id)
        if conn.execute("SELECT 1 FROM media_assets WHERE id = ?;", (asset_id,)).fetchone() is None:
            raise ValueError(f"Asset #{asset_id} does not exist.")
        max_order = conn.execute(
            "SELECT COALESCE(MAX(sort_order), -1) FROM collection_items WHERE collection_id = ?;",
            (cid,),
        ).fetchone()[0]
        next_order = int(max_order) + 1
        existing_item = conn.execute(
            """
            SELECT title, caption, display_date, display_location
            FROM collection_items
            WHERE collection_id = ? AND asset_id = ?;
            """,
            (cid, asset_id),
        ).fetchone()

        def _resolve_text_field(new_val: str | None, col_name: str) -> str | None:
            # Passing None keeps existing value; passing "" explicitly clears the field to NULL.
            if new_val is None:
                return existing_item[col_name] if existing_item is not None else None
            stripped = new_val.strip()
            return stripped if stripped else None

        eff_title = _resolve_text_field(title, "title")
        eff_caption = _resolve_text_field(caption, "caption")
        eff_date = _resolve_text_field(display_date, "display_date")
        eff_loc = _resolve_text_field(display_location, "display_location")

        conn.execute(
            """
            INSERT INTO collection_items (
                collection_id, asset_id, sort_order, title, caption,
                display_date, display_location, hide_location,
                include_in_pdf, include_in_video, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(collection_id, asset_id) DO UPDATE SET
                title = excluded.title,
                caption = excluded.caption,
                display_date = excluded.display_date,
                display_location = excluded.display_location,
                hide_location = excluded.hide_location,
                include_in_pdf = excluded.include_in_pdf,
                include_in_video = excluded.include_in_video,
                updated_at = excluded.updated_at;
            """,
            (
                cid,
                asset_id,
                next_order,
                eff_title,
                eff_caption,
                eff_date,
                eff_loc,
                1 if hide_location else 0,
                1 if include_in_pdf else 0,
                1 if include_in_video else 0,
                now,
                now,
            ),
        )
        # Auto-assign cover if collection has no cover yet
        conn.execute(
            """
            UPDATE collections
            SET cover_asset_id = COALESCE(cover_asset_id, ?), updated_at = ?
            WHERE id = ?;
            """,
            (asset_id, now, cid),
        )
        conn.commit()
        item = conn.execute(
            "SELECT * FROM collection_items WHERE collection_id = ? AND asset_id = ?;",
            (cid, asset_id),
        ).fetchone()
    return dict(item)


def remove_from_collection(db_path: Path, slug_or_id: str | int, asset_id: int) -> bool:
    """Remove an asset from a collection."""
    resolved = Path(db_path).expanduser()
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        cid = _resolve_collection_id(conn, slug_or_id)
        cur = conn.execute(
            "DELETE FROM collection_items WHERE collection_id = ? AND asset_id = ?;",
            (cid, asset_id),
        )
        conn.execute(
            "UPDATE collections SET cover_asset_id = NULL, updated_at = ? WHERE id = ? AND cover_asset_id = ?;",
            (now, cid, asset_id),
        )
        conn.commit()
        return cur.rowcount > 0


def reorder_collection(
    db_path: Path, slug_or_id: str | int, ordered_asset_ids: list[int]
) -> list[int]:
    """Update sort_order for items in a collection."""
    resolved = Path(db_path).expanduser()
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        cid = _resolve_collection_id(conn, slug_or_id)
        existing_ids = [
            int(r["asset_id"])
            for r in conn.execute(
                "SELECT asset_id FROM collection_items WHERE collection_id = ? ORDER BY sort_order ASC, id ASC;",
                (cid,),
            ).fetchall()
        ]
        existing_set = set(existing_ids)
        unknown = [aid for aid in ordered_asset_ids if aid not in existing_set]
        if unknown:
            raise ValueError(f"Asset ID(s) not in collection: {unknown}")

        # Append any remaining items in their previous relative order
        final_order = list(dict.fromkeys(ordered_asset_ids))
        for aid in existing_ids:
            if aid not in final_order:
                final_order.append(aid)

        for idx, aid in enumerate(final_order):
            conn.execute(
                """
                UPDATE collection_items
                SET sort_order = ?, updated_at = ?
                WHERE collection_id = ? AND asset_id = ?;
                """,
                (idx, now, cid, aid),
            )
        conn.execute("UPDATE collections SET updated_at = ? WHERE id = ?;", (now, cid))
        conn.commit()
    return final_order


def set_collection_cover(db_path: Path, slug_or_id: str | int, asset_id: int) -> dict[str, Any]:
    """Set the cover asset for a collection."""
    resolved = Path(db_path).expanduser()
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        cid = _resolve_collection_id(conn, slug_or_id)
        if conn.execute("SELECT 1 FROM media_assets WHERE id = ?;", (asset_id,)).fetchone() is None:
            raise ValueError(f"Asset #{asset_id} does not exist.")
        conn.execute(
            "UPDATE collections SET cover_asset_id = ?, updated_at = ? WHERE id = ?;",
            (asset_id, now, cid),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM collections WHERE id = ?;", (cid,)).fetchone()
    return dict(row)


def build_selected_works_analytics(
    db_path: Path,
    *,
    year: int | None = None,
) -> dict[str, Any]:
    """Build Master Plan §12.5 Selected Works statistics from SQLite collections and labels."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return {"collections_count": 0, "curated_unique_assets": 0, "collections": [], "labels": []}

    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "collections"):
            return {"collections_count": 0, "curated_unique_assets": 0, "collections": [], "labels": []}

        col_rows = conn.execute(
            """
            SELECT id, slug, title, year, description, cover_asset_id
            FROM collections
            WHERE (? IS NULL OR year IS NULL OR year = ?)
            ORDER BY year DESC, id ASC;
            """,
            (year, year),
        ).fetchall()

        label_rows = conn.execute(
            """
            SELECT ul.name, ul.category, COUNT(al.asset_id) AS unique_assets
            FROM user_labels ul
            LEFT JOIN asset_labels al ON al.label_id = ul.id
            GROUP BY ul.id
            ORDER BY unique_assets DESC, ul.name ASC;
            """
        ).fetchall()

        curated_asset_ids: set[int] = set()
        camera_counter: Counter[str] = Counter()
        month_counter: Counter[str] = Counter()
        collections_detail: list[dict[str, Any]] = []

        for col in col_rows:
            cid = int(col["id"])
            items = conn.execute(
                """
                SELECT
                    ci.asset_id, ci.sort_order, ci.title, ci.caption,
                    ci.display_date, ci.display_location, ci.hide_location,
                    ci.include_in_pdf, ci.include_in_video,
                    a.media_type, a.file_format, a.asset_role, a.edit_status,
                    COALESCE(pm.captured_at_local, vm.captured_at_local, pm.captured_at_utc, vm.captured_at_utc) AS captured_at,
                    COALESCE(pm.camera_model, vm.camera_model) AS camera_model,
                    pm.lens_model, pm.focal_length_mm, pm.aperture, pm.shutter_seconds, pm.iso
                FROM collection_items ci
                JOIN media_assets a ON a.id = ci.asset_id
                LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
                LEFT JOIN video_metadata vm ON vm.asset_id = a.id
                WHERE ci.collection_id = ?
                ORDER BY ci.sort_order ASC, ci.id ASC;
                """,
                (cid,),
            ).fetchall()

            item_list = []
            for it in items:
                aid = int(it["asset_id"])
                curated_asset_ids.add(aid)
                if it["camera_model"]:
                    camera_counter[str(it["camera_model"])] += 1
                if it["captured_at"] and len(str(it["captured_at"])) >= 7:
                    month_counter[str(it["captured_at"])[:7]] += 1
                item_list.append(
                    {
                        "asset_id": aid,
                        "sort_order": int(it["sort_order"]),
                        "title": it["title"],
                        "caption": it["caption"],
                        "display_date": it["display_date"]
                        or (str(it["captured_at"])[:10] if it["captured_at"] else None),
                        "display_location": (
                            None if int(it["hide_location"]) == 1 else it["display_location"]
                        ),
                        "include_in_pdf": bool(it["include_in_pdf"]),
                        "include_in_video": bool(it["include_in_video"]),
                        "media_type": it["media_type"],
                        "file_format": it["file_format"],
                        "camera_model": it["camera_model"],
                        "lens_model": it["lens_model"],
                        "focal_length_mm": it["focal_length_mm"],
                        "aperture": it["aperture"],
                        "shutter_seconds": it["shutter_seconds"],
                        "iso": it["iso"],
                    }
                )

            collections_detail.append(
                {
                    "id": cid,
                    "slug": col["slug"],
                    "title": col["title"],
                    "year": col["year"],
                    "description": col["description"],
                    "cover_asset_id": col["cover_asset_id"],
                    "items_count": len(item_list),
                    "items": item_list,
                }
            )

    return {
        "collections_count": len(collections_detail),
        "curated_unique_assets": len(curated_asset_ids),
        "by_camera": [{"camera_model": k, "count": v} for k, v in camera_counter.most_common()],
        "by_month": [{"month": m, "count": c} for m, c in sorted(month_counter.items())],
        "labels": [dict(r) for r in label_rows],
        "collections": collections_detail,
    }


def _export_resized_copy(src_file: Path, dest_tmp: Path, *, max_edge: int) -> bool:
    sips = find_sips()
    if sips:
        proc = subprocess.run(
            [
                sips,
                "-s",
                "format",
                "jpeg",
                "-s",
                "formatOptions",
                "92",
                "-Z",
                str(max_edge),
                str(src_file),
                "--out",
                str(dest_tmp),
            ],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        if proc.returncode == 0 and dest_tmp.exists() and dest_tmp.stat().st_size > 0:
            return True
    ffmpeg = find_ffmpeg()
    if ffmpeg:
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(src_file),
                "-frames:v",
                "1",
                "-vf",
                f"scale='min({max_edge},iw)':'min({max_edge},ih)':force_original_aspect_ratio=decrease",
                str(dest_tmp),
            ],
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        if proc.returncode == 0 and dest_tmp.exists() and dest_tmp.stat().st_size > 0:
            return True
    return False


def export_collection_photos(
    db_path: Path,
    slug_or_id: str | int,
    output_dir: Path,
    *,
    mode: str = "original",
    max_edge: int = 2048,
    privacy_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Export a curated photo collection as ordered copies + manifest JSON (Master Plan §13.4).

    Safety guarantees:
    - Strictly COPY-ONLY; never modifies, moves, or deletes original source files.
    - Refuses to export into any configured read-only source directory.
    - Records an auditable entry in `export_runs`.
    """
    if mode not in ("original", "resized"):
        raise ValueError("Export mode must be 'original' or 'resized'.")

    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)
    col = get_collection(resolved_db, slug_or_id)

    dest_dir = Path(output_dir).expanduser().resolve()
    with connect_db(resolved_db, read_only=True) as conn:
        for src_row in conn.execute("SELECT configured_path FROM sources;").fetchall():
            raw_p = str(src_row["configured_path"])
            if raw_p.startswith(("immich://", "http://", "https://")):
                continue
            src_real = Path(raw_p).expanduser().resolve()
            if dest_dir == src_real or dest_dir.is_relative_to(src_real):
                raise ValueError(
                    "Export destination cannot equal or reside inside a read-only source directory."
                )

    dest_dir.mkdir(parents=True, exist_ok=True)
    exported_entries: list[dict[str, Any]] = []
    skipped_missing = 0

    with connect_db(resolved_db, read_only=True) as conn:
        for idx, item in enumerate(col["items"], start=1):
            aid = int(item["asset_id"])
            loc = conn.execute(
                """
                SELECT absolute_path_snapshot, file_name, extension
                FROM file_locations
                WHERE asset_id = ? AND is_available = 1
                ORDER BY id ASC LIMIT 1;
                """,
                (aid,),
            ).fetchone()
            if loc is None or not Path(loc["absolute_path_snapshot"]).is_file():
                skipped_missing += 1
                continue

            src_file = Path(loc["absolute_path_snapshot"])
            orig_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(loc["file_name"]).stem)

            if mode == "resized" and item["media_type"] == "photo":
                out_name = f"{idx:03d}_{orig_stem}.jpg"
                dest_file = dest_dir / out_name
                fd, tmp_name = tempfile.mkstemp(prefix=".pwexp_", suffix=".jpg", dir=str(dest_dir))
                os.close(fd)
                tmp_path = Path(tmp_name)
                try:
                    ok = _export_resized_copy(src_file, tmp_path, max_edge=max_edge)
                    if not ok:
                        # Fallback to exact original copy if resize fails on format
                        out_name = f"{idx:03d}_{orig_stem}.{loc['extension']}"
                        dest_file = dest_dir / out_name
                        shutil.copy2(src_file, tmp_path)
                    os.replace(tmp_path, dest_file)
                finally:
                    if tmp_path.exists():
                        tmp_path.unlink(missing_ok=True)
            else:
                out_name = f"{idx:03d}_{orig_stem}.{loc['extension']}"
                dest_file = dest_dir / out_name
                fd, tmp_name = tempfile.mkstemp(prefix=".pwexp_", suffix=f".{loc['extension']}", dir=str(dest_dir))
                os.close(fd)
                tmp_path = Path(tmp_name)
                try:
                    shutil.copy2(src_file, tmp_path)
                    if sha256_file(tmp_path) != item["sha256"]:
                        raise IOError(f"Post-copy SHA-256 verification failed for asset #{aid}")
                    os.replace(tmp_path, dest_file)
                finally:
                    if tmp_path.exists():
                        tmp_path.unlink(missing_ok=True)

            exported_entries.append(
                {
                    "order": idx,
                    "asset_id": aid,
                    "exported_file": out_name,
                    "source_sha256": item["sha256"],
                    "exported_sha256": sha256_file(dest_file),
                    "title": item["title"],
                    "caption": item["caption"],
                    "display_date": item["display_date"]
                    or (
                        str(item["captured_at_local"] or item["captured_at_utc"])[:10]
                        if (item["captured_at_local"] or item["captured_at_utc"])
                        else None
                    ),
                    "display_location": (
                        None if int(item["hide_location"]) == 1 else item["display_location"]
                    ),
                    "camera_model": item["camera_model"],
                    "lens_model": item["lens_model"],
                    "include_in_pdf": bool(item["include_in_pdf"]),
                    "include_in_video": bool(item["include_in_video"]),
                }
            )

    manifest = {
        "export_version": 1,
        "tool_version": __version__,
        "exported_at": utc_now_iso(),
        "collection": {
            "id": col["id"],
            "slug": col["slug"],
            "title": col["title"],
            "year": col["year"],
            "description": col["description"],
            "cover_asset_id": col["cover_asset_id"],
        },
        "mode": mode,
        "max_edge": max_edge if mode == "resized" else None,
        "items_exported": len(exported_entries),
        "items_skipped_missing": skipped_missing,
        "items": exported_entries,
    }
    manifest_path = dest_dir / "collection_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    eff_privacy = privacy_options or {
        "respect_item_hide_location": True,
        "omit_private_paths": True,
        "copy_only_original_protected": True,
    }
    export_run_id = record_export_run(
        resolved_db,
        export_type="collection_photos",
        target_name=col["slug"],
        output_path=dest_dir,
        items_count=len(exported_entries),
        config={"mode": mode, "max_edge": max_edge if mode == "resized" else None},
        privacy_options=eff_privacy,
        status="completed",
    )
    return {
        "export_run_id": export_run_id,
        "output_dir": str(dest_dir),
        "manifest_path": str(manifest_path),
        "items_exported": len(exported_entries),
        "items_skipped_missing": skipped_missing,
    }
