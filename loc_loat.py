"""Lọc loạt Túi B: đọc OPT cả lưới từ bộ nhớ một lần, đối chiếu với bảng thật, rồi mới cất và hủy. Vòng F7 điều khiển.

Bộ nhớ chỉ được tin sau khi bảng thật xác nhận trong CHÍNH lần chạy này:
    loại món gặp lần đầu           → rê một món loại đó
    mã kỹ năng chưa biết tên       → rê món đó, lấy tên trên bảng
    món đạt                        → rê trước khi cất (hoặc giữ)
Lệch ở bất kỳ món nào, hoặc không đọc được bảng: `broken` có lý do, F7 về cách rê từng món cho phần còn lại của lần chạy.
Món thiếu dữ liệu hoặc khác dạng quen (không đủ 4 OPT và 1 kỹ năng...) thì để yên trong túi.

Ngay trước khi nhấc từng món, fast_destroy gọi `same` để đọc lại đúng ô đó: phải còn đúng món (cùng địa chỉ, cùng dữ liệu).
Mỗi lần F7 (một PID, một cửa sổ) một đối tượng.
"""
from __future__ import annotations

import unicodedata
from collections import Counter
from typing import Optional

from bag_memory import RANDOM_OPTS, SKILLS, BagMemory, Cell, ProcessReader, addon_styles, game_base
from fast_destroy import Known, same_name
from quantity_source import StopProbe


def plain(lines) -> Counter:
    """Bỏ khoảng trắng và kiểu gõ dấu; chữ, số và số dòng phải giống hệt. Không xét thứ tự."""
    return Counter("".join(unicodedata.normalize("NFC", line).split()) for line in lines)


class Batch:
    def __init__(self, memory, close=lambda: None):
        self._memory, self.close = memory, close
        self.broken = ""                      # Lý do thôi dùng bộ nhớ trong lần chạy này.
        self.kinds: set[tuple] = set()        # Loại món đã khớp với bảng thật.
        self.confirmed: set[tuple] = set()    # Từng món đã khớp với bảng thật.
        self.doubted = 0                      # Số món đã để yên vì không chắc.

    @classmethod
    def open(cls, pid: int, digest: str) -> "Batch":
        reader = ProcessReader(pid)
        try:
            return cls(BagMemory(reader, game_base(pid), digest), reader.close)
        except BaseException:
            reader.close()
            raise

    def read(self, snap, indexes) -> list[Cell]:
        return self._memory.cells(snap.dialog("bag"), indexes)

    def same(self, snap, index: int, cell: Cell) -> bool:
        """Ô này vẫn đang chứa đúng món đã đọc, còn nguyên OPT và kỹ năng."""
        try:
            now, = self.read(snap, [index])
        except StopProbe:
            return False
        # So dữ liệu gốc chứ không so chữ: tên kỹ năng có thể vừa được học trong lúc món vẫn y nguyên.
        return (now.item is not None and cell.item is not None and now[:3] == cell[:3] and self.key(now) == self.key(cell)
                and now.item.name == cell.item.name)

    def refresh(self, snap, index: int, cell: Cell) -> Optional[Cell]:
        """Đọc lại một món sau khi vừa biết tên kỹ năng; None nếu món đã đổi hoặc vẫn chưa có tên."""
        now, = self.read(snap, [index])
        return now if now.item is not None and self.key(now) == self.key(cell) and not self.unknown_skill(now) else None

    def known(self, index: int, cell: Cell) -> Known:
        """Cho fast_destroy: món phải hủy và cách kiểm lại nó."""
        return Known(cell.item.name, cell.slot, lambda snap: self.same(snap, index, cell))

    def keep_cell(self, snap, bag: str, index: int) -> Optional[Cell]:
        """Ô `index` của Túi Đế Vương; None nếu không đọc chắc được."""
        try:
            cell, = self._memory.keep_cells(snap.dialog("keep", bag), [index])
        except StopProbe:
            return None
        return None if cell.error else cell

    def stored(self, snap, index: int, cell: Cell, bag: str, keep_index: int) -> bool:
        """Món đã rời đúng ô Túi B và chính món đó đang nằm ở đúng ô Túi Đế Vương."""
        found = self.keep_cell(snap, bag, keep_index)
        return (found is not None and found.item is not None and self.key(found)[1:] == self.key(cell)[1:]
                and found.item.name == cell.item.name and self._left(snap, index, cell))

    def _left(self, snap, index: int, cell: Cell) -> bool:
        try:
            now, = self.read(snap, [index])
        except StopProbe:
            return False
        return now[:2] == cell[:2] and not now.error and (now.item is None or self.key(now) != self.key(cell))

    @staticmethod
    def doubt(cell: Cell) -> str:
        """Lý do không được hủy hay cất món này theo bộ nhớ; rỗng nếu đọc đủ. Chưa xét tên kỹ năng."""
        item = cell.item
        if item is None:
            return cell.error or "không đọc được"
        if not item.equip:
            return "không phải trang bị"
        if len(item.opts) != RANDOM_OPTS or len(item.skills) != SKILLS:
            return f"có {len(item.opts)} OPT và {len(item.skills)} kỹ năng"
        if any(a["type"] not in addon_styles() for a in item.raw["addons"]):
            return "có OPT chưa biết tên"
        return "" if item.name else "không đọc được tên món"

    def unknown_skill(self, cell: Cell) -> bool:
        return not all(self._memory.skill(number) for number, _level in cell.item.raw["skills"])

    def compare(self, cell: Cell, lines: Optional[list[str]], name: str) -> str:
        """So món với bảng thật vừa rê. Rỗng nếu khớp; khi đó loại món, món và tên kỹ năng được coi là đã xác nhận."""
        item = cell.item
        if not lines:
            return "không đọc được bảng món"
        if not same_name(item.name, name):
            return f"tên trong bộ nhớ '{item.name}', trên bảng '{name}'"
        mine, shown = plain(item.lines), plain(lines)
        if self.unknown_skill(cell):
            # Phần đã biết phải khớp; dòng còn lại là kỹ năng, đúng cấp.
            (number, level), = item.raw["skills"]
            mine, skill = plain(item.opts), lines[-1]
            title, plus, shown_level = skill.rpartition("+")
            if not title.strip() or not plus or shown_level.strip() != str(level) or mine != plain(lines[:-1]):
                return f"bộ nhớ: {'; '.join(item.lines)} | bảng: {'; '.join(lines)}"
            self._memory.learn(number, title.strip())
        elif mine != shown:
            return f"bộ nhớ: {'; '.join(item.lines)} | bảng: {'; '.join(lines)}"
        self.kinds.add(item.kind)
        self.confirmed.add(self.key(cell))
        return ""

    @staticmethod
    def key(cell: Cell) -> tuple:
        """Món, không kể đang ở ô nào."""
        return cell.address, cell.item.template, cell.item.raw.get("part")
