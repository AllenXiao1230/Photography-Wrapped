-- Migration 0001: Initial Photography Wrapped 2026 Core Schema
-- Requires: PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    checksum TEXT NOT NULL,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    source_type TEXT NOT NULL CHECK (
        source_type IN ('camera_card', 'local_folder', 'external_drive', 'staging')
    ),
    configured_path TEXT NOT NULL,
    volume_uuid TEXT,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
    read_only INTEGER NOT NULL DEFAULT 1 CHECK (read_only IN (0, 1)),
    include_hidden INTEGER NOT NULL DEFAULT 0 CHECK (include_hidden IN (0, 1)),
    follow_symlinks INTEGER NOT NULL DEFAULT 0 CHECK (follow_symlinks IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL CHECK (
        status IN (
            'running',
            'completed',
            'completed_with_errors',
            'failed',
            'source_unavailable',
            'interrupted'
        )
    ),
    files_discovered INTEGER NOT NULL DEFAULT 0 CHECK (files_discovered >= 0),
    files_processed INTEGER NOT NULL DEFAULT 0 CHECK (files_processed >= 0),
    assets_created INTEGER NOT NULL DEFAULT 0 CHECK (assets_created >= 0),
    locations_created INTEGER NOT NULL DEFAULT 0 CHECK (locations_created >= 0),
    errors_count INTEGER NOT NULL DEFAULT 0 CHECK (errors_count >= 0),
    scanner_version TEXT NOT NULL,
    config_snapshot_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_scan_runs_source_started
    ON scan_runs (source_id, started_at DESC);

CREATE INDEX IF NOT EXISTS idx_scan_runs_status
    ON scan_runs (status);

CREATE TABLE IF NOT EXISTS media_assets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT NOT NULL UNIQUE,
    media_type TEXT NOT NULL CHECK (
        media_type IN ('photo', 'video', 'audio', 'sidecar', 'unknown')
    ),
    file_format TEXT NOT NULL,
    file_size INTEGER NOT NULL CHECK (file_size >= 0),
    width INTEGER,
    height INTEGER,
    duration_seconds REAL,
    asset_role TEXT NOT NULL DEFAULT 'unknown' CHECK (
        asset_role IN (
            'camera_original',
            'edited_export',
            'phone_original',
            'downloaded_copy',
            'sidecar',
            'jpeg_unclassified',
            'unknown'
        )
    ),
    edit_status TEXT NOT NULL DEFAULT 'unknown' CHECK (
        edit_status IN ('original', 'edited', 'possibly_edited', 'unknown')
    ),
    classification_method TEXT NOT NULL DEFAULT 'rule' CHECK (
        classification_method IN ('rule', 'metadata', 'user', 'ai_suggestion')
    ),
    classification_confidence REAL CHECK (
        classification_confidence IS NULL
        OR (classification_confidence >= 0.0 AND classification_confidence <= 1.0)
    ),
    classification_reason TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_media_assets_media_type
    ON media_assets (media_type);

CREATE INDEX IF NOT EXISTS idx_media_assets_file_format
    ON media_assets (file_format);

CREATE INDEX IF NOT EXISTS idx_media_assets_role_edit
    ON media_assets (asset_role, edit_status);

CREATE TABLE IF NOT EXISTS file_locations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id INTEGER NOT NULL REFERENCES media_assets(id) ON DELETE RESTRICT,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    relative_path TEXT NOT NULL,
    absolute_path_snapshot TEXT NOT NULL,
    file_name TEXT NOT NULL,
    extension TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL CHECK (size_bytes >= 0),
    is_available INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1)),
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    UNIQUE (source_id, relative_path)
);

CREATE INDEX IF NOT EXISTS idx_file_locations_asset_id
    ON file_locations (asset_id);

CREATE INDEX IF NOT EXISTS idx_file_locations_source_avail
    ON file_locations (source_id, is_available);

CREATE TABLE IF NOT EXISTS photo_metadata (
    asset_id INTEGER PRIMARY KEY REFERENCES media_assets(id) ON DELETE CASCADE,
    captured_at_raw TEXT,
    captured_at_local TEXT,
    captured_at_utc TEXT,
    captured_at_source TEXT,
    timezone_status TEXT NOT NULL DEFAULT 'unknown' CHECK (
        timezone_status IN ('explicit_offset', 'utc', 'unknown')
    ),
    camera_make TEXT,
    camera_model TEXT,
    lens_make TEXT,
    lens_model TEXT,
    focal_length_mm REAL,
    focal_length_35mm_mm REAL,
    aperture REAL,
    shutter_seconds REAL,
    iso INTEGER,
    exposure_compensation REAL,
    flash_fired INTEGER CHECK (flash_fired IS NULL OR flash_fired IN (0, 1)),
    orientation INTEGER,
    gps_latitude REAL,
    gps_longitude REAL,
    software TEXT,
    tool_name TEXT,
    tool_version TEXT,
    extracted_at TEXT,
    metadata_status TEXT NOT NULL CHECK (
        metadata_status IN (
            'ok',
            'metadata_empty',
            'tool_missing',
            'timeout',
            'corrupt_file',
            'permission_denied',
            'parse_error',
            'unsupported_format',
            'pending'
        )
    ),
    retryable INTEGER NOT NULL DEFAULT 0 CHECK (retryable IN (0, 1)),
    metadata_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_photo_metadata_status
    ON photo_metadata (metadata_status, retryable);

CREATE INDEX IF NOT EXISTS idx_photo_metadata_captured_local
    ON photo_metadata (captured_at_local);

CREATE INDEX IF NOT EXISTS idx_photo_metadata_camera
    ON photo_metadata (camera_make, camera_model);

CREATE TABLE IF NOT EXISTS video_metadata (
    asset_id INTEGER PRIMARY KEY REFERENCES media_assets(id) ON DELETE CASCADE,
    captured_at_raw TEXT,
    captured_at_local TEXT,
    captured_at_utc TEXT,
    captured_at_source TEXT,
    timezone_status TEXT NOT NULL DEFAULT 'unknown' CHECK (
        timezone_status IN ('explicit_offset', 'utc', 'unknown')
    ),
    duration_seconds REAL,
    video_codec TEXT,
    audio_codec TEXT,
    audio_sample_rate INTEGER,
    audio_channels INTEGER,
    width INTEGER,
    height INTEGER,
    frame_rate REAL,
    bit_rate INTEGER,
    pixel_format TEXT,
    color_space TEXT,
    color_transfer TEXT,
    color_primaries TEXT,
    rotation INTEGER,
    tool_name TEXT,
    tool_version TEXT,
    extracted_at TEXT,
    metadata_status TEXT NOT NULL CHECK (
        metadata_status IN (
            'ok',
            'metadata_empty',
            'tool_missing',
            'timeout',
            'corrupt_file',
            'permission_denied',
            'parse_error',
            'unsupported_format',
            'pending'
        )
    ),
    retryable INTEGER NOT NULL DEFAULT 0 CHECK (retryable IN (0, 1)),
    metadata_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_video_metadata_status
    ON video_metadata (metadata_status, retryable);

CREATE INDEX IF NOT EXISTS idx_video_metadata_captured_utc
    ON video_metadata (captured_at_utc);

CREATE TABLE IF NOT EXISTS scan_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_run_id INTEGER NOT NULL REFERENCES scan_runs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    path TEXT NOT NULL,
    stage TEXT NOT NULL CHECK (
        stage IN (
            'source_validation',
            'discovery',
            'stat',
            'file_type',
            'hashing',
            'db_upsert',
            'metadata',
            'classification',
            'reconcile'
        )
    ),
    error_type TEXT NOT NULL CHECK (
        error_type IN (
            'tool_missing',
            'unsupported_format',
            'corrupt_file',
            'permission_denied',
            'timeout',
            'metadata_empty',
            'parse_error',
            'source_unavailable',
            'signature_mismatch',
            'io_error',
            'unexpected_error'
        )
    ),
    message TEXT NOT NULL,
    created_at TEXT NOT NULL,
    retryable INTEGER NOT NULL DEFAULT 0 CHECK (retryable IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_scan_errors_run
    ON scan_errors (scan_run_id);

CREATE INDEX IF NOT EXISTS idx_scan_errors_source_type
    ON scan_errors (source_id, error_type, retryable);
