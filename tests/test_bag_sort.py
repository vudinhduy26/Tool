import unittest
from unittest.mock import Mock, patch

from PIL import Image

from bag_config import BagFilterConfig, compute_grid_centers
from bag_filter_tab import BagFilterTab


class BagSortTest(unittest.TestCase):
    def simulate(self, *, stuck=False, readable=True, missed=False):
        tab = Mock()
        c = tab.config = BagFilterConfig(frida_text_mode=False)  # Đường OCR cũ.
        c.bag_grid_region = (0, 0, 200, 280)
        c.sort_btn_point = (300, 300)
        c.page_mode = "sort"
        c.auto_buy_enabled = False
        c.buy_qty_value = 120
        c.hover_delay = 0
        slots = compute_grid_centers(c.bag_grid_region, 7, 5)
        bag = list(range(120))
        events = []
        tab._batch_count = tab._scanned_count = tab._empty_count = tab._destroyed_count = 0
        tab._stop_event.is_set.return_value = tab._stop_event.wait.return_value = False
        tab._stop_event.set.side_effect = lambda: setattr(tab._stop_event.is_set, "return_value", True)
        tab._yield_if_user_active.return_value = tab._sleep_with_yield.return_value = False
        tab.root.after.side_effect = lambda delay, callback: callback()
        tab._reg.side_effect = tab._pt.side_effect = lambda point: point
        tab._game_geometry.return_value = (None, None)
        tab._grab_region.return_value = Image.new("RGB", (1, 1))
        tab._grab_tooltip.side_effect = lambda reg: tab._grab_region(reg)
        tab._px.side_effect = round
        tab._count_filled_visible_slots.side_effect = lambda *args: min(len(bag), 35)
        tab._read_bag_usage.side_effect = lambda reg: (len(bag), 130) if readable else None

        def empty(x, y):
            idx = slots.index((x, y))
            return idx >= len(bag) or bag[idx] is None

        def read(image):
            if missed:
                return [], "full"
            events.append(("ocr", bag[slots.index(tab._do_move.call_args.args)]))
            return ["Thuộc tính", "Không đạt"], "full"

        def destroy(x, y):
            idx = slots.index((x, y))
            events.append(("destroy", bag[idx]))
            if not stuck:
                bag[idx] = None

        def compact(x, y):
            bag[:] = [item for item in bag if item is not None]

        tab._is_slot_empty_fast.side_effect = empty
        tab._read_bag_tooltip.side_effect = read
        tab._evaluate_tooltip_lines.return_value.is_match = False
        tab._perform_destroy_slot.side_effect = destroy
        tab._do_click.side_effect = compact
        with patch("bag_filter_tab.time.sleep"), patch("bag_filter_tab.get_monitor_rects"), \
                patch("bag_filter_tab.enable_thread_dpi_awareness"):
            BagFilterTab._auto_loop(tab)
        tab.stop_auto.assert_called_once()
        return events, tab.stop_auto.call_args.args[0], tab._do_click.call_count

    def test_full_grid_repeats_until_all_items_scanned(self):
        for readable in (True, False):
            with self.subTest(readable=readable):
                events, reason, rounds = self.simulate(readable=readable)
                self.assertIn("Đã lọc xong", reason)
                self.assertEqual(rounds, 4)
                self.assertEqual(events, [(action, i) for i in range(120)
                                          for action in ("ocr", "destroy")])

    def test_failed_destroy_stops_without_blind_clear(self):
        events, reason, rounds = self.simulate(stuck=True)
        self.assertIn("kẹt", reason)
        self.assertIn("KHÔNG hủy lại", reason)
        self.assertEqual(rounds, 0)  # Chưa xác nhận đã hủy thì không Sắp xếp.
        self.assertEqual(events, [(action, i) for i in range(35)
                                  for action in ("ocr", "destroy")])

    def test_failed_ocr_leaves_bag_intact(self):
        events, reason, rounds = self.simulate(missed=True)
        self.assertIn("không đọc được tooltip", reason)
        self.assertIn("KHÔNG hủy", reason)
        self.assertEqual(events, [])
        self.assertEqual(rounds, 0)
