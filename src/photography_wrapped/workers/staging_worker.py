"""Background worker process entrypoint for copy-only Import Staging batches."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.services.staging_service import execute_staging_batch
from photography_wrapped.workers.job_control import JobController, JobEvent


def run_staging_worker(
    db_path_str: str,
    batch_id: int,
    *,
    event_queue: Any = None,
    pause_event: Any = None,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """Execute or resume a staging copy batch inside an isolated worker process."""
    def _emit(ev: JobEvent) -> None:
        if event_queue is not None:
            event_queue.put(ev)

    ctrl = JobController(
        pause_event=pause_event,
        cancel_event=cancel_event,
        event_callback=_emit,
    )
    return execute_staging_batch(Path(db_path_str), batch_id, control=ctrl)
