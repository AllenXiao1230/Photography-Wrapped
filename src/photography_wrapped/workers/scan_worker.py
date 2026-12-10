"""Background worker process entrypoint for read-only scanning (isolated SQLite connection)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.scanner.metadata import MetadataExtractor
from photography_wrapped.scanner.relations import build_relations
from photography_wrapped.scanner.scanner import create_paused_scan_checkpoint, scan_source
from photography_wrapped.services.sources_service import get_source_config
from photography_wrapped.workers.job_control import JobController, JobEvent


def run_scan_worker(
    db_path_str: str,
    source_ids: list[str],
    *,
    verify_hashes: bool = False,
    retry_errors: bool = False,
    resume_scan_run_id: int | None = None,
    resume_checkpoints: list[tuple[str, int]] | None = None,
    run_relations_after: bool = True,
    event_queue: Any = None,
    pause_event: Any = None,
    cancel_event: Any = None,
) -> list[dict[str, Any]]:
    """Execute one or more read-only source scans in an isolated worker process.

    Preserves remaining unstarted sources as paused checkpoints if paused mid-batch!
    """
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

    # Build normalized queue of (source_id, optional_resume_scan_run_id)
    work_items: list[tuple[str, int | None]] = []
    if resume_checkpoints:
        for sid, run_id in resume_checkpoints:
            work_items.append((str(sid), int(run_id)))
    else:
        for idx, sid in enumerate(source_ids):
            work_items.append((str(sid), resume_scan_run_id if idx == 0 else None))

    for idx, (sid, target_resume_id) in enumerate(work_items):
        if ctrl.is_cancelled():
            break
        if ctrl.is_paused():
            # Preserve every remaining unstarted source as a paused checkpoint
            # (unless it already has a paused checkpoint from resume_checkpoints).
            for rem_sid, rem_resume_id in work_items[idx:]:
                if rem_resume_id is None:
                    rem_source = get_source_config(db_path, rem_sid)
                    rem_summary = create_paused_scan_checkpoint(
                        db_path,
                        rem_source,
                        verify_hashes=verify_hashes,
                        retry_errors=retry_errors,
                    )
                    results.append(rem_summary.__dict__)
            break

        source = get_source_config(db_path, sid)
        res = scan_source(
            db_path,
            source,
            extractor=extractor,
            verify_hashes=verify_hashes,
            retry_errors=retry_errors,
            control=ctrl,
            resume_scan_run_id=target_resume_id,
        )
        results.append(res.__dict__)
        if res.status == "cancelled":
            break
        if res.status == "paused":
            # Also queue any remaining unstarted sources in this multi-source run as paused
            for rem_sid, rem_resume_id in work_items[idx + 1 :]:
                if rem_resume_id is None:
                    rem_source = get_source_config(db_path, rem_sid)
                    create_paused_scan_checkpoint(
                        db_path,
                        rem_source,
                        verify_hashes=verify_hashes,
                        retry_errors=retry_errors,
                    )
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
