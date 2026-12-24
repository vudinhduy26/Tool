"""Chuẩn hóa ảnh tooltip theo DPI màn hình đang chứa game.

Game (xajh.exe) không hỗ trợ DPI cao: Windows phóng to cả cửa sổ theo tỷ lệ Scale của màn hình đang chứa nó.
Ví dụ màn chính 150% thì client 1054×600 hiện thành 1581×900 px, sang màn 100% chỉ còn 1054×600 px nên chữ
tooltip nhỏ đi 1,5 lần. Tool đo và chỉnh ngưỡng trên màn chính, vì vậy ảnh tooltip được đưa về đúng cỡ như khi
game nằm trên màn chính (hệ số = DPI màn chính / DPI màn chứa game). Trên màn chính hệ số luôn là 1.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

from PIL import Image


Rect = tuple[int, int, int, int]
AWARENESS_LABELS = {0: "không hỗ trợ DPI", 1: "DPI hệ thống", 2: "DPI theo màn hình"}
MIN_SCALE, MAX_SCALE = 0.5, 3.0


def compute_tooltip_scale(primary_dpi: int, monitor_dpi: int, awareness: int) -> float:
    """Hệ số đưa ảnh về cỡ của màn chính. Game tự vẽ theo DPI từng màn thì không cần đổi."""
    if awareness == 2 or primary_dpi <= 0 or monitor_dpi <= 0:
        return 1.0
    scale = primary_dpi / monitor_dpi
    if abs(scale - 1.0) < 0.02:
        return 1.0
    return min(MAX_SCALE, max(MIN_SCALE, scale))


def scale_image(image: Image.Image, scale: float) -> Image.Image:
    if scale == 1.0:
        return image
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Image.Resampling.BICUBIC if scale > 1 else Image.Resampling.LANCZOS)


def scale_rect(rect: Rect, scale: float) -> Rect:
    """Đổi vùng giữa hai hệ pixel, giữ khít hai cạnh như khi đổi cả ảnh."""
    if scale == 1.0:
        return rect
    x, y, w, h = rect
    left, top = round(x * scale), round(y * scale)
    return left, top, round((x + w) * scale) - left, round((y + h) * scale) - top


def scale_length(value: float, scale: float) -> int:
    """Độ dài pixel đo trên màn chính đổi sang pixel thật trên màn đang chứa game."""
    return int(round(value / scale))


@dataclass(frozen=True)
class GameDpi:
    monitor: Rect
    monitor_dpi: int
    primary_dpi: int
    window_dpi: int
    awareness: int

    @property
    def tooltip_scale(self) -> float:
        return compute_tooltip_scale(self.primary_dpi, self.monitor_dpi, self.awareness)

    def describe(self, client: Rect | None = None) -> str:
        x, y, w, h = self.monitor
        text = (f"[DPI] màn chứa game={w}x{h}@({x},{y}) DPI={self.monitor_dpi} ({percent(self.monitor_dpi)}) | "
                f"màn chính DPI={self.primary_dpi} ({percent(self.primary_dpi)}) | game "
                f"{AWARENESS_LABELS.get(self.awareness, self.awareness)}, DPI cửa sổ={self.window_dpi}")
        if client is not None:
            cx, cy, cw, ch = client
            ratio = self.monitor_dpi / self.window_dpi if self.awareness != 2 and self.window_dpi else 1.0
            text += (f" | client={cw}x{ch}@({cx},{cy}) px"
                     f" ≈ {round(cw / ratio)}x{round(ch / ratio)} theo game")
        return f"{text} | hệ số chuẩn hóa tooltip=×{self.tooltip_scale:.2f}"


def percent(dpi: int) -> str:
    return f"{round(dpi * 100 / 96)}%"


def _monitor_dpi(shcore, monitor) -> int:
    x, y = wintypes.UINT(), wintypes.UINT()
    if shcore.GetDpiForMonitor(monitor, 0, ctypes.byref(x), ctypes.byref(y)) != 0:  # MDT_EFFECTIVE_DPI
        raise OSError("GetDpiForMonitor thất bại")
    return int(x.value)


def measure_game_dpi(hwnd: int) -> GameDpi | None:
    """Đo DPI màn chứa game, màn chính và kiểu DPI của game. Gọi trên luồng đã bật DPI theo màn hình."""
    if not isinstance(hwnd, int) or not hwnd:
        return None
    try:
        user32 = ctypes.WinDLL("user32")
        shcore = ctypes.WinDLL("shcore")
        user32.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        user32.MonitorFromWindow.restype = wintypes.HMONITOR
        user32.MonitorFromPoint.argtypes = (wintypes.POINT, wintypes.DWORD)
        user32.MonitorFromPoint.restype = wintypes.HMONITOR
        user32.GetDpiForWindow.argtypes = (wintypes.HWND,)
        user32.GetDpiForWindow.restype = wintypes.UINT
        user32.GetWindowDpiAwarenessContext.argtypes = (wintypes.HWND,)
        user32.GetWindowDpiAwarenessContext.restype = ctypes.c_void_p
        user32.GetAwarenessFromDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
        user32.GetAwarenessFromDpiAwarenessContext.restype = ctypes.c_int
        shcore.GetDpiForMonitor.argtypes = (wintypes.HMONITOR, ctypes.c_int,
                                            ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT))
        shcore.GetDpiForMonitor.restype = ctypes.c_long

        monitor = user32.MonitorFromWindow(hwnd, 2)  # MONITOR_DEFAULTTONEAREST
        primary = user32.MonitorFromPoint(wintypes.POINT(0, 0), 1)  # MONITOR_DEFAULTTOPRIMARY
        if not monitor or not primary:
            return None
        info = _MONITORINFO(cbSize=ctypes.sizeof(_MONITORINFO))
        user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO))
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        rc = info.rcMonitor
        awareness = user32.GetAwarenessFromDpiAwarenessContext(user32.GetWindowDpiAwarenessContext(hwnd))
        return GameDpi((rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top), _monitor_dpi(shcore, monitor),
                       _monitor_dpi(shcore, primary), int(user32.GetDpiForWindow(hwnd)), int(awareness))
    except (AttributeError, OSError, ctypes.ArgumentError):
        return None


def logical_size(hwnd: int | None, size) -> tuple[int, int]:
    """Cỡ khung theo cách game thấy: chuyển game sang màn có DPI khác thì cỡ này không đổi."""
    dpi = measure_game_dpi(hwnd) if hwnd else None
    ratio = dpi.monitor_dpi / dpi.window_dpi if dpi is not None and dpi.awareness != 2 and dpi.window_dpi else 1.0
    return round(size[0] / ratio), round(size[1] / ratio)


# Cỡ giao diện khi đo mọi ngưỡng pixel: khung 1067x600 theo game (tỷ lệ 600/768), màn 150%.
REFERENCE_UNIT = 600 / 768 * 1.5


def interface_scale(unit: float) -> float:
    """Hệ số chuẩn hóa ảnh theo cỡ giao diện thật (`unit`: px cho một đơn vị giao diện, hỏi từ game).

    Chữ và ô của game co theo cỡ cửa sổ, nên chỉ nhìn DPI thì máy có màn hình khác vẫn sai cỡ.
    """
    scale = REFERENCE_UNIT / unit
    return 1.0 if abs(scale - 1.0) < 0.02 else min(MAX_SCALE, max(MIN_SCALE, scale))


def tooltip_scale(hwnd: int | None) -> float:
    dpi = measure_game_dpi(hwnd) if hwnd else None
    return dpi.tooltip_scale if dpi is not None else 1.0


def describe_game_dpi(hwnd: int | None, client: Rect | None = None) -> str:
    dpi = measure_game_dpi(hwnd) if hwnd else None
    return dpi.describe(client) if dpi is not None else f"[DPI] Không đo được DPI của HWND={hwnd}; giữ hệ số ×1.00."


def describe_tooltip_image(raw_size: tuple[int, int], scale: float) -> str:
    w, h = raw_size
    if scale == 1.0:
        return f"ảnh tooltip {w}x{h} px (×1.00, giữ nguyên)"
    return f"ảnh tooltip {w}x{h} px → chuẩn hóa {round(w * scale)}x{round(h * scale)} px (×{scale:.2f})"


class _MONITORINFO(ctypes.Structure):
    _fields_ = (("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD))
