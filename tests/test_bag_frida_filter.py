"""F7 lọc Túi B thật đọc tooltip bằng Frida độc lập: giữ/hủy đúng, không OCR, dừng an toàn khi không chắc."""
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from PIL import Image

from bag_config import BagFilterConfig, compute_grid_centers
from bag_filter_tab import BagFilterTab
from config import StatRule
from tooltip_text import parse_bag_tooltip


def desc(opts, skill):
    return "^1EFF00^6ab3ffSinh Lực + 7876\rNội Lực + 3873\r^1EFF00" + "\r".join(opts) + "\r^BBBBBB" + skill


# GIỮ: đúng phái Hoa Sơn, đúng kỹ năng Hữu Phong +3 và có OPT bắt buộc Lực Đạo >= 200 (chưa có trong mẫu thật).
GOOD = desc(["Lực Đạo + 210", "Sinh Lực + 8495", "Kháng Thổ+ 20%", "Nội Lực + 4102"], "[Hoa Sơn]Hữu Phong+3")
# HỦY: kỹ năng +2 (dưới mức 3).
LOW_SKILL = desc(["Lực Đạo + 204", "Sinh Lực + 8495", "Kháng Thổ+ 20%", "Khí hải + 172"], "[Hoa Sơn]Hữu Phong+2")
# HỦY: đúng kỹ năng +3 nhưng thiếu OPT bắt buộc Lực Đạo.
NO_REQUIRED = desc(["Căn Cốt + 298", "Kháng Độc + 20%", "Ngoại Công + 1227", "Giảm kháng Độc + 20%"],
                   "[Hoa Sơn]Hữu Phong+3")
# HỦY: phái khác.
OTHER_SECT = desc(["Lực Đạo + 210", "Khí hải + 166", "Chống Đỡ + 567", "Sát thương Hỏa + 481"], "[Thiếu Lâm ]Nhất Thượng+3")


def simulate(bag, *, reads=None, guard=None, frida_active=True, keep_mode="leave"):
    """bag: danh sách mô tả theo ô (None = trống). reads: idx -> kết quả đọc thay thế (lỗi)."""
    tab = Mock()
    c = tab.config = BagFilterConfig(
        frida_text_mode=True, bag_grid_region=(0, 0, 200, 280), sort_btn_point=(300, 300), page_mode="sort",
        auto_buy_enabled=False, hover_delay=0, keep_move_mode=keep_mode, sect_filter_enabled=True,
        selected_sects=["Hoa Sơn"], sect_skills={"Hoa Sơn": "Hữu Phong"}, sect_min_level=3,
        rules=[StatRule(name="Lực Đạo", min_value=200, required=True)], min_matched_rules=1,
        save_match_screenshot=False, beep_on_match=False)
    slots = compute_grid_centers(c.bag_grid_region, 7, 5)
    bag = list(bag) + [None] * (35 - len(bag))
    events = []
    tab._batch_count = tab._scanned_count = tab._empty_count = tab._destroyed_count = tab._kept_count = 0
    tab._stop_event.is_set.return_value = tab._stop_event.wait.return_value = False
    tab._stop_event.set.side_effect = lambda: setattr(tab._stop_event.is_set, "return_value", True)
    tab._yield_if_user_active.return_value = tab._sleep_with_yield.return_value = False
    tab.root.after.side_effect = lambda delay, callback, *args: callback(*args)
    tab._reg.side_effect = tab._pt.side_effect = lambda point: point
    tab._game_geometry.return_value = (None, None)
    tab._grab_region.return_value = Image.new("RGB", (1, 1))
    tab._px.side_effect = round
    tab._count_filled_visible_slots.side_effect = lambda *args: sum(item is not None for item in bag)
    tab._read_bag_usage.side_effect = lambda reg: (sum(item is not None for item in bag), 130)
    tab._frida_text_active = frida_active
    tab._frida_text_session.return_value = nullcontext()
    tab._frida_guard_problem.side_effect = lambda: guard
    tab._read_bag_tooltip.side_effect = AssertionError("F7 Frida không được đọc tooltip bằng OCR")
    tab._read_tooltip_text.side_effect = AssertionError("F7 Frida không được dùng đường Frida+OCR")
    empty = lambda idx: bag[idx] is None
    tab._scan_only_empty_map.side_effect = lambda reg, cells: [empty(i) for i in range(len(cells))]
    tab._being_destroyed_cells = Mock(return_value=[])  # Không có ô tạm 'Đang tiêu hủy'.
    tab._is_slot_empty_fast.side_effect = lambda x, y: empty(slots.index((x, y)))
    tab._random_opt_indices = BagFilterTab._random_opt_indices
    tab._check_sect_skill_match.side_effect = lambda lines: BagFilterTab._check_sect_skill_match(tab, lines)
    tab._evaluate_tooltip_lines.side_effect = lambda lines: BagFilterTab._evaluate_tooltip_lines(tab, lines)

    def read(idx, sx, sy, reg, previous=None, suspect_empty=False):
        events.append(("read", idx))
        if reads and idx in reads:
            return reads[idx]
        if bag[idx] is None:  # Ô trống thật: không có tooltip.
            return {"lines": None, "confirmed": False, "image": None, "attempts": [{}], "empty": suspect_empty,
                    "wait_ms": 600, "confirm_ms": 0, "retries": 0, "slot_ms": 600}
        return {"lines": parse_bag_tooltip([{"out": bag[idx]}]), "confirmed": True, "image": Image.new("RGB", (4, 4)),
                "attempts": [{}], "empty": False, "wait_ms": 600, "confirm_ms": 120, "retries": 0, "slot_ms": 800}

    def destroy(x, y):
        idx = slots.index((x, y))
        events.append(("destroy", idx))
        bag[idx] = None

    def keep(idx, sx, sy, raw_img, ev, keep_slots, **_kw):
        events.append(("keep", idx))

    def compact(x, y):
        kept = [item for item in bag if item is not None]
        bag[:] = kept + [None] * (35 - len(kept))

    tab._frida_read_slot.side_effect = read
    tab._perform_destroy_slot.side_effect = destroy
    tab._handle_good_item.side_effect = keep
    tab._do_click.side_effect = compact
    with patch("bag_filter_tab.time.sleep"), patch("bag_filter_tab.get_monitor_rects"), \
            patch("bag_filter_tab.enable_thread_dpi_awareness"):
        BagFilterTab._auto_loop(tab)
    return tab, events, tab.stop_auto.call_args.args[0]


class FridaFilterTests(unittest.TestCase):
    def test_keep_good_and_destroy_the_rest_without_ocr(self):
        tab, events, reason = simulate([LOW_SKILL, GOOD, NO_REQUIRED, OTHER_SECT, GOOD])
        acted = [e for e in events if e[0] != "read"]
        self.assertEqual(acted[:5], [("destroy", 0), ("keep", 1), ("destroy", 2), ("destroy", 3), ("keep", 4)])
        tab._read_bag_tooltip.assert_not_called()
        logs = " ".join(str(c.args[0]) for c in tab._log.call_args_list)
        self.assertIn("Frida: Lực Đạo + 210", logs)
        self.assertIn("Ô #2: Giữ", logs)

    def test_identical_items_are_each_read_and_judged(self):
        _tab, events, _reason = simulate([GOOD, GOOD, LOW_SKILL, LOW_SKILL])
        acted = [e for e in events if e[0] != "read"]
        self.assertEqual(acted[:4], [("keep", 0), ("keep", 1), ("destroy", 2), ("destroy", 3)])

    def test_empty_slots_are_skipped_not_read(self):
        bag = [LOW_SKILL, None, None, None, None, GOOD]  # Ô #6 có đồ sau 4 ô trống.
        _tab, events, _reason = simulate(bag)
        reads = sorted({e[1] for e in events if e[0] == "read"})
        self.assertIn(5, reads)
        # Sắp xếp phải dồn đồ liền từ ô #1: ô trống xen giữa chỉ được rê kiểm tra, không bấm gì.
        self.assertEqual([e for e in events if e[0] != "read"][:2], [("destroy", 0), ("keep", 5)])

    def test_missing_lines_stop_without_destroying_that_slot(self):
        bad = {"lines": None, "confirmed": False, "image": None, "attempts": [{}, {}, {}], "empty": False,
               "wait_ms": 6000, "confirm_ms": 1200, "retries": 2, "slot_ms": 7400}
        tab, events, reason = simulate([LOW_SKILL, LOW_SKILL, LOW_SKILL], reads={1: bad})
        self.assertEqual([e for e in events if e[0] != "read"], [("destroy", 0)])
        self.assertIn("Ô #2", reason)
        self.assertIn("KHÔNG hủy", reason)
        self.assertIn("không bắt được tooltip đủ 4 OPT", reason)
        tab._do_click.assert_not_called()  # Không bấm Sắp xếp sau khi dừng.

    def test_unconfirmed_read_stops(self):
        lines = parse_bag_tooltip([{"out": LOW_SKILL}])
        unsure = {"lines": lines, "confirmed": False, "image": None, "attempts": [{}, {}, {}], "empty": False,
                  "wait_ms": 1800, "confirm_ms": 1200, "retries": 2, "slot_ms": 3500}
        _tab, events, reason = simulate([LOW_SKILL, LOW_SKILL], reads={0: unsure})
        self.assertEqual([e for e in events if e[0] != "read"], [])
        self.assertIn("không chắc tooltip là của ô này", reason)

    def test_wrong_pid_or_lost_frida_stops_before_reading(self):
        _tab, events, reason = simulate([LOW_SKILL], guard="Frida đang gắn PID 47904 nhưng game đang chọn là PID 31600")
        self.assertEqual(events, [])
        self.assertIn("PID 47904", reason)
        self.assertIn("KHÔNG hủy", reason)

    def test_frida_not_attached_never_falls_back_to_ocr(self):
        tab, events, reason = simulate([LOW_SKILL], frida_active=False)
        self.assertEqual(events, [])
        self.assertIn("KHÔNG dùng OCR thay thế", reason)
        tab._read_bag_tooltip.assert_not_called()


if __name__ == "__main__":
    unittest.main()
