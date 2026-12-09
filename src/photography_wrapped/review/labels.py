"""User label creation and asset tagging (Phase 5)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.migrations import apply_migrations

VALID_LABEL_CATEGORIES = frozenset({"general", "theme", "project", "trip", "favorite"})


def create_label(
    db_path: Path,
    name: str,
    *,
    category: str = "general",
    color: str | None = None,
) -> dict[str, Any]:
    """Create a user label (or return existing label if name already exists)."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Label name must not be empty.")
    if category not in VALID_LABEL_CATEGORIES:
        raise ValueError(
            f"Invalid label category {category!r}. Allowed: {sorted(VALID_LABEL_CATEGORIES)}"
        )
    resolved = Path(db_path).expanduser()
    apply_migrations(resolved, backup_before_migration=False)
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        existing = conn.execute(
            "SELECT * FROM user_labels WHERE name = ?;", (clean_name,)
        ).fetchone()
        if existing:
            return dict(existing)
        cur = conn.execute(
            """
            INSERT INTO user_labels (name, category, color, created_at)
            VALUES (?, ?, ?, ?);
            """,
            (clean_name, category, color, now),
        )
        label_id = int(cur.lastrowid)
        conn.commit()
        row = conn.execute("SELECT * FROM user_labels WHERE id = ?;", (label_id,)).fetchone()
    return dict(row)


def list_labels(db_path: Path) -> list[dict[str, Any]]:
    """List all labels with their tagged asset counts."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "user_labels"):
            return []
        rows = conn.execute(
            """
            SELECT
                ul.id, ul.name, ul.category, ul.color, ul.created_at,
                COUNT(al.asset_id) AS asset_count
            FROM user_labels ul
            LEFT JOIN asset_labels al ON al.label_id = ul.id
            GROUP BY ul.id
            ORDER BY ul.category ASC, ul.name ASC;
            """
        ).fetchall()
    return [dict(r) for r in rows]


def tag_asset(
    db_path: Path,
    asset_id: int,
    label_name: str,
    *,
    category: str = "general",
) -> dict[str, Any]:
    """Attach a label (auto-creating if needed) to an asset."""
    label = create_label(db_path, label_name, category=category)
    resolved = Path(db_path).expanduser()
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        if conn.execute("SELECT 1 FROM media_assets WHERE id = ?;", (asset_id,)).fetchone() is None:
            raise ValueError(f"Asset #{asset_id} does not exist.")
        conn.execute(
            """
            INSERT OR IGNORE INTO asset_labels (asset_id, label_id, created_at)
            VALUES (?, ?, ?);
            """,
            (asset_id, int(label["id"]), now),
        )
        conn.commit()
    return {"asset_id": asset_id, "label": label}


def untag_asset(db_path: Path, asset_id: int, label_name: str) -> bool:
    """Remove a label from an asset."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return False
    with connect_db(resolved, read_only=False) as conn:
        label = conn.execute(
            "SELECT id FROM user_labels WHERE name = ?;", (label_name.strip(),)
        ).fetchone()
        if label is None:
            return False
        cur = conn.execute(
            "DELETE FROM asset_labels WHERE asset_id = ? AND label_id = ?;",
            (asset_id, int(label["id"])),
        )
        conn.commit()
        return cur.rowcount > 0


def get_asset_labels(db_path: Path, asset_id: int) -> list[dict[str, Any]]:
    """Return labels attached to a specific asset."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "asset_labels"):
            return []
        rows = conn.execute(
            """
            SELECT ul.id, ul.name, ul.category, ul.color
            FROM asset_labels al
            JOIN user_labels ul ON ul.id = al.label_id
            WHERE al.asset_id = ?
            ORDER BY ul.name ASC;
            """,
            (asset_id,),
        ).fetchall()
    return [dict(r) for r in rows]
