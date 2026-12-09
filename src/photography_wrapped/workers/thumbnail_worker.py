"""Background worker process entrypoint for app-cache-only thumbnail generation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from photography_wrapped.media.thumbnails import (
    DEFAULT_CACHE_DIR,
    generate_asset_thumbnail,
)
from photography_wrapped.db import connect_db
from photography_wrapped.workers.job_control import JobController, JobEvent


def run_thumbnail_worker(
    db_path_str: str,
    *,
    cache_dir_str: str | None = None,
    asset_ids: list[int] | None = None,
    limit: int | None = None,
    force: bool = False,
    event_queue: Any = None,
    pause_event: Any = None,
    cancel_event: Any = None,
) -> dict[str, Any]:
    """Generate thumbnails strictly into app cache in a background worker process."""
    db_path = Path(db_path_str)
    cache_dir = Path(cache_dir_str) if cache_dir_str else DEFAULT_CACHE_DIR

    def _emit(ev: JobEvent) -> None:
        if event_queue is not None:
            event_queue.put(ev)

    ctrl = JobController(
        pause_event=pause_event,
        cancel_event=cancel_event,
        event_callback=_emit,
    )

    with connect_db(db_path, read_only=True) as conn:
        if asset_ids:
            ph = ",".join("?" for _ in asset_ids)
            rows = conn.execute(
                f"""
                SELECT DISTINCT a.id, a.media_type
                FROM media_assets a
                JOIN file_locations fl ON fl.asset_id = a.id AND fl.is_available = 1
                WHERE a.id IN ({ph}) AND a.media_type IN ('photo', 'video')
                ORDER BY a.id ASC;
                """,
                asset_ids,
            ).fetchall()
        else:
            lim = f"LIMIT {int(limit)}" if limit is not None else ""
            rows = conn.execute(
                f"""
                SELECT DISTINCT a.id, a.media_type
                FROM media_assets a
                JOIN file_locations fl ON fl.asset_id = a.id AND fl.is_available = 1
                WHERE a.media_type IN ('photo', 'video')
                ORDER BY a.id ASC
                {lim};
                """
            ).fetchall()

    total = len(rows)
    stats = {"total": total, "processed": 0, "ok": 0, "failed": 0, "cancelled": False}

    for r in rows:
        if ctrl.is_cancelled():
            stats["cancelled"] = True
            break
        aid = int(r["id"])
        variant = "thumb_400" if r["media_type"] == "photo" else "video_poster"
        try:
            res = generate_asset_thumbnail(
                db_path, aid, cache_dir=cache_dir, variant=variant, force=force
            )
            stats["processed"] += 1
            if res["status"] == "ok":
                stats["ok"] += 1
            else:
                stats["failed"] += 1
        except Exception:
            stats["processed"] += 1
            stats["failed"] += 1

        ctrl.emit(
            JobEvent(
                job_type="thumbnails",
                job_ref_id=aid,
                event_type="progress",
                message=f"Thumbnails {stats['processed']}/{total}",
                payload=dict(stats),
            )
        )

    ctrl.emit(
        JobEvent(
            job_type="thumbnails",
            event_type="cancelled" if stats["cancelled"] else "completed",
            message=f"Thumbnails finished: ok={stats['ok']}, failed={stats['failed']}",
            payload=dict(stats),
        )
    )
    return stats
