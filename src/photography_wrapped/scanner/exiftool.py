"""Read-only ExifTool wrapper for photo metadata extraction."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from photography_wrapped.db import utc_now_iso
from photography_wrapped.models import PhotoMetadataRecord
from photography_wrapped.scanner.normalize import parse_exiftool_payload

COMMON_EXIFTOOL_PATHS = (
    "/opt/homebrew/bin/exiftool",
    "/usr/local/bin/exiftool",
)


def find_exiftool(configured_path: str | None = None) -> str | None:
    """Locate exiftool executable via configured path, PATH, or common Homebrew dirs."""
    if configured_path:
        candidate = Path(configured_path).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        return None

    found = shutil.which("exiftool")
    if found:
        return found

    for fallback in COMMON_EXIFTOOL_PATHS:
        if os.path.isfile(fallback) and os.access(fallback, os.X_OK):
            return fallback
    return None


def get_exiftool_version(exiftool_path: str | None) -> str | None:
    """Query ExifTool version string."""
    if not exiftool_path:
        return None
    try:
        proc = subprocess.run(
            [exiftool_path, "-ver"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    version = proc.stdout.strip()
    return version or None


def extract_photo_metadata(
    file_path: Path,
    *,
    exiftool_path: str | None,
    timeout_seconds: int = 30,
    cached_version: str | None = None,
) -> PhotoMetadataRecord:
    """Run ExifTool in strictly read-only JSON mode against file_path."""
    extracted_at = utc_now_iso()

    if not exiftool_path:
        return PhotoMetadataRecord(
            metadata_status="tool_missing",
            retryable=True,
            tool_name="exiftool",
            extracted_at=extracted_at,
            error_message="exiftool executable not found; install via 'brew install exiftool'",
        )

    resolved = Path(file_path).resolve()
    if not os.access(resolved, os.R_OK):
        return PhotoMetadataRecord(
            metadata_status="permission_denied",
            retryable=True,
            tool_name="exiftool",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message="File is not readable",
        )

    cmd = [
        exiftool_path,
        "-json",
        "-n",
        "-s",
        "-a",
        "-charset",
        "filename=utf8",
        "--",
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
        return PhotoMetadataRecord(
            metadata_status="timeout",
            retryable=True,
            tool_name="exiftool",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=f"exiftool timed out after {timeout_seconds}s",
        )
    except PermissionError as exc:
        return PhotoMetadataRecord(
            metadata_status="permission_denied",
            retryable=True,
            tool_name="exiftool",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=str(exc),
        )
    except FileNotFoundError:
        return PhotoMetadataRecord(
            metadata_status="tool_missing",
            retryable=True,
            tool_name="exiftool",
            extracted_at=extracted_at,
            error_message="exiftool executable disappeared during scan",
        )
    except OSError as exc:
        return PhotoMetadataRecord(
            metadata_status="parse_error",
            retryable=True,
            tool_name="exiftool",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=str(exc),
        )

    stdout = proc.stdout.strip()
    stderr = proc.stderr.strip()

    if not stdout:
        lower_err = stderr.lower()
        if "permission" in lower_err:
            status, retryable = "permission_denied", True
        elif proc.returncode != 0:
            status, retryable = "corrupt_file", False
        else:
            status, retryable = "metadata_empty", False
        return PhotoMetadataRecord(
            metadata_status=status,
            retryable=retryable,
            tool_name="exiftool",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=stderr or f"exiftool exited with code {proc.returncode}",
        )

    try:
        parsed = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return PhotoMetadataRecord(
            metadata_status="parse_error",
            retryable=True,
            tool_name="exiftool",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message=f"Invalid JSON from exiftool: {exc}",
        )

    if not isinstance(parsed, list) or not parsed or not isinstance(parsed[0], dict):
        return PhotoMetadataRecord(
            metadata_status="parse_error",
            retryable=True,
            tool_name="exiftool",
            tool_version=cached_version,
            extracted_at=extracted_at,
            error_message="Unexpected JSON structure from exiftool",
        )

    payload = parsed[0]
    version = cached_version or (
        str(payload.get("ExifToolVersion")) if payload.get("ExifToolVersion") else None
    )
    return parse_exiftool_payload(payload, tool_version=version, extracted_at=extracted_at)
