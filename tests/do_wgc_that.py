"""Đo WGC THẬT trên cửa sổ tự tạo (cua_so_mau.py): từng điểm ảnh phải đúng tọa độ. Không đụng game, không gửi phím hay chuột.

    python tests/do_wgc_that.py          khoảng một phút, thoát 0 khi mọi dòng đều ĐẠT
Không nằm trong bộ test tự chạy vì nó mở cửa sổ thật trên màn hình.
"""
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]

import numpy as np  # noqa: E402
import win32gui  # noqa: E402
from PIL import Image  # noqa: E402

import wgc_capture as wgc  # noqa: E402
from cua_so_mau import MARGIN, pattern  # noqa: E402
from win_input import enable_thread_dpi_awareness  # noqa: E402

CASES = ["khung 1280 720", "cỡ 1366 768", "cỡ 1366 705", "cỡ 1600 900", "cỡ 1601 901", "cỡ 1920 1080", "cỡ 2560 1080",
         "cỡ 2560 1440", "max", "không_viền 1280 720", "không_viền 1366 768", "không_viền 1920 1080", "không_viền 2560 1080",
         "không_viền 2560 1440"]
CLOSE = 3  # Sai số màu cho phép khi Windows phóng cửa sổ không nhận DPI (nội suy khác PIL đôi chút).


def compare(image, client, logical):
    """(độ dời khớp nhất, tỷ lệ điểm ảnh đúng). client: cỡ px đo được, logical: cỡ cửa sổ tự thấy."""
    got, expected = np.asarray(image).astype(int), Image.fromarray(pattern(*logical))
    exact = tuple(client) == tuple(logical)
    if not exact:
        expected = expected.resize(client, Image.Resampling.BILINEAR)
    expected = np.asarray(expected).astype(int)
    height, width = got.shape[0], got.shape[1]
    m, best = 4 * MARGIN, {}
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            a, b = got[m:height - m, m:width - m], expected[m + dy:height - m + dy, m + dx:width - m + dx]
            # Điểm mà màu nhảy (biên ô 251x241) sai khác do nội suy nên chỉ so điểm có lân cận mịn.
            smooth = np.ones(b.shape[:2], bool) if exact else (
                (np.abs(np.gradient(b[..., 0], axis=1)) < 3) & (np.abs(np.gradient(b[..., 1], axis=0)) < 3))
            error = np.abs(a - b).max(2)[smooth]
            best[dx, dy] = float(error.mean()), float((error <= (0 if exact else CLOSE)).mean())
    shift = min(best, key=best.get)
    return shift, best[0, 0][1]


def covered(hwnd, client):
    """Bao nhiêu trong 25 điểm của cửa sổ (phần trong màn hình) đang bị cửa sổ khác đè lên."""
    x, y, w, h = client
    points = [(x + w * i // 6, y + h * j // 6) for i in range(1, 6) for j in range(1, 6)]
    found = [win32gui.GetAncestor(p, 2) for p in (win32gui.WindowFromPoint(point) for point in points) if p]
    return f"bị che {sum(p != hwnd for p in found)}/{len(found)} điểm"


class Sample:
    def __init__(self, awareness):
        self.process = subprocess.Popen([sys.executable, "-X", "utf8", str(HERE / "cua_so_mau.py"), awareness], encoding="utf-8",
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.hwnd = int(self.process.stdout.readline())

    def send(self, command, settle=0.25):
        self.process.stdin.write(command + "\n")
        self.process.stdin.flush()
        size = tuple(map(int, self.process.stdout.readline().split()[1:]))
        time.sleep(settle)
        return size

    def close(self):
        try:
            self.process.stdin.write("thoát\n")
            self.process.stdin.flush()
            self.process.wait(5)
        except Exception:
            self.process.kill()


def sizes(awareness):
    enable_thread_dpi_awareness()
    sample, rows, stop = Sample(awareness), [], threading.Event()
    try:
        for command in CASES:
            logical = sample.send(command)
            geometry = wgc._geometry(sample.hwnd)
            try:
                with wgc.open_wgc_window(sample.hwnd) as capture:
                    image = capture.grab(geometry.client, stop)
                    shift, right = compare(image, geometry.client[2:], logical)
                    # Một vùng nhỏ ở góc dưới phải: lệch gốc hay sai tỷ lệ lộ rõ nhất ở đây.
                    x, y, w, h = geometry.client
                    part = capture.grab((x + w - 220, y + h - 120, 200, 100), stop)
                    whole = image.crop((w - 220, h - 120, w - 20, h - 20))
                    same = np.abs(np.asarray(part).astype(int) - np.asarray(whole)).max() == 0
                # Ảnh bị Windows phóng 1,5 lần thì điểm ảnh nằm giữa hai điểm: chỉ phân biệt được tới 1 px.
                stretched = logical != geometry.client[2:]
                ok = max(map(abs, shift)) <= stretched and right > (0.9999 if logical == geometry.client[2:] else 0.97) and same
                text = f"khung ảnh {capture._content}, bề mặt {capture._surface}, đúng {right:.2%}, dời {shift}, "
                text += covered(sample.hwnd, geometry.client)
            except Exception as exc:
                ok, text = False, f"LỖI {exc}"
            rows.append((ok, f"{awareness:8}{command:24}client {geometry.client[2:]}, {text}"))
    finally:
        sample.close()
    return rows


def resizing(awareness):
    """Đổi cỡ liên tục trong lúc chụp: mỗi lần chụp phải ra ảnh đúng gốc, hoặc báo cửa sổ đổi cỡ; không lỗi kiểu khác."""
    enable_thread_dpi_awareness()
    sample, stop, done = Sample(awareness), threading.Event(), threading.Event()
    good = changed = 0
    problems = []

    def shake():
        for step in range(14):
            sample.send(f"nhanh {900 + step % 5 * 90} {600 + step % 4 * 50}", 0.45)
        done.set()

    worker = threading.Thread(target=shake)
    try:
        sample.send("khung 900 600")
        worker.start()
        while not done.is_set():
            try:
                with wgc.open_wgc_window(sample.hwnd) as capture:
                    while not done.is_set():
                        x, y = capture.geometry.client[:2]
                        image = capture.grab((x + 30, y + 30, 400, 300), stop)
                        scale = wgc._geometry(sample.hwnd).client[2] / sample_width(sample.hwnd)
                        expected = Image.fromarray(pattern(1400, 900)).resize(
                            (round(1400 * scale), round(900 * scale)), Image.Resampling.BILINEAR).crop((30, 30, 430, 330))
                        error = np.abs(np.asarray(image).astype(int) - np.asarray(expected).astype(int)).max(2)
                        good += 1
                        if (error <= CLOSE).mean() < 0.9:
                            problems.append(f"ảnh sai vị trí, đúng {(error <= CLOSE).mean():.0%}")
            except wgc.WindowGeometryChanged:
                changed += 1
            except Exception as exc:
                problems.append(str(exc))
    finally:
        worker.join()
        sample.close()
    return [(good > 5 and changed > 5 and not problems,
             f"{awareness:8}đổi cỡ giữa lúc chụp        {good} ảnh đúng vị trí, {changed} lần báo cửa sổ đổi cỡ, lỗi khác: "
             f"{problems[:3] or 'không'}")]


def sample_width(hwnd):
    """Chiều rộng client theo chính cửa sổ: hỏi trong ngữ cảnh DPI của nó."""
    import ctypes
    user32 = ctypes.windll.user32
    for name in ("GetWindowDpiAwarenessContext", "SetThreadDpiAwarenessContext"):
        getattr(user32, name).restype = ctypes.c_void_p
    user32.SetThreadDpiAwarenessContext.argtypes = (ctypes.c_void_p,)
    before = user32.SetThreadDpiAwarenessContext(user32.GetWindowDpiAwarenessContext(hwnd))
    try:
        return win32gui.GetClientRect(hwnd)[2]
    finally:
        user32.SetThreadDpiAwarenessContext(before)


def main():
    with ThreadPoolExecutor(2) as pool:
        rows = [row for check in (sizes, resizing) for part in pool.map(check, ("aware", "unaware")) for row in part]
    for ok, text in rows:
        print("ĐẠT  " if ok else "HỎNG ", text)
    return 0 if all(ok for ok, _ in rows) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
