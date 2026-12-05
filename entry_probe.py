"""Measure the configured site's own shunt menu and the images it serves."""
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlsplit

import requests

from config import normalize_domain, site_origin
from jm_source import HttpClient, JmError, connection_error, is_image_header, parse_album, parse_cards, parse_photo, parse_shunts

PROBE_ERRORS = (JmError, requests.RequestException, ValueError, OSError)


def _client(settings, stop=None):
    # Benchmark each shunt in its own anonymous session, outside the user's login.
    client = HttpClient(settings["domain"], settings["proxy"], timeout=(4, 7))
    if stop is not None:
        client.retired = stop
    return client


def _page(client, path):
    with client._try_once(site_origin(client.domain) + path, direct=client._use_direct) as response:
        return response.content.decode("utf-8", "replace")


def _switch(client, path, shunt):
    if not shunt:
        return _page(client, path)
    url = path + ("&" if "?" in path else "?") + "shunt=" + quote(shunt)
    markup = _page(client, url)
    choices = parse_shunts(markup)
    if not any(row["value"] == shunt and row["active"] for row in choices):
        # Some sites establish a session on the first GET and apply the switch on the next.
        markup = _page(client, url)
        if not any(row["value"] == shunt and row["active"] for row in parse_shunts(markup)):
            raise JmError("站点未确认切换到该分流。", "shunt")
    return markup


def _failed(choice, exc):
    if isinstance(exc, requests.RequestException):
        exc = connection_error(exc, "")
    kind = exc.kind if isinstance(exc, JmError) else "parse"
    return {"value": choice["value"], "label": choice["label"], "ms": None,
            "kind": kind, "error": str(exc)}


def _measure(choice, fetch):
    start = time.perf_counter()
    try:
        fetch(choice["value"])
        ms = max(1, round((time.perf_counter() - start) * 1000))
    except PROBE_ERRORS as exc:
        return _failed(choice, exc)
    return {"value": choice["value"], "label": choice["label"], "ms": ms}


def _choices(markup):
    return parse_shunts(markup) or [{"value": "", "label": "站点默认分流", "active": True}]


def _race(choices, fetch):
    with ThreadPoolExecutor(max_workers=min(4, len(choices))) as pool:
        rows = list(pool.map(lambda row: _measure(row, fetch), choices))
    return sorted(rows, key=lambda row: (row["ms"] is None, row["ms"] or 0))


def measure_lines(settings, stop=None):
    path = "/albums?o=mr"
    choices = _choices(_page(_client(settings, stop), path))

    def run(choice):
        client = _client(settings, stop)
        try:
            _page(client, path)  # establish equivalent sessions before timing the switch
        except PROBE_ERRORS as exc:
            return _failed(choice, exc)

        def fetch(shunt):
            markup = _switch(client, path, shunt)
            if not parse_cards(markup, client.domain):
                raise ValueError("目录没有书目")
        return _measure(choice, fetch)

    with ThreadPoolExecutor(max_workers=min(4, len(choices))) as pool:
        rows = list(pool.map(run, choices))
    return sorted(rows, key=lambda row: (row["ms"] is None, row["ms"] or 0))


def measure_images(settings, shunt, stop=None):
    client = _client(settings, stop)
    choices = _choices(_page(client, "/albums?o=mr"))
    if shunt not in {choice["value"] for choice in choices}:
        raise JmError("站点分流列表已更新，请重新测速。", "input")
    cards = parse_cards(_switch(client, "/albums?o=mr", shunt), client.domain)
    if not cards:
        raise JmError("该分流未返回可测速的作品。", "empty")
    album_id = cards[0]["albumId"]
    album = parse_album(_page(client, "/album/" + album_id), album_id, client.domain)
    chapter = album["chapters"][0]["photoId"]
    path = "/photo/" + chapter

    def sample(choice):
        try:
            probe = _client(settings, stop)
            markup = _switch(probe, path, choice["value"])
            return parse_photo(markup, chapter, probe.domain)["urls"][0]
        except PROBE_ERRORS:
            return ""

    with ThreadPoolExecutor(max_workers=min(4, len(choices))) as pool:
        urls = list(pool.map(sample, choices))
    kind = "漫画页"
    if not any(urls):
        urls = [cards[0]["cover"]]
        kind = "封面"
    # Several official shunts can serve the same CDN. Time each distinct origin once.
    samples = {normalize_domain(url): url for url in urls if url and normalize_domain(url)}
    sources = [{"value": origin, "label": urlsplit(url).netloc} for origin, url in samples.items()]

    def fetch(origin):
        probe = _client(settings, stop)
        with probe._try_once(samples[origin], direct=probe._use_direct, stream=True) as response:
            data = bytearray()
            for chunk in response.iter_content(8192):
                data.extend(chunk)
                if len(data) >= 65536:
                    break
            if not is_image_header(data):
                raise ValueError("图源没有返回有效图片")
    return {"sample": kind, "sources": _race(sources, fetch) if sources else []}

