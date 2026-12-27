"""Chụp một vùng màn hình."""
from __future__ import annotations

from typing import Tuple

import mss
from PIL import Image


def capture_region(region: Tuple[int, int, int, int]) -> Image.Image:
    x, y, w, h = region
    monitor = {"left": int(x), "top": int(y), "width": int(w), "height": int(h)}
    with mss.mss() as sct:
        raw = sct.grab(monitor)
        return Image.frombytes("RGB", raw.size, raw.rgb)
