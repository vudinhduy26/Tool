"""Chọn đúng game (PID xajh.exe) khi mở nhiều cửa sổ game.

Mỗi GameTarget gói trạng thái của một game: PID, đường dẫn exe, cách tìm HWND và khóa phiên hook/WGC.
Hiện tool dùng một GameTarget chung cho cả 3 tab; chạy nhiều game song song sau này chỉ cần tạo thêm
GameTarget và gắn mỗi phiên chạy vào một đối tượng.
"""
from __future__ import annotations

import ctypes
import json
import threading
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

import win32gui
import win32process

from config import APP_DIR
from quantity_source import CLASS
from sandboxie import UNKNOWN, box_of, split_class, tool_is_boxed

GAME_TARGET_PATH = APP_DIR / "game_target.json"
GAME_EXE = "xajh.exe"


@dataclass(frozen=True)
class GameProcess:
    pid: int
    exe: str
    hwnd: int
    title: str
    size: tuple[int, int]
    box: str = ""  # Tên hộp Sandboxie; rỗng nếu game chạy ngoài hộp.

    def label(self) -> str:
        return f"PID {self.pid}{box_note(self.box)} | {self.title} | {self.exe}"


def box_note(box: str) -> str:
    return "" if not box else " (Sandboxie, không rõ tên hộp)" if box == UNKNOWN else f" (hộp Sandboxie {box})"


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


def _window_class(hwnd: int) -> str:
    try:
        return win32gui.GetClassName(int(hwnd))
    except Exception:
        return ""


def list_game_processes(*, windows: Callable[[], List[tuple[int, str]]] = _visible_windows,
                        pid_of: Callable[[int], int] = window_pid, path_of: Callable[[int], str] = process_path,
                        size_of: Callable[[int], tuple[int, int]] = _client_size,
                        class_of: Callable[[int], str] = _window_class) -> List[GameProcess]:
    """Mỗi tiến trình xajh.exe đang có cửa sổ hiển thị, kèm cửa sổ chính (client lớn nhất) và hộp Sandboxie của nó."""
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
            best[pid] = GameProcess(pid, exe, int(hwnd), title, size, box_of(class_of(hwnd), title))
    return sorted(best.values(), key=lambda g: g.pid)


class _ProcessEntry(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD), ("heap", ctypes.c_size_t),
                ("module", wintypes.DWORD), ("threads", wintypes.DWORD), ("parent", wintypes.DWORD),
                ("priority", wintypes.LONG), ("flags", wintypes.DWORD), ("exe", wintypes.WCHAR * 260)]


def running_pids(name: str = GAME_EXE) -> List[int]:
    """PID của mọi tiến trình tên `name`, kể cả tiến trình Windows không cho mở hoặc chưa có cửa sổ."""
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for call in (kernel32.Process32FirstW, kernel32.Process32NextW):
        call.argtypes = (wintypes.HANDLE, ctypes.POINTER(_ProcessEntry))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if snapshot in (None, wintypes.HANDLE(-1).value):
        return []
    try:
        entry, found = _ProcessEntry(size=ctypes.sizeof(_ProcessEntry)), []
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            if entry.exe.lower() == name:
                found.append(int(entry.pid))
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return sorted(found)
    finally:
        kernel32.CloseHandle(snapshot)


def all_windows() -> List[tuple[int, str, str, bool]]:
    """(hwnd, tiêu đề, lớp, đang hiện) của mọi cửa sổ gốc, kể cả cửa sổ không có tiêu đề."""
    handles: List[int] = []
    try:
        win32gui.EnumWindows(lambda hwnd, _: handles.append(hwnd) or True, None)
    except Exception:
        pass
    found = []
    for hwnd in handles:
        try:
            found.append((hwnd, win32gui.GetWindowText(hwnd).strip(), win32gui.GetClassName(hwnd),
                          bool(win32gui.IsWindowVisible(hwnd))))
        except Exception:
            continue  # Cửa sổ vừa đóng.
    return found


def game_problems(games=None, *, windows=all_windows, running=running_pids, pid_of=window_pid, path_of=process_path,
                  boxed=tool_is_boxed) -> dict[int, str]:
    """Vì sao một tiến trình trông như game lại không có trong danh sách: {PID: lý do}. Khóa 0 là chuyện của chính tool."""
    listed = {g.pid for g in (list_game_processes() if games is None else games)}
    problems = {}
    if boxed():
        problems[0] = ("Tool đang chạy trong hộp Sandboxie nên không thấy game ở ngoài hay ở hộp khác. Hãy đóng tool rồi mở "
                       "lại bên ngoài Sandboxie.")
    seen: dict[int, list] = {pid: [] for pid in running()}
    for hwnd, title, name, visible in windows():
        pid = pid_of(hwnd)
        if pid and (pid in seen or split_class(name)[1] == CLASS):
            seen.setdefault(pid, []).append((title, name, visible))
    for pid in sorted(seen.keys() - listed):
        who = f"PID {pid}{box_note(max((box_of(name, title) for title, name, _v in seen[pid]), default=''))}"
        exe = path_of(pid)
        if not exe:
            why = "Windows không cho tool mở tiến trình này. Hãy đóng tool rồi mở lại bằng quyền Admin."
        elif Path(exe).name.lower() != GAME_EXE:
            why = f"cửa sổ giống game nhưng chạy {Path(exe).name}, không phải {GAME_EXE}, nên tool không nhận."
        elif not any(visible for _t, _n, visible in seen[pid]):
            why = "game đang chạy nhưng tool không thấy cửa sổ nào của nó đang hiện. Đợi game vào hẳn rồi bấm Làm mới."
        else:
            why = "cửa sổ game chưa có tiêu đề. Đợi game tải xong rồi bấm Làm mới."
        problems[pid] = f"{who}: {why}"
    return problems


def why_no_game() -> str:
    """Câu giải thích khi tool không có cửa sổ game để dùng."""
    games = list_game_processes()
    problems = list(game_problems(games).values())
    if len(games) > 1 and any(g.box for g in games):
        problems.append(f"Đang mở {len(games)} game, có game trong Sandboxie: hãy bấm nút PID trên cùng để chọn đúng game.")
    return " ".join(problems) or f"Không có tiến trình {GAME_EXE} nào đang mở."


class GameTarget:
    """Một game cụ thể. pid=None và exe rỗng: tự dò game như trước."""

    def __init__(self, pid: Optional[int] = None, exe: str = "", box: Optional[str] = None, *, path: Path = GAME_TARGET_PATH,
                 processes: Callable[[], List[GameProcess]] = list_game_processes,
                 auto_detect: Optional[Callable[[], Optional[int]]] = None):
        self.pid = int(pid) if pid else None
        self.exe = str(exe or "")
        self.box = box  # None: file lưu từ bản cũ, chưa biết game có nằm trong hộp không.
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
        box = raw.get("box") if isinstance(raw, dict) else None
        return cls(int(pid) if isinstance(pid, int) and pid > 0 else None, str(exe or ""),
                   box if isinstance(box, str) else None, path=path, **kwargs)

    def save(self) -> None:
        self._path.write_text(json.dumps({"pid": self.pid, "exe": self.exe, "box": self.box}, ensure_ascii=False,
                                         indent=2), encoding="utf-8")

    def select(self, game: Optional[GameProcess]) -> None:
        """Chọn một game (None = tự dò như cũ) và lưu lại."""
        self.pid, self.exe, self.box = (game.pid, game.exe, game.box) if game else (None, "", None)
        self.save()

    def find(self) -> Optional[GameProcess]:
        """Game đang chọn: đúng PID; nếu PID đã thoát (mở lại game) thì game có cùng đường dẫn exe, chỉ khi duy nhất.

        Game trong Sandboxie và ngoài hộp chạy cùng một file exe, nên phải đúng cả hộp.
        """
        games = [g for g in self._processes() if self.box is None or g.box == self.box]
        if self.pid is not None:
            for game in games:
                # Windows dùng lại PID: PID cũ giờ có thể là game ở thư mục khác (nhân vật khác) → không nhận.
                if game.pid == self.pid and (not self.exe or game.exe.lower() == self.exe.lower()):
                    return game
        if self.exe and self.box != UNKNOWN:  # Không rõ tên hộp thì không biết có phải hộp cũ không: phải chọn lại.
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
            return "Tự dò game (xajh.exe đầu tiên)" + ("" if self.resolve_hwnd() else f". {why_no_game()}")
        game = self.find()
        if game is None:
            return (f"KHÔNG thấy game PID {self.pid or '?'}{box_note(self.box or '')} ({self.exe or 'không rõ đường dẫn'})"
                    + "".join(f". {why}" for pid, why in game_problems().items() if pid in (0, self.pid)))
        return f"PID {game.pid}{box_note(game.box)} | HWND {game.hwnd} | {game.exe}"
