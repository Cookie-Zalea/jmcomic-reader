from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

APP_NAME = "JMComic 阅读器"
VERSION = "1.3.7"
API_VERSION = 6

ROOT = Path(os.environ.get("JMREADER_APP_DIR") or Path(__file__).resolve().parent)
INSTALL_ID = hashlib.sha256(str(ROOT).casefold().encode()).hexdigest()[:20]
WEB_DIR = ROOT / "web"
DATA_DIR = ROOT / "data"
CACHE_DIR = ROOT / "cache"
IMAGES_DIR = CACHE_DIR / "images"
ASSETS_DIR = CACHE_DIR / "assets"
STATE_FILE = DATA_DIR / "state.json"
LOG_FILE = DATA_DIR / "app.log"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_STATE = {
    "settings": {
        "domain": "",
        "lines": [],
        "imageSource": "",
        "shunt": "",
        "proxy": "",
        "cookie": "",
        "accountName": "",
        "autoRoute": True,
        "theme": "light",
        "direction": "ltr",
        "mode": "double",
        "downloadFormat": "jpg",
        "coverAlone": True,
        "onboardingComplete": False,
    },
    "bookshelf": [],
    "history": [],
    "progress": {},
    "perAlbum": {},
    "searchHistory": [],
}


def ensure_dirs() -> None:
    for path in (DATA_DIR, CACHE_DIR, IMAGES_DIR, ASSETS_DIR):
        path.mkdir(parents=True, exist_ok=True)


def normalize_proxy(value: str | None) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if "://" not in value:
        value = "http://" + value
    return value.rstrip("/")


def normalize_domain(value: str | None) -> str:
    raw = value.strip() if isinstance(value, str) else ""
    if not raw:
        return ""
    try:
        parts = urlsplit(raw if "://" in raw else "https://" + raw)
        if parts.scheme not in ("https", "http") or parts.username is not None or not parts.hostname:
            return ""
        host = parts.hostname.encode("idna").decode("ascii").lower()
        if not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in host.split(".")):
            return ""
        port = parts.port
        if port == 0:
            return ""
    except (UnicodeError, ValueError):
        return ""
    hostport = host if port in (None, 443 if parts.scheme == "https" else 80) else f"{host}:{port}"
    return hostport if parts.scheme == "https" else "http://" + hostport


def site_origin(site: str) -> str:
    if not site:
        return ""
    return site if site.startswith("http://") else "https://" + site
