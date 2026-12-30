"""Đọc tooltip món (Vũ Khí, Tứ Linh) bằng Frida: dòng OPT xanh + dòng kỹ năng từ chuỗi Lua của game.

Dùng chung cho tab Vũ Khí và Tứ Linh (Túi B có đường riêng trong bag_filter_tab). Không có OCR dự phòng: thiếu dòng,
kết quả cũ (giống lần đọc trước khi bấm), tooltip không hiện trong vùng của tab, mất Frida hoặc sai PID thì trả lỗi
để luồng gọi DỪNG, không bấm tẩy/rèn tiếp.
"""
from __future__ import annotations

import datetime
import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from frida_session import SHARED
from layout_source import ARTIFACT_CONFIRM, ARTIFACT_ITEM
from quantity_source import StopProbe
from tooltip_text import (SKILL_LINE_RE, STAT_LINE_RE, TooltipTextReader, clean_text, conflict_text, distinct_items,
                          records_for_log, tooltip_log_lines)
from virtual_hover import window_pid

_CODE_RE = re.compile(r"\^#?([0-9A-Fa-f]{6})")
_SET_BONUS_RE = re.compile(r"^(sao\s*\d+\s*:|thuộc tính bộ|thuoc tinh bo)", re.IGNORECASE)
# Mô tả thuộc tính bộ trang phục (mẫu thật Tứ Linh 22/12): "Thuộc tính trang phục", "2 Giới Chỉ:", "Trang bị 4 món:".
# Cả chuỗi đó KHÔNG phải OPT của món đang rê nên bị bỏ nguyên chuỗi.
_SET_SECTION_RE = re.compile(r"^(thuộc tính trang phục|trang bị\s*\d+\s*món\s*:|\d+\s+[^:+]{1,30}:\s*$)",
                             re.IGNORECASE)

POLL_S = 0.02          # Hỏi chuỗi mỗi 20 ms.
STABLE_S = 0.04        # Mô tả phải giữ nguyên chừng này (chống chuỗi đang dựng dở).
TIMEOUT_S = 3.0        # Tối đa chờ một mô tả đủ cho mỗi lần rê lại (máy khác 23/12: tooltip dựng sau 1,0-1,8 s).
FIRST_TIMEOUT_S = 3.0  # Lần rê đầu: game có lúc dựng tooltip muộn (log 22/12 11:11:27, Vũ Khí).
CLOSE_TIMEOUT_S = 1.0  # Sau mỗi lần rê ra chỗ trống, chờ tối đa chừng này để thấy tooltip cũ tắt.
CLOSE_TRIES = 2        # Số chỗ trống thử lần lượt nếu tooltip cũ chưa tắt.
VISIBLE_TIMEOUT_S = 0.8  # Chuỗi có trước khi game vẽ tooltip: chờ tối đa chừng này để thấy tooltip trên ảnh.
ATTEMPTS = 3           # Số lần rê tối thiểu trước khi kết luận lỗi.
NEUTRAL_WAIT_S = 0.25  # Rê ra chỗ trống chờ tooltip cũ tắt trước lần thử lại.


def is_green(color: str) -> bool:
    """Mã màu OPT ngẫu nhiên (vd 1EFF00, 00ff00): xanh lá đậm, đỏ/xanh dương thấp."""
    r, g, b = int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)
    return g >= 0xC0 and r <= 0x80 and b <= 0x80


def colored_lines(text: str) -> list[tuple[Optional[str], str]]:
    """(màu đang áp dụng, dòng chữ đã bỏ mã) theo thứ tự; màu là mã cuối cùng đứng trước chữ của dòng."""
    out: list[tuple[Optional[str], str]] = []
    color: Optional[str] = None
    for raw in re.split(r"\\r\\n|\\r|\\n|[\r\n]+", text or ""):
        line_color = color
        for match in _CODE_RE.finditer(raw):
            # Mã đứng trước chữ đầu tiên quyết định màu dòng; mã sau đó áp cho các dòng kế tiếp.
            if not raw[:match.start()].strip() or _CODE_RE.sub("", raw[:match.start()]).strip() == "":
                line_color = match.group(1).upper()
            color = match.group(1).upper()
        cleaned = clean_text(raw)
        if cleaned:
            out.append((line_color, cleaned[0]))
    return out


@dataclass(frozen=True)
class TooltipItem:
    opts: tuple[str, ...]
    skill: Optional[str]

    @property
    def lines(self) -> list[str]:
        return list(self.opts) + ([self.skill] if self.skill else [])

    @property
    def key(self) -> str:
        return "\n".join(self.lines)


def _green_opts(lines) -> list[str]:
    return [line for color, line in lines
            if color and is_green(color) and STAT_LINE_RE.search(line) and not _SET_BONUS_RE.match(line)]


def describe_missing(records: list[dict], *, opt_count: Optional[int] = None, need_skill: bool = False,
                     samples: int = 3) -> str:
    """Thiếu phần nào của mô tả món và vài chuỗi tooltip gần nhất. Không bao giờ chứa chữ chat."""
    best, best_rank, recent, count = None, (-1, -1), [], 0
    for record in records:
        text = record.get("out") or ""
        shown = tooltip_log_lines(text)
        if shown is None:
            continue
        count += 1
        if shown in recent:
            recent.remove(shown)
        recent.append(shown)
        lines = colored_lines(text)
        if any(_SET_SECTION_RE.match(line) for _color, line in lines):
            continue
        skill_idx = next((i for i in range(len(lines) - 1, -1, -1) if SKILL_LINE_RE.match(lines[i][1])), None)
        opts = len(_green_opts(lines[:skill_idx] if skill_idx is not None else lines))
        rank = (min(opts, opt_count) if opt_count else opts, int(skill_idx is not None))
        if rank >= best_rank:
            best, best_rank = (opts, skill_idx is not None), rank
    if not count:
        return f"không có chuỗi mô tả món nào trong {len(records)} chuỗi (game không dựng lại tooltip)"
    if best is None:
        return "chỉ có bảng thuộc tính bộ, không có mô tả món"
    missing = []
    if best[0] < (opt_count or 1):
        missing.append(f"OPT xanh mới có {best[0]}/{opt_count or 1}")
    if need_skill and not best[1]:
        missing.append("thiếu dòng kỹ năng")
    tail = " || ".join(" ; ".join(lines[-8:])[:240] for lines in recent[-samples:])
    return f"{', '.join(missing) or 'chuỗi đủ dòng nhưng chưa đứng yên'}; {count} chuỗi tooltip, gần nhất: {tail}"


def parse_item(text: str, *, opt_count: Optional[int] = None, need_skill: bool = False) -> Optional[TooltipItem]:
    """OPT xanh (bỏ dòng thuộc tính bộ) và dòng kỹ năng '[Phái]Tên+N' của MỘT chuỗi mô tả; None nếu chưa đủ.

    opt_count: số OPT tối thiểu; None = 1. Luôn trả MỌI dòng xanh: vũ khí thật có khi 7 OPT, bỏ bớt là có thể
    đúc lại mất món đạt.
    """
    lines = colored_lines(text)
    if any(_SET_SECTION_RE.match(line) for _color, line in lines):
        return None
    skill_idx = next((i for i in range(len(lines) - 1, -1, -1) if SKILL_LINE_RE.match(lines[i][1])), None)
    if need_skill and skill_idx is None:
        return None
    end = skill_idx if skill_idx is not None else len(lines)
    opts = _green_opts(lines[:end])
    if len(opts) < (opt_count or 1):
        return None
    return TooltipItem(tuple(opts), lines[skill_idx][1] if skill_idx is not None else None)


def parse_latest(records: list[dict], **kwargs) -> Optional[TooltipItem]:
    """Mô tả đủ MỚI NHẤT trong các chuỗi đã ghi (tooltip dựng sau cùng thắng)."""
    for record in reversed(records):
        item = parse_item(record.get("out") or "", **kwargs)
        if item is not None:
            return item
    return None


def board_items(panel, parse) -> dict:
    """Món đọc được từ bảng của game: {số phần hoặc -1 cho cả bảng: món}. Gợi ý ngắn không ra món nào."""
    found = {}
    for index, text in panel.parts:
        item = parse([{"out": text}])
        if item is not None:
            found[index] = item
    # Mỗi phần bắt đầu bằng màu thường: màu của phần trước không lan sang phần sau.
    whole = parse([{"out": "\n^ffffff".join(text for _index, text in panel.parts)}])
    if whole is not None:
        found[-1] = whole
    return found


def item_conflict(records: list[dict], *, min_opts: int = 2, ignore: Optional[str] = None) -> str:
    """Khác rỗng khi các chuỗi có mô tả của HAI món khác nhau (thường là bảng so sánh với món đang mặc, dựng SAU món
    đang rê): không biết chắc chuỗi nào của món cần đọc. Món thiếu dòng/không có kỹ năng vẫn tính.

    min_opts: số OPT xanh tối thiểu để coi một chuỗi là mô tả món. ignore: khóa món đã đọc trước lần bấm.
    """
    def key(raw: str) -> Optional[tuple]:
        item = parse_item(raw)
        return tuple(item.lines) if item is not None and len(item.opts) >= min_opts else None

    items = [lines for lines in distinct_items(records, key) if "\n".join(lines) != ignore]
    return conflict_text(items) if len(items) > 1 else ""


def wait_for_item(take: Callable[[], dict], parse: Callable[[list], Optional[TooltipItem]], *, timeout: float,
                  wait: Callable[[float], bool], stable: float | None = None, poll: float | None = None,
                  clock: Callable[[], float] = time.perf_counter):
    """Chờ tới khi có mô tả đủ và giữ nguyên qua `stable` giây. Trả (item|None, records, ms) hoặc None nếu bị dừng."""
    stable = STABLE_S if stable is None else stable
    poll = POLL_S if poll is None else poll
    start = clock()
    seen, since, records = None, 0.0, []
    while True:
        records = take().get("records") or []
        item = parse(records)
        now = clock()
        if item is not None and item == seen:
            if now - since >= stable:
                return item, records, round((now - start) * 1000)
        elif item is not None:
            seen, since = item, now
        if now - start >= timeout:
            done = seen if seen is not None and now - since >= stable else None
            return done, records, round((now - start) * 1000)
        if wait(poll):
            return None


@dataclass
class FridaItemRead:
    item: Optional[TooltipItem]
    problem: str = ""
    attempts: list = field(default_factory=list)
    wait_ms: int = 0
    image: object = None
    panel: object = None  # layout_source.Panel khớp món này; None = xác nhận bằng ảnh.

    @property
    def ok(self) -> bool:
        return self.item is not None and not self.problem


class FridaTabReader:
    """Phiên Frida chỉ đọc cho một tab. Gắn vào đúng PID game đang chọn; mất hook hoặc đổi PID thì báo lỗi."""

    def __init__(self, tab: str, log: Callable[[str], None], *, reader_factory=None, pid_of=window_pid,
                 samples_path: Callable[[], object] | None = None):
        self.tab = tab
        self._log = log
        self._factory = reader_factory or (lambda: TooltipTextReader(log, sessions=SHARED))
        self._reader: Optional[TooltipTextReader] = None
        self._pid_of = pid_of
        self._samples_path = samples_path
        self._lock = threading.Lock()
        self._mark = None  # Trạng thái chuột thật lúc mark(); None = chưa mark.
        self._layout = None         # LayoutReader mở trên cùng phiên Frida của tab.
        self._layout_pid = None     # PID đã thử mở; mở không được thì không thử lại tới khi đổi game.
        self._panel_notes = set()
        self._ask_error = ""        # Vì sao lần hỏi giao diện game gần nhất không có câu trả lời.
        # Chỉ tin khung bảng thuộc tính sau khi chữ trong bảng đã khớp đúng món Lua vừa dựng, trong phiên này.
        self._panel_proven = False
        self._owners = {}           # Điểm rê -> (control, hộp, phần chữ) khi bảng khớp đúng món ở điểm đó.
        self._worn = set()          # Khóa món trên bảng so sánh (đồ đang mặc): không bao giờ là món đang rê.
        self.last_attempts: list[dict] = []  # Từng lần rê của lần đọc vừa xong.
        self._always_shown = False  # Vùng quét luôn có chữ xanh: thôi chờ 'tắt' trước lần rê đầu.

    def mark(self, cursor: tuple) -> None:
        """Gọi NGAY TRƯỚC khi bấm tẩy/rèn: xóa chuỗi cũ và ghi tiếp, để mọi chuỗi còn lại chắc chắn có sau lần bấm.

        Game có thể dựng lại tooltip đang mở trước khi tool kịp rê lại; trước đây arm() ở lần rê đầu xóa mất chuỗi đó.
        cursor: cursor_state() lúc này. Chuột thật động vào game trước khi đọc thì chuỗi có thể của món khác: bỏ hết.
        """
        reader = self._reader
        if reader is not None and reader.attached:
            reader.arm(clear=True)
            self._mark = cursor

    def ensure(self, hwnd: int) -> str:
        """Gắn (hoặc giữ) hook vào PID của cửa sổ game đang chọn. Lỗi thì ném VirtualHoverError."""
        with self._lock:
            if self._reader is None:
                self._reader = self._factory()
            return self._reader.attach(hwnd)

    def panels(self, hwnd: int):
        """Bảng thuộc tính game đang vẽ: danh sách Panel (rỗng = không có bảng), None = không hỏi được game."""
        return self._ask(hwnd, lambda layout: layout.panels())

    def ui_unit(self, hwnd: int):
        """Số px cho một đơn vị giao diện; None: chưa hỏi được game."""
        return self._ask(hwnd, lambda layout: layout.unit()) if self._layout is not None else None

    def artifact_points(self, hwnd: int, wait):
        """Khung nút Đúc lại và ô vũ khí theo game; None nếu bảng Thần Khí không mở hoặc không hỏi được game.

        Bảng đang mở mà không xác minh được nút thì ném StopProbe: người gọi phải dừng, không dùng điểm đã lưu.
        """
        if not self._ask(hwnd, lambda layout: layout.artifact_open()):
            return None
        return tuple(self._layout.frames([ARTIFACT_CONFIRM, ARTIFACT_ITEM], wait, cover=True))

    def snapshot(self, hwnd: int):
        """Một bản chụp giao diện game (Snapshot); None nếu không hỏi được."""
        return self._ask(hwnd, lambda layout: layout.fresh())

    def look(self, hwnd: int):
        """Như snapshot() nhưng tự gắn vào game nếu cần, và không hỏi được thì ném StopProbe kèm lý do."""
        self.ensure(hwnd)
        self._ask_error = ""
        snap = self.snapshot(hwnd)
        if snap is None:
            raise StopProbe("không hỏi được giao diện game" + (f": {self._ask_error}" if self._ask_error else ""))
        return snap

    def rolls(self, hwnd: int):
        """(phiên, lần gắn, số yêu cầu tẩy game đã gửi lên máy chủ); None nếu không đếm được."""
        return self._ask(hwnd, lambda layout: layout.rolls())

    def shows(self, snap, item: TooltipItem, parse) -> Optional[bool]:
        """Bảng chính trong bản chụp còn hiện đúng món này không; None nếu chưa được tin bảng của game."""
        if not self._panel_proven:
            return None
        main = next((panel for panel in snap.panels() if not panel.compare), None)
        return main is not None and item in board_items(main, parse).values()

    def game(self) -> Optional[tuple[int, str]]:
        """(PID, SHA-256) của game đang gắn khi bản đó đã đối chiếu; None nếu chưa biết."""
        return (self._reader.pid, self._layout.digest) if self._layout is not None else None

    def _ask(self, hwnd, question):
        reader = self._reader
        if reader is None or not reader.attached or not hasattr(reader, "layout_reader"):
            return None
        if self._layout_pid != reader.pid:
            self._close_layout()
            self._layout_pid = reader.pid
            try:
                self._layout = reader.layout_reader(hwnd).__enter__()
                self._log(f"[Frida {self.tab}] đọc được khung bảng thuộc tính từ game, SHA-256 {self._layout.digest}.")
            except Exception as exc:  # Bản game lạ: câu lỗi có SHA-256.
                self._ask_error = str(exc)
                self._log(f"[Frida {self.tab}] không lấy được khung bảng thuộc tính từ game: {exc}. "
                          "Tự tìm bảng trên ảnh, hoặc dùng vùng đã vẽ.")
        if self._layout is None:
            return None
        try:
            return question(self._layout)
        except Exception as exc:
            self._ask_error = str(exc)
            if str(exc) not in self._panel_notes:
                self._panel_notes.add(str(exc))
                self._log(f"[Frida {self.tab}] chưa đọc được giao diện game: {exc}")
            if not isinstance(exc, StopProbe):
                self._close_layout()
                self._layout_pid = reader.pid
            return None

    def _close_layout(self) -> None:
        layout, self._layout, self._layout_pid = self._layout, None, None
        self._panel_proven = False
        self._owners.clear()
        self._worn.clear()
        self._panel_notes.clear()
        if layout is not None:
            layout.close()

    def _look(self, hwnd, parse, item, shows_tooltip, panel_image, target=None):
        """(món đang hiện chưa, ảnh, bảng). Hỏi thẳng game trước; chỉ dùng ảnh khi game chưa trả lời chắc chắn.

        item=None: chỉ hỏi còn bảng của món nào đang mở không.
        """
        board = self._board(hwnd, parse) if panel_image is not None else None
        if board is not None:
            panel, items, comparing = board
            if item is None:
                if self._panel_proven:
                    return bool(items), None, None
            else:
                part = next((index for index, found in items.items() if found == item), None)
                if part is not None:
                    drawn, image = panel_image(panel)
                    if drawn:
                        self._panel_proven = True
                        self._owners[target] = (panel.control, panel.dialog, part)
                    return drawn, image, panel if drawn else None
                # Bảng đang hiện là của món khác, đã tắt, hoặc có bảng so sánh mà không rõ chuỗi là của bảng nào.
                if self._panel_proven or comparing or item.key in self._worn:
                    return False, None, None
        visible, image = shows_tooltip()
        return visible, image, None

    def _item_on_panel(self, hwnd, parse, target, wait):
        """Món đọc từ chính bảng đang hiện khi Lua không dựng chuỗi mới. Phải đúng ô đã đọc trước đó và đứng yên."""
        owner = self._owners.get(target)
        if not self._panel_proven or target is None or owner is None or None in owner:
            return None
        previous = None
        for _ in range(2):
            panel, items, _comparing = self._board(hwnd, parse) or (None, {}, False)
            found = items.get(owner[2]) if panel is not None and (panel.control, panel.dialog) == owner[:2] else None
            if found is None or previous not in (None, found):
                return None
            previous = found
            if wait(STABLE_S):
                return None
        return previous

    def _board(self, hwnd, parse):
        """(bảng của món đang rê, các món đọc được từ nó, có bảng so sánh không). None = không hỏi được game."""
        panels = self.panels(hwnd)
        if panels is None:
            return None
        main = next((panel for panel in panels if not panel.compare), None)
        items = board_items(main, parse) if main is not None else {}
        for panel in panels:
            if panel.compare:
                self._worn |= {found.key for found in board_items(panel, parse).values()}
        self._worn -= {found.key for found in items.values()}
        return main, items, any(panel.compare for panel in panels)

    def _own(self, hwnd, parse, records, item):
        """Món của bảng chính trong các chuỗi Lua. Khi có bảng so sánh, chuỗi dựng SAU CÙNG là của đồ đang mặc."""
        if item is None:
            return None
        _panel, items, _comparing = self._board(hwnd, parse) or (None, {}, False)
        if item in items.values():
            return item
        built = [found for record in reversed(records) if (found := parse([record])) is not None]
        return next((found for found in built if found in items.values()), item)

    def detach(self, reason: str = "") -> None:
        with self._lock:
            self._close_layout()
            if self._reader is not None:
                self._reader.detach(reason)

    def problem(self, hwnd: int) -> str:
        reader = self._reader
        if reader is None or not reader.attached:
            return "mất kết nối Frida với game (game đóng/khởi động lại hoặc hook bị gỡ)"
        try:
            current = self._pid_of(hwnd)
        except Exception as exc:
            return f"không xác định được PID game đang chọn ({exc})"
        if reader.pid is not None and reader.pid != current:
            return f"Frida đang gắn PID {reader.pid} nhưng game đang chọn là PID {current}"
        return ""

    def read(self, hwnd: int, hover: Callable[[], None], *, wait: Callable[[float], bool],
             parse: Callable[[list], Optional[TooltipItem]], shows_tooltip: Callable[[], tuple[bool, object]],
             previous_key: Optional[str] = None, neutral: Callable[[], None] | None = None,
             attempts: int = ATTEMPTS, deadline_s: float = 0.0, timeout: float | None = None,
             first_timeout: float | None = None, guard=None, missing: Callable[[list], str] = describe_missing,
             not_closed: Callable[[], None] | None = None,
             panel_image: Callable[[object], tuple[bool, object]] | None = None, min_opts: int = 2,
             clock: Callable[[], float] = time.perf_counter) -> Optional[FridaItemRead]:
        """Rê và đọc một mô tả mới của đúng món. None nếu bị dừng.

        shows_tooltip(): (tooltip có hiện trong vùng của tab không, ảnh) sau khi Frida đọc xong.
        previous_key: khóa kết quả trước lần bấm; đọc lại y hệt = kết quả cũ, thử lại tới `deadline_s` rồi báo lỗi.
        panel_image(panel): (thấy chữ xanh trong khung bảng không, ảnh khung đó); None = tab không dùng khung bảng.
        min_opts: xem item_conflict(). Hai món khác nhau trong một lần rê mà bảng của game không phân xử được thì không nhận.
        guard: RealCursorGuard; chuột thật chen vào lúc đọc thì KHÔNG nhận kết quả của lần rê đó.
        """
        mark, self._mark = self._mark, None
        marked = (mark is not None and previous_key is not None and guard is not None and guard.calm_since(mark))
        disturbed = False
        plain_wait = wait
        target = getattr(guard, "target", None)

        def any_open() -> tuple[bool, object]:
            return self._look(hwnd, parse, None, shows_tooltip, panel_image)[:2]

        if guard is not None:
            wait = guard.watching(wait)

        def has_new() -> bool:
            # Chỉ khi đã mark() trước lần bấm mới biết chắc chuỗi trong bộ đệm có SAU lần bấm.
            # Lần rê trước bị chuột thật chen vào thì chuỗi còn lại có thể là của món khác.
            if not marked or disturbed:
                return False
            return any(found is not None and found.key != previous_key and found.key not in self._worn
                       for found in (parse([record]) for record in self._reader.take().get("records") or []))

        timeout = TIMEOUT_S if timeout is None else timeout
        first_timeout = FIRST_TIMEOUT_S if first_timeout is None else first_timeout
        start = clock()
        log: list[dict] = []
        self.last_attempts = log
        last_item, image, records, panel = None, None, [], None
        total_wait = 0
        attempt = 0
        problem = conflict = ""
        while True:
            attempt += 1
            problem = self.problem(hwnd)
            if problem:
                break
            if guard is not None:
                problem = guard.wait_clear(plain_wait, clock)
                if problem is None:
                    return None
                if problem:
                    break
                disturbed = disturbed or guard.interrupted
            # Game chỉ dựng chuỗi khi tooltip MỞ RA: rê vào lúc tooltip cũ còn mở thì không có chuỗi mới (log máy khác
            # 23/12: sau lần bấm, lần rê đầu chỉ có 0-24 chuỗi dù tooltip hiện). Nên trước MỌI lần rê, kể cả lần đầu
            # nếu tooltip đang mở, phải rê ra chỗ trống và thấy tooltip cũ TẮT. Không thấy tắt (hoặc tab không có chỗ
            # trống) thì GIỮ chuỗi: game có thể vừa dựng muộn sau lần chờ trước (lỗi lần đầu 22/12).
            closed = None
            if neutral is not None and not has_new() and (
                    attempt > 1 or (not self._always_shown and any_open()[0])):
                closed = self._close_tooltip(neutral, any_open, wait, clock)
                if closed is None:
                    return None
                if closed is False and not_closed is not None:
                    not_closed()  # Tab ghi nhớ chữ xanh cố định để không nhầm là tooltip.
            clear = disturbed or (not has_new() if closed is True else attempt == 1 and not marked)
            self._reader.arm(clear=clear)
            hover()
            waited = wait_for_item(self._reader.take, parse, wait=wait, clock=clock,
                                   timeout=max(timeout, first_timeout) if attempt == 1 else timeout)
            if waited is None:
                return None
            item, records, ms = waited
            total_wait += ms
            on_panel = False
            if panel_image is not None:
                item = self._own(hwnd, parse, records, item)
            if item is None and closed is not False:
                item = self._item_on_panel(hwnd, parse, target, wait)
                on_panel = item is not None
            visible, image, panel = self._look(hwnd, parse, item, shows_tooltip, panel_image, target)
            shown_from = clock()
            while item is not None and not visible and clock() - shown_from < VISIBLE_TIMEOUT_S:
                if wait(0.05):
                    return None
                visible, image, panel = self._look(hwnd, parse, item, shows_tooltip, panel_image, target)
            # Bảng đang hiện đã xác nhận đúng món thì có thêm bảng so sánh cũng không sao. Không có bảng của game thì xem
            # lại chuỗi sau khi tooltip hiện: hai món khác nhau là không chắc. Món đã đọc trước lần bấm có thể còn trong
            # bộ đệm khi không xóa được chuỗi, không tính là món thứ hai.
            records = self._reader.take().get("records") or records
            conflict = "" if panel is not None or on_panel else item_conflict(
                records, min_opts=min_opts, ignore=None if clear else previous_key)
            if conflict:
                item = None
            disturbed = guard is not None and guard.disturbed()
            same = item is not None and previous_key is not None and item.key == previous_key
            log.append({"attempt": attempt, "wait_ms": ms, "records": len(records), "complete": item is not None,
                        "tooltip_visible": visible, "same_as_previous": same,
                        "closed_before": closed, "cleared": clear, "disturbed": disturbed, "worn": len(self._worn),
                        "frame": "game" if panel is not None else "ảnh", "from_panel": on_panel, "two_items": bool(conflict)})
            last_item = item
            if item is not None and visible and not same and not disturbed:
                problem = self.problem(hwnd)
                if attempt == 1 and closed is False and not_closed is None and panel is None:
                    self._always_shown = True  # 'Không tắt' mà vẫn đọc được món mới: màu xanh đó không phải tooltip.
                break
            if attempt >= attempts and clock() - start >= deadline_s:
                if disturbed:
                    problem = (f"chuột thật di chuyển trong cửa sổ game lúc đang đọc nên không chắc tooltip là của món "
                               f"cần đọc (sau {attempt} lần rê). Hãy để yên chuột hoặc đưa chuột ra ngoài cửa sổ game")
                elif conflict:
                    problem = f"{conflict} (sau {attempt} lần rê). Hãy cởi món đang mặc cùng loại rồi thử lại"
                elif item is None:
                    problem = (f"Frida không bắt được tooltip đủ dòng sau {attempt} lần rê "
                               f"({missing(records)})")
                elif same:
                    problem = (f"vẫn đọc ra kết quả cũ (giống trước khi bấm) sau {attempt} lần rê "
                               f"/{clock() - start:.1f} s: có thể chưa bấm được, hết nguyên liệu hoặc có hộp thoại che")
                else:
                    problem = (f"tooltip không hiện trong vùng quét của tab sau {attempt} lần rê "
                               "(có thể rê sai món/sai chỗ)")
                break
        if problem and guard is not None:
            problem += f". {guard.describe()}"
        result = FridaItemRead(last_item, problem, log, total_wait, image, panel)
        if problem or self._samples_path is not None:
            self._save_sample(result, records)
        return result

    @classmethod
    def _close_tooltip(cls, neutral, shows_tooltip, wait, clock) -> Optional[bool]:
        """Rê ra chỗ trống (neutral() đổi chỗ mỗi lần gọi) tới khi tooltip cũ tắt. None nếu bị dừng."""
        for _ in range(CLOSE_TRIES):
            neutral()
            if wait(NEUTRAL_WAIT_S):
                return None
            closed = cls._wait_closed(shows_tooltip, wait, clock)
            if closed is not False:
                return closed
        return False

    @staticmethod
    def _wait_closed(shows_tooltip, wait, clock) -> Optional[bool]:
        """Tooltip cũ đã tắt trong vùng của tab chưa (chờ tối đa CLOSE_TIMEOUT_S). None nếu bị dừng."""
        start = clock()
        while True:
            visible, _image = shows_tooltip()
            if not visible:
                return True
            if clock() - start >= CLOSE_TIMEOUT_S:
                return False
            if wait(0.05):
                return None

    def _save_sample(self, result: FridaItemRead, records: list) -> None:
        """Lưu chuỗi tooltip để thu mẫu/chẩn đoán (luôn khi lỗi; mọi lần đọc khi có samples_path). Không ghi chữ chat."""
        try:
            from app_logger import LOGS_DIR
            path = (self._samples_path() if self._samples_path else None) or \
                LOGS_DIR / f"frida_text_{datetime.date.today():%Y-%m-%d}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            row = {"time": datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3], "tab": self.tab,
                   "lines": result.item.lines if result.item else None, "problem": result.problem,
                   "attempts": result.attempts,
                   "records": records_for_log(records)}
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            pass


def describe_read(tab: str, read: FridaItemRead) -> str:
    """Một dòng log: dòng đọc được, thời gian, số lần rê, lỗi."""
    tries = len(read.attempts)
    head = f"[Frida {tab}] chờ {read.wait_ms} ms, rê {tries} lần"
    if tries > 1:
        # Chẩn đoán từng lượt: thời gian chờ, số chuỗi, tooltip có hiện, tooltip cũ đã tắt trước khi rê lại chưa.
        def closed(a):
            return {True: "đã tắt", False: "CHƯA tắt (giữ chuỗi)", None: "—"}[a.get("closed_before")]
        head += " (" + "; ".join(
            f"lần {a['attempt']}: {a['wait_ms']} ms, {a['records']} chuỗi, "
            f"{'đủ dòng' if a['complete'] else 'chưa đủ'}, tooltip {'hiện' if a['tooltip_visible'] else 'không hiện'}, "
            f"trước khi rê: {closed(a)}{', CHUỘT THẬT CHEN VÀO' if a.get('disturbed') else ''}" for a in read.attempts) + ")"
    if read.problem:
        return f"{head} | LỖI: {read.problem}"
    item = read.item
    skill = f" | Kỹ năng: {item.skill}" if item.skill else ""
    return f"{head} | OPT: {' ; '.join(item.opts)}{skill}"
