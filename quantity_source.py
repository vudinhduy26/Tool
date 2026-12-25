"""Nguồn đọc ô Số lượng của hộp Mua thương thành qua Frida, chỉ đọc. ThuSL32 và Túi B dùng chung.

Không nhập phím, không click. Mỗi QuantityReader thuộc một PID và một hộp Mua; module không giữ trạng thái nào.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import re
from pathlib import Path
from typing import NamedTuple

import win32api
import win32gui

from dpi_scale import measure_game_dpi
from virtual_hover import window_pid

CLASS = "XAJHElementClient Web Window"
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
let allowed = null;  // null: mọi số. ThuSL32 chỉ nhận vài giá trị thử.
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
  if (allowed && !allowed.has(text)) return;
  const focus = dlg.add(0x15c).readPointer().equals(box);
  samples = [...samples.slice(-1), {seq: ++seq, ms: Date.now(), id: found.id, focus, text}];
}
rpc.exports = {
  info() { return {pid:Process.id, path:main.path}; },
  start(digest, values) {
    allowed = values ? new Set(values) : null;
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
  // Chỉ dùng khi hộp Mua đang mở ra: quên ô chưa duyệt để tìm lại từ đầu.
  reset() {
    if (armed) return false;
    spot = null;
    blocked = null;
    return true;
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


class StopProbe(Exception):
    pass


class WindowHidden(StopProbe):
    """Cửa sổ game còn đó nhưng đang thu nhỏ hoặc không hiện: có thể chờ nó hiện lại."""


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


def hidden_reason(hwnd):
    """Vì sao cửa sổ game đang không dùng được; rỗng nếu đang hiện."""
    if win32gui.IsIconic(hwnd):
        return f"cửa sổ HWND={hwnd} đang thu nhỏ"
    return "" if win32gui.IsWindowVisible(hwnd) else f"Windows báo cửa sổ HWND={hwnd} đang bị ẩn"


def verify(pid, hwnd, pos):
    if window_pid(hwnd) != pid:
        raise StopProbe("PID cửa sổ đã đổi. Đã dừng.")
    if (name := win32gui.GetClassName(hwnd)) != CLASS:
        raise StopProbe(f"Mất cửa sổ game đã chọn: HWND={hwnd} giờ có lớp {name!r}.")
    if why := hidden_reason(hwnd):
        raise WindowHidden(f"Mất cửa sổ game đã chọn: {why}.")
    current = geometry(hwnd)
    delta = [k for k, a, b in zip(pos._fields, pos, current) if a != b]
    if delta:
        raise StopProbe("Thông số cửa sổ thay đổi (" + ", ".join(delta) + "). Dừng nhập.")


def supported_build(pid):
    """SHA-256 của game đang chạy, chỉ khi bản đó đã đối chiếu hộp Mua."""
    digest = identify(pid)
    if "popup" not in BUILDS.get(digest, {}):
        raise StopProbe(f"PID {pid} chạy bản game chưa đối chiếu hộp Mua, SHA-256 {digest}")
    return digest


def spot_corners(spot, pos):
    """Bốn cạnh ô theo pixel client; ô phải nằm trọn trong vùng game."""
    left, top, width, height = spot["rect"]
    scale = 1 if pos.awareness == 2 else pos.monitor_dpi / pos.window_dpi
    corners = [left * scale, top * scale, (left + width) * scale, (top + height) * scale]
    if (min(width, height) <= 0 or min(corners[:2]) < 0
            or corners[2] > pos.size[0] + 1 or corners[3] > pos.size[1] + 1):
        raise StopProbe("Ô SL nằm ngoài vùng game đang hiện. Không đọc ô.")
    return corners


def spot_center(spot, pos):
    left, top, right, bottom = spot_corners(spot, pos)
    return round((left + right) / 2), round((top + bottom) / 2)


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


class Reading(NamedTuple):
    values: list  # Các giá trị khác nhau liên tiếp đã thấy, theo thứ tự.
    seq: int
    focus: bool


class QuantityReader:
    """Đọc ô SL của MỘT hộp Mua trong MỘT PID. Mọi trạng thái nằm trong đối tượng này.

    Dùng phiên Frida có sẵn; thoát `with` chỉ gỡ script của bộ đọc, không đóng phiên.
    """
    INTERVAL_S = 0.1

    def __init__(self, session, pid, hwnd, digest=None, pos=None, *, allowed=None, max_misses=8,
                 record=lambda row: None, unload_failed=lambda: None):
        self._unload_failed = unload_failed
        self.on_hidden = None  # on_hidden(lỗi): chờ cửa sổ game hiện lại rồi về, hoặc ném lỗi. None: ẩn là dừng.
        self.on_quiet = None   # on_quiet() -> True: game vẫn đang vẽ hộp Mua (vừa khựng xong), đọc tiếp. Hỏi khi lâu không thấy vẽ ô.
        self._session, self.pid, self.hwnd = session, pid, hwnd
        self._digest, self._pos = digest, pos
        self._allowed, self._max_misses, self._record = allowed, max_misses, record
        self._script = self._api = None
        self.data = {}
        self.spot_id = self.center = None
        self._candidate = None
        self._last_seq = self._misses = self._quiet = 0

    def __enter__(self):
        try:
            self._open()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_exc):
        self.close()

    def _open(self):
        self._digest = self._digest or supported_build(self.pid)
        self._pos = self._pos or geometry(self.hwnd)
        verify(self.pid, self.hwnd, self._pos)
        self._script = self._session.create_script(SOURCE)
        self._script.load()
        self._api = self._script.exports_sync
        info = self._api.info()
        if info["pid"] != self.pid:
            raise StopProbe(f"Frida trả PID {info['pid']} khác PID {self.pid}. Không dò.")
        path = Path(info["path"])
        if path.name.lower() != "xajh.exe":
            raise StopProbe("Tên tiến trình Frida trả về khác xajh.exe. Không dò.")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        self._record(dict(frida_pid=info["pid"], frida_build=actual))
        if actual != self._digest or "popup" not in BUILDS.get(actual, {}):
            raise StopProbe(f"SHA-256 của tiến trình khác bản đã chọn: {actual}. Không dò.")
        try:
            self._api.start(actual, self._allowed)
        except Exception as exc:
            if "Sai bản Render" in str(exc) or "Sai lớp popup" in str(exc):
                raise StopProbe("Tệp đúng SHA-256 nhưng chữ ký trong bộ nhớ khác. Không dò.") from exc
            raise

    def close(self):
        script, api = self._script, self._api
        self._script = self._api = None
        try:
            if api is not None:
                api.stop()
        except Exception:
            pass  # Gỡ script bên dưới vẫn gỡ hook.
        try:
            if script is not None:
                script.unload()
        except Exception:
            self._unload_failed()  # Game đã đóng thì hook mất theo; còn sống thì chủ phiên phải đóng phiên.

    def poll(self, *, opening=False):
        """Một đợt: kiểm lại cửa sổ, nguồn và ô rồi trả các mẫu vẽ sau đợt trước.

        opening=True: hộp đang mở ra nên ô chưa duyệt được phép đổi chỗ; tìm lại từ đầu.
        """
        try:
            verify(self.pid, self.hwnd, self._pos)
        except WindowHidden as exc:
            if self.on_hidden is None:
                raise
            self.on_hidden(exc)
            verify(self.pid, self.hwnd, self._pos)
            self._misses = 0
        data = self.data = self._api.take()
        if data["blocked"]:
            if opening and self.spot_id is None and self._api.reset():
                self._candidate = None
                return []
            raise StopProbe(f"{data['blocked']}. Đã dừng.")
        rows, spot = data["samples"], data["spot"]
        if rows and self.spot_id is None or len(rows) > 2:
            raise StopProbe("Mẫu không rõ nguồn.")
        for row in rows:
            if row["seq"] <= self._last_seq or row["id"] != self.spot_id:
                raise StopProbe("Đổi ô hoặc mẫu cũ. Dừng nhập.")
            self._last_seq = row["seq"]
            if (not re.fullmatch(r"[0-9]{0,4}", row["text"])
                    or self._allowed is not None and row["text"] not in self._allowed):
                raise StopProbe("Giá trị ngoài danh sách thử.")
        self._record(data)
        if not data["active"] or data["errors"]:
            raise StopProbe("Mất nguồn hoặc lỗi đọc ô. Dừng nhập.")
        self._misses = 0 if data["fresh"] else self._misses + 1
        if self.spot_id is not None:
            if data["fresh"]:
                self._quiet = 0
            if self._misses >= self._max_misses and self._quiet < 3 and self.on_quiet is not None and self.on_quiet():
                self._misses, self._quiet = 0, self._quiet + 1
            if self._misses >= self._max_misses:
                raise StopProbe("Hộp Mua đã đóng hoặc ngừng vẽ. Dừng nhập.")
            return rows
        # Cùng một ô qua hai đợt liên tiếp, nằm trong vùng game, rồi mới cho phép đọc chữ.
        current = spot["id"] if spot and data["fresh"] else None
        if current is not None and current == self._candidate:
            self.center = spot_center(spot, self._pos)
            if not self._api.arm(current):
                raise StopProbe("Ô SL đổi trước khi đọc. Đã dừng.")
            self.spot_id = current
            self._misses = 0
            self._record({"accepted": current, "center_px": self.center})
        self._candidate = current
        return []

    def locate(self, wait, timeout=3.0):
        """Chờ hộp Mua mở ra và đúng một ô SL đứng yên. Chưa đọc chữ."""
        for _ in range(round(timeout / self.INTERVAL_S)):
            self.poll(opening=True)
            if self.spot_id is not None:
                return self.center
            wait(self.INTERVAL_S)
        raise StopProbe(missing_reason(self.data))

    @property
    def screen_center(self):
        return self.center[0] + self._pos.origin[0], self.center[1] + self._pos.origin[1]

    def contains(self, screen_point):
        left, top, right, bottom = spot_corners(self.data["spot"], self._pos)
        x, y = (a - b for a, b in zip(screen_point, self._pos.origin))
        return left <= x < right and top <= y < bottom

    def now(self, wait, pause=0.03):
        """(chữ trong ô, ô có tiêu điểm không) ở lần game vẽ SAU lời gọi này."""
        self.poll()
        while True:
            wait(pause)
            if rows := self.poll():
                return rows[-1]["text"], rows[-1]["focus"]

    def expect(self, value, wait, *, settle=2.0, polls=2):
        """Chờ các mẫu vẽ SAU lời gọi này bằng đúng `value` (None: bất kỳ) qua `polls` đợt liên tiếp.

        settle=0: kiểm lần cuối, giá trị khác một lần là dừng. Lớn hơn 0: cho game kịp nhận phím, nhưng đã
        đúng rồi mà đổi thì vẫn dừng.
        """
        self.poll()  # Bỏ mọi mẫu vẽ trước lúc này.
        values, good, last = [], 0, None
        for _ in range(max(round(settle / self.INTERVAL_S), self._max_misses)):
            wait(self.INTERVAL_S)
            rows = self.poll()
            if not rows:
                continue
            texts = [row["text"] for row in rows]
            values += [text for prior, text in zip([values[-1] if values else None, *texts], texts) if text != prior]
            current = texts[0] if len(set(texts)) == 1 else None
            if value is None:
                good = 0 if current is None else good + 1 if current == last else 1
            elif current == value:
                good += 1
            elif good or not settle:
                break
            last = current
            if good >= polls:
                return Reading(values, self._last_seq, rows[-1]["focus"])
        wanted = "một giá trị đứng yên" if value is None else repr(value)
        raise StopProbe(f"Frida đọc {values or 'không có mẫu mới'}, cần {wanted}")
