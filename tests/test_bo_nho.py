"""Đọc OPT Túi B từ bộ nhớ: dựng một vùng nhớ giả đúng cấu trúc của game. Không mở tiến trình game nào."""
import json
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
from loc_loat import Batch, plain

DIGEST = next(iter(mem.BUILDS))
BUILD = mem.BUILDS[DIGEST]
BASE = 0x700000
GAME, SESSION, OWNER, STORE, BAG, CELLS, DATA = (0x2000000 + 0x10000 * i for i in range(7))
DIALOG, CONTROLS, ITEMS, NODES, TEMPLATES, ESSENCE, SKILL_DATA, SKILL_ROWS = (0x3000000 + 0x100000 * i for i in range(8))
# id mẫu OPT: (loại, thấp, cao). Loại 1 Lực Đạo, 9 Sinh Lực, 10 Nội Lực, 61 Kháng Thổ (trị chia 100).
ADDONS = {501: (1, 90, 110), 502: (9, 8000, 9000), 503: (61, 1000, 3000), 504: (10, 4000, 4000)}
FIXED = {601: (9, 7876, 7876), 602: (10, 3873, 3873)}  # Dòng gốc của món.
GROUP, AFFIX = 7001, 7002
SKILL, SKILLS = 2035, {2035: ("Hoàng Thạch", 2), 1353: ("Phong Tống ", 8), 77: ("Chiêu Lạ", 6)}  # id: (tên, phái).
NAME = "Phạn Thiên Chi Thúc-Ngoại"
REAL = [json.loads(line) for line in (Path(__file__).parent / "data" / "tui_b_35_mon_20261225.jsonl").read_text(
    encoding="utf-8").splitlines()]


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


def text16(text, size):
    return text.encode("utf-16-le").ljust(size, b"\0")


def equipment(rands=(50, 100, 50, 0), level=3, template=9001, parts=8, server=True, places=(0, 3, 4, 31), skill=SKILL):
    item = bytearray(0x500)
    struct.pack_into("<I", item, 0, BASE + BUILD["equip"])
    struct.pack_into("<I", item, 0xC, template)
    item[0x94] = 0 if server else 1
    struct.pack_into("<I", item, 0xF8, parts)
    struct.pack_into("<IBBBB", item, 0x18D, GROUP, 7, 2, 100, 100)
    for index, rand in zip(places, rands):
        item[0x18D + 0xF + index], item[0x18D + 0x2F + index] = 1, rand
    item[0x18D + 0x4F] = 1
    struct.pack_into("<IB", item, 0x18D + 0x50, skill, level)
    return item


def lay_table(m, table, buckets, rows):
    """Bảng băm như game. rows: {id: 16 byte sau id trong nút}."""
    slots = {}
    for number, tail in rows.items():
        signed = (number ^ 0xDEADBEEF) - (1 << 32)
        high, low = -(-signed // 127773), signed - -(-signed // 127773) * 127773
        mixed = low * 16807 - high * 2836
        slot = (mixed + 0x7FFFFFFF if mixed < 0 else mixed) & 15
        slots.setdefault(slot - 8 if slot >= 13 else slot, []).append((number, tail))
    chain = [(slot, *row) for slot in sorted(slots) for row in slots[slot]]
    head = buckets + 0x800
    node = lambda n: head if n is None or n >= len(chain) else buckets + 0x1000 + 0x40 * n  # noqa: E731
    first = [next((n for n, row in enumerate(chain) if row[0] >= slot), None) for slot in range(14)]
    m.put(buckets, b"".join(struct.pack("<II", 0, node(n)) for n in first))
    for n, (_slot, number, tail) in enumerate(chain):
        m.put(node(n), struct.pack("<III", node(n + 1), 0, number) + tail)
    m.put(table, struct.pack("<10I", 0, 0, head, len(chain), 0, buckets, buckets + 8 * 14, 0, 15, 13))


def world(items, *, tab=0, packed=(), addons=ADDONS, fixed=FIXED, places=(0, 3, 4, 31), skills=SKILLS, affix=""):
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
            struct.pack_into("<I", item, 0xE8, ESSENCE)
            struct.pack_into("<II", item, 0x478, ESSENCE + 0x1000, 1 if affix else 0)
            m.put(ITEMS + 0x1000 * i, item)
            m.put(ESSENCE, item[0xC:0x10] + text16(NAME, 0x40))
    m.u32(ESSENCE + 0x1000, AFFIX)
    group, tag = bytearray(0x300), bytearray(0x300)
    tag[0x44:0x84] = text16(affix, 0x40)
    for i, number in zip(places, addons):
        struct.pack_into("<I", group, 0xBC + 8 * i, number)
    for i, number in enumerate(fixed):
        struct.pack_into("<I", group, 0x9C + 4 * i, number)
    entries = {mem.GROUP_SPACE: {GROUP: (mem.GROUP_KIND, group), AFFIX: (mem.GROUP_KIND, tag)}, mem.ADDON_SPACE: {}}
    for number, (addon, low, high) in {**addons, **fixed}.items():
        data = bytearray(0x80)
        struct.pack_into("<I", data, 0x44, addon)
        struct.pack_into("<dd", data, 0x4C, low, high)
        entries[mem.ADDON_SPACE][number] = (mem.ADDON_KIND, data)
    where = TEMPLATES
    for space, found in entries.items():
        rows = {}
        for number, (kind, data) in found.items():
            small = pack_literals(data) if number in packed else data
            m.put(where, small)
            m.u32(DATA + 0x1938 + 4 * kind, len(data))
            rows[number] = struct.pack("<IHHI", kind, len(small) if number in packed else 0, 0, where)
            where += 0x1000
        lay_table(m, DATA + 0x17E8 + 0x28 * space, NODES + 0x10000 * space, rows)
    # Bảng kỹ năng: mọi dòng nằm liền nhau, nút chỉ ghi thứ tự.
    m.u32(GAME + 0x1E4, SKILL_DATA)
    m.u32(SKILL_DATA + 0x2C0, SKILL_DATA + 0x1000)
    m.u32(SKILL_DATA + 0x2D0, SKILL_DATA + 0x2000)
    m.u32(SKILL_DATA + 0x1004, SKILL_ROWS)
    m.u32(SKILL_DATA + 0x2004, 0x400)
    lay_table(m, SKILL_DATA + 0xB0, SKILL_DATA + 0x10000, {
        number: struct.pack("<III", 1, i, 0) for i, number in enumerate(skills)})
    m.put(SKILL_ROWS, b"".join(
        (struct.pack("<I", number).ljust(0x48, b"\0") + text16(name, 0x28) + struct.pack("<I", school)).ljust(0x400, b"\0")
        for number, (name, school) in skills.items()))
    return m


def expected(rands=(50, 100, 50, 0), level=3):
    values = [int((high - low + 0.999999) * r / 100 + low) for r, (_k, low, high) in zip(rands, ADDONS.values())]
    return (f"Lực Đạo + {values[0]}", f"Sinh Lực + {values[1]}", f"Kháng Thổ+ {values[2] // 100}%",
            f"Nội Lực + {values[3]}", f"[Thiếu Lâm]Hoàng Thạch+{level}")


class MemoryTests(unittest.TestCase):
    def read(self, m, slot=0):
        bag = mem.BagMemory(m, BASE, DIGEST)
        return bag.item(slot, bag.slots(bag.open_pack(DIALOG))[slot])

    def test_opts_and_skill_are_written_like_the_board(self):
        self.assertEqual(self.read(world([equipment()])).lines, expected())
        self.assertEqual(expected()[:3], ("Lực Đạo + 100", "Sinh Lực + 9000", "Kháng Thổ+ 20%"))

    def test_usage_counts_filled_cells_within_the_capacity_like_the_game(self):
        for tab in mem.PACKS:
            m = world([equipment(), None, equipment(), None, equipment()], tab=tab)
            bag, dialog = mem.BagMemory(m, BASE, DIGEST), {"id": hex(DIALOG)}
            for total, used in ((5, 3), (4, 2)):
                m.u32(BAG + 0x24, total)
                self.assertEqual(bag.usage(dialog), (used, total))
            for total in (0, 6):
                m.u32(BAG + 0x24, total)
                with self.assertRaisesRegex(mem.Unreadable, "sức chứa"):
                    bag.usage(dialog)
        m.u32(DIALOG + 0x288, 9)
        with self.assertRaisesRegex(mem.Unreadable, "thẻ Túi B lạ"):
            bag.usage(dialog)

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
        self.assertEqual(self.read(world([potion])).name, "")
        for item, equip in ((potion, False), (equipment(server=False), True), (equipment(parts=0), True)):
            found = self.read(world([item]))
            self.assertEqual((found.lines, found.equip), ((), equip))

    def test_base_lines_are_split_by_the_games_own_structure(self):
        found = self.read(world([equipment()]))
        self.assertEqual(found.base, ("Sinh Lực + 7876", "Nội Lực + 3873"))
        self.assertEqual((found.opts, found.skills), (expected()[:4], expected()[4:]))
        # Dòng gốc mang tên, trị khác vẫn là dòng gốc; OPT ngẫu nhiên trùng tên với dòng gốc vẫn là OPT.
        other = self.read(world([equipment()], fixed={601: (1, 5, 5), 602: (61, 100, 900)}))
        self.assertEqual((other.base, other.lines), (("Lực Đạo + 5", "Kháng Thổ+ 9%"), expected()))
        self.assertIn("Sinh Lực + 9000", other.opts)

    def test_name_is_the_group_name_then_the_template_name(self):
        self.assertEqual(self.read(world([equipment()])).name, NAME)
        self.assertEqual(self.read(world([equipment()], affix="Cổ ")).name, "Cổ" + NAME)
        m = world([equipment()])
        m.u32(ESSENCE, 1234)  # Mẫu không phải của món này.
        self.assertEqual(self.read(m).name, "")

    def test_unknown_skill_has_no_name_until_it_is_learned(self):
        for skills in ({}, {SKILL: ("Hoàng Thạch", 6)}, {SKILL: ("", 2)}, {SKILL: ("a\x01", 2)}):
            with self.subTest(skills):
                bag = mem.BagMemory(world([equipment()], skills={77: ("X", 2), **skills}), BASE, DIGEST)
                self.assertEqual(bag.skill(SKILL), "")
                bag.learn(SKILL, "[Thiếu Lâm]Hoàng Thạch")
                self.assertEqual(bag.item(0, ITEMS).lines, expected())

    def test_the_owners_35_real_items_all_match_the_board(self):
        """25/12 11:04, PID 14740: dựng lại đúng số liệu thô đã ghi, đọc bằng mã này, so với bảng game lúc rê."""
        addons = {a[0]: (a[1], a[3], a[4]) for row in REAL for a in row["addons"][2:]}
        fixed = {a[0]: (a[1], a[3], a[4]) for a in REAL[0]["addons"][:2]}
        places, schools = {number: i for i, number in enumerate(addons)}, {name: mask for mask, name in mem.SCHOOLS.items()}
        skills = {}
        for row in REAL:
            school, name = row["hover"][-1].rpartition("+")[0].lstrip("[").split("]")
            skills[row["skills"][0][0]] = name, schools[school.strip()]
        items = [equipment([a[2] for a in row["addons"][2:]], row["skills"][0][1], row["template"], 10,
                           places=[places[a[0]] for a in row["addons"][2:]], skill=row["skills"][0][0]) for row in REAL]
        m = world(items, addons=addons, fixed=fixed, places=places.values(), skills=skills)
        cells = mem.BagMemory(m, BASE, DIGEST).cells(dialog(35), range(35))
        self.assertEqual((len(REAL), len(skills)), (35, 28))
        for row, cell in zip(REAL, cells):
            with self.subTest(row["cell"]):
                self.assertEqual(plain(cell.item.lines), plain(row["hover"]))
                self.assertEqual(cell.item.base, ("Sinh Lực + 7876", "Nội Lực + 3873"))
                self.assertEqual(Batch.doubt(cell), "")

    def test_a_cell_is_the_same_only_with_the_same_item_and_opts(self):
        m = world([equipment(), equipment((1, 2, 3, 4)), None])
        batch = Batch(mem.BagMemory(m, BASE, DIGEST))
        snap = SimpleNamespace(dialog=lambda _kind: dialog(3))
        cells = batch.read(snap, range(3))
        self.assertTrue(batch.same(snap, 0, cells[0]))
        self.assertEqual((cells[0].slot, cells[0].pack, cells[2].address), (0, 2, 0))
        change = {"mức OPT": lambda: m.blocks[ITEMS].__setitem__(0x18D + 0x2F, 51),
                  "món khác vào ô": lambda: m.put(CELLS, struct.pack("<3I", ITEMS + 0x1000, ITEMS, 0)),
                  "ô trống": lambda: m.put(CELLS, struct.pack("<3I", 0, 0, 0)),
                  "ô trên màn hình trỏ sang ô kho khác": lambda: m.u32(CONTROLS + 0x12C, 1),
                  "đổi thẻ túi": lambda: m.u32(DIALOG + 0x288, 1)}
        blocks = {k: bytes(v) for k, v in m.blocks.items()}
        for what, act in change.items():
            with self.subTest(what):
                m.blocks = {k: bytearray(v) for k, v in blocks.items()}
                self.assertTrue(batch.same(snap, 0, cells[0]))
                act()
                self.assertFalse(batch.same(snap, 0, cells[0]))

    def test_keep_bag_uses_the_pack_written_in_its_dialog(self):
        m = world([equipment()], tab=1)
        self.assertEqual(mem.PACKS[1], 6)
        m.u32(STORE + 0xC + 4 * 11, BAG)
        bag = mem.BagMemory(m, BASE, DIGEST)
        m.u32(DIALOG + 0x2F0, 11)
        cell, = bag.keep_cells(dialog(1), [0])
        self.assertEqual((cell.pack, cell.item.lines), (11, expected()))
        for strange in (0, 6, 5000):  # 6 là một thẻ của Túi B, không phải Túi Đế Vương.
            m.u32(DIALOG + 0x2F0, strange)
            with self.assertRaisesRegex(mem.Unreadable, "Túi Đế Vương lạ"):
                bag.keep_cells(dialog(1), [0])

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


def dialog(count):
    return {"id": hex(DIALOG), "controls": [{"name": f"Item_{i:02d}", "id": hex(CONTROLS + 0x1000 * i), "mine": True}
                                            for i in range(count)]}


class Tab:
    """Phần của tab Túi B mà bản dò dùng. hover(i) -> dòng trên bảng của ô i, hoặc None."""

    def __init__(self, count, hover):
        self.config = SimpleNamespace()
        self._cursorless_session = self._frida_text_session = lambda _label: nullcontext()
        self._real_cursor_on_game = lambda: False
        board = SimpleNamespace(parts=[(0, "^a335ee" + NAME), (11, "OPT")])
        frames = [SimpleNamespace(center=(i, 0)) for i in range(count)]
        self._layout = SimpleNamespace(pid=1, digest=DIGEST, cells=lambda *_a, **_k: frames,
                                       snapshot=lambda: SimpleNamespace(
                                           dialog=lambda _kind: dialog(count), board_at=lambda _p: (board, False)))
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

    def test_order_does_not_matter_and_base_lines_are_shown_apart(self):
        (verdict, text), table, _tab = self.run_probe(world([equipment()]), 1, lambda _i: (*expected()[3::-1], expected()[4]))
        self.assertEqual(verdict, PASS, text)
        self.assertIn("dòng gốc (không so): Sinh Lực + 7876; Nội Lực + 3873", table)

    def test_wrong_name_fails(self):
        memory = world([equipment()], affix="Cổ")
        (verdict, _text), _table, _tab = self.run_probe(memory, 1, lambda _i: expected())
        self.assertEqual(verdict, FAIL)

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

    def test_memory_is_only_reached_through_the_checked_batch_and_the_probe(self):
        root = Path(mem.__file__).parent
        users = [p.name for p in root.glob("*.py") if "import bag_memory" in (code := p.read_text(encoding="utf-8"))
                 or "from bag_memory" in code]
        self.assertEqual(sorted(users), ["bag_counter.py", "do_bo_nho.py", "loc_loat.py", "vu_khi_bo_nho.py"])


if __name__ == "__main__":
    unittest.main()
