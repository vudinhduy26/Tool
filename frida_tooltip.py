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

from tooltip_text import SKILL_LINE_RE, STAT_LINE_RE, TooltipTextReader, clean_text, conflict_text, distinct_items
from virtual_hover import window_pid

_CODE_RE = re.compile(r"\^#?([0-9A-Fa-f]{6})")
_SET_BONUS_RE = re.compile(r"^(sao\s*\d+\s*:|thuộc tính bộ|thuoc tinh bo)", re.IGNORECASE)
# Mô tả thuộc tính bộ trang phục (mẫu thật Tứ Linh 22/12): "Thuộc tính trang phục", "2 Giới Chỉ:", "Trang bị 4 món:".
# Cả chuỗi đó KHÔNG phải OPT của món đang rê nên bị bỏ nguyên chuỗi.
_SET_SECTION_RE = re.compile(r"^(thuộc tính trang phục|trang bị\s*\d+\s*món\s*:|\d+\s+[^:+]{1,30}:\s*$)",
                             re.IGNORECASE)

POLL_S = 0.02          # Hỏi chuỗi mỗi 20 ms.
STABLE_S = 0.04        # Mô tả phải giữ nguyên chừng này (chống chuỗi đang dựng dở).
TIMEOUT_S = 2.0        # Tối đa chờ một mô tả đủ cho mỗi lần rê lại.
FIRST_TIMEOUT_S = 3.0  # Lần rê đầu: game có lúc dựng tooltip muộn (log 22/12 11:11:27, Vũ Khí).
CLOSE_TIMEOUT_S = 1.5  # Sau khi rê ra chỗ trống, chờ tối đa chừng này để thấy tooltip cũ tắt.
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


def parse_item(text: str, *, opt_count: Optional[int] = None, need_skill: bool = False) -> Optional[TooltipItem]:
    """OPT xanh (bỏ dòng thuộc tính bộ) và dòng kỹ năng '[Phái]Tên+N' của MỘT chuỗi mô tả; None nếu chưa đủ.

    opt_count: số OPT bắt buộc (lấy từng ấy dòng xanh ngay trên dòng kỹ năng); None = mọi dòng xanh (>= 1).
    """
    lines = colored_lines(text)
    if any(_SET_SECTION_RE.match(line) for _color, line in lines):
        return None
    skill_idx = next((i for i in range(len(lines) - 1, -1, -1) if SKILL_LINE_RE.match(lines[i][1])), None)
    if need_skill and skill_idx is None:
        return None
    end = skill_idx if skill_idx is not None else len(lines)
    opts = [line for color, line in lines[:end]
            if color and is_green(color) and STAT_LINE_RE.search(line) and not _SET_BONUS_RE.match(line)]
    if opt_count is not None:
        if len(opts) < opt_count:
            return None
        opts = opts[-opt_count:]
    elif not opts:
        return None
    return TooltipItem(tuple(opts), lines[skill_idx][1] if skill_idx is not None else None)


def parse_latest(records: list[dict], **kwargs) -> Optional[TooltipItem]:
    """Mô tả đủ MỚI NHẤT trong các chuỗi đã ghi (tooltip dựng sau cùng thắng)."""
    for record in reversed(records):
        item = parse_item(record.get("out") or "", **kwargs)
        if item is not None:
            return item
    return None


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

    @property
    def ok(self) -> bool:
        return self.item is not None and not self.problem


class FridaTabReader:
    """Phiên Frida chỉ đọc cho một tab. Gắn vào đúng PID game đang chọn; mất hook hoặc đổi PID thì báo lỗi."""

    def __init__(self, tab: str, log: Callable[[str], None], *, reader_factory=None, pid_of=window_pid,
                 samples_path: Callable[[], object] | None = None):
        self.tab = tab
        self._log = log
        self._factory = reader_factory or (lambda: TooltipTextReader(log))
        self._reader: Optional[TooltipTextReader] = None
        self._pid_of = pid_of
        self._samples_path = samples_path
        self._lock = threading.Lock()

    def ensure(self, hwnd: int) -> str:
        """Gắn (hoặc giữ) hook vào PID của cửa sổ game đang chọn. Lỗi thì ném VirtualHoverError."""
        with self._lock:
            if self._reader is None:
                self._reader = self._factory()
            return self._reader.attach(hwnd)

    def detach(self, reason: str = "") -> None:
        with self._lock:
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
             first_timeout: float | None = None, min_opts: int = 2,
             clock: Callable[[], float] = time.perf_counter) -> Optional[FridaItemRead]:
        """Rê và đọc một mô tả mới của đúng món. None nếu bị dừng.

        shows_tooltip(): (tooltip có hiện trong vùng của tab không, ảnh) sau khi Frida đọc xong.
        previous_key: khóa kết quả trước lần bấm; đọc lại y hệt = kết quả cũ, thử lại tới `deadline_s` rồi báo lỗi.
        min_opts: xem item_conflict(); hai món khác nhau trong một lần rê thì không nhận món nào.
        """
        timeout = TIMEOUT_S if timeout is None else timeout
        first_timeout = FIRST_TIMEOUT_S if first_timeout is None else first_timeout
        start = clock()
        log: list[dict] = []
        last_item, image, records = None, None, []
        total_wait = 0
        attempt = 0
        problem = conflict = ""
        while True:
            attempt += 1
            problem = self.problem(hwnd)
            if problem:
                break
            # Lần thử lại: rê ra chỗ trống và chờ tooltip cũ TẮT rồi mới xóa chuỗi đã ghi và rê lại. Không thấy tắt
            # (hoặc tab không có chỗ trống) thì GIỮ chuỗi: game có thể vừa dựng muộn sau lần chờ trước — trước đây
            # arm() xóa mất chuỗi đó và rê lại tại chỗ không làm game dựng lại (lỗi lần đầu 22/12).
            closed = None
            if attempt > 1 and neutral is not None:
                neutral()
                if wait(NEUTRAL_WAIT_S):
                    return None
                closed = self._wait_closed(shows_tooltip, wait, clock)
                if closed is None:
                    return None
            clear = attempt == 1 or closed is True
            self._reader.arm(clear=clear)
            hover()
            waited = wait_for_item(self._reader.take, parse, wait=wait, clock=clock,
                                   timeout=max(timeout, first_timeout) if attempt == 1 else timeout)
            if waited is None:
                return None
            item, records, ms = waited
            total_wait += ms
            visible, image = shows_tooltip()
            # Xem lại chuỗi sau khi tooltip đã hiện: bảng so sánh có thể dựng xong sau lần chờ trên. Chuỗi cũ còn giữ
            # (không xóa được) thì món đã đọc trước lần bấm không tính là món thứ hai.
            records = self._reader.take().get("records") or records
            conflict = item_conflict(records, min_opts=min_opts, ignore=None if clear else previous_key)
            if conflict:
                item = None
            same = item is not None and previous_key is not None and item.key == previous_key
            log.append({"attempt": attempt, "wait_ms": ms, "records": len(records), "complete": item is not None,
                        "tooltip_visible": visible, "same_as_previous": same,
                        "closed_before": closed, "cleared": clear, "two_items": bool(conflict)})
            last_item = item
            if item is not None and visible and not same:
                problem = self.problem(hwnd)
                break
            if attempt >= attempts and clock() - start >= deadline_s:
                if conflict:
                    problem = f"{conflict} (sau {attempt} lần rê). Hãy cởi món đang mặc cùng loại rồi thử lại"
                elif item is None:
                    problem = (f"Frida không bắt được tooltip đủ dòng sau {attempt} lần rê "
                               "(thiếu dòng, chuỗi dở dang hoặc game không hiện tooltip)")
                elif same:
                    problem = (f"vẫn đọc ra kết quả cũ (giống trước khi bấm) sau {attempt} lần rê "
                               f"/{clock() - start:.1f} s: có thể chưa bấm được, hết nguyên liệu hoặc có hộp thoại che")
                else:
                    problem = (f"tooltip không hiện trong vùng quét của tab sau {attempt} lần rê "
                               "(có thể rê sai món/sai chỗ)")
                break
        result = FridaItemRead(last_item, problem, log, total_wait, image)
        if problem or self._samples_path is not None:
            self._save_sample(result, records)
        return result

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
        """Lưu chuỗi thô để thu mẫu/chẩn đoán (luôn khi lỗi; mọi lần đọc khi có samples_path)."""
        try:
            from app_logger import LOGS_DIR
            path = (self._samples_path() if self._samples_path else None) or \
                LOGS_DIR / f"frida_text_{datetime.date.today():%Y-%m-%d}.jsonl"
            path.parent.mkdir(parents=True, exist_ok=True)
            row = {"time": datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3], "tab": self.tab,
                   "lines": result.item.lines if result.item else None, "problem": result.problem,
                   "attempts": result.attempts,
                   # Thu mẫu (bản thử): giữ đủ chuỗi để thấy cả mô tả món lẫn bảng thuộc tính bộ.
                   "records": [r.get("out") for r in (records if self._samples_path else records[-40:])]}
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
            f"trước khi rê: {closed(a)}" for a in read.attempts) + ")"
    if read.problem:
        return f"{head} | LỖI: {read.problem}"
    item = read.item
    skill = f" | Kỹ năng: {item.skill}" if item.skill else ""
    return f"{head} | OPT: {' ; '.join(item.opts)}{skill}"
