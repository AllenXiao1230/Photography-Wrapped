"""GUI regression tests for scan Pause/Resume: multi-source resume, accurate badges, control sync & real spawn."""

from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication

from photography_wrapped.db import connect_db
from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.main_window import MainWindow
from photography_wrapped.services.dashboard_service import get_dashboard_state
from photography_wrapped.workers.job_control import JobEvent
from photography_wrapped.workers.scan_worker import run_scan_worker
from tests.conftest import make_jpeg_with_exif


def test_multi_source_pause_resume_and_gui_status_sync(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    """Bugs #4, #6, #7: Multi-source pause queues remaining sources; GUI shows amber '已暫停'
    (NOT green '已完成', NOT 100% progress bar) and resumes ALL paused sources in order.
    """
    win, ctx = make_main_window(in_process_workers=True, home_subdir="pause_resume_gui_bugs")

    dir_a = tmp_path / "multi_a"
    dir_b = tmp_path / "multi_b"
    dir_a.mkdir()
    dir_b.mkdir()
    (dir_a / "a1.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:03:01 09:00:00"))
    (dir_a / "a2.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:03:02 09:00:00"))
    (dir_b / "b1.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:04:01 09:00:00"))
    (dir_b / "b2.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:04:02 09:00:00"))

    win.sources_page.save_source(source_id="src-a", name="Source A", source_type="local_folder", path=str(dir_a))
    win.sources_page.save_source(source_id="src-b", name="Source B", source_type="local_folder", path=str(dir_b))

    # Run multi-source scan worker and pause during src-a -> src-b MUST be queued as paused checkpoint!
    ev_q: queue.Queue[JobEvent] = queue.Queue()
    p_ev = threading.Event()
    c_ev = threading.Event()

    class _AutoPauseQueue:
        def put(self, ev: JobEvent) -> None:
            ev_q.put(ev)
            if ev.event_type == "progress":
                p_ev.set()

    res = run_scan_worker(
        str(ctx.paths.db_path),
        ["src-a", "src-b"],
        event_queue=_AutoPauseQueue(),
        pause_event=p_ev,
        cancel_event=c_ev,
    )
    assert res[0]["status"] == "paused"

    # Both src-a AND src-b must now be tracked in paused_scans!
    paused_list = get_dashboard_state(ctx.paths.db_path)["paused_scans"]
    assert {p["source_id"] for p in paused_list} == {"src-a", "src-b"}

    # Simulate GUI receiving paused job_finished -> verify accurate badge & progress bar (Bug #6)
    win.navigate_to("scanner")
    qapp.processEvents()
    ctx.worker.job_finished.emit("scan-test", "scan", res, None)
    qapp.processEvents()
    assert win.status_bar.status_badge.text() == "已暫停"
    assert win.status_bar.status_badge.property("state") == "warning"
    assert win.scanner_page.progress_bar.value() == 0
    assert win.scanner_page.next_steps_row.isHidden()
    assert win.scanner_page.resume_btn.isEnabled()

    # Click Resume via ScannerPage -> MUST complete BOTH src-a AND src-b (all 4 files indexed)!
    win.scanner_page.resume_latest_paused()
    qapp.processEvents()
    assert get_dashboard_state(ctx.paths.db_path)["paused_scans"] == []
    assert win.status_bar.status_badge.text() == "已完成"
    assert win.scanner_page.progress_bar.value() == 100
    assert not win.scanner_page.next_steps_row.isHidden()

    with connect_db(ctx.paths.db_path, read_only=True) as conn:
        total_avail = conn.execute("SELECT COUNT(*) FROM file_locations WHERE is_available = 1;").fetchone()[0]
    assert total_avail == 4


def test_real_spawn_gui_pause_control_sync_and_resume_nested_tree(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    """Bugs #1, #5, #6, #7 end-to-end with real macOS `spawn` worker process."""
    win, ctx = make_main_window(in_process_workers=False, home_subdir="spawn_pause_resume")

    src_dir = tmp_path / "spawn_nested"
    (src_dir / "2026" / "01").mkdir(parents=True)
    (src_dir / "z_first.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:01:01 09:00:00"))
    for i in range(1, 15):
        (src_dir / "2026" / "01" / f"img_{i:02d}.jpg").write_bytes(
            make_jpeg_with_exif(datetime_original=f"2026:01:{i + 1:02d} 09:00:00")
        )

    win.sources_page.save_source(
        source_id="spawn-src",
        name="Spawn Nested",
        source_type="local_folder",
        path=str(src_dir),
    )
    win.navigate_to("scanner", {"select_source_id": "spawn-src"})
    qapp.processEvents()

    # Start real spawn scan and click Pause on ScannerPage immediately once running
    win.scanner_page.start_scan()
    qapp.processEvents()
    assert win.scanner_page.pause_btn.isEnabled()
    win.scanner_page.pause_btn.click()
    qapp.processEvents()

    # Bug #7: Pause click on ScannerPage immediately disables both buttons & updates GlobalStatusBar!
    assert not win.scanner_page.pause_btn.isEnabled()
    assert not win.status_bar.pause_btn.isEnabled()
    assert win.status_bar.status_badge.text() == "暫停中…"

    # Wait for spawn worker to stop cleanly
    deadline = time.monotonic() + 30.0
    while ctx.worker.is_busy() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.03)
    assert not ctx.worker.is_busy()
    qapp.processEvents()

    # Either it paused cleanly (expected!) or finished all 15 very fast; if paused, test full Resume!
    paused_scans = get_dashboard_state(ctx.paths.db_path)["paused_scans"]
    if paused_scans:
        assert win.status_bar.status_badge.text() == "已暫停"
        assert win.scanner_page.progress_bar.value() == 0
        assert win.scanner_page.resume_btn.isEnabled()

        # Resume via GlobalStatusBar button -> finishes all 15 files cleanly!
        win.status_bar.resume_btn.click()
        deadline = time.monotonic() + 30.0
        while ctx.worker.is_busy() and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.03)
        assert not ctx.worker.is_busy()
        qapp.processEvents()

    assert get_dashboard_state(ctx.paths.db_path)["paused_scans"] == []
    assert win.status_bar.status_badge.text() == "已完成"
    with connect_db(ctx.paths.db_path, read_only=True) as conn:
        total = conn.execute("SELECT COUNT(*) FROM file_locations WHERE is_available = 1;").fetchone()[0]
    assert total == 15
