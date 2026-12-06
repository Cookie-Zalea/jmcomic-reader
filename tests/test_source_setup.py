import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from app import choose_port
from config import API_VERSION, INSTALL_ID, VERSION, normalize_domain
from images import ImagePipeline
from jm_source import JmSource
from server import AppContext, create_server
from state_store import StateStore


class SourceSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = StateStore(Path(self.tmp.name) / "state.json")
        self.source = JmSource("")
        self.ctx = AppContext(self.store, self.source, ImagePipeline(self.source), time.time(), 0)
        self.server = create_server(self.ctx, "127.0.0.1", 0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}/api/"
        self.client = requests.Session()
        self.client.trust_env = False
        self.addCleanup(self.client.close)

    def test_blocked_content_and_hidden_history_before_setup_and_after_disconnect(self):
        self.store.replace({"history": [{"albumId":"1", "photoId":"2", "albumTitle":"saved"}]})
        for attempt in range(2):
            with patch.object(self.source.http, "_try_once", side_effect=AssertionError("network")), patch.object(
                self.ctx.images, "get_image", side_effect=AssertionError("cache")
            ):
                for route in ["home", "search?q=x", "weekly", "tags", "category", "album/1",
                              "photo/2", "image/2/1", "asset?u=x", "download/2", "cache", "health?domain=reader.test"]:
                    res = self.client.get(self.base + route)
                    self.assertEqual(res.json()["kind"], "unconfigured", route)
                for route in ["login", "download/2"]:
                    self.assertEqual(self.client.post(self.base + route, json={}).status_code, 409)
                self.assertEqual(self.client.get(self.base + "state").json()["history"], [])
            if attempt == 0:
                saved = self.client.put(self.base + "settings", json={"domain":"https://reader.test/album/1"}).json()
                self.assertEqual(saved["settings"]["domain"], "reader.test")
                self.assertEqual(saved["history"][0]["albumTitle"], "saved")
                with patch.object(self.source.http, "get_text", return_value="<html></html>") as fetch:
                    self.assertEqual(self.client.get(self.base + "home").status_code, 200)
                    fetch.assert_called_once()
                self.client.put(self.base + "settings", json={"domain":""}).raise_for_status()
                self.assertEqual(self.client.put(self.base + "state", json=saved).status_code, 409)
        self.assertEqual(self.store.get()["history"][0]["albumTitle"], "saved")

    def test_download_format_defaults_and_persists_after_restart(self):
        self.assertEqual(self.store.get()["settings"]["downloadFormat"], "jpg")
        for selected in ("cbz", "jpg"):
            self.client.put(self.base + "settings", json={"downloadFormat": selected}).raise_for_status()
            self.assertEqual(StateStore(Path(self.tmp.name) / "state.json").get()["settings"]["downloadFormat"], selected)

    def test_mobile_backend_requires_its_private_webview_session(self):
        self.ctx.access_token = "test-session"
        self.assertEqual(self.client.get(self.base+"state").status_code, 403)
        self.assertEqual(self.client.get(self.base+"ping", cookies={"jmreader_access":"other"}).status_code, 403)
        self.assertEqual(self.client.get(self.base+"state", cookies={"jmreader_access":"test-session"}).status_code, 200)

    def test_cbz_endpoint_returns_a_downloadable_attachment(self):
        self.source.configure("reader.test", "", "", True, [], "")
        archive = Path(self.tmp.name) / "chapter.cbz"
        archive.write_bytes(b"cbz-content")
        with patch.object(self.ctx.images, "export_chapter", return_value=(archive, "测试章节.cbz")) as export:
            response = self.client.get(self.base + "download/123/cbz?total=2&title=test", timeout=4)
            export.assert_called_once_with("123", 2, "test")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"cbz-content")
        self.assertIn("attachment;", response.headers["Content-Disposition"])
        self.assertIn("filename*=UTF-8''", response.headers["Content-Disposition"])

    def test_invalid_source_and_older_service(self):
        self.assertEqual(self.client.put(self.base+"settings", json={"domain":"not a url"}).status_code, 400)
        self.assertEqual(normalize_domain("http://localhost:9000/path"), "http://localhost:9000")
        self.assertEqual(normalize_domain(""), "")
        old = {"apiVersion":API_VERSION, "installId":INSTALL_ID, "version":"previous"}
        new = {"apiVersion":API_VERSION, "installId":INSTALL_ID, "version":VERSION}
        with patch("app.local_ping", side_effect=[old,new]), patch("app.port_free", return_value=False):
            self.assertEqual(choose_port(8756), (8757, True))

