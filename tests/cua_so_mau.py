"""Cửa sổ tự tạo để đo WGC thật (do_wgc_that.py). Mỗi điểm ảnh mang tọa độ của chính nó. Không đụng cửa sổ nào khác.

    python tests/cua_so_mau.py aware|unaware     lệnh qua stdin, mỗi lệnh trả một dòng 'ok <rộng> <cao>' theo tọa độ của cửa sổ
"""
import ctypes
import queue
import sys
import threading
import time
from ctypes import wintypes

import numpy as np
import win32api
import win32con
import win32gui

user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
user32.GetDC.restype = ctypes.c_void_p
QUIET = win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER
FRAMED = win32con.WS_OVERLAPPEDWINDOW | win32con.WS_VISIBLE
MARGIN = 6  # Vài điểm ở góc trên trái đổi liên tục để Windows luôn có khung hình mới; phép so bỏ qua chúng.


def pattern(width, height):
    """(R, G, B) = (x mod 251, y mod 241, ô 251x241 thứ mấy) + hằng số, nên không điểm nào đen."""
    y, x = np.mgrid[0:height, 0:width]
    image = np.empty((height, width, 3), np.uint8)
    image[..., 0], image[..., 1] = x % 251 + 1, y % 241 + 1
    image[..., 2] = (x // 251) * 16 + y // 241 + 9
    return image


class BitmapInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("width", wintypes.LONG), ("height", wintypes.LONG), ("planes", wintypes.WORD),
                ("bits", wintypes.WORD), ("rest", wintypes.DWORD * 6)]


class Window:
    def __init__(self):
        cls = win32gui.WNDCLASS()
        cls.lpfnWndProc, cls.lpszClassName, cls.hInstance = self.proc, "TnghWgcMau", win32api.GetModuleHandle(None)
        win32gui.RegisterClass(cls)
        self.cached, self.tick, self.top = None, 0, None
        self.hwnd = win32gui.CreateWindowEx(win32con.WS_EX_NOACTIVATE, cls.lpszClassName, "Mẫu đo WGC", FRAMED, 40, 40, 900, 600,
                                            0, 0, cls.hInstance, None)
        # Nằm dưới mọi cửa sổ khác: không che màn hình, đồng thời thử luôn trường hợp cửa sổ game bị tool đè lên.
        win32gui.SetWindowPos(self.hwnd, win32con.HWND_BOTTOM, 0, 0, 0, 0,
                              win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE)

    @staticmethod
    def proc(hwnd, message, wparam, lparam):
        if message == win32con.WM_GETMINMAXINFO:
            info = (wintypes.POINT * 5).from_address(lparam)
            info[4].x = info[4].y = 9000  # Cho phép lớn hơn màn hình.
            return 0
        if message == win32con.WM_ERASEBKGND:
            return 1
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    def paint(self, whole=True):
        width, height = win32gui.GetClientRect(self.hwnd)[2:]
        if not width or not height:
            return
        if self.cached is None or self.cached.shape[:2] != (height, width):
            self.cached = np.dstack((pattern(width, height)[..., ::-1], np.full((height, width), 255, np.uint8)))
            whole = True
        self.tick += 1
        pixels = self.cached if whole else np.full((4, 4, 4), 60 + self.tick % 2 * 90, np.uint8)
        dc = ctypes.c_void_p(user32.GetDC(self.hwnd))
        h, w = pixels.shape[:2]
        info = BitmapInfo(40, w, -h, 1, 32)
        gdi32.SetDIBitsToDevice(dc, 0, 0, w, h, 0, 0, 0, h, pixels.ctypes.data_as(ctypes.c_void_p), ctypes.byref(info), 0)
        user32.ReleaseDC(self.hwnd, dc)

    def paint_offscreen(self):
        """GDI không vẽ phần nằm ngoài màn hình: dời cửa sổ cho từng phần vào màn hình, vẽ, rồi trả về chỗ cũ."""
        left, top, right, bottom = win32gui.GetWindowRect(self.hwnd)
        sw, sh = win32api.GetSystemMetrics(0) - 100, win32api.GetSystemMetrics(1) - 100
        for x in range(0, right - left, sw):
            for y in range(0, bottom - top, sh):
                win32gui.SetWindowPos(self.hwnd, 0, -x, -y, 0, 0, QUIET | win32con.SWP_NOSIZE)
                win32gui.PumpWaitingMessages()
                self.paint()
                ctypes.windll.dwmapi.DwmFlush()
        win32gui.SetWindowPos(self.hwnd, 0, left, top, 0, 0, QUIET | win32con.SWP_NOSIZE)

    def client(self, width, height):
        left, top, right, bottom = win32gui.GetWindowRect(self.hwnd)
        now = win32gui.GetClientRect(self.hwnd)[2:]
        win32gui.SetWindowPos(self.hwnd, 0, 0, 0, width + right - left - now[0], height + bottom - top - now[1],
                              QUIET | win32con.SWP_NOMOVE)

    def run(self, name, *numbers):
        if name == "max":
            win32gui.ShowWindow(self.hwnd, win32con.SW_MAXIMIZE)
            return
        if name in ("khung", "không_viền"):
            win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)
            style = FRAMED if name == "khung" else win32con.WS_POPUP | win32con.WS_VISIBLE
            win32gui.SetWindowLong(self.hwnd, win32con.GWL_STYLE, style)
            at = (40, 40) if name == "khung" else (0, 0)
            win32gui.SetWindowPos(self.hwnd, 0, *at, 900, 600, QUIET | win32con.SWP_FRAMECHANGED)
        self.client(*numbers)
        if name != "nhanh":  # 'nhanh': chỉ đổi cỡ, để thử đổi cỡ giữa lúc chụp.
            self.paint_offscreen()


def main():
    if sys.argv[1] == "aware":
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    window, commands = Window(), queue.Queue()
    print(window.hwnd, flush=True)

    def read():
        for line in sys.stdin:
            commands.put(line.split())
        commands.put(["thoát"])

    threading.Thread(target=read, daemon=True).start()
    while True:
        win32gui.PumpWaitingMessages()
        while not commands.empty():
            name, *numbers = commands.get()
            if name == "thoát":
                win32gui.DestroyWindow(window.hwnd)
                return
            window.run(name, *map(int, numbers))
            win32gui.PumpWaitingMessages()
            window.paint()
            print("ok", *win32gui.GetClientRect(window.hwnd)[2:], flush=True)
        window.paint(whole=False)
        time.sleep(0.01)


if __name__ == "__main__":
    main()
