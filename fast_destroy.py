"""Hủy một món Túi B theo tín hiệu của game thay cho các khoảng chờ cố định. Chỉ dùng cùng rê ảo và bộ tìm khung Frida.

Đúng ba thao tác như tốc độ cũ (bấm món, bấm nút Hủy, Enter), mỗi thao tác chỉ gửi khi game vừa cho thấy điều kiện:

    bấm món      ← bảng thuộc tính game đang vẽ là của đúng ô này và còn nguyên OPT vừa đọc; chuột không cầm gì
    bấm nút Hủy  ← chuột trong game đang cầm món của đúng ô đó
    Enter        ← hộp hỏi hủy Game_DropItem đang hiện, chuột vẫn cầm đúng món đó, không có hộp hỏi nào khác
    ô kế tiếp    ← hộp hỏi đã đóng và chuột không còn cầm món

Hai tín hiệu 'cầm món' và 'Game_DropItem' đã thấy trên game thật (thử thật 66B, 24/12 09:11, 5 món). Tín hiệu đến trễ thì
chờ; quá SIGNAL_S thì làm lại một lần nếu chắc chắn vô hại, vẫn không có thì ném Unsure để vòng F7 dừng. Trạng thái nằm
trong đối tượng này, mỗi phiên F7 (một PID, một cửa sổ) một đối tượng.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

import layout_source as layout
from bag_cursorless import CLICK_HOLD
from tooltip_text import bag_item_lines

DROP_BOX = "Game_DropItem"           # Hộp hỏi 'có hủy món này không'.
QUESTION_PREFIXES = ("Game_", "Win_Message")
SIGNAL_S = 3.0                       # Chờ tối đa chừng này cho mỗi tín hiệu của game.
POLL_S = 0.01                        # Mỗi lần hỏi đã phải đợi game vẽ một khung hình.
FRESH_S = 0.03                       # Bản chụp cũ hơn chừng này không được dùng để quyết định bấm.
VK_RETURN = 0x0D


class Unsure(ValueError):
    """Game không cho thấy điều kiện cần có. Không bấm tiếp."""


class Stopped(Exception):
    """Người dùng dừng (ESC/F8) hoặc tool dừng giữa hai thao tác."""


def shown_lines(snap, point) -> Optional[list[str]]:
    """4 OPT + kỹ năng trên bảng game đang vẽ cho đúng ô chứa `point`; None nếu không có."""
    found = snap.board_at(point)
    return next((lines for _i, text in found[0].parts if (lines := bag_item_lines(text))), None) if found else None


class FastDestroy:
    def __init__(self, reader, cursorless, *, stopped: Callable[[float], bool], mouse_away: Callable[[], bool],
                 clock: Callable[[], float] = time.perf_counter):
        """stopped(s): chờ s giây, True nếu bị dừng. mouse_away(): chờ chuột thật rời game, True nếu bị dừng."""
        self._reader, self._input, self._stopped, self._mouse_away, self._clock = (
            reader, cursorless, stopped, mouse_away, clock)
        self._open: Optional[tuple[str, str]] = None  # Ô vừa gửi Enter, chưa thấy hộp hỏi đóng.
        self._button: Optional[tuple[int, int]] = None
        self.steps: dict[str, int] = {}  # Tên bước -> ms của món đang làm, để ghi log.
        self.closed_ms: Optional[int] = None
        self._hold = 0.0  # Giữ nút chuột một khung hình; game bỏ qua một cú bấm thì từ đó giữ lâu như click() thường.

    # ---- hỏi game ----

    def _pause(self, seconds: float = 0.0) -> None:
        if self._stopped(seconds):
            raise Stopped

    def _snapshot(self, holding=None, boxes=()):
        """Bản chụp giao diện; có hộp hỏi lạ hoặc chuột cầm món khác `holding` thì dừng."""
        self._pause()
        snap = self._reader.snapshot()
        held = snap.held()
        if held is not None and held != holding:
            raise Unsure(f"chuột trong game đang cầm món của {layout.held_title(held)}")
        strange = sorted({str(d["name"]) for d in snap.dialogs if d["layer"]
                          and str(d["name"]).startswith(QUESTION_PREFIXES) and d["name"] not in boxes})
        if strange:
            raise Unsure(f"game đang hiện hộp hỏi {', '.join(strange)}")
        return snap

    def _until(self, ready, holding=None, boxes=()):
        """Chờ tới khi ready(bản chụp); None nếu quá SIGNAL_S."""
        end = self._clock() + SIGNAL_S
        while True:
            snap = self._snapshot(holding, boxes)
            if ready(snap):
                return snap
            if self._clock() >= end:
                return None
            self._pause(POLL_S)

    @staticmethod
    def _asking(snap) -> bool:
        return any(d["layer"] and d["name"] == DROP_BOX for d in snap.dialogs)

    @staticmethod
    def _place(snap, target, expected=None, *, covered=True):
        """Tâm nút hoặc ô trong bản chụp này; bị che hoặc đã dời khỏi chỗ đã biết thì dừng."""
        center = snap.frame(target).center
        if expected is not None and max(abs(a - b) for a, b in zip(center, expected)) > layout.LayoutReader.MOVED_PX:
            raise Unsure(f"{target} đã dời từ {tuple(expected)} sang {center} px")
        if covered and (by := snap.cover(target)):
            raise Unsure(f"{target} đang bị {by} che")
        return center

    def _mark(self, name: str, start: float) -> float:
        now = self._clock()
        self.steps[name] = self.steps.get(name, 0) + round((now - start) * 1000)
        return now

    # ---- các bước ----

    def destroy(self, index: int, point, lines: list[str]) -> bool:
        """Hủy món ở ô `index` (tâm `point`) vừa đọc được `lines`. True: đã gửi Enter, phải gọi settle() trước khi
        đọc hay bấm gì khác. False: chưa hủy gì và chuột không cầm món, hãy rê đọc lại ô này."""
        self.settle()
        self.steps = {}
        target = layout.bag_cell(index)
        cell = layout.cell_key(target)
        now = self._clock()
        if self._mouse_away():
            raise Stopped
        snap = self._snapshot()
        point = self._place(snap, target, point)
        button = self._place(snap, layout.DESTROY, self._button)
        if shown_lines(snap, point) != lines:
            return False
        now = self._mark("kiểm lại", now)

        self._pause()
        self._input.press_until(point, lambda: self._reader.snapshot().held() == cell, self._hold)
        snap = self._until(lambda s: s.held() == cell, cell)
        self._input.wait_released()
        if snap is None:
            self._hold = CLICK_HOLD
            return False
        seen = self._clock()
        now = self._mark("nhấc món", now)

        for attempt in (1, 2):
            late = () if attempt == 1 else (DROP_BOX,)  # Lần hai: hộp hỏi hiện trễ lúc nào thì thôi bấm lúc đó.
            if attempt == 2:
                self._input.move(point)  # Hình món đang cầm rời khỏi nút, để kiểm được nút có bị thứ khác che không.
                self._snapshot(cell, late)
                snap, seen = self._snapshot(cell, late), self._clock()
            snap = self._fresh(snap, seen, cell, late)
            if self._asking(snap):
                seen = self._clock()
                break
            if snap.held() != cell:
                raise Unsure(f"chuột không còn cầm món của {target}")
            self._place(snap, layout.DESTROY, button)  # Trước khi rê tới: hình món đang cầm sẽ nằm đè lên nút.
            self._input.move(button)
            # Game vẽ xong một khung hình với chuột ở nút, mọi thứ vẫn như cũ thì mới nhấn.
            snap = self._snapshot(cell, late)
            if self._asking(snap):
                seen = self._clock()
                break
            if snap.held() != cell:
                raise Unsure(f"chuột không còn cầm món của {target}")
            self._place(snap, layout.DESTROY, button, covered=False)
            self._pause()
            self._input.press_until(button, lambda: self._asking(self._reader.snapshot()), self._hold)
            snap = self._until(self._asking, cell, (DROP_BOX,))
            self._input.wait_released()
            seen = self._clock()
            if snap is not None:
                break
            self._hold = CLICK_HOLD
        else:
            raise Unsure(f"đã bấm nút Hủy 2 lần mà hộp hỏi hủy món không hiện; chuột còn cầm món của {target}")
        self._button = button
        now = self._mark("hộp hỏi", now)

        self._enter(cell, snap, seen)
        self._mark("Enter", now)
        return True

    def _fresh(self, snap, seen: float, cell, boxes=()):
        """Bản chụp vừa có để quyết định thao tác kế tiếp; cũ quá FRESH_S (VD vừa chờ chuột thật) thì hỏi lại game."""
        if self._mouse_away():
            raise Stopped
        return snap if snap is not None and self._clock() - seen < FRESH_S else self._snapshot(cell, boxes)

    def _enter(self, cell, snap=None, seen=0.0) -> None:
        snap = self._fresh(snap, seen, cell, (DROP_BOX,))
        if not self._asking(snap) or snap.held() != cell:
            raise Unsure("hộp hỏi hủy món vừa đóng hoặc chuột không còn cầm đúng món; không bấm Enter")
        self._pause()
        self._open = cell
        self._input.key(VK_RETURN, self._input.last_point or self._button)

    def settle(self) -> None:
        """Chờ hộp hỏi của món vừa hủy đóng và chuột hết cầm món. Không có món nào đang chờ thì về ngay."""
        if self._open is None:
            return
        cell, start = self._open, self._clock()

        def done(snap):
            return not self._asking(snap) and snap.held() is None

        for attempt in (1, 2):
            if self._until(done, cell, (DROP_BOX,)) is not None:
                self._open = None
                self.closed_ms = round((self._clock() - start) * 1000)
                return
            if attempt == 1:
                # Hộp vẫn hỏi về đúng món đó: Enter trước chưa ăn, bấm lại vẫn chỉ hủy đúng món đó.
                self._enter(cell)
        raise Unsure(f"đã bấm Enter 2 lần mà hộp hỏi hủy món của {layout.held_title(cell)} chưa đóng")

    def describe(self) -> str:
        """'kiểm lại 45, nhấc món 120, hộp hỏi 160, Enter 70 ms' của món vừa hủy."""
        return ", ".join(f"{name} {ms}" for name, ms in self.steps.items()) + " ms"
