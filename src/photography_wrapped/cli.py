"""Command-line interface for Photography Wrapped 2026."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from photography_wrapped import __version__
from photography_wrapped.analytics.summary import build_analytics_summary
from photography_wrapped.backup import BackupError, backup_database, restore_database
from photography_wrapped.config import (
    ConfigError,
    load_config,
    validate_sources,
)
from photography_wrapped.db import check_integrity, connect_db
from photography_wrapped.exports.csv_export import export_inventory_csv
from photography_wrapped.exports.export_runs import VALID_EXPORT_TYPES, list_export_runs
from photography_wrapped.exports.json_export import (
    export_inventory_json,
    export_summary_json,
)
from photography_wrapped.exports.pdf_report import (
    PdfRenderError,
    find_headless_browser,
    generate_pdf_report,
)
from photography_wrapped.exports.report_data import (
    build_annual_analytics_snapshot,
    export_annual_analytics_json,
)
from photography_wrapped.ingestion.immich_client import (
    ImmichClientError,
    ImmichConnectionConfig,
)
from photography_wrapped.ingestion.importer import (
    ImportSafetyError,
    import_folder,
    list_import_runs,
)
from photography_wrapped.services.immich_service import (
    apply_immich_labels_for_batch,
    create_immich_staging_batch,
    execute_immich_staging_batch,
    preview_immich_import,
    sync_immich_metadata_only,
    test_immich_connection,
)
from photography_wrapped.logging_config import configure_logging, sanitize_path_for_log
from photography_wrapped.media.thumbnails import (
    DEFAULT_CACHE_DIR,
    ThumbnailSafetyError,
    find_ffmpeg,
    find_sips,
    generate_thumbnails_batch,
)
from photography_wrapped.migrations import (
    MigrationError,
    apply_migrations,
    get_schema_version,
)
from photography_wrapped.models import (
    VALID_ASSET_ROLES,
    VALID_EDIT_STATUSES,
    VALID_RELATION_TYPES,
    VALID_REVIEW_STATUSES,
    AppConfig,
    DoctorCheck,
)
from photography_wrapped.review.collections import (
    add_to_collection,
    create_collection,
    export_collection_photos,
    get_collection,
    list_collections,
    remove_from_collection,
    reorder_collection,
    set_collection_cover,
)
from photography_wrapped.review.corrections import (
    clear_user_override,
    get_asset_provenance,
    list_user_overrides,
    set_user_override,
)
from photography_wrapped.review.labels import (
    VALID_LABEL_CATEGORIES,
    create_label,
    list_labels,
    tag_asset,
    untag_asset,
)
from photography_wrapped.scanner.exiftool import find_exiftool, get_exiftool_version
from photography_wrapped.scanner.ffprobe import find_ffprobe, get_ffprobe_version
from photography_wrapped.scanner.file_types import (
    detect_file_type_by_name,
    verify_file_signature,
)
from photography_wrapped.scanner.hashing import sha256_file
from photography_wrapped.scanner.metadata import MetadataExtractor
from photography_wrapped.scanner.relations import (
    add_user_relation,
    build_relations,
    list_relations,
    review_relation,
)
from photography_wrapped.scanner.scanner import scan_sources
from photography_wrapped.video.builder import (
    ASPECT_DIMENSIONS,
    VALID_FPS,
    VideoRenderError,
    render_annual_video,
)
from photography_wrapped.web.server import create_local_server
from photography_wrapped.web.wrapped_builder import export_web_wrapped


def _default_sources_config_path() -> Path | None:
    candidate = Path.cwd() / "config" / "sources.json"
    return candidate if candidate.is_file() else None


def _default_app_toml_path() -> Path | None:
    candidate = Path.cwd() / "config" / "app.toml"
    return candidate if candidate.is_file() else None


def _load_effective_config(args: argparse.Namespace, *, require_sources_file: bool = False) -> AppConfig:
    sources_path = Path(args.config) if args.config else _default_sources_config_path()
    if require_sources_file and sources_path is None:
        raise ConfigError(
            "No config/sources.json found. Copy config/sources.example.json to config/sources.json "
            "or pass --config <path>."
        )
    app_toml_path = Path(args.app_config) if args.app_config else _default_app_toml_path()
    cfg = load_config(sources_path, app_toml_path=app_toml_path)
    if args.db:
        cfg = AppConfig(
            **{
                **cfg.__dict__,
                "database_path": Path(args.db).expanduser().resolve(),
            }
        )
    return cfg


def _format_bytes(num_bytes: int) -> str:
    value = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024.0 or unit == "TB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024.0
    return f"{num_bytes} B"


def _run_doctor(cfg: AppConfig, *, verbose: bool) -> tuple[list[DoctorCheck], bool]:
    checks: list[DoctorCheck] = []

    checks.append(
        DoctorCheck(
            name="platform",
            status="ok",
            detail=f"{platform.system()} {platform.mac_ver()[0] or platform.release()} ({platform.machine()})",
        )
    )

    py_ver = sys.version_info
    py_ok = py_ver >= (3, 11)
    checks.append(
        DoctorCheck(
            name="python",
            status="ok" if py_ok else "error",
            detail=f"Python {py_ver.major}.{py_ver.minor}.{py_ver.micro} (requires >= 3.11)",
        )
    )

    checks.append(
        DoctorCheck(
            name="sqlite",
            status="ok",
            detail=f"SQLite {sqlite3.sqlite_version}",
        )
    )

    exif_path = find_exiftool(cfg.exiftool_path)
    exif_ver = get_exiftool_version(exif_path)
    if exif_path:
        checks.append(
            DoctorCheck(
                name="exiftool",
                status="ok",
                detail=f"v{exif_ver or 'unknown'} ({sanitize_path_for_log(exif_path, verbose=verbose)})",
            )
        )
    else:
        checks.append(
            DoctorCheck(
                name="exiftool",
                status="warning",
                detail="Not found. Install with 'brew install exiftool' for photo EXIF metadata.",
            )
        )

    ffprobe_path = find_ffprobe(cfg.ffprobe_path)
    ffprobe_ver = get_ffprobe_version(ffprobe_path)
    if ffprobe_path:
        checks.append(
            DoctorCheck(
                name="ffprobe",
                status="ok",
                detail=f"{ffprobe_ver or 'installed'} ({sanitize_path_for_log(ffprobe_path, verbose=verbose)})",
            )
        )
    else:
        checks.append(
            DoctorCheck(
                name="ffprobe",
                status="warning",
                detail="Not found. Install with 'brew install ffmpeg' for video metadata.",
            )
        )

    ffmpeg_path = find_ffmpeg()
    checks.append(
        DoctorCheck(
            name="ffmpeg",
            status="ok" if ffmpeg_path else "warning",
            detail=(
                f"available ({sanitize_path_for_log(ffmpeg_path, verbose=verbose)})"
                if ffmpeg_path
                else "Not found. Install with 'brew install ffmpeg' for annual video rendering."
            ),
        )
    )

    sips_path = find_sips()
    checks.append(
        DoctorCheck(
            name="sips",
            status="ok" if sips_path else "warning",
            detail=(
                f"available ({sanitize_path_for_log(sips_path, verbose=verbose)})"
                if sips_path
                else "Not found (macOS native thumbnail helper)."
            ),
        )
    )

    pdf_browser = find_headless_browser()
    checks.append(
        DoctorCheck(
            name="pdf_browser",
            status="ok" if pdf_browser else "warning",
            detail=(
                f"available ({sanitize_path_for_log(pdf_browser, verbose=verbose)})"
                if pdf_browser
                else "No Chromium/Chrome browser found for A4 PDF export."
            ),
        )
    )

    db_path = cfg.database_path
    if db_path.exists():
        ok_int, msgs = check_integrity(db_path)
        schema_ver = get_schema_version(db_path)
        checks.append(
            DoctorCheck(
                name="database",
                status="ok" if ok_int else "error",
                detail=(
                    f"schema v{schema_ver}, integrity={'ok' if ok_int else msgs}, "
                    f"path={sanitize_path_for_log(db_path, verbose=verbose)}"
                ),
            )
        )
    else:
        checks.append(
            DoctorCheck(
                name="database",
                status="warning",
                detail=(
                    f"Not initialized yet ({sanitize_path_for_log(db_path, verbose=verbose)}). "
                    "Run 'photo-wrapped init'."
                ),
            )
        )

    enabled_count = sum(1 for s in cfg.sources if s.enabled)
    checks.append(
        DoctorCheck(
            name="sources",
            status="ok" if cfg.sources else "warning",
            detail=f"{len(cfg.sources)} configured ({enabled_count} enabled)",
        )
    )

    has_error = any(c.status == "error" for c in checks)
    return checks, not has_error


def _cmd_init(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    applied = apply_migrations(
        cfg.database_path,
        backup_dir=cfg.backup_path,
        backup_before_migration=cfg.backup_before_migration,
        keep_last_backups=cfg.backup_keep_last,
    )
    cfg.output_path.mkdir(parents=True, exist_ok=True)
    schema_ver = get_schema_version(cfg.database_path)
    db_display = sanitize_path_for_log(cfg.database_path, verbose=args.verbose)
    print(f"Initialized database at {db_display} (schema v{schema_ver}, applied={applied}).")

    sources_file = Path.cwd() / "config" / "sources.json"
    example_file = Path.cwd() / "config" / "sources.example.json"
    if not sources_file.exists() and example_file.exists():
        print(
            "Next step: copy config/sources.example.json to config/sources.json, "
            "set real paths, and enable verified sources."
        )
    return 0


def _cmd_doctor(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    checks, healthy = _run_doctor(cfg, verbose=args.verbose)
    if args.json:
        print(
            json.dumps(
                {
                    "version": __version__,
                    "healthy": healthy,
                    "checks": [
                        {"name": c.name, "status": c.status, "detail": c.detail} for c in checks
                    ],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print(f"Photography Wrapped Doctor (v{__version__})")
        for chk in checks:
            tag = chk.status.upper().ljust(7)
            print(f"  [{tag}] {chk.name}: {chk.detail}")
    return 0 if healthy else 1


def _cmd_sources_list(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=True)
    if not cfg.sources:
        print("No sources configured.")
        return 0
    for src in cfg.sources:
        state = "ENABLED " if src.enabled else "DISABLED"
        path_disp = sanitize_path_for_log(src.resolved_path, verbose=args.verbose)
        print(
            f"- {src.id} [{state}] ({src.source_type}) {src.name} | "
            f"path={path_disp} | read_only={src.read_only} | follow_symlinks={src.follow_symlinks}"
        )
    return 0


def _cmd_sources_validate(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=True)
    results = validate_sources(cfg.sources)
    any_error = False
    for res in results:
        status = "OK" if res.ok else "ERROR"
        if not res.ok:
            any_error = True
        en = "enabled" if res.enabled else "disabled"
        print(
            f"[{status}] {res.source_id} ({en}, available={res.available}, readable={res.readable})"
        )
        for warn in res.warnings:
            print(f"    WARN: {warn}")
        for err in res.errors:
            print(f"    ERR:  {err}")
    return 1 if any_error else 0


def _cmd_import_folder(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    staging_dir = Path(args.staging_dir).expanduser() if args.staging_dir else cfg.staging_path
    summary = import_folder(
        Path(args.source_dir),
        staging_dir,
        label=args.label,
        verify_sha256=not args.no_verify_sha256,
        dry_run=args.dry_run,
        include_hidden=args.include_hidden,
        chunk_size=cfg.hash_chunk_bytes,
        db_path=None if (args.dry_run or args.no_record_db) else cfg.database_path,
    )
    prefix = "[DRY-RUN] " if summary.dry_run else ""
    print(
        f"{prefix}Import '{summary.label}': scanned={summary.files_scanned}, "
        f"copied={summary.files_copied} ({_format_bytes(summary.total_bytes_copied)}), "
        f"skipped_duplicate={summary.files_skipped_duplicate}, "
        f"collisions={summary.collisions}, errors={summary.errors}"
    )
    if summary.manifest_path:
        print(f"Manifest: {sanitize_path_for_log(summary.manifest_path, verbose=args.verbose)}")
    if summary.import_run_id is not None:
        print(f"Import run recorded: #{summary.import_run_id}")
    for col in summary.collision_paths:
        print(f"  COLLISION (not overwritten): {col}")
    for err in summary.error_messages:
        print(f"  ERROR: {err}")
    return 2 if (summary.collisions > 0 or summary.errors > 0) else 0


def _cmd_imports_list(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    runs = list_import_runs(cfg.database_path, limit=args.limit)
    if args.json:
        sanitized = [
            {
                **r,
                "manifest_path": (
                    sanitize_path_for_log(r["manifest_path"], verbose=args.verbose)
                    if r.get("manifest_path")
                    else None
                ),
            }
            for r in runs
        ]
        print(json.dumps({"import_runs": sanitized}, indent=2, ensure_ascii=False))
        return 0
    if not runs:
        print("No import runs recorded yet.")
        return 0
    for r in runs:
        print(
            f"#{r['id']} [{r['status']}] label={r['label']} at={r['imported_at']} "
            f"copied={r['files_copied']} skipped={r['files_skipped_duplicate']} "
            f"collisions={r['collisions']} errors={r['errors']}"
        )
    return 0


def _cmd_relations_build(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    if not cfg.database_path.exists():
        print("Database not initialized. Run 'photo-wrapped init' and 'photo-wrapped scan'.")
        return 1
    res = build_relations(cfg.database_path, source_id=args.source)
    if args.json:
        print(json.dumps(res.__dict__, indent=2, ensure_ascii=False))
        return 0
    print(
        f"Relations built: raw_to_jpeg={res.raw_to_jpeg_upserted}, "
        f"xmp_sidecar={res.xmp_sidecars_upserted}, "
        f"takeout_sidecar={res.takeout_sidecars_upserted} "
        f"(enriched={res.takeout_metadata_applied}, ambiguous_skipped={res.takeout_ambiguous_skipped}), "
        f"live_photo={res.live_photo_pairs_upserted}, "
        f"original_to_export={res.original_to_export_upserted}, "
        f"preserved_reviewed={res.preserved_reviewed_relations}"
    )
    return 0


def _cmd_relations_list(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    rows = list_relations(
        cfg.database_path,
        relation_type=args.type,
        review_status=args.status,
        asset_id=args.asset_id,
        limit=args.limit,
    )
    if args.json:
        print(json.dumps({"relations": rows}, indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print("No asset relations found.")
        return 0
    for r in rows:
        print(
            f"#{r['id']} [{r['review_status']}] {r['relation_type']} "
            f"asset:{r['from_asset_id']} ({r['from_format']}) -> "
            f"asset:{r['to_asset_id']} ({r['to_format']}) "
            f"method={r['detection_method']} conf={r['confidence']}"
        )
    return 0


def _cmd_relations_review(args: argparse.Namespace, *, status: str) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    updated = review_relation(cfg.database_path, args.relation_id, status)
    print(f"Relation #{updated['id']} marked as {updated['review_status']}.")
    return 0


def _cmd_relations_link(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    rel = add_user_relation(
        cfg.database_path,
        from_asset_id=args.from_asset_id,
        to_asset_id=args.to_asset_id,
        relation_type=args.type,
        reason=args.reason,
    )
    print(
        f"Created user relation #{rel['id']}: {rel['relation_type']} "
        f"asset:{rel['from_asset_id']} -> asset:{rel['to_asset_id']} [{rel['review_status']}]."
    )
    return 0


def _cmd_override_set(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    hide_gps: bool | None = None
    if args.hide_gps:
        hide_gps = True
    elif args.show_gps:
        hide_gps = False
    rec = set_user_override(
        cfg.database_path,
        args.asset_id,
        asset_role=args.role,
        edit_status=args.edit_status,
        captured_at=args.captured_at,
        hide_gps=hide_gps,
        reason=args.reason,
    )
    print(
        f"Saved user override for asset #{rec.asset_id}: "
        f"role={rec.asset_role}, edit_status={rec.edit_status}, "
        f"captured_at_local={rec.captured_at_local}, captured_at_utc={rec.captured_at_utc}, "
        f"hide_gps={rec.hide_gps}"
    )
    return 0


def _cmd_override_list(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    records = list_user_overrides(cfg.database_path)
    if args.json:
        print(json.dumps({"overrides": [r.__dict__ for r in records]}, indent=2, ensure_ascii=False))
        return 0
    if not records:
        print("No user overrides recorded.")
        return 0
    for r in records:
        print(
            f"asset #{r.asset_id}: role={r.asset_role}, edit_status={r.edit_status}, "
            f"hide_gps={r.hide_gps}, reason={r.reason}"
        )
    return 0


def _cmd_override_clear(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    removed = clear_user_override(cfg.database_path, args.asset_id, reason=args.reason)
    if removed:
        print(f"Cleared user override for asset #{args.asset_id}.")
    else:
        print(f"No active user override for asset #{args.asset_id}.")
    return 0


def _cmd_provenance_show(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    entries = get_asset_provenance(cfg.database_path, args.asset_id)
    if args.json:
        # Omit raw GPS coordinates from CLI output unless verbose
        out = []
        for e in entries:
            item = dict(e)
            if not args.verbose:
                item["has_gps"] = item.get("gps_latitude") is not None and item.get("gps_longitude") is not None
                item.pop("gps_latitude", None)
                item.pop("gps_longitude", None)
            out.append(item)
        print(json.dumps({"asset_id": args.asset_id, "provenance": out}, indent=2, ensure_ascii=False))
        return 0
    if not entries:
        print(f"No metadata provenance recorded for asset #{args.asset_id}.")
        return 0
    for e in entries:
        print(
            f"- {e['source_kind']} ({e['field_group']}): local={e['captured_at_local']} "
            f"utc={e['captured_at_utc']} tz={e['timezone_status']} conf={e['confidence']}"
        )
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=True)
    source_ids = [args.source] if args.source else None
    results = scan_sources(
        cfg,
        source_ids=source_ids,
        dry_run=args.dry_run,
        verify_hashes=args.verify_hashes,
        retry_errors=args.retry_errors,
    )
    if not results:
        print("No enabled sources to scan. Enable a verified source in config/sources.json or pass --source <id>.")
        return 0

    unavailable_count = 0
    failed_count = 0
    for res in results:
        prefix = "[DRY-RUN] " if res.dry_run else ""
        print(
            f"{prefix}Source '{res.source_id}' [{res.status}]: "
            f"discovered={res.files_discovered}, processed={res.files_processed}, "
            f"unchanged={res.files_skipped_unchanged}, new_assets={res.assets_created}, "
            f"new_locations={res.locations_created}, missing={res.locations_marked_missing}, "
            f"orphans_cleaned={res.orphan_assets_cleaned}, errors={res.errors_count}, "
            f"size={_format_bytes(res.estimated_bytes)}"
        )
        for warn in res.warnings:
            print(f"  WARN: {warn}")
        if res.status == "source_unavailable":
            unavailable_count += 1
        elif res.status == "failed":
            failed_count += 1

    if failed_count > 0 or unavailable_count == len(results):
        return 2
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    if not cfg.database_path.exists():
        print("Database not initialized. Run 'photo-wrapped init'.")
        return 1

    ok_int, msgs = check_integrity(cfg.database_path)
    schema_ver = get_schema_version(cfg.database_path)
    print(
        f"Database: {sanitize_path_for_log(cfg.database_path, verbose=args.verbose)} "
        f"(schema v{schema_ver}, integrity={'ok' if ok_int else msgs})"
    )
    with connect_db(cfg.database_path, read_only=True) as conn:
        runs = conn.execute(
            """
            SELECT id, source_id, status, started_at, finished_at,
                   files_discovered, files_processed, assets_created, locations_created, errors_count
            FROM scan_runs
            ORDER BY id DESC
            LIMIT 10;
            """
        ).fetchall()
    if not runs:
        print("No scan runs recorded yet.")
        return 0
    print("Recent scan runs:")
    for r in runs:
        print(
            f"  #{r['id']} {r['source_id']} [{r['status']}] "
            f"started={r['started_at']} discovered={r['files_discovered']} "
            f"processed={r['files_processed']} errors={r['errors_count']}"
        )
    return 0


def _cmd_stats(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    if not cfg.database_path.exists():
        print("Database not initialized. Run 'photo-wrapped init' and 'photo-wrapped scan'.")
        return 1

    summary = build_analytics_summary(cfg.database_path)
    if args.json:
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0

    ov = summary["overview"]
    cls = summary["classification"]
    mc = summary["metadata_coverage"]
    print(f"Photography Wrapped Statistics (schema v{summary['schema_version']})")
    print(f"  Unique assets (available): {ov['unique_assets']}")
    print(f"  Physical files (available): {ov['physical_files']} (missing: {ov['missing_file_locations']})")
    print(
        f"  Storage: unique={_format_bytes(ov['unique_bytes'])}, "
        f"physical={_format_bytes(ov['physical_bytes'])}"
    )
    print(
        f"  Exact duplicates: +{ov['exact_duplicate_extra_files']} extra copies "
        f"(theoretical savings: {_format_bytes(ov['exact_duplicate_theoretical_savings_bytes'])}; "
        f"informational only)"
    )
    print("  By media type (unique / physical):")
    for mtype, vals in summary["by_media_type"].items():
        print(f"    - {mtype}: {vals['unique_assets']} / {vals['physical_files']}")
    print("  Classification (unique / physical, excluding sidecars):")
    for key in ("confirmed_original", "confirmed_edited", "possibly_edited", "jpeg_unclassified", "unclassified"):
        vals = cls[key]
        print(f"    - {key}: {vals['unique_assets']} / {vals['physical_files']}")
    print(
        f"  Photo metadata coverage: {mc['photos']['ok']}/{mc['photos']['total']} ok "
        f"(rate={mc['photos']['ok_rate']}, capture_time={mc['photos']['with_capture_time']}, "
        f"tool_missing={mc['photos']['tool_missing']})"
    )
    print(
        f"  Video metadata coverage: {mc['videos']['ok']}/{mc['videos']['total']} ok "
        f"(rate={mc['videos']['ok_rate']}, tool_missing={mc['videos']['tool_missing']})"
    )
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    if not cfg.database_path.exists():
        print("Database not initialized. Run 'photo-wrapped init' and 'photo-wrapped scan'.")
        return 1

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ext = "csv" if args.format == "csv" else "json"
    default_name = f"photography_wrapped_{args.format}_{stamp}.{ext}"
    output_path = Path(args.output).expanduser() if args.output else cfg.output_path / default_name

    include_gps = bool(args.include_gps or cfg.include_gps_in_exports)
    if args.format == "csv":
        count = export_inventory_csv(
            cfg.database_path,
            output_path,
            include_gps=include_gps,
            include_missing=args.include_missing,
        )
        print(
            f"Exported {count} CSV rows to "
            f"{sanitize_path_for_log(output_path, verbose=args.verbose)} "
            f"(include_gps={include_gps})."
        )
    elif args.format == "summary":
        export_summary_json(cfg.database_path, output_path)
        print(
            f"Exported analytics summary JSON to "
            f"{sanitize_path_for_log(output_path, verbose=args.verbose)}."
        )
    elif args.format == "analytics":
        snap = export_annual_analytics_json(
            cfg.database_path,
            output_path,
            year=args.year,
            gps_grid_deg=args.gps_grid_deg,
        )
        print(
            f"Exported versioned Phase 4 analytics snapshot (year={snap['year']}, "
            f"sha256={snap['content_sha256'][:12]}) to "
            f"{sanitize_path_for_log(output_path, verbose=args.verbose)}."
        )
    else:
        payload = export_inventory_json(
            cfg.database_path,
            output_path,
            include_gps=include_gps,
            include_missing=args.include_missing,
        )
        print(
            f"Exported {len(payload['assets'])} unique assets JSON to "
            f"{sanitize_path_for_log(output_path, verbose=args.verbose)} "
            f"(include_gps={include_gps})."
        )
    return 0


def _cmd_analytics(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    if not cfg.database_path.exists():
        print("Database not initialized. Run 'photo-wrapped init' and 'photo-wrapped scan'.")
        return 1

    if args.output:
        snap = export_annual_analytics_json(
            cfg.database_path,
            Path(args.output),
            year=args.year,
            gps_grid_deg=args.gps_grid_deg,
        )
    else:
        snap = build_annual_analytics_snapshot(
            cfg.database_path,
            year=args.year,
            gps_grid_deg=args.gps_grid_deg,
        )

    if args.json:
        print(json.dumps(snap, indent=2, ensure_ascii=False))
        return 0

    tl = snap["timeline"]
    eq = snap["equipment"]
    loc = snap["locations"]
    dq = snap["data_quality"]
    print(
        f"Photography Wrapped Analytics (year={snap['year'] or 'all'}, "
        f"schema=v{snap['db_schema_version']}, hash={snap['content_sha256'][:12]})"
    )
    print(
        f"  Timeline: trusted_assets={tl['trusted_assets_included']}, "
        f"active_days={tl['active_shooting_days']}, "
        f"longest_streak={tl['longest_streak']['days']}d, "
        f"busiest_month={tl['busiest_month']['month'] if tl['busiest_month'] else 'N/A'}"
    )
    top_cam = eq["cameras"][0]["camera_model"] if eq["cameras"] else "N/A"
    top_lens = eq["lenses"][0]["lens_model"] if eq["lenses"] else "N/A"
    print(
        f"  Equipment: photos={eq['photos_analyzed']}, top_camera={top_cam}, "
        f"top_lens={top_lens}, videos={eq['videos']['total_unique']} "
        f"({eq['videos']['total_duration_seconds']}s)"
    )
    print(
        f"  Locations (coarse {loc['privacy']['coarse_grid_precision_deg']} deg): "
        f"visible_gps={loc['gps_visible_assets']}, hidden_by_user={loc['gps_hidden_by_user']}, "
        f"clusters={loc['clusters_count']}"
    )
    print(
        f"  Data Quality: unclassified={dq['unclassified_unique_assets']} "
        f"(jpeg_unclassified={dq['jpeg_unclassified_unique_assets']}), "
        f"photo_meta_ok_rate={dq['photo_metadata_ok_rate']}"
    )
    if args.output:
        print(f"  Snapshot saved: {sanitize_path_for_log(args.output, verbose=args.verbose)}")
    return 0


def _cmd_labels_create(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    lbl = create_label(cfg.database_path, args.name, category=args.category, color=args.color)
    print(f"Label #{lbl['id']}: {lbl['name']} ({lbl['category']})")
    return 0


def _cmd_labels_list(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    rows = list_labels(cfg.database_path)
    if args.json:
        print(json.dumps({"labels": rows}, indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print("No labels created yet.")
        return 0
    for r in rows:
        print(f"- {r['name']} ({r['category']}): {r['asset_count']} assets")
    return 0


def _cmd_labels_tag(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    res = tag_asset(cfg.database_path, args.asset_id, args.label, category=args.category)
    print(f"Tagged asset #{res['asset_id']} with label '{res['label']['name']}'.")
    return 0


def _cmd_labels_untag(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    removed = untag_asset(cfg.database_path, args.asset_id, args.label)
    print(
        f"Removed label '{args.label}' from asset #{args.asset_id}."
        if removed
        else f"Label '{args.label}' was not attached to asset #{args.asset_id}."
    )
    return 0


def _cmd_collections_create(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    col = create_collection(
        cfg.database_path,
        slug=args.slug,
        title=args.title,
        year=args.year,
        description=args.description,
    )
    print(f"Created collection '{col['slug']}': {col['title']}")
    return 0


def _cmd_collections_list(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    rows = list_collections(cfg.database_path)
    if args.json:
        print(json.dumps({"collections": rows}, indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print("No curated collections created yet.")
        return 0
    for r in rows:
        print(f"- {r['slug']} ({r['year'] or 'any'}): {r['title']} [{r['item_count']} items]")
    return 0


def _cmd_collections_show(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    col = get_collection(cfg.database_path, args.collection)
    if args.json:
        print(json.dumps(col, indent=2, ensure_ascii=False))
        return 0
    print(f"Collection '{col['slug']}' — {col['title']} ({len(col['items'])} items, cover={col['cover_asset_id']})")
    for it in col["items"]:
        print(
            f"  {it['sort_order'] + 1}. asset #{it['asset_id']} ({it['file_name'] or it['file_format']}) "
            f"title={it['title'] or '-'} pdf={bool(it['include_in_pdf'])} video={bool(it['include_in_video'])}"
        )
    return 0


def _cmd_collections_add(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    item = add_to_collection(
        cfg.database_path,
        args.collection,
        args.asset_id,
        title=args.title,
        caption=args.caption,
        display_date=args.display_date,
        display_location=args.display_location,
        hide_location=not args.show_location,
        include_in_pdf=not args.exclude_pdf,
        include_in_video=not args.exclude_video,
    )
    print(f"Added asset #{item['asset_id']} to collection '{args.collection}' (order={item['sort_order']}).")
    return 0


def _cmd_collections_remove(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    removed = remove_from_collection(cfg.database_path, args.collection, args.asset_id)
    print(
        f"Removed asset #{args.asset_id} from '{args.collection}'."
        if removed
        else f"Asset #{args.asset_id} was not in '{args.collection}'."
    )
    return 0


def _cmd_collections_reorder(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    order = reorder_collection(cfg.database_path, args.collection, args.asset_ids)
    print(f"Reordered collection '{args.collection}': {order}")
    return 0


def _cmd_collections_cover(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    col = set_collection_cover(cfg.database_path, args.collection, args.asset_id)
    print(f"Set cover for '{col['slug']}' to asset #{col['cover_asset_id']}.")
    return 0


def _cmd_collections_export(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = (
        Path(args.output).expanduser()
        if args.output
        else cfg.output_path / f"collection_{args.collection}_{stamp}"
    )
    res = export_collection_photos(
        cfg.database_path,
        args.collection,
        out_dir,
        mode=args.mode,
        max_edge=args.max_edge,
    )
    print(
        f"Exported {res['items_exported']} collection files (mode={args.mode}, "
        f"run=#{res['export_run_id']}) to {sanitize_path_for_log(res['output_dir'], verbose=args.verbose)}."
    )
    return 0


def _cmd_thumbnails_generate(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else DEFAULT_CACHE_DIR
    stats = generate_thumbnails_batch(
        cfg.database_path,
        cache_dir=cache_dir,
        limit=args.limit,
        include_videos=not args.photos_only,
        force=args.force,
    )
    print(
        f"Thumbnails generated in app cache: processed={stats['processed']}, "
        f"ok={stats['ok']}, failed={stats['failed']}, skipped_unavailable={stats['skipped_unavailable']}"
    )
    return 0


def _cmd_web_build(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = (
        Path(args.output).expanduser()
        if args.output
        else cfg.output_path / f"wrapped_web_{args.year or 'all'}_{stamp}"
    )
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else DEFAULT_CACHE_DIR
    res = export_web_wrapped(
        cfg.database_path,
        out_dir,
        year=args.year,
        title=args.title,
        subtitle=args.subtitle,
        cache_dir=cache_dir,
        gps_grid_deg=args.gps_grid_deg,
    )
    print(
        f"Built offline Interactive Web Wrapped (run=#{res['export_run_id']}, "
        f"sha256={res['analytics_sha256'][:12]}, thumbs={res['thumbs_bundled']}) at "
        f"{sanitize_path_for_log(res['index_path'], verbose=args.verbose)}."
    )
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    if not cfg.database_path.exists():
        print("Database not initialized. Run 'photo-wrapped init' and 'photo-wrapped scan'.")
        return 1
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else DEFAULT_CACHE_DIR
    server = create_local_server(
        cfg.database_path,
        host=args.host,
        port=args.port,
        cache_dir=cache_dir,
        year=args.year,
    )
    actual_port = server.server_address[1]
    print(f"Serving local Asset Browser at http://{args.host}:{actual_port}/")
    print(f"Serving local Web Wrapped at   http://{args.host}:{actual_port}/wrapped")
    print("Press Ctrl+C to stop (localhost-only, read-only on original media).")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()
    return 0


def _cmd_exports_list(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    rows = list_export_runs(cfg.database_path, export_type=args.type, limit=args.limit)
    if args.json:
        print(json.dumps({"export_runs": rows}, indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print("No export runs recorded yet.")
        return 0
    for r in rows:
        print(
            f"#{r['id']} [{r['status']}] {r['export_type']} ({r['target_name'] or '-'}) "
            f"items={r['items_count']} schema=v{r['db_schema_version']} at={r['created_at']}"
        )
    return 0


def _cmd_pdf_build(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_pdf = (
        Path(args.output).expanduser()
        if args.output
        else cfg.output_path / f"photography_wrapped_{args.year or 'all'}_{stamp}.pdf"
    )
    closing_note = args.closing_note
    if args.closing_note_file:
        closing_note = Path(args.closing_note_file).expanduser().read_text(encoding="utf-8")
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else DEFAULT_CACHE_DIR
    res = generate_pdf_report(
        cfg.database_path,
        out_pdf,
        year=args.year,
        title=args.title,
        closing_note=closing_note,
        cache_dir=cache_dir,
        gps_grid_deg=args.gps_grid_deg,
        keep_html=args.keep_html,
    )
    print(
        f"Generated A4 PDF report (run=#{res['export_run_id']}, {_format_bytes(res['size_bytes'])}, "
        f"sha256={res['analytics_sha256'][:12]}) at "
        f"{sanitize_path_for_log(res['pdf_path'], verbose=args.verbose)}."
    )
    return 0


def _cmd_video_build(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    tag = "preview" if args.preview else "final"
    out_mp4 = (
        Path(args.output).expanduser()
        if args.output
        else cfg.output_path / f"wrapped_{args.collection}_{tag}_{stamp}.mp4"
    )
    res = render_annual_video(
        cfg.database_path,
        args.collection,
        out_mp4,
        year=args.year,
        title=args.title,
        aspect=args.aspect,
        fps=args.fps,
        photo_duration=args.photo_duration,
        card_duration=args.card_duration,
        max_clip_duration=args.max_clip_duration,
        fade_duration=args.fade_duration,
        ken_burns=not args.no_ken_burns,
        month_chapters=not args.no_month_chapters,
        preview=args.preview,
        audio_path=Path(args.audio) if args.audio else None,
    )
    print(
        f"Rendered annual video (run=#{res['export_run_id']}, {res['width']}x{res['height']}, "
        f"{res['duration_seconds']}s, {_format_bytes(res['size_bytes'])}, preview={res['preview']}) at "
        f"{sanitize_path_for_log(res['video_path'], verbose=args.verbose)}."
    )
    return 0


def _cmd_restore(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    pre_backup = restore_database(
        Path(args.backup_file),
        cfg.database_path,
        safety_backup_dir=cfg.backup_path,
    )
    print(
        f"Restored database from {sanitize_path_for_log(args.backup_file, verbose=args.verbose)} "
        f"into {sanitize_path_for_log(cfg.database_path, verbose=args.verbose)} (integrity=ok)."
    )
    if pre_backup:
        print(
            f"Pre-restore safety backup saved at "
            f"{sanitize_path_for_log(pre_backup, verbose=args.verbose)}."
        )
    return 0


def _cmd_backup(args: argparse.Namespace) -> int:
    cfg = _load_effective_config(args, require_sources_file=False)
    dest_dir = Path(args.dest).expanduser() if args.dest else cfg.backup_path
    keep = args.keep if args.keep is not None else cfg.backup_keep_last
    backup_file = backup_database(
        cfg.database_path,
        backup_dir=dest_dir,
        reason="manual",
        keep_last=keep,
    )
    print(f"Backup verified and created at {sanitize_path_for_log(backup_file, verbose=args.verbose)}.")
    return 0


def _cmd_validate_media(args: argparse.Namespace) -> int:
    """Strictly read-only metadata validation on user-supplied real media files (Task 5)."""
    cfg = _load_effective_config(args, require_sources_file=False)
    extractor = MetadataExtractor(
        exiftool_path=cfg.exiftool_path,
        ffprobe_path=cfg.ffprobe_path,
        exiftool_timeout_seconds=cfg.exiftool_timeout_seconds,
        ffprobe_timeout_seconds=cfg.ffprobe_timeout_seconds,
    )

    results: list[dict[str, Any]] = []
    any_issue = False
    for raw_path in args.paths:
        p = Path(raw_path).expanduser()
        if not p.exists() or not p.is_file() or p.is_symlink():
            any_issue = True
            results.append(
                {
                    "file_name": p.name,
                    "status": "invalid_target",
                    "error": "Target must be an existing regular non-symlink file.",
                }
            )
            continue

        st_before = os.stat(p, follow_symlinks=False)
        ft = verify_file_signature(p, detect_file_type_by_name(p.name))
        digest_before = sha256_file(p, chunk_size=cfg.hash_chunk_bytes)

        meta_summary: dict[str, Any] = {}
        if ft.media_type == "photo":
            rec = extractor.extract_photo(p)
            if rec.metadata_status not in {"ok"}:
                any_issue = True
            meta_summary = {
                "tool": rec.tool_name,
                "tool_version": rec.tool_version,
                "metadata_status": rec.metadata_status,
                "retryable": rec.retryable,
                "captured_at_local": rec.captured_at_local,
                "captured_at_utc": rec.captured_at_utc,
                "captured_at_source": rec.captured_at_source,
                "timezone_status": rec.timezone_status,
                "camera_make": rec.camera_make,
                "camera_model": rec.camera_model,
                "lens_model": rec.lens_model,
                "focal_length_mm": rec.focal_length_mm,
                "aperture": rec.aperture,
                "shutter_seconds": rec.shutter_seconds,
                "iso": rec.iso,
                "width": rec.width,
                "height": rec.height,
                "has_gps": rec.gps_latitude is not None and rec.gps_longitude is not None,
                "error_message": rec.error_message,
            }
        elif ft.media_type == "video":
            rec = extractor.extract_video(p)
            if rec.metadata_status not in {"ok"}:
                any_issue = True
            meta_summary = {
                "tool": rec.tool_name,
                "tool_version": rec.tool_version,
                "metadata_status": rec.metadata_status,
                "retryable": rec.retryable,
                "captured_at_local": rec.captured_at_local,
                "captured_at_utc": rec.captured_at_utc,
                "timezone_status": rec.timezone_status,
                "duration_seconds": rec.duration_seconds,
                "video_codec": rec.video_codec,
                "audio_codec": rec.audio_codec,
                "width": rec.width,
                "height": rec.height,
                "frame_rate": rec.frame_rate,
                "pixel_format": rec.pixel_format,
                "color_space": rec.color_space,
                "rotation": rec.rotation,
                "error_message": rec.error_message,
            }
        else:
            meta_summary = {"metadata_status": "not_applicable"}

        st_after = os.stat(p, follow_symlinks=False)
        digest_after = sha256_file(p, chunk_size=cfg.hash_chunk_bytes)
        read_only_verified = (
            st_before.st_mtime_ns == st_after.st_mtime_ns
            and st_before.st_size == st_after.st_size
            and digest_before == digest_after
        )
        if not read_only_verified:
            any_issue = True

        results.append(
            {
                "file_name": p.name,
                "media_type": ft.media_type,
                "file_format": ft.file_format,
                "signature_ok": ft.signature_ok,
                "signature_note": ft.signature_note,
                "size_bytes": st_before.st_size,
                "sha256_prefix": digest_before[:16],
                "read_only_verified": read_only_verified,
                "metadata": meta_summary,
            }
        )

    if args.json:
        print(json.dumps({"results": results}, indent=2, ensure_ascii=False))
    else:
        for item in results:
            print(json.dumps(item, indent=2, ensure_ascii=False))
    return 2 if any_issue else 0


def _immich_cfg_from_args(args: argparse.Namespace) -> ImmichConnectionConfig:
    api_key = args.api_key or os.environ.get("IMMICH_API_KEY", "")
    cf_id = getattr(args, "cf_access_client_id", None) or os.environ.get("CF_ACCESS_CLIENT_ID")
    cf_secret = getattr(args, "cf_access_client_secret", None) or os.environ.get(
        "CF_ACCESS_CLIENT_SECRET"
    )
    return ImmichConnectionConfig(
        base_url=args.url,
        api_key=api_key,
        verify_tls=not bool(getattr(args, "insecure", False)),
        ca_bundle_path=getattr(args, "ca_bundle", None),
        cf_access_client_id=cf_id,
        cf_access_client_secret=cf_secret,
    )


def _cmd_immich_test(args: argparse.Namespace) -> int:
    res = test_immich_connection(_immich_cfg_from_args(args))
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"Immich read-only connection OK: v{res['version']} | user={res['user_name']} "
            f"| host={res['host']} | verify_tls={res['verify_tls']}"
        )
    return 0


def _cmd_immich_import(args: argparse.Namespace) -> int:
    cfg_app = _load_effective_config(args)
    im_cfg = _immich_cfg_from_args(args)
    staging_root = Path(args.staging).expanduser() if args.staging else cfg_app.staging_path
    eff_year = args.year if args.year and args.year > 0 else None
    if args.dry_run:
        prev = preview_immich_import(
            im_cfg,
            staging_root,
            label=args.label,
            year=eff_year,
            album_id=args.album_id,
            favorites_only=bool(args.favorites_only),
            include_videos=not bool(args.photos_only),
            include_album_tags=not bool(args.no_album_tags),
        )
        if args.json:
            print(json.dumps(prev, indent=2, ensure_ascii=False))
        else:
            print(
                f"Immich dry-run preview ({prev['source_root']} -> {prev['destination_root']}): "
                f"total={prev['files_total']} (photos={prev['photos_count']}, videos={prev['videos_count']}, "
                f"favorites={prev['favorites_count']}, est_size={_format_bytes(prev['bytes_total'])})"
            )
        return 0

    created = create_immich_staging_batch(
        cfg_app.database_path,
        im_cfg,
        staging_root,
        label=args.label,
        year=eff_year,
        album_id=args.album_id,
        favorites_only=bool(args.favorites_only),
        include_videos=not bool(args.photos_only),
        include_album_tags=not bool(args.no_album_tags),
    )
    res = execute_immich_staging_batch(cfg_app.database_path, int(created["batch_id"]), im_cfg)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"Immich staging batch #{res['id']} finished: status={res['status']} | "
            f"copied={res['files_copied']} | skipped={res['files_skipped']} | "
            f"collisions={res['collisions']} | errors={res['errors']}"
        )
    return 0 if res["status"] == "completed" else 2


def _cmd_immich_sync_metadata(args: argparse.Namespace) -> int:
    cfg_app = _load_effective_config(args)
    im_cfg = _immich_cfg_from_args(args)
    eff_year = args.year if args.year and args.year > 0 else None
    if args.dry_run:
        prev = preview_immich_import(
            im_cfg,
            cfg_app.staging_path,
            label=args.source_id,
            year=eff_year,
            album_id=args.album_id,
            favorites_only=bool(args.favorites_only),
            include_videos=not bool(args.photos_only),
            include_album_tags=not bool(args.no_albums),
        )
        if args.json:
            print(json.dumps(prev, indent=2, ensure_ascii=False))
        else:
            print(
                f"Immich metadata-only dry-run ({prev['source_root']}): "
                f"total={prev['files_total']} (photos={prev['photos_count']}, videos={prev['videos_count']}, "
                f"favorites={prev['favorites_count']}, media_bytes_to_download=0)"
            )
        return 0

    res = sync_immich_metadata_only(
        cfg_app.database_path,
        im_cfg,
        source_id=args.source_id,
        source_name=args.source_name,
        year=eff_year,
        album_id=args.album_id,
        favorites_only=bool(args.favorites_only),
        include_videos=not bool(args.photos_only),
        tag_favorites=not bool(args.no_favorites),
        tag_albums=not bool(args.no_albums),
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"Immich metadata-only sync #{res['scan_run_id']} completed (0 bytes media downloaded): "
            f"indexed={res['files_processed']} (photos={res['photos_indexed']}, videos={res['videos_indexed']}, "
            f"favorites={res['favorites_tagged']}, album_tags={res['album_tags_applied']})"
        )
    return 0


def _cmd_immich_sync_labels(args: argparse.Namespace) -> int:
    cfg_app = _load_effective_config(args)
    res = apply_immich_labels_for_batch(
        cfg_app.database_path,
        int(args.batch_id),
        tag_favorites=not bool(args.no_favorites),
        tag_albums=not bool(args.no_albums),
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(
            f"Immich labels synced for batch #{res['batch_id']}: matched={res['matched_assets']}, "
            f"favorites={res['favorites_tagged']}, album_tags={res['album_tags_applied']}, "
            f"unmatched={res['unmatched_assets']}"
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="photo-wrapped",
        description="Photography Wrapped 2026 — Local-first read-only photography inventory and analytics CLI.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config", help="Path to sources JSON config (default: config/sources.json)")
    parser.add_argument("--app-config", help="Path to optional app TOML config (default: config/app.toml)")
    parser.add_argument("--db", help="Override SQLite database path")
    parser.add_argument("-v", "--verbose", action="store_true", help="Enable verbose logging and full paths")

    subparsers = parser.add_subparsers(dest="command", required=True)

    p_init = subparsers.add_parser("init", help="Initialize or migrate the SQLite database")
    p_init.set_defaults(func=_cmd_init)

    p_doctor = subparsers.add_parser("doctor", help="Inspect macOS, Python, ExifTool, FFprobe, and DB health")
    p_doctor.add_argument("--json", action="store_true", help="Emit JSON output")
    p_doctor.set_defaults(func=_cmd_doctor)

    p_sources = subparsers.add_parser("sources", help="Inspect and validate configured media sources")
    sources_sub = p_sources.add_subparsers(dest="sources_command", required=True)
    p_s_list = sources_sub.add_parser("list", help="List configured sources")
    p_s_list.set_defaults(func=_cmd_sources_list)
    p_s_val = sources_sub.add_parser("validate", help="Validate source availability and read permissions")
    p_s_val.set_defaults(func=_cmd_sources_validate)

    p_import = subparsers.add_parser(
        "import-folder",
        help="Copy-only import from an export folder (iPhone / Google Takeout) into staging",
    )
    p_import.add_argument("source_dir", help="Source export folder to copy from (never modified)")
    p_import.add_argument("--label", required=True, help="Staging subfolder label (e.g., iPhone, GooglePhotos)")
    p_import.add_argument("--staging-dir", help="Override staging root directory")
    p_import.add_argument("--no-verify-sha256", action="store_true", help="Skip post-copy SHA-256 verification")
    p_import.add_argument("--no-record-db", action="store_true", help="Do not record this import run in SQLite")
    p_import.add_argument("--dry-run", action="store_true", help="Preview import without writing files")
    p_import.add_argument("--include-hidden", action="store_true", help="Include hidden files during import")
    p_import.set_defaults(func=_cmd_import_folder)

    p_imports = subparsers.add_parser("imports", help="Inspect staging import history")
    imports_sub = p_imports.add_subparsers(dest="imports_command", required=True)
    p_imp_list = imports_sub.add_parser("list", help="List recorded staging import runs")
    p_imp_list.add_argument("--limit", type=int, default=20, help="Maximum rows to display")
    p_imp_list.add_argument("--json", action="store_true", help="Emit JSON output")
    p_imp_list.set_defaults(func=_cmd_imports_list)

    p_relations = subparsers.add_parser(
        "relations", help="Build, inspect, and review RAW/JPEG, sidecar, Live Photo, and export relations"
    )
    rel_sub = p_relations.add_subparsers(dest="relations_command", required=True)
    p_rel_build = rel_sub.add_parser(
        "build", help="Discover asset relations and pair Google Takeout JSON sidecars"
    )
    p_rel_build.add_argument("--source", help="Limit relation discovery to a single source ID")
    p_rel_build.add_argument("--json", action="store_true", help="Emit JSON summary")
    p_rel_build.set_defaults(func=_cmd_relations_build)

    p_rel_list = rel_sub.add_parser("list", help="List asset relations")
    p_rel_list.add_argument("--type", choices=sorted(VALID_RELATION_TYPES), help="Filter by relation type")
    p_rel_list.add_argument("--status", choices=sorted(VALID_REVIEW_STATUSES), help="Filter by review status")
    p_rel_list.add_argument("--asset-id", type=int, help="Filter relations involving a specific asset ID")
    p_rel_list.add_argument("--limit", type=int, default=100, help="Maximum rows to display")
    p_rel_list.add_argument("--json", action="store_true", help="Emit JSON output")
    p_rel_list.set_defaults(func=_cmd_relations_list)

    p_rel_confirm = rel_sub.add_parser("confirm", help="Confirm a proposed asset relation")
    p_rel_confirm.add_argument("relation_id", type=int, help="Relation ID to confirm")
    p_rel_confirm.set_defaults(func=lambda a: _cmd_relations_review(a, status="confirmed"))

    p_rel_reject = rel_sub.add_parser("reject", help="Reject a proposed asset relation")
    p_rel_reject.add_argument("relation_id", type=int, help="Relation ID to reject")
    p_rel_reject.set_defaults(func=lambda a: _cmd_relations_review(a, status="rejected"))

    p_rel_link = rel_sub.add_parser("link", help="Manually link two assets with a user-confirmed relation")
    p_rel_link.add_argument("from_asset_id", type=int, help="Origin/source asset ID")
    p_rel_link.add_argument("to_asset_id", type=int, help="Target asset ID")
    p_rel_link.add_argument("--type", required=True, choices=sorted(VALID_RELATION_TYPES), help="Relation type")
    p_rel_link.add_argument("--reason", help="Optional note explaining this relation")
    p_rel_link.set_defaults(func=_cmd_relations_link)

    p_review = subparsers.add_parser("review", help="Manual overrides and metadata provenance inspection")
    review_sub = p_review.add_subparsers(dest="review_command", required=True)

    p_ov = review_sub.add_parser("override", help="Manage manual asset classification/timestamp/GPS overrides")
    ov_sub = p_ov.add_subparsers(dest="override_command", required=True)

    p_ov_set = ov_sub.add_parser("set", help="Set or update a manual override for an asset")
    p_ov_set.add_argument("asset_id", type=int, help="Asset ID to override")
    p_ov_set.add_argument("--role", choices=sorted(VALID_ASSET_ROLES), help="Override asset_role")
    p_ov_set.add_argument("--edit-status", choices=sorted(VALID_EDIT_STATUSES), help="Override edit_status")
    p_ov_set.add_argument("--captured-at", help="Override capture timestamp (ISO-8601)")
    gps_grp = p_ov_set.add_mutually_exclusive_group()
    gps_grp.add_argument("--hide-gps", action="store_true", help="Exclude this asset's GPS from all exports")
    gps_grp.add_argument("--show-gps", action="store_true", help="Allow this asset's GPS when exports opt in")
    p_ov_set.add_argument("--reason", help="Audit note for this override")
    p_ov_set.set_defaults(func=_cmd_override_set)

    p_ov_list = ov_sub.add_parser("list", help="List active manual overrides")
    p_ov_list.add_argument("--json", action="store_true", help="Emit JSON output")
    p_ov_list.set_defaults(func=_cmd_override_list)

    p_ov_clear = ov_sub.add_parser("clear", help="Clear a manual override")
    p_ov_clear.add_argument("asset_id", type=int, help="Asset ID to clear override for")
    p_ov_clear.add_argument("--reason", help="Audit note for clearing override")
    p_ov_clear.set_defaults(func=_cmd_override_clear)

    p_prov = review_sub.add_parser("provenance", help="Inspect metadata provenance entries for an asset")
    p_prov.add_argument("asset_id", type=int, help="Asset ID to inspect")
    p_prov.add_argument("--json", action="store_true", help="Emit JSON output")
    p_prov.set_defaults(func=_cmd_provenance_show)

    p_scan = subparsers.add_parser("scan", help="Read-only scan of configured sources into SQLite")
    p_scan.add_argument("--source", help="Scan only a specific source ID")
    p_scan.add_argument("--verify-hashes", action="store_true", help="Re-hash all files even if size and mtime match")
    p_scan.add_argument("--retry-errors", action="store_true", help="Retry retryable metadata extraction errors")
    p_scan.add_argument("--dry-run", action="store_true", help="Preview file counts and size without writing DB")
    p_scan.set_defaults(func=_cmd_scan)

    p_status = subparsers.add_parser("status", help="Show database status and recent scan runs")
    p_status.set_defaults(func=_cmd_status)

    p_stats = subparsers.add_parser("stats", help="Display SQLite-backed inventory and coverage statistics")
    p_stats.add_argument("--json", action="store_true", help="Emit full versioned analytics snapshot as JSON")
    p_stats.set_defaults(func=_cmd_stats)

    p_analytics = subparsers.add_parser(
        "analytics", help="Compute full annual timeline, equipment, location, and data-quality analytics"
    )
    p_analytics.add_argument("--year", type=int, help="Filter timeline/equipment/locations to a specific year (e.g., 2026)")
    p_analytics.add_argument("--gps-grid-deg", type=float, default=0.1, help="Coarse GPS grid size in degrees (default: 0.1)")
    p_analytics.add_argument("--output", help="Optional path to write versioned analytics JSON snapshot")
    p_analytics.add_argument("--json", action="store_true", help="Print full analytics snapshot as JSON")
    p_analytics.set_defaults(func=_cmd_analytics)

    p_export = subparsers.add_parser("export", help="Export inventory or analytics summary (privacy-safe defaults)")
    p_export.add_argument(
        "--format",
        required=True,
        choices=["csv", "json", "summary", "analytics"],
        help="Export format",
    )
    p_export.add_argument("--output", help="Destination output file path")
    p_export.add_argument("--year", type=int, help="Optional year filter for --format analytics")
    p_export.add_argument("--gps-grid-deg", type=float, default=0.1, help="Coarse GPS grid size for --format analytics")
    p_export.add_argument("--include-gps", action="store_true", help="Explicitly include GPS coordinates")
    p_export.add_argument("--include-missing", action="store_true", help="Include unavailable/missing file locations")
    p_export.set_defaults(func=_cmd_export)

    p_backup = subparsers.add_parser("backup", help="Create an integrity-verified online SQLite backup")
    p_backup.add_argument("--dest", help="Override backup directory")
    p_backup.add_argument("--keep", type=int, help="Keep only the newest N backups")
    p_backup.set_defaults(func=_cmd_backup)

    p_restore = subparsers.add_parser(
        "restore", help="Integrity-check and safely restore SQLite database from a backup"
    )
    p_restore.add_argument("backup_file", help="Path to backup .db file to restore from")
    p_restore.set_defaults(func=_cmd_restore)

    # Phase 7: PDF Annual Report
    p_pdf = subparsers.add_parser("pdf-build", help="Generate Traditional Chinese A4 PDF annual report")
    p_pdf.add_argument("--year", type=int)
    p_pdf.add_argument("--title")
    p_pdf.add_argument("--closing-note", help="Custom closing paragraph text")
    p_pdf.add_argument("--closing-note-file", help="Path to UTF-8 text file for closing note")
    p_pdf.add_argument("--output", help="Destination PDF file path")
    p_pdf.add_argument("--cache-dir", help="Override thumbnail cache directory")
    p_pdf.add_argument("--gps-grid-deg", type=float, default=0.1)
    p_pdf.add_argument("--keep-html", action="store_true", help="Also save intermediate print HTML beside PDF")
    p_pdf.set_defaults(func=_cmd_pdf_build)

    # Phase 8: Annual Video Builder
    p_vid = subparsers.add_parser("video-build", help="Render Annual Wrapped MP4 video via FFmpeg")
    p_vid.add_argument("collection", help="Curated collection slug or ID")
    p_vid.add_argument("--year", type=int)
    p_vid.add_argument("--title")
    p_vid.add_argument("--output", help="Destination MP4 file path")
    p_vid.add_argument("--aspect", choices=sorted(ASPECT_DIMENSIONS), default="16:9")
    p_vid.add_argument("--fps", type=int, choices=sorted(VALID_FPS), default=24)
    p_vid.add_argument("--photo-duration", type=float, default=3.0)
    p_vid.add_argument("--card-duration", type=float, default=2.5)
    p_vid.add_argument("--max-clip-duration", type=float, default=6.0)
    p_vid.add_argument("--fade-duration", type=float, default=0.4)
    p_vid.add_argument("--no-ken-burns", action="store_true")
    p_vid.add_argument("--no-month-chapters", action="store_true")
    p_vid.add_argument("--preview", action="store_true", help="Render fast low-resolution preview first")
    p_vid.add_argument("--audio", help="Optional user-licensed audio track file (.mp3/.m4a/.wav)")
    p_vid.set_defaults(func=_cmd_video_build)

    # Phase 5: Labels
    p_labels = subparsers.add_parser("labels", help="Create and apply manual labels to assets")
    lbl_sub = p_labels.add_subparsers(dest="labels_command", required=True)
    p_lbl_create = lbl_sub.add_parser("create", help="Create a label")
    p_lbl_create.add_argument("name", help="Label name")
    p_lbl_create.add_argument("--category", default="general", choices=sorted(VALID_LABEL_CATEGORIES))
    p_lbl_create.add_argument("--color", help="Optional color tag")
    p_lbl_create.set_defaults(func=_cmd_labels_create)

    p_lbl_list = lbl_sub.add_parser("list", help="List all labels")
    p_lbl_list.add_argument("--json", action="store_true")
    p_lbl_list.set_defaults(func=_cmd_labels_list)

    p_lbl_tag = lbl_sub.add_parser("tag", help="Attach a label to an asset")
    p_lbl_tag.add_argument("asset_id", type=int)
    p_lbl_tag.add_argument("label")
    p_lbl_tag.add_argument("--category", default="general", choices=sorted(VALID_LABEL_CATEGORIES))
    p_lbl_tag.set_defaults(func=_cmd_labels_tag)

    p_lbl_untag = lbl_sub.add_parser("untag", help="Remove a label from an asset")
    p_lbl_untag.add_argument("asset_id", type=int)
    p_lbl_untag.add_argument("label")
    p_lbl_untag.set_defaults(func=_cmd_labels_untag)

    # Phase 5: Curated Photo Collections
    p_cols = subparsers.add_parser("collections", help="Manage and export curated photo collections")
    col_sub = p_cols.add_subparsers(dest="collections_command", required=True)
    p_c_create = col_sub.add_parser("create", help="Create a curated collection")
    p_c_create.add_argument("slug", help="Unique slug (e.g., best-2026)")
    p_c_create.add_argument("--title", required=True, help="Display title")
    p_c_create.add_argument("--year", type=int)
    p_c_create.add_argument("--description")
    p_c_create.set_defaults(func=_cmd_collections_create)

    p_c_list = col_sub.add_parser("list", help="List curated collections")
    p_c_list.add_argument("--json", action="store_true")
    p_c_list.set_defaults(func=_cmd_collections_list)

    p_c_show = col_sub.add_parser("show", help="Show items in a collection")
    p_c_show.add_argument("collection", help="Collection slug or ID")
    p_c_show.add_argument("--json", action="store_true")
    p_c_show.set_defaults(func=_cmd_collections_show)

    p_c_add = col_sub.add_parser("add", help="Add an asset to a collection")
    p_c_add.add_argument("collection", help="Collection slug or ID")
    p_c_add.add_argument("asset_id", type=int)
    p_c_add.add_argument("--title")
    p_c_add.add_argument("--caption")
    p_c_add.add_argument("--display-date")
    p_c_add.add_argument("--display-location")
    p_c_add.add_argument("--show-location", action="store_true", help="Include display_location (hidden by default)")
    p_c_add.add_argument("--exclude-pdf", action="store_true")
    p_c_add.add_argument("--exclude-video", action="store_true")
    p_c_add.set_defaults(func=_cmd_collections_add)

    p_c_rm = col_sub.add_parser("remove", help="Remove an asset from a collection")
    p_c_rm.add_argument("collection")
    p_c_rm.add_argument("asset_id", type=int)
    p_c_rm.set_defaults(func=_cmd_collections_remove)

    p_c_reorder = col_sub.add_parser("reorder", help="Reorder asset IDs in a collection")
    p_c_reorder.add_argument("collection")
    p_c_reorder.add_argument("asset_ids", nargs="+", type=int)
    p_c_reorder.set_defaults(func=_cmd_collections_reorder)

    p_c_cover = col_sub.add_parser("cover", help="Set cover asset for a collection")
    p_c_cover.add_argument("collection")
    p_c_cover.add_argument("asset_id", type=int)
    p_c_cover.set_defaults(func=_cmd_collections_cover)

    p_c_exp = col_sub.add_parser("export", help="Copy-only export of curated collection photos + manifest")
    p_c_exp.add_argument("collection", help="Collection slug or ID")
    p_c_exp.add_argument("--output", help="Destination export folder")
    p_c_exp.add_argument("--mode", choices=["original", "resized"], default="original")
    p_c_exp.add_argument("--max-edge", type=int, default=2048)
    p_c_exp.set_defaults(func=_cmd_collections_export)

    # Phase 5: Thumbnails cache
    p_thumbs = subparsers.add_parser("thumbnails", help="Generate cached thumbnails/posters in app cache")
    th_sub = p_thumbs.add_subparsers(dest="thumbnails_command", required=True)
    p_th_gen = th_sub.add_parser("generate", help="Generate thumbnails into app cache (never writes to sources)")
    p_th_gen.add_argument("--cache-dir", help="Override thumbnail cache directory")
    p_th_gen.add_argument("--limit", type=int)
    p_th_gen.add_argument("--photos-only", action="store_true")
    p_th_gen.add_argument("--force", action="store_true")
    p_th_gen.set_defaults(func=_cmd_thumbnails_generate)

    # Phase 5 & 6: Local-only Asset Browser & Interactive Web Wrapped
    p_web = subparsers.add_parser("web-build", help="Export offline Interactive Web Wrapped HTML bundle")
    p_web.add_argument("--year", type=int)
    p_web.add_argument("--title")
    p_web.add_argument("--subtitle")
    p_web.add_argument("--output", help="Destination directory for static web bundle")
    p_web.add_argument("--cache-dir", help="Override thumbnail cache directory")
    p_web.add_argument("--gps-grid-deg", type=float, default=0.1)
    p_web.set_defaults(func=_cmd_web_build)

    p_serve = subparsers.add_parser(
        "serve", help="Run localhost-only Asset Browser & live Interactive Web Wrapped server"
    )
    p_serve.add_argument("--host", default="127.0.0.1", help="Loopback bind host (127.0.0.1 / localhost only)")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--year", type=int)
    p_serve.add_argument("--cache-dir", help="Override thumbnail cache directory")
    p_serve.set_defaults(func=_cmd_serve)

    p_exps = subparsers.add_parser("exports", help="Inspect export_runs audit history")
    exps_sub = p_exps.add_subparsers(dest="exports_command", required=True)
    p_exps_list = exps_sub.add_parser("list", help="List recent export runs")
    p_exps_list.add_argument("--type", choices=sorted(VALID_EXPORT_TYPES))
    p_exps_list.add_argument("--limit", type=int, default=20)
    p_exps_list.add_argument("--json", action="store_true")
    p_exps_list.set_defaults(func=_cmd_exports_list)

    p_val = subparsers.add_parser(
        "validate-media",
        help="Read-only ExifTool/FFprobe metadata check on real media files without writing to DB",
    )
    p_val.add_argument("paths", nargs="+", help="One or more real media files (RAF, JPEG, MOV, etc.)")
    p_val.add_argument("--json", action="store_true", help="Emit JSON output")
    p_val.set_defaults(func=_cmd_validate_media)

    # Immich Read-Only API -> Staging commands
    p_imm = subparsers.add_parser(
        "immich",
        help="Read-only Immich server import (supports Tailscale, self-signed HTTPS, Cloudflare proxy)",
    )
    imm_sub = p_imm.add_subparsers(dest="immich_command", required=True)

    def _add_immich_conn_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--url", required=True, help="Immich server URL (e.g. https://immich.example.com)")
        sp.add_argument("--api-key", help="Immich read-only API key (or set IMMICH_API_KEY env var)")
        sp.add_argument("--insecure", action="store_true", help="Allow self-signed HTTPS certificates")
        sp.add_argument("--ca-bundle", help="Optional custom CA certificate .pem file")
        sp.add_argument("--cf-access-client-id", help="Optional Cloudflare Access Client ID")
        sp.add_argument("--cf-access-client-secret", help="Optional Cloudflare Access Client Secret")

    p_im_test = imm_sub.add_parser("test", help="Test read-only connection to Immich server")
    _add_immich_conn_args(p_im_test)
    p_im_test.add_argument("--json", action="store_true")
    p_im_test.set_defaults(func=_cmd_immich_test)

    p_im_imp = imm_sub.add_parser("import", help="Copy-only download of originals from Immich into staging")
    _add_immich_conn_args(p_im_imp)
    p_im_imp.add_argument("--label", default="Immich_2026", help="Staging subfolder label")
    p_im_imp.add_argument("--year", type=int, default=2026, help="Filter assets by year (omit or 0 for all)")
    p_im_imp.add_argument("--album-id", help="Optional single Immich album ID")
    p_im_imp.add_argument("--favorites-only", action="store_true")
    p_im_imp.add_argument("--photos-only", action="store_true")
    p_im_imp.add_argument("--no-album-tags", action="store_true")
    p_im_imp.add_argument("--staging", help="Override staging root directory")
    p_im_imp.add_argument("--dry-run", action="store_true", help="Read-only preview without downloading")
    p_im_imp.add_argument("--json", action="store_true")
    p_im_imp.set_defaults(func=_cmd_immich_import)

    p_im_meta = imm_sub.add_parser(
        "sync-metadata",
        help="Zero-copy read-only metadata & EXIF sync directly from Immich into SQLite (downloads 0 media bytes)",
    )
    _add_immich_conn_args(p_im_meta)
    p_im_meta.add_argument("--source-id", default="immich-2026", help="Source ID recorded in SQLite")
    p_im_meta.add_argument("--source-name", help="Display name recorded in SQLite")
    p_im_meta.add_argument("--year", type=int, default=2026, help="Filter assets by year (0 for all)")
    p_im_meta.add_argument("--album-id", help="Optional single Immich album ID")
    p_im_meta.add_argument("--favorites-only", action="store_true")
    p_im_meta.add_argument("--photos-only", action="store_true")
    p_im_meta.add_argument("--no-favorites", action="store_true")
    p_im_meta.add_argument("--no-albums", action="store_true")
    p_im_meta.add_argument("--dry-run", action="store_true")
    p_im_meta.add_argument("--json", action="store_true")
    p_im_meta.set_defaults(func=_cmd_immich_sync_metadata)

    p_im_lbl = imm_sub.add_parser("sync-labels", help="Apply Immich Favorites & Album names to scanned assets")
    p_im_lbl.add_argument("batch_id", type=int, help="Immich staging batch ID")
    p_im_lbl.add_argument("--no-favorites", action="store_true")
    p_im_lbl.add_argument("--no-albums", action="store_true")
    p_im_lbl.add_argument("--json", action="store_true")
    p_im_lbl.set_defaults(func=_cmd_immich_sync_labels)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(verbose=bool(args.verbose))
    try:
        return int(args.func(args))
    except (
        ConfigError,
        ImportSafetyError,
        ImmichClientError,
        MigrationError,
        BackupError,
        ThumbnailSafetyError,
        PdfRenderError,
        VideoRenderError,
        ValueError,
    ) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted by user.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
