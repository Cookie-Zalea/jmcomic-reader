from __future__ import annotations

import json
import hmac
import logging
import mimetypes
import re
import threading
import time
import traceback
from dataclasses import dataclass, field
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from socketserver import ThreadingMixIn
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse
from http.server import HTTPServer

from config import API_VERSION, DEFAULT_STATE, INSTALL_ID, VERSION, WEB_DIR, normalize_domain
from account_favorites import AccountFavorites
from images import ImagePipeline
from book_downloads import BookDownloads
from entry_probe import measure_images, measure_lines
from jm_source import CATEGORIES, JmError, JmSource
from state_store import StateStore

log = logging.getLogger("jmreader.server")

MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
}

CSP = (
    "default-src 'self'; "
    "img-src 'self' data:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "base-uri 'none'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


@dataclass
class AppContext:
    store: StateStore
    source: JmSource
    images: ImagePipeline
    started_at: float
    port: int
    access_token: str = ""
    config_lock: Any = field(default_factory=threading.RLock)
    downloads: BookDownloads = field(default_factory=BookDownloads)
    favorites_lock: Any = field(default_factory=threading.Lock)


class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"JMReader/{VERSION}"
    sys_version = ""

    @property
    def ctx(self) -> AppContext:
        return self.server.ctx  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    # ---- response helpers -----------------------------------------------------

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Security-Policy": CSP,
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
        }

    def _send(
        self,
        status: int,
        body: bytes,
        content_type: str,
        cache: str = "no-store",
        extra: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        if self.close_connection:
            self.send_header("Connection", "close")
        for key, value in self._headers().items():
            self.send_header(key, value)
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                # The reader was closed or navigated away mid-request.
                pass

    def _send_file(self, path: Path, filename: str, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(path.stat().st_size))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Disposition",
            f"attachment; filename=chapter.cbz; filename*=UTF-8''{quote(filename)}",
        )
        for key, value in self._headers().items():
            self.send_header(key, value)
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with path.open("rb") as archive:
                while chunk := archive.read(1024 * 1024):
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            self.close_connection = True

    def _json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8",
                   extra={"X-Reader-Line": self.ctx.source.active_domain})

    def _error_json(self, message: str, kind: str, status: int) -> None:
        # A rejected POST may still have an unread body on this HTTP/1.1 connection.
        self.close_connection = True
        self._json({"error": message, "kind": kind}, status=status)

    def _read_json(self) -> Any:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 2 * 1024 * 1024:
            raise JmError("请求体太大。", "input")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception as exc:
            raise JmError("请求内容不是合法 JSON。", "input") from exc

    # ---- routing --------------------------------------------------------------

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def _dispatch(self, method: str) -> None:
        if self.ctx.access_token:
            cookies = SimpleCookie()
            try:
                cookies.load(self.headers.get("Cookie", ""))
            except CookieError:
                pass
            access = cookies.get("jmreader_access")
            if access is None or not hmac.compare_digest(access.value.encode(), self.ctx.access_token.encode()):
                self._error_json("仅允许当前应用访问。", "forbidden", 403)
                return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/"):
                self._api(method, path, parse_qs(parsed.query, keep_blank_values=True))
            else:
                if method != "GET":
                    self._error_json("不支持的请求方法。", "method", 405)
                    return
                self._static(path)
        except JmError as exc:
            status = {
                "cloudflare": 502,
                "network": 502,
                "proxy": 502,
                "server": 502,
                "forbidden": 403,
                "notfound": 404,
                "rate": 429,
                "input": 400,
                "auth": 401,
                "unconfigured": 409,
                "busy": 409,
                "empty": 502,
            }.get(exc.kind, 502)
            self._error_json(exc.message, exc.kind, status)
        except Exception as exc:
            log.error("unhandled request error: %s\n%s", exc, traceback.format_exc())
            try:
                self._error_json("服务器内部错误，请查看日志。", "internal", 500)
            except Exception:
                pass

    def _api(self, method: str, path: str, query: dict[str, list[str]]) -> None:
        def q(name: str, default: str = "") -> str:
            return (query.get(name) or [default])[0]

        if path == "/api/ping":
            self._json(
                {
                    "ok": True,
                    "version": VERSION,
                    "apiVersion": API_VERSION,
                    "downloadLibrary": bool(self.ctx.access_token),
                    "installId": INSTALL_ID,
                    "port": self.ctx.port,
                    "domain": self.ctx.source.active_domain,
                    "categories": CATEGORIES,
                    "uptime": int(time.time() - self.ctx.started_at),
                }
            )
            return

        if path == "/api/settings" and method == "PUT":
            payload = self._read_json()
            if not isinstance(payload, dict):
                raise JmError("设置格式错误。", "input")
            with self.ctx.config_lock:
                current = self.ctx.store.get()["settings"]
                raw = payload.get("domain", current["domain"])
                domain = normalize_domain(raw)
                if not isinstance(raw, str) or (raw.strip() and not domain):
                    raise JmError("请输入有效的 HTTP 或 HTTPS 站点网址。", "input")
                lines = payload.get("lines", current.get("lines", []))
                if not isinstance(lines, list) or any(not normalize_domain(line) for line in lines):
                    raise JmError("备用线路的网址格式错误。", "input")
                if domain != current["domain"]:
                    self.ctx.images.cancel_all()
                    payload.update(shunt="", imageSource="")
                    if payload.get("cookie", current["cookie"]) == current["cookie"]:
                        payload.update(cookie="", accountName="")
                state = self.ctx.store.update_settings(payload)
                self._configure(state["settings"])
                self._json(self._visible_state(state))
            return

        if path == "/api/state":
            with self.ctx.config_lock:
                if method == "GET":
                    self._json(self._visible_state(self.ctx.store.get()))
                    return
                if method == "PUT":
                    payload = self._read_json()
                    if not self.ctx.source.preferred_domain:
                        raise JmError("请先填写站点网址。", "unconfigured")
                    if normalize_domain(payload.get("settings", {}).get("domain")) != self.ctx.source.preferred_domain:
                        raise JmError("站点配置已改变，请刷新页面。", "busy")
                    state = self.ctx.store.replace(payload)
                    self._configure(state["settings"])
                    self._json(state)
                    return
            self._error_json("不支持的方法。", "method", 405)
            return

        if not self.ctx.source.preferred_domain:
            raise JmError("请先填写站点网址。", "unconfigured")

        match = re.fullmatch(r"/api/book-download/(\d+)", path)
        if match and method in ("GET", "POST"):
            album_id = match.group(1)
            with self.ctx.config_lock:
                source = self.ctx.source
                key = self.ctx.downloads.key(source.preferred_domain, album_id)
                mobile = bool(self.ctx.access_token)
                if method == "GET":
                    status = self.ctx.downloads.status(key)
                    if mobile and status["state"] == "idle" and self.ctx.downloads.exists(key):
                        status = {"key": key, "state": "done"}
                else:
                    if self.headers.get_content_type() != "application/json":
                        raise JmError("请求格式错误。", "input")
                    self._read_json()
                    snapshot = JmSource(source.active_domain, source.http.proxy, source.http.cookie)
                    snapshot.configure(auto_route=source.allow_fallback, lines=list(source.lines), shunt=source.shunt)
                    snapshot.image_origin = source.image_origin
                    pipeline = ImagePipeline(snapshot, self.ctx.images.prepare_image)
                    status = self.ctx.downloads.start(key, album_id, pipeline, mobile, source.http.retired.is_set,
                                                      self.ctx.store.get()["settings"]["downloadFormat"])
            self._json(status)
            return

        if self.ctx.access_token and method == "GET":
            if path == "/api/downloads":
                self._json(self.ctx.downloads.books())
                return
            match = re.fullmatch(r"/api/downloads/([a-f0-9]{24})", path)
            if match:
                self._json(self.ctx.downloads.book(match.group(1)))
                return
            match = re.fullmatch(r"/api/downloads/([a-f0-9]{24})/image/(\d+)/(\d+)(/tile)?", path)
            if match:
                key, photo_id, page, tile = match.groups()
                data = self.ctx.downloads.page(key, photo_id, int(page))
                if tile:
                    top = q("top")
                    if not top.isdigit() or int(top) % 4096:
                        raise JmError("图片分段参数无效。", "input")
                    import io
                    from PIL import Image
                    with Image.open(io.BytesIO(data)) as image:
                        y = int(top)
                        if y >= image.height:
                            raise JmError("图片分段超出范围。", "notfound")
                        output = io.BytesIO()
                        image.crop((0, y, image.width, min(y + 4096, image.height))).save(output, "JPEG", quality=92)
                        data = output.getvalue()
                self._send(200, data, "image/jpeg")
                return

        if path == "/api/entry/lines" and method == "GET":
            self._json(measure_lines(self.ctx.store.get()["settings"], self.ctx.source.http.retired))
            return

        if path == "/api/entry/images" and method == "GET":
            self._json(measure_images(self.ctx.store.get()["settings"], q("line"), self.ctx.source.http.retired))
            return

        if path == "/api/home" and method == "GET":
            sort = q("sort", "mv")
            page = int(q("page", "1") or 1)
            self._json(self.ctx.source.browse(sort, page))
            return

        if path == "/api/search" and method == "GET":
            self._json(self.ctx.source.search(q("q"), int(q("page", "1") or 1), tag_only=q("scope") == "tag"))
            return

        if path == "/api/tags" and method == "GET":
            self._json(self.ctx.source.tag_groups())
            return

        if path == "/api/filter" and method == "GET":
            self._json(self.ctx.source.filter_books(query.get("type", []), query.get("tag", []), int(q("page", "1"))))
            return

        if path == "/api/weekly" and method == "GET":
            self._json(self.ctx.source.weekly(q("issue")))
            return

        if path == "/api/category" and method == "GET":
            self._json(self.ctx.source.browse("mr", int(q("page", "1")), q("type")))
            return

        if path == "/api/login" and method == "POST":
            origin = self.headers.get("Origin")
            if self.headers.get_content_type() != "application/json" or (origin and origin != f"http://{self.headers.get('Host')}"):
                raise JmError("无效的登录请求。", "forbidden")
            data = self._read_json()
            if not isinstance(data, dict):
                raise JmError("登录请求格式错误。", "input")
            cookie = self.ctx.source.login(data.get("username"), data.get("password"), data.get("domain"))
            self._json({"cookie": cookie})
            return

        favorite = re.fullmatch(r"/api/favorites/(\d+)", path)
        if path == "/api/favorites" or favorite:
            account = AccountFavorites(self.ctx.source.http, self.ctx.store.get()["settings"]["accountName"])
            if favorite and method == "GET":
                self._json({"favorite": account.status(favorite[1])})
                return
            if favorite and method == "PUT":
                payload = self._read_json()
                if not isinstance(payload, dict) or not isinstance(payload.get("favorite"), bool):
                    raise JmError("收藏状态无效。", "input")
                with self.ctx.favorites_lock:
                    self._json(account.set(favorite[1], payload["favorite"]))
                return
            if not favorite and method == "GET":
                folder = q("folder", "0")
                page = q("page", "1")
                if not folder.isdigit() or not page.isdigit():
                    raise JmError("收藏夹或页码无效。", "input")
                self._json(account.folder(max(1, int(page)), folder))
                return

        match = re.fullmatch(r"/api/album/(\d+)", path)
        if match and method == "GET":
            self._json(self.ctx.source.album(match.group(1)))
            return

        match = re.fullmatch(r"/api/photo/(\d+)", path)
        if match and method == "GET":
            data = self.ctx.source.public_photo(match.group(1))
            data["cachedPages"] = self.ctx.images.cached_pages(match.group(1))
            data["download"] = self.ctx.images.get_download(match.group(1))
            self._json(data)
            return

        match = re.fullmatch(r"/api/image/(\d+)/(\d+)", path)
        if match and method == "GET":
            data = self.ctx.images.get_image(match.group(1), int(match.group(2)))
            self._send(
                200,
                data,
                "image/jpeg",
                extra={"Accept-Ranges": "none"},
            )
            return

        match = re.fullmatch(r"/api/image/(\d+)/(\d+)/tile", path)
        if match and method == "GET":
            try:
                top = int(q("top", "-1"))
                height = int(q("height", "4096"))
            except ValueError as exc:
                raise JmError("图片分段参数无效。", "input") from exc
            data = self.ctx.images.get_image_tile(match.group(1), int(match.group(2)), top, height)
            self._send(200, data, "image/jpeg")
            return

        if path == "/api/asset" and method == "GET":
            url = q("u")
            if not url:
                raise JmError("缺少图片地址。", "input")
            data = self.ctx.images.get_asset(url)
            self._send(
                200,
                data,
                "image/jpeg",
            )
            return

        match = re.fullmatch(r"/api/download/(\d+)", path)
        if match:
            photo_id = match.group(1)
            if method == "POST":
                self._json(self.ctx.images.start_download(photo_id))
                return
            if method == "GET":
                self._json(self.ctx.images.get_download(photo_id))
                return
            self._error_json("不支持的方法。", "method", 405)
            return

        match = re.fullmatch(r"/api/download/(\d+)/cbz", path)
        if match and method in ("GET", "HEAD"):
            try:
                total = int(q("total", "0"))
            except ValueError as exc:
                raise JmError("章节页数无效。", "input") from exc
            archive, filename = self.ctx.images.export_chapter(match.group(1), total, q("title"))
            self._send_file(archive, filename, "application/vnd.comicbook+zip")
            return

        match = re.fullmatch(r"/api/download/(\d+)/cancel", path)
        if match and method == "POST":
            self._json(self.ctx.images.cancel_download(match.group(1)))
            return

        if path == "/api/cache":
            if method == "GET":
                self._json(self.ctx.images.cache_stats())
                return
            if method == "POST":
                self._json(self.ctx.images.clear_cache())
                return

        if path == "/api/health" and method == "GET":
            self._json(
                self.ctx.source.health(
                    domain=q("domain") or None,
                    proxy=q("proxy") if "proxy" in query else None,
                )
            )
            return

        self._error_json("接口不存在。", "notfound", 404)

    def _static(self, path: str) -> None:
        rel = unquote(path).lstrip("/") or "index.html"
        if rel == "favicon.ico":
            rel = "favicon.svg"
        try:
            target = (WEB_DIR / rel).resolve()
            target.relative_to(WEB_DIR.resolve())
        except Exception:
            self._error_json("文件不存在。", "notfound", 404)
            return
        if not target.is_file():
            self._error_json("文件不存在。", "notfound", 404)
            return
        suffix = target.suffix.lower()
        content_type = MIME.get(suffix) or mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        cache = "no-cache" if suffix in (".html", ".js", ".mjs", ".css") else "public, max-age=86400"
        self._send(200, target.read_bytes(), content_type, cache=cache)

    def _configure(self, settings: dict) -> None:
        self.ctx.source.image_origin = settings["imageSource"]
        self.ctx.source.configure(settings["domain"], settings["proxy"], settings["cookie"],
                                  settings["autoRoute"], settings["lines"], settings["shunt"])

    @staticmethod
    def _visible_state(state: dict) -> dict:
        if state["settings"]["domain"]:
            return state
        return {**DEFAULT_STATE, "settings": state["settings"]}


def create_server(ctx: AppContext, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), Handler)
    server.ctx = ctx  # type: ignore[attr-defined]
    return server
