"""Chế độ Không chiếm chuột của tab Túi B: rê ảo (hook GetCursorPos) + click/phím ngầm (PostMessage).

Mỗi thao tác chuột đặt vị trí giả của hook đúng điểm thao tác trước rồi mới gửi thông điệp, nên
GetCursorPos game đọc khi xử lý click/kéo/lăn trùng với lParam. Chuột và bàn phím thật không bị đụng tới.
"""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from typing import Callable, Optional

NO_MOUSE_LABEL = "Không chiếm chuột (rê ảo + click ngầm + WGC)"
LOG_PREFIX = "[Không chiếm chuột]"

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_CHAR = 0x0102
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MOUSEWHEEL = 0x020A
MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
WHEEL_DELTA = 120
VK_BACK = 0x08
VK_RETURN = 0x0D
VK_DELETE = 0x2E
# Hook mất kết nối giữa chừng (Frida tách phiên) thì gắn lại tối đa bấy nhiêu lần trong một phiên.
MAX_REATTACH = 2
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
# Game đọc chuột/phím theo từng frame (GetAsyncKeyState/GetKeyState), kể cả khi chạy nền và vẽ chậm:
# mỗi trạng thái (đã rê tới, đang nhấn, đã nhả) phải giữ đủ lâu để game kịp thấy ít nhất một frame.
SETTLE = 0.08       # Rê tới điểm rồi đợi game cập nhật nút/ô đang trỏ trước khi nhấn.
CLICK_HOLD = 0.10   # Giữ nút chuột giả.
RELEASE = 0.06      # Sau khi nhả, giữ chuột giả tại chỗ để game xử lý lượt nhả.
DRAG_STEP = 0.035
KEY_HOLD = 0.05
KEY_GAP = 0.06

MESSAGE_NAMES = {
    WM_KEYDOWN: "WM_KEYDOWN", WM_KEYUP: "WM_KEYUP", WM_CHAR: "WM_CHAR", WM_MOUSEMOVE: "WM_MOUSEMOVE",
    WM_LBUTTONDOWN: "WM_LBUTTONDOWN", WM_LBUTTONUP: "WM_LBUTTONUP", WM_RBUTTONDOWN: "WM_RBUTTONDOWN",
    WM_RBUTTONUP: "WM_RBUTTONUP", WM_MOUSEWHEEL: "WM_MOUSEWHEEL",
}


class CursorlessStepError(RuntimeError):
    pass


def wgc_problem() -> str:
    """Lý do chưa chụp được bằng WGC trên máy này, hoặc chuỗi rỗng."""
    if sys.version_info < (3, 11) or sys.getwindowsversion().build < 19041:
        return "Chụp WGC cần Python 3.11 trở lên và Windows 10 phiên bản 2004 trở lên."
    try:
        import winrt.windows.graphics.capture  # noqa: F401
    except ImportError:
        return "Chưa cài thư viện chụp WGC. Cài bằng: python -m pip install -r requirements-wgc.txt"
    return ""


def lparam_xy(x: int, y: int) -> int:
    """MAKELPARAM cho tọa độ chuột; giữ dấu 16 bit như Windows (màn hình phụ có thể âm)."""
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def wheel_wparam(delta: int, keys: int = 0) -> int:
    return ((int(delta) & 0xFFFF) << 16) | (int(keys) & 0xFFFF)


def key_lparam(scan: int, *, up: bool) -> int:
    # Số lần lặp = 1, mã quét ở bit 16-23; phím nhả có bit 30 (đã nhấn trước) và bit 31 (đang nhả).
    value = 1 | ((int(scan) & 0xFF) << 16)
    if up:
        value |= (1 << 30) | (1 << 31)
    return value


def key_char(vk: int) -> Optional[str]:
    """Ký tự WM_CHAR mà phím thật (không giữ Shift) sinh ra."""
    if vk == VK_RETURN:
        return "\r"
    if vk == VK_BACK:
        return "\b"
    if 0x30 <= vk <= 0x39:
        return chr(vk)
    if 0x41 <= vk <= 0x5A:
        return chr(vk).lower()
    return None


def default_scan_code(vk: int) -> int:
    return int(ctypes.windll.user32.MapVirtualKeyW(int(vk), 0))  # MAPVK_VK_TO_VSC


def default_post(hwnd: int, message: int, wparam: int, lparam: int) -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    post = user32.PostMessageW
    post.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    post.restype = wintypes.BOOL
    ctypes.set_last_error(0)
    if not post(int(hwnd), int(message), int(wparam), int(lparam)):
        code = ctypes.get_last_error()
        hint = " (Windows chặn: tool và game phải cùng mức quyền Admin)" if code == 5 else ""
        raise CursorlessStepError(
            f"PostMessage {MESSAGE_NAMES.get(message, hex(message))} tới HWND={hwnd} thất bại: Win32 {code}{hint}."
        )


class CursorlessInput:
    """Chuột/phím ngầm cho một HWND game, dùng chung vị trí giả của VirtualHoverHook đã gắn."""

    def __init__(self, hook, hwnd: int, log: Callable[[str], None], *, verbose: bool = False,
                 post: Callable[[int, int, int, int], None] = default_post,
                 sleep: Callable[[float], None] = time.sleep,
                 scan_code: Callable[[int], int] = default_scan_code):
        self.hook = hook
        self.hwnd = int(hwnd)
        self._log = log
        self.verbose = verbose
        self._post = post
        self._sleep = sleep
        self._scan_code = scan_code
        self._reported: set[str] = set()
        self.last_point: Optional[tuple[int, int]] = None
        self.reattached = 0

    def _aim(self, point) -> tuple[tuple[int, int], tuple[int, int], int]:
        """Đặt vị trí giả của hook đúng điểm; trả (client game, GetCursorPos giả, lParam)."""
        point = (int(point[0]), int(point[1]))
        try:
            client, fake = self.hook.point(self.hwnd, point)
        except Exception as exc:
            # Chỉ gắn lại khi hook thật sự đã rời game; lỗi khác (điểm ngoài client...) báo lên như cũ.
            if getattr(self.hook, "attached", True) is not False or self.reattached >= MAX_REATTACH:
                raise
            self.reattached += 1
            self._log(f"{LOG_PREFIX} Mất kết nối hook với game ({exc}). Gắn lại lần {self.reattached}/{MAX_REATTACH} "
                      "rồi làm lại thao tác này.")
            try:
                self.hook.attach(self.hwnd)
            except Exception as attach_exc:
                raise CursorlessStepError(
                    f"Mất kết nối hook với game và gắn lại thất bại: {attach_exc} Đã dừng; hãy kiểm tra game còn mở "
                    "và chạy lại."
                ) from attach_exc
            client, fake = self.hook.point(self.hwnd, point)
        self.last_point = point
        return tuple(client), tuple(fake), lparam_xy(*client)

    def _send(self, message: int, wparam: int, lparam: int) -> None:
        self._post(self.hwnd, message, wparam, lparam)

    def _set_key(self, vk: int, down: bool) -> None:
        # PostMessage không đổi trạng thái phím của Windows; hook trả game đúng nút/phím đang nhấn giả.
        set_key = getattr(self.hook, "set_key", None)
        if set_key is not None:
            set_key(vk, down)

    def _press(self, vk: int, down_message: int, up_message: int, wparam: int, lp: int, hold: float) -> None:
        self._set_key(vk, True)
        try:
            self._send(down_message, wparam, lp)
            self._sleep(hold)
            self._send(up_message, 0, lp)
            self._sleep(RELEASE)
        finally:
            self._set_key(vk, False)

    def _report(self, kind: str, text: str) -> str:
        # Khi chạy cả vòng chỉ ghi lần đầu mỗi loại thao tác để log gọn; nút thử ghi mọi bước.
        if self.verbose or kind not in self._reported:
            self._reported.add(kind)
            self._log(f"{LOG_PREFIX} {text}")
        return text

    @staticmethod
    def _where(point, client, fake, lparam) -> str:
        return (f"tool={tuple(point)} client={client} GetCursorPos giả={fake} "
                f"lParam=0x{lparam & 0xFFFFFFFF:08X}")

    def move(self, point) -> str:
        client, fake, lp = self._aim(point)
        self._send(WM_MOUSEMOVE, 0, lp)
        return self._report("move", f"Rê HWND={self.hwnd} {self._where(point, client, fake, lp)}")

    def click(self, point, hold: float = CLICK_HOLD) -> str:
        client, fake, lp = self._aim(point)
        self._send(WM_MOUSEMOVE, 0, lp)
        self._sleep(SETTLE)
        self._press(VK_LBUTTON, WM_LBUTTONDOWN, WM_LBUTTONUP, MK_LBUTTON, lp, hold)
        return self._report("click", f"Click trái HWND={self.hwnd} {self._where(point, client, fake, lp)}")

    def right_click(self, point, hold: float = CLICK_HOLD) -> str:
        client, fake, lp = self._aim(point)
        self._send(WM_MOUSEMOVE, 0, lp)
        self._sleep(SETTLE)
        self._press(VK_RBUTTON, WM_RBUTTONDOWN, WM_RBUTTONUP, MK_RBUTTON, lp, hold)
        return self._report("right", f"Click phải HWND={self.hwnd} {self._where(point, client, fake, lp)}")

    def drag(self, start, end, steps: int = 8, hold: float = CLICK_HOLD) -> str:
        steps = max(2, int(steps))
        client1, fake1, lp1 = self._aim(start)
        self._send(WM_MOUSEMOVE, 0, lp1)
        self._sleep(SETTLE)
        lp = lp1
        client2 = fake2 = None
        # Nút trái giả giữ suốt quãng kéo để game thấy đang kéo ở mọi frame, nhả ở điểm đích.
        self._set_key(VK_LBUTTON, True)
        try:
            self._send(WM_LBUTTONDOWN, MK_LBUTTON, lp1)
            self._sleep(hold)
            for i in range(1, steps + 1):
                # Nội suy theo pixel màn hình của tool; mỗi bước kéo vị trí giả theo cùng điểm.
                step = (int(round(start[0] + (end[0] - start[0]) * i / steps)),
                        int(round(start[1] + (end[1] - start[1]) * i / steps)))
                client2, fake2, lp = self._aim(step)
                self._send(WM_MOUSEMOVE, MK_LBUTTON, lp)
                self._sleep(DRAG_STEP)
            self._sleep(hold)
            self._send(WM_LBUTTONUP, 0, lp)
            self._sleep(RELEASE)
        finally:
            self._set_key(VK_LBUTTON, False)
        return self._report("drag", f"Kéo HWND={self.hwnd} từ {self._where(start, client1, fake1, lp1)} "
                                    f"đến {self._where(end, client2, fake2, lp)}")

    def wheel(self, point, notches: int, step_delay: float = 0.05) -> str:
        client, fake, lp = self._aim(point)
        self._send(WM_MOUSEMOVE, 0, lp)
        self._sleep(0.04)
        delta = WHEEL_DELTA if notches > 0 else -WHEEL_DELTA
        # lParam của WM_MOUSEWHEEL là tọa độ màn hình theo đơn vị của game, đúng bằng GetCursorPos giả.
        wheel_lp = lparam_xy(*fake)
        for _ in range(abs(int(notches))):
            self._send(WM_MOUSEWHEEL, wheel_wparam(delta), wheel_lp)
            self._sleep(step_delay)
        return self._report("wheel", f"Lăn {notches} nấc HWND={self.hwnd} {self._where(point, client, fake, lp)} "
                                     f"WM_MOUSEWHEEL lParam=0x{wheel_lp:08X}")

    def _key(self, vk: int, hold: float = KEY_HOLD) -> None:
        scan = self._scan_code(vk)
        self._set_key(vk, True)
        try:
            self._send(WM_KEYDOWN, vk, key_lparam(scan, up=False))
            char = key_char(vk)
            if char is not None:
                self._send(WM_CHAR, ord(char), key_lparam(scan, up=False))
            self._sleep(hold)
            self._send(WM_KEYUP, vk, key_lparam(scan, up=True))
        finally:
            self._set_key(vk, False)

    def key(self, vk: int, focus_point, hold: float = KEY_HOLD) -> str:
        # Bật vị trí giả để hook trả game là cửa sổ đang hoạt động (GetActiveWindow/GetFocus) khi xử lý phím.
        client, fake, lp = self._aim(focus_point)
        self._key(int(vk), hold)
        return self._report(f"key{vk}", f"Phím VK=0x{int(vk):02X} (WM_KEYDOWN/WM_CHAR/WM_KEYUP) HWND={self.hwnd}, "
                                        f"{self._where(focus_point, client, fake, lp)}")

    def type_number(self, text: str, focus_point) -> str:
        self._aim(focus_point)
        for _ in range(5):
            self._key(VK_BACK)
            self._sleep(KEY_GAP)
            self._key(VK_DELETE)
            self._sleep(KEY_GAP)
        digits = "".join(ch for ch in str(text) if ch.isdigit())
        for ch in digits:
            self._key(ord(ch))
            self._sleep(KEY_GAP)
        return self._report("type", f"Gõ số '{digits}' bằng phím ngầm vào HWND={self.hwnd}")
