-- Migration 0003: Phase 5 labels, collections, thumbnail/proxy cache index, and export runs
-- Safe additive migration: never drops or alters existing columns or tables.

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
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_export_runs_type_time
    ON export_runs (export_type, created_at DESC);
