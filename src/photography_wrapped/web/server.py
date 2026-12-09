"""Localhost-only Asset Browser & Interactive Wrapped HTTP Server (Phase 5 & Phase 6).

Security invariant (Master Plan §15):
- Strictly binds ONLY to loopback addresses (127.0.0.1 / localhost).
- Refuses non-localhost hosts to prevent accidental LAN/public exposure.
"""

from __future__ import annotations

import json
import mimetypes
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from photography_wrapped.exports.report_data import build_annual_analytics_snapshot
from photography_wrapped.media.thumbnails import (
    DEFAULT_CACHE_DIR,
    generate_asset_thumbnail,
    get_cached_thumbnail_path,
)
from photography_wrapped.review.collections import (
    add_to_collection,
    create_collection,
    get_collection,
    list_collections,
    reorder_collection,
    set_collection_cover,
)
from photography_wrapped.review.corrections import set_user_override
from photography_wrapped.review.labels import list_labels, tag_asset, untag_asset
from photography_wrapped.scanner.relations import review_relation
from photography_wrapped.web.browser_api import query_assets
from photography_wrapped.web.wrapped_builder import render_wrapped_html

ALLOWED_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

BROWSER_HTML = """<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Photography Wrapped — 本機素材瀏覽器</title>
<style>
  :root { --bg:#0f1115; --panel:#171a21; --panel2:#202531; --text:#eef1f7; --muted:#98a2b3; --accent:#f59e0b; --border:#2a3140; }
  * { box-sizing:border-box; }
  body { margin:0; background:var(--bg); color:var(--text); font-family:"PingFang TC","Noto Sans TC",-apple-system,sans-serif; }
  header { display:flex; justify-content:space-between; align-items:center; padding:14px 22px; background:var(--panel); border-bottom:1px solid var(--border); }
  .brand { font-weight:700; color:var(--accent); }
  a.btn, button.btn { padding:6px 12px; border-radius:8px; border:1px solid var(--border); background:var(--panel2); color:var(--text); cursor:pointer; text-decoration:none; font-size:13px; }
  .filters { display:flex; flex-wrap:wrap; gap:10px; padding:14px 22px; background:var(--panel); border-bottom:1px solid var(--border); }
  select, input { background:var(--panel2); color:var(--text); border:1px solid var(--border); border-radius:8px; padding:6px 10px; font-size:13px; }
  .grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(260px,1fr)); gap:16px; padding:20px 22px; }
  .card { background:var(--panel); border:1px solid var(--border); border-radius:12px; overflow:hidden; display:flex; flex-direction:column; }
  .thumb { aspect-ratio:4/3; background:var(--panel2); display:flex; align-items:center; justify-content:center; color:var(--muted); overflow:hidden; }
  .thumb img { width:100%; height:100%; object-fit:cover; }
  .meta { padding:12px; font-size:12px; display:flex; flex-direction:column; gap:5px; }
  .badge { display:inline-block; padding:2px 6px; border-radius:999px; background:var(--panel2); border:1px solid var(--border); color:var(--accent); font-size:11px; margin-right:4px; }
  .actions { display:flex; flex-wrap:wrap; gap:6px; margin-top:6px; }
  .muted { color:var(--muted); }
</style>
</head>
<body>
<header>
  <div class="brand">Photography Wrapped — 本機素材瀏覽器 (127.0.0.1 唯讀保護)</div>
  <div style="display:flex; gap:10px;">
    <a class="btn" href="/wrapped">前往年度回顧網頁</a>
  </div>
</header>
<div class="filters">
  <input id="fSearch" placeholder="搜尋檔名 / 路徑 / SHA256..." />
  <select id="fMedia"><option value="">全部媒體</option><option value="photo">照片</option><option value="video">影片</option><option value="audio">音訊</option><option value="sidecar">Sidecar</option></select>
  <select id="fRole"><option value="">全部分類角色</option><option value="camera_original">camera_original</option><option value="phone_original">phone_original</option><option value="edited_export">edited_export</option><option value="jpeg_unclassified">jpeg_unclassified</option><option value="unknown">unknown</option></select>
  <select id="fEdit"><option value="">全部編輯狀態</option><option value="original">original</option><option value="edited">edited</option><option value="possibly_edited">possibly_edited</option><option value="unknown">unknown</option></select>
  <select id="fDup"><option value="">副本篩選</option><option value="true">有多個實體副本</option><option value="false">僅單一副本</option></select>
  <select id="fCol"><option value="">全部精選集</option></select>
  <button class="btn" id="btnApply">套用篩選</button>
  <span id="statusText" class="muted" style="align-self:center; margin-left:auto;"></span>
</div>
<div class="grid" id="assetGrid"></div>
<script>
async function loadCollections() {
  const res = await fetch('/api/collections');
  const data = await res.json();
  const sel = document.getElementById('fCol');
  sel.innerHTML = '<option value="">全部精選集</option>' +
    (data.collections || []).map(c => `<option value="${c.slug}">${c.title} (${c.item_count})</option>`).join('');
}
async function loadAssets() {
  const q = new URLSearchParams();
  const s = document.getElementById('fSearch').value.trim();
  if (s) q.set('search', s);
  for (const [id, key] of [['fMedia','media_type'],['fRole','asset_role'],['fEdit','edit_status'],['fDup','has_duplicates'],['fCol','collection']]) {
    const v = document.getElementById(id).value;
    if (v) q.set(key, v);
  }
  const res = await fetch('/api/assets?' + q.toString());
  const data = await res.json();
  document.getElementById('statusText').textContent = `顯示 ${data.items.length} / 共 ${data.total} 筆唯一素材`;
  const grid = document.getElementById('assetGrid');
  grid.innerHTML = data.items.map(it => `
    <div class="card">
      <div class="thumb"><img loading="lazy" src="/api/thumb/${it.asset_id}" onerror="this.style.display='none'; this.parentElement.textContent='${it.file_format.toUpperCase()} #${it.asset_id}';" /></div>
      <div class="meta">
        <div style="font-weight:600; word-break:break-all;">${it.file_name}</div>
        <div><span class="badge">${it.file_format}</span><span class="badge">${it.asset_role}</span><span class="badge">${it.edit_status}</span></div>
        <div class="muted">時間：${it.captured_at || '無'} (${it.timezone_status})</div>
        <div class="muted">器材：${it.camera_model || '-'} / ${it.lens_model || '-'}</div>
        <div class="muted">來源：${it.source_ids.join(', ')} · 副本 ${it.physical_copy_count} · #${it.sha256_short}</div>
        <div class="muted">標籤：${it.labels.join(', ') || '無'} · 關聯 ${it.relations.length}</div>
        <div class="actions">
          <button class="btn" onclick="markEdited(${it.asset_id})">標為成品</button>
          <button class="btn" onclick="markOriginal(${it.asset_id})">標為原始檔</button>
        </div>
      </div>
    </div>`).join('');
}
async function markEdited(id) {
  await fetch(`/api/assets/${id}/override`, {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({asset_role:'edited_export', edit_status:'edited', reason:'browser_manual_review'})
  });
  loadAssets();
}
async function markOriginal(id) {
  await fetch(`/api/assets/${id}/override`, {
    method:'POST', headers:{'Content-Type':'application/json'},
    body:JSON.stringify({asset_role:'camera_original', edit_status:'original', reason:'browser_manual_review'})
  });
  loadAssets();
}
document.getElementById('btnApply').addEventListener('click', loadAssets);
loadCollections();
loadAssets();
</script>
</body>
</html>
"""


def create_local_server(
    db_path: Path,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    cache_dir: Path = DEFAULT_CACHE_DIR,
    year: int | None = None,
) -> ThreadingHTTPServer:
    """Create a localhost-only ThreadingHTTPServer for the Asset Browser & Web Wrapped."""
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(
            f"Security violation: refusing to bind non-localhost address {host!r}. "
            "Use '127.0.0.1' or 'localhost'."
        )

    resolved_db = Path(db_path).expanduser().resolve()
    resolved_cache = Path(cache_dir).expanduser().resolve()

    class RequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Silence noisy stderr request logging (avoids leaking query strings/paths)
            return

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, body: str, status: int = HTTPStatus.OK) -> None:
            raw = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 1024 * 1024))
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            def q1(name: str) -> str | None:
                vals = qs.get(name)
                return vals[0] if vals else None

            try:
                if path in ("/", "/browser"):
                    self._send_html(BROWSER_HTML)
                    return

                if path == "/wrapped":
                    req_year = int(q1("year")) if q1("year") else year
                    snap = build_annual_analytics_snapshot(resolved_db, year=req_year)
                    thumb_map: dict[int, str] = {}
                    for col in snap.get("selected_works", {}).get("collections", []):
                        if col.get("cover_asset_id"):
                            cid = int(col["cover_asset_id"])
                            thumb_map[cid] = f"/api/thumb/{cid}"
                        for it in col.get("items", []):
                            aid = int(it["asset_id"])
                            thumb_map[aid] = f"/api/thumb/{aid}"
                    self._send_html(
                        render_wrapped_html(snap, thumb_url_map=thumb_map, is_live_server=True)
                    )
                    return

                if path == "/api/analytics":
                    req_year = int(q1("year")) if q1("year") else year
                    snap = build_annual_analytics_snapshot(resolved_db, year=req_year)
                    self._send_json(snap)
                    return

                if path == "/api/assets":
                    dup_str = q1("has_duplicates")
                    has_dup = True if dup_str == "true" else (False if dup_str == "false" else None)
                    result = query_assets(
                        resolved_db,
                        year=int(q1("year")) if q1("year") else None,
                        month=q1("month"),
                        media_type=q1("media_type"),
                        file_format=q1("file_format"),
                        asset_role=q1("asset_role"),
                        edit_status=q1("edit_status"),
                        camera_model=q1("camera_model"),
                        lens_model=q1("lens_model"),
                        source_id=q1("source_id"),
                        metadata_status=q1("metadata_status"),
                        label=q1("label"),
                        collection_slug=q1("collection"),
                        has_duplicates=has_dup,
                        search=q1("search"),
                        sort_by=q1("sort") or "captured_desc",
                        limit=int(q1("limit")) if q1("limit") else 60,
                        offset=int(q1("offset")) if q1("offset") else 0,
                    )
                    self._send_json(result)
                    return

                if path == "/api/labels":
                    self._send_json({"labels": list_labels(resolved_db)})
                    return

                if path == "/api/collections":
                    self._send_json({"collections": list_collections(resolved_db)})
                    return

                m_col = re.match(r"^/api/collections/([a-zA-Z0-9_-]+)$", path)
                if m_col:
                    self._send_json(get_collection(resolved_db, m_col.group(1)))
                    return

                m_thumb = re.match(r"^/api/thumb/(\d+)$", path)
                if m_thumb:
                    aid = int(m_thumb.group(1))
                    variant = q1("variant") or "thumb_400"
                    cached = get_cached_thumbnail_path(resolved_db, aid, variant=variant)
                    if cached is None:
                        try:
                            res = generate_asset_thumbnail(
                                resolved_db, aid, cache_dir=resolved_cache, variant=variant
                            )
                            if res["status"] == "ok":
                                cached = Path(res["cache_path"])
                        except Exception:
                            # Retry video_poster if asset is a video
                            try:
                                res = generate_asset_thumbnail(
                                    resolved_db, aid, cache_dir=resolved_cache, variant="video_poster"
                                )
                                if res["status"] == "ok":
                                    cached = Path(res["cache_path"])
                            except Exception:
                                cached = None
                    if cached is None or not cached.is_file():
                        self._send_json({"error": "thumbnail_unavailable"}, status=HTTPStatus.NOT_FOUND)
                        return
                    data = cached.read_bytes()
                    ctype = mimetypes.guess_type(str(cached))[0] or "image/jpeg"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return

                self._send_json({"error": "not_found"}, status=HTTPStatus.NOT_FOUND)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()

                m_ov = re.match(r"^/api/assets/(\d+)/override$", path)
                if m_ov:
                    aid = int(m_ov.group(1))
                    rec = set_user_override(
                        resolved_db,
                        aid,
                        asset_role=body.get("asset_role"),
                        edit_status=body.get("edit_status"),
                        captured_at=body.get("captured_at"),
                        hide_gps=body.get("hide_gps"),
                        reason=body.get("reason"),
                    )
                    self._send_json({"override": rec.__dict__})
                    return

                m_lbl = re.match(r"^/api/assets/(\d+)/labels$", path)
                if m_lbl:
                    aid = int(m_lbl.group(1))
                    action = body.get("action", "add")
                    if action == "remove":
                        removed = untag_asset(resolved_db, aid, str(body["name"]))
                        self._send_json({"removed": removed})
                    else:
                        res = tag_asset(
                            resolved_db,
                            aid,
                            str(body["name"]),
                            category=str(body.get("category", "general")),
                        )
                        self._send_json(res)
                    return

                if path == "/api/collections":
                    col = create_collection(
                        resolved_db,
                        slug=str(body["slug"]),
                        title=str(body["title"]),
                        year=body.get("year"),
                        description=body.get("description"),
                    )
                    self._send_json({"collection": col}, status=HTTPStatus.CREATED)
                    return

                m_c_items = re.match(r"^/api/collections/([a-zA-Z0-9_-]+)/items$", path)
                if m_c_items:
                    item = add_to_collection(
                        resolved_db,
                        m_c_items.group(1),
                        int(body["asset_id"]),
                        title=body.get("title"),
                        caption=body.get("caption"),
                        display_date=body.get("display_date"),
                        display_location=body.get("display_location"),
                        hide_location=bool(body.get("hide_location", True)),
                        include_in_pdf=bool(body.get("include_in_pdf", True)),
                        include_in_video=bool(body.get("include_in_video", True)),
                    )
                    self._send_json({"item": item})
                    return

                m_c_order = re.match(r"^/api/collections/([a-zA-Z0-9_-]+)/reorder$", path)
                if m_c_order:
                    order = reorder_collection(
                        resolved_db,
                        m_c_order.group(1),
                        [int(x) for x in body.get("asset_ids", [])],
                    )
                    self._send_json({"ordered_asset_ids": order})
                    return

                m_c_cover = re.match(r"^/api/collections/([a-zA-Z0-9_-]+)/cover$", path)
                if m_c_cover:
                    col = set_collection_cover(
                        resolved_db, m_c_cover.group(1), int(body["asset_id"])
                    )
                    self._send_json({"collection": col})
                    return

                m_rel = re.match(r"^/api/relations/(\d+)/review$", path)
                if m_rel:
                    updated = review_relation(
                        resolved_db, int(m_rel.group(1)), str(body["status"])
                    )
                    self._send_json({"relation": updated})
                    return

                self._send_json({"error": "not_found"}, status=HTTPStatus.NOT_FOUND)
            except (ValueError, KeyError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    return ThreadingHTTPServer((host, int(port)), RequestHandler)
