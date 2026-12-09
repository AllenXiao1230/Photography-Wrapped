"""Background worker process entrypoint for Immich Read-Only API -> Local Staging downloads."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.ingestion.immich_client import ImmichConnectionConfig
from photography_wrapped.services.immich_service import (
    execute_immich_staging_batch,
    sync_immich_metadata_only,
)
from photography_wrapped.workers.job_control import JobController, JobEvent


def run_immich_staging_worker(
    db_path_str: str,
    batch_id: int,
    config_dict: dict[str, Any],
    *,
    retry_errors: bool = False,
    event_queue: Any = None,
    pause_event: Any = None,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """Execute or resume an Immich staging download batch inside an isolated worker process."""
    cfg = ImmichConnectionConfig.from_dict(config_dict)

    def _emit(ev: JobEvent) -> None:
        if event_queue is not None:
            event_queue.put(ev)

    ctrl = JobController(
        pause_event=pause_event,
        cancel_event=cancel_event,
        event_callback=_emit,
    )
    return execute_immich_staging_batch(
        Path(db_path_str),
        batch_id,
        cfg,
        retry_errors=retry_errors,
        control=ctrl,
    )


def run_immich_metadata_sync_worker(
    db_path_str: str,
    config_dict: dict[str, Any],
    *,
    source_id: str = "immich-2026",
    source_name: str | None = None,
    year: int | None = 2026,
    album_id: str | None = None,
    favorites_only: bool = False,
    include_videos: bool = True,
    tag_favorites: bool = True,
    tag_albums: bool = True,
    event_queue: Any = None,
    pause_event: Any = None,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """Zero-copy read-only Immich Metadata & EXIF sync worker (downloads 0 media bytes)."""
    cfg = ImmichConnectionConfig.from_dict(config_dict)

    def _emit(ev: JobEvent) -> None:
        if event_queue is not None:
            event_queue.put(ev)

    ctrl = JobController(
        pause_event=pause_event,
        cancel_event=cancel_event,
        event_callback=_emit,
    )
    return sync_immich_metadata_only(
        Path(db_path_str),
        cfg,
        source_id=source_id,
        source_name=source_name,
        year=year,
        album_id=album_id,
        favorites_only=favorites_only,
        include_videos=include_videos,
        tag_favorites=tag_favorites,
        tag_albums=tag_albums,
        control=ctrl,
    )
