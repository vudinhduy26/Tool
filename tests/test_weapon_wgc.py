import json
import ctypes
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from app import AutoTayLuyenApp
from config import AppConfig
from weapon_scan import WeaponReading, weapon_search_region
from wgc_capture import MAX_FRAME_AGE_NS, WgcCaptureError, WindowGeometry, _crop_box, _matches_client, _usable_frame
from win_input import BackgroundHoverError, ForegroundHoverWatch, _hover_client_point, send_weapon_hover


class WeaponCaptureConfigTests(unittest.TestCase):
    def test_existing_config_and_mode_switch(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            existing = {"scan_region": [20, 30, 50, 60], "weapon_hover_mode": "quick_restore",
                        "click_mode": "sendinput_restore", "custom": "keep"}
            path.write_text(json.dumps(existing), encoding="utf-8")
            cfg = AppConfig.load(path)
            self.assertEqual(cfg.weapon_capture_mode, "screen")
            stale_cfg = AppConfig.load(path)
            cfg.save_weapon_capture_mode("wgc", path)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {**existing, "weapon_capture_mode": "wgc"})
            stale_cfg.save(path)
            self.assertEqual(AppConfig.load(path).weapon_capture_mode, "wgc")
            cfg.save_weapon_capture_mode("screen", path)
            self.assertEqual(AppConfig.load(path).weapon_capture_mode, "screen")


class CaptureGeometryTests(unittest.TestCase):
    def test_live_legacy_client_extent_can_round_by_one_pixel(self):
        physical = (168, 131, 1583, 900)
        legacy = (168, 131, 1582, 900)
        with patch("wgc_capture.get_client_screen_rect", return_value=legacy) as measure:
            self.assertTrue(_matches_client(123, legacy, physical))
            self.assertFalse(_matches_client(123, (167, 131, 1582, 900), physical))
            self.assertFalse(_matches_client(123, (168, 131, 1581, 900), physical))
            measure.return_value = physical
            self.assertFalse(_matches_client(123, legacy, physical))

    def test_physical_offsets_on_left_monitor_and_invisible_resize_border(self):
        geometry = WindowGeometry((1, 2), (-1760, 144, 1200, 900), (-1764, 105, 1208, 943),
                                  (-1772, 105, 1224, 951))
        region = (-1480, 470, 220, 150)
        self.assertEqual(_crop_box(geometry, (1208, 943), region), (284, 365, 504, 515))
        self.assertEqual(_crop_box(geometry, (1224, 951), region), (292, 365, 512, 515))
        with self.assertRaises(WgcCaptureError):
            _crop_box(geometry, (1208, 940), region)
        with self.assertRaises(WgcCaptureError):
            _crop_box(geometry, (1208, 943), (-1761, 144, 1, 1))

    def test_frame_must_follow_request_and_be_recent(self):
        now = 3 * MAX_FRAME_AGE_NS
        self.assertTrue(_usable_frame(now - 1, now - 2, now))
        self.assertFalse(_usable_frame(now - 2, now - 2, now))
        self.assertFalse(_usable_frame(now - 2 * MAX_FRAME_AGE_NS, 0, now))
        self.assertFalse(_usable_frame(now + 1, 0, now))


class BackgroundHoverTests(unittest.TestCase):
    def test_dpi_translation_uses_receiver_origin_on_negative_monitor(self):
        user32 = Mock()

        def physical_to_logical(_hwnd, point):
            point._obj.x = round(point._obj.x / 1.5)
            point._obj.y = round(point._obj.y / 1.5)
            return True

        user32.PhysicalToLogicalPointForPerMonitorDPI.side_effect = physical_to_logical
        with patch("win_input.win32gui.GetClientRect", return_value=(0, 0, 600, 400)), \
                patch("win_input.screen_to_client", return_value=(60, 30)), \
                patch("win_input.win32gui.ClientToScreen", return_value=(-1500, 150)):
            self.assertEqual(_hover_client_point(user32, 123, (-1440, 180)), (40, 20))
        with patch("win_input.win32gui.GetClientRect", return_value=(0, 0, 60, 60)), \
                patch("win_input.screen_to_client", return_value=(60, 30)):
            with self.assertRaisesRegex(BackgroundHoverError, "ngoài client"):
                _hover_client_point(user32, 123, (-1440, 180))

    def test_win32_access_denied_from_post_and_send(self):
        user32 = Mock()

        def denied(*_args):
            ctypes.set_last_error(5)
            return 0

        user32.PostMessageW.side_effect = user32.SendMessageTimeoutW.side_effect = denied
        with patch("win_input.ctypes.WinDLL", return_value=user32), \
                patch("win_input.is_valid_window", return_value=True), \
                patch("win_input.win32gui.IsIconic", return_value=False), \
                patch("win_input._hover_client_point", return_value=(12, 34)):
            for queued in (True, False):
                with self.subTest(queued=queued), self.assertRaisesRegex(BackgroundHoverError, "Win32 5"):
                    send_weapon_hover(123, -400, 90, queued=queued)


class ForegroundHoverWatchTests(unittest.TestCase):
    def test_waits_through_null_and_tool_focus_until_game_is_stable(self):
        watch = ForegroundHoverWatch(123, (200, 200), Mock(is_set=Mock(return_value=False)))
        with patch("win_input.win32gui.GetCursorPos", return_value=(0, 0)), \
                patch("win_input.win32gui.GetForegroundWindow",
                      side_effect=[456, 0, 123, 456, 123, 0, 123, 123, 123]), \
                patch("win_input.time.monotonic", side_effect=[0, 0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.7, 0.8]), \
                patch("win_input.win32gui.SetForegroundWindow") as activate:
            watch.request((456,))
            self.assertTrue(watch.wait_until_ready())
        self.assertTrue(watch.saw_null_foreground)
        activate.assert_called_once_with(123)

    def test_startup_timeout_when_focus_stays_null(self):
        watch = ForegroundHoverWatch(123, (200, 200), Mock(is_set=Mock(return_value=False)))
        with patch("win_input.win32gui.GetCursorPos", return_value=(0, 0)), \
                patch("win_input.win32gui.GetForegroundWindow", return_value=0), \
                patch("win_input.time.monotonic", side_effect=[0, 0, 2.5]), \
                patch("win_input.win32gui.SetForegroundWindow") as activate:
            watch.request((456,))
            with self.assertRaisesRegex(BackgroundHoverError, "Quá 2.5 giây.*HWND cuối=0"):
                watch.wait_until_ready()
        activate.assert_not_called()

    def test_does_not_activate_from_another_app(self):
        watch = ForegroundHoverWatch(123, (200, 200), Event())
        with patch("win_input.win32gui.GetCursorPos", return_value=(0, 0)), \
                patch("win_input.win32gui.GetForegroundWindow", return_value=789), \
                patch("win_input.win32gui.SetForegroundWindow") as activate:
            with self.assertRaisesRegex(BackgroundHoverError, "789"):
                watch.request((456,))
            self.assertEqual(watch.restore(), "")
        activate.assert_not_called()

    def test_other_app_during_settle_aborts_without_reactivation(self):
        watch = ForegroundHoverWatch(123, (200, 200), Event())
        with patch("win_input.win32gui.GetCursorPos", return_value=(0, 0)), \
                patch("win_input.win32gui.GetForegroundWindow", side_effect=[456, 789, 123]), \
                patch("win_input.win32gui.SetForegroundWindow") as activate:
            watch.request((456,))
            with self.assertRaisesRegex(BackgroundHoverError, "789"):
                watch.wait_until_ready()
            self.assertEqual(watch.restore(), "")
        activate.assert_called_once_with(123)

    def test_cancel_blocks_send_guard_before_any_message(self):
        stop = Event()
        stop.set()
        watch = ForegroundHoverWatch(123, (200, 200), stop)
        with patch("win_input.win32gui.GetForegroundWindow", return_value=123):
            self.assertFalse(watch.wait_until_ready())
            self.assertTrue(watch.is_set())
            with self.assertRaisesRegex(BackgroundHoverError, "Đã dừng"):
                watch.check()

    def test_lost_foreground_stays_latched_and_does_not_restore(self):
        watch = ForegroundHoverWatch(123, (200, 200), Event())
        with patch("win_input.win32gui.GetCursorPos", return_value=(0, 0)), \
                patch("win_input.win32gui.GetForegroundWindow", side_effect=[456, 123, 789, 123]), \
                patch("win_input.win32gui.SetForegroundWindow") as activate:
            watch.request((456,))
            self.assertTrue(watch.wait_until_ready(stable_for=0))
            with self.assertRaisesRegex(BackgroundHoverError, "789"):
                watch.wait(0.07)
            with self.assertRaisesRegex(BackgroundHoverError, "mất tiền cảnh"):
                watch.check()
            self.assertEqual(watch.restore(), "")
        activate.assert_called_once_with(123)

    def test_cursor_near_icon_prevents_activation_and_interrupts_hold(self):
        watch = ForegroundHoverWatch(123, (200, 200), Event())
        with patch("win_input.win32gui.GetCursorPos", side_effect=[(224, 190), (0, 0), (200, 200)]), \
                patch("win_input.win32gui.GetForegroundWindow", return_value=123), \
                patch("win_input.win32gui.SetForegroundWindow") as activate:
            with self.assertRaisesRegex(BackgroundHoverError, "Con trỏ thật"):
                watch.request((456,))
            watch.request((456,))
            with self.assertRaisesRegex(BackgroundHoverError, "Con trỏ thật"):
                watch.wait(1.35)
        activate.assert_not_called()

    def test_restores_previous_window_while_game_still_has_foreground(self):
        watch = ForegroundHoverWatch(123, (200, 200), Event())
        with patch("win_input.win32gui.GetCursorPos", return_value=(0, 0)), \
                patch("win_input.win32gui.GetForegroundWindow", side_effect=[456, 123, 123, 456]), \
                patch("win_input.win32gui.IsWindowVisible", return_value=True), \
                patch("win_input.win32gui.IsIconic", return_value=False), \
                patch("win_input.is_valid_window", return_value=True), \
                patch("win_input.win32gui.SetForegroundWindow") as activate:
            watch.request((456,))
            self.assertTrue(watch.wait_until_ready(stable_for=0))
            self.assertIn("456", watch.restore())
        self.assertEqual([call.args for call in activate.call_args_list], [(123,), (456,)])


class WeaponClickGateTests(unittest.TestCase):
    def setUp(self):
        self.app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
        self.app._click_count = 0
        self.app._post_weapon_run = Mock()
        self.app._check_weapon_view = Mock()
        self.app._evaluate_weapon = Mock(return_value=SimpleNamespace(issue="", is_match=False))
        self.app.root = Mock()
        self.target = (123, (-500, 0, 600, 400), (-490, 10, 120, 120), (-480, 20))
        self.cfg = AppConfig(weapon_frida=False, weapon_capture_mode="wgc", click_point=(-100, 200), max_clicks=1)
        image = Image.new("RGB", (120, 120), "#142a48")
        draw = ImageDraw.Draw(image)
        for y in range(12, 102, 15):
            draw.rectangle((20, y, 80, y + 5), fill="#22e022")
        self.reading = WeaponReading(image, image, [], None)
        self.app._scan_weapon = Mock(return_value=self.reading)
        self.wgc = Mock()
        self.wgc.grab.return_value = image
        self.stop = Event()
        _, client, region, _ = self.target
        nearby = weapon_search_region(region, client)
        self.baseline = Image.new("RGB", nearby[2:], "#142a48")
        self.selection_offset = (region[0] - nearby[0], region[1] - nearby[1])

    def test_scan_compares_baseline_to_two_fresh_wgc_frames(self):
        stop = Mock()
        stop.wait.return_value = False
        stop.is_set.return_value = False
        self.app.ocr = Mock()
        lines = ["Lực Đạo +1", "Căn Cốt +2", "Thể Phách +3", "Ngoại Công +4", "Sinh Lực +5",
                 "[Hoa Sơn] Hữu Phong +3"]
        self.app.ocr.recognize_image.return_value = (lines, self.reading.raw, 0.1)
        self.wgc.grab.side_effect = [self.baseline, self.reading.raw, self.reading.raw]
        with patch("app.send_weapon_hover", return_value=(123, (20, 20))) as hover, patch("app.move_to") as cursor:
            reading = AutoTayLuyenApp._scan_weapon(self.app, self.cfg, self.target, stop, wgc=self.wgc)
        self.assertEqual(reading.issue, "")
        self.assertEqual(reading.lines, lines[:5])
        self.assertEqual(reading.skill.level, 3)
        self.assertEqual(self.wgc.grab.call_count, 3)
        self.assertEqual(hover.call_count, 2)
        self.app.ocr.capture_region.assert_not_called()
        cursor.assert_not_called()
        self.baseline.paste(self.reading.raw, self.selection_offset)
        self.wgc.grab.side_effect = [self.baseline, self.reading.raw, self.reading.raw]
        with patch("app.send_weapon_hover", return_value=(123, (20, 20))):
            reading = AutoTayLuyenApp._scan_weapon(self.app, self.cfg, self.target, stop, wgc=self.wgc)
        self.assertIn("chưa xác nhận tooltip xuất hiện sau khi rê", reading.issue)

    def test_access_denied_stops_without_retry_or_cursor_fallback(self):
        self.wgc.grab.return_value = self.baseline
        with patch("app.send_weapon_hover", side_effect=BackgroundHoverError("Win32 5")) as hover, \
                patch("app.move_to") as cursor:
            with self.assertRaisesRegex(BackgroundHoverError, "Win32 5"):
                AutoTayLuyenApp._scan_weapon(self.app, self.cfg, self.target, self.stop, wgc=self.wgc)
        hover.assert_called_once()
        cursor.assert_not_called()
        self.assertEqual(self.wgc.grab.call_count, 1)

    def test_test_ocr_hover_compares_coordinate_modes_and_finds_shifted_tooltip(self):
        self.target = (123, (-500, 0, 600, 400), (-490, 10, 120, 120), (-400, 90))
        client = self.target[1]
        self.wgc.geometry.client = client
        baseline = Image.new("RGB", client[2:], "#142a48")
        scene = baseline.copy()
        scene.paste(self.reading.raw, (320, 160))
        self.wgc.grab.side_effect = [baseline] * 7 + [scene, scene]
        stop = Mock()
        stop.wait.return_value = stop.is_set.return_value = False
        self.app._log = Mock()
        self.app.ocr = Mock()
        lines = ["Lực Đạo +1", "Căn Cốt +2", "Thể Phách +3", "Ngoại Công +4", "Sinh Lực +5",
                 "[Hoa Sơn] Hữu Phong +3"]
        self.app.ocr.recognize_image.return_value = (lines, self.reading.raw, 0.1)
        with patch("app.weapon_hover_geometry", return_value=((67, 60), (100, 90), (100, 91), 96, 123)), \
                patch("app.send_weapon_hover", return_value=(123, (20, 20))) as hover, \
                patch("app.move_to") as cursor, patch("app.bring_window_to_front") as focus:
            reading = self.app._test_background_weapon_hover(self.cfg, self.target, stop, self.wgc)
        self.assertEqual(reading.issue, "")
        self.assertEqual(reading.lines, lines[:5])
        self.assertGreater(reading.detected[0], reading.selection[0] + reading.selection[2])
        self.assertEqual(hover.call_count, 18)
        for first, last in zip(hover.call_args_list[::6], hover.call_args_list[5::6]):
            self.assertEqual(first.args, (123, -454, 90))
            self.assertEqual(last.args, (123, -400, 90))
        self.assertEqual([call.kwargs["physical_pixels"] for call in hover.call_args_list[5::6]],
                         [False, False, True])
        self.assertTrue(all(call.args == (client, stop) for call in self.wgc.grab.call_args_list))
        cursor.assert_not_called()
        focus.assert_not_called()

    def test_test_ocr_hover_cancels_between_steps(self):
        self.wgc.geometry.client = self.target[1]
        self.app._log = Mock()
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.return_value = True
        with patch("app.weapon_hover_geometry", return_value=((13, 13), (20, 20), (20, 20), 96, 123)), \
                patch("app.send_weapon_hover", return_value=(123, (20, 20))) as hover:
            self.assertIsNone(self.app._test_background_weapon_hover(self.cfg, self.target, stop, self.wgc))
        hover.assert_called_once()
        self.wgc.grab.assert_not_called()

    def test_foreground_ocr_uses_same_six_steps_and_checks_stable_wgc_tooltip(self):
        self.target = (123, (-500, 0, 600, 400), (-490, 10, 120, 120), (-400, 90))
        client = self.target[1]
        self.wgc.geometry.client = client
        baseline = Image.new("RGB", client[2:], "#142a48")
        scene = baseline.copy()
        scene.paste(self.reading.raw, (320, 160))
        self.wgc.grab.side_effect = [baseline, baseline, scene, scene]
        stop = Mock(spec=ForegroundHoverWatch)
        stop.wait.return_value = stop.is_set.return_value = False
        self.app._log = Mock()
        self.app.ocr = Mock()
        lines = ["Lực Đạo +1", "Căn Cốt +2", "Thể Phách +3", "Ngoại Công +4", "Sinh Lực +5",
                 "[Hoa Sơn] Hữu Phong +3"]
        self.app.ocr.recognize_image.return_value = (lines, self.reading.raw, 0.1)
        with patch("app.weapon_hover_geometry", return_value=((67, 60), (100, 90), (100, 91), 96, 123)), \
                patch("app.send_weapon_hover", return_value=(123, (20, 20))) as hover, \
                patch("app.move_to") as cursor:
            reading = self.app._test_background_weapon_hover(self.cfg, self.target, stop, self.wgc, foreground=True)
        self.assertEqual(reading.issue, "")
        self.assertEqual(reading.lines, lines[:5])
        self.assertEqual([call.args[1] for call in hover.call_args_list], [-454, -440, -428, -417, -408, -400])
        self.assertTrue(all(call.kwargs["before_send"] == stop.check for call in hover.call_args_list))
        self.assertEqual(self.wgc.grab.call_count, 4)
        self.assertTrue(all(call.args == (client, stop) for call in self.wgc.grab.call_args_list))
        cursor.assert_not_called()

    def test_foreground_ocr_access_denied_stops_first_step_after_wgc_baseline(self):
        self.target = (123, (-500, 0, 600, 400), (-490, 10, 120, 120), (-400, 90))
        client = self.target[1]
        self.wgc.geometry.client = client
        self.wgc.grab.return_value = Image.new("RGB", client[2:], "#142a48")
        stop = Mock(spec=ForegroundHoverWatch)
        stop.is_set.return_value = False
        self.app._log = Mock()
        with patch("app.weapon_hover_geometry", return_value=((67, 60), (100, 90), (100, 91), 96, 123)), \
                patch("app.send_weapon_hover", side_effect=BackgroundHoverError("Win32 5")) as hover:
            with self.assertRaisesRegex(ValueError, "1/6.*Win32 5"):
                self.app._test_background_weapon_hover(self.cfg, self.target, stop, self.wgc, foreground=True)
        hover.assert_called_once()
        self.wgc.grab.assert_called_once_with(client, stop)

    def test_foreground_ocr_button_uses_ephemeral_modes_and_dispatches_only_the_diagnostic(self):
        cfg = AppConfig(weapon_frida=False, weapon_capture_mode="screen", weapon_hover_mode="quick_restore")
        self.app._running = self.app._weapon_testing = False
        self.app._weapon_test_stop = self.stop
        self.app.bag_tab = self.app.tulinh_tab = SimpleNamespace(is_running=False)
        self.app._weapon_config_snapshot = Mock(return_value=cfg)
        self.app._weapon_configured_hwnd = Mock(return_value=123)
        self.app._weapon_scan_target = Mock(return_value=self.target)
        self.app._set_status = self.app._log = self.app._update_weapon_preview = Mock()
        self.app._evaluate_weapon.return_value = SimpleNamespace(issue="", summary="Kết quả")
        self.app._weapon_capture_session = Mock()
        self.app._weapon_capture_session.return_value.__enter__ = Mock(return_value=self.wgc)
        self.app._weapon_capture_session.return_value.__exit__ = Mock(return_value=False)
        self.app._test_background_weapon_hover = Mock(return_value=self.reading)
        self.app._start_weapon_worker = Mock()
        preview = Mock()
        preview.state.return_value = self.app.root.state.return_value = "normal"
        preview.winfo_id.return_value = 21
        self.app.root.winfo_id.return_value = 22
        self.app._weapon_previews = {preview}
        self.app.btn_test_foreground_ocr = Mock()
        self.app.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        with patch("app.ForegroundHoverWatch") as make_watch, patch("app.is_admin", return_value=True), \
                patch("app.win32gui.GetAncestor", side_effect=lambda window, flag: window + 10), \
                patch("app.set_window_visible_without_activation") as visibility, \
                patch("app.is_valid_window", return_value=True), patch("app.threading.Thread") as thread:
            watch = make_watch.return_value
            watch.is_set.return_value = False
            watch.wait_until_ready.return_value = True
            self.app._test_ocr(foreground_hover=True)
            self.app._test_ocr(foreground_hover=True)
            self.assertTrue(self.app._weapon_testing)
            self.assertEqual([entry.args for entry in visibility.call_args_list], [(31, False), (32, False)])
            thread.assert_called_once()
            thread.call_args.kwargs["target"]()
            self.assertEqual([entry.args for entry in visibility.call_args_list],
                             [(31, False), (32, False), (32, True), (31, True)])
        self.assertFalse(self.app._weapon_testing)
        self.assertEqual([entry.args for entry in self.app.btn_test_foreground_ocr.state.call_args_list],
                         [(["disabled"],), (["!disabled"],)])
        selected_cfg = self.app._weapon_configured_hwnd.call_args.args[0]
        self.assertEqual((selected_cfg.weapon_capture_mode, selected_cfg.effective_weapon_hover_mode),
                         ("wgc", "background"))
        self.assertEqual((cfg.weapon_capture_mode, cfg.effective_weapon_hover_mode), ("screen", "quick_restore"))
        make_watch.assert_called_once_with(123, self.target[3], self.stop)
        watch.request.assert_called_once_with((31, 32))
        watch.wait_until_ready.assert_called_once_with()
        watch.restore.assert_called_once_with()
        self.app._test_background_weapon_hover.assert_called_once_with(selected_cfg, self.target, watch, self.wgc,
                                                                      foreground=True)
        self.app._scan_weapon.assert_not_called()
        self.app._start_weapon_worker.assert_not_called()

    def test_background_click_needs_fresh_matching_tooltip_but_not_foreground(self):
        with patch("app.weapon_background_click", return_value=True) as click:
            self.app._auto_loop(self.cfg, self.target, self.stop, wgc=self.wgc)
        click.assert_called_once_with(123, -100, 200)
        self.wgc.grab.assert_called_once_with(self.target[2], self.stop)
        self.app._check_weapon_view.assert_any_call(123, self.target[1], (-100, 200, 1, 1), require_foreground=False)

    def test_bad_frames_and_capture_errors_stop_before_click(self):
        missing_tooltip = Image.new("RGB", self.reading.raw.size, "#142a48")
        changed_tooltip = self.reading.raw.copy()
        ImageDraw.Draw(changed_tooltip).rectangle((81, 12, 104, 17), fill="#22e022")
        for result in (missing_tooltip, changed_tooltip, WgcCaptureError("frame đen"),
                       WgcCaptureError("frame cũ"), WgcCaptureError("mất HWND")):
            with self.subTest(result=result), patch("app.weapon_background_click") as click:
                self.wgc.grab.side_effect = [result]
                self.app._post_weapon_run.reset_mock()
                self.app._auto_loop(self.cfg, self.target, self.stop, wgc=self.wgc)
                click.assert_not_called()
                self.assertIn("Lỗi:", self.app._post_weapon_run.call_args.args[-1])

    def test_real_click_is_blocked_if_the_point_is_obscured(self):
        def verify_point(*args, require_foreground=True):
            if require_foreground:
                raise ValueError("điểm click bị che")

        self.app._check_weapon_view.side_effect = verify_point
        self.cfg.click_mode = "sendinput_restore"
        with patch("app.click_at") as click:
            self.app._auto_loop(self.cfg, self.target, self.stop, wgc=self.wgc)
        click.assert_not_called()
        self.assertIn("điểm click bị che", self.app._post_weapon_run.call_args.args[-1])

    def test_only_screen_mode_brings_game_forward(self):
        self.app.root = Mock()
        self.app._hide_weapon_ui = Mock()
        self.app.root.after_idle.side_effect = lambda callback: callback()
        with patch("app.bring_window_to_front") as foreground:
            self.app._start_weapon_worker(self.cfg, 123, self.stop, lambda: None).join()
            foreground.assert_not_called()
            self.app._hide_weapon_ui.assert_not_called()
            self.cfg.weapon_capture_mode = "screen"
            self.app._start_weapon_worker(self.cfg, 123, self.stop, lambda: None).join()
            foreground.assert_called_once_with(123)
            self.app._hide_weapon_ui.assert_called_once()


if __name__ == "__main__":
    unittest.main()
