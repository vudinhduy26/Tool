"""Dữ liệu thật: bản dò chủ chạy trên 66B (PID 14584) 23/12/2026 22:36, logs/DoBang32/20261223_223632.

Log ghi từng dòng của bảng, số dòng xanh, khung và tên ô; không ghi mã màu gốc, nên mã màu ở đây dựng lại từ số dòng xanh.
"""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import frida_tooltip as ft
import layout_source as layout
import scan_only as so
from bag_filter_tab import BagFilterTab
from config import AppConfig, StatRule, WeaponSkillFilter
from layout_fakes import Scene
from quantity_source import Geometry, StopProbe
from test_bag_frida_filter import LOW_SKILL, OTHER_SECT, simulate
from test_frida_only import GRID, SLOTS, fast, make_tab
from test_frida_tabs import FakeReader, weapon_app
from weapon_scan import evaluate_weapon_reading

LOG = Geometry((1600, 900), 144, 96, (159, 131), 0)
SCALE = 0.78125
WEAPON = ("^6ab3ffNội Công + 803\rToàn bộ điểm tư chất + 131\r^1EFF00Sinh Lực + 3971\rKháng Thổ+ 12%\rThể Phách + 127\r"
          "Ngoại Thủ + 781\rCương Trực + 375\rNghạnh Trực + 247\rGiảm kháng Thổ + 12%\r^9287ffSinh Lực + 5%\r"
          "^1EFF00[Võ Đang]Trùng Kiếm+1")                                         # Xích Ma Luyện Hồn, dòng 5
ROBE = ("^6ab3ffLực Đạo + 201\rThể Phách + 285\r^1EFF00Sinh Lực + 8421\rLực Đạo + 208\rNội Lực + 4142\r"
        "Ngoại Công + 1221\r^BBBBBB[Hoa Sơn]Hữu Phong+3")                         # Phạn Thiên Hộ Bào-Ngoại, dòng 33
SHIRT = "^6ab3ffLực Đạo + 19\rNội Kình + 19\r^1EFF00Sinh Lực + 518\rNội Lực + 254\rChống Đỡ + 34"  # Tử Vân Sam, dòng 23
ROBE_LINES = ["Sinh Lực + 8421", "Lực Đạo + 208", "Nội Lực + 4142", "Ngoại Công + 1221", "[Hoa Sơn]Hữu Phong+3"]
PLAIN_WORN = "Áo Thô Cát\rPhòng thủ: 12\rGiá bán: 1"


class WeaponTests(unittest.TestCase):
    def test_all_seven_opts_are_kept(self):
        item = ft.parse_item(WEAPON, opt_count=5, need_skill=True)
        self.assertEqual(item.opts, ("Sinh Lực + 3971", "Kháng Thổ+ 12%", "Thể Phách + 127", "Ngoại Thủ + 781",
                                     "Cương Trực + 375", "Nghạnh Trực + 247", "Giảm kháng Thổ + 12%"))
        self.assertEqual(item.skill, "[Võ Đang]Trùng Kiếm+1")

    def test_filter_sees_the_first_two_opts(self):
        """Lấy 5 dòng cuối thì hai điều kiện này bị coi là không đạt và tool sẽ đúc lại mất món đạt."""
        cfg = AppConfig(weapon_use_opts=True, min_matched_rules=2,
                        rules=[StatRule(name="Sinh Lực", min_value=3900, required=True),
                               StatRule(name="Kháng Thổ", min_value=12, required=True)],
                        weapon_skill_filter=WeaponSkillFilter(False, "", "", 1))
        app = weapon_app(FakeReader([WEAPON]), cfg)
        green = Image.new("RGB", (240, 252))
        for row in range(8):
            green.paste((0, 255, 0), (10, 20 + row * 20, 150, 30 + row * 20))
        with patch.object(ft, "STABLE_S", 0.0), patch.object(ft, "POLL_S", 0.0), patch.object(ft, "TIMEOUT_S", 0.05), \
                patch("app_logger.LOGS_DIR", Path(self.enterContext(tempfile.TemporaryDirectory()))):
            reading = app._read_weapon_frida(cfg, 1, (0, 0, 240, 252), Mock(), lambda region: green,
                                             threading.Event(), None, 1.0)
        self.assertEqual(len(reading.lines), 7)
        self.assertTrue(evaluate_weapon_reading(cfg, reading).is_match)

    def test_frame_of_the_table(self):
        scene = Scene(LOG, SCALE)
        scene.panel(WEAPON, (180, 125, 165, 388), dialog="Win_EquipServ_ArtifactRebuild")
        panel, = scene.snapshot().panels()
        x, y, w, h = panel.crop(LOG.origin, LOG.size)
        logged = (429 - 159, 318 - 131, 247, 582)
        self.assertTrue(all(abs(a - b) <= 1 for a, b in zip((x, y, w, h), logged)), (x, y, w, h))


class Bag:
    """Túi Đế Vương 2 đúng chỗ như log. Rê vào ô thì game dựng chuỗi của ô, rồi của món đang mặc, và vẽ hai bảng."""

    def __init__(self, items, worn=None):
        self.items, self.worn, self.drawn, self.other = items, worn, True, None
        self.scene = Scene(LOG, SCALE)
        self.scene.keep2["pos"] = [662, 242]
        self.records, self.name = [], None

    def point(self, name):
        return self.scene.center(self.scene.keep2, name)

    def move(self, x, y):
        frame = self.scene.snapshot().control_frame
        self.name = next((c["name"] for c in self.scene.keep2["controls"]
                          if frame(self.scene.keep2, c).contains((x, y)) and c["name"] in self.items), None)

    def arm(self):
        self.records = []

    def take(self):
        if self.name and not self.records:
            self.records = [{"out": text} for text in (self.items[self.name], self.worn) if text]
        return {"records": list(self.records), "dropped": 0}

    def grab(self, _region):
        return Image.new("RGB", (360, 460), (0, 200, 0) if self.name else 0)

    def snapshot(self):
        self.scene.panels.clear()
        if self.name and self.drawn:
            if self.worn:
                self.scene.panel(self.worn, (90, 222, 165, 126), self.name, "Win_InventoryExtra2", compare=True)
            control = self.other or self.name
            self.scene.panel(self.items[control], (406, 222, 165, 291), control, "Win_InventoryExtra2")
        return self.scene.snapshot()


class BagBoardTests(unittest.TestCase):
    def setUp(self):
        for p in fast() + [patch.object(so, "BOARD_WAIT_S", 0.02), patch.object(so, "CLOSE_TIMEOUT_S", 0.02)]:
            self.enterContext(p)

    def read(self, game, name="Item_05", *, boards=True, tab=None):
        tab = tab or make_tab(game)
        tab._boards = game if boards else None
        self.tab = tab
        return tab._frida_read_slot(5, *game.point(name), GRID)

    def test_cell_is_where_the_owner_saw_it(self):
        x, y = Bag({}).point("Item_05")
        self.assertTrue(abs(x - 1190) <= 2 and abs(y - 630) <= 2, (x, y))

    def test_comparison_table_does_not_stop_the_read(self):
        for worn in (OTHER_SECT, PLAIN_WORN, None):
            with self.subTest(worn=worn):
                read = self.read(Bag({"Item_05": ROBE}, worn))
                self.assertEqual(read["lines"], ROBE_LINES)
                self.assertTrue(read["game_board"])
                self.assertEqual(len(read["attempts"]), 1)
                self.assertIsNone(so.frida_read_problem(read))

    def test_f7_goes_on_after_a_slot_with_a_comparison_table(self):
        read = self.read(Bag({"Item_05": ROBE}, OTHER_SECT))
        _tab, events, _reason = simulate([LOW_SKILL, ROBE, LOW_SKILL], reads={1: read})
        self.assertEqual([e for e in events if e[0] != "read"][:3], [("destroy", 0), ("keep", 1), ("destroy", 2)])

    def test_unknown_build_still_stops(self):
        read = self.read(Bag({"Item_05": ROBE}, OTHER_SECT), boards=False)
        self.assertIsNone(read["lines"])
        self.assertIn("món đang mặc", so.frida_read_problem(read))

    def test_hovered_item_without_a_skill_never_takes_the_worn_one(self):
        read = self.read(Bag({"Item_00": SHIRT}, OTHER_SECT), "Item_00")
        self.assertIsNone(read["lines"])
        self.assertIn("không có đủ 4 OPT", so.frida_read_problem(read))

    def test_table_of_another_slot_is_refused(self):
        game = Bag({"Item_05": ROBE, "Item_06": LOW_SKILL}, OTHER_SECT)
        game.other = "Item_06"
        self.assertIsNone(self.read(game)["lines"])

    def test_table_with_text_the_game_did_not_build_now_is_refused(self):
        game = Bag({"Item_05": ROBE}, OTHER_SECT)
        game.take = lambda: {"records": [{"out": OTHER_SECT}], "dropped": 0}
        self.assertIsNone(self.read(game)["lines"])

    def test_table_that_worked_before_must_keep_answering(self):
        game = Bag({"Item_05": ROBE})
        self.assertIsNotNone(self.read(game)["lines"])
        game.drawn = False
        self.assertIsNone(self.read(game, tab=self.tab)["lines"])

    def test_snapshot_error_falls_back_to_the_text_rule(self):
        for worn, expected in ((None, ROBE_LINES), (OTHER_SECT, None)):
            with self.subTest(worn=worn):
                game = Bag({"Item_05": ROBE}, worn)
                game.snapshot = Mock(side_effect=StopProbe("mất phiên"))
                self.assertEqual(self.read(game)["lines"], expected)


class BoardSessionTests(unittest.TestCase):
    def tab(self, reader):
        tab = make_tab(Bag({}))
        tab._text_hook = lambda: SimpleNamespace(layout_reader=lambda hwnd: reader)
        return tab

    def test_reader_is_open_only_inside_the_session(self):
        reader = Mock(__enter__=Mock(), spec=["__enter__", "close"])
        tab = self.tab(reader)
        with tab._board_session("[F7]"):
            self.assertIs(tab._boards, reader)
            reader.close.assert_not_called()
        self.assertIsNone(tab._boards)
        reader.close.assert_called_once()

    def test_unknown_game_build_is_logged_with_its_sha(self):
        class Unknown:
            def __enter__(self):
                raise StopProbe("bản game chưa đối chiếu, SHA-256 ffee")
        tab = self.tab(Unknown())
        with tab._board_session("[F7]"):
            self.assertIsNone(tab._boards)
        self.assertIn("SHA-256 ffee", tab._log_from_thread.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
