"""Vũ Khí và Tứ Linh đọc tooltip bằng Frida: phân tích chuỗi, kết quả cũ, PID, dừng an toàn, bản thử chỉ đọc."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import frida_tooltip as ft
from app import AutoTayLuyenApp
from config import AppConfig, StatRule, WeaponSkillFilter
from tu_linh_tab import TuLinhConfig, TuLinhTab
from weapon_scan import evaluate_weapon_reading

BAG = ("^1EFF00^6ab3ffSinh Lực + 7876\rNội Lực + 3873\r^1EFF00Khí hải + 172\rSinh Lực + 8495\r"
       "Kháng Thổ+ 20%\rLực Đạo + 204\r^BBBBBB[Hoa Sơn]Tiêu Sử+2")


def weapon_desc(opts, skill):
    return "^ffffffCấp ^FD2D31: 95\r^1EFF00" + "\r".join(opts) + "\r^BBBBBB" + skill


W1 = weapon_desc(["Lực Đạo + 210", "Sinh Lực + 8495", "Bạo Kích + 360", "Nội Lực + 4102", "Chống Đỡ + 560"],
                 "[Hoa Sơn]Hữu Phong+3")
W2 = weapon_desc(["Căn Cốt + 298", "Kháng Độc + 20%", "Ngoại Công + 1227", "Giảm kháng Độc + 20%", "Khí hải + 170"],
                 "[Hoa Sơn]Hữu Phong+1")
T1 = ("^ffffffThanh Long\r^1EFF00Sinh Lực + 300\rNội Lực + 200\rBạo Kích + 50\r"
      "^ffcb40Sao 20: Ngoại Công + 100\r^ffffffGiá bán: 10")
T2 = "^1EFF00Sinh Lực + 310\rNội Lực + 190\rChống Đỡ + 40"
SET_REAL = ("^FFFFFFThuộc tính trang phục\r^1EFF002 Giới Chỉ: \r\u3000Thể Phách + 324 (+5％)\r^1EFF002 Hộ Phù: "
            "\r\u3000Căn Cốt + 339 (+10％)\r^1EFF00Trang bị 4 món: \r\u3000Toàn bộ điểm tư chất + 324 (+5％)\r")
# Chuỗi thật vũ khí 22/12 10:37 (Test rê ảo): 2 dòng xanh dương, 5 OPT xanh lá, 3 dòng tím, kỹ năng tô xanh lá.
WEAPON_REAL = ("^1EFF00^6ab3ffNgoại Công + 1350\rToàn bộ điểm tư chất + 223\r^1EFF00Sinh Lực + 5957\rThể Phách + 206\r"
               "Kháng Hỏa + 20%\rCương Trực + 664\rGiảm kháng Thổ + 21%\r^9287ffSinh Lực + 5%\rLực Đạo + 223\r"
               "Thể Phách + 221\r^1EFF00[Hoa Sơn]Già Nguyệt+1")


class ParseTests(unittest.TestCase):
    def test_bag_description_by_color(self):
        item = ft.parse_item(BAG, opt_count=4, need_skill=True)
        self.assertEqual(item.opts, ("Khí hải + 172", "Sinh Lực + 8495", "Kháng Thổ+ 20%", "Lực Đạo + 204"))
        self.assertEqual(item.skill, "[Hoa Sơn]Tiêu Sử+2")
        # Không giới hạn số OPT: vẫn chỉ lấy dòng xanh lá (2 dòng xanh dương cố định bị bỏ).
        self.assertEqual(len(ft.parse_item(BAG).opts), 4)

    def test_weapon_five_opts_and_skill(self):
        item = ft.parse_item(W1, opt_count=5, need_skill=True)
        self.assertEqual(len(item.opts), 5)
        self.assertEqual(item.skill, "[Hoa Sơn]Hữu Phong+3")
        self.assertIsNone(ft.parse_item(W1.rsplit("\r", 1)[0], opt_count=5, need_skill=True))  # Chưa có kỹ năng.
        self.assertIsNone(ft.parse_item(weapon_desc(["Lực Đạo + 210"] * 4, "[Hoa Sơn]Hữu Phong+3"), opt_count=5,
                                        need_skill=True))

    def test_tu_linh_green_lines_without_set_bonus(self):
        item = ft.parse_item(T1)
        self.assertEqual(item.opts, ("Sinh Lực + 300", "Nội Lực + 200", "Bạo Kích + 50"))
        self.assertIsNone(item.skill)
        self.assertIsNone(ft.parse_item("^ffffffGiá bán: 10\rMục tiêu: Thành Lạc Dương"))

    def test_real_weapon_sample(self):
        item = ft.parse_item(WEAPON_REAL, opt_count=5, need_skill=True)
        self.assertEqual(item.opts, ("Sinh Lực + 5957", "Thể Phách + 206", "Kháng Hỏa + 20%", "Cương Trực + 664",
                                     "Giảm kháng Thổ + 21%"))
        self.assertEqual(item.skill, "[Hoa Sơn]Già Nguyệt+1")
        # Bản dựng dở (chưa có kỹ năng) không được nhận.
        self.assertIsNone(ft.parse_item(WEAPON_REAL.rsplit("\r", 1)[0], opt_count=5, need_skill=True))

    def test_mid_line_code_colors_following_lines(self):
        lines = ft.colored_lines("^ffffffCấp ^FD2D31: 95\rSức bền: 100%")
        self.assertEqual(lines, [("FFFFFF", "Cấp : 95"), ("FD2D31", "Sức bền: 100%")])

    def test_latest_complete_description_wins(self):
        records = [{"out": W1}, {"out": W2.rsplit("\r", 1)[0]}, {"out": W2}, {"out": "Mục tiêu"}]
        self.assertEqual(ft.parse_latest(records, opt_count=5, need_skill=True).skill, "[Hoa Sơn]Hữu Phong+1")


class FakeReader:
    """Giả TooltipTextReader: mỗi lần arm() bắt đầu một lần dựng; take() trả dần chuỗi."""

    def __init__(self, builds, pid=31600):
        self.builds = list(builds)   # mỗi phần tử: chuỗi mô tả cho một lần rê (None = không có tooltip)
        self.pid = pid
        self.attached = True
        self.arms = 0
        self.current = None
        self.polls = 0

    def attach(self, hwnd):
        self.attached = True
        return "ok"

    def detach(self, reason=""):
        self.attached = False

    def arm(self, clear=True):
        self.arms += 1
        self.current = self.builds[min(self.arms, len(self.builds)) - 1]
        self.polls = 0

    def take(self):
        self.polls += 1
        records = [{"out": "Mục tiêu: Thành Lạc Dương"}]
        if self.current and self.polls >= 2:
            records.append({"out": self.current.rsplit("\r", 1)[0]})
        if self.current and self.polls >= 3:
            records.append({"out": self.current})
        return {"records": records}


def tab_reader(fake, pid=31600, samples=None):
    return ft.FridaTabReader("Thử", Mock(), reader_factory=lambda: fake, pid_of=lambda hwnd: pid, samples_path=samples)


def quick_read(reader, **kwargs):
    kwargs.setdefault("parse", lambda records: ft.parse_latest(records, opt_count=5, need_skill=True))
    kwargs.setdefault("shows_tooltip", lambda: (True, Image.new("RGB", (4, 4))))
    with patch.object(ft, "STABLE_S", 0.0), patch.object(ft, "POLL_S", 0.0), patch.object(ft, "NEUTRAL_WAIT_S", 0.0):
        return reader.read(1, Mock(), wait=lambda s: False, timeout=0.05, **kwargs)


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.samples = Path(self.tmp.name) / "mau.jsonl"

    def test_new_result_after_partial_build(self):
        fake = FakeReader([W1])
        reader = tab_reader(fake, samples=lambda: self.samples)
        reader.ensure(1)
        read = quick_read(reader)
        self.assertTrue(read.ok)
        self.assertEqual(read.item.skill, "[Hoa Sơn]Hữu Phong+3")
        self.assertIn("OPT: Lực Đạo + 210", ft.describe_read("Vũ Khí", read))
        self.assertEqual(json.loads(self.samples.read_text(encoding="utf-8"))["lines"][-1], "[Hoa Sơn]Hữu Phong+3")

    def test_old_result_after_click_stops(self):
        old = ft.parse_item(W1, opt_count=5, need_skill=True)
        fake = FakeReader([W1, W1, W1, W1])
        reader = tab_reader(fake)
        reader.ensure(1)
        with patch("frida_tooltip.TooltipTextReader"), patch("app_logger.LOGS_DIR", Path(self.tmp.name)):
            read = quick_read(reader, previous_key=old.key)
        self.assertFalse(read.ok)
        self.assertIn("kết quả cũ", read.problem)
        self.assertEqual(len(read.attempts), ft.ATTEMPTS)
        dumped = list(Path(self.tmp.name).glob("frida_text_*.jsonl"))
        self.assertEqual(len(dumped), 1)  # Lỗi luôn lưu chuỗi thô để thu mẫu/chẩn đoán.

    def test_changed_result_on_second_hover_is_accepted(self):
        old = ft.parse_item(W1, opt_count=5, need_skill=True)
        fake = FakeReader([W1, W2])
        reader = tab_reader(fake)
        reader.ensure(1)
        read = quick_read(reader, previous_key=old.key)
        self.assertTrue(read.ok)
        self.assertEqual(read.item.skill, "[Hoa Sơn]Hữu Phong+1")
        self.assertEqual(len(read.attempts), 2)

    def test_missing_and_not_visible(self):
        with patch("app_logger.LOGS_DIR", Path(self.tmp.name)):
            reader = tab_reader(FakeReader([None]))
            reader.ensure(1)
            self.assertIn("không bắt được tooltip", quick_read(reader).problem)
            reader = tab_reader(FakeReader([W1]))
            reader.ensure(1)
            read = quick_read(reader, shows_tooltip=lambda: (False, None))
            self.assertIn("không hiện trong vùng quét", read.problem)

    def test_wrong_pid_or_lost_hook_never_reads(self):
        fake = FakeReader([W1], pid=47904)
        reader = tab_reader(fake, pid=31600)
        reader.ensure(1)
        with patch("app_logger.LOGS_DIR", Path(self.tmp.name)):
            read = quick_read(reader)
            self.assertIn("PID 47904", read.problem)
            self.assertEqual(fake.arms, 0)
            fake.pid, fake.attached = 31600, False
            self.assertIn("mất kết nối Frida", quick_read(reader).problem)

    def test_stop_returns_none(self):
        reader = tab_reader(FakeReader([None]))
        reader.ensure(1)
        self.assertIsNone(reader.read(1, Mock(), wait=lambda s: True, parse=lambda r: None,
                                      shows_tooltip=lambda: (True, None)))


def weapon_app(fake, cfg):
    app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
    app.root = Mock()
    app.root.after.side_effect = lambda delay, callback, *args: callback(*args)
    app._log = Mock()
    app._frida_weapon = tab_reader(fake)
    return app


GREEN = Image.new("RGB", (200, 120))
for row in range(6):
    ImageDraw.Draw(GREEN).rectangle((10, 10 + row * 18, 150, 20 + row * 18), fill=(0, 255, 0))


class WeaponTests(unittest.TestCase):
    def read(self, fake, previous=None, cfg=None):
        cfg = cfg or AppConfig(weapon_use_opts=False,
                               weapon_skill_filter=WeaponSkillFilter(True, "Hoa Sơn", "Hữu Phong", 3))
        app = weapon_app(fake, cfg)
        with patch.object(ft, "STABLE_S", 0.0), patch.object(ft, "POLL_S", 0.0), \
                patch.object(ft, "TIMEOUT_S", 0.05), patch("app_logger.LOGS_DIR", Path(tempfile.gettempdir())):
            reading = app._read_weapon_frida(cfg, 1, (0, 0, 200, 120), Mock(), lambda region: GREEN,
                                             threading.Event(), previous, 1.0)
        return reading, evaluate_weapon_reading(cfg, reading)

    def test_match_by_skill(self):
        reading, ev = self.read(FakeReader([W1]))
        self.assertEqual(len(reading.lines), 5)
        self.assertEqual((reading.skill.name, reading.skill.level), ("Hữu Phong", 3))
        self.assertTrue(ev.is_match)
        self.assertTrue(reading.text_key)

    def test_low_skill_keeps_rolling(self):
        reading, ev = self.read(FakeReader([W2]))
        self.assertFalse(ev.is_match)
        self.assertFalse(ev.issue)

    def test_required_opt(self):
        cfg = AppConfig(weapon_use_opts=True, rules=[StatRule(name="Lực Đạo", min_value=200, required=True)],
                        min_matched_rules=1, weapon_skill_filter=WeaponSkillFilter(False, "", "", 1))
        self.assertTrue(self.read(FakeReader([W1]), cfg=cfg)[1].is_match)
        self.assertFalse(self.read(FakeReader([W2]), cfg=cfg)[1].is_match)

    def test_old_result_stops_without_retry_click(self):
        first, _ = self.read(FakeReader([W1]))
        cfg = AppConfig(weapon_change_timeout=0.0, weapon_use_opts=False,
                        weapon_skill_filter=WeaponSkillFilter(True, "Hoa Sơn", "Hữu Phong", 3))
        reading, ev = self.read(FakeReader([W1, W1, W1]), previous=first, cfg=cfg)
        self.assertIn("kết quả cũ", reading.issue)
        self.assertFalse(hasattr(reading, "unchanged"))  # Không còn nhánh bấm lại khi chưa đổi.
        self.assertTrue(ev.issue)

    def test_frida_attach_failure_is_an_issue_not_ocr(self):
        cfg = AppConfig()
        app = weapon_app(FakeReader([W1]), cfg)
        app._frida_weapon = Mock()
        app._frida_weapon.ensure.side_effect = RuntimeError("unable to access process")
        reading = app._read_weapon_frida(cfg, 1, (0, 0, 200, 120), Mock(), lambda region: GREEN,
                                         threading.Event(), None, 1.0)
        self.assertIn("Đã dừng, không bấm tẩy", reading.issue)
        self.assertNotIn("OCR", reading.issue)

    def test_auto_loop_stops_on_frida_issue_without_clicking(self):
        cfg = AppConfig(click_point=(200, 200), weapon_use_opts=False,
                        weapon_skill_filter=WeaponSkillFilter(True, "Hoa Sơn", "Hữu Phong", 3))
        app = weapon_app(FakeReader([W1]), cfg)
        bad = SimpleNamespace(issue="[Frida] vẫn đọc ra kết quả cũ. Đã dừng, không bấm tẩy tiếp.",
                              lines=[], skill=None, raw=GREEN, detected=None, scale=1.0)
        app._scan_weapon = Mock(return_value=bad)
        app._check_weapon_view = Mock()
        app._evaluate_weapon = Mock(return_value=SimpleNamespace(issue=bad.issue, is_match=False, summary=""))
        app._post_weapon_run = Mock(side_effect=lambda stop, callback, *args: callback(*args))
        app._on_iteration_ui = Mock()
        app.stop_auto = Mock()
        app._weapon_click_point = Mock(return_value=(200, 200))
        app._click_count = 0
        with patch("app.click_at") as click, patch("app.weapon_background_click") as bg_click:
            AutoTayLuyenApp._auto_loop(app, cfg, (1, (0, 0, 800, 600), (0, 0, 200, 120), (50, 50)), threading.Event())
        click.assert_not_called()
        bg_click.assert_not_called()
        self.assertIn("kết quả cũ", app.stop_auto.call_args.args[0])


def tu_linh_tab(fake, **cfg):
    tab = TuLinhTab.__new__(TuLinhTab)
    tab.config = TuLinhConfig(**cfg)
    tab._stop_event = threading.Event()
    tab._log_from_thread = Mock()
    tab._frida = tab_reader(fake)
    tab._find_game_hwnd = Mock(return_value=1)
    tab._resolve_scan_region = Mock(return_value=(0, 0, 200, 120))
    tab._capture = Mock(return_value=GREEN)
    tab._tooltip_scale = Mock(return_value=1.0)
    tab._crop_green_opt_panel1 = Mock(return_value=(GREEN, True))
    tab._pt = lambda point: point
    tab._move = Mock()
    tab._rest_point = Mock(return_value=(700, 700))
    tab._active_item_name = Mock(return_value="Thanh Long")
    return tab


class WeaponHoverTests(unittest.TestCase):
    def test_virtual_mode_hovers_with_hook_not_real_cursor(self):
        cfg = AppConfig(weapon_hover_mode="virtual")
        app = weapon_app(FakeReader([W1]), cfg)
        app._virtual_hover = Mock()
        app._virtual_hover.hover.return_value = "rê ảo"
        app._check_weapon_view = Mock()
        app._post_weapon_run = Mock()
        app.ocr = Mock()
        app.ocr.capture_region.return_value = GREEN

        def read(cfg, hwnd, region, hover, capture, stop, previous, scale, **_kwargs):
            hover()
            return "đọc"

        app._read_weapon_frida = Mock(side_effect=read)
        with patch("app.tooltip_scale", return_value=1.0), patch("app.move_to") as move:
            result = app._scan_weapon(cfg, (1, (0, 0, 800, 600), (0, 0, 200, 120), (50, 50)), threading.Event())
        self.assertEqual(result, "đọc")
        self.assertEqual(app._virtual_hover.hover.call_count, 2)  # Nhích rồi về tâm, đều qua hook.
        move.assert_not_called()


class TuLinhTests(unittest.TestCase):
    def scan(self, tab, previous_key=None):
        prof = tab.config.current_profile()
        prof.slot_point = (100, 100)
        with patch.object(ft, "STABLE_S", 0.0), patch.object(ft, "POLL_S", 0.0), \
                patch.object(ft, "NEUTRAL_WAIT_S", 0.0), patch.object(ft, "TIMEOUT_S", 0.05), \
                patch.object(ft, "CLOSE_TIMEOUT_S", 0.05), patch("cursor_guard.get_physical_cursor_pos", return_value=(100, 100)), \
                patch("tu_linh_tab.FRIDA_CHANGE_TIMEOUT_S", 0.0), patch("tu_linh_tab.time.sleep"), \
                patch("app_logger.LOGS_DIR", Path(tempfile.gettempdir())):
            return tab._scan_item_tooltip(prof, do_hover=True, previous_key=previous_key)

    def test_reads_green_lines_and_evaluates(self):
        tab = tu_linh_tab(FakeReader([T1]))
        lines, _img, _t = self.scan(tab)
        self.assertEqual(lines, ["Sinh Lực + 300", "Nội Lực + 200", "Bạo Kích + 50"])
        self.assertTrue(tab._last_frida_key)

    def test_new_result_after_click_and_old_result_stops(self):
        tab = tu_linh_tab(FakeReader([T1, T2]))
        self.scan(tab)
        lines, _img, _t = self.scan(tab, previous_key=tab._last_frida_key)
        self.assertEqual(lines[0], "Sinh Lực + 310")
        tab = tu_linh_tab(FakeReader([T1, T1, T1, T1]))
        self.scan(tab)
        with self.assertRaisesRegex(ValueError, "kết quả cũ"):
            self.scan(tab, previous_key=tab._last_frida_key)

    def test_hovers_even_if_old_config_disabled_it_but_needs_slot(self):
        tab = tu_linh_tab(FakeReader([T1]), hover_after_click=False)
        self.assertEqual(self.scan(tab)[0][0], "Sinh Lực + 300")
        tab = tu_linh_tab(FakeReader([T1]))
        with patch.object(ft, "STABLE_S", 0.0), self.assertRaisesRegex(ValueError, "Chưa chọn ô món"):
            tab._scan_item_tooltip(tab.config.current_profile(), do_hover=True)

    def test_real_sample_set_bonus_is_not_taken_as_item_opts(self):
        # Chuỗi thật 22/12 10:42: bảng thuộc tính bộ dựng SAU mô tả món, cũng tô xanh.
        records = [{"out": T2}, {"out": SET_REAL}]
        item = ft.parse_latest(records)
        self.assertEqual(item.opts, ("Sinh Lực + 310", "Nội Lực + 190", "Chống Đỡ + 40"))
        self.assertIsNone(ft.parse_latest([{"out": SET_REAL}]))

    def test_missing_tooltip_stops(self):
        tab = tu_linh_tab(FakeReader([None]))
        with self.assertRaisesRegex(ValueError, "Đã dừng an toàn"):
            self.scan(tab)


class ConfigTests(unittest.TestCase):
    def test_old_configs_with_ocr_choices_still_load_and_keep_filters(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"weapon_frida": False, "weapon_reader_version": 1, "max_clicks": 7,
                                        "upscale_factor": 3.0}), encoding="utf-8")
            cfg = AppConfig.load(path)
            self.assertEqual((cfg.max_clicks, cfg.upscale_factor), (7, 3.0))
            self.assertFalse(hasattr(cfg, "weapon_frida"))  # Không còn công tắc OCR.
            tpath = Path(tmp) / "tu_linh_config.json"
            tpath.write_text(json.dumps({"frida_mode": False, "reader_version": 1, "hover_after_click": False,
                                         "max_clicks": 5}), encoding="utf-8")
            tcfg = TuLinhConfig.load(tpath)
            self.assertEqual(tcfg.max_clicks, 5)
            self.assertFalse(hasattr(tcfg, "frida_mode"))


class TrialGuardTests(unittest.TestCase):
    def test_trial_never_clicks_refine_or_opens_forge(self):
        app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
        app._log = Mock()
        app._running = app._weapon_testing = False
        app.config = AppConfig(click_point=(1, 1))
        tab = TuLinhTab.__new__(TuLinhTab)
        tab._log = Mock()
        tab.config = TuLinhConfig(click_point=(1, 1))
        with patch("app.SCAN_ONLY_FORCED", True), patch("tu_linh_tab.SCAN_ONLY_FORCED", True), \
                patch("app.click_at") as click, patch("app.weapon_background_click") as bg:
            app._test_click()
            app.start_auto()
            tab._test_click()
            tab._test_open_forge()
            tab.start_auto()
        click.assert_not_called()
        bg.assert_not_called()
        self.assertIn("chỉ đọc", app._log.call_args_list[0].args[0])
        self.assertEqual(tab._log.call_count, 3)


if __name__ == "__main__":
    unittest.main()
