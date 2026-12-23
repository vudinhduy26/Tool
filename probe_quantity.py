"""Dò AUIEditBox riêng, không nhập phím, không click, không đăng ký F7."""
import argparse
import ctypes
import hashlib
import json
import sys
import time
from pathlib import Path

import win32api
import win32gui

from virtual_hover import load_frida, window_pid

BUILDS = {
    "b6d2116f04da8bdfa1223c9a5d74e8b73142281698d972fca378cbb334b4759f": {
        "label": "TNGH", "edit": 0x10856dc, "render": 0xbab100, "call": 0xfffdba4f,
        "dialogs": [
            [0xfe97bc, "InputNO1"], [0x1020fa4, "InputNO"], [0xfe988c, "InputNO3"],
            [0xfe995c, "InputGNO"], [0xfe9bcc, "InputNO4"], [0xfe9c9c, "Shop"],
            [0xfeb45c, "InputNO2"], [0xfff32c, "QDiscountShop"], [0x101a2ec, "MiniShop"],
            [0x101a874, "QShop"], [0x101b5f4, "SpecialShop"],
        ],
    },
    "c6d8bec44f69ba75c29b8a53a48724395227b19e7f6e907759c2f4d74cff43c7": {
        "label": "TNGH_FREE", "edit": 0xedaed4, "render": 0xab3450, "call": 0xa44f,
        "dialogs": [
            [0xe69ffc, "InputNO1"], [0xe8cb94, "InputNO"], [0xe6a0bc, "InputNO3"],
            [0xe6a17c, "InputGNO"], [0xe6b09c, "InputNO2"], [0xe86fac, "QShop"],
            [0xe87a5c, "Shop"], [0xe87b5c, "SpecialShop"],
        ],
    },
}
SOURCE = r"""
'use strict';
const main = Process.enumerateModules()[0];
let listener = null, timer = null, seq = 0, calls = 0, errors = 0;
let samples = new Map(), target = null, blocked = false, rejected = 0;
// RTTI of numeric/shop dialogs in the pinned build. Never dereference arbitrary class names.
const builds = __BUILDS__;
let profile, dialogs;
let dialogRva = null;
const allowed = new Set(['', '1', '10', '100', '1001']);
function stop() {
  if (listener) listener.detach();
  listener = null;
  if (timer) clearTimeout(timer);
  timer = null;
}
function observe(box, x, y) {
  if (!box.readPointer().equals(main.base.add(profile.edit))) return;
  const dlg = box.add(0x10).readPointer();
  const left = dlg.add(0x9c).readS32() + box.add(0x84).readS32();
  const top = dlg.add(0xa0).readS32() + box.add(0x88).readS32();
  // Only a pointer near the middle of the calibrated ~60 x 24 input.
  if (x-left < 12 || x-left > 48 || y-top < 3 || y-top > 24) return;
  const key = dlg.toString() + '/' + box.toString();
  const vt = dlg.readPointer().sub(main.base).toUInt32();
  if (vt >= main.size) throw Error('dialog');
  const identity = [key, left, top, vt].join('/');
  if (target === null) target = identity;
  if (target !== identity) {
    blocked = true;
    samples.clear();
    return;
  }
  dialogRva = vt;
  const type = dialogs.get(vt);
  if (!type) {
    rejected++;
    return;
  }
  const buf = box.add(0xb8).readPointer();
  const n = buf.sub(8).readS32();
  if (n < 0 || n > 4 || buf.add(n*2).readU16() !== 0) throw Error('length');
  const text = n ? buf.readUtf16String(n) : '';
  if (!/^[0-9]*$/.test(text) || text.length !== n ||
      !box.add(0xb8).readPointer().equals(buf) || buf.sub(8).readS32() !== n)
    throw Error('text');
  if (!allowed.has(text)) return;
  // Các tham chiếu trong dialog cần đối chiếu khi chuyển focus.
  const refs = [];
  for (let off=4; off<0x260; off+=4)
    if (dlg.add(off).readPointer().equals(box)) refs.push(off);
  const record = {seq:++seq, ms:Date.now(), key, type, left, top, refs, text};
  samples.set(key, [...(samples.get(key) || []).slice(-1), record]);
}
rpc.exports = {
  info() { return {pid:Process.id, path:main.path}; },
  start(x,y,digest) {
    profile = builds[digest];
    if (!profile) throw Error('Unknown build');
    dialogs = new Map(profile.dialogs);
    const render = main.base.add(profile.render);
    if (Process.arch !== 'ia32' || !main.base.add(profile.edit+32).readPointer().equals(render)
        || render.readU32() !== 0xa164 || render.add(0x15).readU32() !== 0x5624ec83
        || render.add(0x1c).readU8() !== 0xe8 || render.add(0x1d).readU32() !== profile.call)
      throw Error('Sai bản Render');
    listener = Interceptor.attach(render, { onEnter() {
      if (blocked) return;
      calls++;
      try { observe(this.context.ecx,x,y); } catch (_) { errors++; }
    }});
    timer = setTimeout(stop, 47000);
  },
  take() {
    const result = {calls, errors, dialogRva, rejected, blocked, samples:Array.from(samples.values()), active:!!listener};
    samples.clear();
    return result;
  },
  stop
};
""".replace("__BUILDS__", json.dumps(BUILDS))


CLASS = "XAJHElementClient Web Window"
LOG_DIR = Path(__file__).resolve().parent / "logs" / "ThuSL32"


class StopProbe(Exception):
    pass


def executable(pid):
    # Query only the selected process, without requesting memory access or extra privileges.
    handle = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    try:
        path = ctypes.create_unicode_buffer(32768)
        size = ctypes.c_ulong(len(path))
        if not ctypes.windll.kernel32.QueryFullProcessImageNameW(
                ctypes.c_void_p(int(handle)), 0, path, ctypes.byref(size)):
            raise ctypes.WinError()
        return Path(path.value)
    finally:
        handle.Close()


def identify(pid):
    path = executable(pid)
    if path.name.lower() != "xajh.exe":
        raise StopProbe(f"PID {pid} không chạy xajh.exe. Chưa gắn Frida.")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def denied_error(exc):
    return (isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == 5
            or type(exc).__name__ == "PermissionDeniedError" or any(
                hint in str(exc).lower() for hint in ("denied", "permission", "winerror 5", "privilege")))


def choose(pid):
    print("Chỉ dò hộp Mua đã mở. Không nhấn Enter, Mua hoặc F7.")
    print("Đưa chuột vào GIỮA ô số lượng đúng cửa sổ và giữ yên.", flush=True)
    for second in range(8, 0, -1):
        print(second, end=" ", flush=True)
        time.sleep(1)
    print()
    point = win32gui.GetCursorPos()
    hwnd = win32gui.WindowFromPoint(point)
    if not hwnd or win32gui.GetClassName(hwnd) != CLASS:
        raise StopProbe("Điểm dưới chuột bị che hoặc ngoài game. Để lộ ô SL, trỏ giữa ô và thử lại.")
    selected = window_pid(hwnd)
    if pid is not None and selected != pid:
        raise StopProbe("PID không khớp. Chưa gắn Frida.")
    xy = win32gui.ScreenToClient(hwnd, point)
    digest = identify(selected)
    if digest not in BUILDS:
        raise StopProbe(f"PID {selected} chạy xajh.exe chưa hỗ trợ SHA-256 {digest}. Chưa gắn Frida.")
    label = BUILDS[digest]["label"]
    # MB_YESNO | MB_DEFBUTTON2 | MB_TOPMOST. No Enter required in game.
    prompt = (f"{label} • xajh.exe • {digest[:12]}\nPID {selected}, HWND {hwnd}, vị trí ô {xy}.\n"
              "Bạn vừa trỏ đúng GIỮA ô số lượng trên hộp Mua Túi B?\n"
              "Chọn Yes để dò 45 giây. Nếu không chắc, chọn No.\n"
              "Chỉ tự đổi SL khi đã thấy ĐANG DÒ. Không Enter/Mua.")
    if ctypes.windll.user32.MessageBoxW(None, prompt, "Thử SL 32", 0x40104) != 6:
        raise StopProbe("Đã dừng trước khi gắn Frida.")
    return selected, hwnd, xy, digest


def verify(pid, hwnd, xy):
    if window_pid(hwnd) != pid:
        raise StopProbe("PID cửa sổ đã đổi. Đã dừng.")
    if (win32gui.GetClassName(hwnd) != CLASS
            or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd)):
        raise StopProbe("Mất cửa sổ game đã chọn.")
    _, _, width, height = win32gui.GetClientRect(hwnd)
    if not (0 <= xy[0] < width and 0 <= xy[1] < height):
        raise StopProbe("Điểm đã chọn nằm ngoài cửa sổ.")


def collect(api, pid, hwnd, xy, log, digest):
    verify(pid, hwnd, xy)
    try:
        api.start(*xy, digest)
    except Exception as exc:
        if 'Sai bản Render' in str(exc):
            raise StopProbe("Tệp đúng SHA-256 nhưng chữ ký Render trong bộ nhớ khác. Không dò.") from exc
        raise
    try:
        print("ĐANG DÒ 45 giây. Tự đổi SL: trống, 10, 100, 1001, 10. Không Enter/Mua.")
        print("Dừng sớm bằng Ctrl+C tại cửa sổ này.", flush=True)
        count = 0
        until = time.monotonic() + 45
        for _ in range(180):
            if time.monotonic() >= until:
                break
            time.sleep(0.25)
            verify(pid, hwnd, xy)
            data = api.take()
            if data["blocked"]:
                raise StopProbe("Nhiều ô hoặc ô thay đổi. Đã dừng.")
            groups = data["samples"]
            if len(groups) > 1 or any(len(group) > 2 for group in groups):
                raise StopProbe("Mẫu không rõ nguồn.")
            for group in groups:
                for row in group:
                    if row["text"] not in ("", "1", "10", "100", "1001"):
                        raise StopProbe("Giá trị ngoài danh sách thử.")
                count += len(group)
            print(json.dumps(data), file=log, flush=True)
            if not data["active"]:
                break
        return count
    finally:
        api.stop()


def run(pid, hwnd, xy, log, digest):
    verify(pid, hwnd, xy)
    session = load_frida().attach(pid)
    try:
        script = session.create_script(SOURCE)
        script.load()
        api = script.exports_sync
        info = api.info()
        if info["pid"] != pid:
            raise StopProbe(f"Frida trả PID {info['pid']} khác PID {pid}. Không dò.")
        path = Path(info["path"])
        if path.name.lower() != "xajh.exe":
            raise StopProbe("Tên tiến trình Frida trả về khác xajh.exe. Không dò.")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        print(json.dumps(dict(frida_pid=info["pid"], frida_build=actual)), file=log, flush=True)
        if actual != digest or actual not in BUILDS:
            raise StopProbe(f"SHA-256 của tiến trình khác bản đã chọn: {actual}. Không dò.")
        return collect(api, pid, hwnd, xy, log, digest)
    finally:
        session.detach()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid", type=int, nargs="?")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    ctypes.windll.user32.SetProcessDPIAware()
    if args.offline:
        print("OFFLINE OK", sys.executable, load_frida().__version__)
        return 0
    try:
        pid, hwnd, xy, digest = choose(args.pid)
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
        print(json.dumps(dict(pid=pid, hwnd=hwnd, xy=xy, build=digest, profile=BUILDS[digest]["label"])), file=log, flush=True)
        try:
            count = run(pid, hwnd, xy, log, digest)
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
