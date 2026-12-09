"""Timeline analytics computed strictly from SQLite trusted capture timestamps."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db

WEEKDAY_NAMES = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)


def _parse_iso_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _day_part(hour: int) -> str:
    if 0 <= hour <= 5:
        return "night_00_05"
    if 6 <= hour <= 11:
        return "morning_06_11"
    if 12 <= hour <= 17:
        return "afternoon_12_17"
    return "evening_18_23"


def _compute_longest_streak(sorted_dates: list[date]) -> dict[str, Any]:
    if not sorted_dates:
        return {
            "days": 0,
            "start_date": None,
            "end_date": None,
            "definition": (
                "Longest run of consecutive calendar days (1-day increments) with at least "
                "1 unique photo or video having a trusted capture timestamp."
            ),
        }

    best_len = 1
    best_start = sorted_dates[0]
    best_end = sorted_dates[0]

    cur_len = 1
    cur_start = sorted_dates[0]

    for prev, curr in zip(sorted_dates, sorted_dates[1:]):
        if curr - prev == timedelta(days=1):
            cur_len += 1
            if cur_len > best_len:
                best_len = cur_len
                best_start = cur_start
                best_end = curr
        else:
            cur_len = 1
            cur_start = curr

    return {
        "days": best_len,
        "start_date": best_start.isoformat(),
        "end_date": best_end.isoformat(),
        "definition": (
            "Longest run of consecutive calendar days (1-day increments) with at least "
            "1 unique photo or video having a trusted capture timestamp."
        ),
    }


def build_timeline_analytics(
    db_path: Path,
    *,
    year: int | None = None,
) -> dict[str, Any]:
    """Compute monthly, weekly, daily, weekday, hour-of-day, streak, and source timelines.

    Rules (Master Plan §12.2):
    - Excludes sidecars from shooting totals (photos & videos only).
    - Uses ONLY trusted capture timestamps (photo_metadata / video_metadata) in primary stats.
    - Reports missing capture timestamps and filesystem mtime fallback separately.
    - Uses ONLY assets with `captured_at_local` for hour-of-day distribution so UTC-only
      timestamps never distort local shooting hours.
    """
    resolved = Path(db_path).expanduser()

    with connect_db(resolved, read_only=True) as conn:
        rows = conn.execute(
            """
            SELECT
                a.id AS asset_id,
                a.media_type,
                COALESCE(pm.captured_at_local, vm.captured_at_local) AS captured_at_local,
                COALESCE(pm.captured_at_utc, vm.captured_at_utc) AS captured_at_utc,
                COALESCE(pm.timezone_status, vm.timezone_status, 'unknown') AS timezone_status,
                COUNT(fl.id) AS physical_files,
                MIN(fl.mtime_ns) AS min_mtime_ns
            FROM media_assets a
            JOIN file_locations fl ON fl.asset_id = a.id AND fl.is_available = 1
            LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
            LEFT JOIN video_metadata vm ON vm.asset_id = a.id
            WHERE a.media_type IN ('photo', 'video')
            GROUP BY a.id
            ORDER BY a.id ASC;
            """
        ).fetchall()

        source_loc_rows = conn.execute(
            """
            SELECT DISTINCT
                fl.source_id,
                a.id AS asset_id,
                a.media_type,
                COALESCE(pm.captured_at_local, vm.captured_at_local) AS captured_at_local,
                COALESCE(pm.captured_at_utc, vm.captured_at_utc) AS captured_at_utc
            FROM file_locations fl
            JOIN media_assets a ON a.id = fl.asset_id
            LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
            LEFT JOIN video_metadata vm ON vm.asset_id = a.id
            WHERE fl.is_available = 1
              AND a.media_type IN ('photo', 'video');
            """
        ).fetchall()

    monthly_map: dict[str, dict[str, int]] = defaultdict(
        lambda: {"unique_assets": 0, "physical_files": 0, "photos": 0, "videos": 0}
    )
    weekly_map: dict[str, dict[str, int]] = defaultdict(
        lambda: {"unique_assets": 0, "physical_files": 0}
    )
    daily_map: dict[str, dict[str, int]] = defaultdict(
        lambda: {"unique_assets": 0, "physical_files": 0, "photos": 0, "videos": 0}
    )
    weekday_counts = [0] * 7
    hour_counts = [0] * 24
    day_part_counts = {
        "night_00_05": 0,
        "morning_06_11": 0,
        "afternoon_12_17": 0,
        "evening_18_23": 0,
    }
    fs_fallback_monthly: dict[str, int] = defaultdict(int)

    trusted_unique_total = 0
    trusted_physical_total = 0
    local_time_assets = 0
    utc_only_assets = 0
    missing_capture_time_assets = 0
    outside_selected_year_assets = 0
    active_dates_set: set[date] = set()

    for r in rows:
        local_dt = _parse_iso_datetime(r["captured_at_local"])
        utc_dt = _parse_iso_datetime(r["captured_at_utc"])
        phys = int(r["physical_files"])
        mtype = str(r["media_type"])

        primary_dt = local_dt or utc_dt
        if primary_dt is None:
            missing_capture_time_assets += 1
            if r["min_mtime_ns"] is not None:
                fs_dt = datetime.fromtimestamp(int(r["min_mtime_ns"]) / 1e9, tz=timezone.utc)
                if year is None or fs_dt.year == year:
                    fs_fallback_monthly[fs_dt.strftime("%Y-%m")] += 1
            continue

        if year is not None and primary_dt.year != year:
            outside_selected_year_assets += 1
            continue

        trusted_unique_total += 1
        trusted_physical_total += phys
        if local_dt is not None:
            local_time_assets += 1
            hour_counts[local_dt.hour] += 1
            day_part_counts[_day_part(local_dt.hour)] += 1
        else:
            utc_only_assets += 1

        d = primary_dt.date()
        active_dates_set.add(d)
        month_key = d.strftime("%Y-%m")
        iso_year, iso_week, _ = d.isocalendar()
        week_key = f"{iso_year}-W{iso_week:02d}"
        day_key = d.isoformat()

        m_bucket = monthly_map[month_key]
        m_bucket["unique_assets"] += 1
        m_bucket["physical_files"] += phys
        if mtype == "photo":
            m_bucket["photos"] += 1
        elif mtype == "video":
            m_bucket["videos"] += 1

        w_bucket = weekly_map[week_key]
        w_bucket["unique_assets"] += 1
        w_bucket["physical_files"] += phys

        d_bucket = daily_map[day_key]
        d_bucket["unique_assets"] += 1
        d_bucket["physical_files"] += phys
        if mtype == "photo":
            d_bucket["photos"] += 1
        elif mtype == "video":
            d_bucket["videos"] += 1

        weekday_counts[d.weekday()] += 1

    # Per-source monthly distribution
    by_source_monthly: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for sr in source_loc_rows:
        dt = _parse_iso_datetime(sr["captured_at_local"]) or _parse_iso_datetime(sr["captured_at_utc"])
        if dt is None:
            continue
        if year is not None and dt.year != year:
            continue
        by_source_monthly[str(sr["source_id"])][dt.strftime("%Y-%m")] += 1

    # Ensure all 12 months are present in order when filtering a specific year
    if year is not None:
        month_keys = [f"{year:04d}-{m:02d}" for m in range(1, 13)]
    else:
        month_keys = sorted(monthly_map.keys())

    monthly = [
        {
            "month": mk,
            "unique_assets": monthly_map[mk]["unique_assets"],
            "physical_files": monthly_map[mk]["physical_files"],
            "photos": monthly_map[mk]["photos"],
            "videos": monthly_map[mk]["videos"],
        }
        for mk in month_keys
    ]

    weekly = [
        {
            "week": wk,
            "unique_assets": weekly_map[wk]["unique_assets"],
            "physical_files": weekly_map[wk]["physical_files"],
        }
        for wk in sorted(weekly_map.keys())
    ]

    daily = [
        {
            "date": dk,
            "unique_assets": daily_map[dk]["unique_assets"],
            "physical_files": daily_map[dk]["physical_files"],
            "photos": daily_map[dk]["photos"],
            "videos": daily_map[dk]["videos"],
        }
        for dk in sorted(daily_map.keys())
    ]

    by_weekday = [
        {"weekday_index": idx, "weekday": WEEKDAY_NAMES[idx], "unique_assets": weekday_counts[idx]}
        for idx in range(7)
    ]

    by_hour_of_day = [
        {"hour": hr, "unique_assets": hour_counts[hr]} for hr in range(24)
    ]

    busiest_month = None
    non_zero_months = [m for m in monthly if m["unique_assets"] > 0]
    if non_zero_months:
        top_m = max(non_zero_months, key=lambda x: (x["unique_assets"], x["month"]))
        busiest_month = {"month": top_m["month"], "unique_assets": top_m["unique_assets"]}

    busiest_day = None
    if daily:
        top_d = max(daily, key=lambda x: (x["unique_assets"], x["date"]))
        busiest_day = {"date": top_d["date"], "unique_assets": top_d["unique_assets"]}

    busiest_weekday = None
    if any(weekday_counts):
        top_w = max(by_weekday, key=lambda x: x["unique_assets"])
        busiest_weekday = {"weekday": top_w["weekday"], "unique_assets": top_w["unique_assets"]}

    sorted_dates = sorted(active_dates_set)
    streak = _compute_longest_streak(sorted_dates)

    return {
        "year_filter": year,
        "trusted_assets_included": trusted_unique_total,
        "trusted_physical_files_included": trusted_physical_total,
        "timestamp_basis": {
            "with_local_time": local_time_assets,
            "utc_only_no_local": utc_only_assets,
            "missing_capture_time": missing_capture_time_assets,
            "outside_selected_year": outside_selected_year_assets,
        },
        "active_shooting_days": len(sorted_dates),
        "busiest_month": busiest_month,
        "busiest_day": busiest_day,
        "busiest_weekday": busiest_weekday,
        "longest_streak": streak,
        "monthly": monthly,
        "weekly": weekly,
        "daily": daily,
        "by_weekday": by_weekday,
        "by_hour_of_day": by_hour_of_day,
        "hour_of_day_sample_size": local_time_assets,
        "by_day_part": day_part_counts,
        "by_source_monthly": {
            sid: [{"month": mk, "unique_assets": cnt} for mk, cnt in sorted(mmap.items())]
            for sid, mmap in sorted(by_source_monthly.items())
        },
        "filesystem_mtime_fallback": {
            "note": (
                "Assets lacking trusted EXIF/FFprobe/Takeout capture timestamps are excluded "
                "from primary timeline statistics and summarized here by filesystem mtime (UTC) only."
            ),
            "missing_capture_time_assets": missing_capture_time_assets,
            "by_month_utc": [
                {"month": mk, "unique_assets": cnt}
                for mk, cnt in sorted(fs_fallback_monthly.items())
            ],
        },
    }
