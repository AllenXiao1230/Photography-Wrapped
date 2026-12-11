"""Strictly read-only Immich REST API client supporting Tailscale, self-signed HTTPS, and Cloudflare proxy."""

from __future__ import annotations

import hashlib
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from photography_wrapped import __version__

TRANSIENT_HTTP_CODES = frozenset({408, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524})
USER_AGENT = f"PhotographyWrapped/{__version__} (macOS; ImmichReadOnlySync)"
MAX_JSON_RESPONSE_BYTES = 64 * 1024 * 1024


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse cross-origin or HTTPS->HTTP redirects so API keys & CF secrets NEVER leak."""

    def __init__(self, allowed_scheme: str, allowed_netloc: str) -> None:
        super().__init__()
        self._allowed_scheme = allowed_scheme.lower()
        self._allowed_netloc = allowed_netloc.lower()

    def redirect_request(  # type: ignore[override]
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        parsed = urllib.parse.urlparse(newurl)
        new_scheme = parsed.scheme.lower()
        new_netloc = parsed.netloc.lower()
        downgraded = self._allowed_scheme == "https" and new_scheme != "https"
        if new_netloc != self._allowed_netloc or downgraded:
            raise ImmichClientError(
                f"安全阻擋：Immich 伺服器重導向至不同主機或降級協定 ({new_scheme}://{new_netloc})，"
                "已拒絕傳送 API Key 與憑證（若啟用 Cloudflare Access，請確認 Service Token 設定正確）。"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class ImmichClientError(RuntimeError):
    """Raised when an Immich read-only API request fails."""


@dataclass
class ImmichConnectionConfig:
    """Connection parameters for a self-hosted Immich server (strictly read-only usage)."""

    base_url: str
    api_key: str
    verify_tls: bool = True
    ca_bundle_path: str | None = None
    cf_access_client_id: str | None = None
    cf_access_client_secret: str | None = None
    timeout_seconds: float = 120.0
    max_retries: int = 3

    def normalized_api_base(self) -> str:
        raw = self.base_url.strip().rstrip("/")
        parsed = urllib.parse.urlparse(raw)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ImmichClientError(
                f"無效的 Immich 伺服器網址：{self.base_url!r}（請以 http:// 或 https:// 開頭）"
            )
        if raw.endswith("/api"):
            return raw
        return f"{raw}/api"

    def sanitized_host(self) -> str:
        parsed = urllib.parse.urlparse(self.base_url.strip())
        return parsed.netloc or "immich"

    def to_safe_dict(self) -> dict[str, Any]:
        """Serialize connection metadata WITHOUT secrets (safe for manifests and logs)."""
        return {
            "base_url": self.base_url.strip().rstrip("/"),
            "verify_tls": self.verify_tls,
            "has_ca_bundle": bool(self.ca_bundle_path),
            "has_cf_access": bool(self.cf_access_client_id and self.cf_access_client_secret),
            "timeout_seconds": self.timeout_seconds,
        }

    def to_worker_dict(self) -> dict[str, Any]:
        """Full dict for passing privately to isolated worker process (never logged)."""
        return {
            "base_url": self.base_url,
            "api_key": self.api_key,
            "verify_tls": self.verify_tls,
            "ca_bundle_path": self.ca_bundle_path,
            "cf_access_client_id": self.cf_access_client_id,
            "cf_access_client_secret": self.cf_access_client_secret,
            "timeout_seconds": self.timeout_seconds,
            "max_retries": self.max_retries,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ImmichConnectionConfig":
        return cls(
            base_url=str(data.get("base_url") or "").strip(),
            api_key=str(data.get("api_key") or "").strip(),
            verify_tls=bool(data.get("verify_tls", True)),
            ca_bundle_path=(str(data["ca_bundle_path"]).strip() or None)
            if data.get("ca_bundle_path")
            else None,
            cf_access_client_id=(str(data["cf_access_client_id"]).strip() or None)
            if data.get("cf_access_client_id")
            else None,
            cf_access_client_secret=(str(data["cf_access_client_secret"]).strip() or None)
            if data.get("cf_access_client_secret")
            else None,
            timeout_seconds=float(data.get("timeout_seconds", 120.0)),
            max_retries=max(0, int(data.get("max_retries", 3))),
        )

    def __repr__(self) -> str:
        return (
            f"ImmichConnectionConfig(base_url={self.base_url!r}, "
            f"verify_tls={self.verify_tls!r}, api_key='***')"
        )


def _build_ssl_context(cfg: ImmichConnectionConfig) -> ssl.SSLContext | None:
    if not cfg.base_url.strip().lower().startswith("https://"):
        return None
    if not cfg.verify_tls:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    if cfg.ca_bundle_path:
        ca_p = Path(cfg.ca_bundle_path).expanduser()
        if not ca_p.is_file():
            raise ImmichClientError(f"找不到指定的自訂 CA 憑證檔：{ca_p}")
        return ssl.create_default_context(cafile=str(ca_p))
    return ssl.create_default_context()


def _format_http_error(exc: urllib.error.HTTPError, endpoint: str) -> str:
    code = exc.code
    if code in (401, 403):
        return (
            f"Immich 驗證或權限失敗 (HTTP {code}, {endpoint})：請確認 API Key 是否正確、"
            "已勾選唯讀權限（asset.read, asset.download, album.read, server.read）；"
            "若啟用 Cloudflare Access，請填入 CF-Access Service Token。"
        )
    if code in (520, 521, 522, 523, 524):
        return (
            f"Cloudflare 代理連線逾時或來源伺服器無回應 (HTTP {code}, {endpoint})。"
            "可稍後按 Resume 續傳，或直接改用 Tailscale IP 連線以避開 Cloudflare 代理逾時。"
        )
    return f"Immich 伺服器回傳 HTTP {code} ({endpoint})：{exc.reason}"


def _format_url_error(exc: urllib.error.URLError, endpoint: str) -> str:
    reason = exc.reason
    if isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(reason):
        return (
            f"TLS 憑證驗證失敗 ({endpoint})：{reason}。"
            "若伺服器使用自簽憑證，請勾選「允許自簽憑證（跳過 TLS 驗證）」或指定自訂 CA 憑證檔。"
        )
    return f"無法連線至 Immich 伺服器 ({endpoint})：{reason}。請確認 Tailscale 已連線且伺服器位址正確。"


class ImmichReadOnlyClient:
    """Strictly read-only Immich HTTP/HTTPS client (NEVER calls write/delete APIs)."""

    def __init__(self, config: ImmichConnectionConfig) -> None:
        if not config.api_key.strip():
            raise ImmichClientError("請先輸入 Immich 唯讀 API Key。")
        self.config = config
        self.api_base = config.normalized_api_base()
        self._ssl_context = _build_ssl_context(config)
        parsed_base = urllib.parse.urlparse(self.api_base)
        handlers: list[Any] = [
            _SameOriginRedirectHandler(parsed_base.scheme, parsed_base.netloc),
            urllib.request.HTTPSHandler(context=self._ssl_context),
        ]
        self._opener = urllib.request.build_opener(*handlers)

    def _headers(self, *, accept: str = "application/json", content_type: str | None = None) -> dict[str, str]:
        hdrs = {
            "x-api-key": self.config.api_key.strip(),
            "Accept": accept,
            "User-Agent": USER_AGENT,
        }
        if content_type:
            hdrs["Content-Type"] = content_type
        if self.config.cf_access_client_id and self.config.cf_access_client_secret:
            hdrs["CF-Access-Client-Id"] = self.config.cf_access_client_id.strip()
            hdrs["CF-Access-Client-Secret"] = self.config.cf_access_client_secret.strip()
        return hdrs

    def _request_json(
        self,
        method: str,
        endpoint: str,
        *,
        body: dict[str, Any] | None = None,
    ) -> Any:
        # Strict read-only guard: ONLY GET and POST /search/metadata are ever permitted!
        allowed = (method == "GET") or (method == "POST" and endpoint.startswith("/search/"))
        if not allowed:
            raise ImmichClientError(
                f"安全阻擋：唯讀 Immich client 禁止呼叫 {method} {endpoint}"
            )

        url = f"{self.api_base}{endpoint}"
        data_bytes = json.dumps(body).encode("utf-8") if body is not None else None
        headers = self._headers(
            accept="application/json",
            content_type="application/json" if data_bytes is not None else None,
        )

        last_err: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
            try:
                with self._opener.open(req, timeout=self.config.timeout_seconds) as resp:
                    raw = resp.read(MAX_JSON_RESPONSE_BYTES + 1)
                    if len(raw) > MAX_JSON_RESPONSE_BYTES:
                        raise ImmichClientError(
                            f"Immich 回應超過大小上限 ({MAX_JSON_RESPONSE_BYTES // (1024 * 1024)} MB): {endpoint}"
                        )
                    if not raw:
                        return {}
                    return json.loads(raw.decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last_err = ImmichClientError(_format_http_error(exc, endpoint))
                if exc.code in TRANSIENT_HTTP_CODES and attempt < self.config.max_retries:
                    time.sleep(min(4.0, 0.5 * (2**attempt)))
                    continue
                raise last_err from exc
            except urllib.error.URLError as exc:
                last_err = ImmichClientError(_format_url_error(exc, endpoint))
                # Don't retry SSL certificate failures
                if isinstance(exc.reason, ssl.SSLCertVerificationError):
                    raise last_err from exc
                if attempt < self.config.max_retries:
                    time.sleep(min(4.0, 0.5 * (2**attempt)))
                    continue
                raise last_err from exc
            except TimeoutError as exc:
                last_err = ImmichClientError(f"連線 Immich 逾時 ({endpoint})：{exc}")
                if attempt < self.config.max_retries:
                    time.sleep(min(4.0, 0.5 * (2**attempt)))
                    continue
                raise last_err from exc
            except json.JSONDecodeError as exc:
                raise ImmichClientError(
                    f"Immich 回傳非 JSON 內容 ({endpoint})；若使用 Cloudflare Access 或反向代理，"
                    "可能被導向登入頁。"
                ) from exc

        assert last_err is not None
        raise last_err

    def test_connection(self) -> dict[str, Any]:
        """Verify server reachability, Immich version, and API key authentication (read-only)."""
        ping = self._request_json("GET", "/server/ping")
        version = self._request_json("GET", "/server/version")
        user = self._request_json("GET", "/users/me")
        ver_str = (
            f"{version.get('major', '?')}.{version.get('minor', '?')}.{version.get('patch', '?')}"
            if isinstance(version, dict)
            else str(version)
        )
        return {
            "ok": True,
            "ping": ping.get("res") if isinstance(ping, dict) else str(ping),
            "version": ver_str,
            "user_name": user.get("name") or user.get("email") or "authenticated",
            "user_id": user.get("id"),
            "verify_tls": self.config.verify_tls,
            "host": self.config.sanitized_host(),
        }

    def list_albums(self) -> list[dict[str, Any]]:
        """Return all readable Immich albums."""
        data = self._request_json("GET", "/albums")
        if not isinstance(data, list):
            return []
        out: list[dict[str, Any]] = []
        for a in data:
            if isinstance(a, dict) and a.get("id"):
                out.append(
                    {
                        "id": str(a["id"]),
                        "albumName": str(a.get("albumName") or "未命名相簿"),
                        "assetCount": int(a.get("assetCount") or 0),
                    }
                )
        return sorted(out, key=lambda x: x["albumName"].lower())

    def get_album(self, album_id: str) -> dict[str, Any]:
        """Fetch a single album including its asset list."""
        safe_id = urllib.parse.quote(album_id.strip(), safe="")
        data = self._request_json("GET", f"/albums/{safe_id}")
        return data if isinstance(data, dict) else {}

    def get_asset(self, asset_id: str) -> dict[str, Any] | None:
        safe_id = urllib.parse.quote(asset_id.strip(), safe="")
        try:
            data = self._request_json("GET", f"/assets/{safe_id}")
            return data if isinstance(data, dict) else None
        except ImmichClientError:
            return None

    def search_assets(
        self,
        *,
        year: int | None = None,
        album_id: str | None = None,
        favorites_only: bool = False,
        include_videos: bool = True,
        include_live_photo_videos: bool = True,
        page_size: int = 250,
    ) -> list[dict[str, Any]]:
        """Query Immich assets with read-only metadata search or album listing."""
        raw_items: list[dict[str, Any]] = []

        if album_id:
            alb = self.get_album(album_id)
            for item in alb.get("assets") or []:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                if favorites_only and not item.get("isFavorite"):
                    continue
                if not include_videos and str(item.get("type") or "").upper() == "VIDEO":
                    continue
                if year is not None:
                    dt_str = str(item.get("localDateTime") or item.get("fileCreatedAt") or "")
                    if not dt_str.startswith(f"{year:04d}"):
                        continue
                raw_items.append(item)
        else:
            page = 1
            seen_pages: set[int] = set()
            while page not in seen_pages:
                seen_pages.add(page)
                payload: dict[str, Any] = {
                    "page": page,
                    "size": max(1, min(1000, int(page_size))),
                    "withExif": True,
                    "isTrashed": False,
                }
                if year is not None:
                    # Pad UTC bounds by +/-14h so local-time photos across UTC-12..UTC+14
                    # (e.g., Taiwan UTC+8 Jan 1 00:00-07:59) are never dropped by UTC query edges.
                    payload["takenAfter"] = f"{year - 1:04d}-12-31T10:00:00.000Z"
                    payload["takenBefore"] = f"{year + 1:04d}-01-01T14:00:00.000Z"
                if favorites_only:
                    payload["isFavorite"] = True
                if not include_videos:
                    payload["type"] = "IMAGE"

                resp = self._request_json("POST", "/search/metadata", body=payload)
                assets_obj = resp.get("assets") if isinstance(resp, dict) else {}
                items = assets_obj.get("items") if isinstance(assets_obj, dict) else []
                if not items:
                    break
                for it in items:
                    if isinstance(it, dict) and it.get("id"):
                        if not include_videos and str(it.get("type") or "").upper() == "VIDEO":
                            continue
                        if year is not None:
                            exif_dt = (it.get("exifInfo") or {}).get("dateTimeOriginal")
                            local_dt = str(it.get("localDateTime") or exif_dt or it.get("fileCreatedAt") or "")
                            if local_dt and len(local_dt) >= 4 and local_dt[:4].isdigit():
                                if int(local_dt[:4]) != year:
                                    continue
                        raw_items.append(it)
                next_page = assets_obj.get("nextPage") if isinstance(assets_obj, dict) else None
                if next_page is None or str(next_page).strip() == "":
                    break
                try:
                    page = int(next_page)
                except ValueError:
                    break

        # Deduplicate by Immich asset id while preserving order
        by_id: dict[str, dict[str, Any]] = {}
        for it in raw_items:
            aid = str(it["id"])
            if aid not in by_id:
                by_id[aid] = it

        # Include Live Photo companion MOV videos if present and not already fetched
        if include_videos and include_live_photo_videos:
            live_ids = [
                str(it["livePhotoVideoId"])
                for it in list(by_id.values())
                if it.get("livePhotoVideoId") and str(it["livePhotoVideoId"]) not in by_id
            ]
            for lvid in live_ids:
                comp = self.get_asset(lvid)
                if comp and comp.get("id"):
                    by_id[str(comp["id"])] = comp

        return list(by_id.values())

    def download_original_to_path(
        self,
        asset_id: str,
        dest_tmp_path: Path,
        *,
        chunk_size: int = 256 * 1024,
        cancel_check: Callable[[], bool] | None = None,
    ) -> tuple[int, str]:
        """Stream original un-transcoded bytes from Immich to `dest_tmp_path` and return (bytes, sha256)."""
        safe_id = urllib.parse.quote(asset_id.strip(), safe="")
        endpoint = f"/assets/{safe_id}/original"
        url = f"{self.api_base}{endpoint}"
        headers = self._headers(accept="*/*")

        last_err: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            req = urllib.request.Request(url, headers=headers, method="GET")
            try:
                hasher = hashlib.sha256()
                total_bytes = 0
                with self._opener.open(
                    req, timeout=self.config.timeout_seconds
                ) as resp, open(dest_tmp_path, "wb") as out_f:
                    while True:
                        if cancel_check is not None and cancel_check():
                            raise InterruptedError("Download cancelled by user")
                        chunk = resp.read(chunk_size)
                        if not chunk:
                            break
                        out_f.write(chunk)
                        hasher.update(chunk)
                        total_bytes += len(chunk)
                return total_bytes, hasher.hexdigest()
            except InterruptedError:
                dest_tmp_path.unlink(missing_ok=True)
                raise
            except urllib.error.HTTPError as exc:
                dest_tmp_path.unlink(missing_ok=True)
                last_err = ImmichClientError(_format_http_error(exc, endpoint))
                if exc.code in TRANSIENT_HTTP_CODES and attempt < self.config.max_retries:
                    time.sleep(min(4.0, 0.5 * (2**attempt)))
                    continue
                raise last_err from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                dest_tmp_path.unlink(missing_ok=True)
                if isinstance(exc, urllib.error.URLError):
                    last_err = ImmichClientError(_format_url_error(exc, endpoint))
                    if isinstance(exc.reason, ssl.SSLCertVerificationError):
                        raise last_err from exc
                else:
                    last_err = ImmichClientError(f"下載原檔中斷 ({endpoint})：{exc}")
                if attempt < self.config.max_retries:
                    time.sleep(min(4.0, 0.5 * (2**attempt)))
                    continue
                raise last_err from exc

        assert last_err is not None
        raise last_err
