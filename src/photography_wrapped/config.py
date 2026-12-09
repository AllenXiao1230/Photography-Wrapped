"""Configuration loading and strict Source Registry validation."""

from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path
from typing import Any

from photography_wrapped.models import (
    VALID_SOURCE_TYPES,
    AppConfig,
    SourceConfig,
    SourceValidationResult,
)

DEFAULT_DATABASE_PATH = "~/Library/Application Support/PhotographyWrapped/photography.db"
DEFAULT_STAGING_PATH = "~/Pictures/PhotographyWrapped-Staging"
DEFAULT_OUTPUT_PATH = "./outputs"
DEFAULT_BACKUP_PATH = "~/Library/Application Support/PhotographyWrapped/backups"
DEFAULT_LOG_PATH = "~/Library/Logs/PhotographyWrapped"

PLACEHOLDER_MARKER = "REPLACE_WITH_REAL_VOLUME"
SOURCE_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class ConfigError(ValueError):
    """Raised when configuration violates schema or safety invariants."""


def _resolve_path(raw: str, *, base_dir: Path) -> Path:
    expanded = Path(os.path.expandvars(raw)).expanduser()
    if expanded.is_absolute():
        return expanded
    return (base_dir / expanded).resolve()


def _load_toml_if_exists(path: Path | None) -> dict[str, Any]:
    if path is None or not path.exists():
        return {}
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    if not isinstance(data, dict):
        raise ConfigError(f"Invalid TOML root in {path}")
    return data


def _parse_source(raw: dict[str, Any], *, base_dir: Path) -> SourceConfig:
    if not isinstance(raw, dict):
        raise ConfigError("Each source entry must be a JSON object.")

    source_id = str(raw.get("id", "")).strip()
    if not source_id or not SOURCE_ID_PATTERN.match(source_id):
        raise ConfigError(
            f"Invalid source id {source_id!r}: must match {SOURCE_ID_PATTERN.pattern}."
        )

    name = str(raw.get("name", "")).strip()
    if not name:
        raise ConfigError(f"Source {source_id!r} must have a non-empty name.")

    source_type = str(raw.get("type", "")).strip()
    if source_type not in VALID_SOURCE_TYPES:
        raise ConfigError(
            f"Source {source_id!r} has invalid type {source_type!r}. "
            f"Allowed: {sorted(VALID_SOURCE_TYPES)}."
        )

    configured_path = str(raw.get("path", "")).strip()
    if not configured_path:
        raise ConfigError(f"Source {source_id!r} must define a path.")

    enabled = bool(raw.get("enabled", False))
    read_only = raw.get("read_only", True)
    if read_only is not True:
        raise ConfigError(
            f"Safety violation for source {source_id!r}: read_only must be true."
        )

    follow_symlinks = raw.get("follow_symlinks", False)
    if follow_symlinks is not False:
        raise ConfigError(
            f"Safety violation for source {source_id!r}: follow_symlinks must be false."
        )

    include_hidden = bool(raw.get("include_hidden", False))
    resolved = _resolve_path(configured_path, base_dir=base_dir)

    return SourceConfig(
        id=source_id,
        name=name,
        source_type=source_type,
        configured_path=configured_path,
        resolved_path=resolved,
        enabled=enabled,
        read_only=True,
        include_hidden=include_hidden,
        follow_symlinks=False,
    )


def load_config(
    sources_path: Path | None = None,
    *,
    app_toml_path: Path | None = None,
    base_dir: Path | None = None,
) -> AppConfig:
    """Load application and source registry configuration."""
    effective_base = (base_dir or Path.cwd()).resolve()
    toml_data = _load_toml_if_exists(app_toml_path)

    sources_data: dict[str, Any] = {}
    if sources_path is not None:
        if not sources_path.exists():
            raise ConfigError(f"Sources configuration file not found: {sources_path}")
        try:
            sources_data = json.loads(sources_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"Invalid JSON in {sources_path}: {exc}") from exc
        if not isinstance(sources_data, dict):
            raise ConfigError("Sources configuration root must be a JSON object.")

    paths_section = toml_data.get("paths", {})
    scanner_section = toml_data.get("scanner", {})
    tools_section = toml_data.get("tools", {})
    backup_section = toml_data.get("backup", {})
    privacy_section = toml_data.get("privacy", {})

    db_raw = str(
        sources_data.get("database_path")
        or paths_section.get("database_path")
        or DEFAULT_DATABASE_PATH
    )
    staging_raw = str(
        sources_data.get("staging_path")
        or paths_section.get("staging_path")
        or DEFAULT_STAGING_PATH
    )
    output_raw = str(
        sources_data.get("output_path")
        or paths_section.get("output_path")
        or DEFAULT_OUTPUT_PATH
    )
    backup_raw = str(
        sources_data.get("backup_path")
        or paths_section.get("backup_path")
        or DEFAULT_BACKUP_PATH
    )
    log_raw = str(
        sources_data.get("log_path")
        or paths_section.get("log_path")
        or DEFAULT_LOG_PATH
    )

    raw_sources = sources_data.get("sources", [])
    if not isinstance(raw_sources, list):
        raise ConfigError("'sources' must be a JSON list.")

    parsed_sources: list[SourceConfig] = []
    seen_ids: set[str] = set()
    for item in raw_sources:
        source = _parse_source(item, base_dir=effective_base)
        if source.id in seen_ids:
            raise ConfigError(f"Duplicate source id detected: {source.id!r}")
        seen_ids.add(source.id)
        parsed_sources.append(source)

    exiftool_path = str(tools_section.get("exiftool_path", "")).strip() or None
    ffprobe_path = str(tools_section.get("ffprobe_path", "")).strip() or None

    return AppConfig(
        database_path=_resolve_path(db_raw, base_dir=effective_base),
        staging_path=_resolve_path(staging_raw, base_dir=effective_base),
        output_path=_resolve_path(output_raw, base_dir=effective_base),
        backup_path=_resolve_path(backup_raw, base_dir=effective_base),
        log_path=_resolve_path(log_raw, base_dir=effective_base),
        sources=tuple(parsed_sources),
        hash_chunk_bytes=int(scanner_section.get("hash_chunk_bytes", 1024 * 1024)),
        exiftool_timeout_seconds=int(scanner_section.get("exiftool_timeout_seconds", 30)),
        ffprobe_timeout_seconds=int(scanner_section.get("ffprobe_timeout_seconds", 60)),
        commit_batch_size=max(1, int(scanner_section.get("commit_batch_size", 100))),
        exiftool_path=exiftool_path,
        ffprobe_path=ffprobe_path,
        backup_keep_last=max(1, int(backup_section.get("keep_last", 10))),
        backup_before_migration=bool(backup_section.get("backup_before_migration", True)),
        include_gps_in_exports=bool(privacy_section.get("include_gps_in_exports", False)),
        include_serial_numbers_in_exports=bool(
            privacy_section.get("include_serial_numbers_in_exports", False)
        ),
        reverse_geocoding_enabled=bool(privacy_section.get("reverse_geocoding_enabled", False)),
    )


def validate_source(source: SourceConfig) -> SourceValidationResult:
    """Validate source availability and readability without modifying anything."""
    warnings: list[str] = []
    errors: list[str] = []

    is_placeholder = PLACEHOLDER_MARKER in source.configured_path
    if is_placeholder:
        msg = "Source path still contains placeholder marker REPLACE_WITH_REAL_VOLUME."
        if source.enabled:
            errors.append(msg)
        else:
            warnings.append(msg)

    available = False
    readable = False

    if not is_placeholder:
        path = source.resolved_path
        if not path.exists():
            msg = "Source path does not exist or volume is not mounted."
            if source.enabled:
                errors.append(msg)
            else:
                warnings.append(msg)
        elif not path.is_dir():
            errors.append("Source path exists but is not a directory.")
        else:
            available = True
            try:
                with os.scandir(path) as it:
                    next(it, None)
                readable = True
            except PermissionError:
                errors.append("Source directory is not readable (permission denied).")
            except OSError as exc:
                errors.append(f"Unable to read source directory: {exc}")

    return SourceValidationResult(
        source_id=source.id,
        name=source.name,
        source_type=source.source_type,
        enabled=source.enabled,
        available=available,
        readable=readable,
        is_placeholder=is_placeholder,
        warnings=tuple(warnings),
        errors=tuple(errors),
    )


def validate_sources(sources: tuple[SourceConfig, ...]) -> list[SourceValidationResult]:
    """Validate all configured sources."""
    return [validate_source(source) for source in sources]
