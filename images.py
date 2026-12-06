from __future__ import annotations

import hashlib
import io
import os
import threading
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from PIL import Image

from config import ASSETS_DIR, CACHE_DIR, IMAGES_DIR
from jm_source import JmError, JmSource

SCRAMBLE_220980 = 220980
SCRAMBLE_268850 = 268850
SCRAMBLE_421926 = 421926

# Bump this whenever the decoder changes, so old wrong images are not served.
IMAGE_CACHE_VERSION = "v2"


def get_num(scramble_id: int, aid: int, filename: str) -> int:
    """Number of horizontal strips used by JM's image scramble."""
    try:
        scramble_id = int(scramble_id)
        aid = int(aid)
    except Exception:
        return 0
    if scramble_id <= 0 or aid < scramble_id:
        return 0
    if aid < SCRAMBLE_268850:
        return 10
    x = 10 if aid < SCRAMBLE_421926 else 8
    # JM hashes the file name *without* its extension. Using "00002.webp"
    # here produces a plausible but wrong strip count (a bug that is easy
    # to miss because the output still looks "almost" right).
    stem = filename.rsplit(".", 1)[0]
    digest = hashlib.md5(f"{aid}{stem}".encode("utf-8")).hexdigest()
    return (ord(digest[-1]) % x) * 2 + 2


def decode_image(raw: bytes, scramble_id: int, aid: int, filename: str) -> Image.Image:
    try:
        image = Image.open(io.BytesIO(raw))
        image.load()
    except Exception as exc:
        raise JmError("图片解码失败，可能下载不完整。", "image") from exc
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    elif image.mode == "L":
        image = image.convert("RGB")

    num = get_num(scramble_id, aid, filename)
    if num <= 0:
        return image

    width, height = image.size
    if height < num:
        return image

    decoded = Image.new("RGB", (width, height))
    over = height % num
    for index in range(num):
        move = height // num
        y_src = height - (move * (index + 1)) - over
        y_dst = move * index
        if index == 0:
            move += over
        else:
            y_dst += over
        if move <= 0 or y_src < 0:
            continue
        decoded.paste(
            image.crop((0, y_src, width, y_src + move)),
            (0, y_dst, width, y_dst + move),
        )
    return decoded


class ImagePipeline:
    def __init__(self, source: JmSource, prepare_image: Callable[[bytes], bytes] | None = None):
        self.source = source
        self.prepare_image = prepare_image
        self._long_page = None  # Compressed bytes for tiles of the most recently viewed long page.
        self._download_semaphore = threading.BoundedSemaphore(3)
        self._locks_guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._tasks_guard = threading.RLock()
        self._tasks: dict[str, dict[str, Any]] = {}
        for path in (IMAGES_DIR, ASSETS_DIR):
            path.mkdir(parents=True, exist_ok=True)

    def _lock_for(self, key: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(key)
            if lock is None:
                lock = threading.Lock()
                self._locks[key] = lock
            return lock

    def image_path(self, photo_id: str, index: int) -> Path:
        return IMAGES_DIR / IMAGE_CACHE_VERSION / str(photo_id) / f"{int(index):05d}.jpg"

    def _fetch_image(self, url: str) -> bytes:
        raw = self.source.fetch_image_bytes(url)
        return self.prepare_image(raw) if self.prepare_image else raw

    def get_image(self, photo_id: str, index: int, *, persist: bool = False) -> bytes:
        if not self.source.active_domain:
            raise JmError("请先填写站点网址。", "unconfigured")
        photo_id = str(photo_id).strip()
        if not photo_id.isdigit():
            raise JmError("章节编号不正确。", "input")
        index = int(index)
        if index < 1:
            raise JmError("页码不正确。", "input")

        path = self.image_path(photo_id, index)
        if path.exists() and path.stat().st_size > 0:
            data = path.read_bytes()
            if data[:2] == b"\xff\xd8":
                return data

        lock = self._lock_for(f"{photo_id}:{index}")
        with lock:
            if path.exists() and path.stat().st_size > 0:
                data = path.read_bytes()
                if data[:2] == b"\xff\xd8":
                    return data

            photo = self.source.photo(photo_id)
            total = int(photo.get("total") or 0)
            if index > total:
                raise JmError("页码超出范围。", "notfound", 404)
            source_key = (self.source.http, photo_id, index)
            long_page = self._long_page
            if long_page and long_page[0] == source_key:
                data = long_page[1]
            else:
                data = self.fetch_page(photo, index)
                with Image.open(io.BytesIO(data)) as page:
                    if page.height > 12000 and len(data) <= 24 * 1024 * 1024:
                        self._long_page = (source_key, data)
            if not persist:
                return data

            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            tmp.write_bytes(data)
            os.replace(tmp, path)
            return data

    def fetch_page(self, photo, index):
        source_url = photo["urls"][index - 1]
        filename = Path(urlparse(source_url).path).name or f"{index:05d}.webp"

        with self._download_semaphore:
            raw = self._fetch_image(source_url)

        image = decode_image(
            raw,
            int(photo.get("scrambleId") or 0),
            int(photo.get("aid") or photo["photoId"]),
            filename,
        )
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=92)
        return buffer.getvalue()

    def get_image_tile(self, photo_id: str, index: int, top: int, height: int) -> bytes:
        if top < 0 or top % 4096 or height != 4096:
            raise JmError("图片分段参数无效。", "input")
        photo_id = str(photo_id).strip()
        if not photo_id.isdigit() or index < 1:
            raise JmError("章节编号或页码不正确。", "input")
        tile_dir = self.image_path(photo_id, index).parent / "tiles" / f"{index:05d}"
        tile_path = tile_dir / f"{top // 4096:05d}.jpg"
        lock = self._lock_for(f"tiles:{photo_id}:{index}")
        with lock:
            if tile_path.is_file():
                return tile_path.read_bytes()
            data = self.get_image(photo_id, index)
            try:
                with Image.open(io.BytesIO(data)) as image:
                    image.load()
                    if top >= image.height:
                        raise JmError("图片分段超出范围。", "notfound", 404)
                    tile = image.crop((0, top, image.width, min(top + height, image.height)))
                    output = io.BytesIO()
                    tile.save(output, "JPEG", quality=92)
                    return output.getvalue()
            except JmError:
                raise
            except Exception as exc:
                raise JmError("图片分段读取失败。", "image") from exc

    def get_asset(self, url: str) -> bytes:
        if not self.source.is_allowed_url(url):
            raise JmError("图片来源不在允许的域名内。", "forbidden")
        key = hashlib.sha1(url.encode("utf-8")).hexdigest()
        path = ASSETS_DIR / f"{key}.jpg"
        if path.exists() and path.stat().st_size > 500:
            return path.read_bytes()

        lock = self._lock_for(f"asset:{key}")
        with lock:
            if path.exists() and path.stat().st_size > 500:
                return path.read_bytes()
            raw = self._fetch_image(url)
            try:
                image = Image.open(io.BytesIO(raw))
                image.load()
                if image.mode != "RGB":
                    image = image.convert("RGB")
                buffer = io.BytesIO()
                image.save(buffer, "JPEG", quality=88)
                data = buffer.getvalue()
            except Exception as exc:
                raise JmError("封面解码失败。", "image") from exc
            return data

    def cache_stats(self) -> dict[str, Any]:
        total = 0
        files = 0
        for root, _, names in os.walk(CACHE_DIR):
            for name in names:
                try:
                    total += (Path(root) / name).stat().st_size
                    files += 1
                except OSError:
                    pass
        with self._tasks_guard:
            active = any(t.get("state") in ("running", "cancelling") for t in self._tasks.values())
        return {"bytes": total, "files": files, "active": active}

    def clear_cache(self) -> dict[str, Any]:
        with self._tasks_guard:
            if any(t.get("state") in ("running", "cancelling") for t in self._tasks.values()):
                raise JmError("还有下载任务在跑，等它结束或先取消。", "busy")
            self._tasks.clear()
            self._long_page = None
        removed = 0
        for child in list(CACHE_DIR.iterdir()):
            try:
                if child.is_dir():
                    for root, _, names in os.walk(child, topdown=False):
                        for name in names:
                            try:
                                (Path(root) / name).unlink()
                                removed += 1
                            except OSError:
                                pass
                        try:
                            Path(root).rmdir()
                        except OSError:
                            pass
                else:
                    child.unlink()
                    removed += 1
            except OSError:
                pass
        IMAGES_DIR.mkdir(parents=True, exist_ok=True)
        ASSETS_DIR.mkdir(parents=True, exist_ok=True)
        return {"removed": removed}

    # ---- whole-chapter download -------------------------------------------------

    def _task_public(self, task: dict[str, Any]) -> dict[str, Any]:
        return {
            "photoId": task.get("photoId"),
            "state": task.get("state"),
            "done": task.get("done", 0),
            "failed": task.get("failed", 0),
            "total": task.get("total", 0),
            "message": task.get("message", ""),
            "startedAt": task.get("startedAt", 0),
        }

    def start_download(self, photo_id: str) -> dict[str, Any]:
        photo_id = str(photo_id).strip()
        if not photo_id.isdigit():
            raise JmError("章节编号不正确。", "input")
        with self._tasks_guard:
            existing = self._tasks.get(photo_id)
            if existing and existing.get("state") in ("running", "cancelling"):
                return self._task_public(existing)
            task = {
                "photoId": photo_id,
                "state": "running",
                "done": 0,
                "failed": 0,
                "total": 0,
                "message": "",
                "startedAt": time.time(),
                "cancel": threading.Event(),
            }
            self._tasks[photo_id] = task
        thread = threading.Thread(target=self._download_worker, args=(photo_id, task), daemon=True)
        thread.start()
        return self._task_public(task)

    def _download_worker(self, photo_id: str, task: dict[str, Any]) -> None:
        try:
            photo = self.source.photo(photo_id)
            total = int(photo.get("total") or 0)
            with self._tasks_guard:
                task["total"] = total
            if total <= 0:
                raise JmError("这一话没有图片。", "empty")

            def one(index: int) -> bool:
                if task["cancel"].is_set():
                    return False
                try:
                    self.get_image(photo_id, index, persist=True)
                    return True
                except Exception:
                    return False

            with ThreadPoolExecutor(max_workers=3) as pool:
                futures = []
                for index in range(1, total + 1):
                    if task["cancel"].is_set():
                        break
                    futures.append(pool.submit(one, index))
                    time.sleep(0.06)
                for future in futures:
                    ok = False
                    try:
                        ok = bool(future.result())
                    except Exception:
                        ok = False
                    with self._tasks_guard:
                        if ok:
                            task["done"] += 1
                        else:
                            task["failed"] += 1

            with self._tasks_guard:
                if task["cancel"].is_set():
                    task["state"] = "cancelled"
                elif task["done"] == 0:
                    task["state"] = "error"
                    task["message"] = "所有图片都下载失败，可能是网络或站点限制。"
                else:
                    task["state"] = "done"
                    if task["failed"]:
                        task["message"] = f"{task['failed']} 页失败，可重试补齐。"
        except JmError as exc:
            with self._tasks_guard:
                task["state"] = "error"
                task["message"] = exc.message
        except Exception as exc:
            with self._tasks_guard:
                task["state"] = "error"
                task["message"] = f"下载中断：{exc}"

    def get_download(self, photo_id: str) -> dict[str, Any]:
        with self._tasks_guard:
            task = self._tasks.get(str(photo_id))
            if not task:
                return {"photoId": str(photo_id), "state": "idle", "done": 0, "failed": 0, "total": 0}
            return self._task_public(task)

    def cancel_download(self, photo_id: str) -> dict[str, Any]:
        with self._tasks_guard:
            task = self._tasks.get(str(photo_id))
            if task:
                task["cancel"].set()
                if task.get("state") == "running":
                    task["state"] = "cancelling"
                return self._task_public(task)
        return {"photoId": str(photo_id), "state": "idle", "done": 0, "failed": 0, "total": 0}

    def cancel_all(self) -> None:
        with self._tasks_guard:
            for photo_id in self._tasks:
                self.cancel_download(photo_id)

    def cached_pages(self, photo_id: str) -> int:
        folder = IMAGES_DIR / IMAGE_CACHE_VERSION / str(photo_id)
        if not folder.exists():
            return 0
        return sum(1 for path in folder.glob("*.jpg") if path.stat().st_size > 0)

    def export_chapter(self, photo_id: str, total: int, title: str) -> tuple[Path, str]:
        photo_id = str(photo_id).strip()
        if not photo_id.isdigit() or total < 1 or total > 10000:
            raise JmError("章节编号不正确。", "input")
        folder = IMAGES_DIR / IMAGE_CACHE_VERSION / photo_id
        files = [folder / f"{index:05d}.jpg" for index in range(1, total + 1)]
        if any(not path.is_file() or path.stat().st_size <= 0 for path in files):
            raise JmError("请先完成本话缓存，再导出下载。", "incomplete")

        output_dir = CACHE_DIR / "downloads"
        output_dir.mkdir(parents=True, exist_ok=True)
        output = output_dir / f"{photo_id}.cbz"
        temp = output.with_suffix(".cbz.part")
        with self._lock_for(f"export:{photo_id}"):
            try:
                with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_STORED) as archive:
                    for index, path in enumerate(files, 1):
                        archive.write(path, f"{index:05d}.jpg")
                os.replace(temp, output)
            finally:
                temp.unlink(missing_ok=True)

        name = "".join(char for char in title if char not in '<>:"/\\|?*' and ord(char) >= 32).strip(" .")[:180]
        return output, f"{name or photo_id}.cbz"
