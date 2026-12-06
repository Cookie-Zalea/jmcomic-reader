import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from book_downloads import BookDownloads
from images import ImagePipeline


class BookDownloadsTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.shelf = BookDownloads(self.root / "downloads")
        self.key = self.shelf.key("reader.test", "7")
        self.pipeline = Mock()
        self.pipeline.source.album.return_value = {
            "title": "测试漫画", "chapters": [{"photoId": n, "title": n} for n in ["3", "1"]]}
        self.pipeline.source.photo.side_effect = lambda n: {"photoId": n, "total": 2, "longStrip": False}
        self.pipeline.fetch_page.side_effect = lambda photo, page: f"{photo['photoId']}-{page}".encode()

    def finish(self, mobile, download_format='jpg'):
        self.shelf.start(self.key, "7", self.pipeline, mobile, lambda: False, download_format)
        for _ in range(500):
            status = self.shelf.status(self.key)
            if status["state"] not in ("running", "choosing"):
                return status
            time.sleep(.01)
        self.fail("book download did not finish")

    def test_mobile_library_survives_cache_cleanup_and_reopening(self):
        self.assertEqual(self.finish(True)["state"], "done")
        cache = self.root / "cache"
        with patch("images.CACHE_DIR", cache), patch("images.IMAGES_DIR", cache / "images"), patch("images.ASSETS_DIR", cache / "assets"):
            images = ImagePipeline(Mock())
            (cache / "images" / "temporary.jpg").write_bytes(b"cache")
            self.assertEqual(images.clear_cache()["removed"], 1)
        reopened = BookDownloads(self.shelf.library)
        book, = reopened.books()
        self.assertEqual([c["photoId"] for c in book["chapters"]], ["3", "1"])
        self.assertEqual(reopened.page(self.key, "1", 2), b"1-2")

    def test_windows_defaults_to_jpg_and_does_not_overwrite(self):
        target = self.root / "chosen"
        with patch("book_downloads.choose_folder", return_value=target):
            for _ in range(2):
                self.assertEqual(self.finish(False)["state"], "done")
        folders = list(target.iterdir())
        self.assertEqual(len(folders), 2)
        for folder in folders:
            self.assertEqual([p.read_bytes() for p in sorted(folder.glob("*/*.jpg"))],
                             [b"3-1", b"3-2", b"1-1", b"1-2"])

    def test_android_can_still_read_cbz_downloads(self):
        self.assertEqual(self.finish(True, "cbz")["state"], "done")
        reopened = BookDownloads(self.shelf.library)
        self.assertEqual(reopened.books()[0]["key"], self.key)
        self.assertEqual(reopened.page(self.key, "1", 2), b"1-2")

    def test_windows_saves_all_pages_to_selected_folder(self):
        target = self.root / "chosen"
        with patch("book_downloads.choose_folder", return_value=target):
            self.assertEqual(self.finish(False, "cbz")["state"], "done")
        archive, = target.iterdir()
        with zipfile.ZipFile(archive) as book:
            self.assertEqual([book.read(p) for p in book.namelist()], [b"3-1", b"3-2", b"1-1", b"1-2"])

    def test_cancel_or_network_error_does_not_publish_partial_book(self):
        with patch("book_downloads.choose_folder", return_value=None):
            self.assertEqual(self.finish(False)["state"], "cancelled")
        self.pipeline.fetch_page.side_effect = [b"first", OSError("offline")]
        self.assertEqual(self.finish(True)["state"], "error")
        self.assertEqual(list(self.shelf.library.iterdir()), [])
