"""Run the same reader APIs inside the APK, scoped to this WebView session."""
import json
import os
import secrets
import threading
import time

_server = None
_lock = threading.Lock()


def prepare_image(raw):
    webp = raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    avif = raw[4:8] == b"ftyp" and raw[8:12] in (b"avif", b"avis")
    if not webp and not avif:
        return raw
    # The Android Pillow wheel has no WebP decoder. Use the platform codec
    # before passing the page to the reader's normal strip restoration.
    from android.graphics import Bitmap, BitmapFactory
    from java.io import ByteArrayOutputStream
    from jm_source import JmError
    bitmap = BitmapFactory.decodeByteArray(raw, 0, len(raw))
    if bitmap is None:
        raise JmError("Android 无法解码这张图片。", "image")
    try:
        output = ByteArrayOutputStream()
        if not bitmap.compress(Bitmap.CompressFormat.PNG, 100, output):
            raise JmError("Android 无法转换这张图片。", "image")
        return bytes(output.toByteArray())
    finally:
        bitmap.recycle()


def start(private_directory, proxy="", bypass=""):
    global _server
    with _lock:
        for key in ("http_proxy", "https_proxy"):
            if proxy:
                os.environ[key] = proxy
            else:
                os.environ.pop(key, None)
        os.environ["no_proxy"] = ",".join(filter(None, ("localhost", "127.0.0.1", bypass)))
        if _server is None:
            os.environ["JMREADER_APP_DIR"] = private_directory
            from config import STATE_FILE, ensure_dirs
            from images import ImagePipeline
            from jm_source import JmSource
            from server import AppContext, create_server
            from state_store import StateStore

            ensure_dirs()
            store = StateStore(STATE_FILE)
            settings = store.get()["settings"]
            source = JmSource(settings["domain"], settings["proxy"], settings["cookie"])
            source.configure(auto_route=settings["autoRoute"], lines=settings["lines"], shunt=settings["shunt"])
            source.image_origin = settings["imageSource"]
            ctx = AppContext(store, source, ImagePipeline(source, prepare_image), time.time(), 0, access_token=secrets.token_hex(32))
            _server = create_server(ctx, "127.0.0.1", 0)
            ctx.port = _server.server_port
            threading.Thread(target=_server.serve_forever, daemon=True, name="reader-service").start()
        return json.dumps({"url": f"http://127.0.0.1:{_server.server_port}/", "token": _server.ctx.access_token})

