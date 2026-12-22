"""Mô phỏng game không hỗ trợ DPI nằm trên màn có Scale khác màn chính (100%, 125%, 150%, 200%)."""

import sys
import threading
import unittest
from threading import Event
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from app import AutoTayLuyenApp
from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab
from bag_tooltip import tooltip_regions
from config import AppConfig
from dpi_scale import (
    GameDpi, compute_tooltip_scale, describe_game_dpi, describe_tooltip_image, measure_game_dpi,
    scale_image, scale_length, scale_rect,
)
from tu_linh_tab import TuLinhConfig, TuLinhItemProfile, TuLinhTab
from weapon_scan import WeaponReading, crop_rect, filter_green_text, weapon_search_region
from wgc_capture import WgcCaptureError, WindowGeometry, WindowGeometryChanged, WgcWindowCapture

PRIMARY = 144  # Màn chính 150% như máy chủ báo lỗi.


def bag_tooltip(scale=1.0):
    """Tooltip Túi B như khi game ở màn chính, rồi Windows co/giãn theo Scale của màn đang chứa game."""
    image = Image.new("RGB", (360, 460))
    draw = ImageDraw.Draw(image)
    for i in range(4):
        draw.rectangle((119, 30 + i * 22, 234, 40 + i * 22), fill="lime")
    draw.rectangle((119, 118, 267, 128), fill="white")
    if scale == 1.0:
        return image
    return image.resize((round(360 * scale), round(460 * scale)), Image.Resampling.BILINEAR)


def weapon_tooltip(scale=1.0):
    image = Image.new("RGB", (240, 200), "#101010")
    draw = ImageDraw.Draw(image)
    for i in range(6):
        draw.rectangle((20, 20 + i * 24, 200, 33 + i * 24), fill="#20e030")
    if scale == 1.0:
        return image
    return image.resize((round(240 * scale), round(200 * scale)), Image.Resampling.BILINEAR)


class ScaleFactorTests(unittest.TestCase):
    def test_factor_brings_every_monitor_back_to_primary_size(self):
        cases = {96: 1.5, 120: 1.2, 144: 1.0, 192: 0.75}
        for monitor, expected in cases.items():
            with self.subTest(monitor=monitor):
                self.assertAlmostEqual(compute_tooltip_scale(PRIMARY, monitor, 0), expected)

    def test_owner_setup_main_100_second_150(self):
        # Màn chính 1920x1080 100%, màn 2 2560x1440 150%: game bị Windows phóng 1,5 lần trên màn 2.
        self.assertAlmostEqual(compute_tooltip_scale(96, 144, 0), 2 / 3)
        self.assertEqual(compute_tooltip_scale(96, 96, 0), 1.0)
        dpi = GameDpi((1920, 0, 2560, 1440), 144, 96, 96, 0)
        text = dpi.describe((2200, 200, 1581, 900))
        self.assertIn("2560x1440@(1920,0) DPI=144 (150%)", text)
        self.assertIn("≈ 1054x600 theo game", text)
        self.assertIn("×0.67", text)
        stretched = bag_tooltip(1.5)
        self.assertEqual(scale_image(stretched, 2 / 3).size, (360, 460))

    def test_primary_monitor_and_dpi_aware_games_are_untouched(self):
        self.assertEqual(compute_tooltip_scale(96, 96, 0), 1.0)
        self.assertEqual(compute_tooltip_scale(144, 144, 0), 1.0)
        self.assertEqual(compute_tooltip_scale(144, 96, 2), 1.0)
        self.assertEqual(compute_tooltip_scale(0, 96, 0), 1.0)
        self.assertEqual(compute_tooltip_scale(480, 96, 0), 3.0)

    def test_scale_one_returns_same_image(self):
        image = Image.new("RGB", (10, 10))
        self.assertIs(scale_image(image, 1.0), image)
        self.assertEqual(scale_rect((3, 4, 5, 6), 1.0), (3, 4, 5, 6))

    def test_rect_and_image_scale_together(self):
        image = Image.new("RGB", (1054, 600))
        scaled = scale_image(image, 1.5)
        self.assertEqual(scaled.size, (1581, 900))
        rect = (101, 57, 241, 201)
        x, y, w, h = scale_rect(rect, 1.5)
        self.assertLessEqual(x + w, scaled.width)
        self.assertEqual(scale_rect(scale_rect(rect, 1.5), 1 / 1.5), rect)
        self.assertEqual(scale_length(360, 1.5), 240)
        self.assertEqual(scale_length(360, 1.0), 360)

    def test_describe_lines_for_the_owner_report(self):
        dpi = GameDpi((-1920, 0, 1920, 1080), 96, 144, 96, 0)
        text = dpi.describe((-1094, 210, 1054, 600))
        self.assertIn("1920x1080@(-1920,0) DPI=96 (100%)", text)
        self.assertIn("màn chính DPI=144 (150%)", text)
        self.assertIn("không hỗ trợ DPI", text)
        self.assertIn("client=1054x600@(-1094,210) px ≈ 1054x600 theo game", text)
        self.assertIn("×1.50", text)
        main = GameDpi((0, 0, 1920, 1200), 144, 144, 96, 0).describe((170, 131, 1581, 900))
        self.assertIn("≈ 1054x600 theo game", main)
        self.assertIn("×1.00", main)
        self.assertEqual(describe_tooltip_image((240, 307), 1.5),
                         "ảnh tooltip 240x307 px → chuẩn hóa 360x460 px (×1.50)")
        self.assertIn("giữ nguyên", describe_tooltip_image((360, 460), 1.0))

    def test_unknown_window_keeps_factor_one(self):
        self.assertIsNone(measure_game_dpi(0))
        self.assertIsNone(measure_game_dpi(Mock()))
        self.assertIn("×1.00", describe_game_dpi(None))

    @unittest.skipUnless(sys.platform == "win32", "Win32")
    def test_measures_a_real_window(self):
        import win32gui
        from win_input import enable_thread_dpi_awareness
        enable_thread_dpi_awareness()
        dpi = measure_game_dpi(win32gui.GetDesktopWindow())
        self.assertIsNotNone(dpi)
        self.assertGreaterEqual(dpi.monitor_dpi, 96)
        self.assertGreaterEqual(dpi.primary_dpi, 96)


class BagScaleTests(unittest.TestCase):
    def make_tab(self, scale):
        tab = BagFilterTab.__new__(BagFilterTab)
        tab.config = BagFilterConfig(tooltip_mode="left", tooltip_width=360, tooltip_height=460)
        tab.root = Mock()
        tab._log = Mock()
        tab._game_geometry = Mock(return_value=(77, (-1094, 210, 1054, 600)))
        tab._grab_region = Mock(side_effect=lambda reg: bag_tooltip(1 / scale).resize(reg[2:]))
        tab._log_from_thread = Mock()
        patcher = patch("bag_filter_tab.tooltip_scale", return_value=scale)
        patcher.start()
        self.addCleanup(patcher.stop)
        return tab

    def test_tooltip_region_follows_the_monitor_scale(self):
        for scale, size in ((1.0, (360, 460)), (1.5, (240, 307)), (1.2, (300, 383)), (2 / 3, (540, 690))):
            with self.subTest(scale=scale):
                tab = self.make_tab(scale)
                tab._game_geometry.return_value = (77, (-1594, 100, 1581, 900))
                x, y, w, h = tab._compute_tooltip_region(-300, 300)
                self.assertEqual((w, h), size)
                self.assertEqual(x, -300 - w - scale_length(14, scale))
                self.assertEqual(y, 300 - scale_length(10, scale))

    def test_tooltip_image_is_normalized_before_reading(self):
        tab = self.make_tab(1.5)
        region = tab._compute_tooltip_region(-300, 400)
        image = tab._grab_tooltip(region)
        self.assertEqual(image.size, (360, 460))
        skill, stats = tooltip_regions(image, "left")
        expected_skill, expected_stats = tooltip_regions(bag_tooltip(), "left")
        self.assertLessEqual(abs(stats.height - expected_stats.height), 2)
        self.assertLessEqual(abs(skill.height - expected_skill.height), 2)
        logs = [entry.args[0] for entry in tab._log_from_thread.call_args_list]
        self.assertTrue(any("[Túi B] [DPI]" in line for line in logs))
        self.assertTrue(any("→ chuẩn hóa 360x460 px (×1.50)" in line for line in logs))

    def test_small_monitor_tooltip_loses_layout_without_normalizing(self):
        # Ở 100% khoảng cách dòng dưới ngưỡng 12 px của bộ tách dòng; sau chuẩn hóa thì đọc lại được.
        small = bag_tooltip(1 / 2.0)
        self.assertIsNone(tooltip_regions(small, "left"))
        self.assertIsNotNone(tooltip_regions(scale_image(small, 2.0), "left"))

    def test_primary_monitor_unchanged(self):
        tab = self.make_tab(1.0)
        region = tab._compute_tooltip_region(500, 400)
        self.assertEqual(region[2:], (360, 460))
        raw = tab._grab_region(region)
        tab._grab_region = Mock(return_value=raw)
        self.assertIs(tab._grab_tooltip(region), raw)


class TuLinhScaleTests(unittest.TestCase):
    def test_tooltip_image_is_normalized_and_logged(self):
        tab = object.__new__(TuLinhTab)
        tab.config = TuLinhConfig(frida_mode=False, no_mouse_mode=False, hover_after_click=False, green_only_ocr=False)
        tab.root = Mock()
        tab._log = Mock()
        tab._stop_event = threading.Event()
        tab._find_game_hwnd = Mock(return_value=77)
        tab._resolve_scan_region = Mock(return_value=(-900, 300, 160, 200))
        tab._capture = Mock(return_value=Image.new("RGB", (160, 200), "#30d040"))
        tab.ocr = Mock()
        tab.ocr.recognize_image.return_value = (["Ngoại Công +20"], None, 0)
        with patch("tu_linh_tab.tooltip_scale", return_value=1.5), \
                patch("tu_linh_tab.get_physical_client_rect", return_value=(-1094, 210, 1054, 600)):
            lines, image, _ = tab._scan_item_tooltip(TuLinhItemProfile(slot_point=(-950, 400)))
            tab._scan_item_tooltip(TuLinhItemProfile(slot_point=(-950, 400)))
        self.assertEqual(lines, ["Ngoại Công +20"])
        self.assertEqual(image.size, (240, 300))
        self.assertEqual(tab.ocr.recognize_image.call_args.args[0].size, (240, 300))
        logs = [entry.args[-1] for entry in tab.root.after.call_args_list if isinstance(entry.args[-1], str)]
        self.assertEqual(len([line for line in logs if "[DPI]" in line]), 1)  # Chỉ ghi lại khi DPI/vùng đổi.


class WeaponScaleTests(unittest.TestCase):
    def setUp(self):
        self.app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
        self.app.root = Mock()
        self.app.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        self.app._log = Mock()
        self.app._check_weapon_view = Mock()
        self.app.ocr = Mock()
        # Game 1054x600 trên màn phụ 100%: client và vùng quét bằng 2/3 so với khi ở màn chính 150%.
        self.target = (123, (-1094, 210, 1054, 600), (-900, 300, 160, 134), (-950, 400))

    def test_capture_and_selection_are_scaled_together(self):
        cfg = AppConfig(weapon_frida=False, weapon_capture_mode="wgc", weapon_hover_mode="background")
        seen = {}
        wgc = Mock()
        wgc.grab.side_effect = lambda bounds, stop: weapon_tooltip(1 / 1.5).resize(bounds[2:])

        def read(hover, capture, *_args, **kwargs):
            seen["image"] = capture()
            seen["selection"] = kwargs["selection"]
            return WeaponReading(seen["image"], seen["image"], [], None, detected=(30, 45, 240, 201))

        with patch("app.read_weapon_tooltip", side_effect=read), patch("app.tooltip_scale", return_value=1.5):
            reading = AutoTayLuyenApp._scan_weapon(self.app, cfg, self.target, Event(), wgc=wgc)
        self.assertEqual(seen["image"].size, (240, 201))
        self.assertEqual(reading.scale, 1.5)
        self.assertEqual(seen["selection"][2:], (240, 201))
        logged = [entry.args[0] for entry in self.app._log.call_args_list]
        self.assertTrue(any(line.endswith("160, 134) · đã xác nhận đủ 5 OPT và kỹ năng.") for line in logged), logged)

    def test_confirm_crops_detected_box_on_the_normalized_frame(self):
        nearby = weapon_search_region(self.target[2], self.target[1])
        frame = Image.new("RGB", nearby[2:], "#101010")
        frame.paste(weapon_tooltip(1 / 1.5), (20, 30))  # Tooltip thật nằm lệch vùng chọn, ảnh theo pixel màn 100%.
        scene = scale_image(frame, 1.5)
        detected = (30, 45, 240, 200)
        image = crop_rect(scene, detected)
        reading = WeaponReading(image, image, [], None, detected=detected, scale=1.5)
        cfg = AppConfig(weapon_frida=False, weapon_capture_mode="wgc", weapon_hover_mode="background")
        wgc = Mock()
        wgc.grab.side_effect = lambda bounds, stop: frame
        AutoTayLuyenApp._confirm_weapon_wgc(self.app, cfg, self.target, reading, wgc, Event())
        self.assertEqual(wgc.grab.call_args.args[0], nearby)
        _, bands, clipped = filter_green_text(scale_image(weapon_tooltip(1 / 1.5), 1.5))
        self.assertEqual((bands, clipped), (6, False))

    def test_primary_monitor_keeps_reading_untouched(self):
        cfg = AppConfig(weapon_frida=False, weapon_capture_mode="wgc", weapon_hover_mode="background")
        image = weapon_tooltip()
        reading = WeaponReading(image, image, [], None)
        wgc = Mock()
        wgc.grab.side_effect = lambda bounds, stop: Image.new("RGB", bounds[2:])
        with patch("app.read_weapon_tooltip", return_value=reading), patch("app.tooltip_scale", return_value=1.0):
            self.assertIs(AutoTayLuyenApp._scan_weapon(self.app, cfg, self.target, Event(), wgc=wgc), reading)

    def test_moved_window_is_reported_as_geometry_change(self):
        with patch("app.is_tngh_game_window", return_value=True), \
                patch("app.get_client_screen_rect", return_value=(170, 131, 1581, 900)):
            with self.assertRaises(WindowGeometryChanged):
                AutoTayLuyenApp._check_weapon_view(123, self.target[1], self.target[2], require_foreground=False)
        with patch("app.is_tngh_game_window", return_value=False):
            with self.assertRaises(ValueError) as caught:
                AutoTayLuyenApp._check_weapon_view(123, self.target[1], self.target[2], require_foreground=False)
            self.assertNotIsInstance(caught.exception, WindowGeometryChanged)

    def test_auto_loop_hands_monitor_change_to_the_worker(self):
        self.app._scan_weapon = Mock(side_effect=WindowGeometryChanged("đổi màn hình"))
        self.app._weapon_click_point = Mock(return_value=(-700, 500))
        self.app._post_weapon_run = Mock()
        with self.assertRaises(WindowGeometryChanged):
            AutoTayLuyenApp._auto_loop(self.app, AppConfig(weapon_frida=False), self.target, Event())
        self.app._post_weapon_run.assert_not_called()

    def test_waits_until_window_stops_moving(self):
        rects = iter([(0, 0, 1581, 900), (-900, 0, 1054, 600)] + [(-1094, 210, 1054, 600)] * 50)
        stop = Mock()
        stop.is_set.return_value = False
        clock = iter(i * 0.1 for i in range(1000))
        with patch("app.is_tngh_game_window", return_value=True), \
                patch("app.get_client_screen_rect", side_effect=lambda hwnd: next(rects)), \
                patch("app.time.monotonic", side_effect=lambda: next(clock)):
            self.assertTrue(AutoTayLuyenApp._wait_weapon_window_settled(123, stop))


class WgcGeometryTests(unittest.TestCase):
    def test_verify_separates_moved_window_from_closed_window(self):
        old = WindowGeometry((1, 2), (170, 131, 1581, 900), (158, 84, 1605, 959), (158, 84, 1605, 959))
        new = WindowGeometry((1, 2), (-1094, 210, 1054, 600), (-1102, 179, 1070, 639), (-1102, 179, 1070, 639))
        closed = Event()
        capture = WgcWindowCapture(5, old, closed, None, None, None, None)
        with patch("wgc_capture._geometry", return_value=new):
            with self.assertRaises(WindowGeometryChanged):
                capture.verify()
            closed.set()
            with self.assertRaises(WgcCaptureError) as caught:
                capture.verify()
            self.assertNotIsInstance(caught.exception, WindowGeometryChanged)


if __name__ == "__main__":
    unittest.main()
