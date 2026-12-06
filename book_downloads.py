"""Save complete books independently of disposable reading caches."""
from contextlib import nullcontext
import hashlib
import json
import os
import re
import subprocess
import tempfile
import threading
import zipfile
from pathlib import Path

from config import CACHE_DIR, ROOT
from jm_source import JmError


def choose_folder():
    # The embedded Windows runtime has no Tk. Use the system folder dialog.
    script = """
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Windows.Forms
$dialog = New-Object Windows.Forms.FolderBrowserDialog
$dialog.Description = '选择漫画下载文件夹'
if ($dialog.ShowDialog() -eq 'OK') { [Console]::Write($dialog.SelectedPath) }
$dialog.Dispose()
"""
    result = subprocess.run(["powershell.exe", "-NoProfile", "-STA", "-Command", script],
                            capture_output=True, encoding="utf-8", check=True,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return Path(result.stdout) if result.stdout else None


class BookDownloads:
    def __init__(self, library=None):
        self.library = library or ROOT / "downloads"
        self.lock = threading.RLock()
        self.jobs = {}

    @staticmethod
    def key(domain, album_id):
        return hashlib.sha256(f"{domain}/{album_id}".encode()).hexdigest()[:24]

    def status(self, key):
        with self.lock:
            return dict(self.jobs.get(key, {"state": "idle"}))

    def exists(self, key):
        return (self.library / key / "book.json").is_file() or (self.library / (key + ".cbz")).is_file()

    def start(self, key, album_id, pipeline, mobile, cancelled, download_format="jpg"):
        with self.lock:
            if self.status(key)["state"] in ("choosing", "running"):
                return self.status(key)
            if mobile and self.exists(key):
                return {"state": "done", "key": key}
            job = self.jobs[key] = {"key": key, "state": "running" if mobile else "choosing"}
        threading.Thread(target=self._save, args=(job, album_id, pipeline, mobile, cancelled, download_format),
                         name="book-download", daemon=True).start()
        return self.status(key)

    def _update(self, job, **fields):
        with self.lock:
            job.update(fields)

    def _save(self, job, album_id, pipeline, mobile, cancelled, download_format):
        try:
            directory = self.library if mobile else choose_folder()
            if directory is None:
                self._update(job, state="cancelled")
                return
            if not mobile and directory.resolve().is_relative_to(CACHE_DIR.resolve()):
                raise JmError("请选择阅读缓存目录以外的文件夹。", "input")
            directory.mkdir(parents=True, exist_ok=True)
            self._update(job, state="running")
            def check_source():
                if cancelled():
                    raise JmError("站点设置已变更，请重新下载。", "busy")
            check_source()
            album = pipeline.source.album(album_id)
            book = {"key": job["key"], "albumId": album_id, "title": album["title"], "chapters": []}
            extension = ".cbz" if download_format == "cbz" else ""
            with tempfile.TemporaryDirectory(dir=directory, prefix=".jmreader-") as staging:
                temp = Path(staging) / ("book" + extension)
                if not extension:
                    temp.mkdir()
                container = zipfile.ZipFile(temp, "w") if extension else nullcontext()
                with container as archive:
                    def write(name, data):
                        if archive is not None:
                            archive.writestr(name, data)
                        else:
                            (temp / name).write_bytes(data)

                    for number, chapter in enumerate(album["chapters"], 1):
                        check_source()
                        photo = pipeline.source.photo(chapter["photoId"])
                        total = photo["total"]
                        if not total:
                            raise JmError("章节没有可下载的图片。", "empty")
                        prefix = f"{number:05d}"
                        if not extension:
                            (temp / prefix).mkdir()
                        if mobile:
                            book["chapters"].append({"photoId": photo["photoId"], "title": chapter["title"],
                                                     "total": total, "longStrip": photo["longStrip"], "prefix": prefix})
                        for page in range(1, total + 1):
                            check_source()
                            self._update(job, chapter=number, chapters=len(album["chapters"]), page=page, total=total)
                            write(f"{prefix}/{page:05d}.jpg", pipeline.fetch_page(photo, page))
                    if not album["chapters"]:
                        raise JmError("没有可下载的章节。", "empty")
                    if mobile:
                        write("book.json", json.dumps(book, ensure_ascii=False).encode("utf-8"))
                check_source()
                if mobile:
                    target = directory / (job["key"] + extension)
                    os.replace(temp, target)
                else:
                    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", album["title"]).strip(" .")[:96]
                    stem = f"JM{album_id} - {title or album_id}"
                    number = 1
                    while True:
                        suffix = f" ({number})" if number > 1 else ""
                        target = directory / (stem + suffix + extension)
                        try:
                            os.rename(temp, target)
                            break
                        except FileExistsError:
                            number += 1
            self._update(job, state="done", filename=target.name)
        except Exception as exc:
            self._update(job, state="error", message=getattr(exc, "message", "下载失败，请检查网络与剩余空间后重试。"))

    def book(self, key):
        try:
            manifest = self.library / key / "book.json"
            if manifest.is_file():
                return json.loads(manifest.read_text(encoding="utf-8"))
            with zipfile.ZipFile(self.library / (key + ".cbz")) as archive:
                return json.loads(archive.read("book.json"))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
            raise JmError("下载文件不存在或已损坏。", "notfound") from exc

    def books(self):
        result = []
        paths = [*self.library.glob("*.cbz"), *(f.parent for f in self.library.glob("*/book.json"))]
        for path in sorted(paths, key=lambda p: p.stat().st_mtime, reverse=True):
            if re.fullmatch(r"[0-9a-f]{24}", path.stem):
                result.append(self.book(path.stem))
        return result

    def page(self, key, photo_id, index):
        book = self.book(key)
        chapter = next((c for c in book["chapters"] if c["photoId"] == photo_id), None)
        if chapter is None or not 1 <= index <= chapter["total"]:
            raise JmError("下载文件中没有这一页。", "notfound")
        filename = f"{chapter['prefix']}/{index:05d}.jpg"
        if (self.library / key).is_dir():
            return (self.library / key / filename).read_bytes()
        with zipfile.ZipFile(self.library / (key + ".cbz")) as archive:
            return archive.read(filename)
