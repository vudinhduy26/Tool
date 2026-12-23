"""Canh chuột thật trong lúc tool rê và đọc tooltip.

Game hỏi GetCursorPos mỗi khung hình (vết ghi thật 21/12: 200-1000 lần/giây). Rê ngầm chỉ gửi WM_MOUSEMOVE nên khi
chuột thật nằm trong cửa sổ game, khung hình sau game lại thấy chuột thật: tooltip không tắt/không mở theo tool, hoặc là
tooltip của món khác. Rê ảo thay kết quả GetCursorPos nên chuột thật đứng yên không ảnh hưởng, nhưng chuột thật di chuyển
trong game vẫn gửi WM_MOUSEMOVE thật.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from win_input import get_physical_cursor_pos, get_window_at_point

OFF_GAME = "off_game"   # Rê ngầm: chuột thật phải ở ngoài cửa sổ game.
STILL = "still"         # Rê ảo: chuột thật ở ngoài game, hoặc đứng yên.
OWNED = "owned"         # Rê bằng chuột thật: chuột phải còn ở đúng chỗ tool vừa đặt.

WAIT_S = 10.0           # Chờ người dùng tối đa chừng này rồi dừng an toàn.
STILL_S = 0.3
TOLERANCE = 6


def cursor_state(hwnd: int) -> tuple[Optional[tuple[int, int]], bool]:
    """(vị trí chuột thật, có nằm trong cửa sổ game không)."""
    return RealCursorGuard(hwnd, STILL)._where()


class RealCursorGuard:
    def __init__(self, hwnd: int, rule: str, *, target: Optional[tuple[int, int]] = None,
                 log: Callable[[str], None] = lambda _msg: None, cursor=None, window_at=None):
        self.hwnd = hwnd
        self.rule = rule
        self._target = target
        self._log = log
        self._cursor = cursor or get_physical_cursor_pos
        self._window_at = window_at or (lambda point: get_window_at_point(*point)[0])
        self._start: Optional[tuple[int, int]] = None
        self._hit = False
        self.interrupted = False  # Lần wait_clear() vừa rồi có thấy chuột thật động vào game không.

    @property
    def target(self) -> Optional[tuple[int, int]]:
        """Điểm đang rê vào."""
        return self._target

    def _where(self) -> tuple[Optional[tuple[int, int]], bool]:
        try:
            point = tuple(self._cursor())
            return point, self._window_at(point) == self.hwnd
        except Exception:
            return None, False  # Không đo được (vd màn hình khóa): không có chuột thật trên game.

    @staticmethod
    def _far(a, b) -> bool:
        return a is not None and b is not None and max(abs(a[0] - b[0]), abs(a[1] - b[1])) > TOLERANCE

    def wait_clear(self, wait: Callable[[float], bool], clock: Callable[[], float] = time.perf_counter) -> Optional[str]:
        """Chờ tới khi chuột thật không ảnh hưởng game. '' = được, chuỗi = lý do dừng, None = người dùng bấm dừng."""
        self._hit = False
        start = clock()
        point, inside = self._where()
        self.interrupted = inside and self.rule == OFF_GAME
        since, told = start, False
        while self.rule != OWNED and inside:
            now = clock()
            if self.rule == STILL and now - since >= STILL_S:
                break
            if now - start >= WAIT_S:
                return ("chuột thật nằm trong cửa sổ game nên Rê ngầm không điều khiển được tooltip. Hãy đưa chuột ra ngoài "
                        "cửa sổ game, hoặc đổi Kiểu rê sang Rê ảo" if self.rule == OFF_GAME else
                        "chuột thật di chuyển liên tục trong cửa sổ game. Hãy để yên chuột hoặc đưa ra ngoài cửa sổ game")
            if not told and self.rule == OFF_GAME:
                told = True
                self._log(f"⏸ Chuột thật đang nằm trong cửa sổ game: chờ tối đa {WAIT_S:g} giây để bạn đưa chuột ra ngoài.")
            if wait(0.05):
                return None
            moved, inside = self._where()
            if moved != point:
                point, since, self.interrupted = moved, clock(), True
        self._start = point
        return ""

    def _sample(self) -> None:
        if self._hit or self.rule == OWNED:
            return
        point, inside = self._where()
        self._hit = inside and (self.rule == OFF_GAME or self._far(point, self._start))

    def calm_since(self, state) -> bool:
        """Từ `state` (cursor_state lúc sắp bấm) tới giờ chuột thật không động vào game: ở ngoài, hoặc đứng yên."""
        point, inside = self._where()
        then, was_inside = state
        if inside != was_inside:
            return False
        return not inside or (then is not None and not self._far(point, then))

    def watching(self, wait: Callable[[float], bool]) -> Callable[[float], bool]:
        def watched(seconds: float) -> bool:
            self._sample()
            return wait(seconds)
        return watched

    def disturbed(self) -> bool:
        """Từ wait_clear() tới giờ chuột thật có chen vào không."""
        if self.rule == OWNED:
            return self._far(self._where()[0], self._target)
        self._sample()
        return self._hit

    def describe(self) -> str:
        point, inside = self._where()
        return f"Chuột thật {point} {'TRONG' if inside else 'ngoài'} cửa sổ game"
