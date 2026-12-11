"""Read-only FFprobe wrapper for video metadata extraction."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from photography_wrapped.db import utc_now_iso
from photography_wrapped.models import VideoMetadataRecord
from photography_wrapped.scanner.normalize import parse_ffprobe_payload

COMMON_FFPROBE_PATHS = (
    "/opt/homebrew/bin/ffprobe",
    "/usr/local/bin/ffprobe",
)


def find_ffprobe(configured_path: str | None = None) -> str | None:
    """Locate ffprobe executable via configured path, PATH, or common Homebrew dirs."""
    if configured_path:
        candidate = Path(configured_path).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        return None

    found = shutil.which("ffprobe")
    if found:
        return found

    for fallback in COMMON_FFPROBE_PATHS:
        if os.path.isfile(fallback) and os.access(fallback, os.X_OK):
            return fallback
    return None


def get_ffprobe_version(ffprobe_path: str | None) -> str | None:
    """Query FFprobe first-line version banner."""
    if not ffprobe_path:
        return None
    try:
        proc = subprocess.run(
            [ffprobe_path, "-version"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    first_line = proc.stdout.splitlines()[0].strip() if proc.stdout else ""
    return first_line or None


def extract_video_metadata(
    file_path: Path,
    *,
    ffprobe_path: str | None,
    timeout_seconds: int = 60,
    cached_version: str | None = None,
) -> VideoMetadataRecord:
    """Run FFprobe in strictly read-only JSON mode against file_path."""
    extracted_at = utc_now_iso()

    if not ffprobe_path:
        return VideoMetadataRecord(
            metadata_status="tool_missing",
            retryable=True,
            tool_name="ffprobe",
            extracted_at=extracted_at,
            error_message="ffprobe executable not found; install via 'brew install ffmpeg'",
        )

    resolved = Path(file_path).resolve()
    if not os.access(resolved, os.R_OK):
        return VideoMetadataRecord(
            metadata_status="permission_denied",
            retryable=True,
            tool_name="ffprobe",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message="File is not readable",
        )

    cmd = [
        ffprobe_path,
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(resolved),
    ]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return VideoMetadataRecord(
            metadata_status="timeout",
            retryable=True,
            tool_name="ffprobe",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=f"ffprobe timed out after {timeout_seconds}s",
        )
    except PermissionError as exc:
        return VideoMetadataRecord(
            metadata_status="permission_denied",
            retryable=True,
            tool_name="ffprobe",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=str(exc),
        )
    except FileNotFoundError:
        return VideoMetadataRecord(
            metadata_status="tool_missing",
            retryable=True,
            tool_name="ffprobe",
            extracted_at=extracted_at,
            error_message="ffprobe executable disappeared during scan",
        )
    except OSError as exc:
        return VideoMetadataRecord(
            metadata_status="parse_error",
            retryable=True,
            tool_name="ffprobe",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=str(exc),
        )

    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()

    if proc.returncode != 0:
        lower_err = stderr.lower()
        if "permission denied" in lower_err:
            status, retryable = "permission_denied", True
        else:
            status, retryable = "corrupt_file", False
        return VideoMetadataRecord(
            metadata_status=status,
            retryable=retryable,
            tool_name="ffprobe",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=stderr or f"ffprobe exited with code {proc.returncode}",
        )

    if not stdout:
        return VideoMetadataRecord(
            metadata_status="metadata_empty",
            retryable=False,
            tool_name="ffprobe",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=stderr or None,
        )

    try:
        parsed = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return VideoMetadataRecord(
            metadata_status="parse_error",
            retryable=True,
            tool_name="ffprobe",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=f"Invalid JSON from ffprobe: {exc}",
        )

    if not isinstance(parsed, dict):
        return VideoMetadataRecord(
            metadata_status="parse_error",
            retryable=True,
            tool_name="ffprobe",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message="Unexpected JSON structure from ffprobe",
        )

    return parse_ffprobe_payload(parsed, tool_version=cached_version, extracted_at=extracted_at)
