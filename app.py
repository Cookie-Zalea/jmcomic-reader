from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import urlsplit

from config import API_VERSION, APP_NAME, DATA_DIR, INSTALL_ID, LOG_FILE, VERSION, ensure_dirs
from images import ImagePipeline
from jm_source import JmSource
from server import AppContext, create_server
from state_store import StateStore

BASE_PORT = 8756
log = logging.getLogger("jmreader")


def setup_logging(debug: bool) -> None:
    ensure_dirs()
    handlers: list[logging.Handler] = [logging.FileHandler(LOG_FILE, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def local_ping(port: int) -> dict | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/ping", timeout=1.2) as response:
            if response.status == 200:
                return json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    return None


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def choose_port(preferred: int | None = None) -> tuple[int, bool]:
    """Return (port, already_running)."""
    start = preferred or BASE_PORT
    for port in range(start, start + 25):
        ping = local_ping(port)
        if ping is not None:
            if (isinstance(ping, dict) and ping.get("apiVersion") == API_VERSION
                    and ping.get("installId") == INSTALL_ID and ping.get("version") == VERSION):
                return port, True
            continue
        if port_free(port):
            return port, False
    raise RuntimeError("没有可用端口。")


def find_edge() -> str | None:
    candidates = [
        os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
        os.path.expandvars(r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def launch_edge(url: str) -> bool:
    edge = find_edge()
    if not edge:
        return False
    profile = DATA_DIR / "edge-profile"
    profile.mkdir(parents=True, exist_ok=True)
    args = [
        edge,
        f"--app={url}",
        "--window-size=1440,920",
        f"--user-data-dir={profile}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=msEdgeSidebarV2",
    ]
    try:
        process = subprocess.Popen(args)
        process.wait()
        return True
    except Exception as exc:
        log.warning("Edge app mode failed: %s", exc)
        return False


def launch_window(url: str, force_browser: bool = False, debug: bool = False) -> None:
    if not force_browser:
        try:
            import webview  # type: ignore

            window = webview.create_window(
                APP_NAME,
                url,
                width=1440,
                height=900,
                min_size=(940, 640),
                background_color="#ffffff",
            )
            icon_path = Path(__file__).resolve().parent / "assets" / "icon.ico"
            fullscreen_lock = threading.Lock()

            def set_reader_fullscreen(enabled: bool) -> bool:
                with fullscreen_lock:
                    if bool(window.native.is_fullscreen) != enabled:
                        window.toggle_fullscreen()
                    return bool(window.native.is_fullscreen)

            def read_paste_text() -> str:
                from System import Action
                from System.Windows.Forms import Clipboard
                text = ""

                def read_on_ui_thread():
                    nonlocal text
                    current = urlsplit(str(window.native.webview.Source))
                    if (current.scheme, current.netloc) == (urlsplit(url).scheme, urlsplit(url).netloc):
                        text = Clipboard.GetText()

                window.native.Invoke(Action(read_on_ui_thread))
                return text

            window.expose(set_reader_fullscreen, read_paste_text)
            webview.settings["ALLOW_DOWNLOADS"] = True
            webview.start(debug=debug, icon=str(icon_path))
            return
        except Exception as exc:
            log.warning("pywebview unavailable (%s), falling back to Edge app mode.", exc)

    if launch_edge(url):
        return

    log.info("Edge app mode unavailable, opening default browser.")
    webbrowser.open(url)
    try:
        while True:
            time.sleep(2)
    except KeyboardInterrupt:
        return


def main() -> int:
    parser = argparse.ArgumentParser(description=f"{APP_NAME} {VERSION}")
    parser.add_argument("--port", type=int, default=None, help="local port")
    parser.add_argument("--browser", action="store_true", help="use Edge app mode / browser instead of pywebview")
    parser.add_argument("--no-window", action="store_true", help="serve only")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    setup_logging(args.debug)
    ensure_dirs()

    port, running = choose_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    if running:
        log.info("Found an existing instance at %s", url)
        if not args.no_window:
            launch_window(url, force_browser=args.browser, debug=args.debug)
        return 0

    store = StateStore(DATA_DIR / "state.json")
    state = store.get()
    settings = state.get("settings", {})
    source = JmSource(
        settings.get("domain", ""),
        settings.get("proxy", ""),
        settings.get("cookie", ""),
    )
    images = ImagePipeline(source)
    source.configure(auto_route=settings.get("autoRoute", True), lines=settings.get("lines", []), shunt=settings.get("shunt", ""))
    source.image_origin = settings.get("imageSource", "")

    ctx = AppContext(store=store, source=source, images=images, started_at=time.time(), port=port)
    try:
        server = create_server(ctx, "127.0.0.1", port)
    except OSError as exc:
        log.error("Cannot bind %s: %s", port, exc)
        return 1

    thread = threading.Thread(target=server.serve_forever, name="jm-server", daemon=True)
    thread.start()
    log.info("%s %s listening on %s", APP_NAME, VERSION, url)
    log.info("active domain: %s", source.active_domain)

    if args.no_window:
        print(url, flush=True)
        try:
            while True:
                time.sleep(2)
        except KeyboardInterrupt:
            pass
    else:
        try:
            launch_window(url, force_browser=args.browser, debug=args.debug)
        finally:
            log.info("shutting down")
            server.shutdown()
            server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
