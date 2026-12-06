from __future__ import annotations

import json
import os
import threading
from copy import deepcopy
from pathlib import Path
from typing import Any

from config import DEFAULT_STATE, normalize_domain, normalize_proxy

MAX_BOOKSHELF = 200
MAX_HISTORY = 60
MAX_SEARCH_HISTORY = 20
MAX_PROGRESS = 500
MAX_COOKIE = 12000


def _as_str(value: Any, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _as_bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


class StateStore:
    """Small, single-user state file with atomic writes."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._state: dict[str, Any] = deepcopy(DEFAULT_STATE)
        self.load()

    def _default(self) -> dict[str, Any]:
        return deepcopy(DEFAULT_STATE)

    def load(self) -> dict[str, Any]:
        with self._lock:
            data: dict[str, Any] = {}
            try:
                if self.path.exists():
                    data = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
            self._state = self._sanitize(data)
            return deepcopy(self._state)

    def _sanitize(self, data: Any) -> dict[str, Any]:
        base = self._default()
        if not isinstance(data, dict):
            return base

        settings = data.get("settings") if isinstance(data.get("settings"), dict) else {}
        domain = normalize_domain(settings.get("domain"))
        candidates = settings.get("lines")
        lines = [normalize_domain(line) for line in candidates if isinstance(line, str)] if isinstance(candidates, list) else []
        shunt = _as_str(settings.get("shunt"))
        base["settings"].update(
            {
                "domain": domain,
                "imageSource": normalize_domain(settings.get("imageSource")) if domain else "",
                "shunt": shunt if domain and shunt.isascii() and shunt.isdigit() and len(shunt) <= 6 else "",
                "lines": list(dict.fromkeys(line for line in [domain, *lines] if line)) if domain else [],
                "proxy": normalize_proxy(_as_str(settings.get("proxy"), base["settings"]["proxy"])),
                "cookie": _as_str(settings.get("cookie"))[:MAX_COOKIE] if domain else "",
                "accountName": _as_str(settings.get("accountName"))[:100] if domain and settings.get("cookie") else "",
                "autoRoute": _as_bool(settings.get("autoRoute"), True),
                "direction": settings.get("direction") if settings.get("direction") in ("rtl", "ltr") else base["settings"]["direction"],
                "downloadFormat": "cbz" if settings.get("downloadFormat") == "cbz" else "jpg",
                "mode": settings.get("mode") if settings.get("mode") in ("double", "single", "scroll") else "double",
                "coverAlone": _as_bool(settings.get("coverAlone"), True),
                "onboardingComplete": _as_bool(settings.get("onboardingComplete"), False),
            }
        )

        def clean_album(item: Any) -> dict[str, Any] | None:
            if not isinstance(item, dict):
                return None
            album_id = str(item.get("albumId", "")).strip()
            if not album_id.isdigit():
                return None
            return {
                "albumId": album_id,
                "title": _as_str(item.get("title"))[:300],
                "cover": _as_str(item.get("cover"))[:1000],
                "likes": _as_str(item.get("likes"))[:24],
                "views": _as_str(item.get("views"))[:24],
                "addedAt": item.get("addedAt") if isinstance(item.get("addedAt"), (int, float)) else 0,
            }

        bookshelf: list[dict[str, Any]] = []
        seen_albums: set[str] = set()
        for item in data.get("bookshelf", []) if isinstance(data.get("bookshelf"), list) else []:
            cleaned = clean_album(item)
            if cleaned and cleaned["albumId"] not in seen_albums:
                seen_albums.add(cleaned["albumId"])
                bookshelf.append(cleaned)
        base["bookshelf"] = bookshelf[:MAX_BOOKSHELF]

        history: list[dict[str, Any]] = []
        for item in data.get("history", []) if isinstance(data.get("history"), list) else []:
            if not isinstance(item, dict):
                continue
            photo_id = str(item.get("photoId", "")).strip()
            album_id = str(item.get("albumId", "")).strip()
            if not photo_id.isdigit():
                continue
            try:
                page = max(1, int(item.get("page", 1)))
                total = max(0, int(item.get("total", 0)))
            except Exception:
                page, total = 1, 0
            history.append(
                {
                    "albumId": album_id if album_id.isdigit() else photo_id,
                    "photoId": photo_id,
                    "albumTitle": _as_str(item.get("albumTitle"))[:300],
                    "photoTitle": _as_str(item.get("photoTitle"))[:300],
                    "cover": _as_str(item.get("cover"))[:1000],
                    "page": page,
                    "total": total,
                    "updatedAt": item.get("updatedAt") if isinstance(item.get("updatedAt"), (int, float)) else 0,
                }
            )
        base["history"] = history[:MAX_HISTORY]

        progress: dict[str, int] = {}
        raw_progress = data.get("progress") if isinstance(data.get("progress"), dict) else {}
        for key, value in list(raw_progress.items())[:MAX_PROGRESS]:
            if str(key).isdigit():
                try:
                    progress[str(key)] = max(1, int(value))
                except Exception:
                    pass
        base["progress"] = progress

        per_album: dict[str, dict[str, Any]] = {}
        raw_per_album = data.get("perAlbum") if isinstance(data.get("perAlbum"), dict) else {}
        for key, value in raw_per_album.items():
            if not str(key).isdigit() or not isinstance(value, dict):
                continue
            entry: dict[str, Any] = {}
            if value.get("direction") in ("rtl", "ltr"):
                entry["direction"] = value["direction"]
            if value.get("mode") in ("double", "single", "scroll"):
                entry["mode"] = value["mode"]
            if isinstance(value.get("coverAlone"), bool):
                entry["coverAlone"] = value["coverAlone"]
            if isinstance(value.get("swap"), bool):
                entry["swap"] = value["swap"]
            if entry:
                per_album[str(key)] = entry
        base["perAlbum"] = per_album

        search_history = []
        for item in data.get("searchHistory", []) if isinstance(data.get("searchHistory"), list) else []:
            if isinstance(item, str) and item.strip():
                search_history.append(item.strip()[:120])
            if len(search_history) >= MAX_SEARCH_HISTORY:
                break
        base["searchHistory"] = search_history

        return base

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        payload = json.dumps(self._state, ensure_ascii=False, indent=2)
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self) -> dict[str, Any]:
        with self._lock:
            return deepcopy(self._state)

    def replace(self, data: Any) -> dict[str, Any]:
        with self._lock:
            self._state = self._sanitize(data)
            self._save_locked()
            return deepcopy(self._state)

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            merged = deepcopy(self._state)
            merged.setdefault("settings", {}).update(patch if isinstance(patch, dict) else {})
            self._state = self._sanitize(merged)
            self._save_locked()
            return deepcopy(self._state)
