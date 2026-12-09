"""Shared Duplicates Review service (strictly review-only; NEVER provides auto or one-click delete)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.migrations import apply_migrations

VALID_DUP_REVIEW_STATUSES = frozenset({"pending", "reviewed", "keep_all_confirmed"})


def list_duplicate_groups(
    db_path: Path,
    *,
    review_status: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Return exact SHA-256 duplicate groups (assets with >= 2 available physical locations)."""
    if review_status is not None and review_status not in VALID_DUP_REVIEW_STATUSES:
        raise ValueError(f"Invalid duplicate review status: {review_status!r}")
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []

    with connect_db(resolved, read_only=True) as conn:
        has_reviews = table_exists(conn, "duplicate_reviews")
        review_join = (
            "LEFT JOIN duplicate_reviews dr ON dr.asset_id = a.id" if has_reviews else ""
        )
        review_sel = (
            "COALESCE(dr.review_status, 'pending') AS review_status, dr.note AS review_note, dr.updated_at AS review_updated_at"
            if has_reviews
            else "'pending' AS review_status, NULL AS review_note, NULL AS review_updated_at"
        )
        having_extra = ""
        params: list[Any] = []
        if review_status is not None and has_reviews:
            having_extra = "AND COALESCE(dr.review_status, 'pending') = ?"
            params.append(review_status)
        params.append(max(1, int(limit)))

        rows = conn.execute(
            f"""
            SELECT
                a.id AS asset_id,
                a.sha256,
                a.media_type,
                a.file_format,
                a.file_size,
                a.asset_role,
                a.edit_status,
                COUNT(fl.id) AS copy_count,
                {review_sel}
            FROM media_assets a
            JOIN file_locations fl ON fl.asset_id = a.id AND fl.is_available = 1
            {review_join}
            GROUP BY a.id
            HAVING COUNT(fl.id) > 1 {having_extra}
            ORDER BY (COUNT(fl.id) - 1) * a.file_size DESC, a.id ASC
            LIMIT ?;
            """,
            params,
        ).fetchall()

        groups: list[dict[str, Any]] = []
        for r in rows:
            aid = int(r["asset_id"])
            locs = [
                dict(lr)
                for lr in conn.execute(
                    """
                    SELECT id, source_id, relative_path, absolute_path_snapshot,
                           file_name, size_bytes, last_seen_at
                    FROM file_locations
                    WHERE asset_id = ? AND is_available = 1
                    ORDER BY source_id ASC, relative_path ASC;
                    """,
                    (aid,),
                ).fetchall()
            ]
            copies = int(r["copy_count"])
            size = int(r["file_size"])
            groups.append(
                {
                    "asset_id": aid,
                    "sha256": str(r["sha256"]),
                    "sha256_short": str(r["sha256"])[:12],
                    "media_type": str(r["media_type"]),
                    "file_format": str(r["file_format"]),
                    "file_size": size,
                    "copy_count": copies,
                    "theoretical_extra_bytes": max(0, (copies - 1) * size),
                    "asset_role": str(r["asset_role"]),
                    "edit_status": str(r["edit_status"]),
                    "review_status": str(r["review_status"]),
                    "review_note": r["review_note"],
                    "review_updated_at": r["review_updated_at"],
                    "locations": locs,
                }
            )
    return groups


def set_duplicate_review(
    db_path: Path,
    asset_id: int,
    review_status: str,
    *,
    note: str | None = None,
) -> dict[str, Any]:
    """Update human review status on a SHA-256 duplicate group (never deletes files)."""
    if review_status not in VALID_DUP_REVIEW_STATUSES:
        raise ValueError(
            f"Invalid duplicate review status {review_status!r}; allowed: {sorted(VALID_DUP_REVIEW_STATUSES)}"
        )
    resolved = Path(db_path).expanduser()
    apply_migrations(resolved, backup_before_migration=False)
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        if conn.execute("SELECT 1 FROM media_assets WHERE id = ?;", (asset_id,)).fetchone() is None:
            raise ValueError(f"Asset #{asset_id} does not exist.")
        conn.execute(
            """
            INSERT INTO duplicate_reviews (asset_id, review_status, note, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET
                review_status = excluded.review_status,
                note = COALESCE(excluded.note, duplicate_reviews.note),
                updated_at = excluded.updated_at;
            """,
            (asset_id, review_status, note, now),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM duplicate_reviews WHERE asset_id = ?;", (asset_id,)
        ).fetchone()
    return dict(row)
