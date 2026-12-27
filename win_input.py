from __future__ import annotations

import ctypes
import json
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path
from typing import Callable, List, Optional, Tuple

import win32api
import win32con
import win32gui
import win32process
from PIL import Image

from config import APP_DIR


def enable_dpi_awareness() -> None:
    """Set the process default before Tk, even when Windows returns FALSE."""
    user32 = ctypes.windll.user32
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except AttributeError:
        pass
    try:
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            return
    except (AttributeError, OSError):
        pass
    # An executable manifest or another library can already own the process default.
    enable_thread_dpi_awareness()


def enable_thread_dpi_awareness() -> None:
    """Keep screen APIs in physical pixels on a UI or capture/input thread."""
    user32 = ctypes.windll.user32
    try:
        set_context = user32.SetThreadDpiAwarenessContext
        set_context.argtypes = (ctypes.c_void_p,)
        set_context.restype = ctypes.c_void_p
        if set_context(ctypes.c_void_p(-4)) or set_context(ctypes.c_void_p(-3)):
            return
    except AttributeError:
        pass
    awareness = ctypes.c_int()
    if ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(awareness)) == 0 and awareness.value == 2:
        return
    raise RuntimeError("Không bật được chế độ DPI theo từng màn hình của Windows.")


def get_physical_cursor_pos() -> Tuple[int, int]:
    point = wintypes.POINT()
    if not ctypes.windll.user32.GetPhysicalCursorPos(ctypes.byref(point)):
        raise ctypes.WinError()
    return point.x, point.y


def set_physical_cursor_pos(x: int, y: int) -> bool:
    return bool(ctypes.windll.user32.SetPhysicalCursorPos(int(x), int(y)))


def get_monitor_rects() -> list[Tuple[int, int, int, int]]:
    """Physical monitor rectangles in desktop coordinates (left, top, width, height)."""
    return [(l, t, r - l, b - t) for _, _, (l, t, r, b) in win32api.EnumDisplayMonitors()]


def get_monitor_scale(hwnd: int) -> int | None:
    monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
    percent = ctypes.c_int()
    try:
        get_scale = ctypes.windll.shcore.GetScaleFactorForMonitor
        get_scale.argtypes = (wintypes.HMONITOR, ctypes.POINTER(ctypes.c_int))
        return percent.value if get_scale(int(monitor), ctypes.byref(percent)) == 0 and percent.value else None
    except (AttributeError, OSError):
        return None


def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def relaunch_as_admin() -> bool:
    """Khởi chạy lại script hiện tại với quyền Administrator."""
    try:
        params = " ".join(f'"{arg}"' for arg in sys.argv)
        ret = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", sys.executable, params, None, 1
        )
        return ret > 32
    except Exception:
        return False


def get_virtual_screen_rect() -> Tuple[int, int, int, int]:
    """Trả về (left, top, width, height) của toàn bộ màn hình (hỗ trợ đa màn hình)."""
    user32 = ctypes.windll.user32
    left = user32.GetSystemMetrics(76)    # SM_XVIRTUALSCREEN
    top = user32.GetSystemMetrics(77)     # SM_YVIRTUALSCREEN
    width = user32.GetSystemMetrics(78)   # SM_CXVIRTUALSCREEN
    height = user32.GetSystemMetrics(79)  # SM_CYVIRTUALSCREEN
    return left, top, width, height


# ---------------- Window helpers ----------------

GA_ROOT = 2
PW_RENDERFULLCONTENT = 0x00000002


class WINDOWINFO(ctypes.Structure):
    _fields_ = (
        ("cbSize", wintypes.DWORD), ("rcWindow", wintypes.RECT), ("rcClient", wintypes.RECT),
        ("dwStyle", wintypes.DWORD), ("dwExStyle", wintypes.DWORD), ("dwWindowStatus", wintypes.DWORD),
        ("cxWindowBorders", wintypes.UINT), ("cyWindowBorders", wintypes.UINT),
        ("atomWindowType", wintypes.ATOM), ("wCreatorVersion", wintypes.WORD),
    )


def get_window_info(hwnd: int) -> WINDOWINFO:
    info = WINDOWINFO(cbSize=ctypes.sizeof(WINDOWINFO))
    get_info = ctypes.windll.user32.GetWindowInfo
    get_info.argtypes = (wintypes.HWND, ctypes.POINTER(WINDOWINFO))
    if not get_info(hwnd, ctypes.byref(info)):
        raise ctypes.WinError()
    return info


def get_physical_client_rect(hwnd: int) -> Tuple[int, int, int, int] | None:
    if not is_valid_window(hwnd) or win32gui.IsIconic(hwnd):
        return None
    try:
        client = get_window_info(hwnd).rcClient
    except OSError:
        return None
    width, height = client.right - client.left, client.bottom - client.top
    return (client.left, client.top, width, height) if width > 0 and height > 0 else None


def get_window_at_point(x: int, y: int) -> Tuple[Optional[int], str]:
    """Lấy cửa sổ gốc (top-level HWND) nằm dưới tọa độ màn hình (x, y)."""
    try:
        hwnd = win32gui.WindowFromPoint((int(x), int(y)))
        if not hwnd:
            return None, ""
        root = ctypes.windll.user32.GetAncestor(hwnd, GA_ROOT)
        target = int(root) if root else int(hwnd)
        title = win32gui.GetWindowText(target) or ""
        return target, title
    except Exception:
        return None, ""


def list_visible_windows() -> List[Tuple[int, str]]:
    """Liệt kê các cửa sổ đang hiển thị có tiêu đề."""
    results: List[Tuple[int, str]] = []

    def enum_cb(hwnd: int, _extra: object) -> bool:
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd).strip()
            if title and "Auto Tẩy Luyện" not in title:
                results.append((hwnd, title))
        return True

    try:
        win32gui.EnumWindows(enum_cb, None)
    except Exception:
        pass
    return results


def find_window_by_title(title: str) -> Optional[int]:
    if not title:
        return None
    title_low = title.strip().lower()
    exact: Optional[int] = None
    partial: Optional[int] = None
    for hwnd, win_title in list_visible_windows():
        wt = win_title.lower()
        if wt == title_low:
            exact = hwnd
            break
        if title_low in wt and partial is None:
            partial = hwnd
    return exact or partial


def is_valid_window(hwnd: Optional[int]) -> bool:
    return bool(hwnd) and bool(win32gui.IsWindow(int(hwnd)))


NON_GAME_PROCESSES = {
    "explorer.exe",
    "chrome.exe",
    "msedge.exe",
    "coccoc.exe",
    "browser.exe",
    "firefox.exe",
    "opera.exe",
    "brave.exe",
    "code.exe",
    "antigravity.exe",
    "cursor.exe",
    "notepad.exe",
    "notepad++.exe",
    "python.exe",
    "pythonw.exe",
    "cmd.exe",
    "powershell.exe",
    "pwsh.exe",
    "windowsterminal.exe",
    "telegram.exe",
    "zalo.exe",
    "ms-teams.exe",
    "teams.exe",
    "discord.exe",
    "applicationframehost.exe",
}


def get_window_process_name(hwnd: Optional[int]) -> str:
    """Lấy tên file .exe (chữ thường, VD: 'xajh.exe') của cửa sổ hwnd."""
    if not is_valid_window(hwnd):
        return ""
    try:
        _tid, pid = win32process.GetWindowThreadProcessId(int(hwnd))
        if not pid:
            return ""
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        hproc = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not hproc:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(520)
            size = wintypes.DWORD(len(buf))
            ok = ctypes.windll.kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size))
            if ok and buf.value:
                return Path(buf.value).name.lower()
        finally:
            ctypes.windll.kernel32.CloseHandle(hproc)
    except Exception:
        pass
    return ""


def bring_window_to_front(hwnd: Optional[int]) -> bool:
    """Đưa đúng cửa sổ game lên trên cùng bằng SetWindowPos + SetForegroundWindow."""
    if not is_valid_window(hwnd):
        return False
    try:
        h = int(hwnd)
        if win32gui.IsIconic(h):
            win32gui.ShowWindow(h, win32con.SW_RESTORE)
        flags = win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_SHOWWINDOW
        win32gui.SetWindowPos(h, win32con.HWND_TOPMOST, 0, 0, 0, 0, flags)
        win32gui.SetWindowPos(h, win32con.HWND_NOTOPMOST, 0, 0, 0, 0, flags)
        win32gui.SetForegroundWindow(h)
        return True
    except Exception:
        return False


WINDOW_LAYOUT_PATH = APP_DIR / "window_layout.json"
DEFAULT_REF_CLIENT_RECT = (240, 131, 1440, 900)


# Game mặc định cho các chỗ chưa nhận game riêng (app đặt khi khởi động). Đã chọn PID mà không thấy game
# thì trả None, không rơi sang game khác.
_default_game_target = None


def set_default_game_target(target) -> None:
    global _default_game_target
    _default_game_target = target


def find_tngh_game_hwnd() -> Optional[int]:
    """Cửa sổ game đang chọn (PID ở thanh trên cùng), hoặc tự dò như cũ khi chưa chọn."""
    target = _default_game_target
    if target is not None and target.selected:
        return target.resolve_hwnd()
    return auto_detect_tngh_game_hwnd()


def auto_detect_tngh_game_hwnd() -> Optional[int]:
    """
    Tìm chính xác cửa sổ client game Tiếu Ngạo Giang Hồ (xajh.exe).
    Tuyệt đối KHÔNG nhận nhầm File Explorer, Chrome, Antigravity, Zalo, Teams... dù tiêu đề có chữ TNGH.
    """
    visible = list_visible_windows()
    # Ưu tiên 1 (chính xác 100%): đúng tiến trình client game xajh.exe
    for hwnd, _title in visible:
        proc = get_window_process_name(hwnd)
        if proc == "xajh.exe":
            return hwnd

    # Ưu tiên 2 (dự phòng nếu server đổi tên file exe): khớp tiêu đề đặc trưng & loại trừ app thường
    for hwnd, title in visible:
        proc = get_window_process_name(hwnd)
        if proc in NON_GAME_PROCESSES:
            continue
        low = title.lower()
        if any(k in low for k in ("loulx game", "kiếm ảnh tình xưa", "swordsman online")):
            return hwnd
    return None


def is_tngh_game_window(hwnd: Optional[int]) -> bool:
    if not is_valid_window(hwnd):
        return False
    process = get_window_process_name(hwnd)
    if process == "xajh.exe":
        return True
    if not process or process in NON_GAME_PROCESSES:
        return False
    try:
        title = win32gui.GetWindowText(hwnd).lower()
    except Exception:
        return False
    return any(name in title for name in ("loulx game", "kiếm ảnh tình xưa", "swordsman online"))


def is_foreground_region_unobstructed(hwnd: int, region: Tuple[int, int, int, int]) -> bool:
    """Conservatively reject any visible window above the game intersecting the capture."""
    return not foreground_region_problem(hwnd, region)


def foreground_region_problem(hwnd: int, region: Tuple[int, int, int, int]) -> str:
    try:
        if not is_tngh_game_window(hwnd):
            return f"không còn xác minh được cửa sổ game HWND={hwnd}"
        if win32gui.IsIconic(hwnd):
            return f"cửa sổ game HWND={hwnd} đang thu nhỏ"
        foreground = win32gui.GetForegroundWindow()
        if foreground != hwnd:
            return f"game HWND={hwnd} mất tiền cảnh (HWND={foreground})"
        x, y, w, h = region
        sx, sy, sw, sh = get_virtual_screen_rect()
        if not (sx <= x < x + w <= sx + sw and sy <= y < y + h <= sy + sh):
            return f"vùng {region} nằm ngoài màn hình"
        above = win32gui.GetWindow(hwnd, win32con.GW_HWNDPREV)
        while above:
            if win32gui.IsWindowVisible(above) and not win32gui.IsIconic(above):
                left, top, right, bottom = win32gui.GetWindowRect(above)
                if max(x, left) < min(x + w, right) and max(y, top) < min(y + h, bottom):
                    return f"vùng {region} bị cửa sổ HWND={above} che"
            above = win32gui.GetWindow(above, win32con.GW_HWNDPREV)

        points = ((x, y), (x + w - 1, y), (x, y + h - 1),
                  (x + w - 1, y + h - 1), (x + w // 2, y + h // 2))
        for point in points:
            owner, _title = get_window_at_point(*point)
            if owner != hwnd:
                return f"điểm {point} trong vùng {region} thuộc HWND={owner}"
        return ""
    except Exception as exc:
        return f"không xác minh được vùng {region} ({type(exc).__name__}: {exc})"


def get_window_rect(hwnd: Optional[int]) -> Optional[Tuple[int, int, int, int]]:
    """Trả về (x, y, width, height) của cửa sổ."""
    if not is_valid_window(hwnd):
        return None
    try:
        left, top, right, bottom = win32gui.GetWindowRect(int(hwnd))
        w = right - left
        h = bottom - top
        if w <= 0 or h <= 0:
            return None
        return int(left), int(top), int(w), int(h)
    except Exception:
        return None


def get_client_screen_rect(hwnd: Optional[int] = None) -> Optional[Tuple[int, int, int, int]]:
    """
    Trả về vùng hiển thị game thuần (Client Area: client_x, client_y, client_w, client_h)
    theo tọa độ màn hình — KHÔNG bao gồm thanh tiêu đề hay viền cửa sổ Windows (chống lệch DPI/Scale).
    """
    target_hwnd = hwnd if is_valid_window(hwnd) else find_tngh_game_hwnd()
    if not is_valid_window(target_hwnd) or win32gui.IsIconic(int(target_hwnd)):
        return None
    try:
        h = int(target_hwnd)
        _l, _t, cw, ch = win32gui.GetClientRect(h)
        if cw <= 100 or ch <= 100:
            return None
        cx, cy = win32gui.ClientToScreen(h, (0, 0))
        return int(cx), int(cy), int(cw), int(ch)
    except Exception:
        return None


def _load_layout_json() -> dict:
    if not WINDOW_LAYOUT_PATH.exists():
        return {}
    try:
        raw = json.loads(WINDOW_LAYOUT_PATH.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def load_ref_client_rect() -> Tuple[int, int, int, int]:
    raw = _load_layout_json()
    r = raw.get("ref_client_rect")
    if isinstance(r, list) and len(r) == 4:
        try:
            x, y, w, h = map(int, r)
            if w > 100 and h > 100:
                return x, y, w, h
        except (TypeError, ValueError, OverflowError):
            pass
    return DEFAULT_REF_CLIENT_RECT


def save_game_window_rect(rect: Tuple[int, int, int, int]) -> None:
    """Lưu vị trí & kích thước chuẩn (x, y, w, h) của cửa sổ game (giữ nguyên ref_client_rect)."""
    data = _load_layout_json()
    data["game_window_rect"] = [int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])]
    if "ref_client_rect" not in data:
        data["ref_client_rect"] = list(DEFAULT_REF_CLIENT_RECT)
    WINDOW_LAYOUT_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_game_window_rect() -> Optional[Tuple[int, int, int, int]]:
    raw = _load_layout_json()
    r = raw.get("game_window_rect")
    if isinstance(r, list) and len(r) == 4:
        return int(r[0]), int(r[1]), int(r[2]), int(r[3])
    return None


def get_game_scale_factors(hwnd: Optional[int] = None) -> Tuple[float, float]:
    """Tỷ lệ (scale_x, scale_y) giữa khung client game hiện tại và khung chuẩn (dùng để co giãn ảnh mẫu OpenCV)."""
    cur = get_client_screen_rect(hwnd)
    if cur is None:
        return 1.0, 1.0
    _rx, _ry, rw, rh = load_ref_client_rect()
    return cur[2] / max(1, rw), cur[3] / max(1, rh)


def resolve_game_point(
    pt: Tuple[int, int], hwnd: Optional[int] = None
) -> Tuple[int, int]:
    """
    Quy đổi 1 tọa độ chuẩn sang tọa độ màn hình THỰC TẾ dựa theo vị trí & kích thước hiện tại của xajh.exe.
    Giúp tool chạy chính xác trên MỌI màn hình, MỌI vị trí (kể cả màn hình 2 tọa độ X âm, hay máy độ phân giải khác).
    """
    cur = get_client_screen_rect(hwnd)
    if cur is None:
        return int(pt[0]), int(pt[1])
    ref_x, ref_y, ref_w, ref_h = load_ref_client_rect()
    cur_x, cur_y, cur_w, cur_h = cur
    nx = cur_x + ((pt[0] - ref_x) / max(1, ref_w)) * cur_w
    ny = cur_y + ((pt[1] - ref_y) / max(1, ref_h)) * cur_h
    return int(round(nx)), int(round(ny))


def resolve_game_region(
    reg: Tuple[int, int, int, int], hwnd: Optional[int] = None
) -> Tuple[int, int, int, int]:
    """Quy đổi 1 vùng (x, y, w, h) chuẩn sang tọa độ màn hình THỰC TẾ theo khung xajh.exe hiện tại."""
    cur = get_client_screen_rect(hwnd)
    if cur is None:
        return int(reg[0]), int(reg[1]), int(reg[2]), int(reg[3])
    ref_x, ref_y, ref_w, ref_h = load_ref_client_rect()
    cur_x, cur_y, cur_w, cur_h = cur
    sx = cur_w / max(1, ref_w)
    sy = cur_h / max(1, ref_h)
    nx = int(round(cur_x + (reg[0] - ref_x) * sx))
    ny = int(round(cur_y + (reg[1] - ref_y) * sy))
    nw = max(10, int(round(reg[2] * sx)))
    nh = max(10, int(round(reg[3] * sy)))
    return nx, ny, nw, nh


def to_ref_point(
    screen_pt: Tuple[int, int], hwnd: Optional[int] = None
) -> Tuple[int, int]:
    """Chuyển tọa độ vừa chọn trên màn hình bất kỳ về hệ tọa độ chuẩn (ref_client_rect) để lưu dùng chung mọi màn hình."""
    cur = get_client_screen_rect(hwnd)
    if cur is None:
        return int(screen_pt[0]), int(screen_pt[1])
    ref_x, ref_y, ref_w, ref_h = load_ref_client_rect()
    cur_x, cur_y, cur_w, cur_h = cur
    rx = ref_x + ((screen_pt[0] - cur_x) / max(1, cur_w)) * ref_w
    ry = ref_y + ((screen_pt[1] - cur_y) / max(1, cur_h)) * ref_h
    return int(round(rx)), int(round(ry))


def to_ref_region(
    screen_reg: Tuple[int, int, int, int], hwnd: Optional[int] = None
) -> Tuple[int, int, int, int]:
    """Chuyển vùng vừa chọn trên màn hình bất kỳ về hệ tọa độ chuẩn (ref_client_rect)."""
    cur = get_client_screen_rect(hwnd)
    if cur is None:
        return int(screen_reg[0]), int(screen_reg[1]), int(screen_reg[2]), int(screen_reg[3])
    ref_x, ref_y, ref_w, ref_h = load_ref_client_rect()
    cur_x, cur_y, cur_w, cur_h = cur
    sx = ref_w / max(1, cur_w)
    sy = ref_h / max(1, cur_h)
    rx = int(round(ref_x + (screen_reg[0] - cur_x) * sx))
    ry = int(round(ref_y + (screen_reg[1] - cur_y) * sy))
    rw = max(10, int(round(screen_reg[2] * sx)))
    rh = max(10, int(round(screen_reg[3] * sy)))
    return rx, ry, rw, rh


def center_game_on_current_monitor(hwnd: Optional[int] = None) -> Tuple[bool, str]:
    """Căn cửa sổ game vào chính giữa màn hình hiện tại (hoạt động trên MỌI màn hình & độ phân giải)."""
    target_hwnd = hwnd if is_valid_window(hwnd) else find_tngh_game_hwnd()
    if not is_valid_window(target_hwnd):
        return False, "Không tìm thấy cửa sổ game TNGH (xajh.exe)."
    try:
        h = int(target_hwnd)
        if win32gui.IsIconic(h):
            win32gui.ShowWindow(h, win32con.SW_RESTORE)
            time.sleep(0.15)
        cur = get_window_rect(h)
        if cur is None:
            return False, "Không đọc được kích thước cửa sổ game."
        cx, cy, cw, ch = cur
        hmon = win32api.MonitorFromWindow(h, win32con.MONITOR_DEFAULTTONEAREST)
        info = win32api.GetMonitorInfo(hmon)
        wl, wt, wr, wb = info["Work"]
        nx = int(wl + max(0, (wr - wl - cw) // 2))
        ny = int(wt + max(0, (wb - wt - ch) // 2))
        if abs(cx - nx) <= 2 and abs(cy - ny) <= 2:
            return True, f"Cửa sổ game đã ở chính giữa màn hình ({nx}, {ny}, {cw}×{ch})."
        win32gui.MoveWindow(h, nx, ny, cw, ch, True)
        time.sleep(0.15)
        return True, f"Đã căn giữa cửa sổ game trên màn hình hiện tại ({nx}, {ny}, {cw}×{ch})."
    except Exception as exc:
        return False, f"Lỗi căn giữa cửa sổ game: {exc}"


def snap_game_window(hwnd: Optional[int] = None) -> Tuple[bool, str]:
    """
    Tự động căn cửa sổ game vào chính giữa màn hình hiện tại (hoạt động trên MỌI màn hình / MỌI máy).
    """
    return center_game_on_current_monitor(hwnd)


def screen_to_client(hwnd: int, x: int, y: int) -> Tuple[int, int]:
    cx, cy = win32gui.ScreenToClient(int(hwnd), (int(x), int(y)))
    return int(cx), int(cy)


def _message_client_point(hwnd: int, x: int, y: int) -> Tuple[int, int]:
    """Translate desktop pixels at the boundary where Windows expects an HWND's units."""
    client = get_physical_client_rect(hwnd)
    if client is None:
        raise ValueError(f"Không đọc được client của HWND={hwnd}.")
    return _physical_to_logical_offset(ctypes.windll.user32, hwnd, client[:2], (x, y))


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def _print_window(hwnd: int, width: int, height: int) -> Optional[Image.Image]:
    """PrintWindow ra ảnh RGB; None nếu cả hai cờ đều lỗi.

    Chỉ dùng GDI của Windows. Không dùng win32ui: nó cần mfc140u.dll, máy chưa cài Visual C++ thì không có và tool không mở được.
    """
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)  # Bản riêng để khai báo kiểu không ảnh hưởng nơi khác.
    gdi32.GetDIBits.argtypes = (wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                                ctypes.c_void_p, wintypes.UINT)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PrintWindow.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
    window_dc = win32gui.GetWindowDC(hwnd)
    memory_dc = bitmap = None
    try:
        memory_dc = win32gui.CreateCompatibleDC(window_dc)
        bitmap = win32gui.CreateCompatibleBitmap(window_dc, width, height)  # PyGDIHANDLE, tự xóa khi hết dùng.
        previous = win32gui.SelectObject(memory_dc, bitmap)
        try:
            # PW_RENDERFULLCONTENT hỗ trợ chụp cả cửa sổ DirectX / DWM
            ok = (user32.PrintWindow(hwnd, memory_dc, PW_RENDERFULLCONTENT)
                  or user32.PrintWindow(hwnd, memory_dc, 0))
        finally:
            win32gui.SelectObject(memory_dc, previous)  # GetDIBits cần bitmap đã rời khỏi DC.
        if not ok:
            return None
        info = _BITMAPINFOHEADER(biSize=ctypes.sizeof(_BITMAPINFOHEADER), biWidth=width, biHeight=-height,  # Từ trên xuống.
                                 biPlanes=1, biBitCount=32)
        pixels = ctypes.create_string_buffer(width * height * 4)
        if gdi32.GetDIBits(memory_dc, int(bitmap), 0, height, pixels, ctypes.byref(info), 0) != height:
            raise OSError(f"GetDIBits không đọc đủ {height} dòng")
        return Image.frombuffer("RGB", (width, height), pixels, "raw", "BGRX", 0, 1)
    finally:
        if bitmap is not None:
            win32gui.DeleteObject(bitmap)
        if memory_dc is not None:
            win32gui.DeleteDC(memory_dc)
        win32gui.ReleaseDC(hwnd, window_dc)


def capture_window_screen_region(
    hwnd: int,
    screen_region: Tuple[int, int, int, int],
    *,
    on_failure: Optional[Callable[[str], None]] = None,
) -> Optional[Image.Image]:
    """
    Chụp ngầm một vùng theo tọa độ màn hình (x, y, w, h) trực tiếp từ cửa sổ game bằng PrintWindow.
    Hoạt động ngay cả khi cửa sổ khác đè lên game (miễn là game không bị thu nhỏ/minimize).
    """
    def failed(reason: str) -> None:
        if on_failure is not None:
            on_failure(reason)
        return None

    if not is_valid_window(hwnd) or win32gui.IsIconic(hwnd):
        return failed("Cửa sổ không hợp lệ hoặc đang thu nhỏ")

    try:
        win_left, win_top, win_right, win_bottom = win32gui.GetWindowRect(hwnd)
        win_w = win_right - win_left
        win_h = win_bottom - win_top
        if win_w <= 0 or win_h <= 0:
            return failed(f"Khung cửa sổ không hợp lệ ({win_w}×{win_h})")

        full_img = _print_window(hwnd, win_w, win_h)
        if full_img is None:
            return failed("PrintWindow trả lỗi với cả hai cờ")

        sx, sy, sw, sh = screen_region
        rel_x1 = max(0, sx - win_left)
        rel_y1 = max(0, sy - win_top)
        rel_x2 = min(win_w, sx - win_left + sw)
        rel_y2 = min(win_h, sy - win_top + sh)
        if rel_x2 <= rel_x1 or rel_y2 <= rel_y1:
            return failed(f"Vùng {screen_region} không cắt được từ khung {(win_left, win_top, win_w, win_h)}")

        cropped = full_img.crop((rel_x1, rel_y1, rel_x2, rel_y2))
        # Nếu ảnh đen hoàn toàn (một số máy DX9 cũ không hỗ trợ PrintWindow), trả None để fallback
        extrema = cropped.getextrema()
        if all(lo == 0 and hi == 0 for lo, hi in extrema):
            return failed(f"PrintWindow trả ảnh đen ({cropped.width}×{cropped.height})")
        return cropped
    except Exception as exc:
        return failed(f"Lỗi Win32/GDI khi chụp nền: {type(exc).__name__}: {exc}")


# ---------------- SendInput & Background Click ----------------

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("_union",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_union", _INPUT_UNION),
    ]


def _send_mouse_input(dx: int, dy: int, flags: int) -> int:
    inp = INPUT(
        type=INPUT_MOUSE,
        mi=MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=None),
    )
    return ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def background_click_screen_point(hwnd: int, screen_x: int, screen_y: int, hold_sec: float = 0.035) -> bool:
    """
    Gửi click chuột trái ngầm trực tiếp vào cửa sổ game (PostMessage) tại tọa độ màn hình (screen_x, screen_y).
    KHÔNG di chuyển con trỏ chuột thật, KHÔNG chiếm quyền điều khiển chuột.
    """
    if not is_valid_window(hwnd):
        return False

    cx, cy = _message_client_point(hwnd, screen_x, screen_y)
    _post_left_click(hwnd, cx, cy, hold_sec)
    return True


def weapon_background_click(hwnd: int, x: int, y: int) -> str | None:
    """Preserve the game's original ScreenToClient units even for a 96-DPI HWND."""
    if not is_valid_window(hwnd):
        return None
    cx, cy = screen_to_client(hwnd, x, y)
    lparam = _post_left_click(hwnd, cx, cy, 0.035)
    return f"Click ngầm HWND={hwnd} screen=({x}, {y}) client=({cx}, {cy}) lParam=0x{lparam & 0xffffffff:08X}"


def _post_left_click(hwnd: int, cx: int, cy: int, hold_sec: float) -> int:
    lparam = win32api.MAKELONG(cx & 0xFFFF, cy & 0xFFFF)

    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lparam)
    time.sleep(0.015)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam)
    time.sleep(hold_sec)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lparam)
    return lparam


def background_move_screen_point(hwnd: int, screen_x: int, screen_y: int) -> bool:
    """Gửi sự kiện rê chuột ngầm (WM_MOUSEMOVE) tới cửa sổ game mà không di chuyển chuột thật."""
    if not is_valid_window(hwnd):
        return False
    cx, cy = _message_client_point(hwnd, screen_x, screen_y)
    lparam = win32api.MAKELONG(cx & 0xFFFF, cy & 0xFFFF)
    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lparam)
    return True


class BackgroundHoverError(ValueError):
    pass


def set_window_visible_without_activation(hwnd: int, visible: bool) -> None:
    visibility = win32con.SWP_SHOWWINDOW if visible else win32con.SWP_HIDEWINDOW
    flags = (visibility | win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER
             | win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOOWNERZORDER)
    win32gui.SetWindowPos(hwnd, 0, 0, 0, 0, 0, flags)


class ForegroundHoverWatch:
    """Keep the one-shot hover test on the selected foreground window."""

    def __init__(self, hwnd: int, hover: tuple[int, int], stop):
        self.hwnd = hwnd
        self.hover = hover
        self.stop = stop
        self.previous = 0
        self.lost_focus = False
        self.saw_null_foreground = False
        self.tool_windows = ()

    def _check_cursor(self) -> None:
        x, y = win32gui.GetCursorPos()
        hx, hy = self.hover
        # Leave a margin around the selected icon center in screen pixels.
        if abs(x - hx) <= 48 and abs(y - hy) <= 48:
            raise BackgroundHoverError(f"Con trỏ thật {(x, y)} đang gần biểu tượng {self.hover}; dừng thử.")

    def request(self, tool_windows: tuple[int, ...]) -> str:
        """Request focus once, on the UI thread while our window still owns it."""
        self._check_cursor()
        self.tool_windows = tool_windows
        self.previous = win32gui.GetForegroundWindow()
        self.saw_null_foreground = not self.previous
        if self.previous in tool_windows:
            try:
                win32gui.SetForegroundWindow(self.hwnd)
            except win32gui.error as exc:
                return f"Windows từ chối yêu cầu tiền cảnh từ HWND={self.previous}: {exc}. Tiếp tục chờ chuyển focus."
            return f"Đã yêu cầu chuyển tiền cảnh một lần từ HWND={self.previous}."
        if self.previous not in (0, self.hwnd):
            self._focus_error(self.previous)
        return f"Tiền cảnh lúc bắt đầu HWND={self.previous}. Chờ Windows ổn định focus."

    def wait_until_ready(self, *, timeout=2.5, stable_for=0.25) -> bool:
        deadline = time.monotonic() + timeout
        since = None
        while not self.stop.is_set():
            current = win32gui.GetForegroundWindow()
            now = time.monotonic()
            if current == self.hwnd:
                self._check_cursor()
                if since is None:
                    since = now
                if now <= deadline and now - since >= stable_for:
                    return True
            elif current == 0 or current in self.tool_windows:
                self.saw_null_foreground |= current == 0
                since = None
            else:
                self._focus_error(current)
            if now >= deadline:
                raise BackgroundHoverError(f"Quá {timeout:g} giây chờ game HWND={self.hwnd} giữ tiền cảnh "
                                           f"(HWND cuối={current}, qua HWND=0: {self.saw_null_foreground}).")
            self.stop.wait(min(0.015, deadline - now))
        return False

    def _focus_error(self, current: int) -> None:
        self.lost_focus = True
        raise BackgroundHoverError(f"Game HWND={self.hwnd} đã mất tiền cảnh (HWND hiện tại={current}); dừng thử.")

    def check(self) -> None:
        current = win32gui.GetForegroundWindow()
        if self.lost_focus or current != self.hwnd:
            self._focus_error(current)
        if self.stop.is_set():
            raise BackgroundHoverError("Đã dừng quét thử.")
        self._check_cursor()

    def is_set(self) -> bool:
        if self.stop.is_set():
            return True
        self.check()
        return False

    def wait(self, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while not self.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            if self.stop.wait(min(remaining, 0.015)):
                return True
        return True

    def restore(self) -> str:
        if (self.lost_focus or self.previous in (0, self.hwnd) or self.previous not in self.tool_windows
                or not is_valid_window(self.previous) or not win32gui.IsWindowVisible(self.previous)
                or win32gui.IsIconic(self.previous) or win32gui.GetForegroundWindow() != self.hwnd):
            return ""
        try:
            win32gui.SetForegroundWindow(self.previous)
        except win32gui.error:
            pass
        if win32gui.GetForegroundWindow() == self.previous:
            return f"Đã trả tiền cảnh cho HWND={self.previous}."
        return f"Windows không trả tiền cảnh cho HWND={self.previous}."


def _hover_child_window(user32, hwnd: int, screen_x: int, screen_y: int) -> int:
    child_at = user32.ChildWindowFromPointEx
    child_at.argtypes = [wintypes.HWND, wintypes.POINT, wintypes.UINT]
    child_at.restype = wintypes.HWND
    child = hwnd
    _, process = win32process.GetWindowThreadProcessId(hwnd)
    for _ in range(8):
        point = wintypes.POINT(*screen_to_client(child, screen_x, screen_y))
        found = child_at(child, point, 0x0007)  # Skip invisible, disabled and transparent children.
        if (not found or found == child or win32gui.GetAncestor(found, GA_ROOT) != hwnd
                or win32process.GetWindowThreadProcessId(found)[1] != process):
            break
        left, top, right, bottom = win32gui.GetClientRect(found)
        x, y = screen_to_client(found, screen_x, screen_y)
        if not (left <= x < right and top <= y < bottom):
            break
        child = found
    return child


def _hover_client_point(user32, hwnd: int, point: tuple[int, int]) -> tuple[int, int]:
    left, top, right, bottom = win32gui.GetClientRect(hwnd)
    x, y = screen_to_client(hwnd, *point)
    if not (left <= x < right and top <= y < bottom):
        raise BackgroundHoverError(f"Điểm rê {point} nằm ngoài client HWND={hwnd}. Hãy chọn lại điểm rê.")

    origin = win32gui.ClientToScreen(hwnd, (0, 0))
    x, y = _physical_to_logical_offset(user32, hwnd, origin, point)
    if not (0 <= x <= 32767 and 0 <= y <= 32767):
        raise BackgroundHoverError(f"Tọa độ client {(x, y)} ngoài phạm vi WM_MOUSEMOVE tại HWND={hwnd}.")
    return x, y


def hover_client_point(hwnd: int, point: tuple[int, int]) -> tuple[int, int]:
    """Client point of a screen pixel in the window's own DPI scale, as WM_MOUSEMOVE carries it."""
    return _hover_client_point(ctypes.WinDLL("user32", use_last_error=True), hwnd, point)


def _physical_to_logical_offset(user32, hwnd, client_origin, point) -> Tuple[int, int]:
    # Both points must be converted before subtracting the receiving window's origin.
    convert = user32.PhysicalToLogicalPointForPerMonitorDPI
    convert.argtypes = [wintypes.HWND, wintypes.LPPOINT]
    convert.restype = wintypes.BOOL
    origin = wintypes.POINT(*client_origin)
    destination = wintypes.POINT(*point)
    if not convert(hwnd, ctypes.byref(origin)) or not convert(hwnd, ctypes.byref(destination)):
        raise BackgroundHoverError(f"Không đổi được DPI cho điểm rê {point} tại HWND={hwnd}.")
    return destination.x - origin.x, destination.y - origin.y


def _hover_pixel_point(hwnd: int, point: tuple[int, int]) -> tuple[int, int]:
    ox, oy = win32gui.ClientToScreen(hwnd, (0, 0))
    left, top, right, bottom = win32gui.GetClientRect(hwnd)
    x, y = point[0] - ox, point[1] - oy
    if not (left <= x < right and top <= y < bottom and 0 <= x <= 32767 and 0 <= y <= 32767):
        raise BackgroundHoverError(f"Điểm rê {point} nằm ngoài client HWND={hwnd}.")
    return x, y


def weapon_hover_geometry(hwnd: int, point: tuple[int, int]):
    """Measure both client coordinate systems on the per-monitor-aware WGC thread."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetDpiForWindow.argtypes = [wintypes.HWND]
    user32.GetDpiForWindow.restype = wintypes.UINT
    child = _hover_child_window(user32, hwnd, *point)
    return (_hover_client_point(user32, hwnd, point), _hover_pixel_point(hwnd, point),
            screen_to_client(hwnd, *point), user32.GetDpiForWindow(hwnd), child)


def send_weapon_hover(hwnd: int, screen_x: int, screen_y: int, *,
                      queued: bool = True, use_child: bool = False,
                      notify_hover: bool = False, physical_pixels: bool = False,
                      expected_receiver: int | None = None,
                      before_send: Callable[[], None] | None = None) -> tuple[int, tuple[int, int]]:
    """Send only movement/hover messages and return the receiver and its client point."""
    if not is_valid_window(hwnd) or win32gui.IsIconic(hwnd):
        raise BackgroundHoverError(f"Cửa sổ HWND={hwnd} đã đóng hoặc đang thu nhỏ.")
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    point = screen_x, screen_y
    client_point = _hover_pixel_point(hwnd, point) if physical_pixels else _hover_client_point(user32, hwnd, point)
    target = _hover_child_window(user32, hwnd, *point) if use_child else hwnd
    if expected_receiver is not None and target != expected_receiver:
        raise BackgroundHoverError(f"Đích rê đổi từ HWND={expected_receiver} sang HWND={target}; dừng thử.")
    if target != hwnd:
        client_point = (_hover_pixel_point(target, point) if physical_pixels
                        else _hover_client_point(user32, target, point))
    packed = win32api.MAKELONG(*client_point)
    post = user32.PostMessageW
    post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    post.restype = wintypes.BOOL
    send = user32.SendMessageTimeoutW
    send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                     wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    send.restype = wintypes.LPARAM

    def send_hover_message(message: int, name: str) -> None:
        if before_send is not None:
            before_send()
        result = ctypes.c_size_t()
        ctypes.set_last_error(0)
        if queued:
            delivered = post(target, message, 0, packed)
        else:
            delivered = send(target, message, 0, packed, 0x0023, 120, ctypes.byref(result))
        if delivered:
            return
        code = ctypes.get_last_error()
        if code == 5:
            detail = "Win32 5 (Access denied). Windows chặn gửi thông điệp. Kiểm tra mức quyền của tool và game."
        elif code == 1460:
            detail = "Win32 1460: quá thời gian chờ cửa sổ xử lý."
        else:
            detail = f"Win32 {code}: gửi thất bại hoặc cửa sổ không phản hồi."
        raise BackgroundHoverError(f"{name} tới HWND={target}, client={client_point}: {detail}")

    send_hover_message(win32con.WM_MOUSEMOVE, "WM_MOUSEMOVE")
    if notify_hover:
        send_hover_message(0x02A1, "WM_MOUSEHOVER")
    return target, client_point


def background_right_click_screen_point(hwnd: int, screen_x: int, screen_y: int, hold_sec: float = 0.03) -> bool:
    """Gửi click chuột phải ngầm tới cửa sổ game."""
    if not is_valid_window(hwnd):
        return False
    cx, cy = _message_client_point(hwnd, screen_x, screen_y)
    lparam = win32api.MAKELONG(cx & 0xFFFF, cy & 0xFFFF)
    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lparam)
    time.sleep(0.015)
    win32gui.PostMessage(hwnd, win32con.WM_RBUTTONDOWN, win32con.MK_RBUTTON, lparam)
    time.sleep(hold_sec)
    win32gui.PostMessage(hwnd, win32con.WM_RBUTTONUP, 0, lparam)
    return True


def background_drag_screen_points(
    hwnd: int, x1: int, y1: int, x2: int, y2: int, steps: int = 8, hold_sec: float = 0.04
) -> bool:
    """Kéo thả vật phẩm ngầm bằng PostMessage mà không di chuyển chuột thật."""
    if not is_valid_window(hwnd):
        return False
    cx1, cy1 = _message_client_point(hwnd, x1, y1)
    cx2, cy2 = _message_client_point(hwnd, x2, y2)
    lp1 = win32api.MAKELONG(cx1 & 0xFFFF, cy1 & 0xFFFF)
    lp2 = win32api.MAKELONG(cx2 & 0xFFFF, cy2 & 0xFFFF)

    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp1)
    time.sleep(0.03)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp1)
    time.sleep(hold_sec)
    for i in range(1, max(2, steps) + 1):
        nx = int(round(cx1 + (cx2 - cx1) * (i / steps)))
        ny = int(round(cy1 + (cy2 - cy1) * (i / steps)))
        lp = win32api.MAKELONG(nx & 0xFFFF, ny & 0xFFFF)
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, win32con.MK_LBUTTON, lp)
        time.sleep(0.015)
    time.sleep(hold_sec)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp2)
    time.sleep(0.04)
    return True


def background_press_vk(hwnd: int, vk_code: int, hold_sec: float = 0.03) -> bool:
    """Gửi phím ngầm tới cửa sổ game."""
    if not is_valid_window(hwnd):
        return False
    win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, vk_code, 0)
    time.sleep(hold_sec)
    win32gui.PostMessage(hwnd, win32con.WM_KEYUP, vk_code, 0)
    return True


def background_type_number(hwnd: int, num_str: str) -> bool:
    """Xóa ô số lượng và gõ số ngầm vào cửa sổ game."""
    if not is_valid_window(hwnd):
        return False
    for _ in range(5):
        background_press_vk(hwnd, win32con.VK_BACK, 0.015)
        time.sleep(0.015)
        background_press_vk(hwnd, win32con.VK_DELETE, 0.015)
        time.sleep(0.015)
    for ch in str(num_str).strip():
        if ch.isdigit():
            win32gui.PostMessage(hwnd, win32con.WM_CHAR, ord(ch), 0)
            time.sleep(0.025)
    return True


def click_at(
    x: int,
    y: int,
    mode: str = "background",
    hold_sec: float = 0.035,
    hwnd: Optional[int] = None,
) -> None:
    """
    Thực hiện click chuột trái theo chế độ:
    - background: Click ngầm bằng PostMessage vào cửa sổ game (KHÔNG chiếm chuột).
    - sendinput_restore: Click nhanh bằng SendInput rồi trả chuột ngay về vị trí cũ.
    - sendinput: Click trực tiếp bằng SendInput.
    - win32: Click bằng SetCursorPos + mouse_event.
    """
    if mode == "background":
        target_hwnd = hwnd if is_valid_window(hwnd) else get_window_at_point(x, y)[0]
        if target_hwnd and background_click_screen_point(target_hwnd, x, y, hold_sec=hold_sec):
            return
        # Nếu không tìm thấy cửa sổ mục tiêu, fallback sang sendinput_restore
        mode = "sendinput_restore"

    orig_pos = get_physical_cursor_pos() if mode == "sendinput_restore" else None

    if mode == "win32":
        set_physical_cursor_pos(x, y)
        time.sleep(0.025)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(hold_sec)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        return

    move_to(x, y)
    time.sleep(0.02)
    _send_mouse_input(0, 0, MOUSEEVENTF_LEFTDOWN)
    time.sleep(hold_sec)
    _send_mouse_input(0, 0, MOUSEEVENTF_LEFTUP)

    if orig_pos is not None:
        time.sleep(0.01)
        set_physical_cursor_pos(*orig_pos)


def move_to(x: int, y: int) -> tuple[int, bool]:
    """Move to a desktop pixel and return both Win32 API results."""
    v_left, v_top, v_width, v_height = get_virtual_screen_rect()
    abs_x = int(((x - v_left) * 65535) / max(1, v_width - 1))
    abs_y = int(((y - v_top) * 65535) / max(1, v_height - 1))
    sent = _send_mouse_input(abs_x, abs_y, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)
    return sent, set_physical_cursor_pos(x, y)


@contextmanager
def temporary_cursor_position():
    """Borrow the pointer for a capture and yield to any manual movement."""
    original = expected = get_physical_cursor_pos()

    def check() -> None:
        actual = get_physical_cursor_pos()
        if actual != expected:
            raise ValueError(f"Chuột đã di chuyển trong lúc rê nhanh (đích={expected}, thực tế={actual}). "
                             "Dừng để nhường chuột cho người dùng.")

    def move(x: int, y: int) -> None:
        nonlocal expected
        check()
        if not set_physical_cursor_pos(x, y):
            raise ValueError(f"Không đặt được chuột tại {(x, y)} khi rê nhanh.")
        expected = (x, y)

    try:
        yield move, check
    finally:
        if expected != original and get_physical_cursor_pos() == expected:
            set_physical_cursor_pos(*original)


def drag_and_drop(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    steps: int = 8,
    hold_sec: float = 0.04,
) -> None:
    """Kéo thả vật phẩm từ (x1, y1) sang (x2, y2) mượt mà (tương thích game DirectX)."""
    move_to(x1, y1)
    time.sleep(0.04)
    _send_mouse_input(0, 0, MOUSEEVENTF_LEFTDOWN)
    time.sleep(hold_sec)
    for i in range(1, max(2, steps) + 1):
        nx = int(round(x1 + (x2 - x1) * (i / steps)))
        ny = int(round(y1 + (y2 - y1) * (i / steps)))
        move_to(nx, ny)
        time.sleep(0.015)
    time.sleep(hold_sec)
    _send_mouse_input(0, 0, MOUSEEVENTF_LEFTUP)
    time.sleep(0.04)


def pick_and_place(x1: int, y1: int, x2: int, y2: int, delay: float = 0.12) -> None:
    """Click nhấc vật phẩm tại (x1, y1) rồi click thả tại (x2, y2)."""
    click_at(x1, y1, mode="sendinput")
    time.sleep(delay)
    click_at(x2, y2, mode="sendinput")
    time.sleep(0.06)


def right_click(hold_sec: float = 0.03) -> None:
    """Click chuột phải tại vị trí hiện tại (dùng để thoát chế độ Hủy bỏ trước khi kéo đồ ngon / sắp xếp)."""
    _send_mouse_input(0, 0, MOUSEEVENTF_RIGHTDOWN)
    time.sleep(hold_sec)
    _send_mouse_input(0, 0, MOUSEEVENTF_RIGHTUP)
    time.sleep(0.05)


def press_vk(vk_code: int, hold_sec: float = 0.03) -> None:
    """Nhấn và nhả một phím ảo Windows (VD: win32con.VK_RETURN)."""
    win32api.keybd_event(int(vk_code), 0, 0, 0)
    time.sleep(hold_sec)
    win32api.keybd_event(int(vk_code), 0, win32con.KEYEVENTF_KEYUP, 0)


def clear_number_field() -> None:
    """Xóa sạch ô số đang được chọn bằng phím thật: Ctrl+A rồi Backspace/Delete nhiều lần."""
    win32api.keybd_event(win32con.VK_CONTROL, 0, 0, 0)
    time.sleep(0.02)
    press_vk(ord("A"), 0.02)
    win32api.keybd_event(win32con.VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0)
    time.sleep(0.03)
    for _ in range(8):
        press_vk(win32con.VK_BACK, 0.02)
        time.sleep(0.02)
        press_vk(win32con.VK_DELETE, 0.02)
        time.sleep(0.02)


def type_digits(num_str: str) -> None:
    for ch in str(num_str).strip():
        if ch.isdigit():
            press_vk(ord(ch), 0.02)
            time.sleep(0.02)


def background_clear_number(hwnd: int) -> bool:
    if not is_valid_window(hwnd):
        return False
    for _ in range(8):
        background_press_vk(hwnd, win32con.VK_BACK, 0.015)
        time.sleep(0.015)
        background_press_vk(hwnd, win32con.VK_DELETE, 0.015)
        time.sleep(0.015)
    return True


def background_type_digits(hwnd: int, num_str: str) -> bool:
    if not is_valid_window(hwnd):
        return False
    for ch in str(num_str).strip():
        if ch.isdigit():
            win32gui.PostMessage(hwnd, win32con.WM_CHAR, ord(ch), 0)
            time.sleep(0.025)
    return True


def select_all_and_type_number(num_str: str) -> None:
    """Bôi đen (Ctrl+A), xóa rồi gõ số lượng vào ô nhập trên Thương Thành."""
    # Ctrl + A
    win32api.keybd_event(win32con.VK_CONTROL, 0, 0, 0)
    time.sleep(0.02)
    press_vk(ord("A"), 0.02)
    win32api.keybd_event(win32con.VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0)
    time.sleep(0.03)
    press_vk(win32con.VK_BACK, 0.02)
    time.sleep(0.03)
    for ch in str(num_str).strip():
        if ch.isdigit():
            press_vk(ord(ch), 0.02)
            time.sleep(0.02)


def scroll_at(x: int, y: int, notches: int, step_delay: float = 0.05) -> None:
    """
    Di chuyển chuột tới (x, y) và lăn con lăn chuột.
    notches < 0: lăn xuống; notches > 0: lăn lên.
    """
    move_to(x, y)
    time.sleep(0.04)
    direction = 120 if notches > 0 else -120
    for _ in range(abs(int(notches))):
        inp = INPUT(
            type=INPUT_MOUSE,
            mi=MOUSEINPUT(
                dx=0,
                dy=0,
                mouseData=ctypes.c_uint32(direction).value,
                dwFlags=MOUSEEVENTF_WHEEL,
                time=0,
                dwExtraInfo=None,
            ),
        )
        ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
        time.sleep(step_delay)
