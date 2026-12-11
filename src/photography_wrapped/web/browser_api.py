"""Read-only SQLite Asset Browser query API supporting all Master Plan §14.3 filters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db, table_exists

SORT_CLAUSES = {
    "captured_desc": "COALESCE(pm.captured_at_local, vm.captured_at_local, pm.captured_at_utc, vm.captured_at_utc, '') DESC, a.id DESC",
    "captured_asc": "COALESCE(pm.captured_at_local, vm.captured_at_local, pm.captured_at_utc, vm.captured_at_utc, '9999') ASC, a.id ASC",
    "size_desc": "a.file_size DESC, a.id DESC",
    "size_asc": "a.file_size ASC, a.id ASC",
    "id_desc": "a.id DESC",
    "id_asc": "a.id ASC",
}


def query_assets(
    db_path: Path,
    *,
    year: int | None = None,
    month: str | None = None,
    media_type: str | None = None,
    file_format: str | None = None,
    asset_role: str | None = None,
    edit_status: str | None = None,
    camera_model: str | None = None,
    lens_model: str | None = None,
    source_id: str | None = None,
    metadata_status: str | None = None,
    label: str | None = None,
    collection_slug: str | None = None,
    curated_only: bool | None = None,
    has_duplicates: bool | None = None,
    search: str | None = None,
    sort_by: str = "captured_desc",
    limit: int = 60,
    offset: int = 0,
) -> dict[str, Any]:
    """Query indexed unique assets with rich filtering, facets, relations, and labels.

    Privacy guarantees:
    - Never returns absolute_path_snapshot, raw GPS coordinates, or camera serial numbers.
    """
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return {"total": 0, "limit": limit, "offset": offset, "items": [], "facets": {}}

    order_sql = SORT_CLAUSES.get(sort_by, SORT_CLAUSES["captured_desc"])
    safe_limit = max(1, min(200, int(limit)))
    safe_offset = max(0, int(offset))

    clauses: list[str] = [
        "a.id IN (SELECT DISTINCT asset_id FROM file_locations WHERE is_available = 1)"
    ]
    params: list[Any] = []

    ts_expr = "COALESCE(pm.captured_at_local, vm.captured_at_local, pm.captured_at_utc, vm.captured_at_utc)"

    if year is not None:
        clauses.append(f"substr({ts_expr}, 1, 4) = ?")
        params.append(f"{int(year):04d}")
    if month:
        clauses.append(f"substr({ts_expr}, 1, 7) = ?")
        params.append(month.strip())
    if media_type:
        clauses.append("a.media_type = ?")
        params.append(media_type.strip())
    if file_format:
        clauses.append("a.file_format = ?")
        params.append(file_format.strip().lower())
    if asset_role:
        clauses.append("a.asset_role = ?")
        params.append(asset_role.strip())
    if edit_status:
        clauses.append("a.edit_status = ?")
        params.append(edit_status.strip())
    if camera_model:
        clauses.append("COALESCE(pm.camera_model, vm.camera_model) = ?")
        params.append(camera_model.strip())
    if lens_model:
        clauses.append("pm.lens_model = ?")
        params.append(lens_model.strip())
    if metadata_status:
        clauses.append("COALESCE(pm.metadata_status, vm.metadata_status) = ?")
        params.append(metadata_status.strip())
    if source_id:
        clauses.append(
            "EXISTS (SELECT 1 FROM file_locations fls WHERE fls.asset_id = a.id AND fls.is_available = 1 AND fls.source_id = ?)"
        )
        params.append(source_id.strip())
    if has_duplicates is True:
        clauses.append(
            "(SELECT COUNT(*) FROM file_locations fld WHERE fld.asset_id = a.id AND fld.is_available = 1) > 1"
        )
    elif has_duplicates is False:
        clauses.append(
            "(SELECT COUNT(*) FROM file_locations fld WHERE fld.asset_id = a.id AND fld.is_available = 1) = 1"
        )
    if search:
        escaped = (
            search.strip()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        like_val = f"%{escaped}%"
        clauses.append(
            """(
                EXISTS (
                    SELECT 1 FROM file_locations flq
                    WHERE flq.asset_id = a.id AND flq.is_available = 1
                      AND (flq.file_name LIKE ? ESCAPE '\\' OR flq.relative_path LIKE ? ESCAPE '\\')
                )
                OR a.sha256 LIKE ? ESCAPE '\\'
            )"""
        )
        params.extend([like_val, like_val, like_val])

    with connect_db(resolved, read_only=True) as conn:
        has_labels = table_exists(conn, "asset_labels")
        has_collections = table_exists(conn, "collection_items")
        has_relations = table_exists(conn, "asset_relations")
        has_thumbs = table_exists(conn, "thumbnails")
        has_overrides = table_exists(conn, "user_overrides")

        if label and has_labels:
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM asset_labels al
                    JOIN user_labels ul ON ul.id = al.label_id
                    WHERE al.asset_id = a.id AND ul.name = ?
                )
                """
            )
            params.append(label.strip())

        if collection_slug and has_collections:
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM collection_items ci
                    JOIN collections c ON c.id = ci.collection_id
                    WHERE ci.asset_id = a.id AND c.slug = ?
                )
                """
            )
            params.append(collection_slug.strip().lower())
        elif curated_only is True and has_collections:
            clauses.append("EXISTS (SELECT 1 FROM collection_items ci WHERE ci.asset_id = a.id)")
        elif curated_only is False and has_collections:
            clauses.append("NOT EXISTS (SELECT 1 FROM collection_items ci WHERE ci.asset_id = a.id)")

        where_sql = f"WHERE {' AND '.join(clauses)}"

        total = int(
            conn.execute(
                f"""
                SELECT COUNT(*)
                FROM media_assets a
                LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
                LEFT JOIN video_metadata vm ON vm.asset_id = a.id
                {where_sql};
                """,
                params,
            ).fetchone()[0]
        )

        hide_gps_select = "COALESCE(uo.hide_gps, 0)" if has_overrides else "0"
        override_join = "LEFT JOIN user_overrides uo ON uo.asset_id = a.id" if has_overrides else ""

        rows = conn.execute(
            f"""
            SELECT
                a.id AS asset_id,
                a.sha256,
                a.media_type,
                a.file_format,
                a.file_size,
                a.width,
                a.height,
                a.duration_seconds,
                a.asset_role,
                a.edit_status,
                a.classification_method,
                a.classification_reason,
                {ts_expr} AS captured_at,
                COALESCE(pm.captured_at_source, vm.captured_at_source) AS captured_at_source,
                COALESCE(pm.timezone_status, vm.timezone_status, 'unknown') AS timezone_status,
                COALESCE(pm.camera_make, vm.camera_make) AS camera_make,
                COALESCE(pm.camera_model, vm.camera_model) AS camera_model,
                pm.lens_model,
                pm.focal_length_mm,
                pm.aperture,
                pm.shutter_seconds,
                pm.iso,
                COALESCE(pm.metadata_status, vm.metadata_status) AS metadata_status,
                {hide_gps_select} AS hide_gps
            FROM media_assets a
            LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
            LEFT JOIN video_metadata vm ON vm.asset_id = a.id
            {override_join}
            {where_sql}
            ORDER BY {order_sql}
            LIMIT ? OFFSET ?;
            """,
            [*params, safe_limit, safe_offset],
        ).fetchall()

        asset_ids = [int(r["asset_id"]) for r in rows]
        locs_by_asset: dict[int, list[dict[str, Any]]] = {}
        labels_by_asset: dict[int, list[str]] = {}
        rels_by_asset: dict[int, list[dict[str, Any]]] = {}
        thumbs_ok: set[int] = set()

        if asset_ids:
            ph = ",".join("?" for _ in asset_ids)
            for lr in conn.execute(
                f"""
                SELECT asset_id, source_id, relative_path, file_name
                FROM file_locations
                WHERE is_available = 1 AND asset_id IN ({ph})
                ORDER BY id ASC;
                """,
                asset_ids,
            ).fetchall():
                locs_by_asset.setdefault(int(lr["asset_id"]), []).append(
                    {
                        "source_id": lr["source_id"],
                        "relative_path": lr["relative_path"],
                        "file_name": lr["file_name"],
                    }
                )

            if has_labels:
                for tr in conn.execute(
                    f"""
                    SELECT al.asset_id, ul.name
                    FROM asset_labels al
                    JOIN user_labels ul ON ul.id = al.label_id
                    WHERE al.asset_id IN ({ph})
                    ORDER BY ul.name ASC;
                    """,
                    asset_ids,
                ).fetchall():
                    labels_by_asset.setdefault(int(tr["asset_id"]), []).append(str(tr["name"]))

            if has_relations:
                for rr in conn.execute(
                    f"""
                    SELECT id, from_asset_id, to_asset_id, relation_type,
                           detection_method, confidence, review_status
                    FROM asset_relations
                    WHERE from_asset_id IN ({ph}) OR to_asset_id IN ({ph});
                    """,
                    [*asset_ids, *asset_ids],
                ).fetchall():
                    rel_dict = dict(rr)
                    if rel_dict["from_asset_id"] in asset_ids:
                        rels_by_asset.setdefault(int(rel_dict["from_asset_id"]), []).append(rel_dict)
                    if rel_dict["to_asset_id"] in asset_ids:
                        rels_by_asset.setdefault(int(rel_dict["to_asset_id"]), []).append(rel_dict)

            if has_thumbs:
                for thr in conn.execute(
                    f"""
                    SELECT DISTINCT asset_id FROM thumbnails
                    WHERE status = 'ok' AND asset_id IN ({ph});
                    """,
                    asset_ids,
                ).fetchall():
                    thumbs_ok.add(int(thr["asset_id"]))

        # Facets for UI dropdowns
        cameras = [
            str(r[0])
            for r in conn.execute(
                """
                SELECT DISTINCT COALESCE(pm.camera_model, vm.camera_model) AS cm
                FROM media_assets a
                LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
                LEFT JOIN video_metadata vm ON vm.asset_id = a.id
                WHERE cm IS NOT NULL
                ORDER BY cm ASC;
                """
            ).fetchall()
        ]
        lenses = [
            str(r[0])
            for r in conn.execute(
                "SELECT DISTINCT lens_model FROM photo_metadata WHERE lens_model IS NOT NULL ORDER BY lens_model ASC;"
            ).fetchall()
        ]
        sources = [
            str(r[0])
            for r in conn.execute("SELECT id FROM sources ORDER BY id ASC;").fetchall()
        ]

    items: list[dict[str, Any]] = []
    for r in rows:
        aid = int(r["asset_id"])
        locs = locs_by_asset.get(aid, [])
        items.append(
            {
                "asset_id": aid,
                "sha256_short": str(r["sha256"])[:12],
                "file_name": locs[0]["file_name"] if locs else f"asset_{aid}",
                "relative_path": locs[0]["relative_path"] if locs else "",
                "source_ids": sorted({l["source_id"] for l in locs}),
                "physical_copy_count": len(locs),
                "media_type": r["media_type"],
                "file_format": r["file_format"],
                "file_size": int(r["file_size"]),
                "width": r["width"],
                "height": r["height"],
                "duration_seconds": r["duration_seconds"],
                "asset_role": r["asset_role"],
                "edit_status": r["edit_status"],
                "classification_method": r["classification_method"],
                "classification_reason": r["classification_reason"],
                "captured_at": r["captured_at"],
                "captured_at_source": r["captured_at_source"],
                "timezone_status": r["timezone_status"],
                "camera_make": r["camera_make"],
                "camera_model": r["camera_model"],
                "lens_model": r["lens_model"],
                "focal_length_mm": r["focal_length_mm"],
                "aperture": r["aperture"],
                "shutter_seconds": r["shutter_seconds"],
                "iso": r["iso"],
                "metadata_status": r["metadata_status"],
                "hide_gps": bool(r["hide_gps"]),
                "labels": labels_by_asset.get(aid, []),
                "relations": rels_by_asset.get(aid, []),
                "has_cached_thumb": aid in thumbs_ok,
            }
        )

    return {
        "total": total,
        "limit": safe_limit,
        "offset": safe_offset,
        "items": items,
        "facets": {
            "cameras": cameras,
            "lenses": lenses,
            "sources": sources,
        },
    }
