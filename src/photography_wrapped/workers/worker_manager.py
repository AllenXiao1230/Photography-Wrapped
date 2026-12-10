"""Process-isolated Worker Manager bridging multiprocessing spawn workers to Qt Signals."""

from __future__ import annotations

import multiprocessing
import queue
import traceback
from dataclasses import dataclass
from typing import Any, Callable

from photography_wrapped.workers.job_control import JobEvent


@dataclass
class ActiveJobInfo:
    job_id: str
    job_type: str
    title: str
    state: str = "running"


def _spawn_entry(
    target: Callable[..., Any],
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
    event_queue: Any,
    result_queue: Any,
    pause_event: Any,
    cancel_event: Any,
) -> None:
    try:
        res = target(
            *args,
            event_queue=event_queue,
            pause_event=pause_event,
            cancel_event=cancel_event,
            **kwargs,
        )
        result_queue.put(("ok", res))
    except Exception as exc:
        result_queue.put(("error", f"{exc}\n{traceback.format_exc()}"))


class BackgroundJobHandle:
    """Handle to a running background worker process (or in-process test runner)."""

    def __init__(
        self,
        *,
        job_id: str,
        job_type: str,
        title: str,
        process: Any | None,
        event_queue: Any,
        result_queue: Any,
        pause_event: Any,
        cancel_event: Any,
    ) -> None:
        self.info = ActiveJobInfo(job_id=job_id, job_type=job_type, title=title)
        self._process = process
        self._event_queue = event_queue
        self._result_queue = result_queue
        self._pause_event = pause_event
        self._cancel_event = cancel_event
        self.result: Any = None
        self.error: str | None = None
        self.finished: bool = False

    def request_pause(self) -> None:
        self._pause_event.set()
        self.info.state = "pausing"

    def request_cancel(self) -> None:
        self._cancel_event.set()
        self.info.state = "cancelling"

    def drain_events(self) -> list[JobEvent]:
        events: list[JobEvent] = []
        while True:
            try:
                ev = self._event_queue.get_nowait()
                if isinstance(ev, JobEvent):
                    events.append(ev)
            except queue.Empty:
                break
            except Exception:
                break
        return events

    def poll(self) -> bool:
        """Return True if finished."""
        if self.finished:
            return True
        try:
            status, payload = self._result_queue.get_nowait()
            self.finished = True
            if status == "ok":
                self.result = payload
                self.info.state = "completed"
            else:
                self.error = str(payload)
                self.info.state = "failed"
            if self._process is not None:
                self._process.join(timeout=2.0)
            return True
        except queue.Empty:
            if self._process is not None and not self._process.is_alive():
                # Guard against multiprocessing.Queue feeder-thread race on macOS `spawn`:
                # child may exit a few milliseconds before the OS pipe delivers result_queue bytes.
                self._process.join(timeout=1.0)
                try:
                    status, payload = self._result_queue.get(timeout=0.5)
                    self.finished = True
                    if status == "ok":
                        self.result = payload
                        self.info.state = "completed"
                    else:
                        self.error = str(payload)
                        self.info.state = "failed"
                    return True
                except queue.Empty:
                    pass
                self.finished = True
                if self._process.exitcode not in (0, None):
                    self.error = f"Worker exited unexpectedly (code={self._process.exitcode})"
                    self.info.state = "failed"
                else:
                    self.info.state = "completed"
                return True
            return False

    def wait(self, timeout: float = 120.0) -> tuple[Any, str | None]:
        if self._process is not None:
            self._process.join(timeout=timeout)
        self.poll()
        return self.result, self.error

    def terminate(self) -> None:
        self.request_cancel()
        if self._process is not None and self._process.is_alive():
            self._process.join(timeout=3.0)
            if self._process.is_alive():
                self._process.terminate()
                self._process.join(timeout=2.0)


def start_background_job(
    *,
    job_id: str,
    job_type: str,
    title: str,
    target: Callable[..., Any],
    args: tuple[Any, ...] = (),
    kwargs: dict[str, Any] | None = None,
    in_process: bool = False,
) -> BackgroundJobHandle:
    """Launch a job in an isolated `spawn` worker process (or inline for fast tests)."""
    kw = dict(kwargs or {})
    if in_process:
        import threading

        ev_q: queue.Queue[Any] = queue.Queue()
        res_q: queue.Queue[Any] = queue.Queue()
        p_ev = threading.Event()
        c_ev = threading.Event()
        try:
            out = target(
                *args,
                event_queue=ev_q,
                pause_event=p_ev,
                cancel_event=c_ev,
                **kw,
            )
            res_q.put(("ok", out))
        except Exception as exc:
            res_q.put(("error", f"{exc}\n{traceback.format_exc()}"))
        handle = BackgroundJobHandle(
            job_id=job_id,
            job_type=job_type,
            title=title,
            process=None,
            event_queue=ev_q,
            result_queue=res_q,
            pause_event=p_ev,
            cancel_event=c_ev,
        )
        handle.poll()
        return handle

    ctx = multiprocessing.get_context("spawn")
    ev_q = ctx.Queue()
    res_q = ctx.Queue()
    p_ev = ctx.Event()
    c_ev = ctx.Event()
    proc = ctx.Process(
        target=_spawn_entry,
        args=(target, args, kw, ev_q, res_q, p_ev, c_ev),
        daemon=True,
    )
    proc.start()
    return BackgroundJobHandle(
        job_id=job_id,
        job_type=job_type,
        title=title,
        process=proc,
        event_queue=ev_q,
        result_queue=res_q,
        pause_event=p_ev,
        cancel_event=c_ev,
    )
