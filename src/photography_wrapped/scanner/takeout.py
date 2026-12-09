"""Google Takeout JSON sidecar parser and conservative media-pairing logic."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from photography_wrapped.models import TakeoutMetadata
from photography_wrapped.scanner.normalize import (
    normalize_unix_timestamp,
    parse_clean_str,
    parse_float,
)

SUPPLEMENTAL_TOKEN = "supplemental-metadata"
# Matches trailing "(1)" duplicate counter before .json or before supplemental suffix
NUMBERED_DUP_RE = re.compile(r"^(?P<base>.+?)\((?P<num>\d+)\)$")
EDITED_SUFFIXES = ("-edited", "_edited", "-edit", "_edit")


def _extract_valid_geo(geo_obj: Any) -> tuple[float | None, float | None]:
    if not isinstance(geo_obj, dict):
        return None, None
    lat = parse_float(geo_obj.get("latitude"))
    lon = parse_float(geo_obj.get("longitude"))
    if lat is None or lon is None:
        return None, None
    if lat == 0.0 and lon == 0.0:
        return None, None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None, None
    return lat, lon


def parse_takeout_json(path: Path) -> TakeoutMetadata | None:
    """Read-only parse of a Google Takeout sidecar JSON file.

    Returns None if the JSON file does not look like a Google Takeout photo metadata sidecar
    or cannot be parsed as a JSON object.
    """
    try:
        raw_text = path.read_text(encoding="utf-8")
        data = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None

    if not isinstance(data, dict):
        return None

    takeout_keys = {"photoTakenTime", "creationTime", "geoData", "geoDataExif", "googlePhotosOrigin"}
    if not (takeout_keys & set(data.keys())):
        return None

    title = parse_clean_str(data.get("title"))
    description = parse_clean_str(data.get("description"))

    # Prefer photoTakenTime over creationTime (creationTime can reflect upload time).
    taken_obj = data.get("photoTakenTime")
    ts_raw = taken_obj.get("timestamp") if isinstance(taken_obj, dict) else None
    ts = normalize_unix_timestamp(ts_raw, source="google_takeout_json")

    # Prefer geoDataExif (embedded camera GPS) over geoData when non-zero.
    gps_lat, gps_lon = _extract_valid_geo(data.get("geoDataExif"))
    if gps_lat is None or gps_lon is None:
        gps_lat, gps_lon = _extract_valid_geo(data.get("geoData"))

    return TakeoutMetadata(
        title=title,
        captured_at_raw=ts.raw,
        captured_at_utc=ts.utc,
        timezone_status=ts.timezone_status,
        gps_latitude=gps_lat,
        gps_longitude=gps_lon,
        description=description,
        raw_json=raw_text,
    )


def _strip_supplemental_suffix(stem_without_json: str) -> tuple[str, bool, str | None]:
    """Strip Google Takeout `.supplemental-metadata` (full or truncated) and optional `(N)` suffix.

    Returns `(cleaned_name, had_supplemental, dup_number_str)`.
    """
    dup_num: str | None = None
    working = stem_without_json
    m_num = NUMBERED_DUP_RE.match(working)
    if m_num:
        working = m_num.group("base")
        dup_num = m_num.group("num")

    if "." in working:
        prefix, tail = working.rsplit(".", 1)
        tail_lower = tail.lower()
        # Google truncates "supplemental-metadata" to any prefix >= 1 char (e.g., "supplemental-metadat", "suppl", "s")
        # Wait: guard against stripping real media extensions like "jpg"/"mov"/"heic"/"png"
        if (
            tail_lower
            and SUPPLEMENTAL_TOKEN.startswith(tail_lower)
            and tail_lower not in {"s", "su"}  # require >=3 chars unless prefix already has an extension
        ) or (
            tail_lower
            and SUPPLEMENTAL_TOKEN.startswith(tail_lower)
            and "." in prefix
        ):
            return prefix, True, dup_num

    return working, False, dup_num


def _insert_dup_number_before_ext(filename: str, dup_num: str) -> str:
    p = Path(filename)
    if p.suffix:
        return f"{p.stem}({dup_num}){p.suffix}"
    return f"{filename}({dup_num})"


def match_takeout_json_to_media(
    json_file_name: str,
    takeout_meta: TakeoutMetadata,
    dir_media_names: list[str],
) -> tuple[str | None, float, str, bool]:
    """Conservatively match a Google Takeout sidecar JSON to a media filename in the same directory.

    Returns `(matched_media_name, confidence, match_reason, is_ambiguous)`.
    Never guesses when multiple candidates tie.
    """
    if not dir_media_names or not json_file_name.lower().endswith(".json"):
        return None, 0.0, "no_candidates", False

    by_lower: dict[str, list[str]] = {}
    for name in dir_media_names:
        by_lower.setdefault(name.lower(), []).append(name)

    def unique_lookup(target: str) -> tuple[str | None, bool]:
        matches = by_lower.get(target.lower(), [])
        if len(matches) == 1:
            return matches[0], False
        if len(matches) > 1:
            return None, True
        return None, False

    stem_no_json = json_file_name[:-5]  # remove ".json"

    # 1. Exact `<media_name>.json`
    hit, amb = unique_lookup(stem_no_json)
    if amb:
        return None, 0.0, "ambiguous_exact_filename", True
    if hit:
        return hit, 0.98, "exact_filename_json", False

    # 2. Supplemental metadata suffix (full or truncated) with or without `(N)`
    cleaned, had_supp, dup_num = _strip_supplemental_suffix(stem_no_json)
    if had_supp and dup_num is None:
        hit, amb = unique_lookup(cleaned)
        if amb:
            return None, 0.0, "ambiguous_supplemental", True
        if hit:
            return hit, 0.96, "supplemental_metadata_suffix", False

    # 3. Numbered duplicate: `IMG_0001.JPG(1).json` or `IMG_0001.JPG.supplemental-metadata(1).json` -> `IMG_0001(1).JPG`
    if dup_num is not None:
        reordered = _insert_dup_number_before_ext(cleaned, dup_num)
        hit, amb = unique_lookup(reordered)
        if amb:
            return None, 0.0, "ambiguous_numbered_duplicate", True
        if hit:
            return hit, 0.92, "numbered_duplicate_suffix", False

    # 4. JSON `title` field match (handles Google's 46-51 char filename truncation!)
    if takeout_meta.title:
        title_candidates: list[tuple[str, float, str]] = []
        if dup_num is not None:
            numbered_title = _insert_dup_number_before_ext(takeout_meta.title, dup_num)
            hit, amb = unique_lookup(numbered_title)
            if amb:
                return None, 0.0, "ambiguous_title_numbered", True
            if hit:
                title_candidates.append((hit, 0.88, "takeout_title_numbered"))
        else:
            hit, amb = unique_lookup(takeout_meta.title)
            if amb:
                return None, 0.0, "ambiguous_title_exact", True
            if hit:
                # Verify filename shares a meaningful prefix to avoid pairing unrelated files
                # that happen to share an exported title string.
                t_lower = takeout_meta.title.lower()
                s_lower = cleaned.lower()
                min_prefix = min(12, len(t_lower), len(s_lower))
                if min_prefix > 0 and t_lower[:min_prefix] == s_lower[:min_prefix]:
                    title_candidates.append((hit, 0.90, "takeout_title_prefix_verified"))
                else:
                    return None, 0.0, "ambiguous_title_prefix_mismatch", True

        if len(title_candidates) == 1:
            return title_candidates[0][0], title_candidates[0][1], title_candidates[0][2], False

    # 5. Truncated prefix match (Google truncates long filenames around 46 chars)
    if len(cleaned) >= 40:
        c_lower = cleaned.lower()
        prefix_matches = [
            name for name in dir_media_names if name.lower().startswith(c_lower)
        ]
        if len(prefix_matches) == 1:
            return prefix_matches[0], 0.85, "truncated_filename_prefix", False
        if len(prefix_matches) > 1:
            return None, 0.0, "ambiguous_truncated_prefix", True

    # 6. Conservative edited variant fallback (only when NO original match exists and single edited file matches)
    base_for_edit = Path(takeout_meta.title or cleaned)
    if base_for_edit.stem and base_for_edit.suffix:
        edited_hits: list[str] = []
        for suffix in EDITED_SUFFIXES:
            candidate_name = f"{base_for_edit.stem}{suffix}{base_for_edit.suffix}"
            hit, _ = unique_lookup(candidate_name)
            if hit:
                edited_hits.append(hit)
        if len(edited_hits) == 1:
            return edited_hits[0], 0.70, "takeout_edited_variant", False
        if len(edited_hits) > 1:
            return None, 0.0, "ambiguous_edited_variant", True

    return None, 0.0, "unmatched", False
