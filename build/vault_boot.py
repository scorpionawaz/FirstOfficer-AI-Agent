import asyncio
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

_M = b'\xdc^\xf8k\xf9\x8eJ\xed \xa5\n\xda\xaeG\nM5wm\xc8sz\x04\n\xac\x83\xb6\xf7+\xdd\x84\xd2'
_O = b'K\xe1/\xec9\xd9ZO\xf4D\x16\xcf#\xe0\x97UV\xc9dHl*O|\x04\xda\xf4b\x85@\x90R'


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
            module.__file__ = f"<vault>/{mod_path}/__init__.py"
            module.__path__ = [f"<vault>/{mod_path}"]
            module.__package__ = module.__name__
        else:
            module.__file__ = f"<vault>/{mod_path}.py"
            module.__package__ = module.__name__.rpartition(".")[0]
        code_obj = marshal.loads(entry["code"])
        exec(code_obj, module.__dict__)

    def get_data(self, path):
        norm = path.replace("\\", "/")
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
