-- Migration 0004: GUI Core tables (Master Plan v1.1 §9.2)
-- Strictly additive migration: never drops or modifies existing tables or columns.

ALTER TABLE scan_runs ADD COLUMN control_state TEXT NOT NULL DEFAULT 'normal' CHECK (
    control_state IN ('normal', 'paused', 'cancelled')
);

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

ALTER TABLE export_runs ADD COLUMN output_checksum_sha256 TEXT;
ALTER TABLE export_runs ADD COLUMN privacy_options_json TEXT;
ALTER TABLE export_runs ADD COLUMN analytics_snapshot_id INTEGER REFERENCES analytics_snapshots(id) ON DELETE SET NULL;
