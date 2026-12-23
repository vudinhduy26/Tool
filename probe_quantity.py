"""Dò ô Số lượng của hộp Mua thương thành, chỉ đọc: không nhập phím, không click, không đăng ký F7."""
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
from win_input import enable_thread_dpi_awareness

# popup: vtable của CDlgQshopCheckSingle (hộp "Mua thương thành"), tra bằng RTTI trong đúng tệp exe.
# Bản không có popup chưa được đối chiếu tĩnh nên dừng trước khi gắn Frida.
BUILDS = {
    "b6d2116f04da8bdfa1223c9a5d74e8b73142281698d972fca378cbb334b4759f": {"label": "TNGH"},
    "c6d8bec44f69ba75c29b8a53a48724395227b19e7f6e907759c2f4d74cff43c7": {
        "label": "TNGH_FREE", "edit": 0xedaed4, "render": 0xab3450, "call": 0xa44f, "popup": 0xe8752c,
    },
}
# QshopCheckSingle.xml trong interfaces.pck: hộp 350x200 có đúng một EDIT là Edt_InputNum.
LAYOUT = {"dialog": [350, 200], "edit": [95, 97, 56, 24]}
SOURCE = r"""
'use strict';
const main = Process.enumerateModules()[0];
const builds = __BUILDS__, layout = __LAYOUT__;
const RTTI = '.?AVCDlgQshopCheckSingle@@';
const allowed = new Set(['', '1', '10', '100', '1001']);
let profile, listener = null, timer = null, seq = 0;
let calls = 0, editHits = 0, popupHits = 0, spotHits = 0, fresh = 0, errors = 0;
// spot: ô duy nhất đã khớp. armed chỉ bật khi Python đã duyệt đúng spot đó; trước đó không đọc chữ.
let spot = null, armed = false, blocked = null, mismatch = null, samples = [];
function stop() {
  if (listener) listener.detach();
  listener = null;
  if (timer) clearTimeout(timer);
  timer = null;
}
const near = (a, b, d) => Math.abs(a - b) <= d;
function block(reason) {
  blocked = reason;
  armed = false;
  samples = [];
}
// Chỉ đọc hình học và cờ hiển thị. Trả null khi ô không phải Edt_InputNum đang hiện của hộp Mua.
function locate(box, dlg) {
  // Chính lớp này lưu GetDlgItem("Edt_InputNum") tại +0x294.
  if (!dlg.add(0x294).readPointer().equals(box)) return null;
  const manager = dlg.add(0x34).readPointer();
  const scale = manager.add(0x2fc).readFloat() * dlg.add(0x98).readFloat();
  const dialog = [dlg.add(0xac).readS32(), dlg.add(0xb0).readS32()];
  const edit = [0x94, 0x98, 0x9c, 0xa0].map(o => box.add(o).readFloat());
  const size = [dlg.add(0xa4).readS32(), dlg.add(0xa8).readS32()];
  const local = [0x84, 0x88, 0x8c, 0x90].map(o => box.add(o).readS32());
  const shown = [dlg.add(0x94).readU8(), box.add(0x78).readU8()];
  const ok = shown[0] === 1 && shown[1] === 1 && scale >= 0.25 && scale <= 4 &&
    dialog.every((v, i) => v === layout.dialog[i]) &&
    edit.every((v, i) => near(v, layout.edit[i], 0.5)) &&
    size.every((v, i) => near(v, layout.dialog[i] * scale, 1.5)) &&
    local.every((v, i) => near(v, layout.edit[i] * scale, 1.5));
  if (!ok) {
    mismatch = {shown, scale, dialog, edit, size, local};
    return null;
  }
  const left = manager.add(0x304).readS32() + dlg.add(0x9c).readS32() + local[0];
  const top = manager.add(0x308).readS32() + dlg.add(0xa0).readS32() + local[1];
  const rect = [left, top, local[2], local[3]];
  return {id: [dlg, box, scale, ...rect].join('/'), rect, scale};
}
function observe(box) {
  if (!box.readPointer().equals(main.base.add(profile.edit))) return;
  editHits++;
  const dlg = box.add(0x10).readPointer();
  // QShop, túi và mọi hộp khác dừng tại đây: không đọc vị trí lẫn nội dung.
  if (!dlg.readPointer().equals(main.base.add(profile.popup))) return;
  popupHits++;
  const found = locate(box, dlg);
  if (!found) {
    if (spot) block('Ô SL không còn đúng bố cục');
    return;
  }
  if (spot && spot.id !== found.id) return block('Nhiều ô hoặc ô SL thay đổi');
  spot = found;
  spotHits++;
  fresh++;
  if (!armed) return;
  const buf = box.add(0xb8).readPointer();
  const n = buf.sub(8).readS32();
  if (n < 0 || n > 4 || buf.add(n*2).readU16() !== 0) throw Error('length');
  const text = n ? buf.readUtf16String(n) : '';
  if (!/^[0-9]*$/.test(text) || text.length !== n) throw Error('text');
  if (!allowed.has(text)) return;
  const focus = dlg.add(0x15c).readPointer().equals(box);
  samples = [...samples.slice(-1), {seq: ++seq, ms: Date.now(), id: found.id, focus, text}];
}
rpc.exports = {
  info() { return {pid:Process.id, path:main.path}; },
  start(digest) {
    profile = builds[digest];
    if (!profile || !profile.popup) throw Error('Unknown build');
    const render = main.base.add(profile.render);
    if (Process.arch !== 'ia32' || !main.base.add(profile.edit+32).readPointer().equals(render)
        || render.readU32() !== 0xa164 || render.add(0x15).readU32() !== 0x5624ec83
        || render.add(0x1c).readU8() !== 0xe8 || render.add(0x1d).readU32() !== profile.call)
      throw Error('Sai bản Render');
    // vtable[-1] -> Complete Object Locator -> TypeDescriptor -> tên lớp.
    const type = main.base.add(profile.popup - 4).readPointer().add(12).readPointer();
    if (type.add(8).readUtf8String(RTTI.length) !== RTTI) throw Error('Sai lớp popup');
    listener = Interceptor.attach(render, { onEnter() {
      if (blocked) return;
      calls++;
      try { observe(this.context.ecx); } catch (_) { errors++; }
    }});
    timer = setTimeout(stop, 47000);
  },
  arm(id) {
    armed = !blocked && !errors && !!spot && spot.id === id;
    return armed;
  },
  take() {
    const result = {calls, editHits, popupHits, spotHits, fresh, errors, blocked, mismatch, spot, armed,
                    samples, active:!!listener};
    samples = [];
    fresh = 0;
    return result;
  },
  stop
};
""".replace("__BUILDS__", json.dumps(BUILDS)).replace("__LAYOUT__", json.dumps(LAYOUT))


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
    size: tuple[int, int]
    monitor_dpi: int
    window_dpi: int
    origin: tuple[int, int]
    awareness: int


def geometry(hwnd):
    dpi = measure_game_dpi(hwnd)
    if not dpi or dpi.awareness not in (0, 1, 2) or min(dpi.monitor_dpi, dpi.window_dpi) <= 0:
        raise StopProbe("Không xác định được DPI. Không nhập số.")
    return Geometry(tuple(win32gui.GetClientRect(hwnd)[2:]), dpi.monitor_dpi, dpi.window_dpi,
                    tuple(win32gui.ClientToScreen(hwnd, (0, 0))), dpi.awareness)


def game_windows(pid=None):
    """Các cửa sổ game đang mở, không cần vị trí chuột."""
    handles = []
    win32gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)
    return [(window_pid(hwnd), hwnd) for hwnd in handles
            if win32gui.GetClassName(hwnd) == CLASS and win32gui.IsWindowVisible(hwnd)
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


def verify(pid, hwnd, pos, log, *, before_attach=False):
    if window_pid(hwnd) != pid:
        raise StopProbe("PID cửa sổ đã đổi. Đã dừng.")
    if (win32gui.GetClassName(hwnd) != CLASS
            or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd)):
        raise StopProbe("Mất cửa sổ game đã chọn.")
    current = geometry(hwnd)
    delta = {k: [a, b] for k, a, b in zip(pos._fields, pos, current) if a != b}
    if before_attach or delta:
        print(json.dumps({"check": "before_attach" if before_attach else "monitor", "changed": delta}),
              file=log, flush=True)
    if delta:
        raise StopProbe("Thông số cửa sổ thay đổi (" + ", ".join(delta) + "). Dừng nhập.")


def spot_center(spot, pos):
    """Tâm ô (pixel client) để đối chiếu với ảnh; ô phải nằm trọn trong vùng game."""
    left, top, width, height = spot["rect"]
    scale = 1 if pos.awareness == 2 else pos.monitor_dpi / pos.window_dpi
    corners = [left * scale, top * scale, (left + width) * scale, (top + height) * scale]
    if (min(width, height) <= 0 or min(corners[:2]) < 0
            or corners[2] > pos.size[0] + 1 or corners[3] > pos.size[1] + 1):
        raise StopProbe("Ô SL nằm ngoài vùng game đang hiện. Không đọc ô.")
    return round((corners[0] + corners[2]) / 2), round((corners[1] + corners[3]) / 2)


def missing_reason(data):
    if not data["calls"]:
        return "Chưa thấy Render"
    if not data["editHits"]:
        return "Render chưa khớp loại AUIEditBox"
    if not data["popupHits"]:
        return "Không thấy hộp Mua thương thành đang mở trong cửa sổ đã chọn"
    if not data["spotHits"]:
        return "Thấy hộp Mua nhưng ô SL không đúng bố cục đã biết"
    if not data["armed"]:
        return "Ô SL chưa ổn định"
    return "Chưa có hai mẫu SL ổn định"


def collect(api, pid, hwnd, pos, log, digest):
    verify(pid, hwnd, pos, log)
    try:
        api.start(digest)
    except Exception as exc:
        if "Sai bản Render" in str(exc) or "Sai lớp popup" in str(exc):
            raise StopProbe("Tệp đúng SHA-256 nhưng chữ ký trong bộ nhớ khác. Không dò.") from exc
        raise
    try:
        print("ĐANG TÌM Ô SỐ LƯỢNG. Giữ nguyên SL, chưa nhập số.")
        print("Dừng sớm bằng Ctrl+C tại cửa sổ này.", flush=True)
        count = misses = last_seq = 0
        ready = False
        spot_id = candidate = previous = None
        until = time.monotonic() + 45
        for poll in range(180):
            if time.monotonic() >= until:
                break
            time.sleep(0.25)
            verify(pid, hwnd, pos, log)
            data = api.take()
            if data["blocked"]:
                raise StopProbe(f"{data['blocked']}. Đã dừng.")
            rows, spot = data["samples"], data["spot"]
            if rows and spot_id is None or len(rows) > 2:
                raise StopProbe("Mẫu không rõ nguồn.")
            for row in rows:
                if row["seq"] <= last_seq or row["id"] != spot_id:
                    raise StopProbe("Đổi ô hoặc mẫu cũ. Dừng nhập.")
                last_seq = row["seq"]
                if row["text"] not in ("", "1", "10", "100", "1001"):
                    raise StopProbe("Giá trị ngoài danh sách thử.")
            print(json.dumps(data), file=log, flush=True)
            if not data["active"] or data["errors"]:
                raise StopProbe("Mất nguồn hoặc lỗi đọc ô. Dừng nhập.")
            count += len(rows)
            misses = 0 if data["fresh"] else misses + 1
            if spot_id is not None and misses >= 3:
                raise StopProbe("Hộp Mua đã đóng hoặc ngừng vẽ. Dừng nhập.")
            if spot_id is None:
                # Cùng một ô qua hai đợt liên tiếp, nằm trong vùng game, rồi mới cho phép đọc chữ.
                current = spot["id"] if spot and data["fresh"] else None
                if current is not None and current == candidate:
                    center = spot_center(spot, pos)
                    if not api.arm(current):
                        raise StopProbe("Ô SL đổi trước khi đọc. Đã dừng.")
                    spot_id = current
                    print(json.dumps({"accepted": current, "center_px": center}), file=log, flush=True)
                candidate = current
            elif not ready:
                texts = {row["text"] for row in rows}
                current = texts.pop() if len(texts) == 1 else None
                if current is not None and current == previous:
                    ready = True
                    print(f"ĐÃ NHẬN Ô tại {center} px. Tự đổi SL: trống, 10, 100, 1001, 10. "
                          "Không Enter/Mua.", flush=True)
                previous = current
            if not ready and poll >= 11:
                raise StopProbe(missing_reason(data) + ". Không nhập số. Gửi log này.")
        return count
    finally:
        api.stop()


def run(pid, hwnd, pos, log, digest):
    verify(pid, hwnd, pos, log, before_attach=True)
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
