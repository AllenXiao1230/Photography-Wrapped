"""Comprehensive security hardening & vulnerability regression tests (VULN #1–#13)."""

from __future__ import annotations

import csv
import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from photography_wrapped.backup import backup_database
from photography_wrapped.db import connect_db, utc_now_iso
from photography_wrapped.exports.csv_export import export_inventory_csv
from photography_wrapped.exports.json_export import export_inventory_json, export_summary_json
from photography_wrapped.exports.pdf_report import generate_pdf_report
from photography_wrapped.ingestion.immich_client import (
    ImmichClientError,
    ImmichConnectionConfig,
    ImmichReadOnlyClient,
)
from photography_wrapped.migrations import apply_migrations
from photography_wrapped.models import PhotoMetadataRecord
from photography_wrapped.review.collections import (
    add_to_collection,
    create_collection,
    get_collection,
)
from photography_wrapped.review.corrections import set_user_override
from photography_wrapped.scanner.scanner import scan_source
from photography_wrapped.services.library_service import clear_app_thumbnail_cache
from photography_wrapped.services.sources_service import add_or_update_source, get_source_config
from photography_wrapped.services.staging_service import (
    cleanup_incomplete_staging_batch,
    create_staging_batch,
    execute_staging_batch,
)
from photography_wrapped.video.builder import render_annual_video
from photography_wrapped.web.browser_api import query_assets
from photography_wrapped.web.server import create_local_server
from photography_wrapped.web.wrapped_builder import export_web_wrapped
from tests.conftest import FakeMetadataExtractor, make_jpeg_with_exif, snapshot_directory


def test_vuln1_vuln2_vuln13_local_http_server_xss_csrf_dns_rebinding_and_thumb_containment(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "sec_src"
    src_dir.mkdir()
    (src_dir / "hero.jpg").write_bytes(make_jpeg_with_exif())
    add_or_update_source(
        temp_db_path, source_id="s1", name="S1", source_type="local_folder", path=str(src_dir)
    )
    scan_source(temp_db_path, get_source_config(temp_db_path, "s1"), extractor=FakeMetadataExtractor())
    with connect_db(temp_db_path, read_only=True) as conn:
        aid = int(conn.execute("SELECT id FROM media_assets LIMIT 1;").fetchone()["id"])

    cache_dir = tmp_path / "srv_cache"
    cache_dir.mkdir()
    secret_outside = tmp_path / "outside_secret.txt"
    secret_outside.write_text("TOP_SECRET", encoding="utf-8")

    # Tamper thumbnails.cache_path to point outside cache_dir -> /api/thumb MUST refuse (404)
    with connect_db(temp_db_path, read_only=False) as conn:
        conn.execute(
            """
            INSERT INTO thumbnails (asset_id, variant, cache_path, format, width, height, size_bytes, generator, status, created_at, updated_at)
            VALUES (?, 'thumb_400', ?, 'jpg', 100, 100, 10, 'test', 'ok', ?, ?);
            """,
            (aid, str(secret_outside), utc_now_iso(), utc_now_iso()),
        )
        conn.commit()

    srv = create_local_server(temp_db_path, host="127.0.0.1", port=0, cache_dir=cache_dir)
    port = srv.server_address[1]
    csrf_token = getattr(srv, "csrf_token")
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 1. XSS & security headers on browser HTML
        conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn_http.request("GET", "/")
        resp = conn_http.getresponse()
        body = resp.read().decode("utf-8")
        assert resp.status == 200
        assert resp.getheader("X-Content-Type-Options") == "nosniff"
        assert resp.getheader("X-Frame-Options") == "DENY"
        assert "Content-Security-Policy" in dict(resp.getheaders())
        # Zero unsafe inline onclick / onerror string interpolation in browser HTML
        assert 'onclick="markEdited' not in body
        assert 'onerror="this.style' not in body
        conn_http.close()

        # 2. DNS Rebinding defense: foreign Host header MUST be rejected with 403
        conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn_http.request("GET", "/api/assets", headers={"Host": f"evil.com:{port}"})
        resp = conn_http.getresponse()
        resp.read()
        assert resp.status == 403
        conn_http.close()

        # 3. CSRF defense: text/plain POST rejected with 415
        conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn_http.request(
            "POST",
            f"/api/assets/{aid}/override",
            body='{"asset_role":"edited_export"}',
            headers={"Host": f"127.0.0.1:{port}", "Content-Type": "text/plain"},
        )
        resp = conn_http.getresponse()
        resp.read()
        assert resp.status == 415
        conn_http.close()

        # 4. CSRF defense: cross-origin Origin rejected with 403
        conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn_http.request(
            "POST",
            f"/api/assets/{aid}/override",
            body='{"asset_role":"edited_export"}',
            headers={
                "Host": f"127.0.0.1:{port}",
                "Content-Type": "application/json",
                "Origin": "https://evil.example",
            },
        )
        resp = conn_http.getresponse()
        resp.read()
        assert resp.status == 403
        conn_http.close()

        # 5. CSRF defense: same-origin Origin WITHOUT valid CSRF token rejected with 403
        conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn_http.request(
            "POST",
            f"/api/assets/{aid}/override",
            body='{"asset_role":"edited_export"}',
            headers={
                "Host": f"127.0.0.1:{port}",
                "Content-Type": "application/json",
                "Origin": f"http://127.0.0.1:{port}",
                "X-PW-CSRF-Token": "wrong-token",
            },
        )
        resp = conn_http.getresponse()
        resp.read()
        assert resp.status == 403
        conn_http.close()

        # 6. Valid same-origin POST WITH valid CSRF token succeeds (200)
        conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn_http.request(
            "POST",
            f"/api/assets/{aid}/override",
            body='{"asset_role":"edited_export","edit_status":"edited"}',
            headers={
                "Host": f"127.0.0.1:{port}",
                "Content-Type": "application/json",
                "Origin": f"http://127.0.0.1:{port}",
                "X-PW-CSRF-Token": csrf_token,
            },
        )
        resp = conn_http.getresponse()
        resp.read()
        assert resp.status == 200
        conn_http.close()

        # 7. Cache containment on /api/thumb -> outside file NEVER served (404)
        conn_http = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn_http.request("GET", f"/api/thumb/{aid}")
        resp = conn_http.getresponse()
        raw = resp.read()
        assert resp.status == 404
        assert b"TOP_SECRET" not in raw
        conn_http.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_vuln3_and_vuln11_immich_blocks_cross_origin_redirect_and_keeps_utc8_new_year_photo() -> None:
    seen_payloads: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/server/ping":
                self.send_response(302)
                self.send_header("Location", "https://external-login.evil.example/steal")
                self.end_headers()
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen_payloads.append(body)
            # Return Taiwan UTC+8 New Year midnight photo (2026-01-01 00:05+08:00 = 2025-12-31T16:05Z)
            # AND a 2027-01-01 00:05+08:00 photo that falls inside the padded UTC window
            resp = {
                "assets": {
                    "items": [
                        {
                            "id": "ny-2026-taiwan",
                            "type": "IMAGE",
                            "originalFileName": "NY2026.JPG",
                            "localDateTime": "2026-01-01T00:05:00.000Z",
                            "exifInfo": {"dateTimeOriginal": "2026-01-01T00:05:00+08:00"},
                        },
                        {
                            "id": "ny-2027-taiwan",
                            "type": "IMAGE",
                            "originalFileName": "NY2027.JPG",
                            "localDateTime": "2027-01-01T00:05:00.000Z",
                            "exifInfo": {"dateTimeOriginal": "2027-01-01T00:05:00+08:00"},
                        },
                    ],
                    "nextPage": None,
                }
            }
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = HTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        cfg = ImmichConnectionConfig(
            base_url=f"http://127.0.0.1:{port}",
            api_key="super-secret-key",
            cf_access_client_id="cf-id",
            cf_access_client_secret="cf-secret",
            max_retries=0,
        )
        client = ImmichReadOnlyClient(cfg)

        # VULN #3: Cross-origin redirect MUST be blocked before credentials can leak
        with pytest.raises(ImmichClientError, match="安全阻擋"):
            client.test_connection()

        # VULN #11: UTC±14h padded query includes Taiwan Jan 1 00:05+08:00 and excludes 2027 photo!
        assets = client.search_assets(year=2026)
        assert [a["id"] for a in assets] == ["ny-2026-taiwan"]
        assert seen_payloads[0]["takenAfter"] == "2025-12-31T10:00:00.000Z"
        assert seen_payloads[0]["takenBefore"] == "2027-01-01T14:00:00.000Z"
    finally:
        srv.shutdown()
        srv.server_close()


def test_vuln5_all_output_builders_refuse_writing_inside_readonly_source_before_mkdir(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "readonly_photos"
    src_dir.mkdir()
    (src_dir / "IMG_001.JPG").write_bytes(make_jpeg_with_exif())
    before = snapshot_directory(src_dir)

    add_or_update_source(
        temp_db_path, source_id="ro", name="RO", source_type="camera_card", path=str(src_dir)
    )
    scan_source(temp_db_path, get_source_config(temp_db_path, "ro"), extractor=FakeMetadataExtractor())
    create_collection(temp_db_path, slug="c1", title="C1", year=2026)

    with pytest.raises(ValueError, match="Safety violation"):
        export_web_wrapped(temp_db_path, src_dir / "new_web_sub")
    with pytest.raises(ValueError, match="Safety violation"):
        generate_pdf_report(temp_db_path, src_dir / "new_pdf_sub" / "out.pdf")
    with pytest.raises(ValueError, match="Safety violation"):
        export_inventory_csv(temp_db_path, src_dir / "new_csv_sub" / "out.csv")
    with pytest.raises(ValueError, match="Safety violation"):
        export_inventory_json(temp_db_path, src_dir / "new_json_sub" / "out.json")
    with pytest.raises(ValueError, match="Safety violation"):
        export_summary_json(temp_db_path, src_dir / "new_sum_sub" / "sum.json")
    with pytest.raises(ValueError, match="Safety violation"):
        render_annual_video(temp_db_path, "c1", src_dir / "new_vid_sub" / "out.mp4")

    # CRITICAL: ZERO subdirectories or files were created inside src_dir!
    assert snapshot_directory(src_dir) == before


def test_vuln6_pre_resolve_symlink_guard_in_staging_and_cache_cleanup(
    tmp_path: Path, temp_db_path: Path
) -> None:
    # 1. Staging cleanup must NEVER follow a symlink to delete its target file
    export_dir = tmp_path / "exp"
    export_dir.mkdir()
    (export_dir / "a.jpg").write_bytes(make_jpeg_with_exif())
    staging_root = tmp_path / "staging"

    batch = create_staging_batch(temp_db_path, export_dir, staging_root, label="SymTest")
    execute_staging_batch(temp_db_path, batch["batch_id"])

    dest_root = Path(batch["destination_root"])
    victim = dest_root / "important_preexisting.jpg"
    victim.write_bytes(b"DO_NOT_DELETE")
    copied = dest_root / "a.jpg"
    copied.unlink()
    copied.symlink_to(victim)

    with connect_db(temp_db_path, read_only=False) as conn:
        conn.execute("UPDATE import_batches SET status = 'cancelled' WHERE id = ?;", (batch["batch_id"],))
        conn.commit()

    res = cleanup_incomplete_staging_batch(
        temp_db_path, batch["batch_id"], confirm_destination_root=str(dest_root)
    )
    assert res["files_removed"] == 0
    assert victim.is_file() and victim.read_bytes() == b"DO_NOT_DELETE"

    # 2. Cache cleanup must NEVER follow a symlink inside cache_dir
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    cache_victim = cache_dir / "keep_me.jpg"
    cache_victim.write_bytes(b"KEEP")
    cache_link = cache_dir / "thumb_link.jpg"
    cache_link.symlink_to(cache_victim)

    with connect_db(temp_db_path, read_only=False) as conn:
        aid = int(conn.execute("SELECT id FROM media_assets LIMIT 1;").fetchone()["id"]) if conn.execute("SELECT COUNT(*) FROM media_assets;").fetchone()[0] else None
        if aid is None:
            src_dir = tmp_path / "s_cache"
            src_dir.mkdir()
            (src_dir / "p.jpg").write_bytes(make_jpeg_with_exif())
            add_or_update_source(temp_db_path, source_id="sc", name="SC", source_type="local_folder", path=str(src_dir))
            scan_source(temp_db_path, get_source_config(temp_db_path, "sc"), extractor=FakeMetadataExtractor())
    with connect_db(temp_db_path, read_only=False) as conn:
        aid = int(conn.execute("SELECT id FROM media_assets LIMIT 1;").fetchone()["id"])
        conn.execute(
            """
            INSERT INTO thumbnails (asset_id, variant, cache_path, format, width, height, size_bytes, generator, status, created_at, updated_at)
            VALUES (?, 'thumb_400', ?, 'jpg', 100, 100, 4, 'test', 'ok', ?, ?);
            """,
            (aid, str(cache_link), utc_now_iso(), utc_now_iso()),
        )
        conn.commit()

    cres = clear_app_thumbnail_cache(temp_db_path, cache_dir, confirm_cache_dir=str(cache_dir))
    assert cres["files_removed"] == 0
    assert cache_victim.is_file() and cache_victim.read_bytes() == b"KEEP"


def test_vuln8_backup_pruning_sorts_by_timestamp_not_reason_prefix(tmp_path: Path) -> None:
    db_path = tmp_path / "photography.db"
    apply_migrations(db_path, backup_before_migration=False)
    bk_dir = tmp_path / "backups"
    bk_dir.mkdir()

    # Create 5 older `pre_migration` backups (alphabetically > `gui_manual`!)
    for i in range(5):
        old_bk = bk_dir / f"photography_pre_migration_20250101T00000{i}000000Z.db"
        old_bk.write_bytes(b"placeholder")

    # Now create a brand-new `gui_manual` backup with keep_last=3 -> MUST be kept!
    newest = backup_database(db_path, backup_dir=bk_dir, reason="gui_manual", keep_last=3)
    assert newest.is_file(), "Newest gui_manual backup was erroneously pruned by filename sort!"
    remaining = sorted(p.name for p in bk_dir.glob("photography_*.db"))
    assert len(remaining) == 3
    assert newest.name in remaining


def test_vuln9_vuln10_vuln12_vuln13_csv_formula_override_preservation_collection_clear_and_like_escape(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "edge_src"
    src_dir.mkdir()
    (src_dir / "=CMD_100%_IMG_01.jpg").write_bytes(make_jpeg_with_exif())
    (src_dir / "normal_IMGX01.jpg").write_bytes(make_jpeg_with_exif(datetime_original="2026:02:02 12:00:00"))
    add_or_update_source(
        temp_db_path, source_id="ed", name="Edge", source_type="local_folder", path=str(src_dir)
    )
    src_cfg = get_source_config(temp_db_path, "ed")

    # Initial scan with retryable photo metadata error
    class _RetryableErrExtractor(FakeMetadataExtractor):
        def extract_photo(self, path: Path) -> PhotoMetadataRecord:
            return PhotoMetadataRecord(
                metadata_status="timeout", retryable=True, tool_name="exiftool", extracted_at=utc_now_iso()
            )

    scan_source(temp_db_path, src_cfg, extractor=_RetryableErrExtractor())

    with connect_db(temp_db_path, read_only=True) as conn:
        aid = int(conn.execute("SELECT id FROM media_assets ORDER BY id ASC LIMIT 1;").fetchone()["id"])

    # VULN #10: User sets manual captured_at override, then rescan with --retry-errors MUST keep override!
    set_user_override(temp_db_path, aid, captured_at="2026-08-15T20:00:00+08:00", reason="manual fix")
    scan_source(temp_db_path, src_cfg, extractor=FakeMetadataExtractor(), retry_errors=True)
    with connect_db(temp_db_path, read_only=True) as conn:
        pm = conn.execute(
            "SELECT captured_at_local, captured_at_source, camera_model FROM photo_metadata WHERE asset_id = ?;",
            (aid,),
        ).fetchone()
    assert pm["captured_at_local"] == "2026-08-15T20:00:00+08:00"
    assert pm["captured_at_source"] == "user_override"
    assert pm["camera_model"] == "X-M5"  # Camera info still enriched!

    # VULN #9: CSV formula injection neutralized on leading '=' filename
    csv_out = tmp_path / "out.csv"
    export_inventory_csv(temp_db_path, csv_out)
    with csv_out.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    fnames = [r["file_name"] for r in rows]
    assert "'=CMD_100%_IMG_01.jpg" in fnames

    # VULN #13: LIKE wildcards '%' and '_' matched literally (IMG_01 does NOT match IMGX01!)
    q_res = query_assets(temp_db_path, search="IMG_01")
    assert q_res["total"] == 1
    assert q_res["items"][0]["file_name"] == "=CMD_100%_IMG_01.jpg"

    # VULN #12: Collection item text fields can be explicitly cleared with ""
    create_collection(temp_db_path, slug="picks", title="Picks", year=2026)
    add_to_collection(temp_db_path, "picks", aid, title="Hello", caption="Note", display_location="Taipei")
    # Omitting fields (None) preserves them
    add_to_collection(temp_db_path, "picks", aid)
    col = get_collection(temp_db_path, "picks")
    assert col["items"][0]["title"] == "Hello"
    assert col["items"][0]["display_location"] == "Taipei"
    # Passing "" explicitly clears them to None
    add_to_collection(temp_db_path, "picks", aid, title="", caption="", display_location="")
    col2 = get_collection(temp_db_path, "picks")
    assert col2["items"][0]["title"] is None
    assert col2["items"][0]["caption"] is None
    assert col2["items"][0]["display_location"] is None
