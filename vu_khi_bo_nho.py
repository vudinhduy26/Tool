"""Tẩy nhanh Vũ Khí: đọc món trong ô Đúc lại Thần Khí thẳng từ bộ nhớ game (chỉ đọc) và đo thời gian từng bước.

Ô vũ khí (Img_Equip) của bảng Đúc lại nhớ món nằm ở túi nào, ô mấy (0xa8ef30, 0xebbf40, 0xebc040, 0xa87d50):
    +0x12c số ô ("EquipIndex"), +0x130 con trỏ món, +0x138 số ô 64 bit, +0x140 loại túi 64 bit
Món vẫn nằm trong túi đó, đọc như món Túi B (bag_memory.py). Một trang bị có tới 6 bộ OPT cùng dạng nằm liền nhau từ
+0x18d, mỗi bộ có một cờ riêng ở +0xf8 (0x553090). KHÔNG giả định bộ nào là 5 dòng xanh và kỹ năng của bảng: so với bảng
thật rồi mới biết.

Chỉ tin bộ nhớ khi bảng thật đã xác nhận trong cùng lần game chạy: loại món, từng mã OPT, từng mã kỹ năng. Gặp mã chưa
xác nhận, món đạt, hoặc đã CHECK_EVERY lần chưa đối chiếu thì phải rê để so. Lệch MỘT lần là `broken`: về cách rê.
Kết quả mới = dữ liệu OPT của món khác trước lần bấm. Giống hệt thì không bao giờ đoán là mới.
"""
from __future__ import annotations

import datetime
import json
import statistics
import struct
import time
from typing import Callable, NamedTuple, Optional

from bag_memory import SECTION, BagMemory, ProcessReader, Unreadable, addon_styles, game_base
from layout_source import ARTIFACT_CONFIRM, ARTIFACT_ITEM
from loc_loat import plain
from quantity_source import StopProbe
from weapon_scan import OPT_COUNT

PARTS = {flag: 0x18D + SECTION * i for i, flag in enumerate((0x8, 0x10, 0x20, 0x80, 0x200, 0x400))}
ITEM_BYTES = 0x18D + SECTION * len(PARTS)
MAX_PACK = 64
CHECK_EVERY = 40        # Số lần liền chỉ dựa vào bộ nhớ trước khi rê đối chiếu lại một lần.
POLL_S = 0.015
SETTLED_S = 0.03        # Dữ liệu mới phải đứng yên chừng này mới nhận.


class Part(NamedTuple):
    data: bytes
    opts: tuple[str, ...]
    skills: tuple[str, ...]
    addons: list
    numbers: list


class Forged(NamedTuple):
    """Món trong ô Đúc lại ở một thời điểm."""
    pack: int
    slot: int
    address: int
    template: int
    flags: int
    parts: dict            # cờ -> Part, chỉ các bộ có dòng.

    @property
    def place(self) -> tuple:
        return self.pack, self.slot, self.template


class ForgeMemory(BagMemory):
    def forged(self, control: int) -> Forged:
        """Đọc hai lần phải giống nhau, để không lấy dữ liệu lúc game đang sửa món."""
        slot, pointer, _, again, high, pack, pack_high = struct.unpack("<7I", self._read(control + 0x12C, 28))
        if not pointer or high or pack_high or slot != again or pack >= MAX_PACK:
            raise Unreadable(f"ô vũ khí trống hoặc sai dạng: ô {slot}/{again}, túi {pack}")
        slots = self.slots(pack)
        address = slots[slot] if slot < len(slots) else 0
        if not address:
            raise Unreadable(f"túi {pack} không có món ở ô {slot}")
        data = self._read(address, ITEM_BYTES)
        if struct.unpack_from("<I", data)[0] != self._equip or data[0x94]:
            raise Unreadable("món trong ô vũ khí không phải trang bị, hoặc game chưa có dữ liệu máy chủ")
        if self._read(address, ITEM_BYTES) != data:
            raise Unreadable("món đang đổi trong lúc đọc")
        flags, parts = struct.unpack_from("<I", data, 0xF8)[0], {}
        for flag, offset in PARTS.items():
            part = data[offset:offset + SECTION]
            if flags & flag and struct.unpack_from("<I", part)[0]:
                _base, opts, skills, addons, numbers = self._decode(part)
                if opts or skills:
                    parts[flag] = Part(part, opts, skills, [a for a in addons if not a["base"]], numbers)
        return Forged(pack, slot, address, struct.unpack_from("<I", data, 0xC)[0], flags, parts)

    def dump(self, address: int) -> str:
        return self._read(address, ITEM_BYTES).hex()


class WeaponMemory:
    """Bộ nhớ món vũ khí của MỘT PID, kèm những gì bảng thật đã xác nhận."""

    def __init__(self, memory: ForgeMemory, pid: int = 0, close=lambda: None):
        self._memory, self.pid, self.close = memory, pid, close
        self.broken = ""
        self.places: Optional[set[tuple]] = None   # Các cặp (bộ có OPT, bộ có kỹ năng) đã khớp bảng ở mọi lần so.
        self.trusted: set[tuple] = set()
        self.unchecked = 0

    @classmethod
    def open(cls, pid: int, digest: str) -> "WeaponMemory":
        reader = ProcessReader(pid)
        try:
            return cls(ForgeMemory(reader, game_base(pid), digest), pid, reader.close)
        except BaseException:
            reader.close()
            raise

    @staticmethod
    def control(snap) -> int:
        _dialog, control = snap.control(ARTIFACT_ITEM)
        return int(control["id"], 16)

    def read(self, control: int) -> Forged:
        return self._memory.forged(control)

    def _pairs(self, state: Forged) -> list[tuple]:
        every = [(a, b) for a in state.parts for b in state.parts if state.parts[a].opts and state.parts[b].skills]
        return every if self.places is None else [pair for pair in every if pair in self.places]

    def _key(self, state: Forged) -> tuple:
        """Dữ liệu gốc của đúng các bộ mà bảng hiện ra."""
        return tuple(state.parts[flag].data for flag in sorted({flag for pair in self._pairs(state) for flag in pair}))

    def same(self, a: Forged, b: Forged) -> bool:
        return a.place == b.place and a.address == b.address and bool(self._key(a)) and self._key(a) == self._key(b)

    def lines(self, state: Forged) -> Optional[tuple[tuple[str, ...], str]]:
        """(các OPT, kỹ năng) như bảng; None nếu chưa biết chắc đọc bộ nào hoặc thiếu dòng."""
        if not self.places or len(self._pairs(state)) != len(self.places):
            return None
        found = {(state.parts[a].opts, state.parts[b].skills) for a, b in self._pairs(state)}
        if len(found) != 1:
            return None
        (opts, skills), = found
        known = all(add["type"] in addon_styles() for a, _b in self._pairs(state) for add in state.parts[a].addons)
        if len(opts) < OPT_COUNT or len(skills) != 1 or not known:
            return None
        return opts, skills[0]

    def _tokens(self, state: Forged, pairs) -> set[tuple]:
        """Những thứ bảng thật phải xác nhận trước khi tin. Mức trên 100 tính trị theo cách khác nên xác nhận riêng."""
        found = set()
        for a, b in pairs:
            found.add(("món", state.template, state.flags, state.parts[a].data[:4], state.parts[b].data[:4]))
            found |= {("OPT", add["id"], add["rand"] > 100) for add in state.parts[a].addons}
            found |= {("kỹ năng", number) for number, _level in state.parts[b].numbers}
        return found

    def must_check(self, state: Forged) -> str:
        """Vì sao kết quả này phải rê để so với bảng; rỗng = mọi phần đã được bảng xác nhận trước đó."""
        if self.lines(state) is None:
            return "chưa biết chắc cách đọc"
        new = self._tokens(state, self._pairs(state)) - self.trusted
        if new:
            return "gặp lần đầu " + ", ".join(sorted({token[0] for token in new}))
        return f"đã {self.unchecked} lần chưa đối chiếu" if self.unchecked >= CHECK_EVERY else ""

    def compare(self, state: Forged, board: list[str]) -> str:
        """So với bảng thật (các OPT rồi kỹ năng). Rỗng nếu khớp; lệch thì thôi dùng bộ nhớ."""
        opts, skill = plain(board[:-1]), board[-1]
        title, plus, shown = skill.rpartition("+")
        kept, learned = [], {}
        for a, b in self._pairs(state):
            numbers = state.parts[b].numbers
            if len(numbers) != 1 or plain(state.parts[a].opts) != opts:
                continue
            number, level = numbers[0]
            if self._memory.skill(number):
                if plain(state.parts[b].skills) != plain([skill]):
                    continue
            elif title.strip() and plus and shown.strip() == str(level):
                learned[number] = title.strip()
            else:
                continue
            kept.append((a, b))
        if not kept:
            self.broken = "bộ nhớ: " + (" | ".join(
                f"[{flag:x}] {'; '.join(part.opts + part.skills)}" for flag, part in state.parts.items())
                or f"không có bộ OPT nào, cờ {state.flags:x}") + f" || bảng: {'; '.join(board)}"
            return self.broken
        for number, name in learned.items():
            self._memory.learn(number, name)
        self.places = set(kept)
        self.trusted |= self._tokens(state, kept)
        self.unchecked = 0
        return ""

    def wait_new(self, control: int, before: Forged, timeout: float, wait: Callable[[float], bool],
                 clock=time.perf_counter) -> Optional[Forged]:
        """Món có dữ liệu OPT khác `before` và đứng yên. None: hết giờ mà chưa đổi, hoặc bị dừng.

        Chưa chắc đã đủ dòng hay đọc đúng bộ: người gọi phải hỏi must_check()."""
        start, seen, since = clock(), None, 0.0
        while True:
            try:
                now = self.read(control)
            except StopProbe:
                now = None  # Game đang thay món; hết giờ thì người gọi rê để biết.
            if now is not None and now.place != before.place:
                raise StopProbe("Món trong ô Đúc lại không còn là món lúc bấm")
            if now is not None and self._key(now) and self._key(now) != self._key(before):
                if seen is None or not self.same(seen, now):
                    seen, since = now, clock()
                elif clock() - since >= SETTLED_S:
                    return now
            else:
                seen = None
            if clock() - start >= timeout or wait(POLL_S):
                return None

    def save_mismatch(self, folder, state: Forged, board: list[str]) -> None:
        """Dữ liệu gốc của món bị lệch, để sửa cách đọc. Chỉ có dữ liệu món, không có tên nhân vật hay chữ chat."""
        try:
            folder.mkdir(parents=True, exist_ok=True)
            row = {"time": datetime.datetime.now().strftime("%H:%M:%S"), "board": board, "flags": state.flags,
                   "template": state.template, "pack": state.pack, "item": self._memory.dump(state.address),
                   "parts": {f"{flag:x}": [part.opts, part.skills, part.addons, part.numbers]
                             for flag, part in state.parts.items()}}
            with open(folder / f"vu_khi_bo_nho_{datetime.date.today():%Y-%m-%d}.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except (OSError, StopProbe):
            pass


def check_board(snap, point, hover) -> None:
    """Bảng Đúc lại còn mở, nút và ô vũ khí đúng chỗ đã xác minh, không bị che. Sai thì ném StopProbe."""
    for target, center in ((ARTIFACT_CONFIRM, point), (ARTIFACT_ITEM, hover)):
        if snap.frame(target).center != center:
            raise StopProbe(f"{target} đã đổi chỗ")
        by = snap.cover(target)
        if by:
            raise StopProbe(f"{target} đang bị {by} che")


class StepTimer:
    """Thời gian từng bước của một lần tẩy; cứ `every` lần thì tóm tắt một dòng vào log."""

    def __init__(self, log: Callable[[str], None], label: str, every: int = 50, clock=time.perf_counter):
        self._log, self._label, self._every, self._clock = log, label, every, clock
        self._last = clock()
        self._roll: dict[str, float] = {}
        self._rolls: list[dict[str, float]] = []
        self._started = False

    def mark(self, step: str, inner: Optional[dict] = None) -> None:
        """Cộng thời gian từ lần gọi trước vào `step`; inner: {bước con: số giây} nằm trong khoảng đó, tách ra riêng."""
        now = self._clock()
        spent = {name: seconds for name, seconds in (inner or {}).items() if seconds > 0}
        spent[step] = now - self._last - sum(spent.values())
        for name, seconds in spent.items():
            self._roll[name] = self._roll.get(name, 0.0) + seconds
        self._last = now

    def end_roll(self) -> None:
        """Gọi ngay sau khi bấm: khép lần tẩy tính từ sau cú bấm trước. Lần đầu chưa trọn vòng nên bỏ."""
        if self._started:
            self._rolls.append(self._roll)
        self._started, self._roll = True, {}
        if len(self._rolls) >= self._every:
            self.report()

    def report(self) -> None:
        rolls, self._rolls = self._rolls, []
        if not rolls:
            return
        totals = sorted(sum(roll.values()) for roll in rolls)
        steps: dict[str, list[float]] = {}
        for roll in rolls:
            for step, seconds in roll.items():
                steps.setdefault(step, []).append(seconds)
        parts = [f"{step} {statistics.median(found) * 1000:.0f} ms" + (f" ({len(found)} lần)" if len(found) < len(rolls) else "")
                 for step, found in steps.items()]
        self._log(f"Đo thời gian ({self._label}), {len(rolls)} lần tẩy: giữa {statistics.median(totals):.2f} s/lần, "
                  f"nhanh nhất {totals[0]:.2f}, chậm nhất {totals[-1]:.2f}. Từng bước: {'; '.join(parts)}.")
