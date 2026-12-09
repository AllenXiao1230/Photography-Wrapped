"""Metadata extraction coordinator dispatching to ExifTool and FFprobe."""

from __future__ import annotations

from pathlib import Path

from photography_wrapped.models import PhotoMetadataRecord, VideoMetadataRecord
from photography_wrapped.scanner.exiftool import (
    extract_photo_metadata,
    find_exiftool,
    get_exiftool_version,
)
from photography_wrapped.scanner.ffprobe import (
    extract_video_metadata,
    find_ffprobe,
    get_ffprobe_version,
)


class MetadataExtractor:
    """Caches tool resolution and versions across a scan run."""

    def __init__(
        self,
        *,
        exiftool_path: str | None = None,
        ffprobe_path: str | None = None,
        exiftool_timeout_seconds: int = 30,
        ffprobe_timeout_seconds: int = 60,
        disable_exiftool: bool = False,
        disable_ffprobe: bool = False,
    ) -> None:
        self.exiftool_path = None if disable_exiftool else find_exiftool(exiftool_path)
        self.ffprobe_path = None if disable_ffprobe else find_ffprobe(ffprobe_path)
        self.exiftool_timeout_seconds = exiftool_timeout_seconds
        self.ffprobe_timeout_seconds = ffprobe_timeout_seconds
        self.exiftool_version = get_exiftool_version(self.exiftool_path)
        self.ffprobe_version = get_ffprobe_version(self.ffprobe_path)

    def extract_photo(self, file_path: Path) -> PhotoMetadataRecord:
        return extract_photo_metadata(
            file_path,
            exiftool_path=self.exiftool_path,
            timeout_seconds=self.exiftool_timeout_seconds,
            cached_version=self.exiftool_version,
        )

    def extract_video(self, file_path: Path) -> VideoMetadataRecord:
        return extract_video_metadata(
            file_path,
            ffprobe_path=self.ffprobe_path,
            timeout_seconds=self.ffprobe_timeout_seconds,
            cached_version=self.ffprobe_version,
        )
