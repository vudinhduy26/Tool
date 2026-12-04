from __future__ import annotations

import ctypes
import json
import sys
import time
from ctypes import wintypes
from pathlib import Path
from typing import List, Optional, Tuple

import win32api
import win32con
import win32gui
import win32process
import win32ui
from PIL import Image


def enable_dpi_awareness() -> None:
    """Đảm bảo tọa độ chuột và vùng chụp màn hình chính xác trên Windows DPI scaling (125%, 150%, ...)."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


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


WINDOW_LAYOUT_PATH = Path(__file__).resolve().parent / "window_layout.json"
DEFAULT_REF_CLIENT_RECT = (240, 131, 1440, 900)


def find_tngh_game_hwnd() -> Optional[int]:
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
    if isinstance(r, list) and len(r) == 4 and int(r[2]) > 100 and int(r[3]) > 100:
        return int(r[0]), int(r[1]), int(r[2]), int(r[3])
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


def capture_window_screen_region(
    hwnd: int,
    screen_region: Tuple[int, int, int, int],
) -> Optional[Image.Image]:
    """
    Chụp ngầm một vùng theo tọa độ màn hình (x, y, w, h) trực tiếp từ cửa sổ game bằng PrintWindow.
    Hoạt động ngay cả khi cửa sổ khác đè lên game (miễn là game không bị thu nhỏ/minimize).
    """
    if not is_valid_window(hwnd) or win32gui.IsIconic(hwnd):
        return None

    try:
        win_left, win_top, win_right, win_bottom = win32gui.GetWindowRect(hwnd)
        win_w = win_right - win_left
        win_h = win_bottom - win_top
        if win_w <= 0 or win_h <= 0:
            return None

        hwnd_dc = win32gui.GetWindowDC(hwnd)
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(mfc_dc, win_w, win_h)
        save_dc.SelectObject(bitmap)

        # PW_RENDERFULLCONTENT hỗ trợ chụp cả cửa sổ DirectX / DWM
        ok = ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), PW_RENDERFULLCONTENT)
        if not ok:
            ok = ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), 0)

        bmpinfo = bitmap.GetInfo()
        bmpstr = bitmap.GetBitmapBits(True)
        full_img = Image.frombuffer(
            "RGB",
            (bmpinfo["bmWidth"], bmpinfo["bmHeight"]),
            bmpstr,
            "raw",
            "BGRX",
            0,
            1,
        )

        win32gui.DeleteObject(bitmap.GetHandle())
        save_dc.DeleteDC()
        mfc_dc.DeleteDC()
        win32gui.ReleaseDC(hwnd, hwnd_dc)

        if not ok:
            return None

        sx, sy, sw, sh = screen_region
        rel_x1 = max(0, sx - win_left)
        rel_y1 = max(0, sy - win_top)
        rel_x2 = min(win_w, rel_x1 + sw)
        rel_y2 = min(win_h, rel_y1 + sh)
        if rel_x2 <= rel_x1 or rel_y2 <= rel_y1:
            return None

        cropped = full_img.crop((rel_x1, rel_y1, rel_x2, rel_y2))
        # Nếu ảnh đen hoàn toàn (một số máy DX9 cũ không hỗ trợ PrintWindow), trả None để fallback
        extrema = cropped.getextrema()
        if all(lo == 0 and hi == 0 for lo, hi in extrema):
            return None
        return cropped
    except Exception:
        return None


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


def _send_mouse_input(dx: int, dy: int, flags: int) -> None:
    inp = INPUT(
        type=INPUT_MOUSE,
        mi=MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=None),
    )
    ctypes.windll.user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def background_click_screen_point(hwnd: int, screen_x: int, screen_y: int, hold_sec: float = 0.035) -> bool:
    """
    Gửi click chuột trái ngầm trực tiếp vào cửa sổ game (PostMessage) tại tọa độ màn hình (screen_x, screen_y).
    KHÔNG di chuyển con trỏ chuột thật, KHÔNG chiếm quyền điều khiển chuột.
    """
    if not is_valid_window(hwnd):
        return False

    cx, cy = screen_to_client(hwnd, screen_x, screen_y)
    lparam = win32api.MAKELONG(cx & 0xFFFF, cy & 0xFFFF)

    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lparam)
    time.sleep(0.015)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lparam)
    time.sleep(hold_sec)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lparam)
    return True


def background_move_screen_point(hwnd: int, screen_x: int, screen_y: int) -> bool:
    """Gửi sự kiện rê chuột ngầm (WM_MOUSEMOVE) tới cửa sổ game mà không di chuyển chuột thật."""
    if not is_valid_window(hwnd):
        return False
    cx, cy = screen_to_client(hwnd, screen_x, screen_y)
    lparam = win32api.MAKELONG(cx & 0xFFFF, cy & 0xFFFF)
    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lparam)
    return True


def background_right_click_screen_point(hwnd: int, screen_x: int, screen_y: int, hold_sec: float = 0.03) -> bool:
    """Gửi click chuột phải ngầm tới cửa sổ game."""
    if not is_valid_window(hwnd):
        return False
    cx, cy = screen_to_client(hwnd, screen_x, screen_y)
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
    cx1, cy1 = screen_to_client(hwnd, x1, y1)
    cx2, cy2 = screen_to_client(hwnd, x2, y2)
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

    orig_pos = win32api.GetCursorPos() if mode == "sendinput_restore" else None

    if mode == "win32":
        win32api.SetCursorPos((int(x), int(y)))
        time.sleep(0.025)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(hold_sec)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        return

    v_left, v_top, v_width, v_height = get_virtual_screen_rect()
    abs_x = int(((x - v_left) * 65535) / max(1, v_width - 1))
    abs_y = int(((y - v_top) * 65535) / max(1, v_height - 1))

    _send_mouse_input(abs_x, abs_y, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)
    win32api.SetCursorPos((int(x), int(y)))
    time.sleep(0.02)
    _send_mouse_input(0, 0, MOUSEEVENTF_LEFTDOWN)
    time.sleep(hold_sec)
    _send_mouse_input(0, 0, MOUSEEVENTF_LEFTUP)

    if orig_pos is not None:
        time.sleep(0.01)
        win32api.SetCursorPos(orig_pos)


def move_to(x: int, y: int) -> None:
    """Di chuyển con trỏ chuột tới tọa độ màn hình (x, y) để hiện tooltip trong game."""
    v_left, v_top, v_width, v_height = get_virtual_screen_rect()
    abs_x = int(((x - v_left) * 65535) / max(1, v_width - 1))
    abs_y = int(((y - v_top) * 65535) / max(1, v_height - 1))
    _send_mouse_input(abs_x, abs_y, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK)
    win32api.SetCursorPos((int(x), int(y)))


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
