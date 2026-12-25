"""Đọc OPT Túi B từ bộ nhớ: dựng một vùng nhớ giả đúng cấu trúc của game. Không mở tiến trình game nào."""
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import bag_memory as mem
import do_bo_nho as probe
import kiem_tra_doc
from kiem_tra_doc import FAIL, PASS, Report

DIGEST = next(iter(mem.BUILDS))
BUILD = mem.BUILDS[DIGEST]
BASE = 0x700000
GAME, SESSION, OWNER, STORE, BAG, CELLS, DATA = (0x2000000 + 0x10000 * i for i in range(7))
DIALOG, CONTROLS, ITEMS, NODES, TEMPLATES = (0x3000000 + 0x100000 * i for i in range(5))
# id mẫu OPT: (loại, thấp, cao). Loại 1 Lực Đạo, 9 Sinh Lực, 10 Nội Lực, 61 Kháng Thổ (trị chia 100).
ADDONS = {501: (1, 90, 110), 502: (9, 8000, 9000), 503: (61, 1000, 3000), 504: (10, 4000, 4000)}
GROUP = 7001
SKILL = next(number for number, name in mem.skill_names().items() if name.startswith("[Hoa Sơn]"))


def pack_literals(data):
    """Nén MPPC chỉ bằng ký tự thẳng."""
    bits = "".join(f"0{b:07b}" if b < 0x80 else f"10{b & 0x7f:07b}" for b in data)
    bits += "0" * (-len(bits) % 8)
    return bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))


class Memory:
    def __init__(self):
        self.blocks = {}
        self.reads = 0

    def put(self, address, data):
        self.blocks[address] = bytearray(data)

    def u32(self, address, value):
        self.put(address, struct.pack("<I", value))

    def __call__(self, address, size):
        self.reads += 1
        for start, data in self.blocks.items():
            if start <= address and address + size <= start + len(data):
                return bytes(data[address - start:address - start + size])
        raise mem.Unreadable(f"không đọc được {size} byte ở 0x{address:x}")


def equipment(rands=(50, 100, 50, 0), level=3, template=9001, parts=8, server=True):
    item = bytearray(0x500)
    struct.pack_into("<I", item, 0, BASE + BUILD["equip"])
    struct.pack_into("<I", item, 0xC, template)
    item[0x94] = 0 if server else 1
    struct.pack_into("<I", item, 0xF8, parts)
    struct.pack_into("<IB", item, 0x18D, GROUP, 6)
    for index, rand in zip((0, 3, 4, 31), rands):
        item[0x18D + 0xF + index], item[0x18D + 0x2F + index] = 1, rand
    item[0x18D + 0x4F] = 1
    struct.pack_into("<IB", item, 0x18D + 0x50, SKILL, level)
    return item


def world(items, *, tab=0, packed=()):
    m = Memory()
    kind = 0x1500000
    m.u32(BASE + BUILD["equip"] - 4, 0x1400000)
    m.u32(0x1400000 + 12, kind)
    m.put(kind + 8, BUILD["equip_rtti"])
    m.u32(BASE + BUILD["game"] - mem.IMAGE, GAME)
    m.u32(GAME + 0x24, SESSION)
    m.u32(GAME + 0x1AC, DATA)
    m.u32(SESSION + 0x90, OWNER)
    m.u32(OWNER + 8, STORE)
    m.u32(STORE + 0xC + 4 * mem.PACKS[tab], BAG)
    m.u32(BAG + 0x2C, CELLS)
    m.u32(BAG + 0x30, len(items))
    m.u32(DIALOG + 0x288, tab)
    m.put(CELLS, struct.pack(f"<{len(items)}I", *(ITEMS + 0x1000 * i if item else 0 for i, item in enumerate(items))))
    for i, item in enumerate(items):
        m.u32(CONTROLS + 0x1000 * i + 0x12C, i)
        if item:
            m.put(ITEMS + 0x1000 * i, item)
    group = bytearray(0x300)
    for i, number in zip((0, 3, 4, 31), ADDONS):
        struct.pack_into("<I", group, 0xBC + 8 * i, number)
    entries = {(mem.GROUP_SPACE, GROUP): (mem.GROUP_KIND, group)}
    for number, (addon, low, high) in ADDONS.items():
        data = bytearray(0x80)
        struct.pack_into("<I", data, 0x44, addon)
        struct.pack_into("<dd", data, 0x4C, low, high)
        entries[mem.ADDON_SPACE, number] = (mem.ADDON_KIND, data)
    where = 0
    for space in (mem.GROUP_SPACE, mem.ADDON_SPACE):
        table, buckets = DATA + 0x17E8 + 0x28 * space, NODES + 0x10000 * space
        rows = {}
        for (owner, number), value in entries.items():
            if owner == space:
                signed = (number ^ 0xDEADBEEF) - (1 << 32)
                high, low = -(-signed // 127773), signed - -(-signed // 127773) * 127773
                mixed = low * 16807 - high * 2836
                slot = (mixed + 0x7FFFFFFF if mixed < 0 else mixed) & 15
                rows.setdefault(slot - 8 if slot >= 13 else slot, []).append((number, *value))
        chain = [(slot, *row) for slot in sorted(rows) for row in rows[slot]]
        node = lambda n: buckets + 0x1000 + 0x40 * n  # noqa: E731, B023
        head = buckets + 0x800
        first = [next((n for n, row in enumerate(chain) if row[0] >= slot), None) for slot in range(14)]
        m.put(buckets, b"".join(struct.pack("<II", 0, head if n is None else node(n)) for n in first))
        for n, (_slot, number, owner, data) in enumerate(chain):
            address = TEMPLATES + 0x1000 * where
            where += 1
            small = pack_literals(data) if number in packed else data
            m.put(address, small)
            m.u32(DATA + 0x1938 + 4 * owner, len(data))
            m.put(node(n), struct.pack("<IIIIHHI", node(n + 1) if n + 1 < len(chain) else head, 0, number, owner,
                                       len(small) if number in packed else 0, 0, address))
        m.put(table, struct.pack("<10I", 0, 0, head, len(chain), 0, buckets, buckets + 8 * 14, 0, 15, 13))
    return m


def expected(rands=(50, 100, 50, 0), level=3):
    values = [int((high - low + 0.999999) * r / 100 + low) for r, (_k, low, high) in zip(rands, ADDONS.values())]
    return (f"Lực Đạo + {values[0]}", f"Sinh Lực + {values[1]}", f"Kháng Thổ+ {values[2] // 100}%",
            f"Nội Lực + {values[3]}", f"{mem.skill_names()[SKILL]}+{level}")


class MemoryTests(unittest.TestCase):
    def read(self, m, slot=0):
        bag = mem.BagMemory(m, BASE, DIGEST)
        return bag.item(slot, bag.slots(bag.open_pack(DIALOG))[slot])

    def test_opts_and_skill_are_written_like_the_board(self):
        self.assertEqual(self.read(world([equipment()])).lines, expected())
        self.assertEqual(expected()[:3], ("Lực Đạo + 100", "Sinh Lực + 9000", "Kháng Thổ+ 20%"))

    def test_every_tab_uses_its_own_pack(self):
        for tab in mem.PACKS:
            with self.subTest(tab):
                self.assertEqual(self.read(world([equipment()], tab=tab)).lines, expected())
        with self.assertRaisesRegex(mem.Unreadable, "thẻ Túi B lạ"):
            m = world([equipment()])
            m.u32(DIALOG + 0x288, 4)
            self.read(m)

    def test_templates_the_game_has_not_unpacked_yet(self):
        self.assertEqual(self.read(world([equipment()], packed=(501, 503, GROUP))).lines, expected())

    def test_mppc_copies(self):
        # RFC 2118: 'a' 'b' 'c', rồi chép 6 byte cách 3: 1111 + 000011, độ dài 6 = 10 + 10.
        bits = "".join(f"0{b:07b}" for b in b"abc") + "1111000011" + "1010"
        data = int(bits + "0" * (-len(bits) % 8), 2).to_bytes(-(-len(bits) // 8), "big")
        self.assertEqual(mem.unpack_mppc(data, 9), b"abcabcabc")
        for broken in (data[:2], b"\xf0\x00\x00", b"\xff" * 8):
            with self.assertRaises(mem.Unreadable):
                mem.unpack_mppc(broken, 9)

    def test_other_items_and_items_without_server_data_have_no_lines(self):
        potion = equipment()
        struct.pack_into("<I", potion, 0, BASE + 0x1234)
        for item, equip in ((potion, False), (equipment(server=False), True), (equipment(parts=0), True)):
            found = self.read(world([item]))
            self.assertEqual((found.lines, found.equip), ((), equip))

    def test_strange_data_is_refused_not_guessed(self):
        bad = equipment()
        bad[0x18D + 0x4F] = 9
        with self.assertRaisesRegex(mem.Unreadable, "sai dạng"):
            self.read(world([bad]))
        lost = equipment()
        struct.pack_into("<I", lost, 0x18D, 4242)
        with self.assertRaisesRegex(mem.Unreadable, "không thấy mẫu 4242"):
            self.read(world([lost]))
        with self.assertRaisesRegex(mem.StopProbe, "chưa đối chiếu"):
            mem.BagMemory(world([]), BASE, "0" * 64)
        m = world([equipment()])
        m.put(0x1500000 + 8, b".?AVSomethingElse@@\0\0\0")
        with self.assertRaisesRegex(mem.StopProbe, "lớp trang bị"):
            mem.BagMemory(m, BASE, DIGEST)

    def test_real_process_is_opened_for_reading_only(self):
        """Tiến trình 32-bit do chính test mở, không phải game."""
        self.assertEqual(mem.ProcessReader.ACCESS, 0x0010)
        child = subprocess.Popen([r"C:\Windows\SysWOW64\cmd.exe", "/c", "pause"], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            child.stdout.read(1)
            reader = mem.ProcessReader(child.pid)
            self.addCleanup(reader.close)
            self.assertEqual(reader(probe.game_base(child.pid), 2), b"MZ")
            with self.assertRaises(mem.Unreadable):
                reader(0x10, 4)
        finally:
            child.communicate(b"\n", timeout=10)


class Tab:
    """Phần của tab Túi B mà bản dò dùng. hover(i) -> dòng trên bảng của ô i, hoặc None."""

    def __init__(self, count, hover):
        self.config = SimpleNamespace()
        self._cursorless_session = self._frida_text_session = lambda _label: nullcontext()
        self._real_cursor_on_game = lambda: False
        dialog = {"id": hex(DIALOG), "controls": [{"name": f"Item_{i:02d}", "id": hex(CONTROLS + 0x1000 * i), "mine": True}
                                                  for i in range(count)]}
        frames = [SimpleNamespace(center=(i, 0)) for i in range(count)]
        self._layout = SimpleNamespace(pid=1, digest=DIGEST, cells=lambda *_a, **_k: frames,
                                       snapshot=lambda: SimpleNamespace(dialog=lambda _kind: dialog))
        self.hover, self.hovered = hover, []
        self._check_leftover = lambda: None

    def _frida_read_slot(self, index, _x, _y, _region, previous=None):
        self.hovered.append(index)
        lines = self.hover(index)
        return {"lines": lines and list(lines), "game_board": lines is not None, "slot_ms": 1}


class ProbeTests(unittest.TestCase):
    def run_probe(self, memory, count, hover):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        report, tab = Report(Path(folder.name)), Tab(count, hover)
        with patch("layout_source.bounds", lambda _frames: (0, 0, 1, 1)):
            probe.check(tab, report, threading.Event(), time.perf_counter() + 60, reader=lambda _pid: memory,
                        base_of=lambda _pid: BASE)
        path = Path(folder.name) / "doichieu.txt"
        return report.results[probe.NAME], path.read_text(encoding="utf-8") if path.exists() else "", tab

    def test_matching_bag_passes_and_empty_cells_are_not_hovered(self):
        items = [equipment(), None, equipment((1, 2, 3, 4), 5)]
        (verdict, text), table, tab = self.run_probe(world(items), 3, lambda i: expected() if i == 0 else expected((1, 2, 3, 4), 5))
        self.assertEqual((verdict, tab.hovered), (PASS, [0, 2]), text)
        self.assertIn("2/2 món khớp", text)
        self.assertIn(expected()[0], table)
        self.assertTrue(tab.config.scan_only)

    def test_one_wrong_number_fails(self):
        (verdict, text), table, _tab = self.run_probe(world([equipment()]), 1, lambda _i: expected((51, 100, 55, 0)))
        self.assertEqual(verdict, FAIL)
        self.assertIn("KHÁC", table)

    def test_data_that_appears_only_after_hover_is_reported(self):
        memory = world([equipment(server=False)])

        def hover(_index):
            memory.put(ITEMS, equipment())
            return expected()
        (verdict, text), table, _tab = self.run_probe(memory, 1, hover)
        self.assertEqual(verdict, FAIL)
        self.assertIn("1 món có dữ liệu đổi sau khi rê", text)
        self.assertIn("ĐỔI sau khi rê", table)

    def test_unreadable_item_is_not_counted_as_a_match(self):
        bad = equipment()
        bad[0x18D + 0x4F] = 9
        (verdict, text), _table, _tab = self.run_probe(world([bad]), 1, lambda _i: expected())
        self.assertNotEqual(verdict, PASS)
        self.assertIn("1 không so được", text)

    def test_leftover_question_box_stops_before_hovering(self):
        tab = Tab(1, lambda _i: expected())
        tab._check_leftover = Mock(side_effect=ValueError("trong game còn hộp hỏi hủy món đang mở"))
        with tempfile.TemporaryDirectory() as folder, patch("layout_source.bounds", lambda _frames: (0, 0, 1, 1)):
            report = Report(Path(folder))
            probe.check(tab, report, threading.Event(), time.perf_counter() + 60, reader=lambda _pid: self.fail("đã đọc"),
                        base_of=lambda _pid: BASE)
        self.assertEqual((report.results[probe.NAME][0], tab.hovered), (FAIL, []))
        self.assertIn("còn hộp hỏi hủy món", report.results[probe.NAME][1])

    def test_pid_flag(self):
        self.assertEqual(kiem_tra_doc.pid_argument([probe.FLAG, "12"], probe.FLAG), 12)
        with self.assertRaisesRegex(ValueError, "--do-bo-nho"):
            kiem_tra_doc.pid_argument([probe.FLAG], probe.FLAG)

    def test_f7_never_uses_the_memory_reader(self):
        root = Path(mem.__file__).parent
        users = [p.name for p in root.glob("*.py") if "bag_memory" in p.read_text(encoding="utf-8")]
        self.assertEqual(sorted(users), ["do_bo_nho.py"])


if __name__ == "__main__":
    unittest.main()
