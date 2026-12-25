"""Túi B cuối đợt: game trễ ~4 s (dao động) mới xóa hẳn món vừa Hủy.

Giả lập đồng hồ: món bấm Hủy vẫn hiện trong lưới và vẫn tính trong 'Dùng' tới khi hết độ trễ. Tool phải chờ theo
trạng thái thật (có giới hạn), không bấm Hủy lại, không coi hết giờ/thiếu tooltip là trống, không mua khi chưa chắc.
"""
import random
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from PIL import Image

from bag_config import BagFilterConfig, compute_grid_centers
from bag_filter_tab import BagFilterTab
from config import StatRule
from test_bag_frida_filter import GOOD, LOW_SKILL
from tooltip_text import parse_bag_tooltip

CAP = 130
GRID = 35


class Bag:
    """Túi B 130 ô; 35 ô đầu hiện trên lưới. Mỗi ô: None hoặc {'desc', 'gone_at'} (gone_at: lúc game xóa hẳn).
    delays() trả None: game bỏ qua lệnh Hủy đó (món vẫn còn, không chờ xóa)."""

    def __init__(self, items, *, delays=None, ghost=0):
        self.now = 0.0
        self.cells = [{"desc": d, "gone_at": None} if d is not None else None for d in items]
        self.cells += [None] * (CAP - len(self.cells))
        self.delays = delays or (lambda: 4.0)
        self.ghost = ghost  # Món 'Dùng' tính nhưng lưới không hiện.
        self.events = []

    def advance(self, seconds):
        self.now += seconds
        for i, cell in enumerate(self.cells):
            if cell and cell["gone_at"] is not None and cell["gone_at"] <= self.now:
                self.cells[i] = None

    def used(self):
        self.advance(0)
        return sum(cell is not None for cell in self.cells) + self.ghost

    def visible_empty(self):
        self.advance(0)
        return [cell is None for cell in self.cells[:GRID]]

    def compact(self):
        self.advance(0)
        items = [cell for cell in self.cells if cell is not None]
        self.cells = items + [None] * (CAP - len(items))


def run(bag, *, keep_mode="leave", reads=None, max_batches=1):
    tab = Mock()
    c = tab.config = BagFilterConfig(
        frida_text_mode=True, bag_grid_region=(0, 0, 200, 280), sort_btn_point=(300, 300), page_mode="sort",
        auto_buy_enabled=True, buy_qty_value=100, max_batches=max_batches, hover_delay=0, keep_move_mode=keep_mode,
        sect_filter_enabled=True, selected_sects=["Hoa Sơn"], sect_skills={"Hoa Sơn": "Hữu Phong"}, sect_min_level=3,
        rules=[StatRule(name="Lực Đạo", min_value=200, required=True)], min_matched_rules=1, save_match_screenshot=False, beep_on_match=False)
    slots = compute_grid_centers(c.bag_grid_region, 7, 5)
    ev = bag.events
    tab._batch_count = tab._scanned_count = tab._empty_count = tab._destroyed_count = tab._kept_count = 0
    tab._stop_event.is_set.return_value = False
    tab._stop_event.set.side_effect = lambda: setattr(tab._stop_event.is_set, "return_value", True)

    def wait(seconds):
        bag.advance(seconds)
        return tab._stop_event.is_set.return_value

    tab._stop_event.wait.side_effect = wait
    tab._yield_if_user_active.return_value = tab._sleep_with_yield.return_value = False
    tab.root.after.side_effect = lambda delay, callback, *args: callback(*args)
    tab._reg.side_effect = tab._pt.side_effect = lambda point: point
    tab._game_geometry.return_value = (None, None)
    tab._grab_region.return_value = Image.new("RGB", (1, 1))
    tab._px.side_effect = round
    tab._count_filled_visible_slots.side_effect = lambda *args: bag.visible_empty().count(False)
    tab._read_bag_usage.side_effect = lambda reg: (bag.used(), CAP)
    tab._frida_text_active = True
    tab._frida_text_session.return_value = nullcontext()
    tab._frida_guard_problem.return_value = None
    tab._read_bag_tooltip.side_effect = AssertionError("không được dùng OCR")
    tab._random_opt_indices = BagFilterTab._random_opt_indices
    tab._check_sect_skill_match.side_effect = lambda lines: BagFilterTab._check_sect_skill_match(tab, lines)
    tab._evaluate_tooltip_lines.side_effect = lambda lines: BagFilterTab._evaluate_tooltip_lines(tab, lines)

    def snapshot(reg, cells):
        bag.advance(0.4)  # Rê ra dòng 'Dùng' và chờ tooltip tắt.
        ev.append(("snapshot", bag.now))
        return bag.visible_empty()

    def read(idx, sx, sy, reg, previous=None, suspect_empty=False):
        bag.advance(0.8)
        cell = bag.cells[idx]
        ev.append(("read", idx))
        if cell is not None and cell["gone_at"] is not None:
            ev.append(("read_pending", idx))
        if reads and idx in reads and cell is not None:
            return reads[idx]
        if cell is None:
            return {"lines": None, "confirmed": False, "image": None, "attempts": [{}, {}, {}],
                    "empty": suspect_empty, "wait_ms": 600, "confirm_ms": 0, "retries": 2, "slot_ms": 600}
        return {"lines": parse_bag_tooltip([{"out": cell["desc"]}]), "confirmed": True,
                "image": Image.new("RGB", (4, 4)), "attempts": [{}], "empty": False, "wait_ms": 600,
                "confirm_ms": 120, "retries": 0, "slot_ms": 800}

    def destroy(x, y):
        bag.advance(0.1)
        idx = slots.index((x, y))
        cell = bag.cells[idx]
        if cell is None:
            ev.append(("destroy_empty", idx))
            return
        if cell["gone_at"] is not None:
            ev.append(("double_destroy", idx))
            return
        delay = bag.delays()
        ev.append(("destroy", idx))
        if delay is None:
            ev.append(("ignored", idx))  # Game bỏ qua lệnh Hủy này (log 22/12 15:08, ô #11).
            return
        cell["gone_at"] = bag.now + delay

    def keep(idx, sx, sy, raw_img, ev_, keep_slots, **_kw):
        ev.append(("keep", idx))

    def click(x, y):
        bag.compact()
        ev.append(("sort", bag.now))

    def buy(reg, prev):
        ev.append(("buy", bag.now))
        return None

    tab._scan_only_empty_map.side_effect = snapshot
    tab._being_destroyed_cells = Mock(return_value=[])  # Không có ô tạm 'Đang tiêu hủy'.
    tab._is_slot_empty_fast.side_effect = lambda x, y: bag.visible_empty()[slots.index((x, y))]
    tab._frida_read_slot.side_effect = read
    tab._perform_destroy_slot.side_effect = destroy
    tab._handle_good_item.side_effect = keep
    tab._do_click.side_effect = click
    tab._buy_and_wait_for_items.side_effect = buy
    with patch("bag_filter_tab.time.sleep"), patch("bag_filter_tab.time.monotonic", lambda: bag.now), \
            patch("bag_filter_tab.get_monitor_rects"), patch("bag_filter_tab.enable_thread_dpi_awareness"):
        BagFilterTab._auto_loop(tab)
    logs = [str(call.args[0]) for call in tab._log.call_args_list]
    if bag.events and bag.events[-1][0] == "buy":
        return None, logs  # Mua giả lập trả None = dừng ngay sau khi bấm Mua.
    tab.stop_auto.assert_called_once()
    return tab.stop_auto.call_args.args[0], logs


def kinds(bag, *names):
    return [e for e in bag.events if e[0] in names]


class LastSlotsTests(unittest.TestCase):
    def assert_safe(self, bag):
        self.assertEqual(kinds(bag, "double_destroy", "destroy_empty", "read_pending"), [])

    def test_100_items_35_35_30_with_4s_delay_and_jitter(self):
        rng = random.Random(7)
        for delays in (lambda: 4.0, lambda: rng.uniform(2.5, 5.5)):
            with self.subTest(delays=delays):
                bag = Bag([LOW_SKILL] * 100, delays=delays)
                reason, logs = run(bag)
                self.assert_safe(bag)
                self.assertEqual(len(kinds(bag, "destroy")), 100)
                self.assertEqual(kinds(bag, "buy"), [])  # Đủ 1 đợt → dừng, không mua thêm.
                self.assertIn("Đã hoàn thành 1 đợt", reason)
                self.assertEqual(bag.used(), 0)
                # Mỗi lần Sắp xếp chỉ sau khi mọi món vừa Hủy đã biến mất hẳn.
                self.assertEqual(len(kinds(bag, "sort")), 3)
                summary = [line for line in logs if "| Quét" in line]
                self.assertEqual(len(summary), 3)
                self.assertIn("100/130 → 65/130", summary[0])
                self.assertIn("65/130 → 30/130", summary[1])
                self.assertIn("30/130 → 0/130", summary[2])
                # Chờ theo trạng thái mỗi trang (không cộng 4 s mỗi món): 100 món × 0.9 s + 3 trang chờ ≤ 6 s.
                self.assertLess(bag.now, 100 * 0.9 + 3 * 6 + 10)

    def test_last_7_pending_with_different_delays_and_kept_items_between(self):
        # Chủ quan sát: lỗi chỉ ở 6–7 món cuối đang chờ xóa. Đợt 100 món, 2 món ngon nằm xen trong 7 ô cuối.
        items = [LOW_SKILL] * 100
        items[95] = items[97] = GOOD
        order = iter([4.0] * 91 + [3.5, 6.5, 4.0, 7.0, 5.0, 3.0, 6.0] + [4.0] * 10)
        bag = Bag(items, delays=lambda: next(order))
        reason, logs = run(bag)
        self.assert_safe(bag)  # Không đọc lại / hủy lại món đang chờ xóa.
        self.assertEqual(len(kinds(bag, "destroy")), 98)
        kept_first = [e for e in bag.events if e[0] == "keep"][:2]
        self.assertEqual(kept_first, [("keep", 25), ("keep", 27)])  # Ô #26, #28 của lượt 3.
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertEqual([c["desc"] for c in bag.cells if c], [GOOD, GOOD])
        # Sắp xếp chỉ sau khi món cuối (trễ 6 s) biến mất: lượt 3 có một lần chờ ≥ 6 s rồi mới Sắp xếp.
        waits = [line for line in logs if "biến mất hẳn" in line]
        self.assertEqual(len(waits), 3)
        self.assertIn("Lượt 3", waits[2])

    def test_game_ignores_one_destroy_sorts_rereads_and_keeps_filtering(self):
        # Log 22/12 15:08: 34 ô đã xóa, game bỏ qua lệnh Hủy ô #11 (20 phút sau món vẫn còn). Chủ: bấm Sắp xếp rồi lọc tiếp.
        order = iter([4.0] * 10 + [None] + [4.0] * 100)
        bag = Bag([LOW_SKILL] * 40, delays=lambda: next(order))
        reason, logs = run(bag)
        self.assert_safe(bag)
        self.assertEqual(kinds(bag, "ignored"), [("ignored", 10)])
        self.assertEqual(len(kinds(bag, "destroy")), 41)  # 40 món + Hủy lại đúng một lần món kẹt, SAU khi đọc lại.
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertIn("Đã hoàn thành 1 đợt", reason)
        self.assertEqual(bag.used(), 0)
        stuck = [line for line in logs if "bấm Sắp xếp rồi đọc lại cả lưới" in line]
        self.assertEqual(len(stuck), 1)
        self.assertIn("#11 (hàng 3 cột 1)", stuck[0])
        # Sau Sắp xếp món kẹt dồn về ô #1 và được rê đọc tooltip lại trước khi Hủy, không Hủy mù theo ô #11 cũ.
        after_sort = bag.events[bag.events.index(kinds(bag, "sort")[0]):]
        self.assertLess(after_sort.index(("read", 0)), after_sort.index(("destroy", 0)))

    def test_good_item_is_reread_and_kept_after_stuck_sort(self):
        # Món kẹt được đọc lại và đánh giá như bình thường: món đạt vẫn giữ, không bị Hủy.
        items = [LOW_SKILL] * 40
        items[20] = GOOD
        order = iter([4.0] * 10 + [None] + [4.0] * 100)
        bag = Bag(items, delays=lambda: next(order))
        reason, logs = run(bag)
        self.assert_safe(bag)
        self.assertGreaterEqual(len(kinds(bag, "keep")), 2)  # Món ngon được đọc lại sau Sắp xếp và vẫn Giữ.
        self.assertEqual([c["desc"] for c in bag.cells if c], [GOOD])

    def test_lag_drops_destroys_every_round_but_count_drops_keeps_filtering(self):
        # Log 22/12 17:00–17:03 (Đợt 3): mỗi lượt game bỏ vài lệnh Hủy (1, rồi 12, rồi 4 ô liền nhau) nhưng 'Dùng'
        # vẫn giảm 100 → 66 → 43 → 12. Trước đây dừng ở lượt kẹt thứ 3; giờ Sắp xếp rồi lọc tiếp tới hết.
        dropped = {19} | {37, 40, 49, 50, 51, 52, 53, 54, 55, 59, 62, 67} | {82, 83, 84, 85}
        calls = iter(range(1, 1000))
        bag = Bag([LOW_SKILL] * 100, delays=lambda: None if next(calls) in dropped else 4.0)
        reason, logs = run(bag)
        self.assert_safe(bag)
        self.assertEqual(len(kinds(bag, "ignored")), len(dropped))
        self.assertEqual(len(kinds(bag, "destroy")), 100 + len(dropped))
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertIn("Đã hoàn thành 1 đợt", reason)
        self.assertEqual(bag.used(), 0)
        after_sort = [line for line in logs if "Sau Sắp xếp: Dùng" in line]
        self.assertEqual(len(after_sort), 3)
        self.assertIn("100/130 → 66/130", after_sort[0])
        self.assertIn("66/130 → 43/130", after_sort[1])
        self.assertIn("43/130 → 12/130", after_sort[2])
        self.assertTrue(all("có tiến triển" in line for line in after_sort))

    def test_destroy_never_confirmed_sorts_twice_then_stops_without_buy(self):
        bag = Bag([LOW_SKILL] * 40, delays=lambda: None)  # Game không nhận lệnh Hủy nào.
        reason, logs = run(bag)
        self.assertEqual(kinds(bag, "double_destroy", "destroy_empty", "read_pending", "buy"), [])
        self.assertEqual(len(kinds(bag, "sort")), 2)  # Tối đa 2 lần Sắp xếp + đọc lại liên tiếp.
        self.assertEqual(len(kinds(bag, "destroy")), 3 * 35)  # Mỗi lượt đều đọc tooltip từng ô rồi mới Hủy.
        self.assertIn("2 lượt kẹt liên tiếp", reason)
        self.assertIn("KHÔNG hủy lại", reason)
        self.assertIn("KHÔNG mua", reason)

    def test_pending_items_left_by_old_sort_are_rechecked_not_skipped_blindly(self):
        # Trạng thái thật lúc lỗi: 30 món + 2 món đã bấm Hủy (chưa biến mất) bị Sắp xếp dồn vào ô #31, #32.
        bag = Bag([LOW_SKILL] * 32)
        for i in (30, 31):
            bag.cells[i]["gone_at"] = 20.0
        reason, logs = run(bag)
        self.assertEqual(len(kinds(bag, "destroy")), 30)
        self.assertEqual(kinds(bag, "double_destroy", "destroy_empty", "buy"), [])
        self.assertIn("Đã hoàn thành 1 đợt", reason)
        self.assertTrue(any("chụp lại đã trống" in line for line in logs))

    def test_alternating_empty_slots_are_probed_and_items_kept_or_destroyed(self):
        items = [GOOD if i % 4 == 0 else LOW_SKILL if i % 2 == 0 else None for i in range(20)]
        bag = Bag(items)
        reason, logs = run(bag)
        self.assert_safe(bag)
        acted = kinds(bag, "destroy", "keep")
        self.assertEqual(acted[:10], [(("keep", "destroy")[i % 4 // 2], i) for i in range(0, 20, 2)])
        self.assertEqual(sorted(i for _k, i in acted if _k == "destroy"), [2, 6, 10, 14, 18])
        self.assertTrue(any("rê kiểm tra" in line for line in logs))
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertEqual(bag.used(), 5)  # Món ngon vẫn còn trong Túi B.

    def test_remaining_good_item_is_kept_not_destroyed(self):
        bag = Bag([LOW_SKILL] * 34 + [GOOD] + [LOW_SKILL] * 65)
        reason, _logs = run(bag)
        self.assert_safe(bag)
        self.assertEqual(len(kinds(bag, "destroy")), 99)
        self.assertIn(("keep", 34), bag.events)
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertEqual(bag.used(), 1)
        self.assertEqual(bag.cells[0]["desc"], GOOD)

    def test_item_present_but_tooltip_missing_stops_without_action(self):
        bad = {"lines": None, "confirmed": False, "image": None, "attempts": [{}, {}, {}], "empty": False,
               "wait_ms": 6000, "confirm_ms": 1200, "retries": 2, "slot_ms": 7400}
        bag = Bag([LOW_SKILL] * 32)
        reason, logs = run(bag, reads={31: bad})
        self.assert_safe(bag)
        self.assertEqual(len(kinds(bag, "destroy")), 31)
        self.assertNotIn(("destroy", 31), bag.events)
        self.assertEqual(kinds(bag, "sort", "buy"), [])
        self.assertIn("Ô #32", reason)
        self.assertIn("KHÔNG hủy", reason)
        self.assertEqual(len([e for e in bag.events if e == ("read", 31)]), 2)  # Đọc lại đúng một lượt.
        self.assertTrue(any("rê đọc lại" in line for line in logs))

    def test_usage_has_items_but_grid_empty_never_buys(self):
        bag = Bag([], ghost=2)
        reason, logs = run(bag, max_batches=0)
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertEqual(len(kinds(bag, "sort")), 1)
        self.assertIn("KHÔNG mua", reason)
        self.assertIn("Dùng 2/130", reason)

    def test_empty_bag_still_buys(self):
        bag = Bag([])
        reason, _logs = run(bag, max_batches=0)
        self.assertEqual(len(kinds(bag, "buy")), 1)


if __name__ == "__main__":
    unittest.main()
