"""Shared synthetic test fixtures and filesystem immutability helpers.

Tests NEVER depend on real user photos or personal directories.
"""

from __future__ import annotations

import hashlib
import os
import struct
from pathlib import Path
from typing import Any

import pytest

from photography_wrapped.models import (
    PhotoMetadataRecord,
    SourceConfig,
    VideoMetadataRecord,
)
from photography_wrapped.scanner.metadata import MetadataExtractor

# Minimal valid 1x1 baseline JPEG (SOI + APP0 JFIF + DQT + SOF0 + DHT + SOS + EOI)
MINIMAL_JPEG_BASE = bytes.fromhex(
    "ffd8ffe000104a46494600010101004800480000"
    "ffdb004300030202030202030303030403030405"
    "0805050404050a070706080c0a0c0c0b0a0b0b0d"
    "0e12100d0e110e0b0b1016101113141515150c0f"
    "171816141812141514ffc0000b08000100010101"
    "1100ffc400140001000000000000000000000000"
    "00000009ffc40014100100000000000000000000"
    "000000000000ffda0008010100003f00d2cf20ffd9"
)

# Minimal valid 1x1 PNG
MINIMAL_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001"
    "000000010802000000907753de0000000c494441"
    "5408d763f8ffff3f0005fe02fea7d64600000000"
    "49454e44ae426082"
)


def make_jpeg_bytes(comment: bytes = b"synthetic") -> bytes:
    """Create a valid minimal JPEG with a unique COM segment so hashes differ cleanly."""
    com_payload = comment
    com_len = len(com_payload) + 2
    com_segment = b"\xff\xfe" + struct.pack(">H", com_len) + com_payload
    # Insert COM right after SOI (ffd8)
    return MINIMAL_JPEG_BASE[:2] + com_segment + MINIMAL_JPEG_BASE[2:]


def make_jpeg_with_exif(
    *,
    make: str = "FUJIFILM",
    model: str = "X-M5",
    software: str = "",
    datetime_original: str = "2026:05:10 14:30:00",
) -> bytes:
    """Build a valid minimal JPEG containing a standard TIFF/EXIF APP1 block.

    Readable directly by real ExifTool without needing any external photo files.
    """
    entries: list[tuple[int, int, bytes]] = []

    def add_ascii(tag: int, text: str) -> None:
        raw = text.encode("ascii") + b"\x00"
        entries.append((tag, 2, raw))

    add_ascii(0x010F, make)
    add_ascii(0x0110, model)
    if software:
        add_ascii(0x0131, software)
    add_ascii(0x0132, datetime_original)  # ModifyDate in IFD0

    # Also build a minimal ExifIFD with DateTimeOriginal (0x9003) and OffsetTimeOriginal (0x9011)
    exif_entries: list[tuple[int, int, bytes]] = [
        (0x9003, 2, datetime_original.encode("ascii") + b"\x00"),
        (0x9011, 2, b"+08:00\x00"),
        (0x8827, 3, struct.pack("<H", 400)),  # ISO = 400 (SHORT)
    ]

    # Reserve ExifIFD pointer tag (0x8769, LONG) in IFD0
    ifd0_count = len(entries) + 1
    tiff_header_len = 8
    ifd0_len = 2 + ifd0_count * 12 + 4
    data_offset = tiff_header_len + ifd0_len

    ifd0_records = bytearray()
    ifd0_data = bytearray()

    for tag, typ, raw in sorted(entries, key=lambda x: x[0]):
        count = len(raw) if typ == 2 else 1
        if len(raw) <= 4:
            val_bytes = raw.ljust(4, b"\x00")
        else:
            val_bytes = struct.pack("<I", data_offset + len(ifd0_data))
            ifd0_data.extend(raw)
            if len(ifd0_data) % 2 == 1:
                ifd0_data.append(0)
        ifd0_records.extend(struct.pack("<HHI", tag, typ, count) + val_bytes)

    exif_ifd_offset = data_offset + len(ifd0_data)
    ifd0_records.extend(struct.pack("<HHII", 0x8769, 4, 1, exif_ifd_offset))
    ifd0_block = struct.pack("<H", ifd0_count) + bytes(ifd0_records) + struct.pack("<I", 0)

    exif_ifd_len = 2 + len(exif_entries) * 12 + 4
    exif_data_offset = exif_ifd_offset + exif_ifd_len
    exif_records = bytearray()
    exif_data = bytearray()
    for tag, typ, raw in sorted(exif_entries, key=lambda x: x[0]):
        count = len(raw) if typ == 2 else 1
        if len(raw) <= 4:
            val_bytes = raw.ljust(4, b"\x00")
        else:
            val_bytes = struct.pack("<I", exif_data_offset + len(exif_data))
            exif_data.extend(raw)
            if len(exif_data) % 2 == 1:
                exif_data.append(0)
        exif_records.extend(struct.pack("<HHI", tag, typ, count) + val_bytes)

    exif_ifd_block = (
        struct.pack("<H", len(exif_entries)) + bytes(exif_records) + struct.pack("<I", 0)
    )

    tiff = (
        b"II"
        + struct.pack("<HI", 42, 8)
        + ifd0_block
        + bytes(ifd0_data)
        + exif_ifd_block
        + bytes(exif_data)
    )
    app1_payload = b"Exif\x00\x00" + tiff
    app1_segment = b"\xff\xe1" + struct.pack(">H", len(app1_payload) + 2) + app1_payload
    return MINIMAL_JPEG_BASE[:2] + app1_segment + MINIMAL_JPEG_BASE[2:]


def make_raf_bytes(tag: bytes = b"0001") -> bytes:
    """Synthetic file with authentic Fujifilm RAF magic signature."""
    return b"FUJIFILMCCD-RAW 0201" + b"\x00" * 64 + tag


def make_mov_bytes(tag: bytes = b"clip1") -> bytes:
    """Synthetic file with QuickTime ISOBMFF ftyp header."""
    return b"\x00\x00\x00\x14ftypqt  \x00\x00\x02\x00qt  " + tag


def make_mp4_bytes(tag: bytes = b"clip2") -> bytes:
    """Synthetic file with MP4 ISOBMFF ftyp header."""
    return b"\x00\x00\x00\x14ftypisom\x00\x00\x02\x00isom" + tag


def make_xmp_bytes(rating: int = 5) -> bytes:
    return (
        f'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        f'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF><rdf:Description xmp:Rating="{rating}"/>'
        f"</rdf:RDF></x:xmpmeta><?xpacket end=\"w\"?>"
    ).encode("utf-8")


def make_takeout_json_bytes(title: str = "IMG_0001.JPG", timestamp: str = "1778394600") -> bytes:
    return (
        f'{{"title": "{title}", "photoTakenTime": {{"timestamp": "{timestamp}", '
        f'"formatted": "May 10, 2026, 6:30:00 AM UTC"}}}}\n'
    ).encode("utf-8")


def snapshot_directory(root: Path) -> dict[str, dict[str, Any]]:
    """Capture exact non-symlink-following snapshot of a directory tree for safety verification."""
    snap: dict[str, dict[str, Any]] = {}
    root_resolved = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root_resolved, followlinks=False):
        dirnames.sort()
        filenames.sort()
        base = Path(dirpath)
        for name in dirnames:
            p = base / name
            rel = p.relative_to(root_resolved).as_posix()
            st = os.lstat(p)
            snap[f"dir:{rel}"] = {
                "is_symlink": p.is_symlink(),
                "mode": st.st_mode,
            }
        for name in filenames:
            p = base / name
            rel = p.relative_to(root_resolved).as_posix()
            st = os.lstat(p)
            entry: dict[str, Any] = {
                "is_symlink": p.is_symlink(),
                "size": st.st_size,
                "mtime_ns": st.st_mtime_ns,
                "mode": st.st_mode,
            }
            if not p.is_symlink() and os.access(p, os.R_OK):
                entry["sha256"] = hashlib.sha256(p.read_bytes()).hexdigest()
            snap[f"file:{rel}"] = entry
    return snap


def make_source_config(
    source_id: str,
    path: Path,
    *,
    name: str | None = None,
    source_type: str = "local_folder",
    enabled: bool = True,
    include_hidden: bool = False,
) -> SourceConfig:
    return SourceConfig(
        id=source_id,
        name=name or source_id,
        source_type=source_type,
        configured_path=str(path),
        resolved_path=path,
        enabled=enabled,
        read_only=True,
        include_hidden=include_hidden,
        follow_symlinks=False,
    )


class FakeMetadataExtractor(MetadataExtractor):
    """Deterministic metadata extractor for unit/integration tests."""

    def __init__(
        self,
        *,
        photo_records: dict[str, PhotoMetadataRecord] | None = None,
        video_records: dict[str, VideoMetadataRecord] | None = None,
        exiftool_available: bool = True,
        ffprobe_available: bool = True,
    ) -> None:
        self.exiftool_path = "/fake/exiftool" if exiftool_available else None
        self.ffprobe_path = "/fake/ffprobe" if ffprobe_available else None
        self.exiftool_version = "13.55-fake" if exiftool_available else None
        self.ffprobe_version = "ffprobe-fake" if ffprobe_available else None
        self.exiftool_timeout_seconds = 30
        self.ffprobe_timeout_seconds = 60
        self._photo_records = photo_records or {}
        self._video_records = video_records or {}

    def extract_photo(self, file_path: Path) -> PhotoMetadataRecord:
        if not self.exiftool_path:
            return PhotoMetadataRecord(
                metadata_status="tool_missing",
                retryable=True,
                tool_name="exiftool",
                error_message="fake exiftool missing",
            )
        if file_path.name in self._photo_records:
            return self._photo_records[file_path.name]
        return PhotoMetadataRecord(
            metadata_status="ok",
            retryable=False,
            captured_at_raw="2026:05:10 14:30:00",
            captured_at_local="2026-05-10T14:30:00+08:00",
            captured_at_utc="2026-05-10T06:30:00Z",
            captured_at_source="exif_datetime_original",
            timezone_status="explicit_offset",
            camera_make="FUJIFILM",
            camera_model="X-M5",
            lens_model="XF23mmF2 R WR",
            focal_length_mm=23.0,
            aperture=2.0,
            shutter_seconds=0.004,
            iso=400,
            width=6240,
            height=4160,
            gps_latitude=25.0330,
            gps_longitude=121.5654,
            tool_name="exiftool",
            tool_version=self.exiftool_version,
            extracted_at="2026-12-09T00:00:00Z",
            metadata_json='{"Make":"FUJIFILM","Model":"X-M5","SerialNumber":"SECRET12345"}',
        )

    def extract_video(self, file_path: Path) -> VideoMetadataRecord:
        if not self.ffprobe_path:
            return VideoMetadataRecord(
                metadata_status="tool_missing",
                retryable=True,
                tool_name="ffprobe",
                error_message="fake ffprobe missing",
            )
        if file_path.name in self._video_records:
            return self._video_records[file_path.name]
        return VideoMetadataRecord(
            metadata_status="ok",
            retryable=False,
            captured_at_raw="2026-05-10T06:35:00Z",
            captured_at_local="2026-05-10T06:35:00+00:00",
            captured_at_utc="2026-05-10T06:35:00Z",
            captured_at_source="ffprobe_creation_time",
            timezone_status="utc",
            duration_seconds=12.5,
            video_codec="hevc",
            audio_codec="aac",
            audio_sample_rate=48000,
            audio_channels=2,
            width=3840,
            height=2160,
            frame_rate=29.97,
            bit_rate=50000000,
            pixel_format="yuv420p10le",
            color_space="bt709",
            tool_name="ffprobe",
            tool_version=self.ffprobe_version,
            extracted_at="2026-12-09T00:00:00Z",
            metadata_json='{"format":{"duration":"12.5"}}',
        )


@pytest.fixture
def temp_db_path(tmp_path: Path) -> Path:
    return tmp_path / "db" / "photography.db"
