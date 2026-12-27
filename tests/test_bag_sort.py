import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from PIL import Image

from bag_config import BagFilterConfig, compute_grid_centers
from bag_filter_tab import BagFilterTab


class BagSortTest(unittest.TestCase):
    def simulate(self, *, stuck=False, readable=True, missed=False, stuck_items=None):
        stuck_items = dict(stuck_items or {})  # món -> số lần game bỏ qua lệnh Hủy món đó.
        tab = Mock()
        c = tab.config = BagFilterConfig()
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
        tab._yield_if_user_active.return_value = False
        tab.root.after.side_effect = lambda delay, callback: callback()
        tab._reg.side_effect = tab._pt.side_effect = lambda point: point
        tab._game_geometry.return_value = (None, None)
        tab._grab_region.return_value = Image.new("RGB", (1, 1))
        tab._grab_tooltip.side_effect = lambda reg: tab._grab_region(reg)
        tab._px.side_effect = round
        tab._count_filled_visible_slots.side_effect = lambda *args: min(len(bag), 35)
        tab._read_bag_usage.side_effect = lambda: (len(bag), 130) if readable else None

        def bag_empty(idx):
            return idx >= len(bag) or bag[idx] is None

        def read(idx, sx, sy, reg, previous=None, suspect_empty=False):
            row = {"confirmed": True, "image": Image.new("RGB", (4, 4)), "attempts": [{}], "wait_ms": 1, "confirm_ms": 1,
                   "retries": 0, "slot_ms": 1, "empty": False, "lines": ["Thuộc tính", "Không đạt"]}
            if bag_empty(idx) or missed:
                return {**row, "lines": None, "confirmed": False, "empty": suspect_empty and not missed}
            events.append(("read", bag[idx]))
            return row

        def destroy(x, y):
            idx = slots.index((x, y))
            events.append(("destroy", bag[idx]))
            if stuck or stuck_items.get(bag[idx], 0) > 0:
                stuck_items[bag[idx]] = stuck_items.get(bag[idx], 0) - 1
                return
            bag[idx] = None

        def compact(x, y):
            bag[:] = [item for item in bag if item is not None]

        tab._being_destroyed_cells = Mock(return_value=[])  # Không có ô tạm 'Đang tiêu hủy'.
        tab._is_slot_empty_fast.side_effect = lambda x, y: bag_empty(slots.index((x, y)))
        tab._scan_only_empty_map.side_effect = lambda reg, cells: [bag_empty(i) for i in range(len(cells))]
        tab._frida_text_active = True
        tab._frida_text_session.return_value = nullcontext()
        tab._frida_guard_problem.return_value = None
        tab._frida_read_slot.side_effect = read
        tab._check_sect_skill_match.return_value = (False, "")
        tab._evaluate_tooltip_lines.return_value.is_match = False
        tab._perform_destroy_slot.side_effect = destroy
        tab._do_click.side_effect = compact
        with patch("bag_filter_tab.time.sleep"), patch("bag_filter_tab.get_monitor_rects"), \
                patch("bag_filter_tab.enable_thread_dpi_awareness"):
            BagFilterTab._auto_loop(tab)
        self.tab = tab
        tab.stop_auto.assert_called_once()
        return events, tab.stop_auto.call_args.args[0], tab._do_click.call_count

    def test_full_grid_repeats_until_all_items_scanned(self):
        events, reason, rounds = self.simulate()
        self.assertIn("Đã lọc xong", reason)
        self.assertEqual(rounds, 4)
        self.assertEqual(events, [(action, i) for i in range(120) for action in ("read", "destroy")])

    def test_unreadable_usage_stops_before_any_destroy(self):
        # Trước đây đọc 'Dùng' hỏng thì đoán theo lưới rồi đi tiếp. Giờ không có số từ game là dừng.
        events, reason, clicks = self.simulate(readable=False)
        self.assertEqual((events, clicks), ([], 0))
        self.assertIn("Không đọc được 'Dùng'", reason)
        self.assertIn("KHÔNG hủy", reason)
        self.tab._perform_buy_batch.assert_not_called()
        self.tab._buy_recovering.assert_not_called()

    def test_failed_destroy_sorts_rereads_then_stops(self):
        events, reason, rounds = self.simulate(stuck=True)
        self.assertIn("kẹt", reason)
        self.assertIn("KHÔNG hủy lại", reason)
        self.assertIn("2 lượt kẹt liên tiếp", reason)
        self.assertEqual(rounds, 2)  # Sắp xếp tối đa 2 lần rồi mới dừng.
        # Mỗi lần đều đọc lại tooltip từng ô rồi mới Hủy, không Hủy mù theo ô cũ.
        self.assertEqual(events, [(action, i) for _ in range(3) for i in range(35)
                                  for action in ("read", "destroy")])

    def test_one_stuck_destroy_sorts_and_keeps_filtering(self):
        # Log 22/12 15:08: game bỏ qua lệnh Hủy ô #11, 34 ô khác đã xóa.
        events, reason, rounds = self.simulate(stuck_items={10: 1})
        self.assertIn("Đã lọc xong", reason)
        self.assertEqual(events.count(("read", 10)), 2)  # Đọc lại món kẹt sau khi Sắp xếp rồi mới Hủy lại.
        self.assertEqual(events.count(("destroy", 10)), 2)
        self.assertEqual({i for action, i in events if action == "destroy"}, set(range(120)))
        log = " ".join(str(call.args[0]) for call in self.tab._log.call_args_list)
        self.assertIn("bấm Sắp xếp rồi đọc lại cả lưới", log)

    def test_stuck_count_resets_after_a_clean_round(self):
        events, reason, rounds = self.simulate(stuck_items={10: 1, 80: 1})
        self.assertIn("Đã lọc xong", reason)
        self.assertEqual(events.count(("read", 80)), 2)

    def test_item_stuck_while_others_progress_keeps_filtering(self):
        # Kẹt cùng một món 3 lần nhưng các món khác vẫn hủy được ('Dùng' giảm) → không dừng, lọc tới hết.
        events, reason, rounds = self.simulate(stuck_items={10: 3})
        self.assertIn("Đã lọc xong", reason)
        self.assertEqual(events.count(("read", 10)), 4)
        self.assertEqual({i for action, i in events if action == "destroy"}, set(range(120)))

    def test_last_item_never_destroyed_stops_after_two_rounds_without_progress(self):
        events, reason, rounds = self.simulate(stuck_items={10: 1000})
        self.assertIn("vẫn thấy đồ ở ô đã bấm Hủy #1 ", reason)
        self.assertIn("2 lượt kẹt liên tiếp", reason)
        self.assertIn("KHÔNG mua", reason)
        self.assertEqual({i for action, i in events if action == "destroy"}, set(range(120)))
        log = [str(call.args[0]) for call in self.tab._log.call_args_list]
        self.assertEqual(sum("KHÔNG giảm: lượt kẹt liên tiếp" in line for line in log), 2)

    def test_missing_tooltip_leaves_bag_intact(self):
        events, reason, rounds = self.simulate(missed=True)
        self.assertIn("không bắt được tooltip", reason)
        self.assertIn("KHÔNG hủy", reason)
        self.assertEqual(events, [])
        self.assertEqual(rounds, 0)
