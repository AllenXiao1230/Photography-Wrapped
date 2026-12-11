"""Localhost-only Asset Browser & Interactive Wrapped HTTP Server (Phase 5 & Phase 6).

Security invariants (Master Plan §15):
- Strictly binds ONLY to loopback addresses (127.0.0.1 / localhost / ::1).
- Validates Host header on every request to defeat DNS Rebinding.
- Enforces JSON Content-Type, same-origin / Sec-Fetch-Site checks, and per-instance
  CSRF token on browser POST mutations.
- Escapes all dynamic DOM values and sets CSP / nosniff / X-Frame-Options headers.
- Enforces cache-directory containment on thumbnail serving.
"""

from __future__ import annotations

import json
import mimetypes
import re
import secrets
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
MAX_JSON_BODY_BYTES = 1024 * 1024


def _render_browser_html(csrf_token: str) -> str:
    safe_token = json.dumps(csrf_token)
    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Photography Wrapped — 本機素材瀏覽器</title>
<style>
  :root {{ --bg:#0f1115; --panel:#171a21; --panel2:#202531; --text:#eef1f7; --muted:#98a2b3; --accent:#f59e0b; --border:#2a3140; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--text); font-family:"PingFang TC","Noto Sans TC",-apple-system,sans-serif; }}
  header {{ display:flex; justify-content:space-between; align-items:center; padding:14px 22px; background:var(--panel); border-bottom:1px solid var(--border); }}
  .brand {{ font-weight:700; color:var(--accent); }}
  a.btn, button.btn {{ padding:6px 12px; border-radius:8px; border:1px solid var(--border); background:var(--panel2); color:var(--text); cursor:pointer; text-decoration:none; font-size:13px; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:10px; padding:14px 22px; background:var(--panel); border-bottom:1px solid var(--border); }}
  select, input {{ background:var(--panel2); color:var(--text); border:1px solid var(--border); border-radius:8px; padding:6px 10px; font-size:13px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fill, minmax(260px,1fr)); gap:16px; padding:20px 22px; }}
  .card {{ background:var(--panel); border:1px solid var(--border); border-radius:12px; overflow:hidden; display:flex; flex-direction:column; }}
  .thumb {{ aspect-ratio:4/3; background:var(--panel2); display:flex; align-items:center; justify-content:center; color:var(--muted); overflow:hidden; }}
  .thumb img {{ width:100%; height:100%; object-fit:cover; }}
  .meta {{ padding:12px; font-size:12px; display:flex; flex-direction:column; gap:5px; }}
  .badge {{ display:inline-block; padding:2px 6px; border-radius:999px; background:var(--panel2); border:1px solid var(--border); color:var(--accent); font-size:11px; margin-right:4px; }}
  .actions {{ display:flex; flex-wrap:wrap; gap:6px; margin-top:6px; }}
  .muted {{ color:var(--muted); }}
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
const CSRF_TOKEN = {safe_token};
function esc(s) {{
  return String(s ?? '').replace(/[&<>"']/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}}[c]));
}}
async function loadCollections() {{
  const res = await fetch('/api/collections');
  const data = await res.json();
  const sel = document.getElementById('fCol');
  sel.innerHTML = '';
  const allOpt = document.createElement('option');
  allOpt.value = '';
  allOpt.textContent = '全部精選集';
  sel.appendChild(allOpt);
  for (const c of (data.collections || [])) {{
    const opt = document.createElement('option');
    opt.value = String(c.slug ?? '');
    opt.textContent = `${{c.title ?? ''}} (${{c.item_count ?? 0}})`;
    sel.appendChild(opt);
  }}
}}
async function loadAssets() {{
  const q = new URLSearchParams();
  const s = document.getElementById('fSearch').value.trim();
  if (s) q.set('search', s);
  for (const [id, key] of [['fMedia','media_type'],['fRole','asset_role'],['fEdit','edit_status'],['fDup','has_duplicates'],['fCol','collection']]) {{
    const v = document.getElementById(id).value;
    if (v) q.set(key, v);
  }}
  const res = await fetch('/api/assets?' + q.toString());
  const data = await res.json();
  document.getElementById('statusText').textContent = `顯示 ${{data.items.length}} / 共 ${{data.total}} 筆唯一素材`;
  const grid = document.getElementById('assetGrid');
  grid.innerHTML = '';
  for (const it of (data.items || [])) {{
    const aid = Number(it.asset_id);
    const card = document.createElement('div');
    card.className = 'card';

    const thumb = document.createElement('div');
    thumb.className = 'thumb';
    const img = document.createElement('img');
    img.loading = 'lazy';
    img.src = `/api/thumb/${{aid}}`;
    img.alt = String(it.file_name ?? '');
    img.addEventListener('error', () => {{
      thumb.textContent = `${{String(it.file_format || '').toUpperCase()}} #${{aid}}`;
    }});
    thumb.appendChild(img);
    card.appendChild(thumb);

    const meta = document.createElement('div');
    meta.className = 'meta';

    const fname = document.createElement('div');
    fname.style.fontWeight = '600';
    fname.style.wordBreak = 'break-all';
    fname.textContent = String(it.file_name ?? '');
    meta.appendChild(fname);

    const badges = document.createElement('div');
    for (const btxt of [it.file_format, it.asset_role, it.edit_status]) {{
      const sp = document.createElement('span');
      sp.className = 'badge';
      sp.textContent = String(btxt ?? '');
      badges.appendChild(sp);
    }}
    meta.appendChild(badges);

    const addLine = (txt) => {{
      const d = document.createElement('div');
      d.className = 'muted';
      d.textContent = txt;
      meta.appendChild(d);
    }};
    addLine(`時間：${{it.captured_at || '無'}} (${{it.timezone_status || 'unknown'}})`);
    addLine(`器材：${{it.camera_model || '-'}} / ${{it.lens_model || '-'}}`);
    addLine(`來源：${{(it.source_ids || []).join(', ')}} · 副本 ${{it.physical_copy_count ?? 0}} · #${{it.sha256_short || ''}}`);
    addLine(`標籤：${{(it.labels || []).join(', ') || '無'}} · 關聯 ${{(it.relations || []).length}}`);

    const actions = document.createElement('div');
    actions.className = 'actions';
    const btnEd = document.createElement('button');
    btnEd.className = 'btn';
    btnEd.type = 'button';
    btnEd.textContent = '標為成品';
    btnEd.addEventListener('click', () => markEdited(aid));
    const btnOrig = document.createElement('button');
    btnOrig.className = 'btn';
    btnOrig.type = 'button';
    btnOrig.textContent = '標為原始檔';
    btnOrig.addEventListener('click', () => markOriginal(aid));
    actions.appendChild(btnEd);
    actions.appendChild(btnOrig);
    meta.appendChild(actions);

    card.appendChild(meta);
    grid.appendChild(card);
  }}
}}
async function postJson(url, payload) {{
  await fetch(url, {{
    method: 'POST',
    headers: {{
      'Content-Type': 'application/json',
      'X-PW-CSRF-Token': CSRF_TOKEN,
    }},
    body: JSON.stringify(payload),
  }});
}}
async function markEdited(id) {{
  await postJson(`/api/assets/${{id}}/override`, {{
    asset_role: 'edited_export', edit_status: 'edited', reason: 'browser_manual_review'
  }});
  loadAssets();
}}
async function markOriginal(id) {{
  await postJson(`/api/assets/${{id}}/override`, {{
    asset_role: 'camera_original', edit_status: 'original', reason: 'browser_manual_review'
  }});
  loadAssets();
}}
document.getElementById('btnApply').addEventListener('click', loadAssets);
loadCollections();
loadAssets();
</script>
</body>
</html>
"""


def _extract_host_only(host_header: str) -> str:
    raw = (host_header or "").strip().lower()
    if raw.startswith("["):
        end = raw.find("]")
        return raw[1:end] if end > 0 else raw
    return raw.split(":", 1)[0]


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
    csrf_token = secrets.token_urlsafe(24)

    class RequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Silence noisy stderr request logging (avoids leaking query strings/paths)
            return

        def _send_security_headers(self, *, is_html: bool = False) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            if is_html:
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                    "script-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
                )

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers(is_html=False)
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, body: str, status: int = HTTPStatus.OK) -> None:
            raw = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self._send_security_headers(is_html=True)
            self.end_headers()
            self.wfile.write(raw)

        def _validate_loopback_host(self) -> bool:
            """Defeat DNS Rebinding by rejecting any non-loopback Host header."""
            host_hdr = self.headers.get("Host")
            if not host_hdr:
                return True
            hostname = _extract_host_only(host_hdr)
            if hostname not in ALLOWED_LOOPBACK_HOSTS:
                self._send_json({"error": "forbidden_host"}, status=HTTPStatus.FORBIDDEN)
                return False
            return True

        def _validate_post_csrf_and_content_type(self) -> bool:
            """Defeat cross-origin CSRF on POST mutations."""
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if ctype != "application/json":
                self._send_json(
                    {"error": "unsupported_media_type_require_application_json"},
                    status=HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
                )
                return False

            fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if fetch_site and fetch_site not in ("same-origin", "none"):
                self._send_json({"error": "forbidden_cross_site_request"}, status=HTTPStatus.FORBIDDEN)
                return False

            origin = (self.headers.get("Origin") or "").strip()
            if origin:
                parsed_origin = urlparse(origin)
                origin_host = (parsed_origin.hostname or "").lower()
                srv_port = self.server.server_address[1]
                if (
                    parsed_origin.scheme != "http"
                    or origin_host not in ALLOWED_LOOPBACK_HOSTS
                    or parsed_origin.port != srv_port
                ):
                    self._send_json({"error": "forbidden_origin"}, status=HTTPStatus.FORBIDDEN)
                    return False
                # Browser requests sending Origin MUST also carry our per-instance CSRF token
                sent_token = (self.headers.get("X-PW-CSRF-Token") or "").strip()
                if not secrets.compare_digest(sent_token, csrf_token):
                    self._send_json({"error": "invalid_csrf_token"}, status=HTTPStatus.FORBIDDEN)
                    return False

            referer = (self.headers.get("Referer") or "").strip()
            if referer:
                parsed_ref = urlparse(referer)
                ref_host = (parsed_ref.hostname or "").lower()
                if ref_host not in ALLOWED_LOOPBACK_HOSTS:
                    self._send_json({"error": "forbidden_referer"}, status=HTTPStatus.FORBIDDEN)
                    return False
            return True

        def _read_json_body(self) -> dict[str, Any]:
            raw_len = self.headers.get("Content-Length", "0").strip()
            try:
                length = int(raw_len)
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header") from exc
            if length < 0:
                raise ValueError("Negative Content-Length header")
            if length > MAX_JSON_BODY_BYTES:
                raise OverflowError("Request body exceeds 1 MB limit")
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            parsed = json.loads(raw.decode("utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("JSON request body must be an object")
            return parsed

        def do_GET(self) -> None:  # noqa: N802
            if not self._validate_loopback_host():
                return

            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            def q1(name: str) -> str | None:
                vals = qs.get(name)
                return vals[0] if vals else None

            try:
                if path in ("/", "/browser"):
                    self._send_html(_render_browser_html(csrf_token))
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
                            try:
                                res = generate_asset_thumbnail(
                                    resolved_db, aid, cache_dir=resolved_cache, variant="video_poster"
                                )
                                if res["status"] == "ok":
                                    cached = Path(res["cache_path"])
                            except Exception:
                                cached = None
                    # Strict cache-directory containment guard (prevents arbitrary file read via DB path)
                    if (
                        cached is None
                        or cached.is_symlink()
                        or not cached.resolve().is_relative_to(resolved_cache)
                        or not cached.is_file()
                    ):
                        self._send_json({"error": "thumbnail_unavailable"}, status=HTTPStatus.NOT_FOUND)
                        return
                    data = cached.read_bytes()
                    ctype = mimetypes.guess_type(str(cached))[0] or "image/jpeg"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self._send_security_headers(is_html=False)
                    self.end_headers()
                    self.wfile.write(data)
                    return

                self._send_json({"error": "not_found"}, status=HTTPStatus.NOT_FOUND)
            except ValueError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

        def do_POST(self) -> None:  # noqa: N802
            if not self._validate_loopback_host():
                return
            if not self._validate_post_csrf_and_content_type():
                return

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
            except OverflowError as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.REQUEST_ENTITY_TOO_LARGE)
            except (ValueError, KeyError, json.JSONDecodeError) as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    srv = ThreadingHTTPServer((host, int(port)), RequestHandler)
    srv.csrf_token = csrf_token  # type: ignore[attr-defined]
    return srv
