"""CPU của cả máy và của game trong một khoảng ngắn, chỉ để ghi log vì sao game khựng. Chỉ hỏi Windows, không đọc gì trong game."""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from typing import NamedTuple, Optional

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_api = ctypes.WinDLL("kernel32", use_last_error=True)
_api.OpenProcess.argtypes, _api.OpenProcess.restype = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE
_api.CloseHandle.argtypes = (wintypes.HANDLE,)
_TIMES = ctypes.POINTER(wintypes.FILETIME)
_api.GetSystemTimes.argtypes = (_TIMES,) * 3
_api.GetProcessTimes.argtypes = (wintypes.HANDLE, *(_TIMES,) * 4)


class Load(NamedTuple):
    at: float       # Giây, chỉ để trừ nhau.
    idle: float     # Các số dưới: giây CPU cộng dồn.
    total: float
    game: float


def _seconds(t: wintypes.FILETIME) -> float:
    return ((t.dwHighDateTime << 32) + t.dwLowDateTime) / 1e7


def sample(pid: int) -> Optional[Load]:
    """None nếu Windows không cho hỏi."""
    idle, kernel, user, made, ended, game_kernel, game_user = (wintypes.FILETIME() for _ in range(7))
    handle = _api.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return None
    try:
        if not (_api.GetSystemTimes(*map(ctypes.byref, (idle, kernel, user))) and _api.GetProcessTimes(
                handle, *map(ctypes.byref, (made, ended, game_kernel, game_user)))):
            return None
    finally:
        _api.CloseHandle(handle)
    # Giờ 'kernel' của Windows đã gồm cả lúc rảnh.
    return Load(time.perf_counter(), _seconds(idle), _seconds(kernel) + _seconds(user), _seconds(game_kernel) + _seconds(game_user))


def describe(before: Optional[Load], after: Optional[Load]) -> str:
    """'trong 1.0 s đó CPU cả máy 97%, game dùng 12% một nhân'; rỗng nếu không đo được."""
    if before is None or after is None or after.at <= before.at or after.total <= before.total:
        return ""
    took = after.at - before.at
    busy = 100 * (1 - (after.idle - before.idle) / (after.total - before.total))
    return f"trong {took:.1f} s đó CPU cả máy {busy:.0f}%, game dùng {100 * (after.game - before.game) / took:.0f}% một nhân"
