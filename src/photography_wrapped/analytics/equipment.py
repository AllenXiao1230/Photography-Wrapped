"""Camera, lens, exposure parameter, RAW/JPEG, and video gear analytics (Master Plan §12.3)."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db
from photography_wrapped.scanner.file_types import RAW_EXTENSIONS


def _rate(num: int, den: int) -> float | None:
    if den <= 0:
        return None
    return round(num / den, 4)


def _parse_year(local_str: str | None, utc_str: str | None) -> int | None:
    raw = local_str or utc_str
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).year
    except ValueError:
        return None


def _focal_bucket(mm: float) -> str:
    if mm < 24.0:
        return "ultra_wide_<24mm"
    if mm <= 35.0:
        return "wide_24_35mm"
    if mm <= 70.0:
        return "standard_36_70mm"
    if mm <= 200.0:
        return "telephoto_71_200mm"
    return "super_tele_>200mm"


def _aperture_bucket(fnum: float) -> str:
    if fnum <= 1.5:
        return "f/1.0-1.4"
    if fnum <= 2.1:
        return "f/1.6-2.0"
    if fnum <= 3.0:
        return "f/2.2-2.8"
    if fnum <= 4.2:
        return "f/3.2-4.0"
    if fnum <= 5.8:
        return "f/4.5-5.6"
    if fnum <= 8.5:
        return "f/6.3-8.0"
    if fnum <= 11.5:
        return "f/9.0-11"
    return "f/13+"


def _shutter_bucket(seconds: float) -> str:
    if seconds <= 1.0 / 1000.0:
        return "fast_<=1/1000s"
    if seconds <= 1.0 / 250.0:
        return "action_1/500-1/250s"
    if seconds <= 1.0 / 60.0:
        return "handheld_1/200-1/60s"
    if seconds < 0.5:
        return "slow_1/50-1/3s"
    return "long_exposure_>=0.5s"


def _iso_bucket(iso: int) -> str:
    if iso <= 200:
        return "base_<=200"
    if iso <= 800:
        return "low_201_800"
    if iso <= 3200:
        return "mid_801_3200"
    if iso <= 12800:
        return "high_3201_12800"
    return "ultra_>12800"


def _video_resolution_bucket(width: int | None, height: int | None) -> str:
    if width is None or height is None:
        return "unknown"
    long_edge = max(width, height)
    if long_edge >= 5760:
        return "6K+"
    if long_edge >= 3840:
        return "4K"
    if long_edge >= 2560:
        return "2.7K/QHD"
    if long_edge >= 1920:
        return "1080p"
    if long_edge >= 1280:
        return "720p"
    return "SD_<720p"


def build_equipment_analytics(
    db_path: Path,
    *,
    year: int | None = None,
) -> dict[str, Any]:
    """Compute camera, lens, focal length, exposure, flash, RAW/JPEG, and video gear metrics."""
    resolved = Path(db_path).expanduser()

    with connect_db(resolved, read_only=True) as conn:
        photo_rows = conn.execute(
            """
            SELECT
                a.id AS asset_id,
                a.file_format,
                COUNT(fl.id) AS physical_files,
                pm.captured_at_local,
                pm.captured_at_utc,
                pm.camera_make,
                pm.camera_model,
                pm.lens_make,
                pm.lens_model,
                pm.focal_length_mm,
                pm.focal_length_35mm_mm,
                pm.aperture,
                pm.shutter_seconds,
                pm.iso,
                pm.flash_fired
            FROM media_assets a
            JOIN file_locations fl ON fl.asset_id = a.id AND fl.is_available = 1
            LEFT JOIN photo_metadata pm ON pm.asset_id = a.id
            WHERE a.media_type = 'photo'
            GROUP BY a.id;
            """
        ).fetchall()

        video_rows = conn.execute(
            """
            SELECT
                a.id AS asset_id,
                a.file_format,
                COUNT(fl.id) AS physical_files,
                vm.captured_at_local,
                vm.captured_at_utc,
                vm.duration_seconds,
                vm.video_codec,
                vm.width,
                vm.height,
                vm.frame_rate,
                vm.camera_make,
                vm.camera_model
            FROM media_assets a
            JOIN file_locations fl ON fl.asset_id = a.id AND fl.is_available = 1
            LEFT JOIN video_metadata vm ON vm.asset_id = a.id
            WHERE a.media_type = 'video'
            GROUP BY a.id;
            """
        ).fetchall()

    photos_total = 0
    photos_physical_total = 0
    raw_unique = 0
    raw_physical = 0
    jpeg_unique = 0
    jpeg_physical = 0

    camera_counts: dict[tuple[str, str], dict[str, int]] = defaultdict(
        lambda: {"unique_photos": 0, "physical_files": 0}
    )
    lens_counts: dict[str, dict[str, Any]] = {}
    focal_bucket_counts: Counter[str] = Counter()
    focal_exact_counts: Counter[float] = Counter()
    aperture_bucket_counts: Counter[str] = Counter()
    shutter_bucket_counts: Counter[str] = Counter()
    iso_bucket_counts: Counter[str] = Counter()

    with_camera = 0
    with_lens = 0
    with_focal = 0
    with_aperture = 0
    with_shutter = 0
    with_iso = 0
    flash_fired = 0
    flash_not_fired = 0
    flash_unknown = 0

    for r in photo_rows:
        if year is not None:
            yr = _parse_year(r["captured_at_local"], r["captured_at_utc"])
            if yr != year:
                continue

        photos_total += 1
        phys = int(r["physical_files"])
        photos_physical_total += phys
        fmt = str(r["file_format"])
        if fmt in RAW_EXTENSIONS:
            raw_unique += 1
            raw_physical += phys
        elif fmt == "jpg":
            jpeg_unique += 1
            jpeg_physical += phys

        if r["camera_make"] or r["camera_model"]:
            with_camera += 1
            key = (str(r["camera_make"] or "Unknown"), str(r["camera_model"] or "Unknown"))
            camera_counts[key]["unique_photos"] += 1
            camera_counts[key]["physical_files"] += phys

        if r["lens_model"]:
            with_lens += 1
            lmodel = str(r["lens_model"]).strip()
            lmake = str(r["lens_make"]).strip() if r["lens_make"] else None
            entry = lens_counts.get(lmodel)
            if entry is None:
                lens_counts[lmodel] = {"lens_make": lmake, "unique_photos": 1}
            else:
                entry["unique_photos"] += 1
                if entry["lens_make"] is None and lmake is not None:
                    entry["lens_make"] = lmake

        # Prefer 35mm equivalent for bucket comparison when present, else native focal length
        focal_val = (
            float(r["focal_length_35mm_mm"])
            if r["focal_length_35mm_mm"] is not None and float(r["focal_length_35mm_mm"]) > 0
            else (
                float(r["focal_length_mm"])
                if r["focal_length_mm"] is not None and float(r["focal_length_mm"]) > 0
                else None
            )
        )
        if focal_val is not None:
            with_focal += 1
            focal_bucket_counts[_focal_bucket(focal_val)] += 1
            focal_exact_counts[round(focal_val, 1)] += 1

        if r["aperture"] is not None and float(r["aperture"]) > 0:
            with_aperture += 1
            aperture_bucket_counts[_aperture_bucket(float(r["aperture"]))] += 1

        if r["shutter_seconds"] is not None and float(r["shutter_seconds"]) > 0:
            with_shutter += 1
            shutter_bucket_counts[_shutter_bucket(float(r["shutter_seconds"]))] += 1

        if r["iso"] is not None and int(r["iso"]) > 0:
            with_iso += 1
            iso_bucket_counts[_iso_bucket(int(r["iso"]))] += 1

        if r["flash_fired"] is None:
            flash_unknown += 1
        elif int(r["flash_fired"]) == 1:
            flash_fired += 1
        else:
            flash_not_fired += 1

    # Video gear summary
    videos_total = 0
    total_video_duration = 0.0
    video_codecs: Counter[str] = Counter()
    video_resolutions: Counter[str] = Counter()
    video_fps: Counter[str] = Counter()
    video_cameras: Counter[tuple[str, str]] = Counter()

    for vr in video_rows:
        if year is not None:
            yr = _parse_year(vr["captured_at_local"], vr["captured_at_utc"])
            if yr != year:
                continue
        videos_total += 1
        if vr["duration_seconds"] is not None:
            total_video_duration += float(vr["duration_seconds"])
        if vr["video_codec"]:
            video_codecs[str(vr["video_codec"])] += 1
        video_resolutions[_video_resolution_bucket(vr["width"], vr["height"])] += 1
        if vr["frame_rate"] is not None:
            video_fps[f"{round(float(vr['frame_rate']), 2)}"] += 1
        if vr["camera_make"] or vr["camera_model"]:
            video_cameras[(str(vr["camera_make"] or "Unknown"), str(vr["camera_model"] or "Unknown"))] += 1

    cameras_list = [
        {
            "camera_make": mk,
            "camera_model": mdl,
            "unique_photos": vals["unique_photos"],
            "physical_files": vals["physical_files"],
            "share_of_known": _rate(vals["unique_photos"], with_camera),
        }
        for (mk, mdl), vals in sorted(
            camera_counts.items(),
            key=lambda kv: (-kv[1]["unique_photos"], kv[0][1]),
        )
    ]

    lenses_list = [
        {
            "lens_make": vals["lens_make"],
            "lens_model": mdl,
            "unique_photos": vals["unique_photos"],
            "share_of_known": _rate(vals["unique_photos"], with_lens),
        }
        for mdl, vals in sorted(
            lens_counts.items(), key=lambda kv: (-kv[1]["unique_photos"], kv[0])
        )
    ]

    flash_known = flash_fired + flash_not_fired

    return {
        "year_filter": year,
        "photos_analyzed": photos_total,
        "photos_physical_analyzed": photos_physical_total,
        "metadata_coverage": {
            "camera": {"known": with_camera, "total": photos_total, "rate": _rate(with_camera, photos_total)},
            "lens": {"known": with_lens, "total": photos_total, "rate": _rate(with_lens, photos_total)},
            "focal_length": {"known": with_focal, "total": photos_total, "rate": _rate(with_focal, photos_total)},
            "aperture": {"known": with_aperture, "total": photos_total, "rate": _rate(with_aperture, photos_total)},
            "shutter_speed": {"known": with_shutter, "total": photos_total, "rate": _rate(with_shutter, photos_total)},
            "iso": {"known": with_iso, "total": photos_total, "rate": _rate(with_iso, photos_total)},
            "flash": {"known": flash_known, "total": photos_total, "rate": _rate(flash_known, photos_total)},
        },
        "cameras": cameras_list,
        "lenses": lenses_list,
        "focal_length": {
            "buckets": [
                {"bucket": b, "unique_photos": c}
                for b, c in focal_bucket_counts.most_common()
            ],
            "top_mm": [
                {"mm": mm, "unique_photos": c}
                for mm, c in focal_exact_counts.most_common(10)
            ],
        },
        "aperture_buckets": [
            {"bucket": b, "unique_photos": c} for b, c in aperture_bucket_counts.most_common()
        ],
        "shutter_buckets": [
            {"bucket": b, "unique_photos": c} for b, c in shutter_bucket_counts.most_common()
        ],
        "iso_buckets": [
            {"bucket": b, "unique_photos": c} for b, c in iso_bucket_counts.most_common()
        ],
        "flash_usage": {
            "fired": flash_fired,
            "not_fired": flash_not_fired,
            "unknown": flash_unknown,
            "fired_rate_of_known": _rate(flash_fired, flash_known),
        },
        "raw_vs_jpeg": {
            "raw_unique": raw_unique,
            "raw_physical": raw_physical,
            "jpeg_unique": jpeg_unique,
            "jpeg_physical": jpeg_physical,
            "raw_share_of_raw_plus_jpeg": _rate(raw_unique, raw_unique + jpeg_unique),
        },
        "videos": {
            "total_unique": videos_total,
            "total_duration_seconds": round(total_video_duration, 2),
            "by_codec": [{"codec": k, "count": v} for k, v in video_codecs.most_common()],
            "by_resolution": [
                {"resolution": k, "count": v} for k, v in video_resolutions.most_common()
            ],
            "by_frame_rate": [{"fps": k, "count": v} for k, v in video_fps.most_common()],
            "cameras": [
                {"camera_make": mk, "camera_model": mdl, "unique_videos": cnt}
                for (mk, mdl), cnt in video_cameras.most_common()
            ],
        },
    }
