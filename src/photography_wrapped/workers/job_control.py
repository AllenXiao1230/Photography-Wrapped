"""Cooperative Pause/Resume/Cancel control and persistent job_events logging."""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from photography_wrapped.db import table_exists, utc_now_iso


@dataclass(frozen=True)
class JobEvent:
    job_type: str
    event_type: str
    message: str
    job_ref_id: int | None = None
    level: str = "info"
    payload: dict[str, Any] = field(default_factory=dict)


EventCallback = Callable[[JobEvent], None]


class JobController:
    """Cooperative pause/cancel controller compatible with both threads and spawn processes."""

    def __init__(
        self,
        *,
        pause_event: Any | None = None,
        cancel_event: Any | None = None,
        event_callback: EventCallback | None = None,
    ) -> None:
        self._pause_event = pause_event if pause_event is not None else threading.Event()
        self._cancel_event = cancel_event if cancel_event is not None else threading.Event()
        self._event_callback = event_callback

    def request_pause(self) -> None:
        self._pause_event.set()

    def clear_pause(self) -> None:
        self._pause_event.clear()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    def is_paused(self) -> bool:
        return bool(self._pause_event.is_set())

    def is_cancelled(self) -> bool:
        return bool(self._cancel_event.is_set())

    def emit(self, event: JobEvent) -> None:
        if self._event_callback is not None:
            self._event_callback(event)


def record_job_event(
    conn: sqlite3.Connection,
    *,
    job_type: str,
    event_type: str,
    message: str,
    job_ref_id: int | None = None,
    level: str = "info",
    payload: dict[str, Any] | None = None,
) -> None:
    """Write a structured job event to SQLite `job_events` if Schema v4 is applied."""
    if not table_exists(conn, "job_events"):
        return
    conn.execute(
        """
        INSERT INTO job_events (
            job_type, job_ref_id, level, event_type, message, payload_json, created_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?);
        """,
        (
            job_type,
            job_ref_id,
            level,
            event_type,
            message[:1000],
            json.dumps(payload, ensure_ascii=False) if payload is not None else None,
            utc_now_iso(),
        ),
    )
