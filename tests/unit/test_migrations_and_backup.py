"""Unit tests for SQLite migrations, transactional rollback, FK enforcement, and backups."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from photography_wrapped.backup import BackupError, backup_database, restore_database
from photography_wrapped.db import check_integrity, connect_db
from photography_wrapped.migrations import (
    MigrationError,
    apply_migrations,
    default_migrations_dir,
    get_schema_version,
)


def test_initial_migration_foreign_keys_and_idempotency(temp_db_path: Path) -> None:
    assert get_schema_version(temp_db_path) == 0

    applied_first = apply_migrations(temp_db_path)
    assert applied_first == [1, 2, 3, 4]
    assert get_schema_version(temp_db_path) == 4

    ok, msgs = check_integrity(temp_db_path)
    assert ok is True
    assert msgs == ["ok"]

    # Idempotent re-run applies nothing
    assert apply_migrations(temp_db_path) == []

    # Verify foreign_keys = ON prevents orphaned file_locations insert
    with connect_db(temp_db_path, read_only=False) as conn:
        fk_val = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert fk_val == 1
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO file_locations (
                    asset_id, source_id, relative_path, absolute_path_snapshot,
                    file_name, extension, mtime_ns, size_bytes, is_available,
                    first_seen_at, last_seen_at
                )
                VALUES (9999, 'missing-source', 'a.jpg', '/a.jpg', 'a.jpg', 'jpg', 1, 10, 1, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
                """
            )


def test_real_v1_to_v2_migration_upgrade_preserves_data_and_creates_backup(
    tmp_path: Path, temp_db_path: Path
) -> None:
    mig_dir = tmp_path / "migrations_v1_v2"
    mig_dir.mkdir()
    shutil.copy2(
        default_migrations_dir() / "0001_initial_schema.sql",
        mig_dir / "0001_initial_schema.sql",
    )

    backup_dir = tmp_path / "backups"
    assert apply_migrations(temp_db_path, migrations_dir=mig_dir, backup_dir=backup_dir) == [1]

    # Seed existing v1 database rows
    with connect_db(temp_db_path, read_only=False) as conn:
        conn.execute(
            """
            INSERT INTO sources (id, name, source_type, configured_path, enabled, read_only, include_hidden, follow_symlinks, created_at, updated_at)
            VALUES ('xm5-sd', 'X-M5 SD', 'camera_card', '/Volumes/XM5', 1, 1, 0, 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        conn.execute(
            """
            INSERT INTO media_assets (sha256, media_type, file_format, file_size, asset_role, edit_status, classification_method, first_seen_at, last_seen_at, created_at, updated_at)
            VALUES ('aabbcc', 'photo', 'raf', 1024, 'camera_original', 'original', 'rule', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        conn.commit()

    # Now add 0002, 0003 & 0004 migrations and upgrade v1 -> v4
    shutil.copy2(
        default_migrations_dir() / "0002_phase2_phase3_tables.sql",
        mig_dir / "0002_phase2_phase3_tables.sql",
    )
    shutil.copy2(
        default_migrations_dir() / "0003_phase5_curations_and_cache.sql",
        mig_dir / "0003_phase5_curations_and_cache.sql",
    )
    shutil.copy2(
        default_migrations_dir() / "0004_gui_core_tables.sql",
        mig_dir / "0004_gui_core_tables.sql",
    )
    applied_v2 = apply_migrations(
        temp_db_path,
        migrations_dir=mig_dir,
        backup_dir=backup_dir,
        backup_before_migration=True,
    )
    assert applied_v2 == [2, 3, 4]
    assert get_schema_version(temp_db_path) == 4

    # Automatic pre-migration backup exists and passes integrity_check
    pre_backups = list(backup_dir.glob("*_pre_migration_*.db"))
    assert len(pre_backups) == 1
    assert check_integrity(pre_backups[0])[0] is True

    # Existing v1 data preserved AND all v2/v3/v4 tables/columns exist
    with connect_db(temp_db_path, read_only=True) as conn:
        asset = conn.execute("SELECT sha256 FROM media_assets;").fetchone()
        assert asset["sha256"] == "aabbcc"
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }
        assert {
            "import_runs",
            "metadata_provenance",
            "user_overrides",
            "user_override_audit",
            "asset_relations",
            "user_labels",
            "asset_labels",
            "collections",
            "collection_items",
            "thumbnails",
            "export_runs",
            "import_batches",
            "import_manifest_entries",
            "scan_checkpoints",
            "job_events",
            "duplicate_reviews",
            "analytics_snapshots",
        }.issubset(tables)
        video_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(video_metadata);").fetchall()
        }
        assert {"camera_make", "camera_model", "gps_latitude", "content_identifier"}.issubset(
            video_cols
        )
        scan_run_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(scan_runs);").fetchall()
        }
        assert "control_state" in scan_run_cols
        export_run_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(export_runs);").fetchall()
        }
        assert {
            "output_checksum_sha256",
            "privacy_options_json",
            "analytics_snapshot_id",
        }.issubset(export_run_cols)


def test_migration_upgrade_creates_pre_migration_backup_and_preserves_data(
    tmp_path: Path, temp_db_path: Path
) -> None:
    mig_dir = tmp_path / "migrations"
    mig_dir.mkdir()
    shutil.copy2(default_migrations_dir() / "0001_initial_schema.sql", mig_dir / "0001_initial_schema.sql")

    backup_dir = tmp_path / "backups"
    assert apply_migrations(temp_db_path, migrations_dir=mig_dir, backup_dir=backup_dir) == [1]

    # Insert existing v1 data
    with connect_db(temp_db_path, read_only=False) as conn:
        conn.execute(
            """
            INSERT INTO sources (id, name, source_type, configured_path, enabled, read_only, include_hidden, follow_symlinks, created_at, updated_at)
            VALUES ('xm5-sd', 'X-M5 SD', 'camera_card', '/Volumes/XM5', 1, 1, 0, 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        conn.commit()

    # Add v2 migration
    (mig_dir / "0002_add_source_notes.sql").write_text(
        "ALTER TABLE sources ADD COLUMN notes TEXT;\n",
        encoding="utf-8",
    )

    applied_v2 = apply_migrations(
        temp_db_path,
        migrations_dir=mig_dir,
        backup_dir=backup_dir,
        backup_before_migration=True,
    )
    assert applied_v2 == [2]
    assert get_schema_version(temp_db_path) == 2

    # Pre-migration backup was automatically created and passes integrity_check
    pre_backups = list(backup_dir.glob("*_pre_migration_*.db"))
    assert len(pre_backups) == 1
    assert check_integrity(pre_backups[0])[0] is True

    # Existing row preserved and new column available
    with connect_db(temp_db_path, read_only=True) as conn:
        row = conn.execute("SELECT id, notes FROM sources WHERE id = 'xm5-sd';").fetchone()
    assert row["id"] == "xm5-sd"
    assert row["notes"] is None


def test_failed_migration_rolls_back_atomically(tmp_path: Path, temp_db_path: Path) -> None:
    mig_dir = tmp_path / "migrations_fail"
    mig_dir.mkdir()
    shutil.copy2(default_migrations_dir() / "0001_initial_schema.sql", mig_dir / "0001_initial_schema.sql")
    assert apply_migrations(temp_db_path, migrations_dir=mig_dir) == [1]

    # Migration 0002 has a valid DDL statement followed by an invalid SQL statement.
    (mig_dir / "0002_broken_upgrade.sql").write_text(
        "CREATE TABLE should_roll_back (id INTEGER PRIMARY KEY);\n"
        "ALTER TABLE nonexistent_table ADD COLUMN boom TEXT;\n",
        encoding="utf-8",
    )

    with pytest.raises(MigrationError, match="Failed applying migration 2"):
        apply_migrations(temp_db_path, migrations_dir=mig_dir, backup_before_migration=False)

    assert get_schema_version(temp_db_path) == 1
    with connect_db(temp_db_path, read_only=True) as conn:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='should_roll_back';"
        ).fetchone()
    assert row is None


def test_migration_checksum_mismatch_rejected(tmp_path: Path, temp_db_path: Path) -> None:
    mig_dir = tmp_path / "migrations_tamper"
    mig_dir.mkdir()
    mig_file = mig_dir / "0001_initial_schema.sql"
    shutil.copy2(default_migrations_dir() / "0001_initial_schema.sql", mig_file)
    assert apply_migrations(temp_db_path, migrations_dir=mig_dir) == [1]

    mig_file.write_text(mig_file.read_text(encoding="utf-8") + "\n-- tampered\n", encoding="utf-8")
    with pytest.raises(MigrationError, match="checksum mismatch"):
        apply_migrations(temp_db_path, migrations_dir=mig_dir)


def test_backup_retention_and_integrity_checked_restore(
    tmp_path: Path, temp_db_path: Path
) -> None:
    apply_migrations(temp_db_path)
    with connect_db(temp_db_path, read_only=False) as conn:
        conn.execute(
            """
            INSERT INTO sources (id, name, source_type, configured_path, enabled, read_only, include_hidden, follow_symlinks, created_at, updated_at)
            VALUES ('s1', 'Source 1', 'local_folder', '/tmp/s1', 1, 1, 0, 0, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
            """
        )
        conn.commit()

    backup_dir = tmp_path / "backups"
    b1 = backup_database(temp_db_path, backup_dir=backup_dir, keep_last=2)
    b2 = backup_database(temp_db_path, backup_dir=backup_dir, keep_last=2)
    b3 = backup_database(temp_db_path, backup_dir=backup_dir, keep_last=2)
    assert not b1.exists()  # pruned by keep_last=2
    assert b2.exists()
    assert b3.exists()

    # Mutate live DB, then restore from b3
    with connect_db(temp_db_path, read_only=False) as conn:
        conn.execute("DELETE FROM sources WHERE id = 's1';")
        conn.commit()

    pre_restore = restore_database(b3, temp_db_path, safety_backup_dir=tmp_path / "safety_backups")
    assert pre_restore is not None and pre_restore.exists()

    with connect_db(temp_db_path, read_only=True) as conn:
        row = conn.execute("SELECT id FROM sources WHERE id = 's1';").fetchone()
    assert row is not None and row["id"] == "s1"

    # Refuse restoring a corrupt backup file
    corrupt_backup = tmp_path / "corrupt.db"
    corrupt_backup.write_bytes(b"not a valid sqlite database")
    with pytest.raises((BackupError, sqlite3.DatabaseError)):
        restore_database(corrupt_backup, temp_db_path)
