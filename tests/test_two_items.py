"""Bảng so sánh với món đang mặc: game dựng nó SAU bảng của món đang rê, nên chuỗi mới nhất là của món đang mặc.
Không phân biệt chắc chắn được thì không hủy, không bấm tẩy/rèn."""
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import frida_tooltip as ft
import scan_only as so
from test_bag_frida_filter import GOOD, LOW_SKILL, OTHER_SECT, simulate
from test_frida_only import GRID, ITEM_A, ITEM_B, NOISE, SLOTS, FakeGame, fast, make_tab
from test_frida_tabs import SET_REAL, T1, T2, W1, W2, tab_reader, tu_linh_tab
from tooltip_text import bag_conflict, bag_tooltip_lines, clean_text, parse_bag_tooltip

WORN = OTHER_SECT                                 # Món đang mặc: bộ lọc nói HỦY.
NO_SKILL = LOW_SKILL.rsplit("\r", 1)[0]           # Món đang rê không có dòng kỹ năng.
THREE_OPTS = "^1EFF00Lực Đạo + 210\rNội Lực + 4102\rKhí hải + 170\r^BBBBBB[Hoa Sơn]Hữu Phong+3"


def recs(*texts):
    return [{"out": text} for text in texts]


def newest(records):
    """Cách chọn cũ của main_exe 39d4689: chuỗi đủ dòng mới nhất."""
    return next(found for r in reversed(records) if (found := bag_tooltip_lines(clean_text(r["out"]))))


class BagStringTests(unittest.TestCase):
    def test_old_rule_took_the_worn_item(self):
        records = recs(GOOD, WORN)
        self.assertEqual(newest(records)[-1], "[Thiếu Lâm ]Nhất Thượng+3")  # Món đang rê là GOOD.
        self.assertIsNone(parse_bag_tooltip(records))
        self.assertIn("[Hoa Sơn]Hữu Phong+3 || ", bag_conflict(records))

    def test_order_does_not_matter(self):
        self.assertIsNone(parse_bag_tooltip(recs(WORN, GOOD)))

    def test_hovered_item_without_full_lines_is_not_replaced_by_the_worn_one(self):
        for hovered in (NO_SKILL, THREE_OPTS):
            with self.subTest(hovered=hovered):
                self.assertIsNone(parse_bag_tooltip(recs(hovered, WORN)))

    def test_separate_lines_of_two_items(self):
        records = recs(*GOOD.split("\r"), *WORN.split("\r"))
        self.assertIsNone(parse_bag_tooltip(records))

    def test_one_item_built_in_steps_or_twice_is_one_item(self):
        # Dựng dở ở mọi chỗ, trừ giữa một mã màu.
        steps = [GOOD[:cut] for cut in range(20, len(GOOD)) if not re.search(r"\^[0-9A-Fa-f]{0,5}$", GOOD[:cut])]
        lines = parse_bag_tooltip(recs(NOISE, *steps, "Lực Đạo + 210", GOOD, SET_REAL, GOOD, "^ffffff" + GOOD))
        self.assertEqual(lines[-1], "[Hoa Sơn]Hữu Phong+3")

    def test_effect_text_with_numbers_is_not_an_item(self):
        text = "Tăng 5% sát thương trong 10 giây\rMỗi tầng + 120 Ngoại Công, tối đa + 600"
        self.assertEqual(parse_bag_tooltip(recs(text, GOOD))[-1], "[Hoa Sơn]Hữu Phong+3")


class CompareGame(FakeGame):
    """Rê vào ô có đồ thì sau bảng của ô, game dựng thêm bảng của món đang mặc."""

    def __init__(self, items, worn, *, late=0):
        super().__init__(items)
        self.worn, self.late = worn, late

    def take(self):
        result = super().take()
        if self.items.get(self.hover) and self.polls == self.build_polls + 1 + self.late:
            self.records.append({"out": self.worn})
            result["records"] = list(self.records)
        return result


class SlotReadTests(unittest.TestCase):
    def read(self, game, **kwargs):
        patches = fast()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        tab = make_tab(game)
        return tab._frida_read_slot(0, *SLOTS[0], GRID, **kwargs)

    def test_comparison_table_gives_no_result_and_a_reason(self):
        read = self.read(CompareGame({0: GOOD}, WORN))
        self.assertIsNone(read["lines"])
        self.assertFalse(read["confirmed"])
        self.assertEqual(len(read["attempts"]), so.MAX_ATTEMPTS)
        self.assertIn("món đang mặc", so.frida_read_problem(read))

    def test_table_built_after_the_first_wait_is_still_seen(self):
        # Chuỗi của ô đã đứng yên và được nhận; bảng so sánh chỉ có ở lần xem lại sau khi tooltip hiện.
        for late in (1, 2):
            with self.subTest(late=late):
                self.assertIsNone(self.read(CompareGame({0: GOOD}, WORN, late=late))["lines"])

    def test_suspect_empty_slot_with_two_items_is_not_called_empty(self):
        game = CompareGame({0: GOOD}, WORN)
        game.frozen_screen = True
        self.assertFalse(self.read(game, suspect_empty=True)["empty"])

    def test_late_text_of_the_previous_slot_is_settled_by_a_retry(self):
        read = self.read(FakeGame({0: ITEM_A}, stale=ITEM_B))
        self.assertEqual(read["lines"][-1], "[Hoa Sơn]Tiêu Sử+2")
        self.assertTrue(read["confirmed"])
        self.assertEqual([a["two_items"] for a in read["attempts"]], [True, False])

    def test_scan_only_plans_to_keep(self):
        for p in fast():
            p.start()
            self.addCleanup(p.stop)
        tab = make_tab(CompareGame({0: LOW_SKILL}, WORN))
        row = tab._scan_one_slot_frida(0, *SLOTS[0], GRID, suspect_empty=False)
        self.assertEqual(row["action"], so.KEEP)
        self.assertIn("không chắc", row["reason"])


class FilterTests(unittest.TestCase):
    def test_f7_stops_without_destroying_or_moving_that_slot(self):
        conflict = bag_conflict(recs(GOOD, WORN))
        bad = {"lines": None, "confirmed": False, "image": None, "attempts": [{}] * 3, "empty": False,
               "conflict": conflict, "wait_ms": 100, "confirm_ms": 100, "retries": 2, "slot_ms": 900}
        tab, events, reason = simulate([LOW_SKILL, GOOD, LOW_SKILL], reads={1: bad})
        self.assertEqual([e for e in events if e[0] != "read"], [("destroy", 0)])
        self.assertEqual(events.count(("read", 1)), 1)
        self.assertIn("Ô #2", reason)
        self.assertIn("món đang mặc", reason)
        self.assertIn("KHÔNG hủy", reason)
        tab._do_click.assert_not_called()


class TwoTables:
    """TooltipTextReader giả: mỗi lần rê dựng các chuỗi cho trước."""

    def __init__(self, *builds):
        self.builds, self.pid, self.attached, self.arms = builds, 31600, True, []
        self.records = []

    def attach(self, hwnd):
        return "ok"

    def arm(self, clear=True):
        build = self.builds[min(len(self.arms), len(self.builds) - 1)]
        self.arms.append(clear)
        self.records = ([] if clear else self.records) + recs(*build)

    def take(self):
        return {"records": list(self.records)}


class TabTests(unittest.TestCase):
    def setUp(self):
        for target, name, value in ((ft, "STABLE_S", 0.0), (ft, "POLL_S", 0.0), (ft, "NEUTRAL_WAIT_S", 0.0),
                                    (ft, "CLOSE_TIMEOUT_S", 0.0)):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = patch("app_logger.LOGS_DIR", Path(tmp.name))
        p.start()
        self.addCleanup(p.stop)

    def weapon(self, *builds, **kwargs):
        reader = tab_reader(TwoTables(*builds))
        reader.ensure(1)
        return reader.read(1, Mock(), wait=lambda s: False, timeout=0.05, first_timeout=0.05,
                           parse=lambda records: ft.parse_latest(records, opt_count=5, need_skill=True),
                           shows_tooltip=lambda: (True, Image.new("RGB", (4, 4))), **kwargs)

    def tu_linh(self, *builds, previous_key=None):
        tab = tu_linh_tab(TwoTables(*builds))
        tab.config.current_profile().slot_point = (100, 100)
        with patch("tu_linh_tab.FRIDA_CHANGE_TIMEOUT_S", 0.0), patch("tu_linh_tab.time.sleep"), \
                patch("cursor_guard.get_physical_cursor_pos", return_value=(100, 100)):
            return tab._scan_item_tooltip(tab.config.current_profile(), do_hover=True, previous_key=previous_key)

    def test_weapon_never_takes_the_worn_item(self):
        self.assertEqual(ft.parse_latest(recs(W1, W2), opt_count=5, need_skill=True).skill, "[Hoa Sơn]Hữu Phong+1")
        for hovered in (W1, W1.rsplit("\r", 1)[0]):
            read = self.weapon((hovered, W2))
            self.assertFalse(read.ok)
            self.assertIsNone(read.item)
            self.assertIn("món đang mặc", read.problem)

    def test_old_result_kept_in_the_buffer_is_not_a_second_item(self):
        old = ft.parse_item(W1, opt_count=5, need_skill=True).key
        read = self.weapon((W1,), (W2,), previous_key=old)  # Lần 1 vẫn là món cũ, lần 2 giữ chuỗi.
        self.assertTrue(read.ok, read.problem)
        self.assertEqual(read.item.skill, "[Hoa Sơn]Hữu Phong+1")

    def test_tu_linh_stops_when_two_items_are_built(self):
        for hovered in (T1, "^1EFF00Sinh Lực + 300"):
            with self.subTest(hovered=hovered), self.assertRaisesRegex(ValueError, "món đang mặc.*không bấm Rèn lại"):
                self.tu_linh((hovered, T2))

    def test_tu_linh_partial_builds_and_set_table_are_one_item(self):
        lines, _image, _t = self.tu_linh((T2[:21], T2.rsplit("\r", 1)[0], "Chống Đỡ + 40", T2, SET_REAL))
        self.assertEqual(lines, ["Sinh Lực + 310", "Nội Lực + 190", "Chống Đỡ + 40"])


if __name__ == "__main__":
    unittest.main()
