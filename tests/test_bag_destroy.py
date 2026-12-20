import unittest
from unittest.mock import Mock, patch

from PIL import Image

from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab


class DestroyTests(unittest.TestCase):
    def setUp(self):
        tab = self.tab = object.__new__(BagFilterTab)
        tab.config = BagFilterConfig(destroy_btn_point=(10, 20), destroy_order="item_then_btn")
        tab._destroyed_count = tab._destroy_failures = 0
        tab._destroy_mode_active = False
        tab.root = Mock()
        tab.root.after.side_effect = lambda _, callback: callback()
        tab._log = Mock()
        tab.stop_auto = Mock()
        tab._stop_event = Mock()
        tab._stop_event.wait.return_value = tab._stop_event.is_set.return_value = False
        tab._yield_if_user_active = Mock(return_value=False)
        tab._do_click = Mock()
        tab._do_press_vk = Mock()
        tab._pt = lambda point: point
        tab._exit_destroy_mode = Mock(side_effect=lambda **kw: setattr(self, "hover", False))
        tab._do_move = Mock(side_effect=lambda *args: setattr(self, "hover", True))
        self.hover = True
        self.image = Image.new("RGB", (200, 100), "lime")
        self.blank = Image.new("RGB", (200, 100))
        self.original = tab._option_pixels(self.image)
        self.assertTrue(self.original)
        tab._grab_region = Mock(side_effect=lambda reg: self.image if self.hover else self.blank)
        tab._is_slot_empty_fast = Mock(return_value=False)
        self.lines = ["Stat A 4180", "Stat B 548"]
        tab._read_bag_lines = Mock(return_value=self.lines)
        tab._evaluate_tooltip_lines = Mock()
        tab._evaluate_tooltip_lines.return_value.is_match = False

    def destroy(self):
        with patch("bag_filter_tab.time.sleep"):
            return self.tab._destroy_checked(1, 2, (0, 0, 200, 100), self.lines, self.original, "slot")

    def test_first_attempt(self):
        self.tab._is_slot_empty_fast.side_effect = [False, True]
        self.assertTrue(self.destroy())
        self.assertEqual(self.tab._destroyed_count, 1)
        self.tab._read_bag_lines.assert_not_called()

    def test_lag(self):
        self.tab._is_slot_empty_fast.side_effect = [False, False, True]
        self.assertTrue(self.destroy())
        self.tab._do_press_vk.assert_called_once()

    def test_retry(self):
        self.tab._is_slot_empty_fast.side_effect = [False] * 5 + [True]
        self.assertTrue(self.destroy())
        self.assertEqual([c.args for c in self.tab._do_click.call_args_list], [(1, 2), (10, 20)] * 2)
        self.assertEqual(self.tab._do_press_vk.call_count, 2)
        self.assertEqual(self.tab._destroyed_count, 1)

    def test_never_removed(self):
        self.assertFalse(self.destroy())
        self.assertEqual(self.tab._do_press_vk.call_count, 3)
        self.assertEqual(self.tab._destroyed_count, 0)
        self.tab.stop_auto.assert_not_called()

    def test_changed_lines(self):
        self.tab._read_bag_lines.return_value = ["Stat C 123", "Stat B 548"]
        self.assertFalse(self.destroy())
        self.tab._do_press_vk.assert_called_once()

    def test_changed_pixels_even_if_ocr_same(self):
        self.tab._do_press_vk.side_effect = lambda vk: self.image.putpixel((40, 40), (0, 0, 0))
        self.assertFalse(self.destroy())
        self.tab._do_press_vk.assert_called_once()

    def test_keep_on_recheck(self):
        self.tab._evaluate_tooltip_lines.return_value.is_match = True
        self.assertFalse(self.destroy())
        self.tab._do_press_vk.assert_called_once()

    def test_disabled_retries_and_stop_threshold(self):
        self.tab.config.destroy_retries = 0
        for _ in range(5):
            self.assertFalse(self.destroy())
        self.assertEqual(self.tab._do_press_vk.call_count, 5)
        self.tab.stop_auto.assert_called_once()

    def test_same_options_after_sort(self):
        raw = Image.new("RGB", (200, 100))
        raw.paste("lime", (10, 15, 90, 60))
        protected = {self.tab._option_pixels(raw)}
        moved = Image.new("RGB", (200, 100))
        moved.paste("lime", (20, 30, 100, 75))
        self.assertTrue(self.tab._option_pixels(moved))
        self.assertIn(self.tab._option_pixels(moved), protected)

    def test_config_round_trip(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.json"
            path.write_text("{}")
            config = BagFilterConfig.load(path)
            self.assertEqual(config.destroy_retries, 2)
            config.destroy_retries = 0
            config.save(path)
            self.assertEqual(BagFilterConfig.load(path).destroy_retries, 0)
