"""Read and update the configured site's authenticated HTML favorites."""
import re
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

import requests
from lxml import html

from config import site_origin
from jm_source import JmError, TIMEOUT, _absolute, _text


def parse_favorite_state(markup, album_id):
    doc = html.fromstring(markup)
    controls = doc.xpath('//*[@id=$primary or @id=$secondary]', primary="album_favorite_" + album_id,
                         secondary="favorite_album_" + album_id)
    if not controls:
        if doc.xpath('//a[contains(@href, "login-modal")]') or doc.xpath('//form[@action="/login"]') and not doc.xpath('//a[contains(@href, "/logout")]'):
            raise JmError("账号登录已失效，请重新登录。", "auth")
        raise JmError("站点未返回这本漫画的收藏状态。", "parse")
    for control in controls:
        if "btn-primary" in control.get("class", "").split():
            return True
        for icon in control.xpath(".//i"):
            classes = set(icon.get("class", "").split())
            if classes.intersection({"fas", "fa"}) and classes.intersection({"fa-star", "fa-bookmark"}):
                return True
    return False


def parse_folder(markup, domain, page):
    doc = html.fromstring(markup)
    entries = doc.xpath('//*[starts-with(@id, "favorites_album_")]')
    options = doc.xpath('//select[@name="movefolder-fid"]/option')
    total = re.search(r"(?:總數|总数)\s*[:：]\s*(\d+)", _text(doc))
    if not entries and not total and not options:
        if not doc.xpath('//a[contains(@href,"/logout")]'):
            raise JmError("账号登录已失效，请重新登录。", "auth")
        raise JmError("未读到账号收藏夹，请重试。", "parse")
    items = {}
    for entry in entries:
        links = entry.xpath('.//a[starts-with(@href,"/album/")]')
        if not links:
            continue
        match = re.match(r"/album/(\d+)(?:/|$)", links[0].get("href", ""))
        if not match:
            continue
        album_id = match[1]
        images = entry.xpath(".//img")
        names = entry.xpath('.//*[contains(@class,"video-title")]')
        title = _text(names[0]) if names else ""
        cover = ""
        if images:
            image = images[0]
            title = title or image.get("title") or image.get("alt") or ""
            cover = _absolute(image.get("data-original") or image.get("data-src") or image.get("src") or "", domain)
        items[album_id] = {"albumId":album_id, "title":title or f"JM{album_id}", "cover":cover}
    next_page = any(str(page+1) in parse_qs(urlsplit(href).query).get("page", [])
                    for href in doc.xpath('//a[@href]/@href'))
    folders = {opt.get("value"): _text(opt) for opt in options if (opt.get("value") or "").isdigit()}
    return {"items": list(items.values()), "page":page, "hasNext":next_page,
            "folders":[{"id":key, "name":name} for key,name in folders.items()]}


class AccountFavorites:
    def __init__(self, client, account_name):
        if not client.domain or not client.cookie:
            raise JmError("请先登录站点账号。", "auth")
        self.client = client
        self.origin = site_origin(client.domain)
        self.account_name = account_name

    def _request(self, path, data=None):
        target = self.origin + path
        client = self.client
        session = client._session(direct=client._use_direct)
        headers = {"Cookie": client.cookie, "Referer": self.origin + "/", "Cache-Control":"no-cache"}
        if data is not None:
            headers.update({"X-Requested-With":"XMLHttpRequest", "Origin":self.origin})
        try:
            for _ in range(4):
                if client.retired.is_set():
                    raise JmError("账号或站点已改变，请重试。", "busy")
                res = session.request("GET" if data is None else "POST", target, data=data,
                                      headers=headers, timeout=TIMEOUT, allow_redirects=False)
                if res.status_code in (401, 403):
                    raise JmError("站点拒绝了收藏请求，请检查登录状态。", "auth")
                if not res.is_redirect:
                    res.raise_for_status()
                    return res
                target = urljoin(target, res.headers["Location"])
                if not target.startswith(self.origin + "/") or urlsplit(target).path.rstrip("/") == "/login":
                    raise JmError("账号登录已失效，请重新登录。", "auth")
                if data is not None:
                    raise JmError("站点未确认收藏操作，请刷新状态。", "network")
        except requests.RequestException as exc:
            raise JmError("账号收藏请求未完成，请检查网络后刷新。", "network") from exc
        raise JmError("账号页面重定向次数过多。", "network")

    def status(self, album_id):
        res = self._request(f"/album/{album_id}/")
        return parse_favorite_state(res.content.decode("utf-8", "replace"), album_id)

    def set(self, album_id, wanted):
        if self.status(album_id) != wanted:
            data = {"album_id": album_id}
            if wanted:
                data["fid"] = "0"
            path = "/ajax/favorite_album" if wanted else "/ajax/delete_favorite_album"
            try:
                reply = self._request(path, data).json()
            except ValueError as exc:
                raise JmError("站点未返回收藏确认，请刷新后重试。", "network") from exc
            if not isinstance(reply, dict) or str(reply.get("status")) != "1":
                raise JmError("站点未确认收藏操作，请检查账号或收藏夹容量。", "network")
        return {"favorite": wanted}

    def folder(self, page, folder_id):
        if self.account_name:
            path = "/user/" + quote(self.account_name, safe="") + "/favorite/albums"
        else:
            profile = html.fromstring(self._request("/user/").content.decode("utf-8", "replace"))
            paths = [urlsplit(link).path for link in profile.xpath('//a[@href]/@href')]
            path = next((p for p in paths if re.fullmatch(r"/user/[^/]+/favorite/albums/?", p)), None)
            if not path:
                raise JmError("无法识别当前收藏账号，请使用账号密码重新登录。", "auth")
        res = self._request(path + "?" + urlencode({"page":page, "folder":folder_id, "o":"mr"}))
        return parse_folder(res.content.decode("utf-8", "replace"), self.client.domain, page)

