"""Unit tests for ExifTool/FFprobe error handling, config validation, and log redaction."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from photography_wrapped.config import ConfigError, load_config, validate_source
from photography_wrapped.logging_config import sanitize_path_for_log
from photography_wrapped.scanner.exiftool import extract_photo_metadata
from photography_wrapped.scanner.ffprobe import extract_video_metadata
from tests.conftest import make_jpeg_bytes, make_mov_bytes, make_source_config


def test_exiftool_wrapper_handles_missing_timeout_corrupt_and_bad_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    photo = tmp_path / "sample.jpg"
    photo.write_bytes(make_jpeg_bytes())

    # tool_missing
    missing = extract_photo_metadata(photo, exiftool_path=None)
    assert missing.metadata_status == "tool_missing"
    assert missing.retryable is True

    # timeout
    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=1)

    monkeypatch.setattr(subprocess, "run", raise_timeout)
    timed_out = extract_photo_metadata(photo, exiftool_path="/fake/exiftool", timeout_seconds=1)
    assert timed_out.metadata_status == "timeout"
    assert timed_out.retryable is True

    # corrupt_file (non-zero exit with empty stdout)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr="Error: File format error"),
    )
    corrupt = extract_photo_metadata(photo, exiftool_path="/fake/exiftool")
    assert corrupt.metadata_status == "corrupt_file"
    assert corrupt.retryable is False

    # parse_error (malformed JSON)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout="{not-json", stderr=""),
    )
    bad_json = extract_photo_metadata(photo, exiftool_path="/fake/exiftool")
    assert bad_json.metadata_status == "parse_error"
    assert bad_json.retryable is True


def test_ffprobe_wrapper_handles_missing_timeout_corrupt_and_valid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = tmp_path / "clip.mov"
    video.write_bytes(make_mov_bytes())

    # tool_missing
    missing = extract_video_metadata(video, ffprobe_path=None)
    assert missing.metadata_status == "tool_missing"
    assert missing.retryable is True

    # timeout
    def raise_timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=1)

    monkeypatch.setattr(subprocess, "run", raise_timeout)
    timed_out = extract_video_metadata(video, ffprobe_path="/fake/ffprobe", timeout_seconds=1)
    assert timed_out.metadata_status == "timeout"
    assert timed_out.retryable is True

    # corrupt_file
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr="Invalid data found"),
    )
    corrupt = extract_video_metadata(video, ffprobe_path="/fake/ffprobe")
    assert corrupt.metadata_status == "corrupt_file"
    assert corrupt.retryable is False

    # valid JSON
    payload = {
        "format": {"duration": "8.5", "bit_rate": "12000000", "tags": {"creation_time": "2026-06-01T12:00:00Z"}},
        "streams": [
            {"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080, "avg_frame_rate": "24/1"},
            {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "channels": 2},
        ],
    }
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr=""),
    )
    ok = extract_video_metadata(video, ffprobe_path="/fake/ffprobe", cached_version="ffprobe 7.1")
    assert ok.metadata_status == "ok"
    assert ok.duration_seconds == 8.5
    assert ok.video_codec == "h264"
    assert ok.frame_rate == 24.0


def test_config_validation_duplicates_invalid_type_and_placeholder(tmp_path: Path) -> None:
    dup_cfg = tmp_path / "dup.json"
    dup_cfg.write_text(
        json.dumps(
            {
                "sources": [
                    {"id": "s1", "name": "A", "type": "local_folder", "path": str(tmp_path)},
                    {"id": "s1", "name": "B", "type": "local_folder", "path": str(tmp_path)},
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="Duplicate source id"):
        load_config(dup_cfg)

    bad_type = tmp_path / "bad_type.json"
    bad_type.write_text(
        json.dumps(
            {"sources": [{"id": "s1", "name": "A", "type": "cloud_sync", "path": str(tmp_path)}]}
        ),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="invalid type"):
        load_config(bad_type)

    # Placeholder enabled -> error; placeholder disabled -> warning only
    ph_disabled = make_source_config(
        "xm5-sd",
        Path("/Volumes/REPLACE_WITH_REAL_VOLUME/DCIM"),
        source_type="camera_card",
        enabled=False,
    )
    res_dis = validate_source(ph_disabled)
    assert res_dis.is_placeholder is True
    assert res_dis.ok is True
    assert res_dis.warnings

    ph_enabled = make_source_config(
        "xm5-sd",
        Path("/Volumes/REPLACE_WITH_REAL_VOLUME/DCIM"),
        source_type="camera_card",
        enabled=True,
    )
    res_en = validate_source(ph_enabled)
    assert res_en.is_placeholder is True
    assert res_en.ok is False
    assert res_en.errors


def test_sanitize_path_for_log_redacts_private_parents() -> None:
    private_path = Path.home() / "Pictures" / "PrivateTrip" / "DSCF0001.RAF"
    redacted = sanitize_path_for_log(private_path, verbose=False)
    assert str(Path.home()) not in redacted
    assert "DSCF0001.RAF" in redacted

    full = sanitize_path_for_log(private_path, verbose=True)
    assert full == str(private_path)


def test_shipped_example_configs_and_gitignore_are_safe() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    cfg = load_config(
        repo_root / "config" / "sources.example.json",
        app_toml_path=repo_root / "config" / "app.example.toml",
        base_dir=repo_root,
    )
    assert len(cfg.sources) == 5
    # Every shipped example source MUST remain disabled, read_only, and follow_symlinks=False
    for src in cfg.sources:
        assert src.enabled is False
        assert src.read_only is True
        assert src.follow_symlinks is False

    # Privacy defaults MUST remain closed
    assert cfg.include_gps_in_exports is False
    assert cfg.include_serial_numbers_in_exports is False
    assert cfg.reverse_geocoding_enabled is False

    gitignore = (repo_root / ".gitignore").read_text(encoding="utf-8")
    for required_pattern in ("config/sources.json", "config/app.toml", "*.db", "outputs/*"):
        assert required_pattern in gitignore

