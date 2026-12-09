"""Unit tests for file type detection, signature verification, and streaming SHA-256."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from photography_wrapped.scanner.file_types import (
    detect_file_type_by_name,
    verify_file_signature,
)
from photography_wrapped.scanner.hashing import sha256_file
from tests.conftest import (
    MINIMAL_PNG,
    make_jpeg_bytes,
    make_mov_bytes,
    make_mp4_bytes,
    make_raf_bytes,
    make_takeout_json_bytes,
    make_xmp_bytes,
)


@pytest.mark.parametrize(
    ("filename", "media_type", "file_format", "is_raw", "is_supported"),
    [
        ("DSCF0001.RAF", "photo", "raf", True, True),
        ("photo.DNG", "photo", "dng", True, True),
        ("shot.JPEG", "photo", "jpg", False, True),
        ("shot.jpg", "photo", "jpg", False, True),
        ("scan.TIF", "photo", "tiff", False, True),
        ("iphone.HEIC", "photo", "heic", False, True),
        ("clip.MOV", "video", "mov", False, True),
        ("clip.mp4", "video", "mp4", False, True),
        ("voice.m4a", "audio", "m4a", False, True),
        ("edit.xmp", "sidecar", "xmp", False, True),
        ("photo.jpg.json", "sidecar", "json", False, True),
        ("notes.txt", "unknown", "txt", False, False),
        ("README", "unknown", "unknown", False, False),
    ],
)
def test_detect_file_type_by_name(
    filename: str,
    media_type: str,
    file_format: str,
    is_raw: bool,
    is_supported: bool,
) -> None:
    info = detect_file_type_by_name(filename)
    assert info.media_type == media_type
    assert info.file_format == file_format
    assert info.is_raw is is_raw
    assert info.is_supported is is_supported


def test_signature_verification_valid_and_mismatched(tmp_path: Path) -> None:
    valid_cases = [
        ("valid.jpg", make_jpeg_bytes()),
        ("valid.png", MINIMAL_PNG),
        ("valid.raf", make_raf_bytes()),
        ("valid.mov", make_mov_bytes()),
        ("valid.mp4", make_mp4_bytes()),
        ("valid.xmp", make_xmp_bytes()),
        ("valid.json", make_takeout_json_bytes()),
    ]
    for name, content in valid_cases:
        p = tmp_path / name
        p.write_bytes(content)
        ft = verify_file_signature(p, detect_file_type_by_name(name))
        assert ft.signature_ok is True, f"Expected valid signature for {name}"

    # Mismatched: PNG bytes inside .jpg
    mismatch = tmp_path / "disguised.jpg"
    mismatch.write_bytes(MINIMAL_PNG)
    ft_mismatch = verify_file_signature(mismatch, detect_file_type_by_name(mismatch.name))
    assert ft_mismatch.signature_ok is False
    assert ft_mismatch.signature_note == "expected_jpeg_soi"

    # Empty file
    empty = tmp_path / "empty.raf"
    empty.write_bytes(b"")
    ft_empty = verify_file_signature(empty, detect_file_type_by_name(empty.name))
    assert ft_empty.signature_ok is False
    assert ft_empty.signature_note == "empty_file"


def test_sha256_streaming_exact_across_tiny_chunks(tmp_path: Path) -> None:
    payload = (b"PhotographyWrapped2026!" * 1024) + bytes(range(256))
    p = tmp_path / "stream_test.bin"
    p.write_bytes(payload)

    expected = hashlib.sha256(payload).hexdigest()
    assert sha256_file(p, chunk_size=17) == expected
    assert sha256_file(p, chunk_size=4096) == expected
