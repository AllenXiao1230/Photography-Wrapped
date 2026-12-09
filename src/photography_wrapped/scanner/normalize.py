"""Metadata parsing and timestamp/field normalization helpers."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from photography_wrapped.models import (
    NormalizedTimestamp,
    PhotoMetadataRecord,
    VideoMetadataRecord,
)

EXIF_DATETIME_RE = re.compile(
    r"^(?P<year>\d{4})[:\-](?P<month>\d{2})[:\-](?P<day>\d{2})"
    r"[T ](?P<hour>\d{2}):(?P<minute>\d{2}):(?P<second>\d{2})"
    r"(?P<frac>\.\d+)?"
    r"(?P<tz>Z|[+\-]\d{2}:?\d{2})?$"
)

OFFSET_RE = re.compile(r"^(?P<sign>[+\-])(?P<hh>\d{2}):?(?P<mm>\d{2})$")
ISO6709_RE = re.compile(
    r"^(?P<lat>[+\-]\d{1,2}(?:\.\d+)?)(?P<lon>[+\-]\d{1,3}(?:\.\d+)?)(?:[+\-]\d+(?:\.\d+)?)?/?$"
)

# Metadata fields that count as genuine embedded metadata (beyond basic filesystem/image dimensions).
MEANINGFUL_PHOTO_FIELDS = (
    "captured_at_raw",
    "camera_make",
    "camera_model",
    "lens_make",
    "lens_model",
    "focal_length_mm",
    "focal_length_35mm_mm",
    "aperture",
    "shutter_seconds",
    "iso",
    "exposure_compensation",
    "flash_fired",
    "gps_latitude",
    "gps_longitude",
    "software",
)


def _parse_offset(tz_str: str) -> tuple[timezone | None, str]:
    cleaned = tz_str.strip()
    if cleaned.upper() == "Z":
        return timezone.utc, "utc"
    match = OFFSET_RE.match(cleaned)
    if not match:
        return None, "unknown"
    sign = 1 if match.group("sign") == "+" else -1
    hours = int(match.group("hh"))
    minutes = int(match.group("mm"))
    if hours > 23 or minutes > 59:
        return None, "unknown"
    delta = timedelta(hours=sign * hours, minutes=sign * minutes)
    tz = timezone(delta)
    return tz, "explicit_offset"


def normalize_timestamp(
    raw_value: Any,
    offset_value: Any = None,
    *,
    source: str = "unknown",
) -> NormalizedTimestamp:
    """Normalize EXIF / FFprobe timestamps without ever guessing missing timezones.

    Rules (Master Plan §8.3):
    - If an explicit timezone offset or Z is present, populate both local and UTC.
    - If no timezone offset is present, store naive local ISO-8601, set utc=None,
      and mark timezone_status='unknown'.
    """
    if raw_value is None:
        return NormalizedTimestamp()
    raw_str = str(raw_value).strip()
    if not raw_str or raw_str.startswith("0000:00:00") or raw_str.startswith("0000-00-00"):
        return NormalizedTimestamp(raw=raw_str or None, source=source, timezone_status="unknown")

    match = EXIF_DATETIME_RE.match(raw_str)
    if not match:
        return NormalizedTimestamp(raw=raw_str, source=source, timezone_status="unknown")

    year = int(match.group("year"))
    month = int(match.group("month"))
    day = int(match.group("day"))
    hour = int(match.group("hour"))
    minute = int(match.group("minute"))
    second = int(match.group("second"))
    frac = match.group("frac") or ""
    microsecond = int((frac[1:] + "000000")[:6]) if frac else 0

    try:
        naive_dt = datetime(year, month, day, hour, minute, second, microsecond)
    except ValueError:
        return NormalizedTimestamp(raw=raw_str, source=source, timezone_status="unknown")

    inline_tz = match.group("tz")
    effective_tz_str = inline_tz or (str(offset_value).strip() if offset_value is not None else "")

    if effective_tz_str:
        tzinfo, tz_status = _parse_offset(effective_tz_str)
        if tzinfo is not None:
            aware_dt = naive_dt.replace(tzinfo=tzinfo)
            utc_dt = aware_dt.astimezone(timezone.utc)
            local_iso = aware_dt.isoformat()
            if utc_dt.microsecond:
                utc_iso = utc_dt.strftime("%Y-%m-%dT%H:%M:%S.%f").rstrip("0").rstrip(".") + "Z"
            else:
                utc_iso = utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            return NormalizedTimestamp(
                raw=raw_str,
                local=local_iso,
                utc=utc_iso,
                source=source,
                timezone_status=tz_status,
            )

    return NormalizedTimestamp(
        raw=raw_str,
        local=naive_dt.isoformat(),
        utc=None,
        source=source,
        timezone_status="unknown",
    )


def normalize_unix_timestamp(
    epoch_value: Any,
    *,
    source: str = "google_takeout_json",
) -> NormalizedTimestamp:
    """Convert a Unix epoch timestamp (seconds) into UTC ISO-8601 NormalizedTimestamp."""
    if epoch_value is None:
        return NormalizedTimestamp()
    raw_str = str(epoch_value).strip()
    if not raw_str:
        return NormalizedTimestamp()
    try:
        epoch_int = int(float(raw_str))
    except ValueError:
        return NormalizedTimestamp(raw=raw_str, source=source, timezone_status="unknown")
    if epoch_int <= 0:
        return NormalizedTimestamp(raw=raw_str, source=source, timezone_status="unknown")
    dt_utc = datetime.fromtimestamp(epoch_int, tz=timezone.utc)
    utc_iso = dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    return NormalizedTimestamp(
        raw=raw_str,
        local=None,
        utc=utc_iso,
        source=source,
        timezone_status="utc",
    )


def parse_iso6709_location(raw_value: Any) -> tuple[float | None, float | None]:
    """Parse Apple QuickTime ISO 6709 GPS string (e.g. '+25.0330+121.5654+012.345/')."""
    if raw_value is None:
        return None, None
    text = str(raw_value).strip()
    match = ISO6709_RE.match(text)
    if not match:
        return None, None
    lat = float(match.group("lat"))
    lon = float(match.group("lon"))
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None, None
    if lat == 0.0 and lon == 0.0:
        return None, None
    return lat, lon


def coarsen_gps(
    latitude: float | None,
    longitude: float | None,
    *,
    precision_deg: float = 0.1,
) -> tuple[float | None, float | None]:
    """Bucket precise coordinates to a coarse grid (~11 km at 0.1 deg) for privacy-safe views."""
    if latitude is None or longitude is None:
        return None, None
    if precision_deg <= 0:
        raise ValueError("precision_deg must be positive")
    coarse_lat = round(round(latitude / precision_deg) * precision_deg, 4)
    coarse_lon = round(round(longitude / precision_deg) * precision_deg, 4)
    return coarse_lat, coarse_lon


def parse_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if not text:
        return None
    if "/" in text:
        parts = text.split("/", 1)
        try:
            num = float(parts[0].strip())
            den = float(parts[1].strip())
            if den == 0:
                return None
            return num / den
        except ValueError:
            return None
    # Handle strings like "35 mm" or "2.8"
    token = text.split()[0]
    try:
        return float(token)
    except ValueError:
        return None


def parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        parsed = parse_float(text)
        return int(round(parsed)) if parsed is not None else None


def parse_clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def parse_flash_fired(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(int(value) & 1)
    text = str(value).strip().lower()
    if not text:
        return None
    try:
        return bool(int(text) & 1)
    except ValueError:
        if "did not fire" in text or "no flash" in text or text == "off":
            return False
        if "fired" in text:
            return True
        return None


def parse_gps_coord(value: Any, ref: Any = None) -> float | None:
    coord = parse_float(value)
    if coord is None:
        return None
    if ref is not None:
        ref_str = str(ref).strip().upper()
        if ref_str in {"S", "W"} and coord > 0:
            coord = -coord
    return coord


def parse_exiftool_payload(
    payload: dict[str, Any],
    *,
    tool_version: str | None,
    extracted_at: str,
) -> PhotoMetadataRecord:
    """Normalize a single ExifTool JSON object into PhotoMetadataRecord."""
    if payload.get("Error"):
        return PhotoMetadataRecord(
            metadata_status="corrupt_file",
            retryable=False,
            tool_name="exiftool",
            tool_version=tool_version,
            extracted_at=extracted_at,
            metadata_json=json.dumps(payload, ensure_ascii=False),
            error_message=str(payload.get("Error")),
        )

    # Capture timestamp precedence: DateTimeOriginal > CreateDate > ModifyDate
    ts = NormalizedTimestamp()
    if payload.get("DateTimeOriginal"):
        ts = normalize_timestamp(
            payload.get("DateTimeOriginal"),
            payload.get("OffsetTimeOriginal"),
            source="exif_datetime_original",
        )
    elif payload.get("CreateDate"):
        ts = normalize_timestamp(
            payload.get("CreateDate"),
            payload.get("OffsetTimeDigitized") or payload.get("OffsetTime"),
            source="exif_create_date",
        )
    elif payload.get("ModifyDate"):
        ts = normalize_timestamp(
            payload.get("ModifyDate"),
            payload.get("OffsetTime"),
            source="exif_modify_date",
        )

    camera_make = parse_clean_str(payload.get("Make"))
    camera_model = parse_clean_str(payload.get("Model"))
    lens_make = parse_clean_str(payload.get("LensMake"))
    lens_model = (
        parse_clean_str(payload.get("LensModel"))
        or parse_clean_str(payload.get("LensID"))
        or parse_clean_str(payload.get("Lens"))
    )

    focal_length_mm = parse_float(payload.get("FocalLength"))
    focal_length_35mm = parse_float(payload.get("FocalLengthIn35mmFormat"))
    aperture = parse_float(payload.get("FNumber"))
    if aperture is None:
        aperture = parse_float(payload.get("Aperture"))
    shutter_seconds = parse_float(payload.get("ExposureTime"))
    if shutter_seconds is None:
        shutter_seconds = parse_float(payload.get("ShutterSpeedValue"))
    iso = parse_int(payload.get("ISO"))
    exposure_comp = parse_float(payload.get("ExposureCompensation"))
    flash_fired = parse_flash_fired(payload.get("Flash"))
    orientation = parse_int(payload.get("Orientation"))

    width = parse_int(payload.get("ImageWidth")) or parse_int(payload.get("ExifImageWidth"))
    height = parse_int(payload.get("ImageHeight")) or parse_int(payload.get("ExifImageHeight"))

    gps_lat = parse_gps_coord(payload.get("GPSLatitude"), payload.get("GPSLatitudeRef"))
    gps_lon = parse_gps_coord(payload.get("GPSLongitude"), payload.get("GPSLongitudeRef"))
    if gps_lat == 0.0 and gps_lon == 0.0:
        gps_lat, gps_lon = None, None
    software = parse_clean_str(payload.get("Software"))
    content_identifier = (
        parse_clean_str(payload.get("ContentIdentifier"))
        or parse_clean_str(payload.get("MediaGroupUUID"))
        or parse_clean_str(payload.get("AssetIdentifier"))
    )

    candidate = PhotoMetadataRecord(
        metadata_status="ok",
        retryable=False,
        captured_at_raw=ts.raw,
        captured_at_local=ts.local,
        captured_at_utc=ts.utc,
        captured_at_source=ts.source,
        timezone_status=ts.timezone_status,
        camera_make=camera_make,
        camera_model=camera_model,
        lens_make=lens_make,
        lens_model=lens_model,
        focal_length_mm=focal_length_mm,
        focal_length_35mm_mm=focal_length_35mm,
        aperture=aperture,
        shutter_seconds=shutter_seconds,
        iso=iso,
        exposure_compensation=exposure_comp,
        flash_fired=flash_fired,
        orientation=orientation,
        width=width,
        height=height,
        gps_latitude=gps_lat,
        gps_longitude=gps_lon,
        software=software,
        tool_name="exiftool",
        tool_version=tool_version,
        extracted_at=extracted_at,
        metadata_json=json.dumps(payload, ensure_ascii=False),
        content_identifier=content_identifier,
    )

    has_meaningful = any(getattr(candidate, field) is not None for field in MEANINGFUL_PHOTO_FIELDS)
    if not has_meaningful:
        return PhotoMetadataRecord(
            **{
                **candidate.__dict__,
                "metadata_status": "metadata_empty",
                "retryable": False,
            }
        )
    return candidate


def _ci_get(mapping: dict[str, Any] | None, key: str) -> Any:
    if not isinstance(mapping, dict):
        return None
    target = key.lower()
    for k, v in mapping.items():
        if str(k).lower() == target:
            return v
    return None


def _extract_rotation(video_stream: dict[str, Any]) -> int | None:
    tags = video_stream.get("tags")
    rot = parse_int(_ci_get(tags, "rotate"))
    if rot is not None:
        return rot
    for side_data in video_stream.get("side_data_list", []) or []:
        if isinstance(side_data, dict) and "rotation" in side_data:
            rot = parse_int(side_data.get("rotation"))
            if rot is not None:
                return rot
    return None


def parse_ffprobe_payload(
    payload: dict[str, Any],
    *,
    tool_version: str | None,
    extracted_at: str,
) -> VideoMetadataRecord:
    """Normalize an FFprobe JSON payload into VideoMetadataRecord."""
    fmt = payload.get("format") if isinstance(payload.get("format"), dict) else {}
    streams = payload.get("streams") if isinstance(payload.get("streams"), list) else []

    video_stream = next(
        (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "video"),
        None,
    )
    audio_stream = next(
        (s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"),
        None,
    )

    if not fmt and not video_stream and not audio_stream:
        return VideoMetadataRecord(
            metadata_status="metadata_empty",
            retryable=False,
            tool_name="ffprobe",
            tool_version=tool_version,
            extracted_at=extracted_at,
            metadata_json=json.dumps(payload, ensure_ascii=False),
        )

    fmt_tags = fmt.get("tags") if isinstance(fmt.get("tags"), dict) else {}
    video_tags = (
        video_stream.get("tags")
        if video_stream is not None and isinstance(video_stream.get("tags"), dict)
        else {}
    )

    # Prefer Apple QuickTime creationdate (contains explicit local timezone offset)
    # over generic UTC creation_time when available (Master Plan §8.3 & Phase 2 iPhone mapping).
    apple_creation_raw = _ci_get(fmt_tags, "com.apple.quicktime.creationdate") or _ci_get(
        video_tags, "com.apple.quicktime.creationdate"
    )
    creation_raw = _ci_get(fmt_tags, "creation_time") or _ci_get(video_tags, "creation_time")

    if apple_creation_raw is not None:
        ts = normalize_timestamp(apple_creation_raw, source="apple_quicktime_creationdate")
    elif creation_raw is not None:
        ts = normalize_timestamp(creation_raw, source="ffprobe_creation_time")
    else:
        ts = NormalizedTimestamp()

    camera_make = parse_clean_str(
        _ci_get(fmt_tags, "com.apple.quicktime.make") or _ci_get(fmt_tags, "make")
    )
    camera_model = parse_clean_str(
        _ci_get(fmt_tags, "com.apple.quicktime.model") or _ci_get(fmt_tags, "model")
    )
    software = parse_clean_str(
        _ci_get(fmt_tags, "com.apple.quicktime.software") or _ci_get(fmt_tags, "encoder")
    )
    content_identifier = parse_clean_str(
        _ci_get(fmt_tags, "com.apple.quicktime.content.identifier")
        or _ci_get(video_tags, "com.apple.quicktime.content.identifier")
    )
    gps_raw = _ci_get(fmt_tags, "com.apple.quicktime.location.ISO6709") or _ci_get(
        fmt_tags, "location"
    )
    gps_lat, gps_lon = parse_iso6709_location(gps_raw)

    duration = parse_float(fmt.get("duration"))
    if duration is None and video_stream is not None:
        duration = parse_float(video_stream.get("duration"))

    bit_rate = parse_int(fmt.get("bit_rate"))
    if bit_rate is None and video_stream is not None:
        bit_rate = parse_int(video_stream.get("bit_rate"))

    video_codec = parse_clean_str(video_stream.get("codec_name")) if video_stream else None
    width = parse_int(video_stream.get("width")) if video_stream else None
    height = parse_int(video_stream.get("height")) if video_stream else None

    frame_rate = None
    if video_stream:
        for rate_key in ("avg_frame_rate", "r_frame_rate"):
            val = video_stream.get(rate_key)
            if val and str(val) != "0/0":
                frame_rate = parse_float(val)
                if frame_rate is not None:
                    break

    pixel_format = parse_clean_str(video_stream.get("pix_fmt")) if video_stream else None
    color_space = parse_clean_str(video_stream.get("color_space")) if video_stream else None
    color_transfer = parse_clean_str(video_stream.get("color_transfer")) if video_stream else None
    color_primaries = (
        parse_clean_str(video_stream.get("color_primaries")) if video_stream else None
    )
    rotation = _extract_rotation(video_stream) if video_stream else None

    audio_codec = parse_clean_str(audio_stream.get("codec_name")) if audio_stream else None
    audio_sample_rate = parse_int(audio_stream.get("sample_rate")) if audio_stream else None
    audio_channels = parse_int(audio_stream.get("channels")) if audio_stream else None

    return VideoMetadataRecord(
        metadata_status="ok",
        retryable=False,
        captured_at_raw=ts.raw,
        captured_at_local=ts.local,
        captured_at_utc=ts.utc,
        captured_at_source=ts.source,
        timezone_status=ts.timezone_status,
        duration_seconds=duration,
        video_codec=video_codec,
        audio_codec=audio_codec,
        audio_sample_rate=audio_sample_rate,
        audio_channels=audio_channels,
        width=width,
        height=height,
        frame_rate=frame_rate,
        bit_rate=bit_rate,
        pixel_format=pixel_format,
        color_space=color_space,
        color_transfer=color_transfer,
        color_primaries=color_primaries,
        rotation=rotation,
        camera_make=camera_make,
        camera_model=camera_model,
        software=software,
        gps_latitude=gps_lat,
        gps_longitude=gps_lon,
        content_identifier=content_identifier,
        tool_name="ffprobe",
        tool_version=tool_version,
        extracted_at=extracted_at,
        metadata_json=json.dumps(payload, ensure_ascii=False),
    )
