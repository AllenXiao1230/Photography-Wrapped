"""Manual user override management with full audit trail (Phase 2 & Phase 3)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.models import (
    VALID_ASSET_ROLES,
    VALID_EDIT_STATUSES,
    UserOverrideRecord,
)
from photography_wrapped.scanner.normalize import normalize_timestamp


def set_user_override(
    db_path: Path,
    asset_id: int,
    *,
    asset_role: str | None = None,
    edit_status: str | None = None,
    captured_at: str | None = None,
    hide_gps: bool | None = None,
    reason: str | None = None,
) -> UserOverrideRecord:
    """Create or update a manual user override for an asset.

    Manual overrides always take precedence over automated classification and metadata
    enrichment and are preserved across future scans with a full audit log entry.
    """
    if asset_role is not None and asset_role not in VALID_ASSET_ROLES:
        raise ValueError(
            f"Invalid asset_role {asset_role!r}. Allowed: {sorted(VALID_ASSET_ROLES)}"
        )
    if edit_status is not None and edit_status not in VALID_EDIT_STATUSES:
        raise ValueError(
            f"Invalid edit_status {edit_status!r}. Allowed: {sorted(VALID_EDIT_STATUSES)}"
        )

    ts_local: str | None = None
    ts_utc: str | None = None
    tz_status: str | None = None
    if captured_at is not None:
        norm = normalize_timestamp(captured_at, source="user_override")
        if norm.local is None and norm.utc is None:
            raise ValueError(
                f"Unable to parse captured_at timestamp {captured_at!r}. "
                "Use ISO-8601 like '2026-05-10T14:30:00+08:00' or '2026-05-10T14:30:00'."
            )
        ts_local = norm.local
        ts_utc = norm.utc
        tz_status = norm.timezone_status

    resolved = Path(db_path).expanduser()
    apply_migrations(resolved, backup_before_migration=False)
    now = utc_now_iso()

    with connect_db(resolved, read_only=False) as conn:
        asset_row = conn.execute(
            """
            SELECT id, media_type, asset_role, edit_status
            FROM media_assets WHERE id = ?;
            """,
            (asset_id,),
        ).fetchone()
        if asset_row is None:
            raise ValueError(f"Asset #{asset_id} does not exist.")

        existing = conn.execute(
            "SELECT * FROM user_overrides WHERE asset_id = ?;", (asset_id,)
        ).fetchone()
        prev_snapshot = dict(existing) if existing else None
        action = "update" if existing else "set"

        eff_role = asset_role if asset_role is not None else (existing["asset_role"] if existing else None)
        eff_edit = edit_status if edit_status is not None else (existing["edit_status"] if existing else None)
        eff_local = ts_local if captured_at is not None else (existing["captured_at_local"] if existing else None)
        eff_utc = ts_utc if captured_at is not None else (existing["captured_at_utc"] if existing else None)
        eff_tz = tz_status if captured_at is not None else (existing["timezone_status"] if existing else None)
        eff_hide_gps = (
            (1 if hide_gps else 0)
            if hide_gps is not None
            else (int(existing["hide_gps"]) if existing else 0)
        )
        eff_reason = reason if reason is not None else (existing["reason"] if existing else None)
        created_at = existing["created_at"] if existing else now

        conn.execute(
            """
            INSERT INTO user_overrides (
                asset_id, asset_role, edit_status,
                captured_at_local, captured_at_utc, timezone_status,
                hide_gps, reason, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET
                asset_role = excluded.asset_role,
                edit_status = excluded.edit_status,
                captured_at_local = excluded.captured_at_local,
                captured_at_utc = excluded.captured_at_utc,
                timezone_status = excluded.timezone_status,
                hide_gps = excluded.hide_gps,
                reason = excluded.reason,
                updated_at = excluded.updated_at;
            """,
            (
                asset_id,
                eff_role,
                eff_edit,
                eff_local,
                eff_utc,
                eff_tz,
                eff_hide_gps,
                eff_reason,
                created_at,
                now,
            ),
        )

        # Apply classification override immediately to media_assets
        if eff_role is not None or eff_edit is not None:
            new_role = eff_role if eff_role is not None else asset_row["asset_role"]
            new_edit = eff_edit if eff_edit is not None else asset_row["edit_status"]
            conn.execute(
                """
                UPDATE media_assets
                SET asset_role = ?,
                    edit_status = ?,
                    classification_method = 'user',
                    classification_confidence = 1.0,
                    classification_reason = ?,
                    updated_at = ?
                WHERE id = ?;
                """,
                (new_role, new_edit, eff_reason or "user_override", now, asset_id),
            )

        # Apply timestamp override to metadata + provenance
        if captured_at is not None:
            conn.execute(
                """
                INSERT INTO metadata_provenance (
                    asset_id, source_kind, source_asset_id, field_group,
                    captured_at_raw, captured_at_local, captured_at_utc, timezone_status,
                    confidence, details_json, extracted_at
                )
                VALUES (?, 'user_override', NULL, 'timestamp', ?, ?, ?, ?, 1.0, ?, ?)
                ON CONFLICT(asset_id, source_kind, field_group) DO UPDATE SET
                    captured_at_raw = excluded.captured_at_raw,
                    captured_at_local = excluded.captured_at_local,
                    captured_at_utc = excluded.captured_at_utc,
                    timezone_status = excluded.timezone_status,
                    details_json = excluded.details_json,
                    extracted_at = excluded.extracted_at;
                """,
                (
                    asset_id,
                    captured_at,
                    eff_local,
                    eff_utc,
                    eff_tz or "unknown",
                    json.dumps({"reason": eff_reason}, ensure_ascii=False),
                    now,
                ),
            )
            if asset_row["media_type"] == "photo":
                pm_exists = conn.execute(
                    "SELECT 1 FROM photo_metadata WHERE asset_id = ?;", (asset_id,)
                ).fetchone()
                if pm_exists:
                    conn.execute(
                        """
                        UPDATE photo_metadata
                        SET captured_at_raw = ?, captured_at_local = ?, captured_at_utc = ?,
                            captured_at_source = 'user_override', timezone_status = ?,
                            metadata_status = CASE WHEN metadata_status = 'metadata_empty' THEN 'ok' ELSE metadata_status END
                        WHERE asset_id = ?;
                        """,
                        (captured_at, eff_local, eff_utc, eff_tz or "unknown", asset_id),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO photo_metadata (
                            asset_id, captured_at_raw, captured_at_local, captured_at_utc,
                            captured_at_source, timezone_status, tool_name, extracted_at,
                            metadata_status, retryable
                        )
                        VALUES (?, ?, ?, ?, 'user_override', ?, 'user_override', ?, 'ok', 0);
                        """,
                        (asset_id, captured_at, eff_local, eff_utc, eff_tz or "unknown", now),
                    )
            elif asset_row["media_type"] == "video":
                vm_exists = conn.execute(
                    "SELECT 1 FROM video_metadata WHERE asset_id = ?;", (asset_id,)
                ).fetchone()
                if vm_exists:
                    conn.execute(
                        """
                        UPDATE video_metadata
                        SET captured_at_raw = ?, captured_at_local = ?, captured_at_utc = ?,
                            captured_at_source = 'user_override', timezone_status = ?,
                            metadata_status = CASE WHEN metadata_status = 'metadata_empty' THEN 'ok' ELSE metadata_status END
                        WHERE asset_id = ?;
                        """,
                        (captured_at, eff_local, eff_utc, eff_tz or "unknown", asset_id),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO video_metadata (
                            asset_id, captured_at_raw, captured_at_local, captured_at_utc,
                            captured_at_source, timezone_status, tool_name, extracted_at,
                            metadata_status, retryable
                        )
                        VALUES (?, ?, ?, ?, 'user_override', ?, 'user_override', ?, 'ok', 0);
                        """,
                        (asset_id, captured_at, eff_local, eff_utc, eff_tz or "unknown", now),
                    )

        new_snapshot = dict(
            conn.execute("SELECT * FROM user_overrides WHERE asset_id = ?;", (asset_id,)).fetchone()
        )
        conn.execute(
            """
            INSERT INTO user_override_audit (
                asset_id, action, previous_json, new_json, reason, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?);
            """,
            (
                asset_id,
                action,
                json.dumps(prev_snapshot, ensure_ascii=False) if prev_snapshot else None,
                json.dumps(new_snapshot, ensure_ascii=False),
                eff_reason,
                now,
            ),
        )
        conn.commit()

    return UserOverrideRecord(
        asset_id=asset_id,
        asset_role=eff_role,
        edit_status=eff_edit,
        captured_at_local=eff_local,
        captured_at_utc=eff_utc,
        timezone_status=eff_tz,
        hide_gps=bool(eff_hide_gps),
        reason=eff_reason,
        created_at=created_at,
        updated_at=now,
    )


def clear_user_override(db_path: Path, asset_id: int, *, reason: str | None = None) -> bool:
    """Remove a manual user override and log the action to user_override_audit."""
    resolved = Path(db_path).expanduser()
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        existing = conn.execute(
            "SELECT * FROM user_overrides WHERE asset_id = ?;", (asset_id,)
        ).fetchone()
        if existing is None:
            return False
        prev_snapshot = dict(existing)
        conn.execute("DELETE FROM user_overrides WHERE asset_id = ?;", (asset_id,))
        conn.execute(
            """
            UPDATE media_assets
            SET classification_method = 'rule', updated_at = ?
            WHERE id = ? AND classification_method = 'user';
            """,
            (now, asset_id),
        )
        conn.execute(
            """
            INSERT INTO user_override_audit (
                asset_id, action, previous_json, new_json, reason, created_at
            )
            VALUES (?, 'clear', ?, NULL, ?, ?);
            """,
            (asset_id, json.dumps(prev_snapshot, ensure_ascii=False), reason, now),
        )
        conn.commit()
    return True


def list_user_overrides(db_path: Path) -> list[UserOverrideRecord]:
    """List all active manual user overrides."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "user_overrides"):
            return []
        rows = conn.execute(
            "SELECT * FROM user_overrides ORDER BY asset_id ASC;"
        ).fetchall()
    return [
        UserOverrideRecord(
            asset_id=int(r["asset_id"]),
            asset_role=r["asset_role"],
            edit_status=r["edit_status"],
            captured_at_local=r["captured_at_local"],
            captured_at_utc=r["captured_at_utc"],
            timezone_status=r["timezone_status"],
            hide_gps=bool(r["hide_gps"]),
            reason=r["reason"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )
        for r in rows
    ]


def get_asset_provenance(db_path: Path, asset_id: int) -> list[dict[str, Any]]:
    """Inspect all recorded metadata provenance entries for a given asset."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "metadata_provenance"):
            return []
        rows = conn.execute(
            """
            SELECT * FROM metadata_provenance
            WHERE asset_id = ?
            ORDER BY source_kind ASC, field_group ASC;
            """,
            (asset_id,),
        ).fetchall()
    return [dict(r) for r in rows]
