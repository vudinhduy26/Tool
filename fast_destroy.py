"""Hủy một món Túi B theo tín hiệu của game thay cho các khoảng chờ cố định. Chỉ dùng cùng rê ảo và bộ tìm khung Frida.

Đúng ba thao tác như tốc độ cũ (bấm món, bấm nút Hủy, Enter), mỗi thao tác chỉ gửi khi game vừa cho thấy điều kiện:

    bấm món      ← bảng thuộc tính game đang vẽ là của đúng ô này và còn nguyên OPT vừa đọc; chuột không cầm gì
    bấm nút Hủy  ← chuột trong game đang cầm món của đúng ô đó
    Enter        ← hộp hỏi hủy Game_DropItem hiện ra SAU cú bấm đó và hỏi về đúng số ô, số túi, tên của món vừa cầm;
                   không có hộp hỏi nào khác, chuột không cầm món khác. Không đọc được tên thì dựa vào số ô, số túi
    ô kế tiếp    ← hộp hỏi đã đóng và chuột không còn cầm món

Lọc loạt (loc_loat.py) không rê chờ bảng: điều kiện bấm món là đọc lại bộ nhớ của đúng ô đó vẫn ra đúng món, món nhấc lên
phải ở đúng số ô đó, và tên trong hộp hỏi so với tên trong bộ nhớ. Các điều kiện còn lại giữ nguyên.

Lúc mở hộp hỏi, game bỏ món khỏi chuột ngay trong cùng một lời gọi (xajh.exe 0x9ac5bc), nên KHÔNG được đòi chuột còn cầm
món khi hộp đang hiện: bản 4510c81 đòi vậy và dừng ở món đầu (25/12 10:07). Món được hỏi nằm trong chính hộp, và nút Xác
nhận hủy đúng món đó, nên đối chiếu với dữ liệu trong hộp.

Tín hiệu đến trễ thì chờ; quá SIGNAL_S thì làm lại một lần nếu chắc chắn vô hại, vẫn không có thì ném Unsure để vòng F7
dừng. Trạng thái nằm trong đối tượng này, mỗi phiên F7 (một PID, một cửa sổ) một đối tượng.
"""
from __future__ import annotations

import re
import time
from collections import deque
from typing import Callable, NamedTuple, Optional

import layout_source as layout
from bag_cursorless import CLICK_HOLD
from layout_source import DROP_BOX
from tooltip_text import bag_item_lines, clean_text

QUESTION_PREFIXES = ("Game_", "Win_Message")
SIGNAL_S = 3.0                       # Chờ tối đa chừng này cho mỗi tín hiệu của game.
POLL_S = 0.01                        # Mỗi lần hỏi đã phải đợi game vẽ một khung hình.
FRESH_S = 0.03                       # Bản chụp cũ hơn chừng này không được dùng để quyết định bấm.
VK_RETURN = 0x0D
TRAIL = 12                           # Số trạng thái gần nhất giữ lại để ghi log khi dừng.


class Unsure(ValueError):
    """Game không cho thấy điều kiện cần có. Không bấm tiếp."""


class Stopped(Exception):
    """Người dùng dừng (ESC/F8) hoặc tool dừng giữa hai thao tác."""


def shown_lines(snap, point) -> Optional[list[str]]:
    """4 OPT + kỹ năng trên bảng game đang vẽ cho đúng ô chứa `point`; None nếu không có."""
    found = snap.board_at(point)
    return next((lines for _i, text in found[0].parts if (lines := bag_item_lines(text))), None) if found else None


_ASKED_RE = re.compile(r"tiêu h(?:ủy|uỷ)\s*(.+)\s*không\s*\?", re.IGNORECASE)
_LEVEL_RE = re.compile(r"\s*[(\[]?\s*\+\s*\d+\s*[)\]]?\s*$")  # Đuôi cấp cường hóa: '+7', '(+7)'.


def _plain(name: str) -> str:
    return "".join(_LEVEL_RE.sub("", name).split()).casefold()


def _name_differs(name: str, question: str) -> bool:
    """Tên món vừa đọc trên bảng thuộc tính của ô và tên trong hộp hỏi đều đọc rõ mà khác nhau. Thiếu một trong hai thì
    không kết luận: đã có số ô và số túi trong hộp. Tool không biết trước và không nhớ tên món nào."""
    lines, asked = clean_text(name), _ASKED_RE.search(" ".join(clean_text(question)))
    mine, theirs = _plain(lines[0]) if lines else "", _plain(asked[1]) if asked else ""
    return bool(mine and theirs) and mine not in theirs and theirs not in _plain(" ".join(lines))


def same_name(name: str, title: str) -> bool:
    """Tên trong bộ nhớ và dòng tên trên bảng thuộc tính là cùng một món (bỏ mã màu, khoảng trắng, đuôi cấp cường hóa)."""
    mine, shown = _plain(" ".join(clean_text(name))), _plain(" ".join(clean_text(title)))
    return bool(mine) and mine in shown


def question_boxes(snap) -> list[str]:
    return sorted({str(d["name"]) for d in snap.dialogs if d["layer"] and str(d["name"]).startswith(QUESTION_PREFIXES)})


def leftover(snap, *, only_drop_box: bool = False) -> str:
    """Hộp hỏi hoặc món trên chuột còn sót từ trước khi bấm F7; rỗng nếu không có."""
    found = []
    boxes = [name for name in question_boxes(snap) if name == DROP_BOX or not only_drop_box]
    if DROP_BOX in boxes:
        text = " ".join(clean_text(snap.asked_item()[1]))
        found.append("còn hộp hỏi hủy món đang mở" + (f" ({text})" if text else ""))
    if others := [name for name in boxes if name != DROP_BOX]:
        found.append(f"còn hộp hỏi {', '.join(others)} đang mở")
    if (held := snap.held()) is not None:
        found.append(f"chuột trong game còn cầm món của {layout.held_title(held)}")
    return " và ".join(found)


class Item(NamedTuple):
    """Món đang được hủy."""
    cell: tuple[str, str]        # Như Snapshot.held().
    place: tuple[int, int]       # (số ô, số túi) theo dữ liệu game lúc món nằm trên chuột.
    name: str                    # Tên trên bảng thuộc tính vừa đọc của chính ô này; rỗng nếu không đọc được.


class Known(NamedTuple):
    """Món đã đọc từ bộ nhớ, dùng thay cho bảng thuộc tính."""
    name: str
    slot: int                    # Số ô trong kho.
    same: Callable[[object], bool]  # same(bản chụp): đọc lại đúng ô đó, vẫn còn đúng món.


class FastDestroy:
    def __init__(self, reader, cursorless, *, stopped: Callable[[float], bool], mouse_away: Callable[[], bool],
                 clock: Callable[[], float] = time.perf_counter):
        """stopped(s): chờ s giây, True nếu bị dừng. mouse_away(): chờ chuột thật rời game, True nếu bị dừng."""
        self._reader, self._input, self._stopped, self._mouse_away, self._clock = (
            reader, cursorless, stopped, mouse_away, clock)
        self._open: Optional[Item] = None  # Món vừa gửi Enter, chưa thấy hộp hỏi đóng.
        self._pressed: Optional[tuple[str, float]] = None  # Thao tác gửi gần nhất và lúc gửi.
        self._trail: deque = deque(maxlen=TRAIL)
        self._button: Optional[tuple[int, int]] = None
        self.steps: dict[str, int] = {}  # Tên bước -> ms của món đang làm, để ghi log.
        self.closed_ms: Optional[int] = None
        self._hold = 0.0  # Giữ nút chuột một khung hình; game bỏ qua một cú bấm thì từ đó giữ lâu như click() thường.

    # ---- hỏi game ----

    def _pause(self, seconds: float = 0.0) -> None:
        if self._stopped(seconds):
            raise Stopped

    def _look(self):
        """Bản chụp giao diện, có ghi lại để log khi dừng."""
        snap = self._reader.snapshot()
        what, at = self._pressed or ("bắt đầu", None)
        now = self._clock()
        ms = 0 if at is None else round((now - at) * 1000)
        place, text = snap.asked_item()
        state = (what, tuple(question_boxes(snap)), snap.held(), snap.held_item(), place, " ".join(clean_text(text)))
        if self._trail and self._trail[-1][0] == state:
            self._trail[-1][2:] = [ms, self._trail[-1][3] + 1]
        else:
            self._trail.append([state, ms, ms, 1])
        return snap

    def _did(self, what: str) -> None:
        self._pressed = what, self._clock()

    def trail(self) -> list[str]:
        """Các bản chụp gần nhất, cũ trước mới sau; bản chụp giống hệt nhau liền kề gộp thành một dòng."""
        rows = []
        for (what, boxes, held, item, place, text), first, last, count in self._trail:
            when = f"{first} ms" if count == 1 else f"{first} đến {last} ms, {count} lần"
            holding = "không cầm món" if held is None else f"cầm món của {layout.held_title(held)} (số ô, túi: {item})"
            asking = f"; hộp hỏi hủy hỏi về (số ô, túi): {place}, chữ: {text or 'không đọc được'}" if DROP_BOX in boxes else ""
            rows.append(f"sau '{what}' {when}: hộp hỏi {', '.join(boxes) or 'không có'}; chuột {holding}{asking}")
        return rows

    def _snapshot(self, holding=None, boxes=()):
        """Bản chụp giao diện; có hộp hỏi lạ hoặc chuột cầm món khác `holding` thì dừng."""
        self._pause()
        snap = self._look()
        held = snap.held()
        if held is not None and held != holding:
            raise Unsure(f"chuột trong game đang cầm món của {layout.held_title(held)}")
        if strange := [name for name in question_boxes(snap) if name not in boxes]:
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

    def destroy(self, index: int, point, lines: list[str], known: Optional[Known] = None) -> bool:
        """Hủy món ở ô `index` (tâm `point`) vừa đọc được `lines`. True: đã gửi Enter, phải gọi settle() trước khi
        đọc hay bấm gì khác. False: chưa hủy gì và chuột không cầm món, hãy rê đọc lại ô này.
        known: món đọc từ bộ nhớ (lọc loạt), không cần bảng đang hiện."""
        if known is not None:
            if self._mouse_away():
                raise Stopped
            self._pause()
            self._input.move(point)  # Rê sẵn trong lúc hộp hỏi của món trước đóng, như lúc đọc bằng cách rê.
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
        if known is not None:
            if not known.same(snap):
                return False
            name = known.name
        else:
            if shown_lines(snap, point) != lines:
                return False
            name = next((text for i, text in snap.board_at(point)[0].parts if i == 0), "")
        now = self._mark("kiểm lại", now)

        if (lifted := self._lift(target, point, cell, known)) is None:
            return False
        place, snap = lifted
        item = Item(cell, place, name)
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
            self._still_held(snap, item)
            self._place(snap, layout.DESTROY, button)  # Trước khi rê tới: hình món đang cầm sẽ nằm đè lên nút.
            self._input.move(button)
            # Game vẽ xong một khung hình với chuột ở nút, mọi thứ vẫn như cũ thì mới nhấn.
            snap = self._snapshot(cell, late)
            if self._asking(snap):
                seen = self._clock()
                break
            self._still_held(snap, item)
            self._place(snap, layout.DESTROY, button, covered=False)
            self._pause()
            self._did(f"bấm nút Hủy lần {attempt}")
            self._input.press_until(button, lambda: self._asking(self._look()), self._hold)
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

        self._enter(item, snap, seen)
        self._mark("Enter", now)
        return True

    def _lift(self, target, point, cell, known: Optional[Known]) -> Optional[tuple]:
        """Bấm món ở `point` (chuột giả đã ở đó). ((số ô, số túi) của món đang cầm, bản chụp); None nếu game không cho nhấc."""
        self._pause()
        self._did(f"bấm món {target}")
        self._input.press_until(point, lambda: self._look().held() == cell, self._hold)
        snap = self._until(lambda s: s.held() == cell, cell)
        self._input.wait_released()
        if snap is None:
            self._hold = CLICK_HOLD
            return None
        if (place := snap.held_item()) is None:
            raise Unsure(f"không đọc được số ô và số túi của món đang cầm ({target})")
        if known is not None and place[0] != known.slot:
            raise Unsure(f"món vừa nhấc ở {target} nằm ở ô kho {place[0]}, cần ô {known.slot}")
        return place, snap

    def store(self, index: int, point, known: Known, keep, keep_point, stored: Callable[[object], bool]) -> Optional[bool]:
        """Cất món ở ô `index` vào ô `keep` (Target của Túi Đế Vương, tâm `keep_point`, đã biết là trống).

        True: stored(bản chụp) thấy món ở đúng ô mới. False: đã thả khỏi chuột nhưng chưa xác nhận được. None: chưa nhấc gì."""
        if self._mouse_away():
            raise Stopped
        self._pause()
        self._input.move(point)
        self.settle()
        self.steps = {}
        target, now = layout.bag_cell(index), self._clock()
        cell = layout.cell_key(target)
        snap = self._snapshot()
        point = self._place(snap, target, point)
        keep_point = self._place(snap, keep, keep_point)
        if not known.same(snap):
            return None
        now = self._mark("kiểm lại", now)
        if (lifted := self._lift(target, point, cell, known)) is None:
            return None
        item = Item(cell, lifted[0], known.name)
        now = self._mark("nhấc món", now)
        for _attempt in (1, 2):
            if self._mouse_away():
                raise Stopped
            self._input.move(keep_point)
            snap = self._snapshot(cell)  # Một khung hình với chuột ở ô đích, mọi thứ vẫn như cũ thì mới nhấn.
            if snap.held() is None:
                break  # Lần bấm trước đã thả món, chỉ là game báo trễ.
            self._still_held(snap, item)
            self._place(snap, keep, keep_point, covered=False)
            self._pause()
            self._did(f"thả món vào {keep}")
            self._input.press_until(keep_point, lambda: self._look().held() is None, self._hold)
            snap = self._until(lambda s: s.held() is None, cell)
            self._input.wait_released()
            if snap is not None:
                break
            self._hold = CLICK_HOLD
        else:
            raise Unsure(f"đã bấm {keep} 2 lần mà món của {target} vẫn dính trên chuột")
        now = self._mark("thả món", now)
        done = self._until(stored) is not None
        self._mark("vào ô", now)
        return done

    @staticmethod
    def _still_held(snap, item: Item) -> None:
        """Ngay trước khi bấm nút Hủy: chuột phải đang cầm đúng món đã nhấc, và chưa có hộp hỏi nào."""
        if snap.held() is None:
            raise Unsure(f"chuột hết cầm món của {layout.held_title(item.cell)} mà không thấy hộp hỏi hủy")
        if snap.held() != item.cell or snap.held_item() != item.place:
            raise Unsure(f"món trên chuột không còn là món đã nhấc ở {layout.held_title(item.cell)} "
                         f"(số ô, túi {snap.held_item()}, lúc nhấc {item.place})")

    def _fresh(self, snap, seen: float, cell, boxes=()):
        """Bản chụp vừa có để quyết định thao tác kế tiếp; cũ quá FRESH_S (VD vừa chờ chuột thật) thì hỏi lại game."""
        if self._mouse_away():
            raise Stopped
        return snap if snap is not None and self._clock() - seen < FRESH_S else self._snapshot(cell, boxes)

    def _enter(self, item: Item, snap=None, seen=0.0) -> None:
        """Gửi Enter khi hộp hỏi đang hiện và hỏi về đúng `item`. Món đã rời chuột lúc hộp mở nên không đòi còn cầm."""
        snap = self._fresh(snap, seen, item.cell, (DROP_BOX,))
        title = layout.held_title(item.cell)
        if not self._asking(snap):
            raise Unsure(f"hộp hỏi hủy món của {title} đã đóng trước khi tool bấm Enter")
        place, text = snap.asked_item()
        if place is None:
            raise Unsure(f"không đọc được hộp hỏi hủy đang hỏi về ô nào, cần đúng {title}; không bấm Enter")
        if place != item.place:
            raise Unsure(f"hộp hỏi hủy đang hỏi về món khác (số ô, túi {place}), cần {item.place} của {title}; "
                         "không bấm Enter")
        if _name_differs(item.name, text):
            raise Unsure(f"hộp hỏi hủy ghi '{' '.join(clean_text(text))}', khác tên món đã đọc ở {title}: "
                         f"'{' '.join(clean_text(item.name))}'; không bấm Enter")
        self._pause()
        self._open = item
        self._did("Enter")
        self._input.key(VK_RETURN, self._input.last_point or self._button)

    def settle(self) -> None:
        """Chờ hộp hỏi của món vừa hủy đóng và chuột không cầm món. Không có món nào đang chờ thì về ngay."""
        if self._open is None:
            return
        item, start = self._open, self._clock()

        def done(snap):
            return not self._asking(snap) and snap.held() is None

        for attempt in (1, 2):
            if self._until(done, item.cell, (DROP_BOX,)) is not None:
                self._open = None
                self.closed_ms = round((self._clock() - start) * 1000)
                return
            if attempt == 1:
                # Enter trước chưa ăn. _enter() chụp lại và chỉ gửi khi hộp vẫn hỏi về đúng món đó.
                self._enter(item)
        raise Unsure(f"đã bấm Enter 2 lần mà hộp hỏi hủy món của {layout.held_title(item.cell)} chưa đóng")

    def describe(self) -> str:
        """'kiểm lại 45, nhấc món 120, hộp hỏi 160, Enter 70 ms' của món vừa hủy."""
        return ", ".join(f"{name} {ms}" for name, ms in self.steps.items()) + " ms"
