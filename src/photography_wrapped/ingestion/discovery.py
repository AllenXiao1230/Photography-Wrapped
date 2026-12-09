"""Read-only, symlink-safe streaming file discovery."""

from __future__ import annotations

import os
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator

from photography_wrapped.models import DiscoveredFile
from photography_wrapped.scanner.file_types import (
    detect_file_type_by_name,
    normalize_extension,
)

DEFAULT_EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".cache",
        ".Spotlight-V100",
        ".Trashes",
        ".fseventsd",
        ".TemporaryItems",
    }
)

ALWAYS_EXCLUDED_FILES = frozenset({".DS_Store", "Thumbs.db"})


def is_import_manifest_name(file_name: str) -> bool:
    """Return True if filename is an internal staging importer manifest."""
    lower = file_name.lower()
    if not lower.endswith(".json"):
        return False
    return (
        lower == "import_manifest.json"
        or lower.startswith("import_manifest_")
        or lower.startswith(".photography_wrapped_manifest")
    )


def _is_within_root(candidate_real: Path, root_real: Path) -> bool:
    try:
        candidate_real.relative_to(root_real)
        return True
    except ValueError:
        return False


def _to_posix_relative(path: Path, root: Path) -> str:
    rel = os.path.relpath(str(path), str(root))
    return rel.replace(os.sep, "/")


@dataclass(frozen=True)
class DiscoveryIssue:
    relative_path: str
    error_type: str
    message: str
    retryable: bool = True


@dataclass
class DiscoveryState:
    skipped_symlinks: int = 0
    skipped_hidden: int = 0
    skipped_manifests: int = 0
    skipped_unsupported: int = 0
    incomplete: bool = False
    issues: list[DiscoveryIssue] = field(default_factory=list)


def iter_discovered_files(
    source_root: Path,
    *,
    include_hidden: bool = False,
    supported_only: bool = True,
    extra_excluded_dirs: frozenset[str] = frozenset(),
    excluded_paths: frozenset[Path] = frozenset(),
    state: DiscoveryState | None = None,
) -> Iterator[DiscoveredFile]:
    """Stream discovered files under source_root without following symlinks.

    Safety invariants:
    - Strictly read-only (uses os.scandir only).
    - Never follows symlinks (file or directory) and verifies resolved containment.
    - Excludes internal directories, AppleDouble (._*) files, and import manifests.
    - Never crashes the whole traversal on a single unreadable subdirectory; records
      a DiscoveryIssue and sets state.incomplete = True.
    """
    tracker = state if state is not None else DiscoveryState()
    root_real = source_root.resolve(strict=True)
    excluded_dirs = DEFAULT_EXCLUDED_DIRS | extra_excluded_dirs
    excluded_real_paths = frozenset(p.expanduser().resolve() for p in excluded_paths)

    queue: deque[Path] = deque([root_real])

    while queue:
        current_dir = queue.popleft()
        try:
            with os.scandir(current_dir) as it:
                entries = sorted(it, key=lambda e: e.name)
        except PermissionError as exc:
            tracker.incomplete = True
            rel = "." if current_dir == root_real else _to_posix_relative(current_dir, root_real)
            tracker.issues.append(
                DiscoveryIssue(
                    relative_path=rel,
                    error_type="permission_denied",
                    message=f"Directory unreadable: {exc.strerror or exc}",
                    retryable=True,
                )
            )
            continue
        except OSError as exc:
            tracker.incomplete = True
            rel = "." if current_dir == root_real else _to_posix_relative(current_dir, root_real)
            tracker.issues.append(
                DiscoveryIssue(
                    relative_path=rel,
                    error_type="io_error",
                    message=f"Directory scan error: {exc}",
                    retryable=True,
                )
            )
            continue

        for entry in entries:
            name = entry.name

            # Always check symlink BEFORE is_dir / is_file.
            try:
                if entry.is_symlink():
                    tracker.skipped_symlinks += 1
                    continue
            except OSError as exc:
                tracker.incomplete = True
                rel = _to_posix_relative(Path(entry.path), root_real)
                tracker.issues.append(
                    DiscoveryIssue(
                        relative_path=rel,
                        error_type="io_error",
                        message=f"Symlink check failed: {exc}",
                        retryable=True,
                    )
                )
                continue

            # Exclude macOS junk / AppleDouble resource forks unconditionally.
            if name in ALWAYS_EXCLUDED_FILES or name.startswith("._"):
                tracker.skipped_hidden += 1
                continue

            if not include_hidden and name.startswith("."):
                tracker.skipped_hidden += 1
                continue

            entry_path = Path(entry.path)
            try:
                resolved_entry = entry_path.resolve(strict=True)
            except OSError as exc:
                rel = _to_posix_relative(entry_path, root_real)
                tracker.issues.append(
                    DiscoveryIssue(
                        relative_path=rel,
                        error_type="io_error",
                        message=f"Unable to resolve entry path: {exc}",
                        retryable=True,
                    )
                )
                continue

            if not _is_within_root(resolved_entry, root_real):
                tracker.skipped_symlinks += 1
                continue

            try:
                is_dir = entry.is_dir(follow_symlinks=False)
                is_file = entry.is_file(follow_symlinks=False)
            except OSError as exc:
                rel = _to_posix_relative(entry_path, root_real)
                tracker.issues.append(
                    DiscoveryIssue(
                        relative_path=rel,
                        error_type="io_error",
                        message=f"Unable to stat entry type: {exc}",
                        retryable=True,
                    )
                )
                continue

            if is_dir:
                if name in excluded_dirs or resolved_entry in excluded_real_paths:
                    continue
                queue.append(resolved_entry)
                continue

            if not is_file:
                continue

            if is_import_manifest_name(name):
                tracker.skipped_manifests += 1
                continue

            if supported_only:
                ft = detect_file_type_by_name(name)
                if not ft.is_supported:
                    tracker.skipped_unsupported += 1
                    continue

            yield DiscoveredFile(
                relative_path=_to_posix_relative(resolved_entry, root_real),
                absolute_path=resolved_entry,
                file_name=name,
                extension=normalize_extension(name),
            )
