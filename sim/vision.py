import ctypes
import io
import sys
from typing import Optional

import mss
from PIL import Image


def _find_msfs_rect() -> Optional[dict]:
    """Finds the MSFS 2024 window bounding box on Windows, or None for full primary monitor."""
    if sys.platform != "win32":
        return None

    user32 = ctypes.windll.user32
    found_rect: Optional[dict] = None

    class RECT(ctypes.Structure):
        _fields_ = [
            ("left", ctypes.c_long),
            ("top", ctypes.c_long),
            ("right", ctypes.c_long),
            ("bottom", ctypes.c_long),
        ]

    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def callback(hwnd, _lparam):
        nonlocal found_rect
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value.lower()
        if ("flight simulator" in title or "msfs" in title) and "first officer" not in title:
            rect = RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w > 640 and h > 480:
                    found_rect = {
                        "left": rect.left,
                        "top": rect.top,
                        "width": w,
                        "height": h,
                    }
                    return False
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    return found_rect


def capture_msfs_frame(focus: str = "full", max_width: int = 1280) -> bytes:
    """
    Captures an on-demand JPEG frame of the MSFS 2024 window (or primary display).
    focus: 'full' | 'windshield' (top 68%) | 'panel' (bottom 55%)
    """
    mode = (focus or "full").strip().lower()
    with mss.mss() as sct:
        region = _find_msfs_rect() or dict(sct.monitors[1])

        if mode == "windshield":
            region["height"] = max(200, int(region["height"] * 0.68))
        elif mode == "panel":
            cut_top = int(region["height"] * 0.45)
            region["top"] += cut_top
            region["height"] = max(200, region["height"] - cut_top)

        raw = sct.grab(region)
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")

    if img.width > max_width:
        ratio = max_width / img.width
        img = img.resize(
            (max_width, max(1, int(img.height * ratio))),
            Image.Resampling.BILINEAR,
        )

    out = io.BytesIO()
    img.save(out, format="JPEG", quality=78, optimize=True)
    return out.getvalue()
