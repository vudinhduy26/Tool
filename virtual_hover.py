"""Rê ảo (thử nghiệm): hook GetCursorPos trong tiến trình game bằng Frida.

Khi bật, game đọc vị trí chuột do tool đặt thay cho chuột thật. Khi tắt, hết hạn,
gỡ hook hoặc tool thoát, game nhận lại kết quả thật của Windows.
"""
from __future__ import annotations

import atexit
import ctypes
import threading
from ctypes import wintypes
from typing import Callable, Optional

import win32process

FRIDA_INSTALL_HINT = "Cài bằng: python -m pip install -r requirements-hook.txt (Frida của Python 64-bit gắn được game 32-bit)."
HOOKED_FUNCTIONS = ("user32!GetCursorPos", "user32!GetActiveWindow", "user32!GetFocus",
                    "user32!GetAsyncKeyState", "user32!GetKeyState", "user32!GetCapture",
                    "user32!PeekMessageW (đếm)", "user32!DispatchMessageW (đếm)")
# Thông điệp chuột/kích hoạt được đếm khi game lấy ra (PeekMessageW) và dispatch tới cửa sổ game.
WATCHED_MESSAGES = {0x0006: "WM_ACTIVATE", 0x0007: "WM_SETFOCUS", 0x0008: "WM_KILLFOCUS", 0x001C: "WM_ACTIVATEAPP",
                    0x0020: "WM_SETCURSOR", 0x0021: "WM_MOUSEACTIVATE", 0x0086: "WM_NCACTIVATE",
                    0x0201: "WM_LBUTTONDOWN", 0x0202: "WM_LBUTTONUP", 0x0204: "WM_RBUTTONDOWN",
                    0x0205: "WM_RBUTTONUP", 0x020A: "WM_MOUSEWHEEL", 0x0100: "WM_KEYDOWN", 0x0102: "WM_CHAR"}
# Vị trí giả tự hết hạn nếu tool treo giữa chừng; mỗi lần rê ảo gia hạn lại.
DEFAULT_TTL_MS = 15000

# Chạy trong game. Mọi lỗi trong hook bị nuốt để không ảnh hưởng game; hook chỉ ghi đè
# kết quả sau khi hàm thật đã chạy xong, nên khi tắt chế độ game nhận đúng kết quả thật.
AGENT_SOURCE = r"""
'use strict';
const user32 = Process.getModuleByName('user32.dll');
const abi = Process.arch === 'ia32' ? 'stdcall' : 'default';
const clientToScreen = new NativeFunction(user32.getExportByName('ClientToScreen'), 'int', ['pointer', 'pointer'], abi);
const point = Memory.alloc(8);
const state = { enabled: false, hwnd: 0, x: 0, y: 0, expires: 0, hits: 0, focusHits: 0,
                last: null, errors: 0, lastError: '', expired: 0, down: {}, pressed: {}, keyHits: 0,
                captureHits: 0, buttonQueries: 0, asyncQueries: 0, stateQueries: 0, msgs: {} };
// Phím/nút đang nhấn giả: PostMessage không đổi trạng thái phím mà GetAsyncKeyState/GetKeyState trả về.
const MOUSE_BUTTONS = { 1: true, 2: true, 4: true, 5: true, 6: true };
// Giá trị SHORT như Windows trả, mở rộng dấu theo cỡ thanh ghi.
function shortPtr(v) {
  if (!(v & 0x8000)) return ptr(v);
  const low = ((v | 0xffff0000) >>> 0).toString(16);
  return Process.pointerSize === 4 ? ptr('0x' + low) : ptr('0xffffffff' + low);
}
// GetAsyncKeyState: bit 15 = đang nhấn, bit 0 = đã nhấn kể từ lần hỏi trước.
// GetKeyState: đang nhấn trả 0xFF80 (game có thể thử '& 0x8000', '< 0' hoặc '& 0x80').
const ASYNC_DOWN = shortPtr(0x8000);
const ASYNC_DOWN_NEW = shortPtr(0x8001);
const ASYNC_PRESSED = shortPtr(0x0001);
const STATE_DOWN = shortPtr(0xff80);

function active() {
  if (!state.enabled) return false;
  if (Date.now() > state.expires) {
    state.enabled = false;
    state.expired++;
    return false;
  }
  return true;
}

function fakeScreen() {
  point.writeS32(state.x);
  point.add(4).writeS32(state.y);
  if (!clientToScreen(ptr(state.hwnd), point)) return null;
  return [point.readS32(), point.add(4).readS32()];
}

function fail(error) {
  state.errors++;
  state.lastError = String(error);
}

Interceptor.attach(user32.getExportByName('GetCursorPos'), {
  onEnter(args) { this.out = args[0]; },
  onLeave(retval) {
    try {
      if (!active() || this.out.isNull()) return;
      const screen = fakeScreen();
      if (screen === null) return;
      this.out.writeS32(screen[0]);
      this.out.add(4).writeS32(screen[1]);
      retval.replace(1);
      state.hits++;
      state.last = screen;
    } catch (error) { fail(error); }
  }
});

for (const name of ['GetActiveWindow', 'GetFocus']) {
  Interceptor.attach(user32.getExportByName(name), {
    onLeave(retval) {
      try {
        if (!active()) return;
        retval.replace(ptr(state.hwnd));
        state.focusHits++;
      } catch (error) { fail(error); }
    }
  });
}

function fakeKeyState(retval, vk, isAsync) {
  if (!active()) return;
  if (MOUSE_BUTTONS[vk]) {
    state.buttonQueries++;
    if (isAsync) state.asyncQueries++; else state.stateQueries++;
  }
  if (state.down[vk]) {
    if (isAsync) {
      retval.replace(state.pressed[vk] ? ASYNC_DOWN_NEW : ASYNC_DOWN);
      delete state.pressed[vk];
    } else {
      retval.replace(STATE_DOWN);
    }
    state.keyHits++;
  } else if (isAsync && state.pressed[vk]) {
    // Nhấn rồi nhả xong giữa hai lần game hỏi: như Windows, chỉ còn bit 'đã nhấn'.
    retval.replace(ASYNC_PRESSED);
    delete state.pressed[vk];
    state.keyHits++;
  } else if (MOUSE_BUTTONS[vk]) {
    retval.replace(ptr(0));  // Nút chuột thật của người dùng (ở cửa sổ khác) không lọt vào game.
  }
}

for (const name of ['GetAsyncKeyState', 'GetKeyState']) {
  const isAsync = name === 'GetAsyncKeyState';
  Interceptor.attach(user32.getExportByName(name), {
    onEnter(args) { this.vk = args[0].toInt32() & 0xff; },
    onLeave(retval) {
      try { fakeKeyState(retval, this.vk, isAsync); } catch (error) { fail(error); }
    }
  });
}

Interceptor.attach(user32.getExportByName('GetCapture'), {
  onLeave(retval) {
    try {
      // Game ở nền nên SetCapture lúc nhấn giả không có tác dụng; báo game đang giữ chuột khi nút giả đang nhấn.
      if (!active() || !(state.down[1] || state.down[2])) return;
      retval.replace(ptr(state.hwnd));
      state.captureHits++;
    } catch (error) { fail(error); }
  }
});

// Chẩn đoán: game có thật sự lấy ra / dispatch thông điệp tool gửi không (chỉ đếm, không sửa gì).
const WATCHED = { %WATCHED% };
const MSG_OFFSET = Process.pointerSize;  // MSG { HWND hwnd; UINT message; ... }
function countMessage(kind, msgPtr) {
  if (msgPtr.isNull() || state.hwnd === 0) return;
  if (msgPtr.readPointer().toInt32() !== state.hwnd) return;
  const message = msgPtr.add(MSG_OFFSET).readU32();
  if (!WATCHED[message]) return;
  const key = kind + ':' + message;
  state.msgs[key] = (state.msgs[key] || 0) + 1;
}
Interceptor.attach(user32.getExportByName('PeekMessageW'), {
  onEnter(args) { this.msg = args[0]; this.remove = args[4].toInt32() & 1; },
  onLeave(retval) {
    try { if (retval.toInt32() !== 0 && this.remove) countMessage('peek', this.msg); } catch (error) { fail(error); }
  }
});
Interceptor.attach(user32.getExportByName('DispatchMessageW'), {
  onEnter(args) { try { countMessage('dispatch', args[0]); } catch (error) { fail(error); } }
});

rpc.exports = {
  setFake(hwnd, x, y, ttl) {
    state.hwnd = hwnd; state.x = x; state.y = y;
    const screen = fakeScreen();
    if (screen === null) throw new Error('ClientToScreen thất bại cho HWND=' + hwnd);
    state.expires = Date.now() + ttl;
    state.enabled = true;
    return screen;
  },
  setKey(vk, down) {
    if (down) {
      state.down[vk & 0xff] = true;
      state.pressed[vk & 0xff] = true;
    } else {
      delete state.down[vk & 0xff];
    }
    return true;
  },
  clear() { state.enabled = false; state.down = {}; state.pressed = {}; return true; },
  stats() {
    return { enabled: active(), hits: state.hits, focusHits: state.focusHits, last: state.last,
             errors: state.errors, lastError: state.lastError, expired: state.expired,
             keyHits: state.keyHits, captureHits: state.captureHits, buttonQueries: state.buttonQueries,
             asyncQueries: state.asyncQueries, stateQueries: state.stateQueries,
             msgs: state.msgs };
  }
};
"""


AGENT_SOURCE = AGENT_SOURCE.replace("%WATCHED%", ", ".join(f"{code}: true" for code in WATCHED_MESSAGES))


def describe_messages(msgs: dict | None) -> str:
    """'peek WM_LBUTTONDOWN×1, dispatch WM_LBUTTONDOWN×1' từ bộ đếm của hook; rỗng nếu chưa có."""
    parts = []
    for key, count in sorted((msgs or {}).items()):
        kind, _, code = str(key).partition(":")
        name = WATCHED_MESSAGES.get(int(code), hex(int(code))) if code.isdigit() else key
        parts.append(f"{kind} {name}×{count}")
    return ", ".join(parts)


def message_delta(before: dict | None, after: dict | None) -> dict:
    before = before or {}
    return {k: v - before.get(k, 0) for k, v in (after or {}).items() if v - before.get(k, 0) > 0}


class VirtualHoverError(RuntimeError):
    pass


def load_frida():
    try:
        import frida
    except ImportError as exc:
        raise VirtualHoverError(f"Chưa cài Frida. {FRIDA_INSTALL_HINT}") from exc
    return frida


def frida_problem() -> str:
    try:
        load_frida()
    except VirtualHoverError as exc:
        return str(exc)
    return ""


def window_pid(hwnd: int) -> int:
    _thread, pid = win32process.GetWindowThreadProcessId(int(hwnd))
    if pid <= 0:
        raise VirtualHoverError(f"Không lấy được PID của HWND={hwnd}.")
    return pid


def process_description(pid: int) -> str:
    """Đường dẫn exe và kiến trúc, chỉ để ghi log; không đọc bộ nhớ game."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return f"PID={pid}"
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        path = buffer.value if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)) else "?"
        wow64 = wintypes.BOOL()
        arch = "32-bit" if kernel32.IsWow64Process(handle, ctypes.byref(wow64)) and wow64.value else "64-bit"
        return f"PID={pid} ({path}, {arch})"
    finally:
        kernel32.CloseHandle(handle)


def default_client_point(hwnd: int, point: tuple[int, int]) -> tuple[int, int]:
    from win_input import hover_client_point
    return hover_client_point(hwnd, point)


def default_send_move(hwnd: int, point: tuple[int, int]):
    from win_input import send_weapon_hover
    return send_weapon_hover(hwnd, *point, queued=True)


class VirtualHoverHook:
    """Một phiên hook trong game. Gắn khi chạy/test rê ảo, gỡ khi xong, dừng hoặc thoát."""

    def __init__(self, log: Callable[[str], None], *, frida_loader=load_frida,
                 client_point=default_client_point, send_move=default_send_move,
                 describe=process_description, pid_of=window_pid, ttl_ms: int = DEFAULT_TTL_MS):
        self._log = log
        self._frida_loader = frida_loader
        self._client_point = client_point
        self._send_move = send_move
        self._describe = describe
        self._pid_of = pid_of
        self._ttl_ms = int(ttl_ms)
        self._lock = threading.RLock()
        self._session = None
        self._script = None
        self._pid: Optional[int] = None
        self._hwnd: Optional[int] = None
        atexit.register(self.detach, "Tool thoát.")

    @property
    def attached(self) -> bool:
        return self._script is not None

    @property
    def pid(self) -> Optional[int]:
        return self._pid

    def _api(self):
        script = self._script
        if script is None:
            raise VirtualHoverError("Rê ảo chưa gắn vào game hoặc đã bị gỡ.")
        return getattr(script, "exports_sync", None) or script.exports

    def attach(self, hwnd: int) -> str:
        pid = self._pid_of(hwnd)
        with self._lock:
            if self._script is not None and self._pid == pid:
                self._hwnd = int(hwnd)
                return f"Rê ảo đã gắn sẵn {self._describe(pid)}."
        self.detach("Đổi cửa sổ game.")
        frida = self._frida_loader()
        session = script = None
        try:
            session = frida.attach(pid)
            script = session.create_script(AGENT_SOURCE)
            script.on("message", self._on_message)
            script.load()
            session.on("detached", lambda reason, *rest: self._on_detached(session, reason, *rest))
        except Exception as exc:
            for cleanup in (getattr(script, "unload", None), getattr(session, "detach", None)):
                if cleanup is not None:
                    try:
                        cleanup()
                    except Exception:
                        pass
            raise VirtualHoverError(
                f"Gắn hook vào {self._describe(pid)} thất bại: {type(exc).__name__}: {exc}. "
                "Có thể thiếu quyền Admin, game đã đóng, hoặc bị phần mềm bảo vệ của game chặn. "
                "Giữ kiểu rê cũ."
            ) from exc
        with self._lock:
            self._session, self._script, self._pid, self._hwnd = session, script, pid, int(hwnd)
        message = f"Rê ảo: đã gắn vào {self._describe(pid)}, hook {', '.join(HOOKED_FUNCTIONS)}."
        self._log(message)
        return message

    def point(self, hwnd: int, screen_point: tuple[int, int]) -> tuple[tuple[int, int], tuple[int, int]]:
        """Đặt vị trí giả cho game; trả (client game, tọa độ màn hình GetCursorPos sẽ trả)."""
        client = self._client_point(hwnd, screen_point)
        with self._lock:
            if self._hwnd is not None and int(hwnd) != self._hwnd:
                raise VirtualHoverError(f"Rê ảo đang gắn HWND={self._hwnd}, không phải HWND={hwnd}.")
            try:
                fake = self._api().set_fake(int(hwnd), int(client[0]), int(client[1]), self._ttl_ms)
            except VirtualHoverError:
                raise
            except Exception as exc:
                raise VirtualHoverError(f"Không đặt được vị trí rê ảo: {exc}") from exc
        return tuple(client), (int(fake[0]), int(fake[1]))

    def hover(self, hwnd: int, screen_point: tuple[int, int]) -> str:
        """Game đọc vị trí giả tại điểm rê, kèm WM_MOUSEMOVE cùng điểm."""
        client, fake = self.point(hwnd, screen_point)
        receiver, message_point = self._send_move(hwnd, screen_point)
        stats = self.stats()
        return (f"Rê ảo: điểm tool={tuple(screen_point)}, client game={client}, GetCursorPos trả={fake}, "
                f"WM_MOUSEMOVE HWND={receiver} client={message_point}; "
                f"game đã gọi GetCursorPos giả {stats.get('hits', 0)} lần, lần cuối={stats.get('last')}.")

    def set_key(self, vk: int, down: bool) -> None:
        """Game đọc phím/nút vk là đang nhấn (down=True) qua GetAsyncKeyState/GetKeyState cho tới khi nhả."""
        with self._lock:
            try:
                self._api().set_key(int(vk), bool(down))
            except VirtualHoverError:
                raise
            except Exception as exc:
                raise VirtualHoverError(f"Không đặt được trạng thái phím giả VK=0x{int(vk):02X}: {exc}") from exc

    def release(self) -> None:
        """Trả game về chuột thật nhưng vẫn giữ hook."""
        with self._lock:
            if self._script is None:
                return
            try:
                self._api().clear()
            except Exception as exc:
                self._log(f"Rê ảo: tắt vị trí giả lỗi: {exc}")

    def stats(self) -> dict:
        with self._lock:
            try:
                return dict(self._api().stats())
            except Exception:
                return {}

    def detach(self, reason: str = "") -> str:
        with self._lock:
            session, script, pid = self._session, self._script, self._pid
            self._session = self._script = self._pid = self._hwnd = None
        if script is None and session is None:
            return ""
        # Gỡ ngoài khóa: Frida có thể gọi _on_detached từ luồng riêng trong lúc tách phiên.
        stats = {}
        problems = []
        try:
            api = getattr(script, "exports_sync", None) or script.exports
            api.clear()
            stats = dict(api.stats())
        except Exception as exc:
            problems.append(f"tắt vị trí giả: {exc}")
        for name, action in (("gỡ script", getattr(script, "unload", None)),
                             ("tách phiên", getattr(session, "detach", None))):
            if action is None:
                continue
            try:
                action()
            except Exception as exc:
                problems.append(f"{name}: {exc}")
        why = f" ({reason})" if reason else ""
        hook_error = stats.get("lastError")
        message = (f"Rê ảo: đã gỡ hook khỏi PID={pid}{why}; GetCursorPos giả {stats.get('hits', 0)} lần, "
                   f"lần cuối={stats.get('last')}, phím/nút giả {stats.get('keyHits', 0)} lần "
                   f"(game hỏi nút chuột {stats.get('buttonQueries', 0)} lần: GetAsyncKeyState "
                   f"{stats.get('asyncQueries', 0)}, GetKeyState {stats.get('stateQueries', 0)}), "
                   f"GetCapture giả {stats.get('captureHits', 0)} lần, "
                   f"thông điệp game nhận: {describe_messages(stats.get('msgs')) or 'không có'}, "
                   f"lỗi trong hook={stats.get('errors', 0)}"
                   + (f" ({hook_error})" if hook_error else "") + ".")
        if problems:
            # Frida tự hoàn tác hook khi phiên kết thúc; chỉ báo lại cho rõ.
            message += " Cảnh báo khi gỡ: " + "; ".join(problems) + "."
        try:
            self._log(message)
        except Exception:
            pass
        return message

    def _on_message(self, message, _data) -> None:
        if message.get("type") == "error":
            self._log(f"Rê ảo: lỗi script trong game: {message.get('description')}")

    def _on_detached(self, session, reason, *_args) -> None:
        with self._lock:
            if self._session is not session:
                return  # Phiên cũ hoặc do chính tool gỡ.
            pid = self._pid
            self._session = self._script = self._pid = self._hwnd = None
        self._log(f"Rê ảo: mất kết nối hook với PID={pid} ({reason}). Hãy chạy lại; tạm dùng kiểu rê cũ.")
