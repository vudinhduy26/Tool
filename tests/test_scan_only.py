import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import bag_config
import bag_filter_tab
import scan_only as so
from bag_config import BagFilterConfig
from bag_filter_tab import SKILL_ONLY, BagFilterTab
from config import StatRule
from test_tooltip_text import GAME_DESC, GAME_LINES, rec


def verdict(keep):
    return Mock(is_match=keep, summary="ĐẠT" if keep else "Chưa đạt")


def decide(frida, ocr, mode="dự phòng", changed=True, keep=()):
    return so.scan_only_decision(frida, ocr, mode, tooltip_changed=changed,
                                 evaluate=lambda lines: verdict(tuple(lines) in keep))


OPTS = ["Lực Đạo + 204", "Nội Lực + 442", "Sinh Lực + 111", "Ngoại Công + 255", "[Hoa Sơn]Hữu Phong+3"]
OCR_OK = ["Luc Dao + 204", "Noi Luc + 442", "Sinh Luc + 111", "Ngoai Cong + 255", "[Hoa Son]Huu Phong+3"]


class DecisionTests(unittest.TestCase):
    def test_constant_matches_bag_tab(self):
        self.assertEqual(so.SKILL_ONLY, SKILL_ONLY)

    def test_agreement(self):
        row = decide(OPTS, OCR_OK, keep={tuple(OPTS), tuple(OCR_OK)})
        self.assertEqual((row["action"], row["frida_decision"], row["ocr_decision"]), ("GIỮ", "GIỮ", "GIỮ"))
        self.assertIn("khớp 5/5", row["compare"])
        row = decide(OPTS, OCR_OK)
        self.assertEqual((row["action"], row["reason"]), ("HỦY", "Frida và OCR cùng kết luận"))

    def test_disagreement_keeps(self):
        row = decide(OPTS, OCR_OK, keep={tuple(OCR_OK)})
        self.assertEqual(row["action"], "GIỮ")
        self.assertTrue(row["reason"].startswith("lệch: Frida HỦY, OCR GIỮ"))
        row = decide(OPTS, OCR_OK, keep={tuple(OPTS)})
        self.assertEqual(row["action"], "GIỮ")

    def test_missing_sources(self):
        self.assertEqual(decide(None, OCR_OK)["reason"], "thiếu Frida, theo OCR")
        self.assertEqual(decide(OPTS, [])["reason"], "thiếu OCR, theo Frida")
        self.assertEqual(decide(OPTS, ["ab"])["ocr_decision"], None)  # OCR hụt như vòng lọc thật.
        row = decide(None, ["[Hoa Son]Bat Phuong+2"], mode=SKILL_ONLY)
        self.assertEqual((row["action"], row["ocr_decision"]), ("HỦY", "HỦY"))  # Đọc nhanh kỹ năng vẫn hợp lệ.
        row = decide(None, [])
        self.assertEqual(row["action"], "GIỮ")
        self.assertIn("thiếu dữ liệu", row["reason"])

    def test_unchanged_tooltip_never_discards(self):
        row = decide(OPTS, OCR_OK, changed=False)
        self.assertEqual(row["action"], "GIỮ")
        self.assertIn("tooltip không đổi", row["reason"])

    def test_log_line(self):
        row = decide(OPTS, OCR_OK, keep={tuple(OCR_OK)})
        row.update(tooltip_ms=230, frida_ms=0.4, ocr_ms=1034, frida_attached=True)
        line = so.format_scan_row("[Quét thử] Ô #3", row)
        for part in ("DỰ KIẾN GIỮ", "rê→tooltip 230 ms", "Frida 0.4 ms", "OCR 1034 ms", "→ HỦY", "→ GIỮ", "so dòng"):
            self.assertIn(part, line)
        row = decide(None, [])
        row.update(frida_attached=True, frida_records=65)
        self.assertIn("Frida: không bắt được (65 chuỗi)", so.format_scan_row("x", row))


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

    def test_normal_build_defaults_and_old_configs_read_with_frida(self):
        self.assertFalse(BagFilterConfig().scan_only)
        self.assertTrue(BagFilterConfig().frida_text_mode)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bag_config.json"
            path.write_text("{}", encoding="utf-8")
            self.assertFalse(BagFilterConfig.load(path).scan_only)
            self.assertTrue(BagFilterConfig.load(path).frida_text_mode)
            with patch("bag_config.SCAN_ONLY_FORCED", True):
                self.assertTrue(BagFilterConfig.load(path).scan_only)
            # Cấu hình cũ (bản thử PR #18 lưu frida_text_mode=false, chưa có số phiên bản) chuyển sang Frida.
            path.write_text(json.dumps({"frida_text_mode": False, "sect_min_level": 3}), encoding="utf-8")
            old = BagFilterConfig.load(path)
            self.assertTrue(old.frida_text_mode)
            self.assertEqual(old.sect_min_level, 3)
            old.save(path)
            # Đã lưu với số phiên bản: chủ tự bỏ tick Frida (chọn OCR) thì được giữ.
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["tooltip_reader_version"], 1)
            saved["frida_text_mode"] = False
            path.write_text(json.dumps(saved), encoding="utf-8")
            self.assertFalse(BagFilterConfig.load(path).frida_text_mode)


def tooltip_images():
    blank = Image.new("RGB", (360, 460))
    shown = blank.copy()
    ImageDraw.Draw(shown).rectangle((150, 30, 300, 120), fill=(0, 255, 0))
    return blank, shown


class ScanOneSlotTests(unittest.TestCase):
    def make(self, records, ocr_lines, ocr_mode="dự phòng"):
        tab = scan_tab(frida_text_mode=True)
        blank, shown = tooltip_images()
        grabs = iter([blank] + [shown] * 20)
        tab._grab_tooltip = Mock(side_effect=lambda reg: next(grabs))
        tab._compute_tooltip_region = Mock(return_value=(0, 0, 360, 460))
        tab._validate_coordinate = Mock()
        tab._game_geometry = Mock(return_value=(1, (0, 0, 1000, 800)))
        tab._do_move = Mock()
        tab._do_click = Mock()
        tab._frida_text_active = True
        tab._text_reader = Mock()
        tab._text_reader.take.return_value = {"records": records, "dropped": 0}
        tab._read_bag_tooltip = Mock(return_value=(ocr_lines, ocr_mode))
        return tab

    def run_slot(self, tab):
        with patch("bag_filter_tab.get_monitor_rects", return_value=[]), patch("bag_filter_tab.time.sleep"):
            return tab._scan_one_slot(0, 50, 60, (0, 0, 200, 280))

    def test_real_game_tooltip_agrees_with_ocr(self):
        ocr = ["Khi hai + 172", "Sinh Luc + 8495", "Khang Tho+ 20%", "Luc Dao + 204", "[Hoa Son]Tieu Su+2"]
        tab = self.make([rec(GAME_DESC)], ocr)
        row = self.run_slot(tab)
        self.assertEqual(row["frida"], GAME_LINES)
        self.assertEqual((row["action"], row["frida_decision"], row["ocr_decision"]), ("GIỮ", "GIỮ", "GIỮ"))
        self.assertEqual(row["compare"], "khớp 5/5 dòng")
        for key in ("tooltip_ms", "frida_ms", "ocr_ms"):
            self.assertIsInstance(row[key], (int, float))
        tab._text_reader.arm.assert_called_once()
        tab._do_click.assert_not_called()
        self.assertEqual(tab._do_move.call_count, 2)
        self.assertIn("DỰ KIẾN GIỮ", tab._log_from_thread.call_args.args[0])

    def test_no_frida_capture_keeps_raw_tail_and_follows_ocr(self):
        tab = self.make([rec("Mục tiêu: Thành Lạc Dương")], ["[Hoa Son]Bat Phuong+2"], SKILL_ONLY)
        row = self.run_slot(tab)
        self.assertIsNone(row["frida"])
        self.assertEqual(row["frida_raw_tail"]["tooltip"], [])  # Chuỗi không phải tooltip chỉ được đếm.
        self.assertEqual(row["frida_raw_tail"]["other_count"], 1)
        self.assertNotIn("Lạc Dương", str(row["frida_raw_tail"]))
        self.assertEqual((row["action"], row["reason"]), ("HỦY", "thiếu Frida, theo OCR"))


def loop_tab(empty_map, usage=None):
    tab = Mock()
    tab.config = BagFilterConfig(scan_only=True, bag_grid_region=(0, 0, 200, 280), frida_text_mode=False,
                                 background_mode=True)
    tab._stop_event.is_set.return_value = tab._stop_event.wait.return_value = False
    tab._yield_if_user_active.return_value = False
    tab._reg.side_effect = lambda r: r
    tab._px.side_effect = round
    tab._scanned_count = tab._empty_count = 0
    tab._being_destroyed_cells = Mock(return_value=[])  # Không có ô tạm 'Đang tiêu hủy'.
    tab._scan_only_empty_map.return_value = list(empty_map)
    tab._read_bag_usage.return_value = usage
    tab._scan_only_suspects.side_effect = lambda reg, emap, label: BagFilterTab._scan_only_suspects(tab, reg, emap, label)
    tab.root.after.side_effect = lambda delay, callback, *args: callback(*args)
    return tab


def run_loop(tab):
    with tempfile.TemporaryDirectory() as tmp, patch("bag_filter_tab.LOGS_DIR", Path(tmp)), \
            patch("bag_filter_tab.enable_thread_dpi_awareness"):
        BagFilterTab._scan_only_loop(tab)
        reports = list(Path(tmp).glob("quet_thu_*.jsonl"))
        lines = [json.loads(line) for line in reports[0].read_text(encoding="utf-8").splitlines()] if reports else None
    return lines, tab.stop_auto.call_args.args[0]


ITEM = {"action": "HỦY", "reason": "Frida và OCR cùng kết luận", "frida": ["b"], "tooltip_changed": True}
NOTHING = {"action": "GIỮ", "reason": "thiếu dữ liệu: tooltip không đổi khi rê", "frida": None, "tooltip_changed": False}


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

    def test_loop_scans_filled_slots_writes_report_and_never_acts(self):
        tab = loop_tab([i % 2 == 0 for i in range(35)])
        rows = iter([{"action": "GIỮ", "reason": "lệch: Frida HỦY, OCR GIỮ → giữ cho an toàn", "frida": ["a"]},
                     {"action": "HỦY", "reason": "Frida và OCR cùng kết luận", "frida": ["b"]}] * 40)
        tab._scan_one_slot.side_effect = lambda *args: next(rows)
        lines, reason = run_loop(tab)
        tab._is_slot_empty_fast.assert_not_called()  # Không kiểm tra trống ngay trước khi rê nữa.
        scanned = tab._scan_one_slot.call_count
        self.assertEqual(tab._empty_count, 18)
        self.assertGreater(scanned, 0)
        self.assertEqual(len(lines), scanned)
        for name in ("_perform_destroy_slot", "_do_click", "_do_drag", "_handle_good_item", "_perform_buy_batch",
                     "_exit_destroy_mode", "_do_press_vk"):
            getattr(tab, name).assert_not_called()
        self.assertIn("Quét thử xong", reason)
        self.assertIn("Không hủy/mua/chuyển món nào", reason)
        self.assertIn("lệch → giữ", reason)
        self.assertIn("#1 hàng 1 cột 1", reason)

    def test_suspect_empty_slot_is_hovered_and_counted_as_item_when_it_has_one(self):
        empty_map = [False] * 35
        empty_map[5] = True  # Ảnh chụp vẫn thấy ô #6 trống, nhưng 'Dùng: 35/130'.
        tab = loop_tab(empty_map, usage=(35, 130))
        tab._scan_one_slot.side_effect = lambda *args: dict(ITEM)
        lines, reason = run_loop(tab)
        self.assertEqual(tab._scan_one_slot.call_count, 35)
        self.assertEqual(len(lines), 35)
        self.assertIn("ô có đồ 35", reason)
        self.assertIn("ô trống 0", reason)
        warning = " ".join(str(c.args[0]) for c in tab._log_from_thread.call_args_list)
        self.assertIn("sẽ rê kiểm tra các ô #6", warning)

    def test_suspect_slot_without_tooltip_is_a_real_empty(self):
        empty_map = [False] * 34 + [True]
        tab = loop_tab(empty_map, usage=(40, 130))
        tab._scan_one_slot.side_effect = lambda idx, *args: dict(NOTHING if idx == 34 else ITEM)
        lines, reason = run_loop(tab)
        self.assertEqual(len(lines), 34)
        self.assertIn("ô trống 1 (#35 hàng 7 cột 5)", reason)

    def test_empty_slots_without_usage_mismatch_are_skipped(self):
        empty_map = [False] * 30 + [True] * 5
        tab = loop_tab(empty_map, usage=(30, 130))
        tab._scan_one_slot.side_effect = lambda *args: dict(ITEM)
        lines, reason = run_loop(tab)
        self.assertEqual(tab._scan_one_slot.call_count, 30)
        self.assertIn("ô trống 5", reason)


if __name__ == "__main__":
    unittest.main()
