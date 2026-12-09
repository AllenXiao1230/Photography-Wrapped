-- Migration 0002: Phase 2 & Phase 3 tables and additive iPhone/video metadata columns
-- Safe additive migration: never drops or alters existing columns or tables.

-- Additive Apple / iPhone & video location/device metadata columns
ALTER TABLE photo_metadata ADD COLUMN content_identifier TEXT;

ALTER TABLE video_metadata ADD COLUMN camera_make TEXT;
ALTER TABLE video_metadata ADD COLUMN camera_model TEXT;
ALTER TABLE video_metadata ADD COLUMN software TEXT;
ALTER TABLE video_metadata ADD COLUMN gps_latitude REAL;
ALTER TABLE video_metadata ADD COLUMN gps_longitude REAL;
ALTER TABLE video_metadata ADD COLUMN content_identifier TEXT;

CREATE INDEX IF NOT EXISTS idx_photo_metadata_content_id
    ON photo_metadata (content_identifier)
    WHERE content_identifier IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_video_metadata_content_id
    ON video_metadata (content_identifier)
    WHERE content_identifier IS NOT NULL;

-- Phase 2: Staging import run audit log
CREATE TABLE IF NOT EXISTS import_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    source_root TEXT NOT NULL,
    destination_root TEXT NOT NULL,
    manifest_path TEXT,
    imported_at TEXT NOT NULL,
    verify_sha256 INTEGER NOT NULL DEFAULT 1 CHECK (verify_sha256 IN (0, 1)),
    files_scanned INTEGER NOT NULL DEFAULT 0 CHECK (files_scanned >= 0),
    files_copied INTEGER NOT NULL DEFAULT 0 CHECK (files_copied >= 0),
    files_skipped_duplicate INTEGER NOT NULL DEFAULT 0 CHECK (files_skipped_duplicate >= 0),
    collisions INTEGER NOT NULL DEFAULT 0 CHECK (collisions >= 0),
    errors INTEGER NOT NULL DEFAULT 0 CHECK (errors >= 0),
    total_bytes_copied INTEGER NOT NULL DEFAULT 0 CHECK (total_bytes_copied >= 0),
    tool_version TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN (
            'completed',
            'completed_with_collisions',
            'completed_with_errors',
            'failed'
        )
    )
);

CREATE INDEX IF NOT EXISTS idx_import_runs_label_time
    ON import_runs (label, imported_at DESC);

-- Phase 2: Auditable metadata provenance per asset and source kind
CREATE TABLE IF NOT EXISTS metadata_provenance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id INTEGER NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    source_kind TEXT NOT NULL CHECK (
        source_kind IN (
            'exiftool',
            'ffprobe',
            'google_takeout_json',
            'iphone_quicktime',
            'xmp_sidecar',
            'user_override'
        )
    ),
    source_asset_id INTEGER REFERENCES media_assets(id) ON DELETE SET NULL,
    field_group TEXT NOT NULL CHECK (
        field_group IN ('timestamp', 'gps', 'camera', 'live_photo', 'classification', 'full')
    ),
    captured_at_raw TEXT,
    captured_at_local TEXT,
    captured_at_utc TEXT,
    timezone_status TEXT NOT NULL DEFAULT 'unknown' CHECK (
        timezone_status IN ('explicit_offset', 'utc', 'unknown')
    ),
    gps_latitude REAL,
    gps_longitude REAL,
    confidence REAL CHECK (
        confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)
    ),
    details_json TEXT,
    extracted_at TEXT NOT NULL,
    UNIQUE (asset_id, source_kind, field_group)
);

CREATE INDEX IF NOT EXISTS idx_metadata_provenance_asset
    ON metadata_provenance (asset_id, source_kind);

-- Phase 2 & 3: Manual user overrides (always take precedence over automatic inference)
CREATE TABLE IF NOT EXISTS user_overrides (
    asset_id INTEGER PRIMARY KEY REFERENCES media_assets(id) ON DELETE CASCADE,
    asset_role TEXT CHECK (
        asset_role IS NULL OR asset_role IN (
            'camera_original',
            'edited_export',
            'phone_original',
            'downloaded_copy',
            'sidecar',
            'jpeg_unclassified',
            'unknown'
        )
    ),
    edit_status TEXT CHECK (
        edit_status IS NULL OR edit_status IN ('original', 'edited', 'possibly_edited', 'unknown')
    ),
    captured_at_local TEXT,
    captured_at_utc TEXT,
    timezone_status TEXT CHECK (
        timezone_status IS NULL OR timezone_status IN ('explicit_offset', 'utc', 'unknown')
    ),
    hide_gps INTEGER NOT NULL DEFAULT 0 CHECK (hide_gps IN (0, 1)),
    reason TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_override_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id INTEGER NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    action TEXT NOT NULL CHECK (action IN ('set', 'update', 'clear')),
    previous_json TEXT,
    new_json TEXT,
    reason TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_override_audit_asset
    ON user_override_audit (asset_id, created_at DESC);

-- Phase 3: Asset relationships (RAW/JPEG, sidecars, Live Photos, original/export, etc.)
CREATE TABLE IF NOT EXISTS asset_relations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    from_asset_id INTEGER NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    to_asset_id INTEGER NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    relation_type TEXT NOT NULL CHECK (
        relation_type IN (
            'raw_to_jpeg',
            'original_to_export',
            'video_to_thumbnail',
            'sidecar_for',
            'live_photo_pair',
            'near_duplicate',
            'user_grouped'
        )
    ),
    detection_method TEXT NOT NULL CHECK (
        detection_method IN (
            'filename_stem',
            'takeout_json',
            'apple_content_id',
            'xmp_sidecar',
            'iphone_edited_pair',
            'export_software_stem',
            'user'
        )
    ),
    confidence REAL CHECK (
        confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)
    ),
    review_status TEXT NOT NULL DEFAULT 'proposed' CHECK (
        review_status IN ('proposed', 'confirmed', 'rejected')
    ),
    evidence_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (from_asset_id != to_asset_id),
    UNIQUE (from_asset_id, to_asset_id, relation_type)
);

CREATE INDEX IF NOT EXISTS idx_asset_relations_from
    ON asset_relations (from_asset_id, relation_type);

CREATE INDEX IF NOT EXISTS idx_asset_relations_to
    ON asset_relations (to_asset_id, relation_type);

CREATE INDEX IF NOT EXISTS idx_asset_relations_type_status
    ON asset_relations (relation_type, review_status);
