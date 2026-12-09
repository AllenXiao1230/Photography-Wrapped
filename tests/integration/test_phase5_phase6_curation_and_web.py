"""Integration & safety tests for Phase 5 (Thumbnails, Labels, Collections, Local Asset Browser) & Phase 6 (Web Wrapped)."""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from photography_wrapped.cli import main as cli_main
from photography_wrapped.db import connect_db
from photography_wrapped.exports.export_runs import list_export_runs
from photography_wrapped.media.thumbnails import (
    ThumbnailSafetyError,
    generate_thumbnails_batch,
)
from photography_wrapped.review.collections import (
    add_to_collection,
    create_collection,
    export_collection_photos,
    get_collection,
    reorder_collection,
    set_collection_cover,
)
from photography_wrapped.review.labels import list_labels, tag_asset, untag_asset
from photography_wrapped.scanner.scanner import scan_source
from photography_wrapped.web.browser_api import query_assets
from photography_wrapped.web.server import create_local_server
from photography_wrapped.web.wrapped_builder import export_web_wrapped
from tests.conftest import (
    FakeMetadataExtractor,
    make_jpeg_with_exif,
    make_raf_bytes,
    make_source_config,
    snapshot_directory,
)


def test_phase5_thumbnails_cache_isolation_labels_collections_and_copy_only_export(
    tmp_path: Path, temp_db_path: Path
) -> None:
    src_dir = tmp_path / "source_photos"
    src_dir.mkdir()
    p1_bytes = make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original="2026:05:10 14:30:00")
    p2_bytes = make_jpeg_with_exif(make="FUJIFILM", model="X-M5", datetime_original="2026:08:20 18:00:00")
    (src_dir / "shot_a.jpg").write_bytes(p1_bytes)
    (src_dir / "shot_a_dup.jpg").write_bytes(p1_bytes)  # exact duplicate
    (src_dir / "shot_b.jpg").write_bytes(p2_bytes)
    (src_dir / "raw_a.RAF").write_bytes(make_raf_bytes(b"raw-a"))

    before_src = snapshot_directory(src_dir)
    source = make_source_config("xm5", src_dir, source_type="local_folder")
    scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())

    with connect_db(temp_db_path, read_only=True) as conn:
        ids = {
            r["file_name"]: int(r["asset_id"])
            for r in conn.execute("SELECT file_name, asset_id FROM file_locations;").fetchall()
        }
    a_id = ids["shot_a.jpg"]
    b_id = ids["shot_b.jpg"]

    # Safety check: refusing thumbnail cache inside source directory!
    with pytest.raises(ThumbnailSafetyError):
        generate_thumbnails_batch(temp_db_path, cache_dir=src_dir / "thumbs")

    # Generate thumbnails in isolated app cache
    cache_dir = tmp_path / "app_cache"
    thumb_stats = generate_thumbnails_batch(temp_db_path, cache_dir=cache_dir)
    assert thumb_stats["ok"] >= 2  # at least the two valid JPEGs via sips/ffmpeg
    assert snapshot_directory(src_dir) == before_src

    # Labels & tagging
    tag_asset(temp_db_path, a_id, "街拍", category="theme")
    tag_asset(temp_db_path, a_id, "台北", category="trip")
    tag_asset(temp_db_path, b_id, "街拍", category="theme")
    labels = list_labels(temp_db_path)
    assert any(l["name"] == "街拍" and l["asset_count"] == 2 for l in labels)
    assert untag_asset(temp_db_path, a_id, "台北") is True

    # Curated collection + ordering + cover + copy-only export
    create_collection(
        temp_db_path,
        slug="best-2026",
        title="2026 年度精選",
        year=2026,
        description="精選街頭與旅行紀錄",
    )
    add_to_collection(
        temp_db_path,
        "best-2026",
        a_id,
        title="夏日台北",
        caption="黃昏街景",
        display_location="台北市",
        hide_location=False,
    )
    add_to_collection(
        temp_db_path,
        "best-2026",
        b_id,
        title="私密街角",
        display_location="我家門口",
        hide_location=True,  # Must remain hidden in exports!
    )
    reorder_collection(temp_db_path, "best-2026", [b_id, a_id])
    set_collection_cover(temp_db_path, "best-2026", b_id)

    col = get_collection(temp_db_path, "best-2026")
    assert [it["asset_id"] for it in col["items"]] == [b_id, a_id]
    assert col["cover_asset_id"] == b_id

    # Safety check: refusing to export collection into source directory
    with pytest.raises(ValueError, match="read-only source"):
        export_collection_photos(temp_db_path, "best-2026", src_dir / "exported")

    # Original copy-only export
    exp_dir = tmp_path / "exported_collection"
    exp_res = export_collection_photos(temp_db_path, "best-2026", exp_dir, mode="original")
    assert exp_res["items_exported"] == 2
    manifest = json.loads(Path(exp_res["manifest_path"]).read_text(encoding="utf-8"))
    assert [it["asset_id"] for it in manifest["items"]] == [b_id, a_id]
    assert manifest["items"][0]["display_location"] is None  # hide_location=True respected!
    assert manifest["items"][1]["display_location"] == "台北市"
    assert (exp_dir / manifest["items"][0]["exported_file"]).is_file()

    # Resized copy export
    exp_resized = tmp_path / "exported_resized"
    exp_res2 = export_collection_photos(
        temp_db_path, "best-2026", exp_resized, mode="resized", max_edge=800
    )
    assert exp_res2["items_exported"] == 2

    # Source directory 100% untouched throughout thumbnails & exports!
    assert snapshot_directory(src_dir) == before_src

    # Asset Browser query API filters & privacy check
    res_dup = query_assets(temp_db_path, has_duplicates=True)
    assert res_dup["total"] == 1
    assert res_dup["items"][0]["asset_id"] == a_id
    assert res_dup["items"][0]["physical_copy_count"] == 2

    res_lbl = query_assets(temp_db_path, label="街拍", collection_slug="best-2026")
    assert res_lbl["total"] == 2
    api_text = json.dumps(res_lbl)
    assert str(src_dir) not in api_text
    assert "SECRET12345" not in api_text


def test_phase5_phase6_localhost_server_security_and_offline_web_wrapped_bundle(
    tmp_path: Path, temp_db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src_dir = tmp_path / "web_src"
    src_dir.mkdir()
    (src_dir / "hero.jpg").write_bytes(make_jpeg_with_exif())
    source = make_source_config("xm5", src_dir)
    scan_source(temp_db_path, source, extractor=FakeMetadataExtractor())

    with connect_db(temp_db_path, read_only=True) as conn:
        hero_id = int(conn.execute("SELECT id FROM media_assets LIMIT 1;").fetchone()["id"])

    create_collection(temp_db_path, slug="top-2026", title="年度代表作", year=2026)
    add_to_collection(temp_db_path, "top-2026", hero_id, title="年度封面", caption="2026 代表作")

    # Security invariant: non-localhost bind MUST be refused!
    with pytest.raises(ValueError, match="non-localhost"):
        create_local_server(temp_db_path, host="0.0.0.0", port=0)

    # Start real localhost server on ephemeral port 0
    cache_dir = tmp_path / "srv_cache"
    server = create_local_server(temp_db_path, host="127.0.0.1", port=0, cache_dir=cache_dir, year=2026)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{port}"
        with urllib.request.urlopen(f"{base}/") as resp:
            assert resp.status == 200
            html_browser = resp.read().decode("utf-8")
            assert "本機素材瀏覽器" in html_browser

        with urllib.request.urlopen(f"{base}/wrapped") as resp:
            assert resp.status == 200
            html_wrapped = resp.read().decode("utf-8")
            assert "Photography Wrapped 2026" in html_wrapped
            assert "年度代表作" in html_wrapped

        with urllib.request.urlopen(f"{base}/api/assets") as resp:
            assets_data = json.loads(resp.read().decode("utf-8"))
            assert assets_data["total"] == 1

        with urllib.request.urlopen(f"{base}/api/thumb/{hero_id}") as resp:
            assert resp.status == 200
            assert resp.headers["Content-Type"].startswith("image/")
            assert len(resp.read()) > 100

        # POST manual classification override via local HTTP API
        req = urllib.request.Request(
            f"{base}/api/assets/{hero_id}/override",
            data=json.dumps(
                {"asset_role": "edited_export", "edit_status": "edited", "reason": "ui_click"}
            ).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            ov_resp = json.loads(resp.read().decode("utf-8"))
            assert ov_resp["override"]["asset_role"] == "edited_export"
    finally:
        server.shutdown()
        server.server_close()

    # Phase 6: Static offline Interactive Web Wrapped bundle export
    web_out = tmp_path / "web_bundle"
    bundle = export_web_wrapped(
        temp_db_path,
        web_out,
        year=2026,
        cache_dir=cache_dir,
    )
    assert Path(bundle["index_path"]).is_file()
    assert Path(bundle["analytics_path"]).is_file()
    assert bundle["thumbs_bundled"] == 1
    index_text = Path(bundle["index_path"]).read_text(encoding="utf-8")
    for section_id in (
        "page-cover",
        "page-overview",
        "page-timeline",
        "page-gear",
        "page-places",
        "page-selected",
        "page-quality",
    ):
        assert section_id in index_text
    # Ensure zero exact raw GPS coordinates or serial numbers leaked into static bundle
    assert "SECRET12345" not in index_text
    assert "25.033" not in index_text

    # Export run recorded
    runs = list_export_runs(temp_db_path, export_type="web_wrapped")
    assert len(runs) == 1
    assert runs[0]["analytics_sha256"] == bundle["analytics_sha256"]

    # CLI check for exports list & collections list
    assert cli_main(["--db", str(temp_db_path), "collections", "list", "--json"]) == 0
    assert cli_main(["--db", str(temp_db_path), "exports", "list", "--json"]) == 0
    capsys.readouterr()
