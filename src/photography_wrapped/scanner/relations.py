"""Phase 2 & Phase 3 asset relation discovery, Google Takeout enrichment, and review helpers."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.models import (
    VALID_RELATION_TYPES,
    VALID_REVIEW_STATUSES,
    RelationBuildSummary,
)
from photography_wrapped.scanner.file_types import RAW_EXTENSIONS
from photography_wrapped.scanner.takeout import (
    match_takeout_json_to_media,
    parse_takeout_json,
)

IPHONE_EDITED_RE = re.compile(r"^(?P<prefix>IMG_)E(?P<digits>\d+)$", re.IGNORECASE)
EXPORT_STEM_SUFFIX_RE = re.compile(
    r"(?:[-_](?:edited|edit|export|final|web|lr))$", re.IGNORECASE
)


def _parent_dir(relative_path: str) -> str:
    if "/" not in relative_path:
        return ""
    return relative_path.rsplit("/", 1)[0]


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _timestamps_compatible(
    ts_a_utc: str | None,
    ts_a_local: str | None,
    ts_b_utc: str | None,
    ts_b_local: str | None,
    *,
    max_delta_seconds: float = 120.0,
) -> tuple[bool, float | None]:
    """Compare two timestamps when comparable; returns `(compatible, delta_seconds)`."""
    dt_a = _parse_iso_dt(ts_a_utc)
    dt_b = _parse_iso_dt(ts_b_utc)
    if dt_a is not None and dt_b is not None:
        delta = abs((dt_a - dt_b).total_seconds())
        return delta <= max_delta_seconds, delta

    # Compare naive local strings only if both are naive (or both have offsets)
    dt_la = _parse_iso_dt(ts_a_local)
    dt_lb = _parse_iso_dt(ts_b_local)
    if dt_la is not None and dt_lb is not None and (dt_la.tzinfo is None) == (dt_lb.tzinfo is None):
        delta = abs((dt_la - dt_lb).total_seconds())
        return delta <= max_delta_seconds, delta

    return True, None


def _upsert_proposed_relation(
    conn: sqlite3.Connection,
    *,
    from_asset_id: int,
    to_asset_id: int,
    relation_type: str,
    detection_method: str,
    confidence: float | None,
    evidence: dict[str, Any],
    now: str,
) -> tuple[bool, bool]:
    """Insert or update a proposed relation without ever overwriting reviewed/user relations.

    Returns `(was_upserted, was_preserved_reviewed)`.
    """
    if from_asset_id == to_asset_id:
        return False, False

    existing = conn.execute(
        """
        SELECT id, review_status, detection_method, confidence
        FROM asset_relations
        WHERE from_asset_id = ? AND to_asset_id = ? AND relation_type = ?;
        """,
        (from_asset_id, to_asset_id, relation_type),
    ).fetchone()

    if existing is not None and (
        existing["review_status"] in ("confirmed", "rejected")
        or existing["detection_method"] == "user"
    ):
        return False, True

    # Never downgrade an existing higher-confidence proposed relation with a weaker fallback rule.
    if (
        existing is not None
        and existing["confidence"] is not None
        and confidence is not None
        and float(existing["confidence"]) > float(confidence)
    ):
        return False, False

    evidence_json = json.dumps(evidence, ensure_ascii=False)
    if existing is None:
        conn.execute(
            """
            INSERT INTO asset_relations (
                from_asset_id, to_asset_id, relation_type,
                detection_method, confidence, review_status,
                evidence_json, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, 'proposed', ?, ?, ?);
            """,
            (
                from_asset_id,
                to_asset_id,
                relation_type,
                detection_method,
                confidence,
                evidence_json,
                now,
                now,
            ),
        )
    else:
        conn.execute(
            """
            UPDATE asset_relations
            SET detection_method = ?, confidence = ?, evidence_json = ?, updated_at = ?
            WHERE id = ?;
            """,
            (detection_method, confidence, evidence_json, now, int(existing["id"])),
        )
    return True, False


def _record_takeout_provenance_and_enrich(
    conn: sqlite3.Connection,
    *,
    media_asset_id: int,
    media_type: str,
    sidecar_asset_id: int,
    takeout_meta: Any,
    confidence: float,
    match_reason: str,
    now: str,
) -> bool:
    """Persist auditable Google Takeout provenance and safely fill missing fallback metadata.

    Priority rules (Master Plan §8.3):
    - Never overwrites user_overrides.
    - Never overwrites existing EXIF/FFprobe capture timestamps or GPS.
    - Records full provenance in `metadata_provenance` regardless of whether EXIF existed.
    """
    conn.execute(
        """
        INSERT INTO metadata_provenance (
            asset_id, source_kind, source_asset_id, field_group,
            captured_at_raw, captured_at_local, captured_at_utc, timezone_status,
            gps_latitude, gps_longitude, confidence, details_json, extracted_at
        )
        VALUES (?, 'google_takeout_json', ?, 'full', ?, NULL, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(asset_id, source_kind, field_group) DO UPDATE SET
            source_asset_id = excluded.source_asset_id,
            captured_at_raw = excluded.captured_at_raw,
            captured_at_utc = excluded.captured_at_utc,
            timezone_status = excluded.timezone_status,
            gps_latitude = excluded.gps_latitude,
            gps_longitude = excluded.gps_longitude,
            confidence = excluded.confidence,
            details_json = excluded.details_json,
            extracted_at = excluded.extracted_at;
        """,
        (
            media_asset_id,
            sidecar_asset_id,
            takeout_meta.captured_at_raw,
            takeout_meta.captured_at_utc,
            takeout_meta.timezone_status,
            takeout_meta.gps_latitude,
            takeout_meta.gps_longitude,
            confidence,
            json.dumps(
                {
                    "title": takeout_meta.title,
                    "description": takeout_meta.description,
                    "match_reason": match_reason,
                },
                ensure_ascii=False,
            ),
            now,
        ),
    )

    # Check if user override explicitly locks timestamp
    ov = conn.execute(
        "SELECT captured_at_local, captured_at_utc FROM user_overrides WHERE asset_id = ?;",
        (media_asset_id,),
    ).fetchone()
    user_locked_time = ov is not None and (
        ov["captured_at_local"] is not None or ov["captured_at_utc"] is not None
    )

    applied = False
    if media_type == "photo":
        row = conn.execute(
            """
            SELECT captured_at_local, captured_at_utc, gps_latitude, gps_longitude, metadata_status
            FROM photo_metadata WHERE asset_id = ?;
            """,
            (media_asset_id,),
        ).fetchone()
        if row is None:
            if takeout_meta.captured_at_utc or takeout_meta.gps_latitude is not None:
                conn.execute(
                    """
                    INSERT INTO photo_metadata (
                        asset_id, captured_at_raw, captured_at_local, captured_at_utc,
                        captured_at_source, timezone_status,
                        gps_latitude, gps_longitude,
                        tool_name, extracted_at, metadata_status, retryable
                    )
                    VALUES (?, ?, NULL, ?, ?, ?, ?, ?, 'google_takeout_json', ?, 'ok', 0);
                    """,
                    (
                        media_asset_id,
                        takeout_meta.captured_at_raw,
                        takeout_meta.captured_at_utc if not user_locked_time else None,
                        "google_takeout_json" if (takeout_meta.captured_at_utc and not user_locked_time) else None,
                        takeout_meta.timezone_status if not user_locked_time else "unknown",
                        takeout_meta.gps_latitude,
                        takeout_meta.gps_longitude,
                        now,
                    ),
                )
                applied = True
        else:
            updates: list[str] = []
            params: list[Any] = []
            if (
                not user_locked_time
                and takeout_meta.captured_at_utc is not None
                and row["captured_at_local"] is None
                and row["captured_at_utc"] is None
            ):
                updates.extend(
                    [
                        "captured_at_raw = ?",
                        "captured_at_utc = ?",
                        "captured_at_source = 'google_takeout_json'",
                        "timezone_status = 'utc'",
                    ]
                )
                params.extend([takeout_meta.captured_at_raw, takeout_meta.captured_at_utc])
                if row["metadata_status"] == "metadata_empty":
                    updates.append("metadata_status = 'ok'")
                applied = True

            if (
                takeout_meta.gps_latitude is not None
                and takeout_meta.gps_longitude is not None
                and row["gps_latitude"] is None
                and row["gps_longitude"] is None
            ):
                updates.extend(["gps_latitude = ?", "gps_longitude = ?"])
                params.extend([takeout_meta.gps_latitude, takeout_meta.gps_longitude])
                if row["metadata_status"] == "metadata_empty" and "metadata_status = 'ok'" not in updates:
                    updates.append("metadata_status = 'ok'")
                applied = True

            if updates:
                params.append(media_asset_id)
                conn.execute(
                    f"UPDATE photo_metadata SET {', '.join(updates)} WHERE asset_id = ?;",
                    params,
                )

    elif media_type == "video":
        row = conn.execute(
            """
            SELECT captured_at_local, captured_at_utc, gps_latitude, gps_longitude, metadata_status
            FROM video_metadata WHERE asset_id = ?;
            """,
            (media_asset_id,),
        ).fetchone()
        if row is not None:
            updates = []
            params = []
            if (
                not user_locked_time
                and takeout_meta.captured_at_utc is not None
                and row["captured_at_local"] is None
                and row["captured_at_utc"] is None
            ):
                updates.extend(
                    [
                        "captured_at_raw = ?",
                        "captured_at_utc = ?",
                        "captured_at_source = 'google_takeout_json'",
                        "timezone_status = 'utc'",
                    ]
                )
                params.extend([takeout_meta.captured_at_raw, takeout_meta.captured_at_utc])
                if row["metadata_status"] == "metadata_empty":
                    updates.append("metadata_status = 'ok'")
                applied = True
            if (
                takeout_meta.gps_latitude is not None
                and takeout_meta.gps_longitude is not None
                and row["gps_latitude"] is None
                and row["gps_longitude"] is None
            ):
                updates.extend(["gps_latitude = ?", "gps_longitude = ?"])
                params.extend([takeout_meta.gps_latitude, takeout_meta.gps_longitude])
                applied = True
            if updates:
                params.append(media_asset_id)
                conn.execute(
                    f"UPDATE video_metadata SET {', '.join(updates)} WHERE asset_id = ?;",
                    params,
                )

    return applied


def build_relations(
    db_path: Path,
    *,
    source_id: str | None = None,
) -> RelationBuildSummary:
    """Discover and persist Phase 2/3 asset relations and Google Takeout metadata links.

    Strictly read-only with respect to media files; preserves user-reviewed relations.
    """
    resolved = Path(db_path).expanduser()
    apply_migrations(resolved, backup_before_migration=False)

    summary = RelationBuildSummary()
    now = utc_now_iso()

    with connect_db(resolved, read_only=False) as conn:
        source_filter = "AND fl.source_id = ?" if source_id else ""
        params: tuple[Any, ...] = (source_id,) if source_id else ()

        rows = conn.execute(
            f"""
            SELECT
                fl.id AS location_id,
                fl.source_id,
                fl.relative_path,
                fl.absolute_path_snapshot,
                fl.file_name,
                fl.extension,
                a.id AS asset_id,
                a.media_type,
                a.file_format,
                a.asset_role,
                a.edit_status,
                a.duration_seconds,
                pm.captured_at_local AS photo_local,
                pm.captured_at_utc AS photo_utc,
                pm.camera_model AS photo_camera_model,
                pm.content_identifier AS photo_content_id,
                vm.captured_at_local AS video_local,
                vm.captured_at_utc AS video_utc,
                vm.camera_make AS video_camera_make,
                vm.content_identifier AS video_content_id
            FROM file_locations fl
            JOIN media_assets a ON a.id = fl.asset_id
            LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
            LEFT JOIN video_metadata vm ON vm.asset_id = a.id
            WHERE fl.is_available = 1
              {source_filter}
            ORDER BY fl.source_id, fl.relative_path;
            """,
            params,
        ).fetchall()

        # Group entries by (source_id, parent_dir) for local directory pairing
        by_dir: dict[tuple[str, str], list[dict[str, Any]]] = {}
        by_source: dict[str, list[dict[str, Any]]] = {}
        photos_by_content_id: dict[str, list[dict[str, Any]]] = {}
        videos_by_content_id: dict[str, list[dict[str, Any]]] = {}

        for r in rows:
            item = dict(r)
            item["stem"] = Path(item["file_name"]).stem
            item["stem_lower"] = item["stem"].lower()
            item["parent_dir"] = _parent_dir(item["relative_path"])
            by_dir.setdefault((item["source_id"], item["parent_dir"]), []).append(item)
            by_source.setdefault(item["source_id"], []).append(item)

            if item["media_type"] == "photo" and item["photo_content_id"]:
                photos_by_content_id.setdefault(item["photo_content_id"], []).append(item)
            elif item["media_type"] == "video" and item["video_content_id"]:
                videos_by_content_id.setdefault(item["video_content_id"], []).append(item)

        # 1. Apple Live Photo pairing via ContentIdentifier (highest precision, cross-dir safe)
        live_photo_cid_pairs: set[tuple[int, int]] = set()
        for cid, photo_list in photos_by_content_id.items():
            video_list = videos_by_content_id.get(cid, [])
            if len({p["asset_id"] for p in photo_list}) == 1 and len({v["asset_id"] for v in video_list}) == 1:
                p_item = photo_list[0]
                v_item = video_list[0]
                live_photo_cid_pairs.add((p_item["asset_id"], v_item["asset_id"]))
                upserted, preserved = _upsert_proposed_relation(
                    conn,
                    from_asset_id=p_item["asset_id"],
                    to_asset_id=v_item["asset_id"],
                    relation_type="live_photo_pair",
                    detection_method="apple_content_id",
                    confidence=0.98,
                    evidence={"content_identifier": cid},
                    now=now,
                )
                if upserted:
                    summary.live_photo_pairs_upserted += 1
                elif preserved:
                    summary.preserved_reviewed_relations += 1

        # Directory-scoped pairing passes
        for (src_id, pdir), items in by_dir.items():
            media_items = [it for it in items if it["media_type"] in ("photo", "video")]
            photo_items = [it for it in items if it["media_type"] == "photo"]
            video_items = [it for it in items if it["media_type"] == "video"]
            raw_items = [it for it in photo_items if it["file_format"] in RAW_EXTENSIONS]
            jpg_items = [it for it in photo_items if it["file_format"] == "jpg"]
            xmp_items = [it for it in items if it["media_type"] == "sidecar" and it["file_format"] == "xmp"]
            json_items = [it for it in items if it["media_type"] == "sidecar" and it["file_format"] == "json"]

            # 2. RAW + JPEG pairing (`raw_to_jpeg`)
            jpg_by_stem: dict[str, list[dict[str, Any]]] = {}
            for j in jpg_items:
                jpg_by_stem.setdefault(j["stem_lower"], []).append(j)

            for raw in raw_items:
                candidates = jpg_by_stem.get(raw["stem_lower"], [])
                if len(candidates) != 1:
                    continue
                jpg = candidates[0]
                compatible, delta = _timestamps_compatible(
                    raw["photo_utc"],
                    raw["photo_local"],
                    jpg["photo_utc"],
                    jpg["photo_local"],
                    max_delta_seconds=120.0,
                )
                if not compatible:
                    continue
                confidence = 0.95 if (delta is not None and delta <= 5.0) else 0.80
                upserted, preserved = _upsert_proposed_relation(
                    conn,
                    from_asset_id=raw["asset_id"],
                    to_asset_id=jpg["asset_id"],
                    relation_type="raw_to_jpeg",
                    detection_method="filename_stem",
                    confidence=confidence,
                    evidence={
                        "source_id": src_id,
                        "directory": pdir,
                        "raw_file": raw["file_name"],
                        "jpeg_file": jpg["file_name"],
                        "timestamp_delta_seconds": delta,
                    },
                    now=now,
                )
                if upserted:
                    summary.raw_to_jpeg_upserted += 1
                elif preserved:
                    summary.preserved_reviewed_relations += 1

            # 3. XMP sidecar pairing (`sidecar_for`)
            media_by_name_lower = {it["file_name"].lower(): it for it in media_items}
            media_by_stem_lower: dict[str, list[dict[str, Any]]] = {}
            for m in media_items:
                media_by_stem_lower.setdefault(m["stem_lower"], []).append(m)

            for xmp in xmp_items:
                xmp_stem = xmp["stem"]  # e.g. "DSCF0001.RAF" or "DSCF0001"
                target: dict[str, Any] | None = None
                confidence = 0.90
                match_basis = "stem_match"

                if xmp_stem.lower() in media_by_name_lower:
                    target = media_by_name_lower[xmp_stem.lower()]
                    confidence = 0.98
                    match_basis = "exact_filename_xmp"
                else:
                    stem_hits = media_by_stem_lower.get(xmp_stem.lower(), [])
                    if len(stem_hits) == 1:
                        target = stem_hits[0]
                    elif len(stem_hits) > 1:
                        # Prefer RAW target if RAW + JPEG pair shares stem
                        raw_hits = [h for h in stem_hits if h["file_format"] in RAW_EXTENSIONS]
                        if len(raw_hits) == 1:
                            target = raw_hits[0]
                            match_basis = "stem_match_prefer_raw"

                if target is not None:
                    upserted, preserved = _upsert_proposed_relation(
                        conn,
                        from_asset_id=xmp["asset_id"],
                        to_asset_id=target["asset_id"],
                        relation_type="sidecar_for",
                        detection_method="xmp_sidecar",
                        confidence=confidence,
                        evidence={
                            "source_id": src_id,
                            "sidecar_file": xmp["file_name"],
                            "target_file": target["file_name"],
                            "match_basis": match_basis,
                        },
                        now=now,
                    )
                    if upserted:
                        summary.xmp_sidecars_upserted += 1
                    elif preserved:
                        summary.preserved_reviewed_relations += 1

            # 4. Google Takeout JSON sidecar pairing + metadata provenance/fallback enrichment
            dir_media_names = [m["file_name"] for m in media_items]
            for js in json_items:
                js_path = Path(js["absolute_path_snapshot"])
                if not js_path.is_file():
                    continue
                tmeta = parse_takeout_json(js_path)
                if tmeta is None:
                    continue

                matched_name, conf, reason, is_ambiguous = match_takeout_json_to_media(
                    js["file_name"], tmeta, dir_media_names
                )
                if is_ambiguous:
                    summary.takeout_ambiguous_skipped += 1
                    continue
                if matched_name is None:
                    continue

                target = media_by_name_lower.get(matched_name.lower())
                if target is None:
                    continue

                upserted, preserved = _upsert_proposed_relation(
                    conn,
                    from_asset_id=js["asset_id"],
                    to_asset_id=target["asset_id"],
                    relation_type="sidecar_for",
                    detection_method="takeout_json",
                    confidence=conf,
                    evidence={
                        "source_id": src_id,
                        "sidecar_file": js["file_name"],
                        "target_file": target["file_name"],
                        "match_reason": reason,
                        "takeout_title": tmeta.title,
                        "takeout_captured_at_utc": tmeta.captured_at_utc,
                    },
                    now=now,
                )
                if upserted:
                    summary.takeout_sidecars_upserted += 1
                elif preserved:
                    summary.preserved_reviewed_relations += 1

                # Apply provenance and fallback enrichment for high-confidence unique matches
                if conf >= 0.85:
                    if _record_takeout_provenance_and_enrich(
                        conn,
                        media_asset_id=target["asset_id"],
                        media_type=target["media_type"],
                        sidecar_asset_id=js["asset_id"],
                        takeout_meta=tmeta,
                        confidence=conf,
                        match_reason=reason,
                        now=now,
                    ):
                        summary.takeout_metadata_applied += 1

            # 5. Live Photo fallback pairing by same stem (HEIC/JPG + short MOV <= 5s)
            video_by_stem: dict[str, list[dict[str, Any]]] = {}
            for v in video_items:
                if v["file_format"] == "mov":
                    video_by_stem.setdefault(v["stem_lower"], []).append(v)

            for p in photo_items:
                if p["file_format"] not in ("heic", "heif", "jpg"):
                    continue
                v_cands = video_by_stem.get(p["stem_lower"], [])
                if len(v_cands) != 1:
                    continue
                v = v_cands[0]
                if (p["asset_id"], v["asset_id"]) in live_photo_cid_pairs:
                    continue
                is_short_mov = v["duration_seconds"] is not None and v["duration_seconds"] <= 5.0
                is_apple = (
                    (v["video_camera_make"] and "apple" in v["video_camera_make"].lower())
                    or p["asset_role"] == "phone_original"
                )
                if not (is_short_mov or is_apple):
                    continue
                upserted, preserved = _upsert_proposed_relation(
                    conn,
                    from_asset_id=p["asset_id"],
                    to_asset_id=v["asset_id"],
                    relation_type="live_photo_pair",
                    detection_method="filename_stem",
                    confidence=0.85,
                    evidence={
                        "source_id": src_id,
                        "photo_file": p["file_name"],
                        "video_file": v["file_name"],
                        "duration_seconds": v["duration_seconds"],
                    },
                    now=now,
                )
                if upserted:
                    summary.live_photo_pairs_upserted += 1
                elif preserved:
                    summary.preserved_reviewed_relations += 1

            # 6. iPhone edited pair (`IMG_1234.HEIC` -> `IMG_E1234.JPG` / `IMG_E1234.HEIC`)
            media_by_stem_single: dict[str, list[dict[str, Any]]] = {}
            for m in media_items:
                media_by_stem_single.setdefault(m["stem_lower"], []).append(m)

            for m in media_items:
                match_e = IPHONE_EDITED_RE.match(m["stem"])
                if not match_e:
                    continue
                orig_stem = f"{match_e.group('prefix')}{match_e.group('digits')}".lower()
                orig_cands = [
                    c for c in media_by_stem_single.get(orig_stem, [])
                    if c["media_type"] == m["media_type"] and c["asset_id"] != m["asset_id"]
                ]
                if len(orig_cands) != 1:
                    continue
                orig = orig_cands[0]
                upserted, preserved = _upsert_proposed_relation(
                    conn,
                    from_asset_id=orig["asset_id"],
                    to_asset_id=m["asset_id"],
                    relation_type="original_to_export",
                    detection_method="iphone_edited_pair",
                    confidence=0.90,
                    evidence={
                        "source_id": src_id,
                        "original_file": orig["file_name"],
                        "edited_file": m["file_name"],
                    },
                    now=now,
                )
                if upserted:
                    summary.original_to_export_upserted += 1
                elif preserved:
                    summary.preserved_reviewed_relations += 1

        # 7. Cross-directory within same source: original RAW/phone_original -> software-edited export
        for src_id, src_items in by_source.items():
            originals_by_stem: dict[str, list[dict[str, Any]]] = {}
            for it in src_items:
                if it["media_type"] == "photo" and it["edit_status"] == "original":
                    originals_by_stem.setdefault(it["stem_lower"], []).append(it)

            for it in src_items:
                if it["media_type"] != "photo":
                    continue
                if it["edit_status"] not in ("possibly_edited", "edited"):
                    continue
                base_stem = EXPORT_STEM_SUFFIX_RE.sub("", it["stem_lower"])
                orig_hits = [
                    o
                    for o in originals_by_stem.get(base_stem, [])
                    if o["asset_id"] != it["asset_id"]
                ]
                # Deduplicate by asset_id
                unique_origs = {o["asset_id"]: o for o in orig_hits}
                if len(unique_origs) != 1:
                    continue
                orig = next(iter(unique_origs.values()))
                compatible, delta = _timestamps_compatible(
                    orig["photo_utc"],
                    orig["photo_local"],
                    it["photo_utc"],
                    it["photo_local"],
                    max_delta_seconds=120.0,
                )
                if not compatible:
                    continue
                conf = 0.88 if (delta is not None and delta <= 5.0) else 0.78
                upserted, preserved = _upsert_proposed_relation(
                    conn,
                    from_asset_id=orig["asset_id"],
                    to_asset_id=it["asset_id"],
                    relation_type="original_to_export",
                    detection_method="export_software_stem",
                    confidence=conf,
                    evidence={
                        "source_id": src_id,
                        "original_path": orig["relative_path"],
                        "export_path": it["relative_path"],
                        "timestamp_delta_seconds": delta,
                    },
                    now=now,
                )
                if upserted:
                    summary.original_to_export_upserted += 1
                elif preserved:
                    summary.preserved_reviewed_relations += 1

        conn.commit()
    return summary


def list_relations(
    db_path: Path,
    *,
    relation_type: str | None = None,
    review_status: str | None = None,
    asset_id: int | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Query asset relations with basic asset context."""
    resolved = Path(db_path).expanduser()
    if not resolved.exists():
        return []
    clauses: list[str] = []
    params: list[Any] = []
    if relation_type:
        if relation_type not in VALID_RELATION_TYPES:
            raise ValueError(f"Invalid relation_type: {relation_type!r}")
        clauses.append("r.relation_type = ?")
        params.append(relation_type)
    if review_status:
        if review_status not in VALID_REVIEW_STATUSES:
            raise ValueError(f"Invalid review_status: {review_status!r}")
        clauses.append("r.review_status = ?")
        params.append(review_status)
    if asset_id is not None:
        clauses.append("(r.from_asset_id = ? OR r.to_asset_id = ?)")
        params.extend([asset_id, asset_id])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(max(1, int(limit)))

    with connect_db(resolved, read_only=True) as conn:
        if not table_exists(conn, "asset_relations"):
            return []
        rows = conn.execute(
            f"""
            SELECT
                r.id,
                r.from_asset_id,
                r.to_asset_id,
                r.relation_type,
                r.detection_method,
                r.confidence,
                r.review_status,
                r.evidence_json,
                r.created_at,
                r.updated_at,
                a1.file_format AS from_format,
                a2.file_format AS to_format
            FROM asset_relations r
            JOIN media_assets a1 ON a1.id = r.from_asset_id
            JOIN media_assets a2 ON a2.id = r.to_asset_id
            {where_sql}
            ORDER BY r.id ASC
            LIMIT ?;
            """,
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def review_relation(db_path: Path, relation_id: int, status: str) -> dict[str, Any]:
    """Confirm or reject a proposed asset relation so future runs preserve the decision."""
    if status not in ("confirmed", "rejected"):
        raise ValueError(f"Review status must be 'confirmed' or 'rejected', got {status!r}")
    resolved = Path(db_path).expanduser()
    now = utc_now_iso()
    with connect_db(resolved, read_only=False) as conn:
        row = conn.execute(
            "SELECT id FROM asset_relations WHERE id = ?;", (relation_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Relation #{relation_id} not found.")
        conn.execute(
            "UPDATE asset_relations SET review_status = ?, updated_at = ? WHERE id = ?;",
            (status, now, relation_id),
        )
        conn.commit()
        updated = conn.execute(
            "SELECT * FROM asset_relations WHERE id = ?;", (relation_id,)
        ).fetchone()
    return dict(updated)


def add_user_relation(
    db_path: Path,
    *,
    from_asset_id: int,
    to_asset_id: int,
    relation_type: str,
    reason: str | None = None,
) -> dict[str, Any]:
    """Manually create a user-confirmed relation between two assets."""
    if relation_type not in VALID_RELATION_TYPES:
        raise ValueError(f"Invalid relation_type: {relation_type!r}")
    if from_asset_id == to_asset_id:
        raise ValueError("Cannot relate an asset to itself.")
    resolved = Path(db_path).expanduser()
    apply_migrations(resolved, backup_before_migration=False)
    now = utc_now_iso()
    evidence = json.dumps({"reason": reason or "user_created"}, ensure_ascii=False)
    with connect_db(resolved, read_only=False) as conn:
        for aid in (from_asset_id, to_asset_id):
            if conn.execute("SELECT 1 FROM media_assets WHERE id = ?;", (aid,)).fetchone() is None:
                raise ValueError(f"Asset #{aid} does not exist.")
        conn.execute(
            """
            INSERT INTO asset_relations (
                from_asset_id, to_asset_id, relation_type,
                detection_method, confidence, review_status,
                evidence_json, created_at, updated_at
            )
            VALUES (?, ?, ?, 'user', 1.0, 'confirmed', ?, ?, ?)
            ON CONFLICT(from_asset_id, to_asset_id, relation_type) DO UPDATE SET
                detection_method = 'user',
                confidence = 1.0,
                review_status = 'confirmed',
                evidence_json = excluded.evidence_json,
                updated_at = excluded.updated_at;
            """,
            (from_asset_id, to_asset_id, relation_type, evidence, now, now),
        )
        conn.commit()
        row = conn.execute(
            """
            SELECT * FROM asset_relations
            WHERE from_asset_id = ? AND to_asset_id = ? AND relation_type = ?;
            """,
            (from_asset_id, to_asset_id, relation_type),
        ).fetchone()
    return dict(row)
