"""Unit tests for Google Takeout JSON pairing, iPhone metadata mapping, and coarse GPS."""

from __future__ import annotations

import json
from pathlib import Path

from photography_wrapped.models import TakeoutMetadata
from photography_wrapped.scanner.classify import classify_asset
from photography_wrapped.scanner.file_types import detect_file_type_by_name
from photography_wrapped.scanner.normalize import (
    coarsen_gps,
    normalize_unix_timestamp,
    parse_exiftool_payload,
    parse_ffprobe_payload,
    parse_iso6709_location,
)
from photography_wrapped.scanner.takeout import (
    match_takeout_json_to_media,
    parse_takeout_json,
)


def test_parse_takeout_json_valid_zero_geo_and_non_takeout(tmp_path: Path) -> None:
    valid = tmp_path / "IMG_0001.JPG.json"
    valid.write_text(
        json.dumps(
            {
                "title": "IMG_0001.JPG",
                "description": "Taipei sunset",
                "photoTakenTime": {"timestamp": "1778394600"},
                "geoData": {"latitude": 0.0, "longitude": 0.0},
                "geoDataExif": {"latitude": 25.033964, "longitude": 121.564468},
            }
        ),
        encoding="utf-8",
    )
    meta = parse_takeout_json(valid)
    assert meta is not None
    assert meta.title == "IMG_0001.JPG"
    assert meta.description == "Taipei sunset"
    assert meta.captured_at_utc == "2026-05-10T06:30:00Z"
    assert meta.timezone_status == "utc"
    assert meta.gps_latitude == 25.033964
    assert meta.gps_longitude == 121.564468

    # Dummy (0.0, 0.0) GPS is ignored
    zero_geo = tmp_path / "zero.jpg.json"
    zero_geo.write_text(
        json.dumps(
            {
                "title": "zero.jpg",
                "photoTakenTime": {"timestamp": "1778394600"},
                "geoData": {"latitude": 0.0, "longitude": 0.0},
                "geoDataExif": {"latitude": 0.0, "longitude": 0.0},
            }
        ),
        encoding="utf-8",
    )
    meta_zero = parse_takeout_json(zero_geo)
    assert meta_zero is not None
    assert meta_zero.gps_latitude is None
    assert meta_zero.gps_longitude is None

    # Arbitrary non-Takeout JSON returns None
    non_takeout = tmp_path / "settings.json"
    non_takeout.write_text(json.dumps({"theme": "dark"}), encoding="utf-8")
    assert parse_takeout_json(non_takeout) is None


def test_match_takeout_json_variants_and_ambiguity_safety() -> None:
    media = [
        "IMG_0001.JPG",
        "IMG_0001(1).JPG",
        "IMG_0002.HEIC",
        "IMG_0003-edited.JPG",
        "very_long_taipei_trip_photograph_filename_2026_05_10_0001.jpg",
    ]

    # 1. Exact .json
    hit, conf, reason, amb = match_takeout_json_to_media(
        "IMG_0001.JPG.json", TakeoutMetadata(title="IMG_0001.JPG"), media
    )
    assert hit == "IMG_0001.JPG" and conf >= 0.95 and not amb and reason == "exact_filename_json"

    # 2. Supplemental metadata full & truncated
    hit, conf, reason, amb = match_takeout_json_to_media(
        "IMG_0002.HEIC.supplemental-metadata.json",
        TakeoutMetadata(title="IMG_0002.HEIC"),
        media,
    )
    assert hit == "IMG_0002.HEIC" and conf >= 0.95 and not amb

    hit, conf, reason, amb = match_takeout_json_to_media(
        "IMG_0002.HEIC.suppl.json",
        TakeoutMetadata(title="IMG_0002.HEIC"),
        media,
    )
    assert hit == "IMG_0002.HEIC" and conf >= 0.95 and not amb

    # 3. Numbered duplicate before .json / supplemental
    hit, conf, reason, amb = match_takeout_json_to_media(
        "IMG_0001.JPG(1).json",
        TakeoutMetadata(title="IMG_0001.JPG"),
        media,
    )
    assert hit == "IMG_0001(1).JPG" and conf >= 0.90 and not amb

    hit, conf, reason, amb = match_takeout_json_to_media(
        "IMG_0001.JPG.supplemental-metadata(1).json",
        TakeoutMetadata(title="IMG_0001.JPG"),
        media,
    )
    assert hit == "IMG_0001(1).JPG" and conf >= 0.90 and not amb

    # 4. Truncated filename resolved via title with prefix verification
    hit, conf, reason, amb = match_takeout_json_to_media(
        "very_long_taipei_trip_photograph_filename_2026.json",
        TakeoutMetadata(title="very_long_taipei_trip_photograph_filename_2026_05_10_0001.jpg"),
        media,
    )
    assert hit == "very_long_taipei_trip_photograph_filename_2026_05_10_0001.jpg"
    assert conf >= 0.85 and not amb

    # 5. Edited variant fallback when original is absent
    hit, conf, reason, amb = match_takeout_json_to_media(
        "IMG_0003.JPG.json",
        TakeoutMetadata(title="IMG_0003.JPG"),
        media,
    )
    assert hit == "IMG_0003-edited.JPG" and reason == "takeout_edited_variant" and not amb

    # 6. Ambiguity guard: unrelated json name pointing at title with different prefix -> ambiguous!
    hit, conf, reason, amb = match_takeout_json_to_media(
        "completely_different_name.json",
        TakeoutMetadata(title="IMG_0001.JPG"),
        media,
    )
    assert hit is None and amb is True


def test_iphone_quicktime_metadata_iso6709_content_id_and_coarse_gps() -> None:
    lat, lon = parse_iso6709_location("+25.0330+121.5654+012.345/")
    assert lat == 25.033 and lon == 121.5654
    assert parse_iso6709_location("+00.0000+000.0000/") == (None, None)

    c_lat, c_lon = coarsen_gps(25.033964, 121.564468, precision_deg=0.1)
    assert c_lat == 25.0 and c_lon == 121.6

    ts = normalize_unix_timestamp("1778394600")
    assert ts.utc == "2026-05-10T06:30:00Z" and ts.timezone_status == "utc"

    ffprobe_payload = {
        "format": {
            "duration": "2.85",
            "bit_rate": "18000000",
            "tags": {
                "creation_time": "2026-05-10T06:30:00.000000Z",
                "com.apple.quicktime.creationdate": "2026-05-10T14:30:00+0800",
                "com.apple.quicktime.make": "Apple",
                "com.apple.quicktime.model": "iPhone 16 Pro",
                "com.apple.quicktime.software": "18.4",
                "com.apple.quicktime.location.ISO6709": "+25.0330+121.5654+012.3/",
                "com.apple.quicktime.content.identifier": "LIVE-UUID-1234",
            },
        },
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "hevc",
                "width": 1920,
                "height": 1440,
                "avg_frame_rate": "30/1",
            }
        ],
    }
    vrec = parse_ffprobe_payload(
        ffprobe_payload, tool_version="ffprobe 9.1", extracted_at="2026-12-09T00:00:00Z"
    )
    assert vrec.captured_at_source == "apple_quicktime_creationdate"
    assert vrec.captured_at_local == "2026-05-10T14:30:00+08:00"
    assert vrec.captured_at_utc == "2026-05-10T06:30:00Z"
    assert vrec.timezone_status == "explicit_offset"
    assert vrec.camera_make == "Apple"
    assert vrec.camera_model == "iPhone 16 Pro"
    assert vrec.gps_latitude == 25.033
    assert vrec.gps_longitude == 121.5654
    assert vrec.content_identifier == "LIVE-UUID-1234"

    cls = classify_asset(
        detect_file_type_by_name("IMG_1234.MOV"),
        source_type="staging",
        source_id="iphone-staging",
        video_metadata=vrec,
    )
    assert cls.asset_role == "phone_original"
    assert cls.edit_status == "original"

    exif_payload = {
        "Make": "Apple",
        "Model": "iPhone 16 Pro",
        "DateTimeOriginal": "2026:05:10 14:30:00",
        "OffsetTimeOriginal": "+08:00",
        "ContentIdentifier": "LIVE-UUID-1234",
    }
    prec = parse_exiftool_payload(
        exif_payload, tool_version="13.55", extracted_at="2026-12-09T00:00:00Z"
    )
    assert prec.content_identifier == "LIVE-UUID-1234"
