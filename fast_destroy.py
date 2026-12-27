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

Món có thể rời chuột khi chưa bấm nút Hủy: hộp hình món trên chuột nhận WM_RBUTTONUP (0x9a3ed0) là bỏ món, món vẫn ở ô cũ.
Người dùng bấm chuột phải trong game lúc tool đang chờ chuột thật rời cửa sổ là gặp (25/12 13:47, 13:56). Khi đó làm lại từ
bước kiểm món, đủ mọi điều kiện trên, tối đa DROPS lần.

Game khựng (không vẽ khung hình nào, 25/12 16:02) ở bất cứ bước nào: bộ tìm khung chờ game vẽ lại, không gửi gì, rồi trả
trạng thái mới; các điều kiện trên được xét lại trên trạng thái đó. Trước khi bấm lại nút Hủy hay Enter, game phải đã lấy
cú trước ra khỏi hàng đợi.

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
LIFT_PAUSES = (0.2, 0.6, 1.5)        # Game không cho nhấc món: nghỉ chừng này rồi rê lại và bấm lại, giãn dần.
DROPS = 3                            # Số lần món rời chuột khi chưa bấm nút Hủy thì để món lại.
DROP_QUIET_S = 1.0                   # Chuột không cầm gì và không có hộp hỏi suốt chừng này thì mới coi món đã về ô.
TRAIL = 12                           # Số trạng thái gần nhất giữ lại để ghi log khi dừng.


class Unsure(ValueError):
    """Game không cho thấy điều kiện cần có. Không bấm tiếp."""


class Covered(Unsure):
    """Nút hoặc ô bị thứ khác trong game che kín: chưa bấm được lúc này."""


class Dropped(Exception):
    """Món vừa nhấc đã rời chuột, tool chưa bấm gì sau khi nhấc và game không có hộp hỏi nào."""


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
                 missed: Callable[[str, dict], None] = lambda _what, _before: None, counts: Callable[[], dict] = dict,
                 clock: Callable[[], float] = time.perf_counter):
        """stopped(s): chờ s giây, True nếu bị dừng. mouse_away(): chờ chuột thật rời game, True nếu bị dừng.
        counts(): số thông điệp game đã nhận. missed(việc, counts trước đó): ghi log một cú bấm nhấc món không ăn."""
        self._reader, self._input, self._stopped, self._mouse_away, self._clock = (
            reader, cursorless, stopped, mouse_away, clock)
        self._open: Optional[Item] = None  # Món vừa gửi Enter, chưa thấy hộp hỏi đóng.
        self._pressed: Optional[tuple[str, float]] = None  # Thao tác gửi gần nhất và lúc gửi.
        self._missed, self._counts = missed, counts
        self._holding = None  # (Target, Item, điểm đã bấm) khi đang cầm món mà chưa bấm gì khác: còn đặt lại được.
        self.last_lift: Optional[tuple] = None  # (Target, tên) của món bấm nhấc gần nhất.
        self._before: dict = {}  # counts() ngay trước cú bấm nhấc món gần nhất.
        self.refused = ""     # destroy() trả False vì sao mà rê đọc lại cũng vô ích: game không cho nhấc, hoặc bị che.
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

    def _until(self, ready, holding=None, boxes=(), seconds=SIGNAL_S):
        """Chờ tới khi ready(bản chụp); None nếu quá `seconds`."""
        end, paused = self._clock() + seconds, self._reader.paused
        while True:
            snap = self._snapshot(holding, boxes)
            if ready(snap):
                return snap
            if self._clock() >= end + self._reader.paused - paused:  # Lúc cửa sổ ẩn hay game khựng không tính.
                return None
            self._pause(POLL_S)

    def _press(self, point, seen) -> None:
        """Nhấn giữ tại `point` tới khi seen(bản chụp) đúng. Cửa sổ game ẩn hoặc game khựng trong lúc giữ thì nhả ngay, không chờ khi đang giữ."""
        def done():
            try:
                return seen(self._look())
            except layout.StopProbe:
                return True
        with self._reader.no_waiting():
            self._input.press_until(point, done, self._hold)

    def _taken(self, what: str) -> bool:
        """Chờ game lấy xong thao tác vừa gửi. Game vừa khựng thì thao tác còn nằm trong hàng đợi: chưa lấy thì chưa biết có
        ăn không, nên không được làm lại. True: game lấy trễ, bản chụp có từ trước đã cũ."""
        late, end, paused = False, self._clock() + SIGNAL_S, self._reader.paused
        while not self._input.wait_released():
            late = True
            self._pause()
            self._look()
            if self._clock() >= end + self._reader.paused - paused:
                raise Unsure(f"game chưa nhận {what} nên không biết đã ăn chưa; không làm lại")
        return late

    def _hover(self, point, holding, boxes=()):
        """Rê tới `point` rồi lấy một khung hình. Vừa phải chờ cửa sổ hiện lại hay game vẽ lại thì rê lại: vị trí giả có thể đã hết hạn."""
        while True:
            paused = self._reader.paused
            self._input.move(point)
            snap = self._snapshot(holding, boxes)
            if self._reader.paused == paused:
                return snap

    @staticmethod
    def _asking(snap) -> bool:
        return any(d["layer"] and d["name"] == DROP_BOX for d in snap.dialogs)

    @staticmethod
    def _place(snap, target, expected=None, *, covered=True):
        """Điểm bấm của nút hoặc ô trong bản chụp này: tâm, hoặc chỗ còn hở khi tâm bị che. Bị che kín hoặc đã dời khỏi chỗ đã
        biết (`expected`: tâm, hoặc điểm bấm đã dùng) thì dừng. covered=False: không xét che, giữ điểm đã dùng."""
        frame = snap.frame(target)
        def near(a):
            return max(abs(p - q) for p, q in zip(a, expected)) <= layout.LayoutReader.MOVED_PX
        if not covered:
            if not frame.contains(expected):
                raise Unsure(f"{target} đã dời khỏi {tuple(expected)} px")
            return expected
        spot, by = snap.spot(target)
        if expected is not None and not near(frame.center) and not (spot and near(spot)):
            raise Unsure(f"{target} đã dời từ {tuple(expected)} sang {frame.center} px")
        if spot is None:
            raise Covered(f"{target} đang bị {by} che")
        return spot

    def _mark(self, name: str, start: float) -> float:
        now = self._clock()
        self.steps[name] = self.steps.get(name, 0) + round((now - start) * 1000)
        return now

    def _waited(self) -> bool:
        """Chờ chuột thật rời game. True nếu có chờ: mọi điều vừa kiểm đã cũ."""
        start = self._clock()
        if self._mouse_away():
            raise Stopped
        return self._clock() - start > FRESH_S

    def _again(self, target, attempt: Callable[[], object], known: Optional[Known], point, lines=None) -> tuple[bool, object]:
        """(True, attempt()), làm lại từ đầu mỗi khi món rời chuột. (False, None): món đã đổi hoặc rời chuột quá nhiều lần."""
        for number in range(1, DROPS + 1):
            try:
                return True, attempt()
            except Dropped:
                self._holding = None
            self._missed(f"{target}: món rời chuột khi tool chưa bấm gì sau khi nhấc (lần {number}; bấm chuột phải trong game là "
                         "bỏ món). Kiểm lại đúng món rồi mới làm lại", self._before)
            # _snapshot() dừng nếu chuột cầm bất cứ món nào hoặc có bất cứ hộp hỏi nào.
            end = self._clock() + DROP_QUIET_S
            while self._clock() < end:
                if self._waited():
                    end = self._clock() + DROP_QUIET_S
                self._snapshot()
                self._pause(POLL_S)
            if known is None:
                # Bảng đang hiện có thể là bảng cũ của ô này: rê ra, chờ nó tắt, rê lại để game vẽ bảng mới.
                self._input.move(self._snapshot().frame(layout.DESTROY).center)
                gone = self._until(lambda s: s.board_at(point) is None)
                snap = gone and (self._hover(point, None), self._until(lambda s: s.board_at(point) is not None))[1]
                if snap is not None and shown_lines(snap, point) != lines:
                    snap = None
            else:
                snap = self._hover(point, None)
            if snap is None or known is not None and not known.same(snap):
                self.refused = "món trong ô không còn là món đã đọc, sau khi rời chuột"
                return False, None
        self.refused = f"món rời chuột {DROPS} lần khi tool chưa bấm gì thêm"
        return False, None

    # ---- các bước ----

    def destroy(self, index: int, point, lines: list[str], known: Optional[Known] = None) -> bool:
        """Hủy món ở ô `index` (tâm `point`) vừa đọc được `lines`. True: đã gửi Enter, phải gọi settle() trước khi
        đọc hay bấm gì khác. False: chưa hủy gì và chuột không cầm món, hãy rê đọc lại ô này.
        known: món đọc từ bộ nhớ (lọc loạt), không cần bảng đang hiện. False kèm self.refused: để món lại, làm món khác."""
        done, sent = self._again(layout.bag_cell(index), lambda: self._destroy(index, point, lines, known), known, point, lines)
        return bool(done and sent)

    def _destroy(self, index: int, point, lines: list[str], known: Optional[Known]) -> bool:
        self.refused = ""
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
        paused = self._reader.paused
        snap = self._snapshot()
        try:
            point = self._place(snap, target, point)
            button = self._place(snap, layout.DESTROY, self._button)
        except Covered as exc:  # VD biểu tượng quả chuông của game. Chưa bấm gì.
            self.refused = str(exc)
            return False
        if known is not None:
            if not known.same(snap):
                return False
            name = known.name
        else:
            if shown_lines(snap, point) != lines:
                return False
            name = next((text for i, text in snap.board_at(point)[0].parts if i == 0), "")
        if self._reader.paused != paused:  # Cửa sổ game vừa ẩn rồi hiện lại, hoặc game vừa khựng: đọc lại từ đầu.
            return known is not None and self._destroy(index, point, lines, known)
        if self._waited():  # Chờ ở đây thì chuột chưa cầm món; nhấc rồi mới chờ thì người dùng có thể làm rơi món.
            return self._destroy(index, point, lines, known)
        now = self._mark("kiểm lại", now)

        same = known.same if known is not None else lambda s: shown_lines(s, point) == lines
        if (lifted := self._lift(target, point, cell, known, same, button)) is None:
            return False
        place, snap = lifted
        item = Item(cell, place, name)
        self._holding = target, item, point
        seen = self._clock()
        now = self._mark("nhấc món", now)

        for attempt in (1, 2):
            asked = () if attempt == 1 else (DROP_BOX,)  # Lần hai: hộp hỏi hiện trễ lúc nào thì thôi bấm lúc đó.
            if attempt == 2:
                self._hover(point, cell, asked)  # Hình món đang cầm rời khỏi nút, để kiểm được nút có bị thứ khác che không.
                snap, seen = self._snapshot(cell, asked), self._clock()
            snap = self._fresh(snap, seen, cell, asked)
            if self._asking(snap):
                seen = self._clock()
                break
            self._still_held(snap, item, untouched=attempt == 1)
            self._place(snap, layout.DESTROY, button)  # Trước khi rê tới: hình món đang cầm sẽ nằm đè lên nút.
            # Game vẽ xong một khung hình với chuột ở nút, mọi thứ vẫn như cũ thì mới nhấn.
            snap = self._hover(button, cell, asked)
            if self._asking(snap):
                seen = self._clock()
                break
            self._still_held(snap, item, untouched=attempt == 1)
            self._place(snap, layout.DESTROY, button, covered=False)
            self._pause()
            self._holding = None  # Từ đây hộp hỏi có thể mở bất cứ lúc nào: không tự đặt món về nữa.
            self._did(f"bấm nút Hủy lần {attempt}")
            self._press(button, self._asking)
            snap = self._until(self._asking, cell, (DROP_BOX,))
            late = self._taken("cú bấm nút Hủy")
            seen = self._clock()
            if snap is not None:
                snap = None if late else snap
                break
            self._hold = CLICK_HOLD
        else:
            raise Unsure(f"đã bấm nút Hủy 2 lần mà hộp hỏi hủy món không hiện; chuột còn cầm món của {target}")
        self._button = button
        now = self._mark("hộp hỏi", now)

        self._enter(item, snap, seen)
        self._mark("Enter", now)
        return True

    def _lift(self, target, point, cell, known: Optional[Known], same: Callable[[object], bool], rest) -> Optional[tuple]:
        """Bấm món ở `point` (chuột giả đã ở đó). ((số ô, số túi) của món đang cầm, bản chụp).

        Game không cho nhấc thì rê ra `rest`, nghỉ, rê lại, kiểm same(bản chụp) rồi mới bấm lại. None nếu món đã đổi, hoặc bấm hết số
        lần mà vẫn không được (self.refused có lý do)."""
        self.last_lift, late = (target, known.name if known is not None else ""), False
        for number, pause in enumerate((*LIFT_PAUSES, None), 1):
            self._pause()
            before = self._before = self._counts()
            self._did(f"bấm món {target}")
            self._press(point, lambda snap: snap.held() == cell)
            snap = self._until(lambda s: s.held() == cell, cell)
            late = self._taken("cú bấm món")
            if snap is not None:
                break
            self._hold = CLICK_HOLD
            self._missed(f"{target}: bấm lần {number} mà game không cho nhấc món", before)
            if pause is None:
                self.refused = f"game không cho nhấc món sau {number} lần bấm"
                return None
            self._hover(rest, cell)
            self._pause(pause)
            if self._mouse_away():
                raise Stopped
            snap = self._hover(point, cell)
            if snap.held() == cell:
                break  # Game báo trễ, món đã lên chuột: không bấm nữa.
            if known is None:
                snap = self._until(lambda s: s.held() == cell or same(s), cell) or snap  # Bảng món cần một lúc mới hiện lại.
                if snap.held() == cell:
                    break
            if self._place(snap, target, point) != point or not same(snap):
                return None
        if (place := snap.held_item()) is None:
            raise Unsure(f"không đọc được số ô và số túi của món đang cầm ({target})")
        if known is not None and place[0] != known.slot:
            raise Unsure(f"món vừa nhấc ở {target} nằm ở ô kho {place[0]}, cần ô {known.slot}")
        return place, None if late else snap

    def put_back(self) -> str:
        """Dừng khi đang cầm món mà chưa bấm nút Hủy hay ô Đế Vương: đặt món về đúng ô cũ nếu chắc chắn. Rỗng: không làm gì."""
        if self._holding is None:
            return ""
        (target, item, point), self._holding = self._holding, None
        with self._reader.no_waiting():  # Cửa sổ đang ẩn hoặc game đang khựng thì không chờ nữa.
            return self._put_back(target, item, point)

    def put_back_left(self, target, item: Item) -> str:
        """Đầu lần chạy: món `item` do chính lần chạy trước nhấc còn trên chuột thì đặt về đúng ô cũ, cùng các điều kiện của
        put_back(). Rỗng: không làm gì."""
        try:
            snap = self._snapshot(item.cell)
            self._still_held(snap, item)
            self._holding = target, item, snap.frame(target).center
        except (Unsure, layout.StopProbe):
            return ""
        return self.put_back()

    def _put_back(self, target, item: Item, point) -> str:
        try:
            # Hình món đang cầm đi theo chuột và nằm đè lên ô: rê ra ngoài đã, để xem ô có bị thứ khác che không. Không bấm gì ở đó.
            self._input.move(self._snapshot(item.cell).frame(layout.DESTROY).center)
            for ready in (False, True):
                if self._mouse_away():
                    return ""
                snap = self._snapshot(item.cell)
                self._still_held(snap, item)
                point = self._place(snap, target, point, covered=not ready)  # Lần sau hình món đang cầm nằm đè lên ô.
                if not ready:
                    self._input.move(point)
            self._did(f"đặt món về {target}")
            self._press(point, lambda s: s.held() is None)
            done = self._until(lambda s: s.held() is None, item.cell)
            self._input.wait_released()
        except (Unsure, Stopped, layout.StopProbe):
            return ""
        return f"Tool đã đặt món đang cầm về đúng {target}, chưa hủy gì" if done else ""

    def store(self, index: int, point, known: Known, keep, keep_point, stored: Callable[[object], bool]) -> Optional[bool]:
        """Cất món ở ô `index` vào ô `keep` (Target của Túi Đế Vương, tâm `keep_point`, đã biết là trống).

        True: stored(bản chụp) thấy món ở đúng ô mới. False: đã thả khỏi chuột nhưng chưa xác nhận được. None: chưa nhấc gì; có self.refused thì để món lại."""
        return self._again(layout.bag_cell(index), lambda: self._store(index, point, known, keep, keep_point, stored), known, point)[1]

    def _store(self, index: int, point, known: Known, keep, keep_point, stored) -> Optional[bool]:
        if self._mouse_away():
            raise Stopped
        self._pause()
        self._input.move(point)
        self.settle()
        self.steps = {}
        target, now = layout.bag_cell(index), self._clock()
        cell = layout.cell_key(target)
        paused = self._reader.paused
        snap = self._snapshot()
        self.refused = ""
        try:
            point = self._place(snap, target, point)
            keep_point = self._place(snap, keep, keep_point)
        except Covered as exc:
            self.refused = str(exc)
            return None
        if not known.same(snap):
            return None
        if self._reader.paused != paused or self._waited():
            return self._store(index, point, known, keep, keep_point, stored)
        now = self._mark("kiểm lại", now)
        if (lifted := self._lift(target, point, cell, known, known.same, keep_point)) is None:
            return None
        item = Item(cell, lifted[0], known.name)
        self._holding = target, item, point
        now = self._mark("nhấc món", now)
        for attempt in (1, 2):
            if self._mouse_away():
                raise Stopped
            snap = self._hover(keep_point, cell)  # Một khung hình với chuột ở ô đích, mọi thứ vẫn như cũ thì mới nhấn.
            if snap.held() is None and attempt == 2:
                break  # Lần bấm trước đã thả món, chỉ là game báo trễ.
            self._still_held(snap, item, untouched=attempt == 1)
            self._place(snap, keep, keep_point, covered=False)
            self._pause()
            self._holding = None
            self._did(f"thả món vào {keep}")
            self._press(keep_point, lambda s: s.held() is None)
            snap = self._until(lambda s: s.held() is None, cell)
            self._taken("cú bấm thả món")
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
    def _still_held(snap, item: Item, *, untouched=False) -> None:
        """Ngay trước khi bấm nút Hủy: chuột phải đang cầm đúng món đã nhấc, và chưa có hộp hỏi nào.
        untouched: tool chưa bấm gì từ lúc nhấc, nên hết cầm món thì ném Dropped để làm lại."""
        if snap.held() is None:
            if untouched and not question_boxes(snap):
                raise Dropped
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
                self._taken("phím Enter")
                if self._until(done, item.cell, (DROP_BOX,), seconds=0) is not None:
                    self._open = None
                    self.closed_ms = round((self._clock() - start) * 1000)
                    return
                self._enter(item)
        raise Unsure(f"đã bấm Enter 2 lần mà hộp hỏi hủy món của {layout.held_title(item.cell)} chưa đóng")

    def describe(self) -> str:
        """'kiểm lại 45, nhấc món 120, hộp hỏi 160, Enter 70 ms' của món vừa hủy."""
        return ", ".join(f"{name} {ms}" for name, ms in self.steps.items()) + " ms"
