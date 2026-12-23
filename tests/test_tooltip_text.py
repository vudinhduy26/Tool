import unittest
from unittest.mock import Mock

import tooltip_text as tt
from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab
from config import StatRule
from virtual_hover import VirtualHoverError

OPTS = ["Lực Đạo +206", "Nội Lực +442", "Sinh Lực +111", "Ngoại Công +255"]
SKILL = "[Hoa Sơn] Hữu Phong +3"
# Chuỗi Lua thật lấy từ bản dò trên game (probe 22/12, quét bộ nhớ): 2 dòng xanh dương cố định, 4 OPT xanh lá, kỹ năng.
GAME_DESC = ("^1EFF00^6ab3ffSinh Lực + 7876\rNội Lực + 3873\r^1EFF00Khí hải + 172\rSinh Lực + 8495\r"
             "Kháng Thổ+ 20%\rLực Đạo + 204\r^BBBBBB[Hoa Sơn]Tiêu Sử+2")
GAME_LINES = ["Khí hải + 172", "Sinh Lực + 8495", "Kháng Thổ+ 20%", "Lực Đạo + 204", "[Hoa Sơn]Tiêu Sử+2"]


def rec(out, fn="_snwprintf", fmt="%s"):
    return {"fn": fn, "fmt": fmt, "out": out, "ra": "xajh.exe+0x1234"}


class CleanTextTests(unittest.TestCase):
    def test_strips_color_codes_and_splits_lines(self):
        text = "^ffffffKiếm Phổ\r^00ff00Lực Đạo  +206\\r^#00FF00Nội Lực +442\n\n"
        self.assertEqual(tt.clean_text(text), ["Kiếm Phổ", "Lực Đạo +206", "Nội Lực +442"])

    def test_normalizes_to_composed_unicode(self):
        decomposed = "Lực Đạo +206"
        self.assertEqual(tt.clean_text(decomposed), ["Lực Đạo +206"])

    def test_empty(self):
        self.assertEqual(tt.clean_text(""), [])
        self.assertEqual(tt.clean_text(None), [])


class TooltipLinesTests(unittest.TestCase):
    def test_drops_format_strings_numbers_and_paths(self):
        records = [rec("%s +%d"), rec("+206"), rec("data\\item\\icon.dds"), rec("Lực Đạo +206")]
        self.assertEqual(tt.tooltip_lines(records), ["Lực Đạo +206"])

    def test_rebuilt_tooltip_keeps_latest_order(self):
        old = [rec(line) for line in ["Lực Đạo +206", "Thân Pháp +99", "[Thiếu Lâm] La Hán +2"]]
        new = [rec(line) for line in OPTS + [SKILL]]
        lines = tt.tooltip_lines(old + new + new)
        self.assertEqual(lines[-5:], OPTS + [SKILL])
        self.assertEqual(lines.count("Lực Đạo +206"), 1)


class BagTooltipLinesTests(unittest.TestCase):
    def test_picks_four_opts_above_skill(self):
        lines = ["Phượng Hoàng Giới", "Lực Đạo +201", "Thể Phách +205"] + OPTS + [SKILL, "Giá bán: 10"]
        self.assertEqual(tt.bag_tooltip_lines(lines), OPTS + [SKILL])

    def test_needs_skill_line_and_four_opts(self):
        self.assertIsNone(tt.bag_tooltip_lines(OPTS))
        self.assertIsNone(tt.bag_tooltip_lines(OPTS[:3] + [SKILL]))
        self.assertIsNone(tt.bag_tooltip_lines([]))

    def test_does_not_borrow_opts_from_previous_tooltip(self):
        lines = OPTS + ["[Thiếu Lâm] La Hán +2", "Thân Pháp +99", SKILL]
        self.assertIsNone(tt.bag_tooltip_lines(lines))

    def test_percent_opts(self):
        lines = ["Kháng Thổ +20%", "Bạo Kích +367", "Khí Huyết +169", "Tinh Thông +1%", "[Nhật Nguyệt] Từ Điện +2"]
        self.assertEqual(tt.bag_tooltip_lines(lines), lines)


class ParseBagTooltipTests(unittest.TestCase):
    def test_real_game_description(self):
        self.assertEqual(tt.parse_bag_tooltip([rec(GAME_DESC, fn="luaS_newlstr")]), GAME_LINES)

    def test_two_full_descriptions_are_not_guessed(self):
        # Trước đây chuỗi mới nhất thắng, mà chuỗi mới nhất là của món đang mặc khi có bảng so sánh.
        other = "^1EFF00" + "\r".join(OPTS) + "\r^BBBBBB[Hoa Sơn] Hữu Phong +3"
        records = [rec(other), rec("Lực Đạo + 204"), rec("Hoa Sơn"), rec(GAME_DESC), rec("[Hoa Sơn]")]
        self.assertIsNone(tt.parse_bag_tooltip(records))
        self.assertEqual(tt.parse_bag_tooltip(records[1:]), GAME_LINES)

    def test_repeated_opt_inside_one_description_is_kept(self):
        desc = "\r".join(["Lực Đạo + 204", "Lực Đạo + 204", "Nội Lực + 15", "Sinh Lực + 88", "[Hoa Sơn]Tiêu Sử+2"])
        self.assertEqual(tt.parse_bag_tooltip([rec(desc)])[:2], ["Lực Đạo + 204", "Lực Đạo + 204"])

    def test_pieces_fall_back_to_merged_lines(self):
        self.assertEqual(tt.parse_bag_tooltip([rec(line) for line in OPTS + [SKILL]]), OPTS + [SKILL])

    def test_only_skill_line_is_not_enough(self):
        records = [rec("^BBBBBB[Hoa Sơn]Tiêu Sử+2"), rec("Hoa Sơn"), rec("Tiêu Sử")]
        self.assertIsNone(tt.parse_bag_tooltip(records))


class CompareTests(unittest.TestCase):
    def test_ignores_accents_and_spaces(self):
        ocr = ["Luc Dao + 206", "Nội Lực + 442", "Sinh Luc+111", "Ngoai Cong + 255", "[Hoa Son]Huu Phong+3"]
        self.assertEqual(tt.compare_lines(OPTS + [SKILL], ocr), (5, 5, []))

    def test_reports_differences(self):
        ocr = ["Luc Dao + 208"] + OPTS[1:] + ["[Hoa Son]Bat Phuong+3"]
        matched, total, diffs = tt.compare_lines(OPTS + [SKILL], ocr)
        self.assertEqual((matched, total), (3, 5))
        self.assertEqual(diffs, ["Lực Đạo +206", SKILL])
        self.assertIn("khớp 3/5 dòng", tt.describe_comparison(OPTS + [SKILL], ocr))


class FakeApi:
    def __init__(self, records=()):
        self.records = list(records)
        self.armed = 0

    problem_text = ""

    def hooked(self):
        return ["luaS_newlstr@xajh.exe+0x69c0"]

    def problem(self):
        return self.problem_text

    def arm(self):
        self.armed += 1
        return self.armed

    def take(self):
        return {"seq": self.armed, "records": self.records, "dropped": 0}

    def disarm(self):
        return True

    def stats(self):
        return {"seq": self.armed, "errors": 0, "lastError": ""}


class ReaderTests(unittest.TestCase):
    def make(self, fail=False, problem=""):
        api = FakeApi([rec(SKILL)])
        api.problem_text = problem
        script = Mock(exports_sync=api)
        if fail:
            script.load.side_effect = RuntimeError("bị chặn")
        session = Mock()
        session.create_script.return_value = script
        frida = Mock()
        frida.attach.return_value = session
        log = Mock()
        reader = tt.TooltipTextReader(log, frida_loader=lambda: frida, pid_of=lambda hwnd: 42,
                                      describe=lambda pid: f"PID={pid}")
        return reader, api, script, session, log

    def test_attach_arm_take_detach(self):
        reader, api, script, session, log = self.make()
        self.assertIn("chỉ đọc", reader.attach(100))
        reader.arm()
        self.assertEqual(reader.take()["records"], [rec(SKILL)])
        self.assertIn("đã gỡ hook khỏi PID=42", reader.detach("xong"))
        script.unload.assert_called_once()
        session.detach.assert_called_once()
        self.assertFalse(reader.attached)
        self.assertEqual(reader.take()["records"], [])  # Đã gỡ: không ném lỗi.

    def test_missing_lua_function_refuses_to_attach(self):
        reader, _api, script, session, _log = self.make(problem="tìm thấy 0 chỗ")
        with self.assertRaisesRegex(VirtualHoverError, "game có thể đã cập nhật"):
            reader.attach(100)
        script.unload.assert_called_once()
        self.assertFalse(reader.attached)

    def test_out_of_address_space_suggests_restarting_the_game(self):
        reader, _api, script, session, _log = self.make()
        frida = Mock()
        frida.attach.side_effect = RuntimeError("unable to allocate target memory")
        reader._frida_loader = lambda: frida
        with self.assertRaisesRegex(VirtualHoverError, "khởi động lại game"):
            reader.attach(100)
        self.assertEqual(tt.attach_hint(RuntimeError("process not found")), "")

    def test_attach_failure_cleans_up(self):
        reader, _api, script, session, _log = self.make(fail=True)
        with self.assertRaises(VirtualHoverError):
            reader.attach(100)
        session.detach.assert_called_once()
        self.assertFalse(reader.attached)


def make_tab(records, ocr_lines, compare=True):
    tab = BagFilterTab.__new__(BagFilterTab)
    tab.config = BagFilterConfig(frida_text_mode=True, frida_text_compare=compare, sect_filter_enabled=True,
                                 selected_sects=["Hoa Sơn"], rules=[StatRule(name="Lực Đạo", min_value=200)],
                                 min_matched_rules=1)
    tab._frida_text_active = True
    tab._text_reader = Mock()
    tab._text_reader.take.return_value = {"records": records, "dropped": 0}
    tab._read_bag_tooltip = Mock(return_value=(ocr_lines, "dự phòng"))
    tab._dump_frida_text = Mock()
    tab._log_from_thread = Mock()
    return tab


class ReadTooltipTextTests(unittest.TestCase):
    def test_real_game_description_keeps_good_item(self):
        tab = make_tab([rec(GAME_DESC)], [], compare=False)
        lines, mode = tab._read_tooltip_text(None, "[Ô #1]")
        self.assertEqual((lines, mode), (GAME_LINES, tt.HOOK_SOURCE_LABEL))
        tab.config.sect_min_level = 2
        tab.config.sect_skills = {"Hoa Sơn": ""}  # Mặc định chỉ nhận Hữu Phong; món dò được là Tiêu Sử.
        self.assertTrue(tab._evaluate_tooltip_lines(lines).is_match)

    def test_uses_frida_lines_when_they_agree_with_ocr(self):
        tab = make_tab([rec(line) for line in OPTS + [SKILL]], OPTS + [SKILL])
        lines, mode = tab._read_tooltip_text(None, "[Ô #1]")
        self.assertEqual(lines, OPTS + [SKILL])
        self.assertEqual(mode, "Frida text, OCR khớp 5/5 dòng")

    def test_without_compare_skips_ocr(self):
        tab = make_tab([rec(line) for line in OPTS + [SKILL]], [], compare=False)
        self.assertEqual(tab._read_tooltip_text(None, "[Ô #1]"), (OPTS + [SKILL], tt.HOOK_SOURCE_LABEL))
        tab._read_bag_tooltip.assert_not_called()

    def test_falls_back_to_ocr_when_nothing_captured(self):
        tab = make_tab([rec("Kênh Thế Giới")], OPTS + [SKILL], compare=False)
        self.assertEqual(tab._read_tooltip_text(None, "[Ô #1]"), (OPTS + [SKILL], "dự phòng"))
        self.assertIn("dùng OCR", tab._log_from_thread.call_args.args[0])

    def test_disagreement_keeps_the_item(self):
        bad_skill = "[Hoa Sơn] Hữu Phong +1"  # Dưới cấp 3 tối thiểu → Frida nói hủy, OCR nói giữ.
        tab = make_tab([rec(line) for line in OPTS + [bad_skill]], OPTS + [SKILL])
        tab.config.sect_min_level = 3
        lines, mode = tab._read_tooltip_text(None, "[Ô #1]")
        self.assertEqual(lines, OPTS + [SKILL])
        self.assertIn("giữ", mode)
        self.assertTrue(tab._evaluate_tooltip_lines(lines).is_match)
        self.assertIn("GIỮ cho an toàn", tab._log_from_thread.call_args.args[0])

    def test_inactive_hook_reads_ocr(self):
        tab = make_tab([], OPTS + [SKILL])
        tab._frida_text_active = False
        self.assertEqual(tab._read_tooltip_text(None, "[Ô #1]"), (OPTS + [SKILL], "dự phòng"))


if __name__ == "__main__":
    unittest.main()


class DestroyMarkerTest(unittest.TestCase):
    def test_finds_destroy_or_restore_lines_only(self):
        from tooltip_text import destroy_marker_lines
        records = [{"out": "^FF0000Đang tiêu hủy\nCăn Cốt + 303"}, {"out": "Có thể hồi phục trong túi"},
                   {"out": "Đang tiêu hủy"}, {"out": None}]
        self.assertEqual(destroy_marker_lines(records), ["Đang tiêu hủy", "Có thể hồi phục trong túi"])
        self.assertEqual(destroy_marker_lines([{"out": "Lực Đạo + 208"}]), [])
