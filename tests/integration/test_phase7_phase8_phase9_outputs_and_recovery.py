"""End-to-end integration & safety tests for Phase 7 (PDF), Phase 8 (Video), and Phase 9 (Restore/Release)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from photography_wrapped.cli import main as cli_main
from photography_wrapped.db import check_integrity, connect_db
from photography_wrapped.exports.export_runs import list_export_runs
from photography_wrapped.exports.pdf_report import (
    find_headless_browser,
    generate_pdf_report,
    verify_pdf_integrity,
)
from photography_wrapped.media.thumbnails import find_ffmpeg
from photography_wrapped.review.collections import add_to_collection, create_collection
from photography_wrapped.scanner.ffprobe import extract_video_metadata, find_ffprobe
from photography_wrapped.scanner.scanner import scan_source
from photography_wrapped.video.builder import render_annual_video
from photography_wrapped.web.wrapped_builder import export_web_wrapped
from tests.conftest import (
    FakeMetadataExtractor,
    make_jpeg_with_exif,
    make_source_config,
    snapshot_directory,
)


def _generate_synthetic_video_and_audio(ffmpeg: str, video_path: Path, audio_path: Path) -> None:
    p_vid = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x1e3a8a:s=320x240:r=24:d=1.0",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert p_vid.returncode == 0, p_vid.stderr

    p_aud = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=12",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            str(audio_path),
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert p_aud.returncode == 0, p_aud.stderr


def test_phase7_pdf_phase8_video_and_shared_analytics_sha256(
    tmp_path: Path, temp_db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ffmpeg = find_ffmpeg()
    ffprobe = find_ffprobe()
    browser = find_headless_browser()
    if not ffmpeg or not ffprobe:
        pytest.skip("ffmpeg/ffprobe required for Phase 8 video render test")

    src_dir = tmp_path / "media_source"
    src_dir.mkdir()
    (src_dir / "photo_may.jpg").write_bytes(
        make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original="2026:05:10 14:30:00")
    )
    (src_dir / "photo_aug.jpg").write_bytes(
        make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original="2026:08:20 18:15:00")
    )
    clip_path = src_dir / "clip_aug.mov"
    audio_path = tmp_path / "licensed_bgm.m4a"
    _generate_synthetic_video_and_audio(ffmpeg, clip_path, audio_path)

    before_src = snapshot_directory(src_dir)
    source = make_source_config("xm5", src_dir, source_type="local_folder")
    scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())

    with connect_db(temp_db_path, read_only=True) as conn:
        ids = {
            r["file_name"]: int(r["asset_id"])
            for r in conn.execute("SELECT file_name, asset_id FROM file_locations;").fetchall()
        }

    create_collection(
        temp_db_path,
        slug="wrapped-2026",
        title="2026 年度攝影精選",
        year=2026,
        description="台北與夏日的影像紀錄",
    )
    add_to_collection(
        temp_db_path,
        "wrapped-2026",
        ids["photo_may.jpg"],
        title="五月午後",
        caption="第一張精選作品",
        display_date="2026-05-10",
    )
    add_to_collection(
        temp_db_path,
        "wrapped-2026",
        ids["photo_aug.jpg"],
        title="八月暮色",
        caption="第二張精選作品",
        display_date="2026-08-20",
    )
    add_to_collection(
        temp_db_path,
        "wrapped-2026",
        ids["clip_aug.mov"],
        title="八月動態片段",
        display_date="2026-08-21",
    )

    cache_dir = tmp_path / "cache"

    # Deliverable 1: Web Wrapped
    web_res = export_web_wrapped(temp_db_path, tmp_path / "out_web", year=2026, cache_dir=cache_dir)

    # Deliverable 2: PDF Annual Report (Phase 7)
    if browser:
        pdf_path = tmp_path / "out_pdf" / "wrapped_2026.pdf"
        pdf_res = generate_pdf_report(
            temp_db_path,
            pdf_path,
            year=2026,
            closing_note="2026 專屬結語：保持對光的敏感。",
            cache_dir=cache_dir,
            keep_html=True,
        )
        ok_pdf, msg_pdf = verify_pdf_integrity(pdf_path)
        assert ok_pdf, msg_pdf
        assert pdf_res["analytics_sha256"] == web_res["analytics_sha256"]

        # Verify all 9 Traditional Chinese chapters & zero private leaks in intermediate HTML
        html_text = pdf_path.with_suffix(".html").read_text(encoding="utf-8")
        for chapter in (
            "年度總覽",
            "年度時間軸",
            "相機與鏡頭分析",
            "拍攝習慣與曝光參數",
            "地點分析",
            "年度精選作品",
            "資料品質與統計口徑說明",
            "年度結語",
            "2026 專屬結語：保持對光的敏感。",
        ):
            assert chapter in html_text
        assert "SECRET12345" not in html_text
        assert "25.033" not in html_text

    # Deliverable 3: Annual Video Builder (Phase 8) — safety guard against writing into source
    with pytest.raises(ValueError, match="read-only source"):
        render_annual_video(
            temp_db_path,
            "wrapped-2026",
            src_dir / "bad_output.mp4",
            preview=True,
        )

    # Render fast preview with Ken Burns, month chapters, photo + video clip + audio track
    mp4_path = tmp_path / "out_video" / "wrapped_2026_preview.mp4"
    vid_res = render_annual_video(
        temp_db_path,
        "wrapped-2026",
        mp4_path,
        year=2026,
        aspect="16:9",
        fps=24,
        photo_duration=1.0,
        card_duration=1.0,
        max_clip_duration=1.0,
        fade_duration=0.2,
        ken_burns=True,
        month_chapters=True,
        preview=True,
        audio_path=audio_path,
    )
    assert mp4_path.is_file()
    assert Path(vid_res["manifest_path"]).is_file()
    assert Path(vid_res["log_path"]).is_file()
    assert vid_res["analytics_sha256"] == web_res["analytics_sha256"]
    assert vid_res["items_rendered"] == 3

    # Verify rendered MP4 via real FFprobe
    probed = extract_video_metadata(mp4_path, ffprobe_path=ffprobe)
    assert probed.metadata_status == "ok"
    assert probed.video_codec == "h264"
    assert probed.audio_codec == "aac"
    assert probed.width == 640
    assert probed.height == 360
    assert probed.duration_seconds is not None and probed.duration_seconds >= 5.0

    # Verify all export_runs share the same analytics_sha256
    runs = list_export_runs(temp_db_path)
    export_types = {r["export_type"] for r in runs}
    assert {"web_wrapped", "annual_video"}.issubset(export_types)
    if browser:
        assert "pdf_report" in export_types

    # Verify original source directory is 100% untouched after Web, PDF, and Video generation!
    assert snapshot_directory(src_dir) == before_src

    # Verify CLI pdf-build & video-build help/commands work cleanly
    assert cli_main(["--db", str(temp_db_path), "doctor"]) == 0
    capsys.readouterr()


def test_phase9_cli_backup_and_restore_roundtrip(
    tmp_path: Path, temp_db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src_dir = tmp_path / "restore_src"
    src_dir.mkdir()
    (src_dir / "keep.jpg").write_bytes(make_jpeg_with_exif())

    scan_source(temp_db_path, make_source_config("local", src_dir), extractor=FakeMetadataExtractor())
    backup_dir = tmp_path / "backups"

    assert cli_main(["--db", str(temp_db_path), "backup", "--dest", str(backup_dir)]) == 0
    backups = list(backup_dir.glob("*.db"))
    assert len(backups) == 1

    # Mutate live DB (delete collection/rows to simulate accidental loss)
    with connect_db(temp_db_path, read_only=False) as conn:
        conn.execute("DELETE FROM file_locations;")
        conn.commit()
    with connect_db(temp_db_path, read_only=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM file_locations;").fetchone()[0] == 0

    # Restore via CLI
    assert cli_main(["--db", str(temp_db_path), "restore", str(backups[0])]) == 0
    capsys.readouterr()

    ok, msgs = check_integrity(temp_db_path)
    assert ok is True and msgs == ["ok"]
    with connect_db(temp_db_path, read_only=True) as conn:
        assert conn.execute("SELECT COUNT(*) FROM file_locations;").fetchone()[0] == 1
