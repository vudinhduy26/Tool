"""Phiên Frida của bản dò chỉ đọc: ghi từng bước, thử gắn lại có giới hạn, và chỉ báo đã gỡ khi đúng sự thật.

F7 KHÔNG dùng tệp này: ở đó gắn lỗi là dừng, không thử lại.
"""
from __future__ import annotations

import time
from pathlib import Path

from frida_session import free_space_mb
from virtual_hover import load_frida

# Chờ trước mỗi lần gắn lại. Log 22/12: gắn lỗi lúc 11:53:27 và 12:23:31, gắn được lúc 11:53:45 và 12:23:37.
RETRY_WAITS = (3, 6, 10)


def is_low_memory(exc):
    """Game 32-bit không còn đủ địa chỉ trống để nạp Frida. Chưa có script hay hook nào trong game.

    Đo trên cmd.exe 32-bit tự tạo (Frida 17.32.1): khoảng liền lớn nhất 24 MB là lỗi; 30 MB gắn được khi tổng
    trống 131 MB nhưng lỗi khi tổng chỉ 44 MB. Mỗi lượt gắn rồi gỡ giữ lại khoảng 4 MB tới khi đóng game.
    """
    return type(exc).__name__ == "TransportError" and "allocate target memory" in str(exc).lower()


def describe_error(exc):
    """Loại và nội dung lỗi, bỏ thư mục người dùng."""
    return f"{type(exc).__name__}: {exc}".replace(str(Path.home()), "~")


class FridaLink:
    """`with FridaLink(...) as session`. Sau khi thoát, status() nói đúng tình trạng hook."""

    def __init__(self, pid, record, *, check=lambda: None, wait=time.sleep, say=print):
        self.pid, self._record, self._check, self._wait, self._say = pid, record, check, wait, say
        self._start = time.monotonic()
        self.step, self.session, self.reason, self.problems = "chưa bắt đầu", None, None, []
        self._closing = self._closed = False
        self.low_memory = False
        self.failed_at = None  # Bước đang làm khi lỗi; None nếu lỗi ngay lúc gắn.

    def trace(self, row):
        """Ghi một dòng log; {"step": ...} đồng thời là bước đang làm."""
        self.step = row.get("step", self.step)
        self._record({"ms": round((time.monotonic() - self._start) * 1000)} | row)

    def __enter__(self):
        frida = load_frida()
        for attempt in range(1, len(RETRY_WAITS) + 2):
            free = free_space_mb(self.pid)
            self.trace({"step": "attach", "attempt": attempt, "free_mb": free})
            try:
                self.session = frida.attach(self.pid)
                break
            except Exception as exc:
                self.trace({"error": describe_error(exc), "at": "attach", "attempt": attempt})
                # Sau một lần thiếu nhớ, Frida báo các lần sau trong cùng tiến trình bằng lỗi này.
                again = self.low_memory and type(exc).__name__ == "ProcessNotRespondingError"
                self.low_memory = is_low_memory(exc) or again
                if not self.low_memory or attempt > len(RETRY_WAITS):
                    raise
                pause = RETRY_WAITS[attempt - 1]
                size = f" (liền nhất {free[0]:.0f} MB, tổng {free[1]:.0f} MB)" if free else ""
                self._say(f"Game đang thiếu vùng nhớ trống để gắn Frida{size}. "
                          f"Thử lại {attempt}/{len(RETRY_WAITS)} sau {pause} giây...")
                self._wait(pause)
                self._check()  # Đúng game và cửa sổ cũ thì mới gắn lại.
        try:
            self.session.on("detached", self._on_detached)
        except BaseException:
            self.close()
            raise
        return self.session

    def __exit__(self, kind, exc, _trace):
        if exc is not None:
            self.failed_at = self.step
            self.trace({"error": describe_error(exc), "at": self.step})
        self.close()

    def _on_detached(self, reason, *rest):
        if not self._closing:
            self.reason = str(reason)
        crash = next((str(getattr(r, "summary", r)) for r in rest if r is not None), None)
        self._record({"detached": str(reason), "crash": crash, "expected": self._closing})

    def close(self):
        if self.session is None or self._closing:
            return
        self._closing = True
        self.trace({"step": "detach"})
        try:
            self.session.detach()
            self._closed = bool(self.session.is_detached)
        except Exception as exc:
            self.problems.append(describe_error(exc))
        self.trace({"step": "xong", "detached_ok": self._closed, "reason": self.reason, "problems": self.problems})

    def status(self):
        if self.session is None:
            return "Chưa gắn được vào game nên bản dò chưa đặt hook nào."
        if self.reason == "process-terminated":
            return "Game đã đóng trong lúc dò, hook mất theo game."
        if self.reason is None and self._closed:
            return "Hook đã gỡ."
        why = "; ".join(filter(None, [self.reason, *self.problems])) or "phiên chưa đóng"
        return (f"⚠ KHÔNG xác nhận được hook đã gỡ ({why}). Trước khi dùng tool auto, hãy khởi động lại game.")
