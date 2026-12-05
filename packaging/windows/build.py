"""Build setup.exe with a private CPython runtime and the reader's dependencies."""
import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from config import VERSION
from package_release import FILES

RUNTIME_SHA256 = "009d6bf7e3b2ddca3d784fa09f90fe54336d5b60f0e0f305c37f400bf83cfd3b"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True, help="Official python-3.11.9-embed-amd64.zip")
    parser.add_argument("--iscc", required=True, help="Inno Setup 6 compiler")
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 11) or sys.maxsize <= 2**32:
        raise SystemExit("Build with 64-bit Python 3.11 on Windows.")
    if hashlib.sha256(args.runtime.read_bytes()).hexdigest() != RUNTIME_SHA256:
        raise SystemExit("Embedded Python archive checksum mismatch.")
    import tempfile
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="jmreader-installer-") as tmp:
        payload = Path(tmp)
        runtime = payload / "runtime"
        with ZipFile(args.runtime) as archive:
            archive.extractall(runtime)
        (runtime / "python311._pth").write_text("python311.zip\n.\n..\nLib/site-packages\nimport site\n", encoding="ascii")
        for name in FILES:
            if name.endswith((".bat", ".ps1")):
                continue
            dest = payload / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, dest)
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-compile", "--disable-pip-version-check",
                        "--target", str(runtime / "Lib/site-packages"), "-r", str(ROOT / "requirements.txt"),
                        "-r", str(ROOT / "requirements-webview.txt")], check=True)
        subprocess.run([runtime / "python.exe", "-B", "-c",
                        "import app, webview, clr; from PIL import Image; import lxml.etree, requests"], cwd=payload, check=True)
        subprocess.run([args.iscc, "/DReaderVersion=" + VERSION, "/DPayloadDir=" + str(payload),
                        "/O" + str(args.output.resolve()), str(Path(__file__).with_name("reader.iss"))], check=True)


if __name__ == "__main__":
    main()

