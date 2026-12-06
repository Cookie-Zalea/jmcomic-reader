"""Save complete books independently of disposable reading caches."""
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

    def start(self, key, album_id, pipeline, mobile, cancelled):
        with self.lock:
            if self.status(key)["state"] in ("choosing", "running"):
                return self.status(key)
            if mobile and (self.library / (key + ".cbz")).is_file():
                return {"state": "done", "key": key}
            job = self.jobs[key] = {"key": key, "state": "running" if mobile else "choosing"}
        threading.Thread(target=self._save, args=(job, album_id, pipeline, mobile, cancelled),
                         name="book-download", daemon=True).start()
        return self.status(key)

    def _update(self, job, **fields):
        with self.lock:
            job.update(fields)

    def _save(self, job, album_id, pipeline, mobile, cancelled):
        temp = None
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
            with tempfile.NamedTemporaryFile(dir=directory, prefix=".jmreader-", suffix=".part", delete=False) as output:
                temp = Path(output.name)
                with zipfile.ZipFile(output, "w") as archive:
                    for number, chapter in enumerate(album["chapters"], 1):
                        check_source()
                        photo = pipeline.source.photo(chapter["photoId"])
                        total = photo["total"]
                        if not total:
                            raise JmError("章节没有可下载的图片。", "empty")
                        prefix = f"{number:05d}"
                        if mobile:
                            book["chapters"].append({"photoId": photo["photoId"], "title": chapter["title"],
                                                     "total": total, "longStrip": photo["longStrip"], "prefix": prefix})
                        for page in range(1, total + 1):
                            check_source()
                            self._update(job, chapter=number, chapters=len(album["chapters"]), page=page, total=total)
                            archive.writestr(f"{prefix}/{page:05d}.jpg", pipeline.fetch_page(photo, page))
                    if not album["chapters"]:
                        raise JmError("没有可下载的章节。", "empty")
                    if mobile:
                        archive.writestr("book.json", json.dumps(book, ensure_ascii=False))
            check_source()
            if mobile:
                target = directory / (job["key"] + ".cbz")
                os.replace(temp, target)
            else:
                title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", album["title"]).strip(" .")[:96]
                stem = f"JM{album_id} - {title or album_id}"
                target = directory / (stem + ".cbz")
                number = 1
                while True:
                    try:
                        os.rename(temp, target)  # On Windows, never replaces an existing file.
                        break
                    except FileExistsError:
                        number += 1
                        target = directory / f"{stem} ({number}).cbz"
            self._update(job, state="done", filename=target.name)
        except Exception as exc:
            self._update(job, state="error", message=getattr(exc, "message", "下载失败，请检查网络与剩余空间后重试。"))
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)

    def book(self, key):
        try:
            with zipfile.ZipFile(self.library / (key + ".cbz")) as archive:
                return json.loads(archive.read("book.json"))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
            raise JmError("下载文件不存在或已损坏。", "notfound") from exc

    def books(self):
        result = []
        for path in sorted(self.library.glob("*.cbz"), key=lambda p: p.stat().st_mtime, reverse=True):
            if re.fullmatch(r"[0-9a-f]{24}", path.stem):
                result.append(self.book(path.stem))
        return result

    def page(self, key, photo_id, index):
        book = self.book(key)
        chapter = next((c for c in book["chapters"] if c["photoId"] == photo_id), None)
        if chapter is None or not 1 <= index <= chapter["total"]:
            raise JmError("下载文件中没有这一页。", "notfound")
        with zipfile.ZipFile(self.library / (key + ".cbz")) as archive:
            return archive.read(f"{chapter['prefix']}/{index:05d}.jpg")
