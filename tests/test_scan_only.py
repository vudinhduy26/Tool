import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bag_config
import scan_only as so
from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab
from config import StatRule



def scan_tab(**config):
    tab = BagFilterTab.__new__(BagFilterTab)
    tab.config = BagFilterConfig(scan_only=True, bag_grid_region=(0, 0, 200, 280), tooltip_mode="left",
                                 sect_filter_enabled=True, selected_sects=["Hoa Sơn"], sect_skills={"Hoa Sơn": ""},
                                 sect_min_level=2, rules=[StatRule(name="Lực Đạo", min_value=200)],
                                 min_matched_rules=1, hover_delay=0.2, **config)
    tab._log_from_thread = Mock()
    tab._stop_event = Mock()
    tab._stop_event.wait.return_value = False
    tab._stop_event.is_set.return_value = False
    return tab


class GuardTests(unittest.TestCase):
    def test_every_item_action_is_blocked_but_hover_is_allowed(self):
        tab = scan_tab()
        tab._cursorless = Mock()
        tab._input_window = Mock()
        actions = [lambda: tab._do_click(1, 2), tab._do_right_click, lambda: tab._do_drag(1, 2, 3, 4),
                   lambda: tab._do_press_vk(13), lambda: tab._do_type_number("100"), tab._do_clear_number,
                   lambda: tab._do_type_digits("1"), lambda: tab._do_scroll(1, 2, -3)]
        for action in actions:
            with self.assertRaises(so.ScanOnlyBlocked):
                action()
        self.assertEqual([c[0] for c in tab._cursorless.method_calls], [])
        tab._do_move(5, 6)
        tab._cursorless.move.assert_called_once_with((5, 6))

class ConfigTests(unittest.TestCase):
    def test_defaults_and_old_configs_that_chose_ocr_still_load(self):
        self.assertFalse(BagFilterConfig().scan_only)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bag_config.json"
            path.write_text("{}", encoding="utf-8")
            self.assertFalse(BagFilterConfig.load(path).scan_only)
            with patch("bag_config.SCAN_ONLY_FORCED", True):
                self.assertTrue(BagFilterConfig.load(path).scan_only)
            gone = {"frida_text_mode": False, "tooltip_reader_version": 1, "frida_text_compare": True, "only_green_opts": True,
                    "upscale_factor": 3, "invert_image": True, "fast_skill_first": True}
            path.write_text(json.dumps(gone | {"sect_min_level": 3}), encoding="utf-8")
            old = BagFilterConfig.load(path)
            self.assertEqual(old.sect_min_level, 3)
            old.save(path)
            self.assertFalse(set(gone) & set(json.loads(path.read_text(encoding="utf-8"))))


class ScanLoopTests(unittest.TestCase):
    def test_slot_position(self):
        self.assertEqual(so.slot_position(6, 5), "hàng 2 cột 1")
        self.assertEqual(so.slot_position(35, 5), "hàng 7 cột 5")

    def test_empty_map_is_taken_once_with_no_tooltip_shown(self):
        # Ô #6 (hàng 2 cột 1) có đồ nhưng tooltip ô #5 che nó khi còn rê ô #5 (lỗi 22/12 09:15).
        tab = scan_tab()
        state = {"hover": None}
        tab._px = round
        tab._do_move = Mock(side_effect=lambda x, y: state.update(hover=(x, y)))
        slots = bag_config.compute_grid_centers((0, 0, 200, 280), 7, 5)
        tab._is_slot_empty_fast = Mock(side_effect=lambda x, y: state["hover"] == slots[4] and (x, y) == slots[5])
        state["hover"] = slots[4]  # Vừa đọc xong ô #5: tooltip đang hiện.
        self.assertTrue(tab._is_slot_empty_fast(*slots[5]))  # Kiểm tra kiểu cũ: ô #6 bị coi là trống.
        empty_map = tab._scan_only_empty_map((0, 0, 200, 280), slots)
        self.assertEqual(state["hover"], (40, -17))  # Đã rê ra dòng 'Dùng' phía trên lưới trước khi chụp.
        self.assertEqual(empty_map, [False] * 35)

if __name__ == "__main__":
    unittest.main()
