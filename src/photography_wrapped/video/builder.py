"""Phase 8 FFmpeg Annual Video Builder (Master Plan §13.3).

Features:
- Driven from curated SQLite collections (`include_in_video=1`) + Phase 4 analytics snapshot.
- Supports 16:9, 9:16, 1:1 aspect ratios; 24/25/30 fps; low-res preview & 1080p final render.
- Traditional Chinese title, stats, month chapter, and closing credits cards (via headless Chrome
  screenshot or clean solid-card fallback).
- Ken Burns pan/zoom effect, fade-in/fade-out transitions, and optional user-licensed audio track.
- Strictly read-only on original media; records render manifest, log, and SQLite `export_runs`.
"""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from photography_wrapped import __version__
from photography_wrapped.db import (
    assert_path_outside_sources,
    atomic_move_file,
    connect_db,
    utc_now_iso,
)
from photography_wrapped.exports.export_runs import record_export_run
from photography_wrapped.exports.pdf_report import find_headless_browser
from photography_wrapped.exports.report_data import build_annual_analytics_snapshot
from photography_wrapped.media.thumbnails import find_ffmpeg
from photography_wrapped.review.collections import get_collection
from photography_wrapped.scanner.ffprobe import extract_video_metadata, find_ffprobe

ASPECT_DIMENSIONS: dict[str, dict[str, tuple[int, int]]] = {
    "16:9": {"final": (1920, 1080), "preview": (640, 360)},
    "9:16": {"final": (1080, 1920), "preview": (360, 640)},
    "1:1": {"final": (1080, 1080), "preview": (480, 480)},
}

VALID_FPS = frozenset({24, 25, 30})


class VideoRenderError(RuntimeError):
    """Raised when FFmpeg video rendering fails or inputs are invalid."""


def _render_slide_card_png(
    out_png: Path,
    *,
    width: int,
    height: int,
    eyebrow: str,
    heading: str,
    lines: list[str],
    ffmpeg_path: str,
) -> None:
    """Render a Traditional Chinese title/statistics card to PNG (Chrome screenshot or FFmpeg fallback)."""
    browser = find_headless_browser()
    if browser:
        lines_html = "".join(f"<p>{html.escape(ln)}</p>" for ln in lines)
        card_html = f"""<!DOCTYPE html>
<html lang="zh-Hant"><head><meta charset="utf-8" /><style>
  html, body {{
    margin:0; width:{width}px; height:{height}px; overflow:hidden;
    background: radial-gradient(circle at 80% 20%, #1e293b 0%, #0f1115 65%);
    color:#f8fafc; font-family:"PingFang TC","STHeiti","Hiragino Sans CNS",sans-serif;
    display:flex; align-items:center; justify-content:center; text-align:center;
  }}
  .wrap {{ max-width:82%; padding:24px; }}
  .eye {{ color:#f59e0b; font-size:{max(14, int(height * 0.026))}px; letter-spacing:0.14em; font-weight:700; margin-bottom:14px; }}
  h1 {{ margin:0 0 18px; font-size:{max(24, int(height * 0.068))}px; line-height:1.2; }}
  p {{ margin:8px 0; color:#cbd5e1; font-size:{max(14, int(height * 0.032))}px; line-height:1.5; }}
</style></head><body><div class="wrap">
  <div class="eye">{html.escape(eyebrow)}</div>
  <h1>{html.escape(heading)}</h1>
  {lines_html}
</div></body></html>"""
        html_tmp = out_png.with_suffix(".html")
        html_tmp.write_text(card_html, encoding="utf-8")
        try:
            base_cmd = [
                browser,
                "--headless=new",
                "--disable-gpu",
                "--hide-scrollbars",
                f"--window-size={width},{height}",
                f"--screenshot={out_png}",
                html_tmp.as_uri(),
            ]
            proc = subprocess.run(base_cmd, capture_output=True, text=True, timeout=30, check=False)
            if proc.returncode != 0 or not out_png.is_file() or out_png.stat().st_size == 0:
                proc = subprocess.run(
                    [base_cmd[0], "--no-sandbox", *base_cmd[1:]],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
            if proc.returncode == 0 and out_png.is_file() and out_png.stat().st_size > 0:
                return
        finally:
            html_tmp.unlink(missing_ok=True)

    # Pure FFmpeg fallback solid card if headless browser is unavailable
    proc = subprocess.run(
        [
            ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=0x111827:s={width}x{height}:d=0.1",
            "-frames:v",
            "1",
            str(out_png),
        ],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if proc.returncode != 0 or not out_png.is_file():
        raise VideoRenderError(f"Failed creating fallback slide card: {proc.stderr.strip()}")


def _encode_still_segment(
    ffmpeg_path: str,
    image_path: Path,
    out_seg: Path,
    *,
    width: int,
    height: int,
    fps: int,
    duration: float,
    fade_duration: float,
    ken_burns: bool,
    preset: str,
    crf: int,
    log_lines: list[str],
) -> None:
    total_frames = max(2, int(round(duration * fps)))
    fade_d = min(fade_duration, duration / 3.0)
    fade_out_start = max(0.0, duration - fade_d)

    if ken_burns:
        # Scale up slightly first, then smooth zoompan from 1.00 -> 1.08 centered
        vf = (
            f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=decrease,"
            f"pad={width * 2}:{height * 2}:(ow-iw)/2:(oh-ih)/2:color=0x0f1115,"
            f"zoompan=z='min(1.08,1+0.08*on/{total_frames})':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_frames}:s={width}x{height}:fps={fps},"
            f"fade=t=in:st=0:d={fade_d:.2f},fade=t=out:st={fade_out_start:.2f}:d={fade_d:.2f},"
            f"format=yuv420p"
        )
        cmd = [
            ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(image_path),
            "-vf",
            vf,
            "-t",
            f"{duration:.2f}",
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-an",
            str(out_seg),
        ]
    else:
        vf = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x0f1115,"
            f"fade=t=in:st=0:d={fade_d:.2f},fade=t=out:st={fade_out_start:.2f}:d={fade_d:.2f},"
            f"format=yuv420p"
        )
        cmd = [
            ffmpeg_path,
            "-y",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-loop",
            "1",
            "-i",
            str(image_path),
            "-vf",
            vf,
            "-t",
            f"{duration:.2f}",
            "-r",
            str(fps),
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-an",
            str(out_seg),
        ]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
    log_lines.append(f"still_segment({out_seg.name}): rc={proc.returncode} {proc.stderr.strip()}")
    if proc.returncode != 0 or not out_seg.is_file():
        raise VideoRenderError(f"FFmpeg failed encoding image segment: {proc.stderr.strip()}")


def _encode_video_clip_segment(
    ffmpeg_path: str,
    clip_path: Path,
    out_seg: Path,
    *,
    width: int,
    height: int,
    fps: int,
    max_duration: float,
    fade_duration: float,
    preset: str,
    crf: int,
    log_lines: list[str],
) -> None:
    fade_d = min(fade_duration, max_duration / 3.0)
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x0f1115,"
        f"fps={fps},fade=t=in:st=0:d={fade_d:.2f},format=yuv420p"
    )
    cmd = [
        ffmpeg_path,
        "-y",
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        str(clip_path),
        "-t",
        f"{max_duration:.2f}",
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-an",
        str(out_seg),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180, check=False)
    log_lines.append(f"video_segment({out_seg.name}): rc={proc.returncode} {proc.stderr.strip()}")
    if proc.returncode != 0 or not out_seg.is_file():
        raise VideoRenderError(f"FFmpeg failed encoding video clip segment: {proc.stderr.strip()}")


def render_annual_video(
    db_path: Path,
    collection_slug_or_id: str | int,
    output_mp4_path: Path,
    *,
    year: int | None = None,
    title: str | None = None,
    aspect: str = "16:9",
    fps: int = 24,
    photo_duration: float = 3.0,
    card_duration: float = 2.5,
    max_clip_duration: float = 6.0,
    fade_duration: float = 0.4,
    ken_burns: bool = True,
    month_chapters: bool = True,
    preview: bool = False,
    audio_path: Path | None = None,
    analytics_snapshot_id: int | None = None,
    snapshot_override: dict[str, Any] | None = None,
    privacy_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Render an Annual Wrapped video from a curated collection & Phase 4 analytics snapshot.

    Safety guarantees:
    - Strictly read-only on all original media and audio tracks.
    - Never writes into configured source directories.
    - Records render manifest, log, and SQLite `export_runs`.
    """
    if aspect not in ASPECT_DIMENSIONS:
        raise ValueError(f"Unsupported aspect ratio {aspect!r}; choose from {sorted(ASPECT_DIMENSIONS)}")
    if fps not in VALID_FPS:
        raise ValueError(f"Unsupported fps {fps}; choose from {sorted(VALID_FPS)}")
    if photo_duration <= 0.3 or card_duration <= 0.3:
        raise ValueError("photo_duration and card_duration must be > 0.3 seconds.")

    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise VideoRenderError("ffmpeg executable not found; install with 'brew install ffmpeg'.")

    resolved_db = Path(db_path).expanduser()
    # Check source directory isolation BEFORE creating any directories!
    out_mp4 = assert_path_outside_sources(
        resolved_db, Path(output_mp4_path), label="Video output path"
    )
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    resolved_audio: Path | None = None
    if audio_path is not None:
        resolved_audio = Path(audio_path).expanduser().resolve()
        if not resolved_audio.is_file():
            raise ValueError(f"Audio track file not found: {resolved_audio}")

    col = get_collection(resolved_db, collection_slug_or_id)
    video_items = [it for it in col["items"] if int(it["include_in_video"]) == 1]
    if not video_items:
        raise ValueError(
            f"Collection {col['slug']!r} has no items marked include_in_video=1."
        )

    effective_year = year or col.get("year")
    snapshot = (
        snapshot_override
        if snapshot_override is not None
        else build_annual_analytics_snapshot(resolved_db, year=effective_year)
    )
    width, height = ASPECT_DIMENSIONS[aspect]["preview" if preview else "final"]
    preset = "ultrafast" if preview else "medium"
    crf = 30 if preview else 20
    video_title = title or col["title"]

    log_lines: list[str] = []
    manifest_segments: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="pw_video_") as td:
        tmp_dir = Path(td)
        segment_files: list[Path] = []
        seg_idx = 0

        def next_seg(tag: str) -> Path:
            nonlocal seg_idx
            seg_idx += 1
            return tmp_dir / f"seg_{seg_idx:04d}_{tag}.mp4"

        # 1. Opening Title Card
        title_png = tmp_dir / "card_title.png"
        _render_slide_card_png(
            title_png,
            width=width,
            height=height,
            eyebrow=f"PHOTOGRAPHY WRAPPED {effective_year or ''}".strip(),
            heading=video_title,
            lines=[col.get("description") or "年度攝影精選回顧"],
            ffmpeg_path=ffmpeg,
        )
        seg_title = next_seg("title")
        _encode_still_segment(
            ffmpeg,
            title_png,
            seg_title,
            width=width,
            height=height,
            fps=fps,
            duration=card_duration,
            fade_duration=fade_duration,
            ken_burns=False,
            preset=preset,
            crf=crf,
            log_lines=log_lines,
        )
        segment_files.append(seg_title)
        manifest_segments.append({"type": "title_card", "duration": card_duration})

        # 2. Annual Stats Card
        ov = snapshot["overview"]
        tl = snapshot["timeline"]
        eq = snapshot["equipment"]
        top_cam = eq["cameras"][0]["camera_model"] if eq.get("cameras") else "多機身記錄"
        stats_png = tmp_dir / "card_stats.png"
        _render_slide_card_png(
            stats_png,
            width=width,
            height=height,
            eyebrow="ANNUAL HIGHLIGHTS",
            heading=f"{ov['unique_assets']} 份唯一影像",
            lines=[
                f"活躍拍攝 {tl['active_shooting_days']} 天 · 最長連續 {tl['longest_streak']['days']} 天",
                f"主力機身：{top_cam} · 精選作品 {len(video_items)} 件",
            ],
            ffmpeg_path=ffmpeg,
        )
        seg_stats = next_seg("stats")
        _encode_still_segment(
            ffmpeg,
            stats_png,
            seg_stats,
            width=width,
            height=height,
            fps=fps,
            duration=card_duration,
            fade_duration=fade_duration,
            ken_burns=False,
            preset=preset,
            crf=crf,
            log_lines=log_lines,
        )
        segment_files.append(seg_stats)
        manifest_segments.append({"type": "stats_card", "duration": card_duration})

        # 3. Curated items (with optional month chapter cards)
        last_month: str | None = None
        included_assets = 0

        with connect_db(resolved_db, read_only=True) as conn:
            for item in video_items:
                aid = int(item["asset_id"])
                loc = conn.execute(
                    """
                    SELECT absolute_path_snapshot, file_name
                    FROM file_locations
                    WHERE asset_id = ? AND is_available = 1
                    ORDER BY id ASC LIMIT 1;
                    """,
                    (aid,),
                ).fetchone()
                if loc is None or not Path(loc["absolute_path_snapshot"]).is_file():
                    log_lines.append(f"skip_missing_asset: #{aid}")
                    continue

                src_file = Path(loc["absolute_path_snapshot"])
                date_str = item.get("display_date") or (
                    str(item["captured_at_local"] or item["captured_at_utc"])[:10]
                    if (item.get("captured_at_local") or item.get("captured_at_utc"))
                    else None
                )
                cur_month = date_str[:7] if date_str and len(date_str) >= 7 else None

                if month_chapters and cur_month and cur_month != last_month:
                    last_month = cur_month
                    safe_month_tag = re.sub(r"[^A-Za-z0-9_-]+", "_", cur_month).strip("_") or "chapter"
                    ch_png = tmp_dir / f"chapter_{seg_idx:04d}_{safe_month_tag}.png"
                    _render_slide_card_png(
                        ch_png,
                        width=width,
                        height=height,
                        eyebrow="CHAPTER",
                        heading=cur_month,
                        lines=[],
                        ffmpeg_path=ffmpeg,
                    )
                    seg_ch = next_seg(f"ch_{safe_month_tag}")
                    _encode_still_segment(
                        ffmpeg,
                        ch_png,
                        seg_ch,
                        width=width,
                        height=height,
                        fps=fps,
                        duration=max(1.2, card_duration * 0.7),
                        fade_duration=fade_duration,
                        ken_burns=False,
                        preset=preset,
                        crf=crf,
                        log_lines=log_lines,
                    )
                    segment_files.append(seg_ch)
                    manifest_segments.append({"type": "month_chapter", "month": cur_month})

                if item["media_type"] == "photo":
                    seg_p = next_seg(f"photo_{aid}")
                    _encode_still_segment(
                        ffmpeg,
                        src_file,
                        seg_p,
                        width=width,
                        height=height,
                        fps=fps,
                        duration=photo_duration,
                        fade_duration=fade_duration,
                        ken_burns=ken_burns,
                        preset=preset,
                        crf=crf,
                        log_lines=log_lines,
                    )
                    segment_files.append(seg_p)
                    included_assets += 1
                    manifest_segments.append(
                        {
                            "type": "photo",
                            "asset_id": aid,
                            "sha256": item["sha256"],
                            "title": item.get("title"),
                            "duration": photo_duration,
                        }
                    )
                elif item["media_type"] == "video":
                    seg_v = next_seg(f"video_{aid}")
                    _encode_video_clip_segment(
                        ffmpeg,
                        src_file,
                        seg_v,
                        width=width,
                        height=height,
                        fps=fps,
                        max_duration=max_clip_duration,
                        fade_duration=fade_duration,
                        preset=preset,
                        crf=crf,
                        log_lines=log_lines,
                    )
                    segment_files.append(seg_v)
                    included_assets += 1
                    manifest_segments.append(
                        {
                            "type": "video",
                            "asset_id": aid,
                            "sha256": item["sha256"],
                            "title": item.get("title"),
                            "max_duration": max_clip_duration,
                        }
                    )

        if included_assets == 0:
            raise VideoRenderError("No available media files found on disk for curated collection items.")

        # 4. Closing Credits Card
        credits_png = tmp_dir / "card_credits.png"
        _render_slide_card_png(
            credits_png,
            width=width,
            height=height,
            eyebrow="SELECTED WORKS",
            heading=f"Photography Wrapped {effective_year or ''}".strip(),
            lines=[
                f"共收錄 {included_assets} 件年度精選作品",
                f"Snapshot #{snapshot['content_sha256'][:12]}",
            ],
            ffmpeg_path=ffmpeg,
        )
        seg_credits = next_seg("credits")
        _encode_still_segment(
            ffmpeg,
            credits_png,
            seg_credits,
            width=width,
            height=height,
            fps=fps,
            duration=card_duration,
            fade_duration=fade_duration,
            ken_burns=False,
            preset=preset,
            crf=crf,
            log_lines=log_lines,
        )
        segment_files.append(seg_credits)
        manifest_segments.append({"type": "credits_card", "duration": card_duration})

        # 5. Concat all video segments (and optionally mux user audio)
        concat_list = tmp_dir / "concat.txt"

        def _escape_concat_path(p: Path) -> str:
            return p.as_posix().replace("'", "'\\''")

        concat_list.write_text(
            "".join(f"file '{_escape_concat_path(p)}'\n" for p in segment_files),
            encoding="utf-8",
        )
        tmp_out = tmp_dir / "final.mp4"

        if resolved_audio is not None:
            concat_cmd = [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-i",
                str(resolved_audio),
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-shortest",
                "-movflags",
                "+faststart",
                str(tmp_out),
            ]
        else:
            concat_cmd = [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c:v",
                "copy",
                "-movflags",
                "+faststart",
                str(tmp_out),
            ]

        proc = subprocess.run(concat_cmd, capture_output=True, text=True, timeout=300, check=False)
        log_lines.append(f"concat: rc={proc.returncode} {proc.stderr.strip()}")
        if proc.returncode != 0 or not tmp_out.is_file():
            raise VideoRenderError(f"FFmpeg concat failed: {proc.stderr.strip()}")

        atomic_move_file(tmp_out, out_mp4)

    # 6. Verify output video via FFprobe
    ffprobe = find_ffprobe()
    probe_rec = extract_video_metadata(out_mp4, ffprobe_path=ffprobe)
    if ffprobe and probe_rec.metadata_status != "ok":
        raise VideoRenderError(f"Rendered video failed FFprobe verification: {probe_rec.error_message}")

    # Write render manifest & log beside output MP4
    manifest_path = out_mp4.with_suffix(".render_manifest.json")
    log_path = out_mp4.with_suffix(".render.log")
    render_config = {
        "collection_slug": col["slug"],
        "year": effective_year,
        "aspect": aspect,
        "width": width,
        "height": height,
        "fps": fps,
        "preview": preview,
        "photo_duration": photo_duration,
        "card_duration": card_duration,
        "ken_burns": ken_burns,
        "month_chapters": month_chapters,
        "has_audio_track": resolved_audio is not None,
    }
    manifest_payload = {
        "render_version": 1,
        "tool_version": __version__,
        "rendered_at": utc_now_iso(),
        "analytics_sha256": snapshot["content_sha256"],
        "config": render_config,
        "output": {
            "file_name": out_mp4.name,
            "size_bytes": out_mp4.stat().st_size,
            "duration_seconds": probe_rec.duration_seconds,
            "video_codec": probe_rec.video_codec,
            "audio_codec": probe_rec.audio_codec,
            "width": probe_rec.width,
            "height": probe_rec.height,
        },
        "segments": manifest_segments,
    }
    manifest_path.write_text(
        json.dumps(manifest_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    log_path.write_text("\n".join(log_lines) + "\n", encoding="utf-8")

    eff_privacy = privacy_options or {
        "omit_exact_gps": True,
        "omit_camera_serial": True,
        "omit_private_paths": True,
    }
    export_run_id = record_export_run(
        resolved_db,
        export_type="annual_video",
        target_name=col["slug"],
        output_path=out_mp4,
        analytics_sha256=snapshot["content_sha256"],
        analytics_snapshot_id=analytics_snapshot_id,
        privacy_options=eff_privacy,
        items_count=included_assets,
        config=render_config,
        status="completed",
    )

    return {
        "export_run_id": export_run_id,
        "video_path": str(out_mp4),
        "manifest_path": str(manifest_path),
        "log_path": str(log_path),
        "size_bytes": out_mp4.stat().st_size,
        "duration_seconds": probe_rec.duration_seconds,
        "width": probe_rec.width or width,
        "height": probe_rec.height or height,
        "preview": preview,
        "items_rendered": included_assets,
        "analytics_sha256": snapshot["content_sha256"],
    }
