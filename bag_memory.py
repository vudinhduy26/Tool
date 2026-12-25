"""Đọc OPT và kỹ năng của từng ô Túi B thẳng từ bộ nhớ game, không cần rê. CHỈ ĐỂ KHẢO SÁT.

Chỉ mở tiến trình bằng quyền đọc (ReadProcessMemory): không gắn hook, không gọi hàm nào của game, không ghi, không gửi gì.
Kết quả chưa được đối chiếu trên game thật thì KHÔNG được dùng để quyết định hủy; F7 không dùng tệp này.

Đường đi trong xajh.exe (nền 0x400000), lấy từ mã game:
  g = [0x15282d8]; phiên = [g+0x24]; nhân vật = [phiên+0x90]; kho = [nhân vật+8]          (0x4adf90, 0xa58c40)
  túi loại t = [kho+0xc+4t]                                                                (0x526990)
  Túi B: hộp +0x288 là thẻ đang mở, 0 1 2 3 -> loại 2 6 5 8                                (0xa58ca2)
  ô i = [[túi+0x2c]+4i], số ô = [túi+0x30]                                                 (0x55ac30)
  món: id mẫu +0xc; trang bị có vtable CECIvtrEquip; dữ liệu máy chủ gửi được mở ra ở +0xec (0x553090)
  Cờ các phần ở +0xf8. Bộ OPT chính (0x8) ở +0x18d dài 0x5f byte                           (0x54f640, 0x5506c0):
    +0 id nhóm, +4 cờ, +5 số OPT cố định, +6 mức của 8 OPT cố định, +0xf 32 cờ OPT ngẫu nhiên, +0x2f 32 mức,
    +0x4f số kỹ năng, +0x50 ba cặp (id kỹ năng 4 byte, cấp 1 byte)
  Mẫu nhóm: 8 id OPT cố định ở +0x9c, 32 id OPT ngẫu nhiên ở +0xbc cách nhau 8 byte. Mẫu OPT: loại +0x44, thấp +0x4c,
  cao +0x54. Trị = floor((cao - thấp + 0,999999) x mức / 100 + thấp)                       (desc_utility.lua)
"""
from __future__ import annotations

import ctypes
import json
import math
import struct
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from quantity_source import StopProbe
from weapon_skill_catalog import CATALOG_PATH

IMAGE = 0x400000
BUILDS = {"c6d8bec44f69ba75c29b8a53a48724395227b19e7f6e907759c2f4d74cff43c7": {"game": 0x15282D8, "equip": 0xE3DBA4, "equip_rtti": b".?AVCECIvtrEquip@@\0"}}
PACKS = {0: 2, 1: 6, 2: 5, 3: 8}
MAX_SLOTS = 400
SECTION = 0x5F
GROUP_SPACE, GROUP_KIND, ADDON_SPACE, ADDON_KIND = 6, 0x56, 1, 9
ITEM_SIZE = 0x18D + SECTION


class Unreadable(StopProbe):
    """Dữ liệu trong bộ nhớ không đúng dạng đã biết. Không đoán."""


class Item(NamedTuple):
    slot: int
    template: int
    equip: bool
    lines: tuple[str, ...]   # OPT rồi kỹ năng, viết như bảng thuộc tính.
    raw: dict                # Số gốc để tra khi không khớp.


@lru_cache(maxsize=1)
def addon_styles() -> dict[int, tuple[int, str]]:
    data = json.loads(Path(__file__).with_name("item_addons.json").read_text(encoding="utf-8"))
    return {int(key): (kind, style) for key, (kind, style) in data.items()}


@lru_cache(maxsize=1)
def skill_names() -> dict[int, str]:
    schools = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["schools"]
    return {number: f"[{school}]{name}" for school, entry in schools.items()
            for name, numbers in entry["skills"].items() for number in numbers}


def addon_text(kind: int, value: float) -> str:
    known = addon_styles().get(kind)
    if known is None:
        return f"(OPT loại {kind}) {value:g}"
    group, style = known
    return style % int(value / 100 if group == 4 else value)


def rolled(rand: int, low: float, high: float) -> float:
    """DescUtility:GetEquipRandValue của game."""
    extra = min(max(rand - 100, 0), 500)
    return math.floor((high - low + 0.999999) * min(rand, 100) / 100 + low) * (100 + extra) / 100


def unpack_mppc(data: bytes, size: int) -> bytes:
    """MPPC (RFC 2118): game nén các mẫu chưa dùng tới (0xc79c70) và chỉ bung khi cần. Ở đây bung ra bản sao."""
    bits, total, pos, out = int.from_bytes(data, "big"), len(data) * 8, 0, bytearray()

    def take(count):
        nonlocal pos
        if pos + count > total:
            raise Unreadable("mẫu nén bị cụt")
        pos += count
        return bits >> (total - pos) & ((1 << count) - 1)

    while len(out) < size and total - pos > 7:
        if not take(1):
            out.append(take(7))
        elif not take(1):
            out.append(0x80 | take(7))
        else:
            offset = take(13) + 320 if not take(1) else take(8) + 64 if not take(1) else take(6)
            if total - pos < 1:
                raise Unreadable("mẫu nén bị cụt")
            power = 0
            while take(1):
                power += 1
                if power > 11:
                    raise Unreadable("mẫu nén sai dạng")
            length = 3 if not power else (1 << power + 1) + take(power + 1)
            if not 0 < offset <= len(out):
                raise Unreadable("mẫu nén sai dạng")
            for _ in range(length):
                out.append(out[-offset])
    if len(out) != size:
        raise Unreadable(f"mẫu nén bung ra {len(out)} byte, cần {size}")
    return bytes(out)


class ProcessReader:
    """Đọc bộ nhớ của MỘT PID. Chỉ xin quyền đọc nên không thể ghi hay chạy gì trong game."""
    ACCESS = 0x0010  # PROCESS_VM_READ

    def __init__(self, pid: int):
        self._api = ctypes.WinDLL("kernel32", use_last_error=True)
        self._api.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        self._api.OpenProcess.restype = wintypes.HANDLE
        self._api.CloseHandle.argtypes = (wintypes.HANDLE,)
        self._api.ReadProcessMemory.argtypes = (wintypes.HANDLE, wintypes.LPCVOID, wintypes.LPVOID, ctypes.c_size_t,
                                                ctypes.POINTER(ctypes.c_size_t))
        self._handle = self._api.OpenProcess(self.ACCESS, False, pid)
        if not self._handle:
            raise StopProbe(f"Không mở được PID {pid} để đọc (lỗi Windows {ctypes.get_last_error()}). Game chạy quyền Admin "
                            "thì công cụ cũng phải chạy quyền Admin.")

    def __call__(self, address: int, size: int) -> bytes:
        buffer, done = ctypes.create_string_buffer(size), ctypes.c_size_t()
        if not self._api.ReadProcessMemory(self._handle, address, buffer, size, ctypes.byref(done)) or done.value != size:
            raise Unreadable(f"không đọc được {size} byte ở 0x{address:x}")
        return buffer.raw

    def close(self) -> None:
        if self._handle:
            self._api.CloseHandle(self._handle)
            self._handle = None


class BagMemory:
    """read(địa chỉ, số byte) -> bytes; base: nền của xajh.exe trong tiến trình; digest: SHA-256 đã kiểm của game."""

    def __init__(self, read, base: int, digest: str):
        if digest not in BUILDS:
            raise StopProbe(f"Bản game chưa đối chiếu dữ liệu món, SHA-256 {digest}")
        self._read, self._base, self._build = read, base, BUILDS[digest]
        self._equip = base + self._build["equip"]
        # vtable[-1] -> Complete Object Locator -> TypeDescriptor -> tên lớp.
        kind = self._u32(self._u32(self._equip - 4) + 12)
        name = self._build["equip_rtti"]
        if read(kind + 8, len(name)) != name:
            raise StopProbe("Tệp đúng SHA-256 nhưng lớp trang bị trong bộ nhớ khác. Không đọc.")

    def _u32(self, address: int) -> int:
        return struct.unpack("<I", self._read(address, 4))[0]

    def _pointer(self, address: int, what: str) -> int:
        value = self._u32(address)
        if value < 0x10000:
            raise Unreadable(f"chưa có {what}")
        return value

    def open_pack(self, dialog: int) -> int:
        """Loại túi của thẻ đang mở trên hộp Túi B."""
        tab = self._u32(dialog + 0x288)
        if tab not in PACKS:
            raise Unreadable(f"thẻ Túi B lạ: {tab}")
        return PACKS[tab]

    def cell_slot(self, control: int) -> int:
        """Số ô trong kho mà một ô trên màn hình đang hiện (0xa58c71 đọc cùng chỗ này khi bấm vào ô)."""
        return self._u32(control + 0x12C)

    def slots(self, pack: int) -> list[int]:
        """Con trỏ món của mọi ô, 0 là ô trống."""
        game = self._pointer(self._base + self._build["game"] - IMAGE, "đối tượng game")
        session = self._pointer(game + 0x24, "phiên chơi")
        owner = self._pointer(session + 0x90, "nhân vật")
        store = self._pointer(owner + 8, "kho đồ")
        bag = self._pointer(store + 0xC + 4 * pack, f"túi loại {pack}")
        count = self._u32(bag + 0x30)
        if not 0 < count <= MAX_SLOTS:
            raise Unreadable(f"túi loại {pack} có {count} ô")
        return list(struct.unpack(f"<{count}I", self._read(self._pointer(bag + 0x2C, "mảng ô"), 4 * count)))

    def _template(self, space: int, number: int, kind: int, size: int) -> bytes:
        """Tra bảng băm mẫu như game (0xc80b00, 0xc806c0) nhưng chỉ đọc: không cho game bung mẫu nén."""
        game = self._pointer(self._base + self._build["game"] - IMAGE, "đối tượng game")
        data = self._pointer(game + 0x1AC, "bảng mẫu")
        table = data + 0x17E8 + 0x28 * space
        head, buckets, end = self._u32(table + 8), self._u32(table + 0x14), self._u32(table + 0x18)
        mask, limit = struct.unpack("<II", self._read(table + 0x20, 8))
        key = number ^ 0xDEADBEEF
        key -= (key & 0x80000000) << 1
        quotient = int(key / 127773)
        mixed = (key - quotient * 127773) * 16807 - quotient * 2836
        if mixed < 0:
            mixed += 0x7FFFFFFF
        index = mixed & mask
        if limit <= index:
            index -= (mask >> 1) + 1
        if not 0 <= index < (end - buckets) // 8 - 1:
            raise Unreadable("bảng mẫu sai dạng")
        node, last = self._u32(buckets + 8 * index + 4), self._u32(buckets + 8 * index + 12)
        for _ in range(1000):
            if node in (head, last):
                break
            following, _back, found, found_kind, packed, _pad, address = struct.unpack("<IIIIHHI", self._read(node, 24))
            if found == number:
                if found_kind != kind:
                    raise Unreadable(f"mẫu {number} thuộc loại {found_kind}, cần {kind}")
                if not packed:
                    return self._read(address, size)
                full = self._u32(data + 0x1938 + 4 * kind)
                if not size <= full <= 0x2000:
                    raise Unreadable(f"mẫu {number} dài {full} byte")
                return unpack_mppc(self._read(address, packed), full)[:size]
            node = following
        raise Unreadable(f"không thấy mẫu {number}")

    def _addon(self, number: int, rand: int) -> tuple[str, dict]:
        data = self._template(ADDON_SPACE, number, ADDON_KIND, 0x64)
        kind = struct.unpack_from("<I", data, 0x44)[0]
        low, high = struct.unpack_from("<dd", data, 0x4C)
        value = rolled(rand, low, high)
        return addon_text(kind, value), {"id": number, "type": kind, "rand": rand, "low": low, "high": high, "value": value}

    def item(self, slot: int, address: int) -> Item:
        """Đọc hai lần phải giống nhau, để không lấy dữ liệu lúc game đang sửa món."""
        head = self._read(address, 0x10)
        table, template = struct.unpack_from("<I", head)[0], struct.unpack_from("<I", head, 0xC)[0]
        if table != self._equip:
            return Item(slot, template, False, (), {})
        data = self._read(address, ITEM_SIZE)
        if self._read(address, ITEM_SIZE) != data:
            raise Unreadable("món đang đổi trong lúc đọc")
        raw = {"no_server_data": data[0x94] != 0, "parts": struct.unpack_from("<I", data, 0xF8)[0], "addons": [], "skills": []}
        if raw["no_server_data"] or not raw["parts"] & 8:
            return Item(slot, template, True, (), raw)
        part = data[0x18D:]
        group, flags, fixed = struct.unpack_from("<IBB", part)
        if fixed > 8 or part[0x4F] > 3:
            raise Unreadable(f"bộ OPT sai dạng: {part.hex()}")
        raw |= {"group": group, "flags": flags}
        if not group:
            return Item(slot, template, True, (), raw)
        ids = self._template(GROUP_SPACE, group, GROUP_KIND, 0xBC + 8 * 32)
        wanted = []
        for i in range(fixed if flags & 1 else 0):
            number = struct.unpack_from("<I", ids, 0x9C + 4 * i)[0]
            if not number:
                break
            wanted.append((number, part[6 + i]))
        wanted += [(struct.unpack_from("<I", ids, 0xBC + 8 * i)[0], part[0x2F + i]) for i in range(32) if part[0xF + i]]
        lines = []
        for number, rand in wanted:
            line, detail = self._addon(number, rand)
            lines.append(line)
            raw["addons"].append(detail)
        for i in range(part[0x4F]):
            number, level = struct.unpack_from("<IB", part, 0x50 + 5 * i)
            lines.append(f"{skill_names().get(number, f'(kỹ năng {number})')}+{level}")
            raw["skills"].append([number, level])
        return Item(slot, template, True, tuple(lines), raw)
