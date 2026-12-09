"""Persistent Global Job Status Bar visible across all 9 desktop pages."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QWidget

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import ElidedLabel, format_bytes, format_eta
from photography_wrapped.services.dashboard_service import get_dashboard_state
from photography_wrapped.workers.job_control import JobEvent


class GlobalStatusBar(QFrame):
    """Persistent status bar showing live worker progress and Pause/Resume/Cancel controls."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("GlobalStatusBar")
        self.setFixedHeight(48)

        self._resumable_target: tuple[str, dict[str, Any]] | None = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 14, 6)
        lay.setSpacing(10)

        self.status_badge = QLabel("待命中")
        self.status_badge.setStyleSheet(
            "background:#1e293b; color:#93c5fd; border-radius:4px; padding:3px 8px; font-weight:600;"
        )
        lay.addWidget(self.status_badge)

        self.message_lbl = ElidedLabel(
            "所有原始素材來源皆受唯讀保護（App 永不改名、搬移或刪除原始檔）",
            elide_mode=Qt.TextElideMode.ElideRight,
        )
        lay.addWidget(self.message_lbl, 2)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(180)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        lay.addWidget(self.progress_bar)

        self.pause_btn = QPushButton("暫停")
        self.pause_btn.setObjectName("GlobalPauseBtn")
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self._on_pause_clicked)
        lay.addWidget(self.pause_btn)

        self.resume_btn = QPushButton("繼續")
        self.resume_btn.setObjectName("GlobalResumeBtn")
        self.resume_btn.setEnabled(False)
        self.resume_btn.clicked.connect(self._on_resume_clicked)
        lay.addWidget(self.resume_btn)

        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setObjectName("GlobalCancelBtn")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._on_cancel_clicked)
        lay.addWidget(self.cancel_btn)

        self.ctx.worker.job_started.connect(self._on_job_started)
        self.ctx.worker.job_event.connect(self._on_job_event)
        self.ctx.worker.job_finished.connect(self._on_job_finished)
        self.ctx.worker.data_changed.connect(lambda _: self.refresh_idle_state())
        self.refresh_idle_state()

    def _on_job_started(self, _job_id: str, job_type: str, title: str) -> None:
        self.status_badge.setText("執行中")
        self.status_badge.setStyleSheet(
            "background:#1d4ed8; color:#ffffff; border-radius:4px; padding:3px 8px; font-weight:600;"
        )
        self.message_lbl.setText(title)
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)  # indeterminate until determinate counts arrive
        supports_pause = job_type in ("scan", "import_staging")
        self.pause_btn.setEnabled(supports_pause)
        self.resume_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)

    def _on_job_event(self, ev: JobEvent) -> None:
        p = ev.payload or {}
        if ev.job_type == "scan" and ev.event_type == "progress":
            idx = p.get("indexed", 0)
            disc = p.get("discovered", 0)
            err = p.get("failed", 0)
            br = format_bytes(p.get("bytes_read", 0))
            cur = p.get("current_file", "")
            self.progress_bar.setRange(0, 0)
            self.message_lbl.setText(
                f"掃描中：{cur} ｜ 已索引 {idx}/{disc} ｜ 錯誤 {err} ｜ 已讀 {br}"
            )
        elif ev.job_type == "import_staging" and ev.event_type == "progress":
            done = int(p.get("files_done", 0))
            total = max(1, int(p.get("files_total", 1)))
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(min(done, total))
            eta = format_eta(p.get("eta_seconds"))
            cur = p.get("current_file", "")
            self.message_lbl.setText(
                f"複製至 Staging：{cur} ({done}/{total}) ｜ ETA {eta}"
            )
        elif ev.job_type == "thumbnails" and ev.event_type == "progress":
            done = int(p.get("processed", 0))
            total = max(1, int(p.get("total", 1)))
            self.progress_bar.setRange(0, total)
            self.progress_bar.setValue(min(done, total))
            self.message_lbl.setText(f"縮圖快取產生中：{done}/{total}")
        else:
            if ev.message:
                self.message_lbl.setText(ev.message)

    def _on_job_finished(self, _job_id: str, job_type: str, result: Any, error: Any) -> None:
        self.pause_btn.setEnabled(False)
        self.cancel_btn.setEnabled(False)
        self.progress_bar.setVisible(False)
        if error:
            self.status_badge.setText("發生錯誤")
            self.status_badge.setStyleSheet(
                "background:#7f1d1d; color:#fecaca; border-radius:4px; padding:3px 8px; font-weight:600;"
            )
            self.message_lbl.setText(f"{job_type} 失敗：{str(error).splitlines()[0]}")
        else:
            self.status_badge.setText("已完成")
            self.status_badge.setStyleSheet(
                "background:#14532d; color:#bbf7d0; border-radius:4px; padding:3px 8px; font-weight:600;"
            )
            if isinstance(result, list) and result and isinstance(result[0], dict):
                st = result[0].get("status", "completed")
                self.message_lbl.setText(f"掃描任務狀態：{st}")
            elif isinstance(result, dict) and "status" in result:
                self.message_lbl.setText(f"任務狀態：{result['status']}")
            else:
                self.message_lbl.setText(f"{job_type} 已完成")
        self.refresh_idle_state()

    def refresh_idle_state(self) -> None:
        if self.ctx.worker.is_busy():
            return
        self._resumable_target = None
        try:
            state = get_dashboard_state(self.ctx.paths.db_path)
        except Exception:
            state = {}
        paused_scans = state.get("paused_scans") or []
        incomplete_batches = [
            b
            for b in (state.get("incomplete_staging_batches") or [])
            if b.get("status") in ("paused", "cancelled")
        ]
        if paused_scans:
            self._resumable_target = ("scan", paused_scans[0])
            self.resume_btn.setEnabled(True)
            self.resume_btn.setToolTip(
                f"繼續已暫停的掃描 #{paused_scans[0]['scan_run_id']} ({paused_scans[0]['source_id']})"
            )
        elif incomplete_batches:
            self._resumable_target = ("import_staging", incomplete_batches[0])
            self.resume_btn.setEnabled(True)
            self.resume_btn.setToolTip(
                f"繼續未完成的 Staging 批次 #{incomplete_batches[0]['id']} ({incomplete_batches[0]['label']})"
            )
        else:
            self.resume_btn.setEnabled(False)
            self.resume_btn.setToolTip("")

    def _on_pause_clicked(self) -> None:
        self.status_badge.setText("暫停中…")
        self.pause_btn.setEnabled(False)
        self.ctx.worker.request_pause()

    def _on_cancel_clicked(self) -> None:
        self.status_badge.setText("取消中…")
        self.cancel_btn.setEnabled(False)
        self.pause_btn.setEnabled(False)
        self.ctx.worker.request_cancel()

    def _on_resume_clicked(self) -> None:
        if self._resumable_target is None:
            return
        job_type, ref = self._resumable_target
        self.ctx.request_resume(job_type, ref)
