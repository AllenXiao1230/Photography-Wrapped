"""Unit tests for timestamp/metadata normalization and conservative classification."""

from __future__ import annotations

from photography_wrapped.models import PhotoMetadataRecord
from photography_wrapped.scanner.classify import classify_asset
from photography_wrapped.scanner.file_types import detect_file_type_by_name
from photography_wrapped.scanner.normalize import (
    normalize_timestamp,
    parse_exiftool_payload,
    parse_ffprobe_payload,
)


def test_timestamp_normalization_respects_timezone_rules() -> None:
    # Explicit offset -> both local and UTC populated
    ts_offset = normalize_timestamp(
        "2026:05:10 14:30:00", "+08:00", source="exif_datetime_original"
    )
    assert ts_offset.local == "2026-05-10T14:30:00+08:00"
    assert ts_offset.utc == "2026-05-10T06:30:00Z"
    assert ts_offset.timezone_status == "explicit_offset"

    # UTC timestamp
    ts_utc = normalize_timestamp("2026-05-10T06:30:00Z", source="ffprobe_creation_time")
    assert ts_utc.utc == "2026-05-10T06:30:00Z"
    assert ts_utc.timezone_status == "utc"

    # Missing timezone -> NEVER guess UTC!
    ts_naive = normalize_timestamp("2026:05:10 14:30:00", None, source="exif_datetime_original")
    assert ts_naive.local == "2026-05-10T14:30:00"
    assert ts_naive.utc is None
    assert ts_naive.timezone_status == "unknown"

    # Invalid zero EXIF date
    ts_zero = normalize_timestamp("0000:00:00 00:00:00", None, source="exif_datetime_original")
    assert ts_zero.local is None
    assert ts_zero.utc is None
    assert ts_zero.timezone_status == "unknown"


def test_parse_exiftool_payload_fujifilm_xm5() -> None:
    payload = {
        "ExifToolVersion": 13.55,
        "Make": "FUJIFILM",
        "Model": "X-M5",
        "LensMake": "FUJIFILM",
        "LensModel": "XC15-45mmF3.5-5.6 OIS PZ",
        "DateTimeOriginal": "2026:08:15 17:45:12",
        "OffsetTimeOriginal": "+08:00",
        "FocalLength": 23.0,
        "FocalLengthIn35mmFormat": 35,
        "FNumber": 4.0,
        "ExposureTime": "1/500",
        "ISO": 800,
        "ExposureCompensation": -0.33,
        "Flash": 16,  # bit 0 == 0 -> did not fire
        "Orientation": 1,
        "ImageWidth": 6240,
        "ImageHeight": 4160,
        "GPSLatitude": 25.033964,
        "GPSLatitudeRef": "N",
        "GPSLongitude": 121.564468,
        "GPSLongitudeRef": "E",
        "SerialNumber": "XM5-SECRET-999",
    }
    rec = parse_exiftool_payload(payload, tool_version="13.55", extracted_at="2026-12-09T00:00:00Z")
    assert rec.metadata_status == "ok"
    assert rec.camera_make == "FUJIFILM"
    assert rec.camera_model == "X-M5"
    assert rec.lens_model == "XC15-45mmF3.5-5.6 OIS PZ"
    assert rec.captured_at_utc == "2026-08-15T09:45:12Z"
    assert rec.timezone_status == "explicit_offset"
    assert rec.shutter_seconds == 0.002
    assert rec.iso == 800
    assert rec.flash_fired is False
    assert rec.gps_latitude == 25.033964


def test_parse_exiftool_empty_and_error() -> None:
    empty = parse_exiftool_payload(
        {"SourceFile": "/tmp/a.jpg", "ImageWidth": 100, "ImageHeight": 100},
        tool_version="13.55",
        extracted_at="2026-12-09T00:00:00Z",
    )
    assert empty.metadata_status == "metadata_empty"
    assert empty.width == 100

    err = parse_exiftool_payload(
        {"SourceFile": "/tmp/bad.jpg", "Error": "File format error"},
        tool_version="13.55",
        extracted_at="2026-12-09T00:00:00Z",
    )
    assert err.metadata_status == "corrupt_file"
    assert err.retryable is False


def test_parse_ffprobe_payload() -> None:
    payload = {
        "format": {
            "format_name": "mov,mp4,m4a,3gp,3g2,mj2",
            "duration": "15.250000",
            "bit_rate": "45000000",
            "tags": {"creation_time": "2026-08-15T09:50:00.000000Z"},
        },
        "streams": [
            {
                "codec_type": "video",
                "codec_name": "hevc",
                "width": 3840,
                "height": 2160,
                "avg_frame_rate": "30000/1001",
                "pix_fmt": "yuv420p10le",
                "color_space": "bt2020nc",
                "color_transfer": "arib-std-b67",
                "color_primaries": "bt2020",
                "side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}],
            },
            {
                "codec_type": "audio",
                "codec_name": "aac",
                "sample_rate": "48000",
                "channels": 2,
            },
        ],
    }
    rec = parse_ffprobe_payload(payload, tool_version="ffprobe 7.1", extracted_at="2026-12-09T00:00:00Z")
    assert rec.metadata_status == "ok"
    assert rec.captured_at_utc == "2026-08-15T09:50:00Z"
    assert rec.timezone_status == "utc"
    assert rec.duration_seconds == 15.25
    assert rec.video_codec == "hevc"
    assert rec.audio_codec == "aac"
    assert rec.audio_sample_rate == 48000
    assert rec.audio_channels == 2
    assert round(rec.frame_rate or 0, 2) == 29.97
    assert rec.rotation == -90


def test_conservative_classification_policy() -> None:
    # Camera RAW -> camera_original / original
    raf = classify_asset(detect_file_type_by_name("DSCF0001.RAF"), source_type="camera_card")
    assert raf.asset_role == "camera_original"
    assert raf.edit_status == "original"

    # Plain JPEG -> NEVER directly classified as original or confirmed edited!
    jpg_plain = classify_asset(detect_file_type_by_name("DSCF0001.JPG"), source_type="camera_card")
    assert jpg_plain.asset_role == "jpeg_unclassified"
    assert jpg_plain.edit_status == "unknown"

    # JPEG with Lightroom software tag -> still jpeg_unclassified + possibly_edited candidate
    jpg_lr = classify_asset(
        detect_file_type_by_name("export.jpg"),
        source_type="local_folder",
        photo_metadata=PhotoMetadataRecord(
            metadata_status="ok", retryable=False, software="Adobe Photoshop Lightroom Classic 14.0"
        ),
    )
    assert jpg_lr.asset_role == "jpeg_unclassified"
    assert jpg_lr.edit_status == "possibly_edited"
    assert jpg_lr.classification_method == "metadata"

    # Apple HEIC -> phone_original
    heic_apple = classify_asset(
        detect_file_type_by_name("IMG_0010.HEIC"),
        source_type="staging",
        source_id="iphone-staging",
        photo_metadata=PhotoMetadataRecord(
            metadata_status="ok", retryable=False, camera_make="Apple"
        ),
    )
    assert heic_apple.asset_role == "phone_original"
    assert heic_apple.edit_status == "original"

    # Sidecar
    xmp = classify_asset(detect_file_type_by_name("DSCF0001.xmp"), source_type="local_folder")
    assert xmp.asset_role == "sidecar"
    assert xmp.edit_status == "unknown"

    # Unclear PNG
    png = classify_asset(detect_file_type_by_name("screenshot.png"), source_type="local_folder")
    assert png.asset_role == "unknown"
    assert png.edit_status == "unknown"
