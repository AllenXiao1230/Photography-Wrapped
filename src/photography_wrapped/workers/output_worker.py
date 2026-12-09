"""Background worker process entrypoint for Output Center deliverables (Web, PDF, Video, Collection)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.exports.pdf_report import generate_pdf_report
from photography_wrapped.media.thumbnails import DEFAULT_CACHE_DIR
from photography_wrapped.review.collections import export_collection_photos
from photography_wrapped.services.snapshot_service import get_analytics_snapshot
from photography_wrapped.video.builder import render_annual_video
from photography_wrapped.web.wrapped_builder import export_web_wrapped
from photography_wrapped.workers.job_control import JobController, JobEvent


def run_output_worker(
    db_path_str: str,
    output_kind: str,
    options: dict[str, Any],
    *,
    event_queue: Any = None,
    pause_event: Any = None,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """Render one of the four annual outputs inside an isolated worker process."""
    db_path = Path(db_path_str)
    job_type = {
        "web_wrapped": "output_web",
        "pdf_report": "output_pdf",
        "annual_video": "output_video",
        "collection_photos": "output_collection",
    }.get(output_kind)
    if job_type is None:
        raise ValueError(f"Unsupported output_kind: {output_kind!r}")

    def _emit(ev: JobEvent) -> None:
        if event_queue is not None:
            event_queue.put(ev)

    ctrl = JobController(
        pause_event=pause_event,
        cancel_event=cancel_event,
        event_callback=_emit,
    )
    ctrl.emit(
        JobEvent(
            job_type=job_type,
            event_type="started",
            message=f"Starting {output_kind} export...",
            payload={"output_kind": output_kind},
        )
    )

    if ctrl.is_cancelled():
        ctrl.emit(
            JobEvent(
                job_type=job_type,
                event_type="cancelled",
                message=f"{output_kind} cancelled before start",
            )
        )
        return {"status": "cancelled"}

    cache_dir = Path(options["cache_dir"]) if options.get("cache_dir") else DEFAULT_CACHE_DIR
    snap_id_raw = options.get("analytics_snapshot_id")
    snap_id = int(snap_id_raw) if snap_id_raw is not None else None
    snap_override = (
        get_analytics_snapshot(db_path, snap_id)["snapshot"] if snap_id is not None else None
    )
    privacy_opts = options.get("privacy_options")

    if output_kind == "web_wrapped":
        res = export_web_wrapped(
            db_path,
            Path(options["output_path"]),
            year=options.get("year"),
            title=options.get("title"),
            subtitle=options.get("subtitle"),
            cache_dir=cache_dir,
            gps_grid_deg=float(options.get("gps_grid_deg", 0.1)),
            analytics_snapshot_id=snap_id,
            snapshot_override=snap_override,
            privacy_options=privacy_opts,
        )
    elif output_kind == "pdf_report":
        res = generate_pdf_report(
            db_path,
            Path(options["output_path"]),
            year=options.get("year"),
            title=options.get("title"),
            closing_note=options.get("closing_note"),
            cache_dir=cache_dir,
            gps_grid_deg=float(options.get("gps_grid_deg", 0.1)),
            keep_html=bool(options.get("keep_html", False)),
            analytics_snapshot_id=snap_id,
            snapshot_override=snap_override,
            privacy_options=privacy_opts,
        )
    elif output_kind == "annual_video":
        res = render_annual_video(
            db_path,
            options["collection"],
            Path(options["output_path"]),
            year=options.get("year"),
            title=options.get("title"),
            aspect=str(options.get("aspect", "16:9")),
            fps=int(options.get("fps", 24)),
            photo_duration=float(options.get("photo_duration", 3.0)),
            card_duration=float(options.get("card_duration", 2.5)),
            max_clip_duration=float(options.get("max_clip_duration", 6.0)),
            fade_duration=float(options.get("fade_duration", 0.4)),
            ken_burns=bool(options.get("ken_burns", True)),
            month_chapters=bool(options.get("month_chapters", True)),
            preview=bool(options.get("preview", False)),
            audio_path=Path(options["audio_path"]) if options.get("audio_path") else None,
            analytics_snapshot_id=snap_id,
            snapshot_override=snap_override,
            privacy_options=privacy_opts,
        )
    else:
        res = export_collection_photos(
            db_path,
            options["collection"],
            Path(options["output_path"]),
            mode=str(options.get("mode", "original")),
            max_edge=int(options.get("max_edge", 2048)),
            privacy_options=privacy_opts,
        )

    ctrl.emit(
        JobEvent(
            job_type=job_type,
            job_ref_id=res.get("export_run_id"),
            event_type="completed",
            message=f"{output_kind} export completed",
            payload=res,
        )
    )
    return res
