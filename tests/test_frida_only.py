"""Quét thử bằng Frida độc lập: chờ theo tín hiệu, chống chuỗi trễ/dở dang, không bao giờ gọi OCR."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import scan_only as so
from bag_config import BagFilterConfig, compute_grid_centers
from bag_filter_tab import BagFilterTab
from config import StatRule

GRID = (0, 0, 200, 280)
SLOTS = compute_grid_centers(GRID, 7, 5)


def desc(opts, skill):
    return "^1EFF00^6ab3ffSinh Lực + 7876\rNội Lực + 3873\r^1EFF00" + "\r".join(opts) + "\r^BBBBBB" + skill


ITEM_A = desc(["Khí hải + 172", "Sinh Lực + 8495", "Kháng Thổ+ 20%", "Lực Đạo + 204"], "[Hoa Sơn]Tiêu Sử+2")
ITEM_B = desc(["Căn Cốt + 298", "Kháng Độc + 20%", "Ngoại Công + 1227", "Giảm kháng Độc + 20%"], "[Hành Sơn]Khinh Ngâm +1")
GOOD = desc(["Lực Đạo + 210", "Sinh Lực + 8495", "Kháng Thổ+ 20%", "Nội Lực + 4102"], "[Hoa Sơn]Hữu Phong+3")
NOISE = "Mục tiêu: Thành Lạc Dương"


class FakeGame:
    """Game giả: tooltip (chuỗi Lua + ảnh) theo ô đang rê. Chuỗi xuất hiện sau vài lần hỏi, trước là phần dở dang."""

    def __init__(self, items, *, build_polls=2, stale=None, frozen_screen=False, never=()):
        self.items = dict(items)            # chỉ số ô -> mô tả, thiếu = ô trống
        self.build_polls = build_polls      # số lần take() trước khi chuỗi đủ xuất hiện
        self.stale = stale                  # chuỗi của ô trước đến trễ ngay sau arm (lần rê đầu)
        self.frozen_screen = frozen_screen  # WGC không có khung mới: ảnh luôn như cũ
        self.never = set(never)             # ô có đồ nhưng game không dựng chuỗi (vd. hook trượt)
        self.hover = None
        self.records = []
        self.polls = 0
        self.arms = 0
        self.screen = Image.new("RGB", (360, 460))

    def move(self, x, y):
        self.hover = SLOTS.index((x, y)) if (x, y) in SLOTS else None
        self.polls = 0

    def arm(self):
        self.arms += 1
        self.records = [{"out": NOISE}]
        if self.stale is not None and self.arms == 1:
            self.records.append({"out": self.stale})

    def take(self):
        self.polls += 1
        text = self.items.get(self.hover)
        if text and self.hover not in self.never:
            if self.polls == self.build_polls:
                self.records.append({"out": text.rsplit("\r", 1)[0]})  # Phần đầu, chưa có dòng kỹ năng.
            elif self.polls == self.build_polls + 1:
                self.records.append({"out": text})
        return {"records": list(self.records), "dropped": 0}

    def grab(self, _reg):
        if not self.frozen_screen:
            image = Image.new("RGB", (360, 460))
            text = self.items.get(self.hover)
            if text:
                shade = 100 + hash(text) % 150  # Cùng nội dung -> cùng ảnh (hai món trùng chỉ số).
                ImageDraw.Draw(image).rectangle((150, 30, 300, 120), fill=(0, 255, 0))
                ImageDraw.Draw(image).rectangle((150, 130, 300, 160), fill=(shade, shade, shade))
            self.screen = image
        return self.screen


def make_tab(game, **config):
    tab = BagFilterTab.__new__(BagFilterTab)
    tab.config = BagFilterConfig(scan_only=True, frida_text_mode=True, frida_text_compare=False,
                                 bag_grid_region=GRID, tooltip_mode="left", sect_filter_enabled=True,
                                 selected_sects=["Hoa Sơn"], sect_min_level=3,
                                 rules=[StatRule(name="Lực Đạo", min_value=200)], min_matched_rules=1,
                                 background_mode=True, **config)
    tab._stop_event = threading.Event()
    tab._log_from_thread = Mock()
    tab._grab_tooltip = Mock(side_effect=game.grab)
    tab._compute_tooltip_region = Mock(return_value=(0, 0, 360, 460))
    tab._validate_coordinate = Mock()
    tab._game_geometry = Mock(return_value=(1, (0, 0, 1000, 800)))
    tab._px = round
    tab._reg = lambda region: region
    tab._do_move = Mock(side_effect=game.move)
    tab._frida_text_active = True
    tab._text_reader = Mock()
    tab._text_reader.arm.side_effect = game.arm
    tab._text_reader.take.side_effect = game.take
    tab.ocr = Mock()
    tab._read_bag_tooltip = Mock(side_effect=AssertionError("Frida độc lập không được gọi OCR"))
    tab._read_bag_usage = Mock(side_effect=AssertionError("Frida độc lập không được đọc 'Dùng' bằng OCR"))
    for name in ("_do_click", "_do_drag", "_do_press_vk", "_perform_destroy_slot", "_handle_good_item"):
        setattr(tab, name, Mock(side_effect=AssertionError(f"{name} bị gọi khi quét thử")))
    return tab


FAST = {"FRIDA_TIMEOUT_S": 0.3, "EMPTY_PROBE_S": 0.15, "SCREEN_CONFIRM_S": 0.1, "NEUTRAL_WAIT_S": 0.0,
        "FRIDA_STABLE_S": 0.0, "FRIDA_POLL_S": 0.001}


def fast():
    patches = [patch.object(so, name, value) for name, value in FAST.items()]
    patches += [patch("bag_filter_tab.get_monitor_rects", return_value=[]), patch("bag_filter_tab.time.sleep")]
    return patches


class SlotTests(unittest.TestCase):
    def setUp(self):
        for p in fast():
            p.start()
            self.addCleanup(p.stop)

    def slot(self, game, idx, previous=None, suspect=False):
        tab = make_tab(game)
        return tab, tab._scan_one_slot_frida(idx, *SLOTS[idx], GRID, suspect_empty=suspect, previous=previous)

    def test_reads_full_tooltip_after_partial_one_without_ocr(self):
        game = FakeGame({0: ITEM_A})
        tab, row = self.slot(game, 0)
        self.assertEqual(row["frida"][-1], "[Hoa Sơn]Tiêu Sử+2")
        self.assertEqual(len(row["frida"]), 5)
        self.assertEqual((row["action"], row["reason"], row["retries"]), ("HỦY", "chỉ Frida", 0))
        self.assertGreaterEqual(game.polls, 3)  # Đã đợi qua phần dở dang tới khi đủ.
        tab.ocr.assert_not_called()
        self.assertIn("OPT: Khí hải + 172", tab._log_from_thread.call_args.args[0])

    def test_good_item_is_kept(self):
        _tab, row = self.slot(FakeGame({0: GOOD}), 0)
        self.assertEqual((row["action"], row["frida_decision"]), ("GIỮ", "GIỮ"))

    def test_late_string_of_previous_slot_is_not_taken(self):
        # Chuỗi ô #5 (ITEM_A) đến trễ sau khi rê ô #6 (ITEM_B): phải ra ITEM_B, không phải ITEM_A.
        game = FakeGame({4: ITEM_A, 5: ITEM_B}, stale=ITEM_A, build_polls=3)
        game.hover = 4
        prev = ["Khí hải + 172", "Sinh Lực + 8495", "Kháng Thổ+ 20%", "Lực Đạo + 204", "[Hoa Sơn]Tiêu Sử+2"]
        _tab, row = self.slot(game, 5, previous=prev)  # Vòng quét luôn truyền dòng của ô trước.
        self.assertEqual(row["frida"][-1], "[Hành Sơn]Khinh Ngâm +1")
        self.assertEqual(row["retries"], 1)  # Chuỗi trễ giống ô trước → rê lại từ dòng 'Dùng'.

    def test_late_string_with_frozen_screen_is_retried_then_kept(self):
        game = FakeGame({4: ITEM_A, 5: ITEM_B}, stale=ITEM_A, frozen_screen=True, never={5})
        _tab, row = self.slot(game, 5, previous=None)
        self.assertEqual(row["action"], "GIỮ")
        self.assertTrue(row["reason"].startswith(("thiếu", "không chắc")))
        self.assertEqual(row["retries"], so.MAX_ATTEMPTS - 1)

    def test_two_identical_items_confirmed_by_retry_from_neutral(self):
        # Ô #2 giống hệt ô #1 và tooltip hiện cùng chỗ: lần rê đầu màn hình không đổi, chuỗi trùng ô trước.
        prev = ["Khí hải + 172", "Sinh Lực + 8495", "Kháng Thổ+ 20%", "Lực Đạo + 204", "[Hoa Sơn]Tiêu Sử+2"]
        game = FakeGame({0: ITEM_A, 1: ITEM_A})
        game.move(*SLOTS[0])
        game.grab(None)  # Tooltip ô #1 đang hiện.
        tab, row = self.slot(game, 1, previous=prev)
        self.assertEqual((row["action"], row["reason"], row["retries"]), ("HỦY", "chỉ Frida", 1))
        self.assertEqual(row["frida"], prev)
        self.assertFalse(row["attempts"][0]["screen_changed"])
        self.assertTrue(row["attempts"][1]["screen_changed"])

    def test_identical_items_with_screen_never_changing_are_kept(self):
        prev = ["Khí hải + 172", "Sinh Lực + 8495", "Kháng Thổ+ 20%", "Lực Đạo + 204", "[Hoa Sơn]Tiêu Sử+2"]
        game = FakeGame({0: ITEM_A, 1: ITEM_A}, frozen_screen=True)
        tab, row = self.slot(game, 1, previous=prev)
        self.assertEqual(row["action"], "GIỮ")
        self.assertTrue(row["reason"].startswith("không chắc"))
        self.assertEqual(row["retries"], so.MAX_ATTEMPTS - 1)
        moves = [c.args for c in tab._do_move.call_args_list]
        self.assertIn((40, -17), moves)  # Đã rê ra dòng 'Dùng' trước khi thử lại.

    def test_real_empty_slot(self):
        tab, row = self.slot(FakeGame({}), 7, suspect=True)
        self.assertTrue(row["empty"])
        self.assertEqual(row["retries"], 0)

    def test_slot_6_looking_empty_but_holding_an_item_is_scanned(self):
        _tab, row = self.slot(FakeGame({5: ITEM_B}), 5, suspect=True)
        self.assertNotIn("empty", row)
        self.assertEqual(row["position"], "hàng 2 cột 1")
        self.assertEqual(row["frida"][-1], "[Hành Sơn]Khinh Ngâm +1")

    def test_timeout_keeps_with_reason(self):
        _tab, row = self.slot(FakeGame({3: ITEM_A}, never={3}), 3)
        self.assertEqual(row["action"], "GIỮ")
        self.assertIn("thiếu dữ liệu", row["reason"])
        self.assertEqual(len(row["attempts"]), so.MAX_ATTEMPTS)

    def test_stop_during_wait_returns_none(self):
        game = FakeGame({0: ITEM_A}, never={0})
        tab = make_tab(game)
        tab._stop_event.set()
        self.assertIsNone(tab._scan_one_slot_frida(0, *SLOTS[0], GRID, suspect_empty=False))


class LoopTests(unittest.TestCase):
    def setUp(self):
        for p in fast():
            p.start()
            self.addCleanup(p.stop)

    def run_loop(self, game, empty_map):
        tab = make_tab(game)
        tab.root = Mock()
        tab.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        tab.stop_auto = Mock()
        tab._update_stats_lbl = Mock()
        tab._yield_if_user_active = Mock(return_value=False)
        tab._scanned_count = tab._empty_count = 0
        tab._scan_only_empty_map = Mock(return_value=empty_map)
        tab._frida_text_session = Mock(return_value=Mock(__enter__=Mock(), __exit__=Mock(return_value=False)))
        with tempfile.TemporaryDirectory() as tmp, patch("bag_filter_tab.LOGS_DIR", Path(tmp)), \
                patch("bag_filter_tab.enable_thread_dpi_awareness"):
            BagFilterTab._frida_only_loop(tab)
            report = next(Path(tmp).glob("quet_thu_*.jsonl"), None)
            rows = [json.loads(line) for line in report.read_text(encoding="utf-8").splitlines()] if report else []
        return tab, rows, tab.stop_auto.call_args.args[0]

    def test_full_bag_scans_35_unique_slots_including_6_without_ocr(self):
        items = {i: (ITEM_A if i % 2 else ITEM_B) for i in range(35)}
        items[12] = items[13] = GOOD  # Hai món trùng chỉ số liền nhau.
        empty_map = [False] * 35
        empty_map[5] = True  # Ô #6 trông như trống.
        tab, rows, reason = self.run_loop(FakeGame(items), empty_map)
        self.assertEqual(sorted(r["slot"] for r in rows), list(range(1, 36)))
        self.assertTrue(all(not r.get("empty") for r in rows))
        self.assertEqual([r["action"] for r in rows if r["slot"] in (13, 14)], ["GIỮ", "GIỮ"])
        self.assertIn("ô có đồ 35", reason)
        self.assertIn("ô trống 0", reason)
        self.assertIn("cả lượt", reason)
        self.assertIn("Không hủy/mua/chuyển món nào", reason)
        tab.ocr.assert_not_called()
        tab._read_bag_tooltip.assert_not_called()
        tab._read_bag_usage.assert_not_called()
        for row in rows:
            for key in ("wait_ms", "confirm_ms", "retries", "slot_ms", "attempts"):
                self.assertIn(key, row)

    def test_real_empty_slots_are_listed(self):
        items = {i: ITEM_A for i in range(30)}
        tab, rows, reason = self.run_loop(FakeGame(items), [False] * 30 + [True] * 5)
        self.assertIn("ô trống 5 (#31 hàng 7 cột 1", reason)
        self.assertEqual(tab._empty_count, 5)

    def test_without_frida_it_does_not_scan(self):
        game = FakeGame({0: ITEM_A})
        tab = make_tab(game)
        tab._frida_text_active = False
        tab.root = Mock()
        tab.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        tab.stop_auto = Mock()
        tab._frida_text_session = Mock(return_value=Mock(__enter__=Mock(), __exit__=Mock(return_value=False)))
        with patch("bag_filter_tab.enable_thread_dpi_awareness"):
            BagFilterTab._frida_only_loop(tab)
        self.assertIn("KHÔNG quét", tab.stop_auto.call_args.args[0])
        tab._do_move.assert_not_called()
        tab.ocr.assert_not_called()


if __name__ == "__main__":
    unittest.main()
