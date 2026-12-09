"""Privacy-preserving coarse location/GPS analytics (Master Plan §8.4 & §12.4)."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db, table_exists
from photography_wrapped.scanner.normalize import coarsen_gps


def _rate(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round(num / den, 4)


def _parse_date(local_str: str | None, utc_str: str | None) -> tuple[int | None, str | None]:
    raw = local_str or utc_str
    if not raw:
        return None, None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.year, dt.date().isoformat()
    except ValueError:
        return None, None


def build_location_analytics(
    db_path: Path,
    *,
    year: int | None = None,
    precision_deg: float = 0.1,
) -> dict[str, Any]:
    """Compute coarse GPS cluster statistics while protecting exact coordinates by default.

    Privacy guarantees:
    - Never emits raw exact coordinates in analytics snapshots.
    - Respects `user_overrides.hide_gps = 1` (hidden assets are excluded from clusters).
    - Reverse geocoding is strictly OFF by default (no external network requests).
    """
    if precision_deg <= 0:
        raise ValueError("precision_deg must be positive")
    resolved = Path(db_path).expanduser()

    with connect_db(resolved, read_only=True) as conn:
        has_overrides = table_exists(conn, "user_overrides")
        override_join = "LEFT JOIN user_overrides uo ON uo.asset_id = a.id" if has_overrides else ""
        hide_gps_expr = "COALESCE(uo.hide_gps, 0)" if has_overrides else "0"
        video_cols = (
            "vm.gps_latitude AS v_lat, vm.gps_longitude AS v_lon,"
            if has_overrides
            else "NULL AS v_lat, NULL AS v_lon,"
        )

        rows = conn.execute(
            f"""
            SELECT
                a.id AS asset_id,
                a.media_type,
                COALESCE(pm.captured_at_local, vm.captured_at_local) AS captured_at_local,
                COALESCE(pm.captured_at_utc, vm.captured_at_utc) AS captured_at_utc,
                pm.gps_latitude AS p_lat,
                pm.gps_longitude AS p_lon,
                {video_cols}
                {hide_gps_expr} AS hide_gps
            FROM media_assets a
            LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
            LEFT JOIN video_metadata vm ON vm.asset_id = a.id
            {override_join}
            WHERE a.media_type IN ('photo', 'video')
              AND a.id IN (SELECT DISTINCT asset_id FROM file_locations WHERE is_available = 1);
            """
        ).fetchall()

    total_media = 0
    gps_raw_present = 0
    gps_hidden_by_user = 0
    gps_visible_assets = 0

    clusters_map: dict[tuple[float, float], dict[str, Any]] = defaultdict(
        lambda: {"unique_assets": 0, "photos": 0, "videos": 0, "dates": []}
    )

    for r in rows:
        yr, date_str = _parse_date(r["captured_at_local"], r["captured_at_utc"])
        if year is not None and yr != year:
            continue

        total_media += 1
        lat = r["p_lat"] if r["p_lat"] is not None else r["v_lat"]
        lon = r["p_lon"] if r["p_lon"] is not None else r["v_lon"]
        if lat is None or lon is None:
            continue

        gps_raw_present += 1
        if int(r["hide_gps"]) == 1:
            gps_hidden_by_user += 1
            continue

        c_lat, c_lon = coarsen_gps(float(lat), float(lon), precision_deg=precision_deg)
        if c_lat is None or c_lon is None:
            continue

        gps_visible_assets += 1
        bucket = clusters_map[(c_lat, c_lon)]
        bucket["unique_assets"] += 1
        if r["media_type"] == "photo":
            bucket["photos"] += 1
        elif r["media_type"] == "video":
            bucket["videos"] += 1
        if date_str:
            bucket["dates"].append(date_str)

    clusters = []
    for idx, ((c_lat, c_lon), data) in enumerate(
        sorted(clusters_map.items(), key=lambda kv: (-kv[1]["unique_assets"], kv[0])),
        start=1,
    ):
        dates_sorted = sorted(set(data["dates"]))
        clusters.append(
            {
                "cluster_id": f"grid_{idx:03d}",
                "coarse_latitude": c_lat,
                "coarse_longitude": c_lon,
                "unique_assets": data["unique_assets"],
                "photos": data["photos"],
                "videos": data["videos"],
                "active_days": len(dates_sorted),
                "first_date": dates_sorted[0] if dates_sorted else None,
                "last_date": dates_sorted[-1] if dates_sorted else None,
            }
        )

    return {
        "year_filter": year,
        "privacy": {
            "coarse_grid_precision_deg": precision_deg,
            "approximate_radius_km": round(precision_deg * 111.0 / 2.0, 1),
            "exact_coordinates_exposed": False,
            "reverse_geocoding_enabled": False,
        },
        "total_media_assets": total_media,
        "gps_present_in_db": gps_raw_present,
        "gps_hidden_by_user": gps_hidden_by_user,
        "gps_visible_assets": gps_visible_assets,
        "gps_coverage_rate": _rate(gps_visible_assets, total_media),
        "clusters_count": len(clusters),
        "clusters": clusters,
    }
