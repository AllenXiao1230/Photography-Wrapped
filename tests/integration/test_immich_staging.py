"""Integration & safety tests for Immich Read-Only API -> Local Staging (self-signed HTTPS, Cloudflare retries, resume & labels)."""

from __future__ import annotations

import json
import os
import shutil
import ssl
import subprocess
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from photography_wrapped.exports.pdf_report import generate_pdf_report
from photography_wrapped.exports.report_data import build_annual_analytics_snapshot
from photography_wrapped.ingestion.immich_client import (
    ImmichClientError,
    ImmichConnectionConfig,
)
from photography_wrapped.review.corrections import set_user_override
from photography_wrapped.review.labels import get_asset_labels
from photography_wrapped.scanner.relations import list_relations
from photography_wrapped.scanner.scanner import scan_source
from photography_wrapped.services.immich_service import (
    apply_immich_labels_for_batch,
    create_immich_staging_batch,
    execute_immich_staging_batch,
    load_immich_config,
    preview_immich_import,
    save_immich_config,
    sync_immich_metadata_only,
    test_immich_connection,
)
from photography_wrapped.web.wrapped_builder import export_web_wrapped
from photography_wrapped.services.sources_service import add_or_update_source, get_source_config
from photography_wrapped.workers.job_control import JobController, JobEvent
from tests.conftest import make_jpeg_with_exif


class _MockImmichState:
    def __init__(self, assets: dict[str, tuple[dict[str, Any], bytes]], albums: dict[str, dict[str, Any]]) -> None:
        self.assets = assets
        self.albums = albums
        self.api_key = "test-readonly-key-123"
        self.require_cf_headers = False
        self.transient_524_remaining = 0
        self.methods_seen: list[tuple[str, str]] = []
        self.last_headers: dict[str, str] = {}


def start_mock_immich_server(
    state: _MockImmichState, *, ssl_context: ssl.SSLContext | None = None
) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

        def _check_auth(self) -> bool:
            state.methods_seen.append((self.command, self.path))
            state.last_headers = {k.lower(): v for k, v in self.headers.items()}
            if self.headers.get("x-api-key") != state.api_key:
                self.send_response(401)
                self.end_headers()
                return False
            if state.require_cf_headers:
                if (
                    self.headers.get("CF-Access-Client-Id") != "cf-id-ok"
                    or self.headers.get("CF-Access-Client-Secret") != "cf-secret-ok"
                ):
                    self.send_response(403)
                    self.end_headers()
                    return False
            return True

        def _send_json(self, obj: Any, status: int = 200) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            if self.path == "/api/server/ping":
                self._send_json({"res": "pong"})
                return
            if self.path == "/api/server/version":
                self._send_json({"major": 1, "minor": 132, "patch": 3})
                return
            if self.path == "/api/users/me":
                self._send_json({"id": "user-1", "name": "Allen", "email": "allen@local"})
                return
            if self.path == "/api/albums":
                self._send_json(
                    [
                        {
                            "id": aid,
                            "albumName": alb["albumName"],
                            "assetCount": len(alb["assets"]),
                        }
                        for aid, alb in state.albums.items()
                    ]
                )
                return
            if self.path.startswith("/api/albums/"):
                alb_id = self.path.removeprefix("/api/albums/")
                alb = state.albums.get(alb_id)
                if alb is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self._send_json(alb)
                return
            if self.path.startswith("/api/assets/") and self.path.endswith("/original"):
                if state.transient_524_remaining > 0:
                    state.transient_524_remaining -= 1
                    self.send_response(524)
                    self.end_headers()
                    return
                aid = self.path.removeprefix("/api/assets/").removesuffix("/original")
                entry = state.assets.get(aid)
                if entry is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                _meta, blob = entry
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)
                return
            if self.path.startswith("/api/assets/"):
                aid = self.path.removeprefix("/api/assets/")
                entry = state.assets.get(aid)
                if entry is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self._send_json(entry[0])
                return
            self.send_response(404)
            self.end_headers()

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            if self.path == "/api/search/metadata":
                length = int(self.headers.get("Content-Length") or "0")
                body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
                items = [meta for meta, _ in state.assets.values()]
                if body.get("isFavorite"):
                    items = [x for x in items if x.get("isFavorite")]
                def _parse_iso(val: Any) -> datetime | None:
                    if not val:
                        return None
                    s = str(val).strip()
                    if s.endswith("Z"):
                        s = s[:-1] + "+00:00"
                    try:
                        dt = datetime.fromisoformat(s)
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=timezone.utc)
                        return dt.astimezone(timezone.utc)
                    except ValueError:
                        return None

                taken_after = _parse_iso(body.get("takenAfter"))
                taken_before = _parse_iso(body.get("takenBefore"))
                if taken_after is not None or taken_before is not None:
                    filtered = []
                    for x in items:
                        dt = _parse_iso(
                            x.get("fileCreatedAt")
                            or (x.get("exifInfo") or {}).get("dateTimeOriginal")
                            or x.get("localDateTime")
                        )
                        if dt is None:
                            continue
                        if taken_after is not None and dt < taken_after:
                            continue
                        if taken_before is not None and dt > taken_before:
                            continue
                        filtered.append(x)
                    items = filtered
                self._send_json({"assets": {"items": items, "nextPage": None, "total": len(items)}})
                return
            self.send_response(405)
            self.end_headers()

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    if ssl_context is not None:
        srv.socket = ssl_context.wrap_socket(srv.socket, server_side=True)
    port = srv.server_address[1]
    scheme = "https" if ssl_context is not None else "http"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"{scheme}://127.0.0.1:{port}"


def _make_sample_immich_state() -> _MockImmichState:
    img1 = make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original="2026:05:10 14:30:00")
    img2 = make_jpeg_with_exif(make="Apple", model="iPhone 16 Pro", datetime_original="2026:06:15 18:00:00")
    img3 = make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original="2026:06:20 09:15:00")
    a1 = {
        "id": "asset-uuid-1",
        "type": "IMAGE",
        "originalFileName": "DSCF0001.JPG",
        "localDateTime": "2026-05-10T14:30:00.000Z",
        "isFavorite": True,
        "exifInfo": {"fileSizeInByte": len(img1)},
    }
    a2 = {
        "id": "asset-uuid-2",
        "type": "IMAGE",
        "originalFileName": "IMG_2026.JPG",
        "localDateTime": "2026-06-15T18:00:00.000Z",
        "isFavorite": False,
        "exifInfo": {"fileSizeInByte": len(img2)},
    }
    a3 = {
        "id": "asset-uuid-3",
        "type": "IMAGE",
        "originalFileName": "IMG_2026.JPG",  # Same filename in same month -> disambiguated cleanly!
        "localDateTime": "2026-06-20T09:15:00.000Z",
        "isFavorite": True,
        "exifInfo": {"fileSizeInByte": len(img3)},
    }
    albums = {
        "alb-kyoto": {
            "id": "alb-kyoto",
            "albumName": "京都 2026",
            "assets": [a1, a3],
        }
    }
    return _MockImmichState(
        assets={"asset-uuid-1": (a1, img1), "asset-uuid-2": (a2, img2), "asset-uuid-3": (a3, img3)},
        albums=albums,
    )


def test_immich_self_signed_https_cf_access_headers_and_strict_tls_error(tmp_path: Path) -> None:
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("openssl not installed")

    cert_file = tmp_path / "cert.pem"
    key_file = tmp_path / "key.pem"
    proc = subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-keyout",
            str(key_file),
            "-out",
            str(cert_file),
            "-days",
            "1",
            "-nodes",
            "-subj",
            "/CN=127.0.0.1",
        ],
        capture_output=True,
        check=False,
    )
    assert proc.returncode == 0

    srv_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    srv_ssl.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))

    state = _make_sample_immich_state()
    state.require_cf_headers = True
    srv, base_url = start_mock_immich_server(state, ssl_context=srv_ssl)
    try:
        # 1. With verify_tls=True (default), self-signed HTTPS MUST fail cleanly with actionable TLS guidance
        strict_cfg = ImmichConnectionConfig(
            base_url=base_url,
            api_key=state.api_key,
            verify_tls=True,
            cf_access_client_id="cf-id-ok",
            cf_access_client_secret="cf-secret-ok",
            max_retries=0,
        )
        with pytest.raises(ImmichClientError, match="TLS 憑證驗證失敗"):
            test_immich_connection(strict_cfg)

        # 2. With verify_tls=False (user opt-in for self-signed HTTPS) + Cloudflare Access headers -> succeeds!
        insecure_cfg = ImmichConnectionConfig(
            base_url=base_url,
            api_key=state.api_key,
            verify_tls=False,
            cf_access_client_id="cf-id-ok",
            cf_access_client_secret="cf-secret-ok",
            max_retries=1,
        )
        res = test_immich_connection(insecure_cfg)
        assert res["ok"] is True
        assert res["version"] == "1.132.3"
        assert res["user_name"] == "Allen"
        assert "PhotographyWrapped" in state.last_headers.get("user-agent", "")

        # 3. Saved config file enforces strict 0600 owner-only permissions
        cfg_file = save_immich_config(tmp_path / "immich_connection.json", insecure_cfg)
        assert (os.stat(cfg_file).st_mode & 0o777) == 0o600
        loaded = load_immich_config(cfg_file)
        assert loaded is not None and loaded.verify_tls is False and loaded.cf_access_client_id == "cf-id-ok"
    finally:
        srv.shutdown()
        srv.server_close()


def test_immich_staging_preview_cloudflare_524_retry_pause_resume_collision_and_label_sync(
    tmp_path: Path, temp_db_path: Path
) -> None:
    state = _make_sample_immich_state()
    state.transient_524_remaining = 1  # Simulate transient Cloudflare 524 timeout recovered by retry!
    srv, base_url = start_mock_immich_server(state)
    try:
        cfg = ImmichConnectionConfig(
            base_url=base_url,
            api_key=state.api_key,
            verify_tls=True,
            max_retries=2,
        )
        staging_root = tmp_path / "staging"

        # Pre-create a conflicting file at 2026/05/DSCF0001.JPG -> MUST NOT BE OVERWRITTEN!
        conflict_path = staging_root / "Immich_2026" / "2026" / "05" / "DSCF0001.JPG"
        conflict_path.parent.mkdir(parents=True)
        conflict_bytes = b"pre-existing-different-content"
        conflict_path.write_bytes(conflict_bytes)

        # 1. Read-only preview writes zero files
        preview = preview_immich_import(cfg, staging_root, label="Immich_2026", year=2026)
        assert preview["files_total"] == 3
        assert preview["photos_count"] == 3
        assert preview["favorites_count"] == 2
        assert preview["existing_on_disk"] == 1
        assert conflict_path.read_bytes() == conflict_bytes

        # 2. Create batch and pause after 1st file
        created = create_immich_staging_batch(
            temp_db_path, cfg, staging_root, label="Immich_2026", year=2026
        )
        batch_id = int(created["batch_id"])

        ctrl = JobController()

        def _pause_once(ev: JobEvent) -> None:
            if ev.event_type == "progress":
                ctrl.request_pause()

        ctrl = JobController(event_callback=_pause_once)
        paused = execute_immich_staging_batch(temp_db_path, batch_id, cfg, control=ctrl)
        assert paused["status"] == "paused"

        # 3. Resume batch to completion -> recovers from Cloudflare 524 retry, never overwrites collision
        resumed = execute_immich_staging_batch(temp_db_path, batch_id, cfg)
        assert resumed["status"] == "completed_with_collisions"
        assert resumed["files_copied"] == 2  # asset-uuid-2 & asset-uuid-3
        assert resumed["collisions"] == 1  # asset-uuid-1 collided with conflict_path
        assert conflict_path.read_bytes() == conflict_bytes
        assert Path(resumed["manifest_path"]).is_file()

        # Verify strictly read-only API methods (ZERO DELETE/PUT/PATCH!)
        for method, path in state.methods_seen:
            assert method in ("GET", "POST")
            if method == "POST":
                assert path == "/api/search/metadata"

        # 4. Scan Immich staging folder -> sync Immich Favorites & Album names to SQLite labels!
        dest_root = Path(resumed["destination_root"])
        add_or_update_source(
            temp_db_path,
            source_id="staging-immich",
            name="Staging Immich 2026",
            source_type="staging",
            path=str(dest_root),
        )
        scan_res = scan_source(temp_db_path, get_source_config(temp_db_path, "staging-immich"))
        assert scan_res.status in ("completed", "completed_with_errors")  # conflict_path isn't valid JPEG

        sync_res = apply_immich_labels_for_batch(temp_db_path, batch_id)
        assert sync_res["matched_assets"] == 2
        assert sync_res["favorites_tagged"] == 1  # asset-uuid-3
        assert sync_res["album_tags_applied"] == 1  # "京都 2026" on asset-uuid-3

        # Verify label persisted in SQLite
        from photography_wrapped.db import connect_db

        with connect_db(temp_db_path, read_only=True) as conn:
            aids = [int(r[0]) for r in conn.execute("SELECT id FROM media_assets;").fetchall()]
        all_labels = {
            lb["name"] for aid in aids for lb in get_asset_labels(temp_db_path, aid)
        }
        assert "Immich:Favorite" in all_labels
        assert "Immich:京都 2026" in all_labels
    finally:
        srv.shutdown()
        srv.server_close()


def test_immich_metadata_only_zero_media_download_full_analytics_and_outputs(
    tmp_path: Path, temp_db_path: Path
) -> None:
    import base64

    p1 = {
        "id": "im-photo-1",
        "type": "IMAGE",
        "checksum": base64.b64encode(bytes.fromhex("11" * 20)).decode("ascii"),
        "originalFileName": "DSCF9001.RAF",
        "localDateTime": "2026-04-12T10:20:00+08:00",
        "isFavorite": True,
        "livePhotoVideoId": "im-vid-1",
        "exifInfo": {
            "make": "FUJIFILM",
            "model": "X-M5",
            "lensModel": "XF23mmF2 R WR",
            "focalLength": 23.0,
            "fNumber": 2.0,
            "exposureTime": "1/250",
            "iso": 400,
            "exifImageWidth": 6240,
            "exifImageHeight": 4160,
            "fileSizeInByte": 32_000_000,
            "dateTimeOriginal": "2026-04-12T10:20:00+08:00",
            "latitude": 25.0330,
            "longitude": 121.5654,
        },
    }
    v1 = {
        "id": "im-vid-1",
        "type": "VIDEO",
        "checksum": base64.b64encode(bytes.fromhex("22" * 20)).decode("ascii"),
        "originalFileName": "IMG_9001.MOV",
        "localDateTime": "2026-04-12T10:20:00+08:00",
        "duration": "0:00:03.250",
        "isFavorite": False,
        "exifInfo": {
            "make": "Apple",
            "model": "iPhone 16 Pro",
            "exifImageWidth": 3840,
            "exifImageHeight": 2160,
            "fileSizeInByte": 18_000_000,
            "dateTimeOriginal": "2026-04-12T10:20:00+08:00",
        },
    }
    state = _MockImmichState(
        assets={"im-photo-1": (p1, b"NEVER-DOWNLOADED"), "im-vid-1": (v1, b"NEVER-DOWNLOADED")},
        albums={"alb-spring": {"id": "alb-spring", "albumName": "春遊", "assets": [p1]}},
    )
    srv, base_url = start_mock_immich_server(state)
    try:
        cfg = ImmichConnectionConfig(base_url=base_url, api_key=state.api_key)
        res = sync_immich_metadata_only(temp_db_path, cfg, source_id="immich-2026", year=2026)

        # CRITICAL: ZERO /original requests hit Immich server & 0 media bytes downloaded!
        assert res["mode"] == "metadata_only"
        assert res["media_bytes_downloaded"] == 0
        assert res["files_processed"] == 2
        assert res["photos_indexed"] == 1
        assert res["videos_indexed"] == 1
        assert res["favorites_tagged"] == 1
        assert res["album_tags_applied"] == 1
        assert res["live_photo_relations_created"] == 1
        assert not any(path.endswith("/original") for _, path in state.methods_seen)

        # Full analytics snapshot works 100% from metadata-only DB
        snap = build_annual_analytics_snapshot(temp_db_path, year=2026)
        assert snap["overview"]["unique_assets"] == 2
        assert snap["equipment"]["cameras"][0]["camera_model"] == "X-M5"
        assert snap["equipment"]["lenses"][0]["lens_model"] == "XF23mmF2 R WR"
        assert snap["equipment"]["videos"]["total_duration_seconds"] == 3.25
        assert snap["locations"]["clusters_count"] == 1

        # Live Photo relation recorded
        rels = list_relations(temp_db_path)
        assert any(r["relation_type"] == "live_photo_pair" for r in rels)

        # Web Wrapped & A4 PDF Report both succeed cleanly with ZERO local media files!
        web_res = export_web_wrapped(temp_db_path, tmp_path / "web_meta_only", year=2026)
        assert Path(web_res["index_path"]).is_file()
        pdf_res = generate_pdf_report(temp_db_path, tmp_path / "report_meta_only.pdf", year=2026)
        assert Path(pdf_res["pdf_path"]).read_bytes().startswith(b"%PDF-")

        # Re-sync is idempotent and preserves manual user override
        from photography_wrapped.db import connect_db

        with connect_db(temp_db_path, read_only=True) as conn:
            photo_aid = int(
                conn.execute("SELECT id FROM media_assets WHERE media_type = 'photo';").fetchone()[0]
            )
        set_user_override(
            temp_db_path, photo_aid, asset_role="edited_export", edit_status="edited", reason="user lock"
        )
        res2 = sync_immich_metadata_only(temp_db_path, cfg, source_id="immich-2026", year=2026)
        assert res2["assets_created"] == 0
        with connect_db(temp_db_path, read_only=True) as conn:
            row = conn.execute(
                "SELECT asset_role, classification_method FROM media_assets WHERE id = ?;",
                (photo_aid,),
            ).fetchone()
        assert row["asset_role"] == "edited_export"
        assert row["classification_method"] == "user"
    finally:
        srv.shutdown()
        srv.server_close()
