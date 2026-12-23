"""Dò AUIEditBox riêng, không nhập phím, không click, không đăng ký F7."""
import argparse
import ctypes
import hashlib
import json
import sys
import time
from pathlib import Path
from typing import NamedTuple

import win32api
import win32gui

from dpi_scale import measure_game_dpi
from virtual_hover import load_frida, window_pid
from win_input import enable_thread_dpi_awareness, hover_client_point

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
// Wait for one complete polling interval with a unique candidate before reading text.
let identified = false, previousHits = 0;
let dialogRva = null, editHits = 0, pointHits = 0, dialogHits = 0;
const allowed = new Set(['', '1', '10', '100', '1001']);
function stop() {
  if (listener) listener.detach();
  listener = null;
  if (timer) clearTimeout(timer);
  timer = null;
}
// Geometry only. No identity, text, or address from a missed field is exported.
// Signed distance from estimated centre. Retain one nearest miss per hypothesis.
const nearest = {};
function noteMiss(mode, dx, dy) {
  if (Math.abs(dx) > 48 || Math.abs(dy) > 24) return;
  const prior = nearest[mode];
  if (!prior || dx*dx + dy*dy < prior[0]*prior[0] + prior[1]*prior[1])
    nearest[mode] = [dx, dy];
}
function observe(box, x, y, px, py, scale) {
  if (!box.readPointer().equals(main.base.add(profile.edit))) return;
  editHits++;
  const dlg = box.add(0x10).readPointer();
  const localX = box.add(0x84).readS32(), localY = box.add(0x88).readS32();
  const left = dlg.add(0x9c).readS32() + localX;
  const top = dlg.add(0xa0).readS32() + localY;
  // The ~63 x 27 physical input at 150% is ~42 x 18 game units.
  if (x-left < 12 || x-left > 30 || y-top < 3 || y-top > 15) {
    if (!pointHits) {
      noteMiss('sumGame', x-left-21, y-top-9);
      noteMiss('localGame', x-localX-21, y-localY-9);
      if (scale !== 1)
        noteMiss('sumPixels', px-left-Math.round(21*scale), py-top-Math.round(9*scale));
    }
    return;
  }
  pointHits++;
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
  dialogHits++;
  if (!identified) return;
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
  start(x,y,digest,px,py,scale) {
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
      try { observe(this.context.ecx,x,y,px,py,scale); } catch (_) { errors++; }
    }});
    timer = setTimeout(stop, 47000);
  },
  misses() { return nearest; },
  take() {
    if (previousHits > 0 && dialogHits > previousHits && !blocked && !errors) identified = true;
    previousHits = dialogHits;
    const result = {calls, editHits, pointHits, dialogHits, errors, dialogRva, rejected,
                    blocked, samples:Array.from(samples.values()), active:!!listener};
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


class Geometry(NamedTuple):
    physical: tuple[int, int]
    game: tuple[int, int]
    size: tuple[int, int]
    monitor_dpi: int
    window_dpi: int
    screen: tuple[int, int]
    origin: tuple[int, int]
    awareness: int


def geometry(hwnd, point):
    dpi = measure_game_dpi(hwnd)
    if not dpi or dpi.awareness not in (0, 1, 2) or min(dpi.monitor_dpi, dpi.window_dpi) <= 0:
        raise StopProbe("Không xác định được DPI. Không nhập số.")
    origin = win32gui.ClientToScreen(hwnd, (0, 0))
    physical = (point[0] - origin[0], point[1] - origin[1])
    size = win32gui.GetClientRect(hwnd)[2:]
    if not all(0 <= value < limit for value, limit in zip(physical, size)):
        raise StopProbe(f"Điểm {physical} ngoài vùng game {size}, gốc {origin}. Dừng nhập.")
    # Convert the origin and the point separately via Windows, including on secondary displays.
    game = hover_client_point(hwnd, point)
    ratio = 1 if dpi.awareness == 2 else dpi.window_dpi / dpi.monitor_dpi
    if any(abs(px * ratio - unit) > 1.1 for px, unit in zip(physical, game)):
        raise StopProbe(f"Quy đổi {physical} → {game} không khớp DPI {dpi.monitor_dpi}/{dpi.window_dpi}. Dừng nhập.")
    return Geometry(physical, game, size, dpi.monitor_dpi, dpi.window_dpi, point, origin, dpi.awareness)


def point_hint(pos):
    # Reference from the supplied screenshot only. Never adjust the point or authorize a read.
    if (pos.size, pos.monitor_dpi, pos.window_dpi) != ((1581, 900), 144, 96):
        return ""
    dx, dy = pos.physical[0] - 729, pos.physical[1] - 459
    if abs(dx) <= 10 and abs(dy) <= 7:
        return "Gần tâm ô trong ảnh cũ (729, 459). Hãy kiểm tra lại trên game.\n"
    return (f"So với tâm ô trong ảnh cũ (729, 459), lệch X {dx:+d}, Y {dy:+d} px.\n"
            "Nếu bố cục như cũ, chọn Try Again và trỏ chính giữa khung đen.\n")


def choose(pid):
    while True:
        selection = select_point(pid)
        if selection is not None:
            return selection


def select_point(pid):
    print("Chỉ dò hộp Mua đã mở. Không nhấn Enter, Mua hoặc F7.")
    print("Đưa chuột vào GIỮA khung đen ô SL, tránh sát mép hoặc nút +/−.", flush=True)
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
    pos = geometry(hwnd, point)
    digest = identify(selected)
    if digest not in BUILDS:
        raise StopProbe(f"PID {selected} chạy xajh.exe chưa hỗ trợ SHA-256 {digest}. Chưa gắn Frida.")
    label = BUILDS[digest]["label"]
    # MB_CANCELTRYCONTINUE | MB_TOPMOST. Default Cancel is safe.
    x, y = pos.physical
    w, h = pos.size
    prompt = (f"{label} • xajh.exe • {digest[:12]}\nPID {selected}, HWND {hwnd}, ô {pos.physical} px → {pos.game} trong game.\n"
              f"Điểm đã khóa cách mép trái {x/w:.0%}, cách mép trên {y/h:.0%} vùng game.\n"
              f"{point_hint(pos)}"
              "Continue = đúng giữa ô SL, Try Again = trỏ lại, Cancel = dừng.\n"
              "Chỉ đổi SL khi thấy ĐÃ NHẬN Ô. Không Enter/Mua.")
    action = ctypes.windll.user32.MessageBoxW(None, prompt, "Thử SL 32", 0x40006)
    if action == 10:  # IDTRYAGAIN
        return None
    if action != 11:  # IDCONTINUE
        raise StopProbe("Đã dừng trước khi gắn Frida.")
    return selected, hwnd, pos, digest


def verify(pid, hwnd, pos, log, *, after_yes=False):
    if window_pid(hwnd) != pid:
        raise StopProbe("PID cửa sổ đã đổi. Đã dừng.")
    if (win32gui.GetClassName(hwnd) != CLASS
            or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd)):
        raise StopProbe("Mất cửa sổ game đã chọn.")
    # At 150% ClientToScreen(hwnd, (736,462)) can lose a pixel. Never
    # reconstruct the selected point from client coordinates or the current cursor.
    try:
        current = geometry(hwnd, pos.screen)
    except StopProbe:
        raise
    except Exception as exc:
        raise StopProbe("Không đo lại được tọa độ tại điểm đã khóa. Dừng nhập.") from exc
    delta = {k: [a, b] for k, a, b in zip(pos._fields, pos, current) if a != b}
    if after_yes or delta:
        print(json.dumps({"check": "after_yes" if after_yes else "monitor", "changed": delta}),
              file=log, flush=True)
    if delta:
        raise StopProbe("Thông số cửa sổ thay đổi (" + ", ".join(delta) + "). Dừng nhập.")
    if after_yes and win32gui.WindowFromPoint(pos.screen) != hwnd:
        raise StopProbe("Điểm đã khóa bị che sau xác nhận. Chưa gắn Frida.")


def missing_reason(data):
    if not data["calls"]:
        return "Chưa thấy Render"
    if not data["editHits"]:
        return "Render chưa khớp loại AUIEditBox"
    if not data["pointHits"]:
        return "Đã thấy AUIEditBox nhưng không khớp điểm SL"
    if not data["dialogHits"]:
        return "Điểm khớp nhưng chưa xác nhận được loại hộp thoại"
    return "Chưa có hai mẫu SL ổn định"


def collect(api, pid, hwnd, pos, log, digest):
    verify(pid, hwnd, pos, log)
    try:
        scale = 1 if pos.awareness == 2 else pos.monitor_dpi / pos.window_dpi
        api.start(*pos.game, digest, *pos.physical, scale)
    except Exception as exc:
        if 'Sai bản Render' in str(exc):
            raise StopProbe("Tệp đúng SHA-256 nhưng chữ ký Render trong bộ nhớ khác. Không dò.") from exc
        raise
    try:
        print("ĐANG KIỂM TRA Ô. Giữ nguyên SL, chưa nhập số.")
        print("Dừng sớm bằng Ctrl+C tại cửa sổ này.", flush=True)
        count = 0
        ready = False
        misses = 0
        previous = None
        last_seq = 0
        key = None
        until = time.monotonic() + 45
        for poll in range(180):
            if time.monotonic() >= until:
                break
            time.sleep(0.25)
            verify(pid, hwnd, pos, log)
            data = api.take()
            if data["blocked"]:
                raise StopProbe("Nhiều ô hoặc ô thay đổi. Đã dừng.")
            groups = data["samples"]
            if len(groups) > 1 or any(len(group) > 2 for group in groups):
                raise StopProbe("Mẫu không rõ nguồn.")
            current = None
            for group in groups:
                for row in group:
                    if row["seq"] <= last_seq or (key is not None and row["key"] != key):
                        raise StopProbe("Đổi ô hoặc mẫu cũ. Dừng nhập.")
                    key, last_seq = row["key"], row["seq"]
                    if row["text"] not in ("", "1", "10", "100", "1001"):
                        raise StopProbe("Giá trị ngoài danh sách thử.")
                if group and all(row["text"] == group[0]["text"] for row in group):
                    current = group[0]["text"]
                count += len(group)
            print(json.dumps(data), file=log, flush=True)
            if not data["active"] or data["errors"]:
                raise StopProbe("Mất nguồn hoặc lỗi đọc ô. Dừng nhập.")
            if not ready:
                if current is not None and current == previous:
                    ready = True
                    print("ĐÃ NHẬN Ô. Tự đổi SL: trống, 10, 100, 1001, 10. Không Enter/Mua.", flush=True)
                elif poll >= 11:
                    if data["editHits"] and not data["pointHits"]:
                        print(json.dumps({"nearest": api.misses()}), file=log, flush=True)
                    raise StopProbe(missing_reason(data) + ". Không nhập số. Gửi log này.")
                previous = current
            else:
                misses = 0 if groups and groups[0] else misses + 1
                if misses >= 12:
                    raise StopProbe("Mất mẫu ô SL trong 3 giây. Dừng nhập.")
        return count
    finally:
        api.stop()


def run(pid, hwnd, pos, log, digest):
    verify(pid, hwnd, pos, log, after_yes=True)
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
        return collect(api, pid, hwnd, pos, log, digest)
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
