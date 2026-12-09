"""Core data models for Photography Wrapped 2026."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


VALID_SOURCE_TYPES = frozenset({"camera_card", "local_folder", "external_drive", "staging"})

VALID_MEDIA_TYPES = frozenset({"photo", "video", "audio", "sidecar", "unknown"})

VALID_ASSET_ROLES = frozenset(
    {
        "camera_original",
        "edited_export",
        "phone_original",
        "downloaded_copy",
        "sidecar",
        "jpeg_unclassified",
        "unknown",
    }
)

VALID_EDIT_STATUSES = frozenset({"original", "edited", "possibly_edited", "unknown"})

VALID_METADATA_STATUSES = frozenset(
    {
        "ok",
        "metadata_empty",
        "tool_missing",
        "timeout",
        "corrupt_file",
        "permission_denied",
        "parse_error",
        "unsupported_format",
        "pending",
    }
)

VALID_RELATION_TYPES = frozenset(
    {
        "raw_to_jpeg",
        "original_to_export",
        "video_to_thumbnail",
        "sidecar_for",
        "live_photo_pair",
        "near_duplicate",
        "user_grouped",
    }
)

VALID_REVIEW_STATUSES = frozenset({"proposed", "confirmed", "rejected"})

RETRYABLE_METADATA_STATUSES = frozenset(
    {"tool_missing", "timeout", "permission_denied", "parse_error", "pending"}
)


@dataclass(frozen=True)
class SourceConfig:
    id: str
    name: str
    source_type: str
    configured_path: str
    resolved_path: Path
    enabled: bool = False
    read_only: bool = True
    include_hidden: bool = False
    follow_symlinks: bool = False


@dataclass(frozen=True)
class AppConfig:
    database_path: Path
    staging_path: Path
    output_path: Path
    backup_path: Path
    log_path: Path
    sources: tuple[SourceConfig, ...] = ()
    hash_chunk_bytes: int = 1024 * 1024
    exiftool_timeout_seconds: int = 30
    ffprobe_timeout_seconds: int = 60
    commit_batch_size: int = 100
    exiftool_path: str | None = None
    ffprobe_path: str | None = None
    backup_keep_last: int = 10
    backup_before_migration: bool = True
    include_gps_in_exports: bool = False
    include_serial_numbers_in_exports: bool = False
    reverse_geocoding_enabled: bool = False


@dataclass(frozen=True)
class SourceValidationResult:
    source_id: str
    name: str
    source_type: str
    enabled: bool
    available: bool
    readable: bool
    is_placeholder: bool
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.errors and (not self.enabled or (self.available and self.readable))


@dataclass(frozen=True)
class FileTypeInfo:
    media_type: str
    file_format: str
    extension: str
    is_raw: bool
    is_supported: bool
    signature_ok: bool = True
    signature_note: str | None = None


@dataclass(frozen=True)
class DiscoveredFile:
    relative_path: str
    absolute_path: Path
    file_name: str
    extension: str


@dataclass(frozen=True)
class NormalizedTimestamp:
    raw: str | None = None
    local: str | None = None
    utc: str | None = None
    source: str | None = None
    timezone_status: str = "unknown"


@dataclass(frozen=True)
class PhotoMetadataRecord:
    metadata_status: str
    retryable: bool
    captured_at_raw: str | None = None
    captured_at_local: str | None = None
    captured_at_utc: str | None = None
    captured_at_source: str | None = None
    timezone_status: str = "unknown"
    camera_make: str | None = None
    camera_model: str | None = None
    lens_make: str | None = None
    lens_model: str | None = None
    focal_length_mm: float | None = None
    focal_length_35mm_mm: float | None = None
    aperture: float | None = None
    shutter_seconds: float | None = None
    iso: int | None = None
    exposure_compensation: float | None = None
    flash_fired: bool | None = None
    orientation: int | None = None
    width: int | None = None
    height: int | None = None
    gps_latitude: float | None = None
    gps_longitude: float | None = None
    software: str | None = None
    tool_name: str | None = None
    tool_version: str | None = None
    extracted_at: str | None = None
    metadata_json: str | None = None
    content_identifier: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class VideoMetadataRecord:
    metadata_status: str
    retryable: bool
    captured_at_raw: str | None = None
    captured_at_local: str | None = None
    captured_at_utc: str | None = None
    captured_at_source: str | None = None
    timezone_status: str = "unknown"
    duration_seconds: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    audio_channels: int | None = None
    width: int | None = None
    height: int | None = None
    frame_rate: float | None = None
    bit_rate: int | None = None
    pixel_format: str | None = None
    color_space: str | None = None
    color_transfer: str | None = None
    color_primaries: str | None = None
    rotation: int | None = None
    camera_make: str | None = None
    camera_model: str | None = None
    software: str | None = None
    gps_latitude: float | None = None
    gps_longitude: float | None = None
    content_identifier: str | None = None
    tool_name: str | None = None
    tool_version: str | None = None
    extracted_at: str | None = None
    metadata_json: str | None = None
    error_message: str | None = None


@dataclass(frozen=True)
class ClassificationResult:
    asset_role: str
    edit_status: str
    classification_method: str
    classification_confidence: float | None
    classification_reason: str


@dataclass
class ScanRunSummary:
    source_id: str
    status: str
    scan_run_id: int | None = None
    dry_run: bool = False
    files_discovered: int = 0
    files_processed: int = 0
    files_skipped_unchanged: int = 0
    assets_created: int = 0
    locations_created: int = 0
    orphan_assets_cleaned: int = 0
    locations_marked_missing: int = 0
    metadata_extracted: int = 0
    metadata_errors: int = 0
    errors_count: int = 0
    estimated_bytes: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class ImportSummary:
    label: str
    source_root: str
    destination_root: str
    dry_run: bool
    files_scanned: int = 0
    files_copied: int = 0
    files_skipped_duplicate: int = 0
    collisions: int = 0
    errors: int = 0
    total_bytes_copied: int = 0
    manifest_path: str | None = None
    import_run_id: int | None = None
    collision_paths: list[str] = field(default_factory=list)
    error_messages: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TakeoutMetadata:
    title: str | None = None
    captured_at_raw: str | None = None
    captured_at_utc: str | None = None
    timezone_status: str = "unknown"
    gps_latitude: float | None = None
    gps_longitude: float | None = None
    description: str | None = None
    raw_json: str | None = None


@dataclass
class RelationBuildSummary:
    raw_to_jpeg_upserted: int = 0
    xmp_sidecars_upserted: int = 0
    takeout_sidecars_upserted: int = 0
    takeout_metadata_applied: int = 0
    takeout_ambiguous_skipped: int = 0
    live_photo_pairs_upserted: int = 0
    original_to_export_upserted: int = 0
    preserved_reviewed_relations: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class UserOverrideRecord:
    asset_id: int
    asset_role: str | None = None
    edit_status: str | None = None
    captured_at_local: str | None = None
    captured_at_utc: str | None = None
    timezone_status: str | None = None
    hide_gps: bool = False
    reason: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


@dataclass(frozen=True)
class MigrationRecord:
    version: int
    name: str
    checksum: str
    path: Path


@dataclass(frozen=True)
class DoctorCheck:
    name: str
    status: str  # ok, warning, error
    detail: str
    extra: dict[str, Any] = field(default_factory=dict)
