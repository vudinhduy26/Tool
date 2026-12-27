"""Dò ô Số lượng của hộp Mua thương thành, chỉ đọc: không nhập phím, không click, không đăng ký F7."""
import argparse
import json
import sys
import time
from pathlib import Path

import win32gui

from quantity_source import (BUILDS, CLASS, QuantityReader, StopProbe, denied_error, geometry, identify,
                             missing_reason, verify)
from sandboxie import split_class
from virtual_hover import load_frida, window_pid
from win_input import enable_thread_dpi_awareness

LOG_DIR = Path(__file__).resolve().parent / "logs" / "ThuSL32"
VALUES = ["", "1", "10", "100", "1001"]


def game_windows(pid=None):
    """Các cửa sổ game đang mở, không cần vị trí chuột."""
    handles = []
    win32gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)
    return [(window_pid(hwnd), hwnd) for hwnd in handles
            if split_class(win32gui.GetClassName(hwnd))[1] == CLASS and win32gui.IsWindowVisible(hwnd)
            and not win32gui.IsIconic(hwnd) and pid in (None, window_pid(hwnd))]


def choose(pid):
    print("Tự mở hộp Mua thương thành trong game trước. Không nhấn Enter, Mua hoặc F7.")
    print("Bản dò tự tìm ô Số lượng, KHÔNG cần đưa chuột vào ô.")
    windows = game_windows(pid)
    if not windows:
        raise StopProbe("Không thấy cửa sổ game đang hiện. Chưa gắn Frida.")
    digests = [identify(owner) for owner, _ in windows]
    for number, ((owner, hwnd), digest) in enumerate(zip(windows, digests), 1):
        profile = BUILDS.get(digest, {})
        note = "" if "popup" in profile else " (chưa hỗ trợ)"
        print(f"  {number}. {profile.get('label', 'Bản lạ')}{note}, PID {owner}: {win32gui.GetWindowText(hwnd)}")
    try:
        answer = input("Gõ số của cửa sổ đang mở hộp Mua rồi Enter (bỏ trống = dừng): ").strip()
    except EOFError:
        answer = ""
    if answer not in {str(n) for n in range(1, len(windows) + 1)}:
        raise StopProbe("Đã dừng trước khi gắn Frida.")
    selected, hwnd = windows[int(answer) - 1]
    digest = digests[int(answer) - 1]
    if "popup" not in BUILDS.get(digest, {}):
        raise StopProbe(f"PID {selected} chạy bản game chưa đối chiếu hộp Mua, SHA-256 {digest}. Chưa gắn Frida.")
    return selected, hwnd, geometry(hwnd), digest


def collect(reader):
    print("ĐANG TÌM Ô SỐ LƯỢNG. Giữ nguyên SL, chưa nhập số.")
    print("Dừng sớm bằng Ctrl+C tại cửa sổ này.", flush=True)
    count = 0
    ready = False
    previous = None
    until = time.monotonic() + 45
    for poll in range(180):
        if time.monotonic() >= until:
            break
        time.sleep(0.25)
        rows = reader.poll()
        count += len(rows)
        if not ready:
            texts = {row["text"] for row in rows}
            current = texts.pop() if len(texts) == 1 else None
            if current is not None and current == previous:
                ready = True
                print(f"ĐÃ NHẬN Ô tại {reader.center} px. Tự đổi SL: trống, 10, 100, 1001, 10. "
                      "Không Enter/Mua.", flush=True)
            previous = current
        if not ready and poll >= 11:
            raise StopProbe(missing_reason(reader.data) + ". Không nhập số. Gửi log này.")
    return count


def run(pid, hwnd, pos, log, digest):
    verify(pid, hwnd, pos)
    session = load_frida().attach(pid)
    try:
        with QuantityReader(session, pid, hwnd, digest, pos, allowed=VALUES, max_misses=3,
                            record=lambda row: print(json.dumps(row), file=log, flush=True)) as reader:
            return collect(reader)
    finally:
        session.detach()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid", type=int, nargs="?")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    try:
        enable_thread_dpi_awareness()
    except Exception:
        print("Không bật được đo tọa độ theo DPI màn hình. Không nhập số.")
        return 1
    if args.offline:
        print("OFFLINE OK", sys.executable, load_frida().__version__)
        return 0
    try:
        pid, hwnd, pos, digest = choose(args.pid)
    except (StopProbe, KeyboardInterrupt) as exc:
        print(str(exc) or "Đã dừng.")
        return 1
    except Exception as exc:
        print("Windows chặn quyền kiểm tra tệp game. Không tự nâng quyền." if denied_error(exc)
              else "Không xác định được cửa sổ hoặc tệp game. Đã dừng.")
        return 1
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = LOG_DIR / time.strftime("SL32_%Y%m%d_%H%M%S")
    out = out.with_name(f"{out.name}_{time.time_ns()}.jsonl")
    with out.open("x", encoding="utf8") as log:
        print("Log:", out, flush=True)
        print(json.dumps(dict(pid=pid, hwnd=hwnd, build=digest,
                              profile=BUILDS[digest]["label"], **pos._asdict())), file=log, flush=True)
        try:
            count = run(pid, hwnd, pos, log, digest)
            status = f"ĐÃ GHI LOG. Số mẫu ứng viên: {count}."
            if not count:
                status += " Chưa đọc được ô SL."
            code = 0
        except KeyboardInterrupt:
            status, code = "Đã dừng bằng Ctrl+C.", 1
        except StopProbe as exc:
            status, code = str(exc), 1
        except Exception as exc:
            # Do not persist raw exceptions, which can contain paths or process details.
            denied = denied_error(exc)
            status = ("Windows chặn quyền. Nếu game chạy Admin, có thể cần mở cùng mức quyền. "
                      "Không tự nâng quyền. Nếu vẫn bị chặn, dừng tại đây." if denied else
                      "Không thể gắn hoặc đọc Frida. Kiểm tra quyền Windows và bản game.")
            code = 1
        print(json.dumps({"status": status}, ensure_ascii=False), file=log, flush=True)
    print(status, "\nĐÃ DỪNG. Bây giờ có thể tự bấm Hủy trong game.")
    return code


if __name__ == "__main__":
    sys.exit(main())
