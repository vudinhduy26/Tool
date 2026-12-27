import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import win32con

import win_input
from bag_config import (
    CLIENT_COORDINATES, BagFilterConfig, compute_grid_centers, to_client_coordinates,
    to_screen_pixels, visible_on_monitors,
)
from bag_filter_tab import BagFilterTab
from screen_selector import ScreenOverlaySelector


FULLSCREEN = (0, 0, 1366, 768)
BOUNDS = (1169, 374, 174, 247)


def make_tab(config):
    tab = object.__new__(BagFilterTab)
    tab.config = config
    tab.root = Mock()
    tab.root.after.side_effect = lambda _delay, callback, *args: callback(*args)
    tab._log = Mock()
    tab._run_geometry = None
    tab._stop_event = threading.Event()
    return tab


class BagCoordinatesTest(unittest.TestCase):
    def test_picker_to_scan_at_four_scales_and_negative_origins(self):
        for dpi in (96, 120, 144, 168):
            with self.subTest(dpi=dpi):
                scale = dpi / 96
                origin = (-2400, -900)
                client = (*origin, round(1366 * scale), round(768 * scale))
                x, y, w, h = BOUNDS
                p1 = (origin[0] + round(x * scale), origin[1] + round(y * scale))
                p2 = (origin[0] + round((x + w) * scale), origin[1] + round((y + h) * scale))
                overlay = object.__new__(ScreenOverlaySelector)
                overlay._start_screen = p2
                with patch("screen_selector.get_physical_cursor_pos", return_value=p1):
                    selected = overlay._screen_region()
                saved = to_client_coordinates(selected, client)
                self.assertEqual(to_screen_pixels(saved, client), selected)
                dx, dy, dw, dh = to_screen_pixels(saved, FULLSCREEN)
                for actual, expected in zip((dx, dy, dw, dh), BOUNDS):
                    self.assertAlmostEqual(actual, expected, delta=1)
                centers = compute_grid_centers(selected, 7, 6)
                self.assertEqual(len(centers), 42)
                self.assertTrue(all(p1[0] <= cx < p2[0] and p1[1] <= cy < p2[1] for cx, cy in centers))

    def test_fullscreen_picker_saves_physical_relative_coordinates(self):
        tab = make_tab(BagFilterConfig())
        tab._game_geometry = Mock(return_value=(12, FULLSCREEN))
        tab._refresh_labels = Mock()
        tab.sync_ui_to_config = Mock()
        with patch("bag_filter_tab.ScreenOverlaySelector") as overlay, \
                patch("bag_filter_tab.get_monitor_rects", return_value=[FULLSCREEN]):
            overlay.return_value.run.return_value = BOUNDS
            tab._run_picker("region", lambda r: setattr(tab.config, "bag_grid_region", r))
        self.assertEqual(tab._reg(tab.config.bag_grid_region), BOUNDS)
        tab.sync_ui_to_config.assert_called_once()

    def test_picker_rejects_client_change_in_fullscreen_session(self):
        tab = make_tab(BagFilterConfig())
        tab._game_geometry = Mock(side_effect=[(12, FULLSCREEN), (12, (0, 0, 1920, 1080))])
        callback = Mock()
        tab._coordinate_warning = Mock()
        with patch("bag_filter_tab.ScreenOverlaySelector") as overlay:
            overlay.return_value.run.return_value = BOUNDS
            tab._run_picker("region", callback)
        callback.assert_not_called()
        self.assertIn("đã đổi", tab._coordinate_warning.call_args.args[0])

    def test_migrate_reported_values_and_round_trip_without_old_layout(self):
        reference = (240, 131, 1440, 900)
        data = {
            "bag_grid_region": [1467, 569, 189, 323],
            "sort_btn_point": [1637, 901],
            "destroy_btn_point": [1636, 931],
            "keep_grid_region": [1187, 819, 200, 190],
            "buy_btn_point": [839, 229],
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "old.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            config = BagFilterConfig.load(path)
            config.migrate_coordinates(reference)
            config.save(path)
            config = BagFilterConfig.load(path)
            config.migrate_coordinates((0, 0, 9999, 9999))

        self.assertEqual(config.coordinate_space, CLIENT_COORDINATES)
        self.assertEqual(to_screen_pixels(config.bag_grid_region, FULLSCREEN), (1164, 374, 179, 275))
        self.assertEqual(to_screen_pixels(config.sort_btn_point, FULLSCREEN), (1325, 657))
        for field in data:
            self.assertEqual(to_screen_pixels(getattr(config, field), reference), tuple(data[field]))
        self.assertEqual(config.shop_items[0].point, config.buy_btn_point)

    def test_monitor_spanning_and_gap(self):
        monitors = [(-1600, 0, 1600, 900), (0, -180, 1920, 1080)]
        self.assertTrue(visible_on_monitors((-20, 0, 40, 20), monitors))
        self.assertFalse(visible_on_monitors((-20, -10, 40, 20), monitors))

    def test_foreign_region_warns_before_auto_starts(self):
        config = BagFilterConfig(
            bag_grid_region=to_client_coordinates((1467, 569, 189, 323), FULLSCREEN),
            destroy_btn_point=(0.9, 0.9), page_mode="none", keep_move_mode="leave",
            auto_buy_enabled=False,
        )
        tab = make_tab(config)
        tab.sync_ui_to_config = Mock()
        tab._running = False
        tab._worker_thread = None
        tab._game_geometry = Mock(return_value=(12, FULLSCREEN))
        tab._log_start_geometry = Mock()
        tab._coordinate_warning = Mock()
        tab._on_before_start = Mock()
        with patch("bag_filter_tab.get_monitor_rects", return_value=[FULLSCREEN]):
            tab.start_auto()
        tab._on_before_start.assert_not_called()
        self.assertFalse(tab._running)
        self.assertIn("Lưới Túi B", tab._coordinate_warning.call_args.args[0])

    def test_fullscreen_arrange_skips_moving_window(self):
        tab = make_tab(BagFilterConfig(auto_arrange_windows=True))
        tab._game_geometry = Mock(return_value=(12, FULLSCREEN))
        tab._ensure_single_panel = Mock()
        with patch("bag_filter_tab.get_monitor_rects", return_value=[FULLSCREEN]), \
                patch("bag_filter_tab.snap_game_window") as snap:
            tab._ensure_bag_and_shop_positioned(starting_auto=True)
        snap.assert_not_called()
        self.assertEqual(tab._run_geometry, (12, FULLSCREEN))

    def test_run_geometry_change_stops_before_cursor_movement(self):
        tab = make_tab(BagFilterConfig())
        tab._run_geometry = (12, FULLSCREEN)
        with patch("bag_filter_tab.get_physical_client_rect", return_value=(300, 0, 1366, 768)), \
                patch("bag_filter_tab.move_to") as move:
            with self.assertRaisesRegex(ValueError, "đã đổi"):
                tab._do_move(1200, 400)
        move.assert_not_called()

    def test_tooltip_and_screen_capture_share_physical_client_pixels(self):
        tab = make_tab(BagFilterConfig(tooltip_mode="left", tooltip_width=360, tooltip_height=460))
        tab._game_geometry = Mock(return_value=(12, FULLSCREEN))
        rect = tab._compute_tooltip_region(1200, 400)
        self.assertEqual(rect, (826, 308, 360, 460))
        with patch("bag_filter_tab.capture_region") as screen:
            tab._grab_region(rect)
        screen.assert_called_once_with(rect)

    def test_remote_cursor_mismatch_logs_results_before_any_capture(self):
        tab = make_tab(BagFilterConfig())
        tab._game_geometry = Mock(return_value=(12, FULLSCREEN))
        remote_position = (1365, 430)
        with patch("bag_filter_tab.get_monitor_rects", return_value=[FULLSCREEN]), \
                patch("bag_filter_tab.move_to", return_value=(1, True)), \
                patch("bag_filter_tab.get_physical_cursor_pos", return_value=remote_position):
            with self.assertRaisesRegex(ValueError, "con trỏ thực"):
                tab._do_move(1200, 400, diagnose=True)
        log = tab._log.call_args.args[0]
        for value in ("1366x768", "(1200, 400)", "SendInput=1/1", "SetPhysicalCursorPos=1", str(remote_position)):
            self.assertIn(value, log)

    def test_remote_motion_triggers_existing_yield_threshold(self):
        tab = make_tab(BagFilterConfig(yield_to_user_mouse=True))
        tab._record_bot_mouse(1200, 400)
        with patch("bag_filter_tab.time.perf_counter", return_value=tab._last_bot_move_ts + 1), \
                patch("bag_filter_tab.get_physical_cursor_pos", side_effect=[(1204, 403), (1230, 400)]):
            self.assertFalse(tab._user_moved_mouse())
            self.assertTrue(tab._user_moved_mouse())

    def test_auto_scroll_updates_expected_mouse_position(self):
        tab = make_tab(BagFilterConfig())
        tab._game_geometry = Mock(return_value=(12, FULLSCREEN))
        tab._record_bot_mouse(1300, 650)
        with patch("bag_filter_tab.get_monitor_rects", return_value=[FULLSCREEN]), \
                patch("bag_filter_tab.scroll_at") as scroll:
            tab._do_scroll(1170, 470, -7)
        scroll.assert_called_once_with(1170, 470, -7)
        self.assertEqual(tab._expected_mouse_pos, (1170, 470))

    def test_dpi_fallback_on_false_return(self):
        user32, shcore = Mock(), Mock()
        user32.SetProcessDpiAwarenessContext.return_value = 0
        shcore.SetProcessDpiAwareness.return_value = 0x80070005
        user32.SetThreadDpiAwarenessContext.return_value = -2
        with patch.object(win_input.ctypes, "windll", Mock(user32=user32, shcore=shcore)):
            win_input.enable_dpi_awareness()
        shcore.SetProcessDpiAwareness.assert_called_once_with(2)
        self.assertEqual(user32.SetThreadDpiAwarenessContext.call_args.args[0].value,
                         win_input.ctypes.c_void_p(-4).value)

    def test_sendinput_uses_virtual_desktop_for_negative_screen_origin(self):
        with patch("win_input.get_virtual_screen_rect", return_value=(-1600, 0, 2966, 900)), \
                patch("win_input._send_mouse_input", return_value=1) as send, \
                patch("win_input.set_physical_cursor_pos", return_value=True) as exact:
            self.assertEqual(win_input.move_to(-1600, 899), (1, True))
        send.assert_called_once_with(0, 65535, win_input.MOUSEEVENTF_MOVE
                                     | win_input.MOUSEEVENTF_VIRTUALDESK | win_input.MOUSEEVENTF_ABSOLUTE)
        exact.assert_called_once_with(-1600, 899)

    def test_background_receives_logical_point_only_when_posting(self):
        with patch("win_input.is_valid_window", return_value=True), \
                patch("win_input.get_physical_client_rect", return_value=(-1600, 50, 1600, 900)), \
                patch("win_input._physical_to_logical_offset", return_value=(80, 40)) as logical, \
                patch("win_input.win32gui.PostMessage") as post:
            self.assertTrue(win_input.background_move_screen_point(12, -1500, 100))
        self.assertEqual(logical.call_args.args[1:], (12, (-1600, 50), (-1500, 100)))
        post.assert_called_once_with(12, win32con.WM_MOUSEMOVE, 0, 80 | (40 << 16))
