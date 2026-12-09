-- Photography Wrapped 2026 — Canonical Schema Snapshot (Version 4)
-- Do not apply directly to existing databases; use the migration engine
-- (`photography_wrapped.migrations.apply_migrations`) so backups and
-- `schema_migrations` tracking are preserved.

PRAGMA foreign_keys = ON;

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
    config_snapshot_json TEXT NOT NULL,
    control_state TEXT NOT NULL DEFAULT 'normal' CHECK (
        control_state IN ('normal', 'paused', 'cancelled')
    )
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
    metadata_json TEXT,
    content_identifier TEXT
);

CREATE INDEX IF NOT EXISTS idx_photo_metadata_status
    ON photo_metadata (metadata_status, retryable);

CREATE INDEX IF NOT EXISTS idx_photo_metadata_captured_local
    ON photo_metadata (captured_at_local);

CREATE INDEX IF NOT EXISTS idx_photo_metadata_camera
    ON photo_metadata (camera_make, camera_model);

CREATE INDEX IF NOT EXISTS idx_photo_metadata_content_id
    ON photo_metadata (content_identifier)
    WHERE content_identifier IS NOT NULL;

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
    metadata_json TEXT,
    camera_make TEXT,
    camera_model TEXT,
    software TEXT,
    gps_latitude REAL,
    gps_longitude REAL,
    content_identifier TEXT
);

CREATE INDEX IF NOT EXISTS idx_video_metadata_status
    ON video_metadata (metadata_status, retryable);

CREATE INDEX IF NOT EXISTS idx_video_metadata_captured_utc
    ON video_metadata (captured_at_utc);

CREATE INDEX IF NOT EXISTS idx_video_metadata_content_id
    ON video_metadata (content_identifier)
    WHERE content_identifier IS NOT NULL;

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

CREATE TABLE IF NOT EXISTS user_labels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL DEFAULT 'general' CHECK (
        category IN ('general', 'theme', 'project', 'trip', 'favorite')
    ),
    color TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS asset_labels (
    asset_id INTEGER NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    label_id INTEGER NOT NULL REFERENCES user_labels(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    PRIMARY KEY (asset_id, label_id)
);

CREATE INDEX IF NOT EXISTS idx_asset_labels_label
    ON asset_labels (label_id);

CREATE TABLE IF NOT EXISTS collections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    year INTEGER,
    description TEXT,
    cover_asset_id INTEGER REFERENCES media_assets(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    asset_id INTEGER NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    title TEXT,
    caption TEXT,
    display_date TEXT,
    display_location TEXT,
    hide_location INTEGER NOT NULL DEFAULT 1 CHECK (hide_location IN (0, 1)),
    include_in_pdf INTEGER NOT NULL DEFAULT 1 CHECK (include_in_pdf IN (0, 1)),
    include_in_video INTEGER NOT NULL DEFAULT 1 CHECK (include_in_video IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (collection_id, asset_id)
);

CREATE INDEX IF NOT EXISTS idx_collection_items_order
    ON collection_items (collection_id, sort_order ASC, id ASC);

CREATE TABLE IF NOT EXISTS thumbnails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id INTEGER NOT NULL REFERENCES media_assets(id) ON DELETE CASCADE,
    variant TEXT NOT NULL CHECK (
        variant IN ('thumb_400', 'preview_1600', 'video_poster', 'video_proxy_720p')
    ),
    cache_path TEXT NOT NULL,
    width INTEGER,
    height INTEGER,
    size_bytes INTEGER NOT NULL DEFAULT 0 CHECK (size_bytes >= 0),
    format TEXT NOT NULL,
    generator TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'failed', 'unsupported')),
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (asset_id, variant)
);

CREATE INDEX IF NOT EXISTS idx_thumbnails_asset_variant
    ON thumbnails (asset_id, variant);

CREATE TABLE IF NOT EXISTS export_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    export_type TEXT NOT NULL CHECK (
        export_type IN (
            'collection_photos',
            'web_wrapped',
            'pdf_report',
            'annual_video',
            'analytics_snapshot',
            'csv',
            'json'
        )
    ),
    target_name TEXT,
    output_path TEXT NOT NULL,
    db_schema_version INTEGER NOT NULL,
    analytics_sha256 TEXT,
    items_count INTEGER NOT NULL DEFAULT 0 CHECK (items_count >= 0),
    config_json TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('completed', 'failed')),
    error_message TEXT,
    created_at TEXT NOT NULL,
    output_checksum_sha256 TEXT,
    privacy_options_json TEXT,
    analytics_snapshot_id INTEGER REFERENCES analytics_snapshots(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_export_runs_type_time
    ON export_runs (export_type, created_at DESC);

CREATE TABLE IF NOT EXISTS import_batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    source_root TEXT NOT NULL,
    destination_root TEXT NOT NULL,
    manifest_path TEXT,
    status TEXT NOT NULL CHECK (
        status IN (
            'previewed',
            'running',
            'paused',
            'cancelled',
            'completed',
            'completed_with_collisions',
            'completed_with_errors',
            'failed',
            'cleaned_up'
        )
    ),
    files_total INTEGER NOT NULL DEFAULT 0 CHECK (files_total >= 0),
    files_copied INTEGER NOT NULL DEFAULT 0 CHECK (files_copied >= 0),
    files_skipped INTEGER NOT NULL DEFAULT 0 CHECK (files_skipped >= 0),
    collisions INTEGER NOT NULL DEFAULT 0 CHECK (collisions >= 0),
    errors INTEGER NOT NULL DEFAULT 0 CHECK (errors >= 0),
    bytes_total INTEGER NOT NULL DEFAULT 0 CHECK (bytes_total >= 0),
    bytes_copied INTEGER NOT NULL DEFAULT 0 CHECK (bytes_copied >= 0),
    verify_sha256 INTEGER NOT NULL DEFAULT 1 CHECK (verify_sha256 IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_import_batches_status_time
    ON import_batches (status, created_at DESC);

CREATE TABLE IF NOT EXISTS import_manifest_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id INTEGER NOT NULL REFERENCES import_batches(id) ON DELETE CASCADE,
    relative_path TEXT NOT NULL,
    source_path TEXT NOT NULL,
    destination_path TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0 CHECK (size_bytes >= 0),
    source_sha256 TEXT,
    existing_sha256 TEXT,
    status TEXT NOT NULL CHECK (
        status IN ('pending', 'copied', 'skipped_duplicate', 'collision', 'error', 'cleaned_up')
    ),
    error_message TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE (batch_id, relative_path)
);

CREATE INDEX IF NOT EXISTS idx_import_manifest_entries_batch_status
    ON import_manifest_entries (batch_id, status);

CREATE TABLE IF NOT EXISTS scan_checkpoints (
    scan_run_id INTEGER PRIMARY KEY REFERENCES scan_runs(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE RESTRICT,
    state TEXT NOT NULL CHECK (
        state IN ('active', 'paused', 'cancelled', 'completed', 'failed')
    ),
    last_relative_path TEXT,
    files_discovered INTEGER NOT NULL DEFAULT 0 CHECK (files_discovered >= 0),
    files_processed INTEGER NOT NULL DEFAULT 0 CHECK (files_processed >= 0),
    bytes_read INTEGER NOT NULL DEFAULT 0 CHECK (bytes_read >= 0),
    verify_hashes INTEGER NOT NULL DEFAULT 0 CHECK (verify_hashes IN (0, 1)),
    retry_errors INTEGER NOT NULL DEFAULT 0 CHECK (retry_errors IN (0, 1)),
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_scan_checkpoints_source_state
    ON scan_checkpoints (source_id, state, updated_at DESC);

CREATE TABLE IF NOT EXISTS job_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_type TEXT NOT NULL CHECK (
        job_type IN (
            'scan',
            'import_staging',
            'thumbnails',
            'output_web',
            'output_pdf',
            'output_video',
            'output_collection',
            'backup'
        )
    ),
    job_ref_id INTEGER,
    level TEXT NOT NULL CHECK (level IN ('info', 'warning', 'error')),
    event_type TEXT NOT NULL,
    message TEXT NOT NULL,
    payload_json TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_job_events_type_ref
    ON job_events (job_type, job_ref_id, id DESC);

CREATE TABLE IF NOT EXISTS duplicate_reviews (
    asset_id INTEGER PRIMARY KEY REFERENCES media_assets(id) ON DELETE CASCADE,
    review_status TEXT NOT NULL DEFAULT 'pending' CHECK (
        review_status IN ('pending', 'reviewed', 'keep_all_confirmed')
    ),
    note TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analytics_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    year INTEGER,
    content_sha256 TEXT NOT NULL,
    db_schema_version INTEGER NOT NULL,
    gps_grid_deg REAL NOT NULL DEFAULT 0.1,
    snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_analytics_snapshots_year_time
    ON analytics_snapshots (year, created_at DESC);
