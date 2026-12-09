"""Background worker process entrypoint for Immich Read-Only API -> Local Staging downloads."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.ingestion.immich_client import ImmichConnectionConfig
from photography_wrapped.services.immich_service import execute_immich_staging_batch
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
