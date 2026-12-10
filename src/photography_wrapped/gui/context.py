"""Application context, persisted GUI settings, and Qt-bridged background Worker controller."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal

from photography_wrapped.workers.job_control import JobEvent
from photography_wrapped.workers.worker_manager import BackgroundJobHandle, start_background_job


def default_app_home() -> Path:
    env_home = os.environ.get("PW2026_HOME")
    if env_home:
        return Path(env_home).expanduser()
    return Path.home() / "Library" / "Application Support" / "PhotographyWrapped2026"


@dataclass
class AppPaths:
    db_path: Path
    staging_path: Path
    cache_dir: Path
    output_path: Path
    backup_path: Path
    log_path: Path
    sources_config_path: Path

    @classmethod
    def from_home(cls, home: Path | None = None) -> "AppPaths":
        base = (home or default_app_home()).expanduser()
        return cls(
            db_path=base / "db" / "photography.db",
            staging_path=base / "staging",
            cache_dir=base / "cache",
            output_path=base / "outputs",
            backup_path=base / "backups",
            log_path=base / "logs",
            sources_config_path=base / "config" / "sources.json",
        )

    def to_dict(self) -> dict[str, str]:
        return {k: str(v) for k, v in asdict(self).items()}

    @classmethod
    def from_dict(cls, data: dict[str, Any], fallback: "AppPaths") -> "AppPaths":
        def _p(key: str, default: Path) -> Path:
            val = data.get(key)
            return Path(str(val)).expanduser() if val else default

        return cls(
            db_path=_p("db_path", fallback.db_path),
            staging_path=_p("staging_path", fallback.staging_path),
            cache_dir=_p("cache_dir", fallback.cache_dir),
            output_path=_p("output_path", fallback.output_path),
            backup_path=_p("backup_path", fallback.backup_path),
            log_path=_p("log_path", fallback.log_path),
            sources_config_path=_p("sources_config_path", fallback.sources_config_path),
        )


class QtWorkerBridge(QObject):
    """Runs one foreground-tracked background worker process at a time and bridges events to Qt."""

    job_started = Signal(str, str, str)  # job_id, job_type, title
    job_event = Signal(object)  # JobEvent
    job_control_changed = Signal(str, str)  # job_id, "pausing" | "cancelling"
    job_finished = Signal(str, str, object, object)  # job_id, job_type, result, error
    data_changed = Signal(str)

    def __init__(self, *, in_process: bool = False, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.in_process = in_process
        self._handle: BackgroundJobHandle | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._tick)

    @property
    def active_handle(self) -> BackgroundJobHandle | None:
        if self._handle is not None and not self._handle.finished:
            return self._handle
        return None

    def is_busy(self) -> bool:
        return self.active_handle is not None

    def start_job(
        self,
        *,
        job_type: str,
        title: str,
        target: Callable[..., Any],
        args: tuple[Any, ...] = (),
        kwargs: dict[str, Any] | None = None,
    ) -> BackgroundJobHandle:
        if self.is_busy():
            raise RuntimeError("目前已有背景任務執行中，請先等待完成、暫停或取消。")
        job_id = f"{job_type}-{uuid.uuid4().hex[:8]}"
        self.job_started.emit(job_id, job_type, title)
        handle = start_background_job(
            job_id=job_id,
            job_type=job_type,
            title=title,
            target=target,
            args=args,
            kwargs=kwargs,
            in_process=self.in_process,
        )
        self._handle = handle
        if self.in_process:
            # Drain immediately so synchronous test runs receive every signal in order
            self._tick()
        else:
            self._timer.start()
        return handle

    def request_pause(self) -> None:
        if self._handle is not None and not self._handle.finished:
            self._handle.request_pause()
            self.job_control_changed.emit(self._handle.info.job_id, "pausing")

    def request_cancel(self) -> None:
        if self._handle is not None and not self._handle.finished:
            self._handle.request_cancel()
            self.job_control_changed.emit(self._handle.info.job_id, "cancelling")

    def _tick(self) -> None:
        if self._handle is None:
            self._timer.stop()
            return
        for ev in self._handle.drain_events():
            self.job_event.emit(ev)
        if self._handle.poll():
            # Drain any final trailing events emitted just before exit
            for ev in self._handle.drain_events():
                self.job_event.emit(ev)
            self._timer.stop()
            done = self._handle
            self._handle = None
            self.job_finished.emit(done.info.job_id, done.info.job_type, done.result, done.error)
            self.data_changed.emit(done.info.job_type)

    def shutdown(self) -> None:
        self._timer.stop()
        if self._handle is not None and not self._handle.finished:
            self._handle.terminate()
            self._handle = None


class AppContext(QObject):
    """Shared GUI state container passed to all 9 desktop pages."""

    theme_changed = Signal(str)
    paths_changed = Signal()
    navigate_requested = Signal(str, object)  # (page_key, optional_params_dict)
    resume_requested = Signal(str, object)  # (job_type, ref_info)
    toast_requested = Signal(str, str)  # (message, kind: info|success|warning|error)

    def __init__(
        self,
        *,
        home_dir: Path | None = None,
        paths: AppPaths | None = None,
        in_process_workers: bool = False,
        theme: str = "dark",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.home_dir = (home_dir or default_app_home()).expanduser()
        self.settings_file = self.home_dir / "gui_settings.json"
        fallback = paths or AppPaths.from_home(self.home_dir)
        self.paths = fallback
        self.theme = theme
        self.privacy_defaults: dict[str, Any] = {
            "omit_exact_gps": True,
            "omit_camera_serial": True,
            "omit_private_paths": True,
            "reverse_geocoding": False,
            "external_network_upload": False,
        }
        self._load_settings_if_present(explicit_paths=paths is not None)
        self.worker = QtWorkerBridge(in_process=in_process_workers, parent=self)

    def _load_settings_if_present(self, *, explicit_paths: bool) -> None:
        if not self.settings_file.is_file():
            return
        try:
            data = json.loads(self.settings_file.read_text(encoding="utf-8"))
        except Exception:
            return
        if not explicit_paths and isinstance(data.get("paths"), dict):
            self.paths = AppPaths.from_dict(data["paths"], self.paths)
        if data.get("theme") in ("dark", "light"):
            self.theme = str(data["theme"])

    def save_settings(self) -> None:
        self.settings_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "theme": self.theme,
            "paths": self.paths.to_dict(),
            "privacy_defaults": self.privacy_defaults,
        }
        fd, tmp_name = tempfile.mkstemp(
            prefix=".gui_settings_", suffix=".json", dir=str(self.settings_file.parent)
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            tmp_path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            os.replace(tmp_path, self.settings_file)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def set_theme(self, theme: str) -> None:
        if theme not in ("dark", "light"):
            return
        self.theme = theme
        self.save_settings()
        self.theme_changed.emit(theme)

    def update_paths(self, new_paths: AppPaths) -> None:
        self.paths = new_paths
        self.save_settings()
        self.paths_changed.emit()
        self.worker.data_changed.emit("paths")

    def navigate_to(self, page_key: str, params: dict[str, Any] | None = None) -> None:
        self.navigate_requested.emit(page_key, params or {})

    def request_resume(self, job_type: str, ref_info: dict[str, Any]) -> None:
        self.resume_requested.emit(job_type, ref_info)

    def notify(self, message: str, kind: str = "info") -> None:
        """Emit a non-intrusive toast notification in the status bar."""
        self.toast_requested.emit(message, kind)
