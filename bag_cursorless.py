"""Chế độ Không chiếm chuột của tab Túi B: rê ảo (hook GetCursorPos) + click/phím ngầm (PostMessage).

Mỗi thao tác chuột đặt vị trí giả của hook đúng điểm thao tác trước rồi mới gửi thông điệp, nên
GetCursorPos game đọc khi xử lý click/kéo/lăn trùng với lParam. Chuột và bàn phím thật không bị đụng tới.
"""
from __future__ import annotations

import ctypes
import sys
import threading
import time
from contextlib import contextmanager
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
WM_ACTIVATE = 0x0006
WM_SETFOCUS = 0x0007
WM_KILLFOCUS = 0x0008
WM_ACTIVATEAPP = 0x001C
WM_SETCURSOR = 0x0020
WM_MOUSEACTIVATE = 0x0021
WM_NCACTIVATE = 0x0086
HTCLIENT = 1
WA_ACTIVE = 1
WA_INACTIVE = 0
# Cách gửi click/phím ngầm. Game có thể bỏ click khi tự cho là không active (đã nhận WM_ACTIVATEAPP=0 lúc
# người dùng bấm sang cửa sổ khác) dù rê ảo vẫn ăn. Nút 'Test click ngầm Sắp xếp' thử lần lượt và lưu cách ăn.
CLICK_STYLES = ("plain", "activate", "send")
CLICK_STYLE_LABELS = {
    "activate": "giả kích hoạt game + PostMessage",
    "send": "giả kích hoạt game + SendMessage",
    "plain": "PostMessage thường",
}
# Gửi lại chuỗi kích hoạt giả trước thao tác nếu lần trước đã quá bấy nhiêu giây.
REACTIVATE_AFTER = 1.0
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
# Game đọc chuột/phím theo từng frame (GetAsyncKeyState/GetKeyState), kể cả khi chạy nền và vẽ chậm:
# mỗi trạng thái (đã rê tới, đang nhấn, đã nhả) phải giữ đủ lâu để game kịp thấy ít nhất một frame.
SETTLE = 0.08       # Rê tới điểm rồi đợi game cập nhật nút/ô đang trỏ trước khi nhấn.
CLICK_HOLD = 0.10   # Giữ nút chuột giả.
RELEASE = 0.06      # Sau khi nhả, giữ chuột giả tại chỗ để game xử lý lượt nhả.
DISPATCH_S = 1.0    # Chờ tối đa chừng này cho game lấy thông điệp vừa gửi (đếm bằng hook).
DRAG_STEP = 0.035
KEY_HOLD = 0.05
# Số lần Backspace và Delete để xóa sạch ô số lượng trước khi gõ (ô số lượng Thương Thành nhận tối đa vài chữ số).
CLEAR_KEYS = 8
KEY_GAP = 0.06

MESSAGE_NAMES = {
    WM_KEYDOWN: "WM_KEYDOWN", WM_KEYUP: "WM_KEYUP", WM_CHAR: "WM_CHAR", WM_MOUSEMOVE: "WM_MOUSEMOVE",
    WM_LBUTTONDOWN: "WM_LBUTTONDOWN", WM_LBUTTONUP: "WM_LBUTTONUP", WM_RBUTTONDOWN: "WM_RBUTTONDOWN",
    WM_RBUTTONUP: "WM_RBUTTONUP", WM_MOUSEWHEEL: "WM_MOUSEWHEEL", WM_ACTIVATE: "WM_ACTIVATE",
    WM_SETFOCUS: "WM_SETFOCUS", WM_KILLFOCUS: "WM_KILLFOCUS", WM_ACTIVATEAPP: "WM_ACTIVATEAPP",
    WM_SETCURSOR: "WM_SETCURSOR", WM_MOUSEACTIVATE: "WM_MOUSEACTIVATE", WM_NCACTIVATE: "WM_NCACTIVATE",
}


class CursorlessStepError(RuntimeError):
    pass


# Mỗi lúc chỉ một phiên hook + WGC trong cả tool (Túi B và Tứ Linh dùng chung một tiến trình game).
SESSION_LOCK = threading.Lock()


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


def default_send(hwnd: int, message: int, wparam: int, lparam: int) -> None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    send = user32.SendMessageTimeoutW
    send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                     wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
    send.restype = wintypes.LPARAM
    result = ctypes.c_size_t()
    ctypes.set_last_error(0)
    # SMTO_ABORTIFHUNG: game treo thì báo lỗi thay vì treo tool.
    if not send(int(hwnd), int(message), int(wparam), int(lparam), 0x0002, 400, ctypes.byref(result)):
        code = ctypes.get_last_error()
        raise CursorlessStepError(
            f"SendMessage {MESSAGE_NAMES.get(message, hex(message))} tới HWND={hwnd} thất bại: Win32 {code}."
        )


def default_message_point(hwnd: int, point) -> tuple[int, int]:
    """Tọa độ client VẬT LÝ (tool chạy DPI theo màn hình) cho lParam thông điệp chuột.

    Game không hỗ trợ DPI cao: Windows tự chia lParam của thông điệp gửi tới game theo tỷ lệ DPI. Bấm tay vào
    Sắp xếp game nhận lParam (1024, 527); gửi tọa độ đã chia sẵn (1026, 522) thì game nhận (684, 348).
    """
    import win32gui
    x, y = win32gui.ScreenToClient(int(hwnd), (int(point[0]), int(point[1])))
    return int(x), int(y)


def default_foreground() -> int:
    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


class CursorlessInput:
    """Chuột/phím ngầm cho một HWND game, dùng chung vị trí giả của VirtualHoverHook đã gắn."""

    def __init__(self, hook, hwnd: int, log: Callable[[str], None], *, verbose: bool = False,
                 post: Callable[[int, int, int, int], None] = default_post,
                 sleep: Callable[[float], None] = time.sleep,
                 scan_code: Callable[[int], int] = default_scan_code,
                 style: str = "plain", send: Callable[[int, int, int, int], None] = default_send,
                 clock: Callable[[], float] = time.monotonic, foreground: Callable[[], int] = default_foreground,
                 message_point: Optional[Callable[[int, tuple[int, int]], tuple[int, int]]] = None):
        self.hook = hook
        self._message_point = message_point
        self.style = style if style in CLICK_STYLES else "plain"
        self._send_sync = send
        self._clock = clock
        self._foreground = foreground
        self._activated_at: Optional[float] = None
        self.hwnd = int(hwnd)
        self._log = log
        self.verbose = verbose
        self._post = post
        self._sleep = sleep
        self._scan_code = scan_code
        self._reported: set[str] = set()
        self.last_point: Optional[tuple[int, int]] = None
        self.reattached = 0
        self.max_reattach = MAX_REATTACH
        # (thông điệp cuối của press_until() hoặc key() gần nhất, số lượt loại đó game đã nhận trước khi gửi).
        self._last: tuple[int, Optional[int]] = (WM_LBUTTONUP, None)

    def _aim(self, point) -> tuple[tuple[int, int], tuple[int, int], int]:
        """Đặt vị trí giả của hook đúng điểm; trả (client game, GetCursorPos giả, lParam theo pixel vật lý)."""
        point = (int(point[0]), int(point[1]))
        try:
            client, fake = self.hook.point(self.hwnd, point)
        except Exception as exc:
            # Chỉ gắn lại khi hook thật sự đã rời game; lỗi khác (điểm ngoài client...) báo lên như cũ.
            if getattr(self.hook, "attached", True) is not False or self.reattached >= self.max_reattach:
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
        message_point = self._message_point or default_message_point
        return tuple(client), tuple(fake), lparam_xy(*message_point(self.hwnd, point))

    def _send(self, message: int, wparam: int, lparam: int) -> None:
        if self.style == "send":
            self._send_sync(self.hwnd, message, wparam, lparam)
        else:
            self._post(self.hwnd, message, wparam, lparam)

    def _activate(self) -> None:
        """Cho game tin mình đang là cửa sổ active (như khi người dùng vừa bấm vào game) trước khi click/phím."""
        if self.style == "plain":
            return
        now = self._clock()
        if self._activated_at is not None and now - self._activated_at < REACTIVATE_AFTER:
            return
        self._send(WM_ACTIVATEAPP, 1, 0)
        self._send(WM_NCACTIVATE, 1, 0)
        self._send(WM_ACTIVATE, WA_ACTIVE, 0)
        self._send(WM_SETFOCUS, 0, 0)
        self._activated_at = now
        self._report("activate", f"Giả kích hoạt game HWND={self.hwnd} (WM_ACTIVATEAPP/WM_NCACTIVATE/WM_ACTIVATE/"
                                 f"WM_SETFOCUS) theo cách '{CLICK_STYLE_LABELS[self.style]}'.")

    def _mouse_activate(self, down_message: int) -> None:
        # Windows gửi hai thông điệp này trước khi nhấn chuột thật vào cửa sổ; một số game chờ chúng.
        if self.style == "plain":
            return
        hit = (down_message << 16) | HTCLIENT
        self._send(WM_MOUSEACTIVATE, self.hwnd, hit)
        self._send(WM_SETCURSOR, self.hwnd, hit)

    def deactivate(self) -> None:
        """Trả game về trạng thái không active nếu tool đã giả kích hoạt và game thật sự không ở tiền cảnh."""
        if self._activated_at is None:
            return
        self._activated_at = None
        if self._foreground() == self.hwnd:
            return
        for message, wparam in ((WM_KILLFOCUS, 0), (WM_ACTIVATE, WA_INACTIVE), (WM_NCACTIVATE, 0), (WM_ACTIVATEAPP, 0)):
            self._post(self.hwnd, message, wparam, 0)

    def _set_key(self, vk: int, down: bool) -> None:
        # PostMessage không đổi trạng thái phím của Windows; hook trả game đúng nút/phím đang nhấn giả.
        set_key = getattr(self.hook, "set_key", None)
        if set_key is not None:
            set_key(vk, down)

    def _press(self, vk: int, down_message: int, up_message: int, wparam: int, lp: int, hold: float) -> None:
        self._activate()
        self._mouse_activate(down_message)
        self._set_key(vk, True)
        try:
            self._send(down_message, wparam, lp)
            self._sleep(hold / 2)
            # Như chuột thật đang giữ nút: thêm một lần rê tại chỗ có cờ nút đang nhấn.
            self._send(WM_MOUSEMOVE, wparam, lp)
            self._sleep(hold / 2)
        finally:
            # Như chuột thật: lúc game xử lý lượt nhả, nút đã ở trạng thái nhả.
            self._set_key(vk, False)
        self._send(up_message, 0, lp)
        self._sleep(RELEASE)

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

    def _dispatched(self, message: int) -> Optional[int]:
        """Số thông điệp loại này game đã xử lý, theo hook; None khi hook không đếm được."""
        try:
            msgs = self.hook.stats().get("msgs")
            return int(msgs.get(f"dispatch:{message}", 0)) if isinstance(msgs, dict) else None
        except Exception:
            return None

    def _wait_dispatched(self, message: int, before: Optional[int], fallback: float) -> bool:
        """Chờ game xử lý thông điệp vừa gửi, tối đa DISPATCH_S; hook không đếm được thì chờ cố định như click().
        False: hook đếm được và game chưa lấy."""
        if before is None:
            self._sleep(fallback)
            return True
        end = self._clock() + DISPATCH_S
        while (count := self._dispatched(message)) is not None and count <= before:
            if self._clock() >= end:
                return False
            self._sleep(0.005)
        return True

    def press_until(self, point, done: Callable[[], bool], hold: float = 0.0) -> str:
        """Click trái như click(), nhưng nhả ngay khi done() thấy game đã phản ứng hoặc đã giữ đủ `hold` giây.

        Trước khi rê đi phải gọi wait_released(). Chuột giả phải đang ở sẵn `point` từ khung hình trước. Luôn giữ nút trọn ít nhất một khung hình game sau khi game
        nhận lượt nhấn: done() phải hỏi game lúc vẽ, nên mỗi lần gọi là một khung hình.
        """
        client, fake, lp = self._aim(point)
        self._activate()
        self._mouse_activate(WM_LBUTTONDOWN)
        down, self._last = self._dispatched(WM_LBUTTONDOWN), (WM_LBUTTONUP, self._dispatched(WM_LBUTTONUP))
        self._set_key(VK_LBUTTON, True)
        try:
            self._send(WM_LBUTTONDOWN, MK_LBUTTON, lp)
            self._wait_dispatched(WM_LBUTTONDOWN, down, CLICK_HOLD / 2)
            self._send(WM_MOUSEMOVE, MK_LBUTTON, lp)
            end = self._clock() + hold
            while not done() and self._clock() < end:
                self._sleep(0.005)
        finally:
            self._set_key(VK_LBUTTON, False)
            self._send(WM_LBUTTONUP, 0, lp)
        return self._report("press", f"Click trái theo tín hiệu HWND={self.hwnd} {self._where(point, client, fake, lp)}")

    def press_checked(self, point, away, ok: Callable[[], bool]) -> bool:
        """Nhấn giữ tại `point`, hỏi ok() khi nút đang giữ rồi mới nhả. ok() không đúng hoặc ném lỗi: dời ra `away` rồi mới nhả,
        để cú bấm không có hiệu lực. Chuột giả phải đang ở sẵn `point` từ khung hình trước."""
        _client, _fake, lp = self._aim(point)
        self._activate()
        self._mouse_activate(WM_LBUTTONDOWN)
        down, good = self._dispatched(WM_LBUTTONDOWN), False
        self._set_key(VK_LBUTTON, True)
        try:
            self._send(WM_LBUTTONDOWN, MK_LBUTTON, lp)
            self._wait_dispatched(WM_LBUTTONDOWN, down, CLICK_HOLD / 2)
            good = bool(ok())
        finally:
            try:
                if not good:
                    _client, _fake, lp = self._aim(away)
                    self._send(WM_MOUSEMOVE, MK_LBUTTON, lp)
            finally:
                self._set_key(VK_LBUTTON, False)
                self._send(WM_LBUTTONUP, 0, lp)
        self._sleep(RELEASE)
        return good

    def wait_released(self) -> bool:
        """Gọi trước khi rê đi sau press_until(), hoặc trước khi gửi lại phím sau key(): game phải lấy xong lượt nhả khi chuột
        giả còn ở đúng chỗ bấm. False: quá DISPATCH_S mà game chưa lấy (đang khựng)."""
        return self._wait_dispatched(*self._last, RELEASE)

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
        self._activate()
        self._mouse_activate(WM_LBUTTONDOWN)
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
        finally:
            self._set_key(VK_LBUTTON, False)
        self._send(WM_LBUTTONUP, 0, lp)
        self._sleep(RELEASE)
        return self._report("drag", f"Kéo HWND={self.hwnd} từ {self._where(start, client1, fake1, lp1)} "
                                    f"đến {self._where(end, client2, fake2, lp)}")

    def wheel(self, point, notches: int, step_delay: float = 0.05) -> str:
        client, fake, lp = self._aim(point)
        self._send(WM_MOUSEMOVE, 0, lp)
        self._sleep(0.04)
        delta = WHEEL_DELTA if notches > 0 else -WHEEL_DELTA
        # lParam của WM_MOUSEWHEEL là tọa độ màn hình; như lParam chuột khác, gửi pixel vật lý để Windows tự quy đổi.
        wheel_lp = lparam_xy(*point)
        for _ in range(abs(int(notches))):
            self._send(WM_MOUSEWHEEL, wheel_wparam(delta), wheel_lp)
            self._sleep(step_delay)
        return self._report("wheel", f"Lăn {notches} nấc HWND={self.hwnd} {self._where(point, client, fake, lp)} "
                                     f"WM_MOUSEWHEEL lParam=0x{wheel_lp:08X}")

    def _key(self, vk: int, hold: float = KEY_HOLD) -> None:
        self._activate()
        scan = self._scan_code(vk)
        self._set_key(vk, True)
        try:
            # Chỉ WM_KEYDOWN/WM_KEYUP như bàn phím thật: vòng thông điệp của game gọi TranslateMessage và tự sinh
            # WM_CHAR. Gửi thêm WM_CHAR thì mỗi ký tự vào hai lần (21/12 16:00: 13 WM_KEYDOWN, 16 WM_CHAR, gõ '100'
            # thành '1100').
            self._send(WM_KEYDOWN, vk, key_lparam(scan, up=False))
            self._sleep(hold)
        finally:
            self._set_key(vk, False)
        self._send(WM_KEYUP, vk, key_lparam(scan, up=True))

    def key(self, vk: int, focus_point, hold: float = KEY_HOLD) -> str:
        # Bật vị trí giả để hook trả game là cửa sổ đang hoạt động (GetActiveWindow/GetFocus) khi xử lý phím.
        client, fake, lp = self._aim(focus_point)
        self._last = WM_KEYDOWN, self._dispatched(WM_KEYDOWN)
        self._key(int(vk), hold)
        return self._report(f"key{vk}", f"Phím VK=0x{int(vk):02X} (WM_KEYDOWN/WM_CHAR/WM_KEYUP) HWND={self.hwnd}, "
                                        f"{self._where(focus_point, client, fake, lp)}")

    def key_char(self, ch: str, focus_point) -> str:
        """Gửi thẳng một ký tự (chữ số hoặc '\\b') bằng WM_CHAR: không phụ thuộc Shift, bộ gõ hay ngôn ngữ bàn phím."""
        self._aim(focus_point)
        self._activate()
        self._send(WM_CHAR, ord(ch), key_lparam(self._scan_code(VK_BACK if ch == "\b" else ord(ch)), up=False))
        return self._report("char", f"Gửi ký tự bằng WM_CHAR vào HWND={self.hwnd}")

    def clear_number(self, focus_point, *, pairs: int = CLEAR_KEYS) -> str:
        """Xóa sạch ô số (kể cả số 1 mặc định) bằng Backspace + Delete; KHÔNG gõ gì thêm."""
        self._aim(focus_point)
        for _ in range(pairs):
            self._key(VK_BACK)
            self._sleep(KEY_GAP)
            self._key(VK_DELETE)
            self._sleep(KEY_GAP)
        return self._report("clear", f"Xóa ô số ({pairs} Backspace + {pairs} Delete) HWND={self.hwnd}")

    def type_digits(self, text: str, focus_point) -> str:
        """Gõ các chữ số (mỗi số một lần nhấn phím). Gọi sau khi đã xóa và xác nhận ô trống."""
        self._aim(focus_point)
        digits = "".join(ch for ch in str(text) if ch.isdigit())
        for ch in digits:
            self._key(ord(ch))
            self._sleep(KEY_GAP)
        return self._report("type", f"Gõ số '{digits}' bằng phím ngầm vào HWND={self.hwnd}")

    def type_chars(self, text: str, focus_point) -> str:
        """Gửi thẳng WM_CHAR cho từng chữ số (không WM_KEYDOWN). Chỉ dùng khi ô vẫn trống sau type_digits:
        game nhận WM_KEYDOWN nhưng TranslateMessage không sinh ký tự (bộ gõ/ngôn ngữ bàn phím của game)."""
        self._aim(focus_point)
        self._activate()
        digits = "".join(ch for ch in str(text) if ch.isdigit())
        for ch in digits:
            self._send(WM_CHAR, ord(ch), key_lparam(self._scan_code(ord(ch)), up=False))
            self._sleep(KEY_GAP)
        return self._report("chars", f"Gõ số '{digits}' bằng WM_CHAR vào HWND={self.hwnd}")

    def type_number(self, text: str, focus_point) -> str:
        self.clear_number(focus_point)
        return self.type_digits(text, focus_point)


@contextmanager
def cursorless_session(hook, hwnd: int, client, log: Callable[[str], None], label: str, open_wgc, *,
                       verbose: bool = False, style="plain", lock=SESSION_LOCK):
    """Gắn hook + mở WGC cho HWND game trên luồng hiện tại; trả (CursorlessInput, WGC). Luôn gỡ hook khi thoát."""
    if not lock.acquire(blocking=False):
        raise ValueError(f"{label} Đang có một phiên Không chiếm chuột khác chạy; hãy đợi nó xong.")
    try:
        try:
            hook.attach(hwnd)
        except Exception as exc:
            raise ValueError(f"{label} Gắn rê ảo thất bại, chưa thao tác gì trong game. {exc}") from exc
        with open_wgc(hwnd, client) as wgc:
            cursorless = CursorlessInput(hook, hwnd, log, verbose=verbose, style=style)
            log(f"{LOG_PREFIX} {label} HWND={hwnd} client={client} px: rê ảo bằng hook, click/phím bằng "
                f"{CLICK_STYLE_LABELS[cursorless.style]}, chụp WGC. Không đụng chuột thật, không cần game ở tiền cảnh.")
            try:
                yield cursorless, wgc
            finally:
                try:
                    cursorless.deactivate()
                except Exception as exc:
                    log(f"{LOG_PREFIX} deactivate: {exc}")
    finally:
        try:
            hook.detach(f"Xong {label}")
        finally:
            lock.release()
