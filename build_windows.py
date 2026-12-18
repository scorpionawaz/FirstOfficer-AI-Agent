import marshal
import os
import shutil
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

import certifi
import SimConnect
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parent
DIST_DIR = ROOT / "dist"
BUILD_DIR = ROOT / "build"
ISCC_PATH = Path(r"C:\Users\Admin\AppData\Local\Programs\Inno Setup 6\ISCC.exe")

PROTECTED_PACKAGES = ("voice_agent", "sim", "ui")
PROTECTED_ROOT_MODULES = ("main",)


def run_step(cmd: list[str], label: str) -> None:
    print(f"\n=== {label} ===")
    print(" ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        raise RuntimeError(f"{label} failed with exit code {res.returncode}")


def build_encrypted_vault() -> tuple[Path, Path]:
    """
    Compiles all proprietary agentic Python files (strip docstrings via optimize=2)
    and HTML UI assets into an AES-256-GCM encrypted vault loaded strictly in RAM.
    """
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    modules: dict[str, dict] = {}
    assets: dict[str, bytes] = {}

    for pkg in PROTECTED_PACKAGES:
        pkg_dir = ROOT / pkg
        for py_file in sorted(pkg_dir.rglob("*.py")):
            rel = py_file.relative_to(ROOT)
            parts = list(rel.with_suffix("").parts)
            is_pkg = parts[-1] == "__init__"
            if is_pkg:
                parts = parts[:-1]
            mod_name = ".".join(parts)
            src = py_file.read_text(encoding="utf-8")
            code = compile(src, f"<fo>/{rel.as_posix()}", "exec", optimize=2)
            modules[mod_name] = {
                "code": marshal.dumps(code),
                "is_pkg": is_pkg,
            }

    for mod_name in PROTECTED_ROOT_MODULES:
        py_file = ROOT / f"{mod_name}.py"
        src = py_file.read_text(encoding="utf-8")
        code = compile(src, f"<fo>/{mod_name}.py", "exec", optimize=2)
        modules[mod_name] = {
            "code": marshal.dumps(code),
            "is_pkg": False,
        }

    html_file = ROOT / "ui" / "web" / "index.html"
    assets["ui/web/index.html"] = html_file.read_bytes()

    raw_blob = zlib.compress(marshal.dumps((modules, assets)), level=9)
    aes_key = os.urandom(32)
    xor_mask = os.urandom(32)
    obf_key = bytes(a ^ b for a, b in zip(aes_key, xor_mask))
    nonce = os.urandom(12)
    ciphertext = AESGCM(aes_key).encrypt(nonce, raw_blob, b"FirstOfficerVaultV1")

    vault_path = BUILD_DIR / "agent_vault.bin"
    vault_path.write_bytes(nonce + ciphertext)

    boot_path = BUILD_DIR / "vault_boot.py"
    boot_code = f'''import asyncio
import ctypes
import importlib.abc
import importlib.util
import io
import json
import marshal
import math
import os
import pkgutil
import sys
import threading
import time
import zlib
from pathlib import Path

# Explicit third-party imports so PyInstaller traces every dependency cleanly
import certifi
import httpx
import mss
import pydantic
import sounddevice
import webview
import websockets
from dotenv import load_dotenv
from google import genai
from google.genai import live, types
from PIL import Image
import SimConnect
from SimConnect import AircraftEvents, AircraftRequests
from SimConnect.EventList import Event
from SimConnect.RequestList import Request
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_M = {xor_mask!r}
_O = {obf_key!r}


class _VaultLoader(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, modules_map, assets_map):
        self._modules = modules_map
        self._assets = assets_map

    def find_spec(self, fullname, path=None, target=None):
        entry = self._modules.get(fullname)
        if entry is None:
            return None
        return importlib.util.spec_from_loader(
            fullname, self, is_package=entry["is_pkg"]
        )

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        entry = self._modules[module.__name__]
        mod_path = module.__name__.replace(".", "/")
        if entry["is_pkg"]:
            module.__file__ = f"<vault>/{{mod_path}}/__init__.py"
            module.__path__ = [f"<vault>/{{mod_path}}"]
            module.__package__ = module.__name__
        else:
            module.__file__ = f"<vault>/{{mod_path}}.py"
            module.__package__ = module.__name__.rpartition(".")[0]
        code_obj = marshal.loads(entry["code"])
        exec(code_obj, module.__dict__)

    def get_data(self, path):
        norm = path.replace("\\\\", "/")
        for key, data in self._assets.items():
            if norm.endswith(key) or norm.endswith(key.split("/", 1)[-1]):
                return data
        raise FileNotFoundError(path)


def _boot():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    vault_file = base / "agent_vault.bin"
    raw = vault_file.read_bytes()
    nonce, ct = raw[:12], raw[12:]
    key = bytes(a ^ b for a, b in zip(_O, _M))
    plain = zlib.decompress(AESGCM(key).decrypt(nonce, ct, b"FirstOfficerVaultV1"))
    modules_map, assets_map = marshal.loads(plain)
    sys.meta_path.insert(0, _VaultLoader(modules_map, assets_map))
    import main
    main.main()


if __name__ == "__main__":
    _boot()
'''
    boot_path.write_text(boot_code, encoding="utf-8")
    print(f"Encrypted vault built: {vault_path} ({vault_path.stat().st_size / 1024:.1f} KB)")
    return vault_path, boot_path


def build_app_binary(vault_path: Path, boot_path: Path) -> Path:
    app_dist = DIST_DIR / "FirstOfficer"
    app_build = BUILD_DIR / "FirstOfficer"
    if app_dist.exists():
        shutil.rmtree(app_dist)
    if app_build.exists():
        shutil.rmtree(app_build)

    simconnect_dll = Path(SimConnect.__file__).resolve().parent / "SimConnect.dll"
    certifi_pem = Path(certifi.where()).resolve()
    icon_ico = ROOT / "assets" / "first_officer.ico"
    if not simconnect_dll.exists():
        raise FileNotFoundError(f"SimConnect.dll not found at {simconnect_dll}")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--name", "FirstOfficer",
        *(["--icon", str(icon_ico)] if icon_ico.exists() else []),
        "--add-data", f"{vault_path};.",
        *(["--add-data", f"{icon_ico};assets"] if icon_ico.exists() else []),
        "--add-binary", f"{simconnect_dll};SimConnect",
        "--add-data", f"{certifi_pem};certifi",
        "--collect-data", "_sounddevice_data",
        "--collect-binaries", "_sounddevice_data",
        "--collect-all", "webview",
        "--collect-all", "pythonnet",
        "--collect-all", "clr_loader",
        "--collect-submodules", "SimConnect",
        "--exclude-module", "voice_agent",
        "--exclude-module", "sim",
        "--exclude-module", "ui",
        "--exclude-module", "main",
        "--exclude-module", "tkinter",
        "--exclude-module", "customtkinter",
        "--exclude-module", "numpy",
        "--exclude-module", "google.genai.tests",
        "--exclude-module", "IPython",
        "--exclude-module", "traitlets",
        "--exclude-module", "jedi",
        "--exclude-module", "parso",
        "--exclude-module", "zmq",
        "--exclude-module", "pygments",
        "--exclude-module", "rich",
        "--exclude-module", "matplotlib",
        "--exclude-module", "scipy",
        "--exclude-module", "pandas",
        "--exclude-module", "pytest",
        str(boot_path),
    ]
    run_step(cmd, "Building Encrypted Fast FirstOfficer.exe (--onedir)")

    exe_path = app_dist / "FirstOfficer.exe"
    if not exe_path.exists():
        raise FileNotFoundError(f"Expected binary missing: {exe_path}")
    if icon_ico.exists():
        dest_ico = app_dist / "_internal" / "assets" / "first_officer.ico"
        dest_ico.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon_ico, dest_ico)

    # Sanity-check critical bundled files so an incomplete collect can never slip through
    internal_dir = app_dist / "_internal"
    py_dll = f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    for required in (
        internal_dir / "base_library.zip",
        internal_dir / py_dll,
        internal_dir / "agent_vault.bin",
        internal_dir / "SimConnect" / "SimConnect.dll",
        internal_dir / "certifi" / "cacert.pem",
        internal_dir / "assets" / "first_officer.ico",
    ):
        if not required.exists():
            raise FileNotFoundError(f"Incomplete bundle, missing: {required}")
    for sub in internal_dir.iterdir():
        if sub.is_dir() and not any(sub.rglob("*")):
            raise RuntimeError(f"Empty directory in bundle: {sub}")

    return app_dist


def package_cloud_zip(app_dist: Path) -> Path:
    cloud_zip = DIST_DIR / "FirstOfficer-win64.zip"
    if cloud_zip.exists():
        cloud_zip.unlink()

    print(f"\n=== Packaging Cloud Release Zip ({cloud_zip}) ===")
    with zipfile.ZipFile(cloud_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file_path in app_dist.rglob("*"):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(app_dist))
    print(f"Cloud archive size: {cloud_zip.stat().st_size / (1024 * 1024):.1f} MB")
    return cloud_zip


def compile_inno_installers() -> None:
    if not ISCC_PATH.exists():
        raise FileNotFoundError(f"Inno Setup compiler not found at {ISCC_PATH}")

    offline_iss = ROOT / "installer" / "FirstOfficer_Offline.iss"
    cloud_iss = ROOT / "installer" / "FirstOfficer_Cloud.iss"

    run_step([str(ISCC_PATH), str(offline_iss)], "Compiling Standard Offline Installer (FirstOfficer_Setup.exe)")
    run_step([str(ISCC_PATH), str(cloud_iss)], "Compiling Cloud Web Installer (FirstOfficer_WebSetup.exe)")


def main() -> None:
    if "--inno-only" in sys.argv:
        compile_inno_installers()
        return
    vault_path, boot_path = build_encrypted_vault()
    app_dist = build_app_binary(vault_path, boot_path)
    package_cloud_zip(app_dist)
    compile_inno_installers()
    print("\n=== ALL BUILDS COMPLETE ===")
    for name in ("FirstOfficer_Setup.exe", "FirstOfficer_WebSetup.exe", "FirstOfficer-win64.zip"):
        p = DIST_DIR / name
        if p.exists():
            print(f"  {p} ({p.stat().st_size / (1024 * 1024):.1f} MB)")


if __name__ == "__main__":
    main()
