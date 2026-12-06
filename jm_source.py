from __future__ import annotations

import html as html_lib
import json
import re
import socket
import threading
import time
from copy import deepcopy
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

import requests
from lxml import html as lxml_html
from requests.adapters import HTTPAdapter
from urllib3.exceptions import ReadTimeoutError

from config import (
    USER_AGENT,
    normalize_domain,
    normalize_proxy,
    site_origin,
)

TIMEOUT = (10, 24)
CACHE_TTL = 600
MAX_CACHE_ITEMS = 160
CATEGORIES = {"hanman": "韩漫", "single": "单人", "doujin": "同人", "short": "短篇", "meiman": "英文漫画", "another": "其他"}
CATEGORY_NAMES = {
    "hanman": {"韓漫", "韩漫"}, "single": {"單本", "单本", "單人", "单人"},
    "doujin": {"同人"}, "short": {"短篇"}, "meiman": {"English Manga", "英文漫画", "美漫"},
    "another": {"其他", "其他類", "其他类"},
}


class JmError(Exception):
    def __init__(self, message: str, kind: str = "error", status: int | None = None):
        super().__init__(message)
        self.message = message
        self.kind = kind
        self.status = status


def connection_error(exc: requests.RequestException, url: str) -> JmError:
    request_url = getattr(getattr(exc, "request", None), "url", None) or url
    host = urlparse(request_url).hostname or "目标主机"
    cause = exc
    while cause:
        if isinstance(cause, socket.gaierror):
            return JmError(f"无法解析域名 {host}，请核对网址拼写和网络设置。", "dns")
        if isinstance(cause, (requests.ReadTimeout, ReadTimeoutError)):
            return JmError(f"等待 {host} 返回数据超时。", "timeout")
        cause = cause.__cause__ or cause.__context__
    if isinstance(exc, requests.Timeout):
        return JmError(f"连接 {host} 超时。", "timeout")
    return JmError(f"无法连接 {host}，请检查网络或代理设置。", "network")


def is_image_header(data: bytes | bytearray) -> bool:
    return (data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a"))
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
            or (data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis")))


def _text(node: Any) -> str:
    if node is None:
        return ""
    return re.sub(r"\s+", " ", node.text_content()).strip()


def _clean_title(value: str) -> str:
    value = html_lib.unescape(value or "")
    value = re.sub(r"\s+", " ", value).strip()
    value = re.sub(r"\s*\|\s*H漫內頁瀏覽.*$", "", value, flags=re.I)
    value = re.sub(r"\s*\|\s*H漫内页浏览.*$", "", value, flags=re.I)
    value = re.sub(r"\s*\|\s*禁漫天堂.*$", "", value, flags=re.I)
    for suffix in (" Comics - 禁漫天堂", " - 禁漫天堂"):
        if value.endswith(suffix):
            value = value[: -len(suffix)].strip()
    return value


def _absolute(url: str, host: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith("//"):
        return urlparse(site_origin(host)).scheme + ":" + url
    if url.startswith("/"):
        return site_origin(host) + url
    return url


def _is_blank_image(url: str) -> bool:
    lower = (url or "").lower()
    return (not lower) or "blank.jpg" in lower or "/templates/" in lower


def _dedupe(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        value = (value or "").strip()
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _xpath_texts(doc: Any, query: str) -> list[str]:
    try:
        return [_text(node) for node in doc.xpath(query)]
    except Exception:
        return []


def _book_counts(container: Any, album_id: str, *, detail: bool = False) -> dict[str, str]:
    def count(nodes: list[Any]) -> str:
        for node in nodes:
            value = _text(node)
            if re.fullmatch(r"\d[\d,.]*(?:\s*[KMB万萬亿億])?", value, re.I):
                return value
        return ""

    likes = container.xpath('.//*[@id=$likes or @id=$alt]', likes=f"albim_likes_{album_id}", alt=f"album_likes_{album_id}")
    eye = './/*[contains(concat(" ", normalize-space(@class), " "), " fa-eye ")]'
    if detail and likes:
        sections = likes[0].xpath('ancestor::ul[1]')
        if sections:
            container = sections[0]
    eyes = container.xpath(eye)
    views = ""
    for icon in eyes:
        if detail and icon.xpath('ancestor::div[contains(concat(" ", normalize-space(@class), " "), " list-col ")]'):
            continue
        views = count(icon.xpath('following-sibling::span[1] | parent::span/following-sibling::span[1] | parent::*'))
        if views:
            break
    return {"likes": count(likes), "views": views}


def parse_cards(html: str, host: str) -> list[dict[str, Any]]:
    doc = lxml_html.fromstring(html)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()

    for anchor in doc.xpath('//a[starts-with(@href, "/album/")]'):
        match = re.match(r"/album/(\d+)", anchor.get("href") or "")
        if not match:
            continue
        album_id = match.group(1)
        if album_id in seen:
            continue
        images = anchor.xpath(".//img")
        if not images:
            continue
        img = images[0]
        cover = img.get("data-original") or img.get("data-src") or img.get("src") or ""
        cover = _absolute(cover, host)
        if _is_blank_image(cover):
            continue

        card_nodes = anchor.xpath(
            'ancestor::div[contains(concat(" ", normalize-space(@class), " "), " list-col ")][1]'
        )
        card = card_nodes[0] if card_nodes else anchor.getparent()
        if card is None:
            card = anchor

        title = _clean_title(img.get("title") or img.get("alt") or "")
        if not title:
            title_nodes = card.xpath(
                './/span[contains(@class, "video-title")]'
                ' | .//div[contains(@class, "title-truncate") and not(contains(@class, "tags"))]'
            )
            title = next((_text(node) for node in title_nodes if _text(node)), "")
        if not title:
            continue

        tags = _dedupe(
            [
                _text(node)
                for node in card.xpath('.//div[contains(@class, "tags")]//a')
            ]
        )[:8]
        category = ""
        category_nodes = card.xpath('.//div[contains(@class, "label-category")]')
        if category_nodes:
            category = _text(category_nodes[0])

        seen.add(album_id)
        items.append(
            {
                "albumId": album_id,
                "title": title,
                "cover": cover,
                "tags": tags,
                "category": category,
                **_book_counts(card, album_id),
            }
        )

    return items


def parse_shunts(markup: str) -> list[dict[str, Any]]:
    doc = lxml_html.fromstring(markup)
    choices = {}
    for link in doc.xpath('//a[contains(concat(" ", normalize-space(@class), " "), " change-shunt ") or ancestor::*[@id="shunt-modal"]][@href]'):
        target = urlparse(link.get("href"))
        code = parse_qs(target.query).get("shunt", [""])[0]
        if target.netloc or not re.fullmatch(r"[0-9]{1,6}", code) or not _text(link):
            continue
        active = any(name == "active" or name.endswith("-active") for name in link.get("class", "").split())
        choices[code] = {"value": code, "label": _text(link), "active": active}
    return list(choices.values())


def parse_tag_groups(markup: str) -> list[dict[str, Any]]:
    doc = lxml_html.fromstring(markup)
    groups = []
    for menu in doc.xpath('//ul[contains(concat(" ", normalize-space(@class), " "), " btn-toolbar ")]'):
        labels = menu.xpath("preceding-sibling::h4[1]")
        tags = []
        for link in menu.xpath('.//a[@href]'):
            target = urlparse(link.get("href"))
            if target.path != "/search/photos":
                continue
            query = parse_qs(target.query).get("search_query", [""])[0].strip()
            if query and query not in tags:
                tags.append(query)
        if tags:
            groups.append({"name": _text(labels[0]) if labels else "标签", "tags": tags})
    return groups


def parse_album(html: str, album_id: str, host: str) -> dict[str, Any]:
    doc = lxml_html.fromstring(html)

    title_nodes = doc.xpath('//h1[@id="book-name"]')
    title = _text(title_nodes[0]) if title_nodes else ""
    if not title:
        meta = doc.xpath('//meta[@property="og:title"]/@content')
        title = _clean_title(meta[0] if meta else "") or f"JM{album_id}"

    cover = ""
    cover_nodes = doc.xpath('//*[@id="album_photo_cover"]//img[@itemprop="image"]/@src')
    if cover_nodes:
        cover = _absolute(cover_nodes[0], host)
    if _is_blank_image(cover):
        cover = ""
    if not cover:
        meta = doc.xpath('//meta[@property="og:image"]/@content')
        candidate = _absolute(meta[0], host) if meta else ""
        if candidate and "new_logo" not in candidate:
            cover = candidate

    # Some albums have their author field polluted with dozens of user tags.
    # Keep it to a readable line instead of letting it push the title off-screen.
    author_spans = doc.xpath('//span[@itemprop="author"][@data-type="author"]')
    authors: list[str] = []
    if author_spans:
        authors = _dedupe([_text(node) for node in author_spans[0].xpath(".//a")])
        authors = [name[:40] for name in authors if name][:3]

    tag_spans = doc.xpath('//span[@data-type="tags"]')
    tags = _dedupe([_text(node) for node in tag_spans[0].xpath(".//a")])[:8] if tag_spans else []

    page_count = 0
    page_nodes = doc.xpath('//span[contains(@class, "pagecount")]/text()')
    if page_nodes:
        match = re.search(r"(\d+)", " ".join(page_nodes))
        if match:
            page_count = int(match.group(1))

    full_text = _text(doc)
    pub_match = re.search(r"上架日期\s*[:：]\s*([0-9-]+)", full_text)
    update_match = re.search(r"更新日期\s*[:：]\s*([0-9-]+)", full_text)

    description = ""
    desc_match = re.search(r"(?:敘述|叙述)\s*[:：]\s*(.*?)</h2>", html, re.S)
    if desc_match:
        description = re.sub(r"<[^>]+>", " ", desc_match.group(1))
        description = re.sub(r"\s+", " ", html_lib.unescape(description)).strip()[:800]

    chapters: list[dict[str, Any]] = []
    seen: set[str] = set()
    for anchor in doc.xpath("//a[@data-album]"):
        photo_id = (anchor.get("data-album") or "").strip()
        if not photo_id.isdigit() or photo_id in seen:
            continue
        order_raw = (anchor.get("data-index") or "").strip()
        try:
            order = int(order_raw)
        except Exception:
            order = len(chapters)
        heading = anchor.xpath('.//h3[contains(@class, "h2_series")]')
        chapter_title = _text(heading[0]) if heading else _text(anchor)
        chapter_title = chapter_title or f"第 {order + 1} 话"
        seen.add(photo_id)
        chapters.append(
            {
                "photoId": photo_id,
                "title": chapter_title,
                "order": order,
            }
        )

    chapters.sort(key=lambda item: (item["order"], item["photoId"]))
    if not chapters:
        chapters = [{"photoId": album_id, "title": title, "order": 0}]

    return {
        "albumId": album_id,
        "title": title,
        "cover": cover,
        "authors": authors,
        "tags": tags,
        "pageCount": page_count,
        "pubDate": pub_match.group(1) if pub_match else "",
        "updateDate": update_match.group(1) if update_match else "",
        "description": description,
        "chapters": chapters,
        "chapterCount": len(chapters),
        **_book_counts(doc, album_id, detail=True),
    }


def parse_photo(html: str, photo_id: str, host: str) -> dict[str, Any]:
    doc = lxml_html.fromstring(html)

    def var_int(name: str, default: int = 0) -> int:
        match = re.search(rf"var\s+{name}\s*=\s*(\d+)\s*;", html)
        return int(match.group(1)) if match else default

    scramble_id = var_int("scramble_id", 0)
    series_id = var_int("series_id", 0)
    aid = var_int("aid", int(photo_id))
    sort = var_int("sort", 1)

    page_arr: list[str] = []
    arr_match = re.search(r"var\s+page_arr\s*=\s*(\[.*?\])\s*;", html, re.S)
    if arr_match:
        try:
            parsed = json.loads(arr_match.group(1))
            if isinstance(parsed, list):
                page_arr = [str(x) for x in parsed]
        except Exception:
            page_arr = []

    pairs: list[tuple[int, str]] = []
    for img in doc.xpath('//img[starts-with(@id, "album_photo_")]'):
        url = img.get("data-original") or img.get("data-src") or img.get("src") or ""
        url = _absolute(url, host)
        if _is_blank_image(url):
            continue
        try:
            page_no = int(img.get("data-page") or len(pairs))
        except Exception:
            page_no = len(pairs)
        pairs.append((page_no, url))

    pairs.sort(key=lambda item: item[0])
    urls: list[str] = []
    seen_urls: set[str] = set()
    for _, url in pairs:
        if url not in seen_urls:
            seen_urls.add(url)
            urls.append(url)

    if not urls and page_arr:
        urls = [
            f"{site_origin(host)}/media/photos/{photo_id}/{name}"
            for name in page_arr
        ]

    title_nodes = doc.xpath('//meta[@property="og:title"]/@content')
    name = _clean_title(title_nodes[0]) if title_nodes else ""
    if not name:
        title_match = re.search(r"<title>([\s\S]*?)</title>", html)
        name = _clean_title(title_match.group(1)) if title_match else ""
    if not name:
        name = f"JM{photo_id}"

    if not urls:
        raise JmError("这一话没有解析到图片，可能需要登录或该章节受限。", "empty")

    ratios: list[float] = []
    for match in re.finditer(r"aspect-ratio:\s*([0-9.]+)\s*/\s*([0-9.]+)", html, re.I):
        try:
            width, height = float(match.group(1)), float(match.group(2))
        except ValueError:
            continue
        if width > 0 and height > 0:
            ratios.append(height / width)
    long_strip = False
    if len(ratios) >= 3:
        ratios.sort()
        long_strip = ratios[len(ratios) // 2] >= 2.2

    return {
        "photoId": photo_id,
        "albumId": str(series_id) if series_id > 0 else photo_id,
        "name": name,
        "total": len(urls),
        "scrambleId": scramble_id,
        "seriesId": series_id,
        "aid": aid,
        "sort": sort,
        "longStrip": long_strip,
        "urls": urls,
    }


class HttpClient:
    def __init__(
        self,
        domain: str,
        proxy: str = "",
        cookie: str = "",
        timeout: tuple[int, int] = TIMEOUT,
    ):
        self.domain = normalize_domain(domain)
        self.proxy = normalize_proxy(proxy)
        self.cookie = (cookie or "").replace("\r", " ").replace("\n", " ").strip()
        self.timeout = timeout
        self._local = threading.local()
        self._use_direct = False
        self.retired = threading.Event()

    def configure_session(self, session: requests.Session, *, direct: bool) -> None:
        # An empty override uses Requests' environment / Windows proxy discovery.
        # Explicit proxy and explicit direct fallback must ignore system overrides.
        session.trust_env = not self.proxy and not direct
        if self.proxy and not direct:
            session.proxies.update({"http": self.proxy, "https": self.proxy})

    def _session(self, direct: bool = False) -> requests.Session:
        key = "direct" if direct else "proxy"
        session = getattr(self._local, key, None)
        if session is None:
            session = requests.Session()
            self.configure_session(session, direct=direct)
            session.headers.update(
                {
                    "User-Agent": USER_AGENT,
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
                    "Referer": site_origin(self.domain) + "/",
                }
            )
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=8, max_retries=0)
            session.mount("https://", adapter)
            session.mount("http://", adapter)
            setattr(self._local, key, session)
        return session

    def _try_once(self, url: str, direct: bool = False, stream: bool = False) -> requests.Response:
        if self.retired.is_set():
            raise JmError("站点配置已改变。", "busy")
        session = self._session(direct=direct)
        try:
            response = session.get(
                url,
                headers={"Cookie": self.cookie} if self.cookie and url.startswith(site_origin(self.domain) + "/") else {},
                timeout=self.timeout,
                allow_redirects=True,
                stream=stream,
            )
        except requests.exceptions.ProxyError as exc:
            if not direct and self.proxy:
                self._use_direct = True
                return self._try_once(url, direct=True, stream=stream)
            raise JmError("无法连接代理，请检查代理设置或代理是否正在运行。", "proxy") from exc
        except requests.exceptions.SSLError as exc:
            raise JmError("TLS 连接失败，请检查证书或代理设置。", "tls") from exc
        except requests.exceptions.Timeout as exc:
            raise connection_error(exc, url) from exc
        except requests.exceptions.ConnectionError as exc:
            if not direct and self.proxy and not self._use_direct:
                self._use_direct = True
                return self._try_once(url, direct=True, stream=stream)
            raise connection_error(exc, url) from exc

        if response.status_code == 403:
            body = ""
            try:
                body = response.text[:4000]
            except Exception:
                pass
            if (
                response.headers.get("cf-mitigated")
                or "Just a moment" in body
                or "cf_chl_opt" in body
                or "Enable JavaScript and cookies" in body
            ):
                raise JmError(
                    "当前域名被 Cloudflare 拦截，换一个域名再试。",
                    "cloudflare",
                    403,
                )
            raise JmError(
                "站点拒绝了请求（403），可能是地区限制或请求过多。",
                "forbidden",
                403,
            )
        if response.status_code == 404:
            raise JmError("没有找到这个页面。", "notfound", 404)
        if response.status_code == 429:
            raise JmError("请求太频繁，稍等一会儿再试。", "rate", 429)
        if response.status_code >= 500:
            raise JmError(f"站点暂时异常（{response.status_code}），稍后再试。", "server", response.status_code)
        if response.status_code >= 400:
            raise JmError(f"请求失败（{response.status_code}）。", "http", response.status_code)
        return response

    def request(self, url: str, stream: bool = False) -> requests.Response:
        if not self.domain:
            raise JmError("请先填写站点网址。", "unconfigured")
        if not url.startswith(("http://", "https://")):
            url = site_origin(self.domain) + url
        last_error: JmError | None = None
        for attempt in range(3):
            try:
                return self._try_once(url, direct=self._use_direct, stream=stream)
            except JmError as exc:
                last_error = exc
                if exc.kind in ("cloudflare", "forbidden", "notfound", "empty"):
                    raise
                if exc.kind == "rate" and attempt < 2:
                    time.sleep(1.2 + attempt)
                    continue
                if exc.kind in ("network", "server", "proxy", "timeout") and attempt < 2:
                    time.sleep(0.5 + attempt * 0.7)
                    continue
                raise
        if last_error:
            raise last_error
        raise JmError("请求失败。", "network")

    def get_text(self, path: str) -> str:
        response = self.request(path)
        content = response.content
        if len(content) > 8 * 1024 * 1024:
            raise JmError("页面过大，已停止解析。", "parse")
        return content.decode("utf-8", "replace")

    def get_bytes(self, url: str) -> bytes:
        response = self.request(url, stream=False)
        content = response.content
        if len(content) > 24 * 1024 * 1024:
            raise JmError("图片过大，已停止下载。", "parse")
        return content


class JmSource:
    def __init__(self, domain: str, proxy: str = "", cookie: str = ""):
        self.http = HttpClient(domain, proxy, cookie)
        self.active_domain = self.http.domain
        self.preferred_domain = self.http.domain
        self.allow_fallback = True
        self.lines: tuple[str, ...] = ()
        self.image_origin = ""
        self.shunt = ""
        self._media_origins: set[tuple[str, str]] = set()
        self._cache: dict[str, tuple[float, Any]] = {}
        self._cache_lock = threading.RLock()

    def configure(self, domain: str | None = None, proxy: str | None = None, cookie: str | None = None, auto_route: bool = True, lines: list[str] | None = None, shunt: str | None = None) -> None:
        domain = normalize_domain(self.preferred_domain if domain is None else domain)
        proxy = normalize_proxy(proxy if proxy is not None else self.http.proxy)
        cookie = cookie if cookie is not None else self.http.cookie
        candidates = self.lines if lines is None else tuple(lines)
        code = self.shunt if shunt is None else shunt
        changed = (domain, proxy, cookie, auto_route, candidates, code) != (self.preferred_domain, self.http.proxy, self.http.cookie, self.allow_fallback, self.lines, self.shunt)
        self.shunt = code if domain else ""
        self.lines = candidates if domain else ()
        self.allow_fallback = auto_route
        self.preferred_domain = domain
        if changed:
            self.http.retired.set()
            self.http = HttpClient(domain, proxy, cookie)
            self.active_domain = domain
            with self._cache_lock:
                self._cache.clear()
                self._media_origins.clear()

    def _cache_get(self, key: str) -> Any | None:
        with self._cache_lock:
            item = self._cache.get(key)
            if not item:
                return None
            expires, value = item
            if expires < time.time():
                self._cache.pop(key, None)
                return None
            return deepcopy(value)

    def _cache_set(self, key: str, value: Any) -> None:
        with self._cache_lock:
            if isinstance(value, dict):
                urls = [value.get("cover"), *value.get("urls", []), *(item.get("cover") for item in value.get("items", []))]
                for url in urls:
                    if url:
                        parsed = urlparse(url)
                        if parsed.scheme in ("https", "http") and parsed.hostname and parsed.username is None:
                            self._media_origins.add((parsed.scheme, parsed.netloc))
            if len(self._cache) > MAX_CACHE_ITEMS:
                oldest = sorted(self._cache.items(), key=lambda pair: pair[1][0])[:20]
                for old_key, _ in oldest:
                    self._cache.pop(old_key, None)
            self._cache[key] = (time.time() + CACHE_TTL, deepcopy(value))

    def _get_text(self, path: str) -> str:
        client = self.http
        if self.shunt:
            code = self.shunt
            url = path + ("&" if "?" in path else "?") + "shunt=" + code
            for _ in range(2):
                markup = client.get_text(url)
                choices = parse_shunts(markup)
                if not choices or any(row["value"] == code and row["active"] for row in choices):
                    return markup
            raise JmError("官网未切换到所选分流，请重新选择。", "network")
        try:
            return client.get_text(path)
        except JmError as first_error:
            if client is not self.http or client.cookie or not self.allow_fallback or first_error.kind not in ("cloudflare", "network", "proxy", "dns", "timeout", "tls"):
                raise
            current = self.http.domain
            for candidate in self.lines:
                if client.retired.is_set():
                    raise first_error
                if candidate == current:
                    continue
                probe = HttpClient(
                    candidate,
                    proxy=self.http.proxy,
                    cookie="",
                    timeout=(7, 14),
                )
                try:
                    text = probe.get_text(path)
                except JmError:
                    continue
                if client is not self.http or not self.allow_fallback:
                    raise first_error
                self.http = probe
                self.active_domain = candidate
                with self._cache_lock:
                    self._cache.clear()
                return text
            raise first_error

    def tag_groups(self) -> list[dict[str, Any]]:
        key = f"tags:{self.active_domain}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        groups = parse_tag_groups(self._get_text("/theme/"))
        if not groups:
            raise JmError("未读到站点标签目录。", "parse")
        self._cache_set(key, groups)
        return groups

    def search(self, query: str, page: int = 1, tag_only: bool = False) -> dict[str, Any]:
        query = (query or "").strip()
        if not query:
            raise JmError("请输入搜索关键词。", "input")
        page = max(1, min(int(page or 1), 60))
        key = f"search:{self.active_domain}:{tag_only}:{page}:{query}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        path = f"/search/photos?search_query={quote(query)}&page={page}"
        if tag_only:
            path += "&main_tag=3"
        html = self._get_text(path)
        items = parse_cards(html, self.active_domain)
        has_next = f"page={page + 1}" in html or len(items) >= 40
        result = {
            "items": items,
            "page": page,
            "hasNext": bool(items) and has_next and page < 60,
            "query": query,
        }
        self._cache_set(key, result)
        return result

    def filter_books(self, categories: list[str], tags: list[str], page: int = 1) -> dict[str, Any]:
        categories = _dedupe(categories)
        tags = _dedupe(tags)
        if any(key not in CATEGORIES for key in categories):
            raise JmError("未知漫画类型。", "input")
        page = max(1, min(page, 60 if tags else 80))
        if tags:
            query = tags[0] if len(tags) == 1 else " ".join("+" + tag for tag in tags)
            result = self.search(query, page, tag_only=True)
            if categories:
                allowed = set().union(*(CATEGORY_NAMES[key] for key in categories))
                result["items"] = [item for item in result["items"] if item["category"] in allowed]
            return result
        if len(categories) <= 1:
            return self.browse("mr", page, categories[0] if categories else "")
        batches = [self.browse("mr", page, key) for key in categories]
        items = {item["albumId"]: item for batch in batches for item in batch["items"]}
        return {"items": sorted(items.values(), key=lambda item: int(item["albumId"]), reverse=True),
                "page": page, "hasNext": any(batch["hasNext"] for batch in batches)}

    def weekly(self, issue: str = "") -> dict[str, Any]:
        if issue and not re.fullmatch(r"[0-9]{1,9}", issue):
            raise JmError("期数无效。", "input")
        key = f"week:{self.active_domain}:{issue}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        markup = self._get_text(f"/week/{issue}" if issue else "/week")
        doc = lxml_html.fromstring(markup)
        issues = {}
        for link in doc.xpath('//a[@href]'):
            target = urlparse(link.get("href"))
            match = re.fullmatch(r"/week/([0-9]{1,9})/?", target.path)
            label = _text(link)
            if not match or match[1] == "0" or "type" in parse_qs(target.query) or not label:
                continue
            number = re.search(r"第\s*([0-9]+)\s*期", label)
            issues.setdefault(match[1], {"id": match[1], "label": label,
                                          "number": number[1] if number else ""})
        editions = list(issues.values())
        # Some historical pages only link to adjacent issues.
        if issue:
            try:
                directory = self.weekly()["issues"]
                editions = list({entry["id"]: entry for entry in [*editions, *directory]}.values())
            except JmError:
                pass
        editions.sort(key=lambda entry: int(entry["number"] or entry["id"]), reverse=True)
        result = {"items": parse_cards(markup, self.active_domain), "issues": editions}
        self._cache_set(key, result)
        return result

    def login(self, username: str, password: str, domain: str) -> str:
        if not isinstance(username, str) or not username.strip() or not isinstance(password, str) or not password:
            raise JmError("请输入账号和密码。", "input")
        if not domain or domain != self.preferred_domain:
            raise JmError("请先保存登录站点网址。", "input")
        origin = site_origin(domain)
        if not origin.startswith("https://"):
            raise JmError("账号密码登录需要使用 HTTPS 站点网址。", "input")
        url = origin + "/login"
        with requests.Session() as session:
            self.http.configure_session(session, direct=self.http._use_direct)
            session.headers.update({"User-Agent": USER_AGENT, "Referer": url})
            try:
                page = session.get(url, timeout=TIMEOUT, allow_redirects=False)
                page.raise_for_status()
                forms = lxml_html.fromstring(page.content).xpath('//form[@action="/login"][.//input[@name="password"]]')
                if not forms:
                    raise JmError("该线路没有显示登录表单，请切换线路。", "network")
                fields = {node.get("name"): node.get("value", "") for node in forms[0].xpath('.//input[@type="hidden"][@name]')}
                fields.update(username=username.strip(), password=password, id_remember="on", submit_login="")
                submitted = session.post(url, data=fields, timeout=TIMEOUT, allow_redirects=False)
                submitted.raise_for_status()
                # Verify authenticated navigation before accepting the site's session.
                profile = session.get(origin + "/", timeout=TIMEOUT, allow_redirects=False)
                profile.raise_for_status()
                doc = lxml_html.fromstring(profile.content)
                if not doc.xpath('//a[@href="/logout" or starts-with(@href, "/logout?") or @href="/logout/"]'):
                    raise JmError("站点没有确认登录，请检查账号、密码或站点验证要求。", "auth")
                prepared = session.prepare_request(requests.Request("GET", origin + "/"))
                cookie = prepared.headers.get("Cookie", "")
                if not cookie:
                    raise JmError("站点未返回登录会话。", "auth")
                return cookie
            except requests.RequestException as exc:
                raise JmError("登录请求未完成，请检查线路或代理。", "network") from exc

    def browse(self, sort: str = "mv", page: int = 1, category: str = "") -> dict[str, Any]:
        if category and category not in CATEGORIES:
            raise JmError("未知漫画类型。", "input")
        sort = sort if sort in ("mv", "mr", "mp") else "mv"
        page = max(1, min(int(page or 1), 80))
        key = f"browse:{self.active_domain}:{category}:{sort}:{page}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        path = f"/albums/{category}" if category else "/albums"
        html = self._get_text(f"{path}?o={sort}&page={page}")
        items = parse_cards(html, self.active_domain)
        has_next = f"page={page + 1}" in html or len(items) >= 40
        result = {
            "items": items,
            "page": page,
            "hasNext": bool(items) and has_next and page < 80,
            "sort": sort,
        }
        self._cache_set(key, result)
        return result

    def album(self, album_id: str) -> dict[str, Any]:
        album_id = str(album_id).strip()
        if not album_id.isdigit():
            raise JmError("相册编号不正确。", "input")
        key = f"album:{self.active_domain}:{album_id}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        html = self._get_text(f"/album/{album_id}/")
        result = parse_album(html, album_id, self.active_domain)
        self._cache_set(key, result)
        return result

    def photo(self, photo_id: str) -> dict[str, Any]:
        photo_id = str(photo_id).strip()
        if not photo_id.isdigit():
            raise JmError("章节编号不正确。", "input")
        key = f"photo:{self.active_domain}:{photo_id}"
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        html = self._get_text(f"/photo/{photo_id}/")
        result = parse_photo(html, photo_id, self.active_domain)
        self._cache_set(key, result)
        return result

    def public_photo(self, photo_id: str) -> dict[str, Any]:
        photo = self.photo(photo_id)
        return {key: value for key, value in photo.items() if key != "urls"}

    def is_allowed_url(self, url: str) -> bool:
        try:
            parsed = urlparse(url)
        except Exception:
            return False
        if not self.active_domain or parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username is not None:
            return False
        host = parsed.hostname.lower()
        base = urlparse(site_origin(self.active_domain))
        if parsed.scheme == base.scheme and parsed.port == base.port and (host == base.hostname or host.endswith("." + base.hostname)):
            return True
        with self._cache_lock:
            return (parsed.scheme, parsed.netloc) in self._media_origins

    def fetch_image_bytes(self, url: str) -> bytes:
        if not self.is_allowed_url(url):
            raise JmError("图片来源不在允许的域名内。", "forbidden")
        if self.image_origin:
            parts = urlparse(url)
            selected = site_origin(self.image_origin) + parts.path + ("?" + parts.query if parts.query else "")
            if selected != url:
                try:
                    data = self.http.get_bytes(selected)
                    if is_image_header(data):
                        return data
                except JmError:
                    pass
        try:
            return self.http.get_bytes(url)
        except JmError:
            # Image CDN hosts rotate; try the sibling hosts before giving up.
            parsed = urlparse(url)
            if not parsed.path.startswith("/media/"):
                raise
            base = urlparse(site_origin(self.active_domain))
            if base.scheme != "https" or base.port is not None or not parsed.hostname.endswith("." + base.hostname):
                raise
            hosts = [f"{prefix}.{base.hostname}" for prefix in ("cdn-msp", "cdn-msp2", "cdn-msp3")]
            for host in _dedupe(hosts):
                alt = f"https://{host}{parsed.path}"
                if parsed.query:
                    alt += "?" + parsed.query
                try:
                    return self.http.get_bytes(alt)
                except JmError:
                    continue
            raise

    def health(self, domain: str | None = None, proxy: str | None = None, cookie: str | None = None) -> dict[str, Any]:
        target = normalize_domain(self.http.domain if domain is None else domain)
        if not target:
            raise JmError("请先填写站点网址。", "unconfigured")
        proxy_value = normalize_proxy(proxy if proxy is not None else self.http.proxy)
        client = HttpClient(
            target,
            proxy_value,
            (self.http.cookie if target == self.http.domain else "") if cookie is None else cookie,
            timeout=(7, 14),
        )
        started = time.time()
        try:
            response = client.request(site_origin(target) + "/")
            return {
                "ok": response.status_code == 200,
                "domain": target,
                "status": response.status_code,
                "latencyMs": int((time.time() - started) * 1000),
                "proxy": proxy_value,
            }
        except JmError as exc:
            return {
                "ok": False,
                "domain": target,
                "status": exc.status,
                "kind": exc.kind,
                "message": exc.message,
                "latencyMs": int((time.time() - started) * 1000),
                "proxy": proxy_value,
            }
