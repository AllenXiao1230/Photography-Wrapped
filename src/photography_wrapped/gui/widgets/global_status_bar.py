"""Persistent Global Job Status Bar with theme-aware status badge and non-intrusive Toast feedback."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QWidget

from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.utils import ElidedLabel, format_bytes, format_eta, friendly_scan_status
from photography_wrapped.services.dashboard_service import get_dashboard_state
from photography_wrapped.workers.job_control import JobEvent


class GlobalStatusBar(QFrame):
    """Persistent status bar showing live worker progress, Toast pills, and Pause/Resume/Cancel controls."""

    def __init__(self, ctx: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("GlobalStatusBar")
        self.setFixedHeight(48)

        self._resumable_target: tuple[str, dict[str, Any]] | None = None
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 14, 6)
        lay.setSpacing(10)

        self.status_badge = QLabel("待命中")
        self.status_badge.setObjectName("StatusBadge")
        self._set_badge_state("idle", "待命中")
        lay.addWidget(self.status_badge)

        self.message_lbl = ElidedLabel(
            "原始素材嚴格唯讀保護（純 Metadata / EXIF 優先，永不改名、搬移或刪除原檔）",
            elide_mode=Qt.TextElideMode.ElideRight,
        )
        lay.addWidget(self.message_lbl, 2)

        self.toast_lbl = QLabel("")
        self.toast_lbl.setObjectName("ToastPill")
        self.toast_lbl.setProperty("kind", "info")
        self.toast_lbl.setVisible(False)
        lay.addWidget(self.toast_lbl)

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
        self.ctx.worker.job_control_changed.connect(self._on_job_control_changed)
        self.ctx.worker.job_finished.connect(self._on_job_finished)
        self.ctx.worker.data_changed.connect(lambda _: self.refresh_idle_state())
        self.ctx.toast_requested.connect(self.show_toast)
        self.refresh_idle_state()

    def _set_badge_state(self, state: str, text: str) -> None:
        self.status_badge.setText(text)
        self.status_badge.setProperty("state", state)
        self.status_badge.style().unpolish(self.status_badge)
        self.status_badge.style().polish(self.status_badge)

    def show_toast(self, message: str, kind: str = "info", duration_ms: int = 3200) -> None:
        self.toast_lbl.setText(message)
        self.toast_lbl.setProperty("kind", kind if kind in ("info", "success", "warning", "error") else "info")
        self.toast_lbl.style().unpolish(self.toast_lbl)
        self.toast_lbl.style().polish(self.toast_lbl)
        self.toast_lbl.setVisible(True)
        self._toast_timer.start(duration_ms)

    def _hide_toast(self) -> None:
        self.toast_lbl.setVisible(False)

    def _on_job_started(self, _job_id: str, job_type: str, title: str) -> None:
        self._set_badge_state("running", "執行中")
        self.message_lbl.setText(title)
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        is_immich_meta = "Immich 純 Metadata" in title
        supports_pause = job_type in ("scan", "import_staging") and not is_immich_meta
        self.pause_btn.setEnabled(supports_pause)
        self.resume_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)

    def _on_job_control_changed(self, _job_id: str, state: str) -> None:
        if state == "pausing":
            self._set_badge_state("warning", "暫停中…")
            self.pause_btn.setEnabled(False)
        elif state == "cancelling":
            self._set_badge_state("warning", "取消中…")
            self.pause_btn.setEnabled(False)
            self.cancel_btn.setEnabled(False)

    def _on_job_event(self, ev: JobEvent) -> None:
        p = ev.payload or {}
        if ev.job_type == "scan" and ev.event_type == "progress":
            idx = int(p.get("indexed", 0))
            disc = int(p.get("discovered", 0))
            err = int(p.get("failed", 0))
            br = format_bytes(p.get("bytes_read", 0))
            cur = p.get("current_file", "")
            if "Immich metadata-only" in ev.message and disc > 0:
                self.progress_bar.setRange(0, disc)
                self.progress_bar.setValue(min(idx, disc))
                self.message_lbl.setText(
                    f"Immich 純 Metadata 同步：{cur} ({idx}/{disc}，下載照片 0 B)"
                )
            else:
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
            self._set_badge_state("error", "發生錯誤")
            self.message_lbl.setText(f"{job_type} 失敗：{str(error).splitlines()[0]}")
        else:
            statuses: list[str] = []
            if isinstance(result, list):
                statuses = [str(r.get("status", "")) for r in result if isinstance(r, dict)]
            elif isinstance(result, dict) and result.get("status"):
                statuses = [str(result["status"])]

            if "paused" in statuses:
                self._set_badge_state("warning", "已暫停")
                self.message_lbl.setText("任務已安全暫停 — 隨時可點擊「繼續」從斷點接續")
            elif "cancelled" in statuses:
                self._set_badge_state("warning", "已取消")
                self.message_lbl.setText("任務已安全取消（已提交的資料庫紀錄完整保留）")
            elif statuses and all(s == "source_unavailable" for s in statuses):
                self._set_badge_state("warning", "來源離線")
                self.message_lbl.setText("來源無法存取或未掛載（既有紀錄與斷點已完整保留）")
            else:
                self._set_badge_state("success", "已完成")
                if isinstance(result, dict) and result.get("mode") == "metadata_only":
                    self.message_lbl.setText(
                        f"Immich 純 Metadata 同步完成：{result.get('files_processed', 0)} 筆（下載照片 0 B）"
                    )
                elif statuses:
                    st = friendly_scan_status(statuses[-1])
                    self.message_lbl.setText(f"掃描任務：{st}" if job_type == "scan" else f"任務狀態：{st}")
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
        self._set_badge_state("warning", "暫停中…")
        self.pause_btn.setEnabled(False)
        self.ctx.worker.request_pause()

    def _on_cancel_clicked(self) -> None:
        self._set_badge_state("warning", "取消中…")
        self.cancel_btn.setEnabled(False)
        self.pause_btn.setEnabled(False)
        self.ctx.worker.request_cancel()

    def _on_resume_clicked(self) -> None:
        if self._resumable_target is None:
            return
        job_type, ref = self._resumable_target
        self.ctx.request_resume(job_type, ref)
