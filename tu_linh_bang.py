"""Bảng Đúc lại Truyền Kỳ của tab Tứ Linh: mở bảng, tìm món, đặt món và nút Rèn lại, đều hỏi thẳng game (chỉ đọc).

Vị trí lấy từ bố cục game (layout_source.py). Tên món và món đang nằm trong ô đúc đọc từ bộ nhớ: ô Img_Equip của bảng này
nhớ túi và số ô y như ô vũ khí của bảng Thần Khí (0xa9a290 gọi cùng các hàm 0xebbf40, 0xebc040, xem vu_khi_bo_nho.py).

Nút 'Cấp T.Bị' và phím B đều bật/tắt: bấm lúc bảng hay túi đang mở là đóng nó. Nên chỉ bấm khi bản chụp ngay lúc đó
cho thấy nó đang đóng, và mỗi bước phải thấy kết quả rồi mới sang bước sau.
"""
from __future__ import annotations

import struct
import time
from typing import Callable, NamedTuple, Optional

from bag_memory import SECTION, BagMemory, ProcessReader, Unreadable, game_base
from layout_source import (BAG_FORGE, FORGE_LEGEND, FORGE_LEGEND_REBUILD, LAYOUT, LEGEND_CONFIRM, LEGEND_ITEM,
                           LEGEND_MATERIAL, artifact_material, bag_cell)
from matcher import normalize_text
from quantity_source import StopProbe
from vu_khi_bo_nho import MAX_PACK, PARTS

POLL_S = 0.05
OPEN_TIMEOUT_S = 2.5   # Chờ một hộp hiện ra sau khi bấm (game có hoạt cảnh mở túi 0,15 giây).
PLACE_TIMEOUT_S = 2.5  # Chờ game đưa món vào ô đúc sau khi bấm chuột phải.
OPEN_BY_HAND = "Hãy tự mở Túi B > Cấp T.Bị > Truyền Kỳ > Đúc lại Truyền Kỳ rồi chạy lại"
BAG_CELLS = [name for name in LAYOUT["bag"][2] if name.startswith("Item_")]


class Stopped(Exception):
    """Người dùng bấm dừng giữa chừng."""


class Piece(NamedTuple):
    """Một món trong túi. data: các bộ OPT gốc, chỉ để biết món có đổi không."""
    pack: int
    slot: int
    template: int
    name: str
    data: bytes

    @property
    def place(self):
        return self.pack, self.slot, self.template


class PieceMemory(BagMemory):
    """Tên và dữ liệu OPT gốc của món, không giải nghĩa từng dòng."""

    def piece(self, pack: int, slot: int, address: int) -> Optional[Piece]:
        """None: không phải trang bị. Đọc hai lần phải giống nhau, để không lấy lúc game đang sửa món."""
        head = self._read(address, 0x10)
        table, template = struct.unpack_from("<I", head)[0], struct.unpack_from("<I", head, 0xC)[0]
        if table != self._equip:
            return None
        size = 0x18D + SECTION * len(PARTS)
        first, second = self._read(address, size), self._read(address, size)
        data = first[0xF8:0xFC] + first[0x18D:]
        if data != second[0xF8:0xFC] + second[0x18D:]:
            raise Unreadable("món đang đổi trong lúc đọc")
        return Piece(pack, slot, template, self._name(address, template), data)

    def placed(self, control: int) -> Optional[Piece]:
        """Món trong ô đúc; None: ô trống."""
        slot, pointer, _, again, high, pack, pack_high = struct.unpack("<7I", self._read(control + 0x12C, 28))
        if not pointer:
            return None
        if high or pack_high or slot != again or pack >= MAX_PACK:
            raise Unreadable(f"ô đặt món sai dạng: ô {slot}/{again}, túi {pack}")
        slots = self.slots(pack)
        found = self.piece(pack, slot, slots[slot]) if slot < len(slots) and slots[slot] else None
        if found is None:
            raise Unreadable(f"túi {pack} không có trang bị ở ô {slot}")
        return found

    def bag(self, dialog: dict) -> dict[int, Optional[Piece]]:
        """{số ô trên màn hình: món} của Túi B; không có ô trống, None là món không phải trang bị hoặc không đọc được."""
        pack = self.open_pack(int(dialog["id"], 16))
        controls = {c["name"]: int(c["id"], 16) for c in dialog["controls"] if c["mine"]}
        slots, found = self.slots(pack), {}
        for index, name in enumerate(BAG_CELLS):
            slot = self.cell_slot(controls[name])
            if slot < len(slots) and slots[slot]:
                try:
                    found[index] = self.piece(pack, slot, slots[slot])
                except Unreadable:
                    found[index] = None
        return found


def open_memory(pid: int, digest: str) -> tuple[PieceMemory, Callable[[], None]]:
    reader = ProcessReader(pid)
    try:
        return PieceMemory(reader, game_base(pid), digest), reader.close
    except BaseException:
        reader.close()
        raise


class LegendBoard:
    """Bảng Đúc lại Truyền Kỳ của MỘT cửa sổ game.

    reader: FridaTabReader. wait(giây) -> True nếu bị dừng. names: {khóa món: tên món}.
    act: đối tượng có _click, _right_click, _press (tab Tứ Linh). who: 'Chuột ảo của tool' hoặc 'Chuột thật'.
    """

    def __init__(self, reader, hwnd: int, act, wait, log, names: dict[str, str], who: str, *, memory=open_memory,
                 clock=time.monotonic):
        self._reader, self._hwnd, self._act, self._wait, self._log = reader, hwnd, act, wait, log
        self._names = {key: normalize_text(name) for key, name in names.items()}
        self._titles, self.who, self._open_memory, self._clock = names, who, memory, clock
        self._memory, self._close = None, lambda: None
        self._warned = False
        self.button = None  # Điểm Rèn lại đã xác minh gần nhất, cũng là chỗ để chuột ảo nghỉ.

    def close(self) -> None:
        close, self._close, self._memory = self._close, lambda: None, None
        close()

    # ---- hỏi game ----

    def look(self):
        return self._reader.look(self._hwnd)

    @staticmethod
    def is_open(snap) -> bool:
        """Hộp con có thể còn cờ hiện khi bảng chứa nó đã đóng."""
        return bool(snap.shown("legend") and snap.shown("forge"))

    @property
    def memory(self) -> PieceMemory:
        if self._memory is None:
            game = self._reader.game()
            if game is None:
                raise StopProbe("chưa hỏi được giao diện game")
            self._memory, self._close = self._open_memory(*game)
        return self._memory

    def key_of(self, name: str) -> str:
        """Khóa món Tứ Linh mà tên game thuộc về; rỗng nếu không phải đúng một món. Tên game có thể kèm +10."""
        text = normalize_text(name)  # Tên nhóm (nếu có) dính liền phía trước, nên chỉ cần có trong chuỗi.
        found = [key for key, wanted in self._names.items() if wanted in text]
        return found[0] if len(found) == 1 else ""

    def placed(self, snap) -> Optional[Piece]:
        return self.memory.placed(int(snap.control(LEGEND_ITEM)[1]["id"], 16))

    # ---- mở bảng ----

    def _pause(self, seconds=POLL_S) -> None:
        if self._wait(seconds):
            raise Stopped

    def _until(self, done, timeout, problem):
        """Bản chụp đầu tiên thỏa `done`; hết giờ thì StopProbe(problem)."""
        start = self._clock()
        while True:
            snap = self.look()
            if done(snap):
                return snap
            if self._clock() - start >= timeout:
                raise StopProbe(problem)
            self._pause()

    def _press_button(self, target, still_needed) -> None:
        """Bấm một nút đã đứng yên qua hai bản chụp. Bỏ qua nếu lúc sắp bấm đã không còn cần."""
        start, previous, reason = self._clock(), None, "chưa đứng yên"
        while self._clock() - start < OPEN_TIMEOUT_S:
            snap = self.look()
            if not still_needed(snap):
                return
            try:
                spot, by = snap.spot(target)
                reason = f"đang bị {by} che" if spot is None else "chưa đứng yên"
            except StopProbe as exc:
                spot, reason = None, str(exc).rstrip(".")
            if spot is not None and spot == previous:
                self._log(f"➡ {self.who} bấm {target} tại {spot} px.")
                self._act._click(*spot)
                return
            previous = spot
            self._pause()
        raise StopProbe(f"Không bấm được {target}: {reason}. {OPEN_BY_HAND}")

    def open(self, auto: bool) -> None:
        """Bảng đang mở thì không bấm gì. auto=False: chỉ kiểm tra."""
        snap = self.look()
        if self.is_open(snap):
            self.button = snap.frame(LEGEND_CONFIRM).center
            self._log("✔ Bảng Đúc lại Truyền Kỳ đang mở (đọc từ game), không bấm mở lại.")
            return
        if not auto:
            raise StopProbe(f"Bảng Đúc lại Truyền Kỳ chưa mở. {OPEN_BY_HAND}, hoặc bật ô tự mở bảng khi bắt đầu")
        if not snap.shown("forge"):
            if not snap.shown("bag"):
                self._log("Túi B đang đóng (đọc từ game) → bấm phím B để mở.")
                self._act._press(ord("B"))
                self._until(lambda s: s.shown("bag"), OPEN_TIMEOUT_S,
                            f"Đã bấm phím B mà Túi B không mở. {OPEN_BY_HAND}")
            self._press_button(BAG_FORGE, lambda s: not s.shown("forge"))
            self._until(lambda s: s.shown("forge"), OPEN_TIMEOUT_S,
                        f"Đã bấm Cấp T.Bị mà bảng Nâng cấp trang bị không mở. {OPEN_BY_HAND}")
        if not self.is_open(self.look()):
            self._open_tab()
        self._log("✔ Đã mở bảng Đúc lại Truyền Kỳ (game xác nhận).")

    def _open_tab(self) -> None:
        def label(snap, target):
            return normalize_text(snap.label("forge", target.control))

        def listed(snap):
            return self.is_open(snap) or label(snap, FORGE_LEGEND_REBUILD) == "duc lai truyen ky"

        snap = self.look()
        if not listed(snap):
            if label(snap, FORGE_LEGEND) != "truyen ky":
                raise StopProbe(f"Không thấy thẻ Truyền Kỳ trên bảng Nâng cấp trang bị. {OPEN_BY_HAND}")
            self._press_button(FORGE_LEGEND, lambda s: not listed(s))
            self._until(listed, OPEN_TIMEOUT_S, f"Đã bấm thẻ Truyền Kỳ mà không thấy thẻ Đúc lại Truyền Kỳ. {OPEN_BY_HAND}")
        self._press_button(FORGE_LEGEND_REBUILD, lambda s: not self.is_open(s))
        self._until(self.is_open, OPEN_TIMEOUT_S,
                    f"Đã bấm thẻ Đúc lại Truyền Kỳ mà bảng không mở (có thể game đang hỏi xác nhận). {OPEN_BY_HAND}")

    # ---- món ----

    def find(self, key: str, saved=None) -> tuple[int, Piece]:
        """(số ô trên màn hình, món) của món cần tẩy trong Túi B. saved: điểm px người dùng đã chọn, để phân xử."""
        title, snap = self._titles[key], self.look()
        if not snap.shown("bag"):
            raise StopProbe(f"Túi B đang đóng nên không tìm được {title}. Hãy mở Túi B rồi chạy lại")
        if self.is_open(snap):
            self.button = snap.frame(LEGEND_CONFIRM).center
        dialog = snap.dialog("bag")
        cells = self.memory.bag(dialog)
        picked = next((i for i in range(len(BAG_CELLS)) if saved and snap.frame(bag_cell(i)).contains(saved)), None)
        found = [i for i, piece in cells.items() if piece is not None and self.key_of(piece.name) == key]
        if picked in found or len(found) == 1:
            index = picked if picked in found else found[0]
        elif found:
            raise StopProbe(f"Túi B đang hiện {len(found)} món {title} (ô {', '.join(str(i + 1) for i in found)}). "
                            "Hãy bấm 'Chọn ô món' vào đúng món cần tẩy")
        elif (piece := cells.get(picked)) is not None and not piece.name:
            index = picked  # Chưa biết tên: bảng thuộc tính phải nói đúng tên trước khi được bấm Rèn lại.
        else:
            other = cells.get(picked)
            raise StopProbe(f"Không thấy {title} trong phần Túi B đang hiện"
                            + (f"; ô đã chọn đang là món {other.name!r}" if other is not None else "")
                            + ". Hãy mở đúng thẻ hoặc cuộn Túi B tới món đó rồi chạy lại")
        return index, cells[index]

    def cell_point(self, index: int, piece: Piece):
        """Điểm rê hoặc bấm vào ô túi, chỉ khi ô đó vẫn đang giữ đúng món."""
        snap = self.look()
        if not snap.shown("bag"):
            raise StopProbe("Túi B đã đóng giữa chừng. Hãy mở lại Túi B rồi chạy lại")
        now = self.memory.bag(snap.dialog("bag")).get(index)
        if now is None or now.place != piece.place:
            raise StopProbe(f"Ô #{index + 1} của Túi B không còn là món đang tẩy (túi bị cuộn, đổi thẻ hoặc sắp xếp lại)")
        spot, by = snap.spot(bag_cell(index))
        if spot is None:
            raise StopProbe(f"Ô #{index + 1} của Túi B đang bị {by} che")
        return spot

    def put(self, index: int, piece: Piece, right_click: bool) -> None:
        """Đưa món vào ô đúc và chờ game xác nhận. Món đã nằm sẵn trong ô thì không bấm."""
        title = piece.name or "món đã chọn"
        now = self._placed_or_stop()
        if now is not None and now.place == piece.place:
            self._log(f"✔ {title} đã nằm sẵn trong ô đúc.")
            return
        spot = self.cell_point(index, piece)
        if not self.is_open(self.look()):  # Bảng đóng mà bấm chuột phải vào món là MẶC món đó.
            raise StopProbe("Bảng Đúc lại Truyền Kỳ đã đóng. Không bấm vào món")
        self._log(f"➡ {self.who} bấm {'phải' if right_click else 'trái'} vào {title} ở ô #{index + 1} Túi B, {spot} px.")
        (self._act._right_click if right_click else self._act._click)(*spot)

        def arrived(snap):
            if not self.is_open(snap):
                raise StopProbe("Bảng Đúc lại Truyền Kỳ đã đóng sau khi bấm vào món")
            try:
                state = self.placed(snap)
            except Unreadable:
                return False
            return state is not None and state.place == piece.place

        self._until(arrived, PLACE_TIMEOUT_S,
                    f"{self.who} đã bấm vào {title} mà game không đưa món vào ô đúc (món bị khóa, hoặc game không nhận cú bấm)"
                    + ("" if right_click else ". Hãy bật ô 'Chọn/đổi món vào ô Đúc bằng Click phải'"))

    def _placed_or_stop(self, snap=None) -> Optional[Piece]:
        snap = snap or self.look()
        if not self.is_open(snap):
            raise StopProbe(f"Bảng Đúc lại Truyền Kỳ đã đóng. {OPEN_BY_HAND}")
        return self.placed(snap)

    def confirm(self, key: str, piece: Piece, shown: str = "") -> Piece:
        """Món trong ô đúc ngay lúc này, sau khi chắc là đúng món cần tẩy. shown: tên trên bảng thuộc tính vừa đọc."""
        return self._check(self._placed_or_stop(), key, piece, shown)

    def _check(self, now, key, piece, shown):
        title = self._titles[key]
        if now is None:
            raise StopProbe(f"Ô đúc đang trống, không có {title}")
        if now.place != piece.place:
            raise StopProbe(f"Trong ô đúc là món khác ({now.name or 'không rõ tên'}), không phải {title} đang tẩy")
        for name in filter(None, (now.name, shown)):
            if self.key_of(name) != key and (name is now.name or self.key_of(name)):
                raise StopProbe(f"Món trong ô đúc là {name!r}, không phải {title}")
        if not now.name and self.key_of(shown) != key:
            raise StopProbe(f"Chưa đọc được tên món trong ô đúc nên không chắc là {title}")
        return now

    # ---- Rèn lại ----

    def roll_point(self, key: str, piece: Piece, before: Piece, saved=None, shown: str = ""):
        """Điểm bấm Rèn lại, chỉ khi trong CÙNG một bản chụp: bảng mở, đúng món, OPT chưa đổi từ lần đọc, đủ nguyên liệu.

        saved: điểm px chọn tay; chỉ dùng khi tâm nút bị che, và phải nằm trong nút thật.
        """
        snap = self.look()
        now = self._check(self._placed_or_stop(snap), key, piece, shown)
        if now.data != before.data:
            raise StopProbe(f"OPT của {self._titles[key]} đã đổi sau lần đọc vừa rồi nên kết quả đọc không còn đúng")
        try:
            have, need = artifact_material(snap, LEGEND_MATERIAL)
        except StopProbe:
            pass  # Chưa rõ số: game tự từ chối nếu thiếu, và OPT không đổi thì tool dừng.
        else:
            if have < need:
                raise StopProbe(f"Hết nguyên liệu Rèn lại ({have}/{need})")
        self.button = self._button_point(snap, saved)
        return self.button

    def _button_point(self, snap, saved):
        frame = snap.frame(LEGEND_CONFIRM)
        inside = saved is not None and frame.contains(saved)
        if saved is not None and not inside and not self._warned:
            self._warned = True
            self._log(f"⚠ Điểm Rèn lại đã chọn tay {tuple(saved)} px nằm NGOÀI nút thật (tâm nút {frame.center} px): "
                      "bỏ điểm đó, bấm theo vị trí của game.")
        spot, by = snap.spot(LEGEND_CONFIRM)
        if spot is None and inside and snap.cover_at(LEGEND_CONFIRM, saved) is None:
            spot = tuple(saved)
        if spot is None:
            raise StopProbe(f"Nút Rèn lại đang bị {by} che")
        return spot
