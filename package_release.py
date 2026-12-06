"""Build a clean source distribution without user settings, caches or logs."""
import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from config import ROOT, VERSION

FILES = (
    "app.py", "config.py", "account_favorites.py", "entry_probe.py", "book_downloads.py", "images.py", "jm_source.py", "server.py", "state_store.py",
    "requirements.txt", "requirements-webview.txt", "install.bat", "install-shortcut.ps1",
    "启动.bat", "启动（调试）.bat", "README.md", "assets/icon.ico", "assets/icon-512.png",
    "web/index.html", "web/styles.css", "web/app.js", "web/reader.js", "web/icons.js",
    "web/spread.mjs", "web/favicon.svg",
)


def build(destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(destination, "w", ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.write(ROOT / name, f"jmcomic-reader/{name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, nargs="?", default=ROOT / "dist" / f"jmcomic-reader-{VERSION}.zip")
    build(parser.parse_args().output)

