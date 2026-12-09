"""Background worker process entrypoint for read-only scanning (isolated SQLite connection)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.scanner.metadata import MetadataExtractor
from photography_wrapped.scanner.relations import build_relations
from photography_wrapped.scanner.scanner import scan_source
from photography_wrapped.services.sources_service import get_source_config
from photography_wrapped.workers.job_control import JobController, JobEvent


def run_scan_worker(
    db_path_str: str,
    source_ids: list[str],
    *,
    verify_hashes: bool = False,
    retry_errors: bool = False,
    resume_scan_run_id: int | None = None,
    run_relations_after: bool = True,
    event_queue: Any = None,
    pause_event: Any = None,
    cancel_event: Any = None,
) -> list[dict[str, Any]]:
    """Execute one or more read-only source scans in an isolated worker process."""
    db_path = Path(db_path_str)

    def _emit(ev: JobEvent) -> None:
        if event_queue is not None:
            event_queue.put(ev)

    ctrl = JobController(
        pause_event=pause_event,
        cancel_event=cancel_event,
        event_callback=_emit,
    )
    extractor = MetadataExtractor()
    results: list[dict[str, Any]] = []

    for idx, sid in enumerate(source_ids):
        if ctrl.is_cancelled() or ctrl.is_paused():
            break
        source = get_source_config(db_path, sid)
        res = scan_source(
            db_path,
            source,
            extractor=extractor,
            verify_hashes=verify_hashes,
            retry_errors=retry_errors,
            control=ctrl,
            resume_scan_run_id=resume_scan_run_id if idx == 0 else None,
        )
        results.append(res.__dict__)
        if res.status in ("paused", "cancelled"):
            break

    if (
        run_relations_after
        and results
        and not ctrl.is_cancelled()
        and not ctrl.is_paused()
        and any(r.get("status") in ("completed", "completed_with_errors") for r in results)
    ):
        rel = build_relations(db_path)
        ctrl.emit(
            JobEvent(
                job_type="scan",
                event_type="relations_built",
                message=(
                    f"Relations updated: raw_to_jpeg={rel.raw_to_jpeg_upserted}, "
                    f"sidecars={rel.xmp_sidecars_upserted + rel.takeout_sidecars_upserted}"
                ),
                payload=rel.__dict__,
            )
        )

    return results
