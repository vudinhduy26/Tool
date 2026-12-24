"""Lệnh tự kiểm tra chỉ đọc: dùng đúng hàm đọc của tool, không bấm, không rơi sang PID khác."""
import tempfile
import threading
import time
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import kiem_tra_doc as check
import layout_source as layout
import scan_only as so
from bag_cursorless import CursorlessInput
from quantity_source import StopProbe
from test_bag_frida_filter import OTHER_SECT
from test_frida_only import fast, make_tab
from test_owner_log_2312 import ROBE, ROBE_LINES, SHIRT, Bag
from virtual_hover import VirtualHoverHook


class CommandTests(unittest.TestCase):
    def test_pid_is_required(self):
        self.assertIsNone(check.pid_argument(["--no-admin"]))
        self.assertEqual(check.pid_argument(["--kiem-tra-doc", "14584"]), 14584)
        for argv in (["--kiem-tra-doc"], ["--kiem-tra-doc", "game"], ["--kiem-tra-doc", "0"]):
            with self.subTest(argv), self.assertRaisesRegex(ValueError, "Thiếu PID"):
                check.pid_argument(argv)

    def test_every_click_and_key_is_blocked(self):
        import bag_filter_tab
        import win_input
        copies = [types.SimpleNamespace(**{n: getattr(m, n) for n in check.INPUT_NAMES if hasattr(m, n)})
                  for m in (win_input, bag_filter_tab)]
        # Tên hàm đổi mà danh sách chặn không đổi theo thì phải hỏng ở đây.
        self.assertEqual([n for n in check.INPUT_NAMES if not hasattr(win_input, n)], [])
        self.assertEqual([n for n in check.CURSORLESS_NAMES if not hasattr(CursorlessInput, n)], [])
        cursorless = type("Input", (CursorlessInput,), {})
        hook = type("Hook", (VirtualHoverHook,), {})
        check.block_input(copies, cursorless, hook)
        for module in copies:
            for name, function in vars(module).items():
                with self.subTest(name), self.assertRaises(check.InputBlocked):
                    function(1, 2)
        game = cursorless(Mock(), 1, Mock(), post=Mock())
        for call in (lambda: game.click((1, 1)), lambda: game.key(13, (1, 1)), lambda: hook.set_key(None, 1, True)):
            with self.assertRaises(check.InputBlocked):
                call()

    def test_no_input_function_of_the_tool_is_missing_from_the_list(self):
        """win_input có hàm bấm/gõ mới thì phải thêm vào danh sách chặn."""
        import inspect
        import win_input
        allowed = {"background_move_screen_point"}  # Chỉ WM_MOUSEMOVE.
        words = ("click", "press", "type_", "drag", "scroll", "clear_number", "move_to")
        missing = [n for n, f in vars(win_input).items() if inspect.isfunction(f) and f.__module__ == "win_input"
                   and any(w in n for w in words) and n not in check.INPUT_NAMES and n not in allowed]
        self.assertEqual(missing, [])


class Grid(Bag):
    """Bag nhưng có cells() như LayoutReader: chỉ Túi Đế Vương 2 đang mở."""

    def cells(self, kind, _wait, bag=None, timeout=2.0):
        if bag != "Win_InventoryExtra2":
            raise StopProbe(f"{bag or 'Túi B'} chưa mở")
        return [self.scene.snapshot().frame(layout.keep_cell(bag, i)) for i in range(20)]


class BagCheckTests(unittest.TestCase):
    def run_check(self, game, seconds=60):
        for p in fast() + [patch.object(so, "BOARD_WAIT_S", 0.02), patch.object(so, "CLOSE_TIMEOUT_S", 0.02),
                           patch.object(check, "BOARD_S", 0.05)]:
            self.enterContext(p)
        tab = make_tab(game)
        tab._boards = tab._layout = game
        tab._cursorless_session = tab._frida_text_session = lambda label: nullcontext()
        tab._real_cursor_on_game = lambda: False
        filled = {game.point(name) for name in game.items}
        tab._scan_only_empty_map = lambda region, points: [
            not any(abs(x - a) <= 3 and abs(y - b) <= 3 for a, b in filled) for x, y in points]
        report = check.Report(Path(self.enterContext(tempfile.TemporaryDirectory())))
        stop = threading.Event()
        with patch.object(stop, "wait", lambda _s=None: False):
            check.check_bag(tab, report, stop, time.perf_counter() + seconds)
        return tab, report

    def test_item_with_a_comparison_table_passes(self):
        tab, report = self.run_check(Grid({"Item_00": SHIRT, "Item_05": ROBE}, OTHER_SECT))
        verdict, text = report.results["Túi B"]
        self.assertEqual(verdict, check.PASS, text)
        self.assertIn("1 món đúng với bảng game, 1 món trong đó có bảng so sánh", text)
        self.assertIn("bỏ qua 1 món", text)
        self.assertIn("; ".join(ROBE_LINES), (report.folder / "nhatky.txt").read_text(encoding="utf-8"))
        self.assertTrue(tab.config.scan_only)
        tab._do_click.assert_not_called()

    def test_wrong_read_fails(self):
        game = Grid({"Item_05": ROBE}, OTHER_SECT)
        game.take = lambda: {"records": [{"out": OTHER_SECT}], "dropped": 0}
        self.assertEqual(self.run_check(game)[1].results["Túi B"][0], check.FAIL)

    def test_nothing_to_read_is_not_a_pass(self):
        self.assertEqual(self.run_check(Grid({"Item_00": SHIRT}))[1].results["Túi B"][0], check.NOTHING)
        self.assertFalse(self.run_check(Grid({"Item_05": ROBE}), seconds=1)[1].ok)


class WeaponCheckTests(unittest.TestCase):
    def run_check(self, readings, button=(400, 300), confirm=None):
        app = Mock(_weapon_game_click=button)
        app.config = SimpleNamespace()
        app._weapon_scan_target.return_value = (1, (0, 0, 800, 600), (0, 0, 10, 10), (50, 50))
        app._weapon_capture_session.return_value = nullcontext()
        app._scan_weapon.side_effect = readings
        app._confirm_weapon_wgc.side_effect = confirm
        report = check.Report(Path(self.enterContext(tempfile.TemporaryDirectory())))
        check.check_weapon(app, 1, report, threading.Event())
        app._virtual_hover.detach.assert_called_once()
        app._frida_weapon.detach.assert_called_once()
        return report.results["Vũ Khí"]

    @staticmethod
    def reading(*lines, issue=""):
        return SimpleNamespace(lines=list(lines), skill=SimpleNamespace(sect="Võ Đang", name="Trùng Kiếm", level=1),
                               issue=issue, detected=(0, 0, 5, 5), raw=Image.new("RGB", (5, 5)))

    def test_same_item_twice_passes(self):
        verdict, text = self.run_check([self.reading("Sinh Lực + 3971"), self.reading("Sinh Lực + 3971")])
        self.assertEqual(verdict, check.PASS, text)
        self.assertIn("[Võ Đang]Trùng Kiếm+1", text)

    def test_failures(self):
        ok, other = self.reading("A + 1"), self.reading("A + 2")
        for readings, kwargs, expected in (
                ([ok, other], {}, check.FAIL), ([self.reading("A + 1", issue="kết quả cũ")], {}, check.FAIL),
                ([None], {}, check.FAIL), ([ok], {"confirm": ValueError("tooltip đã mất")}, check.FAIL),
                ([], {"button": None}, check.NOTHING)):
            with self.subTest(expected=expected, kwargs=kwargs):
                self.assertEqual(self.run_check(readings, **kwargs)[0], expected)


if __name__ == "__main__":
    unittest.main()
