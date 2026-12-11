"""App-cache-only thumbnail, preview, and video proxy generator (NEVER writes into source dirs)."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from photography_wrapped.db import connect_db, table_exists, utc_now_iso
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.scanner.ffprobe import find_ffprobe

DEFAULT_CACHE_DIR = Path("~/Library/Caches/PhotographyWrapped/thumbnails")

VARIANT_SPECS: dict[str, dict[str, Any]] = {
    "thumb_400": {"max_edge": 400, "ext": "jpg", "media": "photo"},
    "preview_1600": {"max_edge": 1600, "ext": "jpg", "media": "photo"},
    "video_poster": {"max_edge": 640, "ext": "jpg", "media": "video"},
    "video_proxy_720p": {"max_edge": 1280, "ext": "mp4", "media": "video"},
}


class ThumbnailSafetyError(ValueError):
    """Raised when cache directory configuration violates read-only source isolation."""


def find_sips() -> str | None:
    return shutil.which("sips") or ("/usr/bin/sips" if os.path.isfile("/usr/bin/sips") else None)


def find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    for candidate in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    # Fallback next to ffprobe
    ffprobe = find_ffprobe()
    if ffprobe:
        sib = Path(ffprobe).with_name("ffmpeg")
        if sib.is_file() and os.access(sib, os.X_OK):
            return str(sib)
    return None


def _ensure_cache_outside_sources(cache_dir: Path, source_paths: list[Path]) -> Path:
    cache_real = cache_dir.expanduser().resolve()
    for src in source_paths:
        src_real = src.expanduser().resolve()
        if cache_real == src_real or cache_real.is_relative_to(src_real):
            raise ThumbnailSafetyError(
                "Thumbnail cache directory cannot equal or reside inside a read-only source directory."
            )
    return cache_real


def _generate_photo_thumb(src_file: Path, dest_tmp: Path, *, max_edge: int) -> tuple[bool, str, str | None]:
    """Generate JPEG thumbnail from src_file into dest_tmp (strictly read-only on src_file)."""
    sips = find_sips()
    if sips:
        proc = subprocess.run(
            [
                sips,
                "-s",
                "format",
                "jpeg",
                "-s",
                "formatOptions",
                "82",
                "-Z",
                str(max_edge),
                str(src_file),
                "--out",
                str(dest_tmp),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode == 0 and dest_tmp.exists() and dest_tmp.stat().st_size > 0:
            return True, "sips", None

    ffmpeg = find_ffmpeg()
    if ffmpeg:
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(src_file),
                "-frames:v",
                "1",
                "-vf",
                f"scale='min({max_edge},iw)':'min({max_edge},ih)':force_original_aspect_ratio=decrease",
                str(dest_tmp),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode == 0 and dest_tmp.exists() and dest_tmp.stat().st_size > 0:
            return True, "ffmpeg", None
        return False, "ffmpeg", proc.stderr.strip() or f"ffmpeg exit {proc.returncode}"

    return False, "none", "Neither sips nor ffmpeg available to render photo thumbnail"


def _generate_video_poster(src_file: Path, dest_tmp: Path, *, max_edge: int) -> tuple[bool, str, str | None]:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return False, "ffmpeg", "ffmpeg not found for video poster generation"
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-ss",
            "00:00:00.2",
            "-i",
            str(src_file),
            "-frames:v",
            "1",
            "-vf",
            f"scale='min({max_edge},iw)':'min({max_edge},ih)':force_original_aspect_ratio=decrease",
            str(dest_tmp),
        ],
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    if proc.returncode == 0 and dest_tmp.exists() and dest_tmp.stat().st_size > 0:
        return True, "ffmpeg", None
    # Retry at 0.0s for very short videos (<0.2s)
    proc2 = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(src_file),
            "-frames:v",
            "1",
            "-vf",
            f"scale='min({max_edge},iw)':'min({max_edge},ih)':force_original_aspect_ratio=decrease",
            str(dest_tmp),
        ],
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    if proc2.returncode == 0 and dest_tmp.exists() and dest_tmp.stat().st_size > 0:
        return True, "ffmpeg", None
    return False, "ffmpeg", proc2.stderr.strip() or f"ffmpeg exit {proc2.returncode}"


def _generate_video_proxy(src_file: Path, dest_tmp: Path) -> tuple[bool, str, str | None]:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return False, "ffmpeg", "ffmpeg not found for video proxy generation"
    proc = subprocess.run(
        [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(src_file),
            "-vf",
            "scale='min(1280,iw)':-2",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "26",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(dest_tmp),
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if proc.returncode == 0 and dest_tmp.exists() and dest_tmp.stat().st_size > 0:
        return True, "ffmpeg", None
    return False, "ffmpeg", proc.stderr.strip() or f"ffmpeg exit {proc.returncode}"


def generate_asset_thumbnail(
    db_path: Path,
    asset_id: int,
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    variant: str = "thumb_400",
    force: bool = False,
) -> dict[str, Any]:
    """Generate and index a cached thumbnail/preview/proxy for a single asset.

    NEVER writes into any source directory.
    """
    if variant not in VARIANT_SPECS:
        raise ValueError(f"Unknown thumbnail variant {variant!r}; allowed: {sorted(VARIANT_SPECS)}")

    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)

    with connect_db(resolved_db, read_only=True) as conn:
        src_paths = [
            Path(r["configured_path"])
            for r in conn.execute("SELECT configured_path FROM sources;").fetchall()
            if not str(r["configured_path"]).startswith(("immich://", "http://", "https://"))
        ]
        asset = conn.execute(
            "SELECT id, sha256, media_type, file_format FROM media_assets WHERE id = ?;",
            (asset_id,),
        ).fetchone()
        if asset is None:
            raise ValueError(f"Asset #{asset_id} not found.")
        loc = conn.execute(
            """
            SELECT absolute_path_snapshot FROM file_locations
            WHERE asset_id = ? AND is_available = 1
            ORDER BY id ASC LIMIT 1;
            """,
            (asset_id,),
        ).fetchone()
        existing_thumb = conn.execute(
            "SELECT * FROM thumbnails WHERE asset_id = ? AND variant = ?;",
            (asset_id, variant),
        ).fetchone()

    cache_real = _ensure_cache_outside_sources(cache_dir, src_paths)

    if (
        not force
        and existing_thumb is not None
        and existing_thumb["status"] == "ok"
        and Path(existing_thumb["cache_path"]).is_file()
    ):
        return dict(existing_thumb)

    spec = VARIANT_SPECS[variant]
    if asset["media_type"] != spec["media"]:
        raise ValueError(
            f"Variant {variant!r} requires media_type={spec['media']!r}, got {asset['media_type']!r}."
        )

    if loc is None or not Path(loc["absolute_path_snapshot"]).is_file():
        raise FileNotFoundError(f"No available source file on disk for asset #{asset_id}.")

    src_file = Path(loc["absolute_path_snapshot"])
    raw_sha = str(asset["sha256"])
    # Ensure safe alphanumeric filename even for prefixed remote keys like `immich:sha1:...`
    safe_key = (
        raw_sha
        if raw_sha.isalnum() and len(raw_sha) >= 16
        else hashlib.sha256(raw_sha.encode("utf-8")).hexdigest()
    )
    ext = spec["ext"]
    out_dir = cache_real / variant / safe_key[:2]
    out_dir.mkdir(parents=True, exist_ok=True)
    final_path = out_dir / f"{safe_key}.{ext}"

    fd, tmp_name = tempfile.mkstemp(prefix=f".{safe_key[:12]}_", suffix=f".{ext}", dir=str(out_dir))
    os.close(fd)
    tmp_path = Path(tmp_name)

    try:
        if variant in ("thumb_400", "preview_1600"):
            ok, generator, err = _generate_photo_thumb(
                src_file, tmp_path, max_edge=int(spec["max_edge"])
            )
        elif variant == "video_poster":
            ok, generator, err = _generate_video_poster(
                src_file, tmp_path, max_edge=int(spec["max_edge"])
            )
        else:
            ok, generator, err = _generate_video_proxy(src_file, tmp_path)

        now = utc_now_iso()
        if ok:
            os.replace(tmp_path, final_path)
            size_bytes = final_path.stat().st_size
            status = "ok"
            err_msg = None
            recorded_path = str(final_path)
        else:
            tmp_path.unlink(missing_ok=True)
            size_bytes = 0
            status = "failed"
            err_msg = err
            recorded_path = str(final_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)

    with connect_db(resolved_db, read_only=False) as conn:
        conn.execute(
            """
            INSERT INTO thumbnails (
                asset_id, variant, cache_path, width, height, size_bytes,
                format, generator, status, error_message, created_at, updated_at
            )
            VALUES (?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(asset_id, variant) DO UPDATE SET
                cache_path = excluded.cache_path,
                size_bytes = excluded.size_bytes,
                format = excluded.format,
                generator = excluded.generator,
                status = excluded.status,
                error_message = excluded.error_message,
                updated_at = excluded.updated_at;
            """,
            (
                asset_id,
                variant,
                recorded_path,
                size_bytes,
                ext,
                generator,
                status,
                err_msg,
                now,
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM thumbnails WHERE asset_id = ? AND variant = ?;",
            (asset_id, variant),
        ).fetchone()
    return dict(row)


def generate_thumbnails_batch(
    db_path: Path,
    *,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    limit: int | None = None,
    include_videos: bool = True,
    force: bool = False,
) -> dict[str, int]:
    """Generate default cached thumbnails (`thumb_400` for photos, `video_poster` for videos)."""
    resolved_db = Path(db_path).expanduser()
    apply_migrations(resolved_db, backup_before_migration=False)

    with connect_db(resolved_db, read_only=True) as conn:
        media_types = ("photo", "video") if include_videos else ("photo",)
        placeholders = ",".join("?" for _ in media_types)
        limit_sql = f"LIMIT {int(limit)}" if limit is not None else ""
        rows = conn.execute(
            f"""
            SELECT DISTINCT a.id, a.media_type
            FROM media_assets a
            JOIN file_locations fl ON fl.asset_id = a.id AND fl.is_available = 1
            WHERE a.media_type IN ({placeholders})
            ORDER BY a.id ASC
            {limit_sql};
            """,
            media_types,
        ).fetchall()

    stats = {"processed": 0, "ok": 0, "failed": 0, "skipped_unavailable": 0}
    for r in rows:
        variant = "thumb_400" if r["media_type"] == "photo" else "video_poster"
        try:
            res = generate_asset_thumbnail(
                resolved_db,
                int(r["id"]),
                cache_dir=cache_dir,
                variant=variant,
                force=force,
            )
            stats["processed"] += 1
            if res["status"] == "ok":
                stats["ok"] += 1
            else:
                stats["failed"] += 1
        except FileNotFoundError:
            stats["skipped_unavailable"] += 1
    return stats


def get_cached_thumbnail_path(
    db_path: Path, asset_id: int, *, variant: str = "thumb_400"
) -> Path | None:
    resolved_db = Path(db_path).expanduser()
    if not resolved_db.exists():
        return None
    with connect_db(resolved_db, read_only=True) as conn:
        if not table_exists(conn, "thumbnails"):
            return None
        row = conn.execute(
            """
            SELECT cache_path, status FROM thumbnails
            WHERE asset_id = ? AND variant = ?;
            """,
            (asset_id, variant),
        ).fetchone()
    if row is None or row["status"] != "ok":
        return None
    p = Path(row["cache_path"])
    return p if p.is_file() else None
