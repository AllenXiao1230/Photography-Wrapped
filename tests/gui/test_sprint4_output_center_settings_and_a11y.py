"""Sprint 4 GUI tests: Output Center (4 deliverables), Settings & Doctor, Backup/Restore, Theme & A11y."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication, QPushButton

from photography_wrapped.db import connect_db
from photography_wrapped.exports.export_runs import list_export_runs
from photography_wrapped.gui.context import AppContext
from photography_wrapped.gui.main_window import MainWindow
from photography_wrapped.gui.utils import ElidedLabel
from photography_wrapped.review.collections import add_to_collection, create_collection
from photography_wrapped.scanner.scanner import scan_source
from photography_wrapped.services.sources_service import add_or_update_source, get_source_config
from tests.conftest import make_jpeg_with_exif, snapshot_directory


def _seed_output_fixture(tmp_path: Path, db_path: Path) -> Path:
    src_dir = tmp_path / "xm5_outputs_src"
    src_dir.mkdir()
    (src_dir / "DSCF0501.JPG").write_bytes(
        make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original="2026:05:10 14:30:00")
    )
    (src_dir / "DSCF0502.JPG").write_bytes(
        make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original="2026:09:18 17:45:00")
    )
    add_or_update_source(
        db_path,
        source_id="xm5-out",
        name="X-M5 Outputs Source",
        source_type="camera_card",
        path=str(src_dir),
    )
    scan_source(db_path, get_source_config(db_path, "xm5-out"))

    create_collection(db_path, slug="picks-2026", title="2026 年度精選", year=2026)
    with connect_db(db_path, read_only=True) as conn:
        aids = [int(r[0]) for r in conn.execute("SELECT id FROM media_assets ORDER BY id ASC;").fetchall()]
    for idx, aid in enumerate(aids, start=1):
        add_to_collection(
            db_path,
            "picks-2026",
            aid,
            title=f"精選作品 {idx}",
            caption=f"2026 年度故事 {idx}",
            hide_location=True,
            include_in_pdf=True,
            include_in_video=True,
        )
    return src_dir


def test_output_center_generates_all_four_outputs_with_privacy_preview_and_checksums(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    win, ctx = make_main_window(home_subdir="sprint4_outputs")
    src_dir = _seed_output_fixture(tmp_path, ctx.paths.db_path)
    before_snap = snapshot_directory(src_dir)

    win.navigate_to("outputs")
    qapp.processEvents()
    oc = win.output_center_page

    # Pre-run privacy & missing-file summary
    preview_txt = oc.prerun_preview_lbl.text()
    assert "可用唯一素材 2 筆" in preview_txt
    assert "picks-2026" in preview_txt
    assert "精確 GPS 座標【預設省略" in preview_txt

    # 1. Interactive Web Wrapped
    oc.start_web_wrapped()
    qapp.processEvents()
    web_dir = Path(oc.web_out_edit.text())
    assert (web_dir / "index.html").is_file()
    assert (web_dir / "analytics.json").is_file()

    # 2. A4 Traditional Chinese PDF Report
    oc.start_pdf_report()
    qapp.processEvents()
    pdf_path = Path(oc.pdf_out_edit.text())
    assert pdf_path.is_file()
    assert pdf_path.read_bytes().startswith(b"%PDF-")

    # 3. Annual FFmpeg Preview Video
    oc.vid_preview_chk.setChecked(True)
    oc.vid_chapters_chk.setChecked(False)
    oc.start_annual_video()
    qapp.processEvents()
    vid_path = Path(oc.vid_out_edit.text())
    assert vid_path.is_file() and vid_path.stat().st_size > 1000

    # 4. Curated Photo Collection (Copy-Only)
    oc.start_collection_export()
    qapp.processEvents()
    col_dir = Path(oc.col_out_edit.text())
    assert (col_dir / "collection_manifest.json").is_file()

    # Verify all 4 runs recorded in export_runs table with checksums & rendered in GUI history table
    runs = list_export_runs(ctx.paths.db_path, limit=20)
    recorded_types = {r["export_type"] for r in runs}
    assert {"web_wrapped", "pdf_report", "annual_video", "collection_photos"}.issubset(
        recorded_types
    )
    for r in runs:
        if r["export_type"] in ("web_wrapped", "pdf_report", "annual_video", "collection_photos"):
            assert r["output_checksum_sha256"], f"Missing checksum on {r['export_type']}"
    assert oc.history_table.rowCount() >= 4

    # Dashboard also reflects all 4 outputs
    win.navigate_to("dashboard")
    qapp.processEvents()
    for otype in ("web_wrapped", "pdf_report", "annual_video", "collection_photos"):
        lbl, _btn = win.dashboard_page._output_cards[otype]
        assert "completed" in lbl.text()

    assert snapshot_directory(src_dir) == before_snap


def test_settings_doctor_backup_restore_theme_a11y_and_global_safety_invariants(
    qapp: QApplication,
    tmp_path: Path,
    make_main_window: Callable[..., tuple[MainWindow, AppContext]],
) -> None:
    win, ctx = make_main_window(home_subdir="sprint4_settings")
    src_dir = _seed_output_fixture(tmp_path, ctx.paths.db_path)
    before_snap = snapshot_directory(src_dir)

    win.navigate_to("settings")
    qapp.processEvents()
    sp = win.settings_page

    # 1. Doctor diagnostics populated
    checks = sp.run_doctor()
    assert sp.doctor_table.rowCount() == len(checks)
    names = {c[0] for c in checks}
    assert {"Python", "PySide6 GUI", "SQLite 引擎", "ExifTool", "FFprobe", "FFmpeg"}.issubset(names)

    # 2. Online Backup & Integrity-Checked Restore roundtrip
    backup_file = sp.run_backup()
    assert backup_file is not None and backup_file.is_file()

    # Delete a collection in live DB, then restore via SettingsPage
    with connect_db(ctx.paths.db_path, read_only=False) as conn:
        conn.execute("DELETE FROM collections WHERE slug = 'picks-2026';")
        conn.commit()
    with connect_db(ctx.paths.db_path, read_only=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM collections;").fetchone()[0] == 0

    safety = sp.restore_from_file(backup_file, skip_confirm_for_test=True)
    assert safety is not None and safety.is_file()
    with connect_db(ctx.paths.db_path, read_only=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM collections WHERE slug = 'picks-2026';").fetchone()[0] == 1

    # 3. Theme switch Dark -> Light -> persists to gui_settings.json
    sp.theme_combo.setCurrentIndex(sp.theme_combo.findData("light"))
    qapp.processEvents()
    assert ctx.theme == "light"
    assert "#f5f7fa" in win.styleSheet()
    assert ctx.settings_file.is_file()

    # 4. Accessibility & ElidedLabel check
    for key, btn in win.sidebar.buttons.items():
        assert btn.accessibleName(), f"Missing accessibleName on nav button {key}"
    assert len(win._shortcuts) == 9

    long_name = "DSCF_2026_ULTRA_LONG_FILENAME_" + ("X" * 160) + "_ORIGINAL.RAF"
    elided = ElidedLabel(long_name)
    elided.resize(140, 24)
    qapp.processEvents()
    assert elided.fullText() == long_name
    assert elided.toolTip() == long_name
    assert len(elided.text()) < len(long_name)

    # 5. Global Safety Sweep across ALL 9 pages:
    # No page may ever expose rename/move/delete controls targeting original user media!
    forbidden_global = ("刪除檔案", "刪除重複", "Delete File", "Delete Duplicate", "搬移來源", "改名來源")
    for key, page in win.pages.items():
        texts = [b.text() for b in page.findChildren(QPushButton)]
        joined = " | ".join(texts)
        for bad in forbidden_global:
            assert bad not in joined, f"Forbidden destructive button {bad!r} found on page {key}"

    assert snapshot_directory(src_dir) == before_snap
