"""Phiên Frida trong game: mỗi người dùng một phiên, hoặc một phiên dùng chung cho mỗi PID.

Mỗi lần gắn rồi gỡ giữ lại khoảng 4 MB địa chỉ của game 32-bit tới khi đóng game, nhiều lượt F7 thì không gắn được
nữa. SHARED giữ một phiên cho mỗi PID giữa các lượt; script (và hook) vẫn được gỡ sau mỗi lượt.
"""
from __future__ import annotations

import atexit
import ctypes
import threading
from ctypes import wintypes

import win32api


class _Region(ctypes.Structure):
    _fields_ = [("base", ctypes.c_uint64), ("allocation", ctypes.c_uint64), ("allocation_protect", wintypes.DWORD),
                ("pad1", wintypes.DWORD), ("size", ctypes.c_uint64), ("state", wintypes.DWORD),
                ("protect", wintypes.DWORD), ("type", wintypes.DWORD), ("pad2", wintypes.DWORD)]


# Frida chỉ gắn được khi 2 GB địa chỉ thấp còn một khoảng liền chừng 1 MB. Hết phần thấp thì báo "unable to allocate target
# memory" dù 2 GB trên còn trống nguyên (dựng lại 23/12/2026 trên tiến trình 32-bit phụ). Một lần gắn chiếm khoảng 80 MB.
LOW_END = 0x7FFE0000
LOW_HOLE_MB, LOW_TOTAL_MB = 8, 100
SPACE_REPORT_S = 600


def free_space_mb(pid, end_at=0xFFFF0000):
    """(khoảng liền lớn nhất, tổng) địa chỉ trống dưới `end_at`, tính bằng MB. Chỉ hỏi bản đồ vùng nhớ, không đọc nội dung.

    None nếu Windows không cho hỏi.
    """
    query = ctypes.windll.kernel32.VirtualQueryEx
    query.argtypes = (wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(_Region), ctypes.c_size_t)
    query.restype = ctypes.c_size_t
    try:
        handle = win32api.OpenProcess(0x400, False, pid)  # PROCESS_QUERY_INFORMATION
    except Exception:
        return None
    try:
        address, best, total, region = 0x10000, 0, 0, _Region()
        while address < end_at and query(int(handle), address, ctypes.byref(region), ctypes.sizeof(region)):
            end = min(region.base + region.size, end_at)
            if region.state == 0x10000:  # MEM_FREE, cấp phát theo bội số 64 KB
                best = max(best, end - (address + 0xFFFF & ~0xFFFF))
                total += end - address
            if end <= address:
                break
            address = end
        return (round(best / 2**20, 1), round(total / 2**20, 1)) if total else None
    finally:
        handle.Close()


def low_space_note(pid) -> str:
    """'phần thấp còn …' để ghi log quanh mỗi lần gắn; rỗng nếu Windows không cho hỏi."""
    space = free_space_mb(pid, LOW_END)
    return f"2 GB thấp của game còn trống {space[1]:.0f} MB, khoảng liền lớn nhất {space[0]:.1f} MB" if space else ""


def low_space_warning(pid) -> str:
    space = free_space_mb(pid, LOW_END)
    if space is None or space[0] >= LOW_HOLE_MB and space[1] >= LOW_TOTAL_MB:
        return ""
    return "⚠ Game sắp hết vùng nhớ thấp: lần gắn Frida sau có thể thất bại. Nên khởi động lại game khi tiện."


def attach_hint(exc: BaseException) -> str:
    """Gợi ý cách xử lý cho lỗi gắn đã gặp trên game thật."""
    # Sau một lần thiếu nhớ, Frida báo các lần sau trong cùng tool bằng lỗi "refused to load frida-agent".
    if any(text in str(exc) for text in ("allocate target memory", "refused to load frida-agent")):
        return (" Có thể game 32-bit không còn đủ vùng nhớ trống để nạp Frida (thường sau nhiều giờ chơi và nhiều lần "
                "gắn/gỡ hook). Hãy khởi động lại game rồi thử lại.")
    if "sandboxed process" in str(exc):
        return (" Game đang bị một chương trình như Sandboxie giới hạn quyền. Hãy chạy KiemTraSandbox.bat cạnh tool rồi gửi file "
                "kết quả về.")
    return ""


class OwnSession:
    """Mỗi lần gắn là một phiên riêng, gỡ là đóng phiên."""

    def acquire(self, frida, pid, _log):
        return frida.attach(pid)

    def watch(self, session, handler):
        session.on("detached", handler)

    def release(self, session, _handler=None, *, clean=True):
        session.detach()


class _Entry:
    def __init__(self, session):
        self.session, self.users, self.watchers, self.closed = session, 0, [], threading.Event()


class SharedSessions:
    """Một phiên cho mỗi PID. Người dùng cuối trả phiên thì phiên vẫn mở, trong game không còn script nào."""

    def __init__(self):
        # Không giữ _lock khi gọi Frida: luồng báo sự kiện của Frida cũng cần khóa này.
        self._lock, self._attaching = threading.Lock(), threading.Lock()
        self._entries = {}

    def acquire(self, frida, pid, log):
        with self._attaching:
            with self._lock:
                entry = self._entries.get(pid)
                if entry is not None and not entry.session.is_detached:
                    entry.users += 1
                    return entry.session
                old = [p for p, e in self._entries.items() if p == pid or not e.users]
                old = [self._entries.pop(p) for p in old]
            for stale in old:  # Đổi cửa sổ game: không để phiên thừa ở game cũ.
                self._close(stale)
            space = free_space_mb(pid)
            before = low_space_note(pid)
            if before:
                log(f"Frida: trước khi gắn vào PID={pid}, {before}.")  # Ghi trước: gắn lỗi thì vẫn biết vì sao.
            session = frida.attach(pid)
            entry = _Entry(session)
            try:
                session.on("detached", lambda reason, *_rest: self._lost(entry, reason))
            except BaseException:
                session.detach()
                raise
            entry.users = 1
            with self._lock:
                self._entries[pid] = entry
        room = f"; game còn trống {space[1]:.0f} MB, khoảng liền lớn nhất {space[0]:.0f} MB" if space else ""
        log(f"Frida: mở phiên dùng chung cho PID={pid}, giữ tới khi đóng tool hoặc đóng game{room}.")
        if before:
            log(f"Frida: sau khi gắn, {low_space_note(pid)}.")
            if warning := low_space_warning(pid):
                log(warning)
            threading.Thread(target=self._report_space, args=(entry, pid, log), daemon=True).start()
        return session

    @staticmethod
    def _report_space(entry, pid, log):
        """Lượt F7/F9 dài: định kỳ ghi chỗ trống của game, để thấy game cạn dần trước khi nó lỗi."""
        warned = ""
        while not entry.closed.wait(SPACE_REPORT_S):
            if entry.session.is_detached or not (note := low_space_note(pid)):
                return
            log(f"Frida: PID={pid} đang mở phiên, {note}.")
            warning = low_space_warning(pid)
            if warning and not warned:
                log(warning)
            warned = warning

    def watch(self, session, handler):
        with self._lock:
            entry = self._find(session)
            if entry is not None and not session.is_detached:
                entry.watchers.append(handler)
                return
        raise RuntimeError("phiên Frida vừa bị ngắt")

    def release(self, session, handler=None, *, clean=True):
        """clean=False: gỡ script lỗi nên đóng hẳn phiên để chắc chắn không còn hook."""
        with self._lock:
            entry = self._find(session)
            if entry is None:
                return  # Phiên đã đứt, hook mất theo.
            if handler in entry.watchers:
                entry.watchers.remove(handler)
            entry.users -= 1
            if clean:
                return
            self._entries = {p: e for p, e in self._entries.items() if e is not entry}
        self._close(entry, quiet=False)

    def close(self):
        with self._lock:
            entries, self._entries = list(self._entries.values()), {}
        for entry in entries:
            self._close(entry)

    def _find(self, session):
        return next((e for e in self._entries.values() if e.session is session), None)

    def _close(self, entry, *, quiet=True):
        entry.closed.set()
        try:
            entry.session.detach()
        except Exception:
            if not quiet:
                raise
        finally:
            self._lost(entry, "application-requested")  # Người dùng khác của phiên này phải dừng.

    def _lost(self, entry, reason):
        with self._lock:
            self._entries = {p: e for p, e in self._entries.items() if e is not entry}
            watchers, entry.watchers = entry.watchers, []
        for handler in watchers:
            handler(reason)


SHARED = SharedSessions()
atexit.register(SHARED.close)
