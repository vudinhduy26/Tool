"""Chọn đúng game (PID xajh.exe) khi mở nhiều cửa sổ game.

Mỗi GameTarget gói trạng thái của một game: PID, đường dẫn exe, cách tìm HWND và khóa phiên hook/WGC.
Hiện tool dùng một GameTarget chung cho cả 3 tab; chạy nhiều game song song sau này chỉ cần tạo thêm
GameTarget và gắn mỗi phiên chạy vào một đối tượng.
"""
from __future__ import annotations

import ctypes
import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

import win32gui
import win32process

from config import APP_DIR

GAME_TARGET_PATH = APP_DIR / "game_target.json"
GAME_EXE = "xajh.exe"


@dataclass(frozen=True)
class GameProcess:
    pid: int
    exe: str
    hwnd: int
    title: str
    size: tuple[int, int]

    def label(self) -> str:
        return f"PID {self.pid} | {self.title} | {self.exe}"


def window_pid(hwnd: int) -> int:
    try:
        return int(win32process.GetWindowThreadProcessId(int(hwnd))[1])
    except Exception:
        return 0


def process_path(pid: int) -> str:
    """Đường dẫn đầy đủ của exe; rỗng nếu tiến trình đã thoát hoặc không đọc được."""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        size = ctypes.c_ulong(len(buf))
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
    finally:
        kernel32.CloseHandle(handle)
    return ""


def _visible_windows() -> List[tuple[int, str]]:
    from win_input import list_visible_windows
    return list_visible_windows()


def _client_size(hwnd: int) -> tuple[int, int]:
    try:
        _l, _t, w, h = win32gui.GetClientRect(int(hwnd))
        return int(w), int(h)
    except Exception:
        return 0, 0


def list_game_processes(*, windows: Callable[[], List[tuple[int, str]]] = _visible_windows,
                        pid_of: Callable[[int], int] = window_pid, path_of: Callable[[int], str] = process_path,
                        size_of: Callable[[int], tuple[int, int]] = _client_size) -> List[GameProcess]:
    """Mỗi tiến trình xajh.exe đang có cửa sổ hiển thị, kèm cửa sổ chính (client lớn nhất)."""
    best: dict[int, GameProcess] = {}
    paths: dict[int, str] = {}
    for hwnd, title in windows():
        pid = pid_of(hwnd)
        if not pid:
            continue
        if pid not in paths:
            paths[pid] = path_of(pid)
        exe = paths[pid]
        if Path(exe).name.lower() != GAME_EXE:
            continue
        size = size_of(hwnd)
        current = best.get(pid)
        if current is None or size[0] * size[1] > current.size[0] * current.size[1]:
            best[pid] = GameProcess(pid, exe, int(hwnd), title, size)
    return sorted(best.values(), key=lambda g: g.pid)


class GameTarget:
    """Một game cụ thể. pid=None và exe rỗng: tự dò game như trước."""

    def __init__(self, pid: Optional[int] = None, exe: str = "", *, path: Path = GAME_TARGET_PATH,
                 processes: Callable[[], List[GameProcess]] = list_game_processes,
                 auto_detect: Optional[Callable[[], Optional[int]]] = None):
        self.pid = int(pid) if pid else None
        self.exe = str(exe or "")
        self._path = path
        self._processes = processes
        self._auto_detect = auto_detect
        # Mỗi game một phiên hook + WGC tại một thời điểm (Túi B và Tứ Linh dùng chung game này).
        self.session_lock = threading.Lock()

    @property
    def selected(self) -> bool:
        return self.pid is not None or bool(self.exe)

    @classmethod
    def load(cls, path: Path = GAME_TARGET_PATH, **kwargs) -> "GameTarget":
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = {}
        pid = raw.get("pid") if isinstance(raw, dict) else None
        exe = raw.get("exe", "") if isinstance(raw, dict) else ""
        return cls(int(pid) if isinstance(pid, int) and pid > 0 else None, str(exe or ""), path=path, **kwargs)

    def save(self) -> None:
        self._path.write_text(json.dumps({"pid": self.pid, "exe": self.exe}, ensure_ascii=False, indent=2),
                              encoding="utf-8")

    def select(self, game: Optional[GameProcess]) -> None:
        """Chọn một game (None = tự dò như cũ) và lưu lại."""
        self.pid, self.exe = (game.pid, game.exe) if game else (None, "")
        self.save()

    def find(self) -> Optional[GameProcess]:
        """Game đang chọn: đúng PID; nếu PID đã thoát (mở lại game) thì game có cùng đường dẫn exe, chỉ khi duy nhất."""
        games = self._processes()
        if self.pid is not None:
            for game in games:
                # Windows dùng lại PID: PID cũ giờ có thể là game ở thư mục khác (nhân vật khác) → không nhận.
                if game.pid == self.pid and (not self.exe or game.exe.lower() == self.exe.lower()):
                    return game
        if self.exe:
            same_exe = [g for g in games if g.exe.lower() == self.exe.lower()]
            if len(same_exe) == 1:
                self.pid = same_exe[0].pid  # Game mở lại: nhận PID mới (chỉ trong bộ nhớ).
                return same_exe[0]
        return None

    def resolve_hwnd(self) -> Optional[int]:
        """HWND của game đang chọn. Đã chọn mà không thấy thì trả None, không bao giờ lấy game khác."""
        if not self.selected:
            return self._auto_detect() if self._auto_detect else None
        game = self.find()
        return game.hwnd if game else None

    def describe(self) -> str:
        if not self.selected:
            return "Tự dò game (xajh.exe đầu tiên)"
        game = self.find()
        if game is None:
            return f"KHÔNG thấy game PID {self.pid or '?'} ({self.exe or 'không rõ đường dẫn'})"
        return f"PID {game.pid} | HWND {game.hwnd} | {game.exe}"
