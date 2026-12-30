import json
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import bag_cursorless as bc
from tu_linh_tab import TuLinhConfig, TuLinhItemProfile, TuLinhTab

HWND = 77
CLIENT = (100, 50, 1000, 800)
DARK = Image.new("RGB", (60, 60), "#101010")
BRIGHT = Image.new("RGB", (60, 60), "#30d040")


def make_tab(config=None, *, cursorless=True):
    tab = object.__new__(TuLinhTab)
    tab.config = config or TuLinhConfig(no_mouse_mode=True)
    tab.root = Mock()
    tab.root.after.side_effect = lambda _delay, callback, *args: callback(*args)
    tab._log = Mock()
    tab._stop_event = threading.Event()
    tab._expected_mouse_pos = None
    tab._last_bot_move_ts = 0.0
    tab._click_count = 0
    tab._running = True
    tab._pt = lambda p: (int(p[0]), int(p[1]))
    if cursorless:
        tab._cursorless = Mock(hwnd=HWND, last_point=None)
        tab._game_client = CLIENT
        tab._wgc = Mock()
    return tab


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tab = make_tab(cursorless=False)
        self.tab._hook = self.hook = Mock()
        self.events = []
        events = self.events

        class Context:
            def __enter__(self):
                return "wgc"

            def __exit__(self, *exc):
                events.append(("close",))
                return False

        def open_wgc(hwnd, client):
            events.append(("open", hwnd, client))
            return Context()

        for item in (patch("tu_linh_tab.frida_problem", return_value=""), patch("tu_linh_tab.wgc_problem", return_value=""),
                     patch("tu_linh_tab.open_wgc_window", side_effect=open_wgc),
                     patch("tu_linh_tab.find_tngh_game_hwnd", return_value=HWND),
                     patch("tu_linh_tab.get_physical_client_rect", return_value=CLIENT),
                     patch.object(TuLinhTab, "_check_game_window")):
            item.start()
            self.addCleanup(item.stop)

    def test_session_attaches_opens_wgc_and_always_detaches(self):
        with self.tab._cursorless_session("[Tứ Linh]") as cursorless:
            self.assertIs(self.tab._cursorless, cursorless)
            self.assertEqual((self.tab._wgc, self.tab._game_client), ("wgc", CLIENT))
            self.hook.attach.assert_called_once_with(HWND)
        self.assertIsNone(self.tab._cursorless)
        self.assertIsNone(self.tab._game_client)
        self.hook.detach.assert_called_once_with("Xong [Tứ Linh]")
        self.assertEqual(self.events, [("open", HWND, CLIENT), ("close",)])

    def test_session_shares_the_bag_lock(self):
        with bc.cursorless_session(Mock(), HWND, CLIENT, Mock(), "[Túi B]", lambda h, c: nullcontext("wgc")):
            with self.assertRaisesRegex(ValueError, "phiên Không chiếm chuột khác"):
                with self.tab._cursorless_session("[Tứ Linh]"):
                    self.fail("không được chạy thân phiên")
        self.hook.attach.assert_not_called()
        with self.tab._cursorless_session("[Lại]"):
            pass  # Khóa phiên đã được trả.

    def test_attach_failure_does_nothing_in_game(self):
        self.hook.attach.side_effect = RuntimeError("bị chặn")
        with self.assertRaisesRegex(ValueError, "chưa thao tác gì.*bị chặn"):
            with self.tab._cursorless_session("[Test]"):
                self.fail("không được chạy thân phiên")
        self.assertEqual(self.events, [])
        self.hook.detach.assert_called_once()

    def test_missing_libraries_refuse_before_attaching(self):
        with patch("tu_linh_tab.frida_problem", return_value="Chưa cài Frida."):
            with self.assertRaisesRegex(ValueError, "Chưa cài Frida"):
                with self.tab._cursorless_session("[Test]"):
                    pass
        self.hook.attach.assert_not_called()


class InputRoutingTests(unittest.TestCase):
    def test_no_mouse_actions_never_touch_the_real_mouse(self):
        tab = make_tab()
        with patch("tu_linh_tab.click_at") as click_at, patch("tu_linh_tab.move_to") as move_to, \
                patch("tu_linh_tab.right_click") as right_click, \
                patch("tu_linh_tab.press_vk") as press_vk:
            tab._click(300, 200)
            tab._right_click(310, 210)
            tab._move(320, 220)
            tab._press(ord("B"))
        for real in (click_at, move_to, right_click, press_vk):
            real.assert_not_called()
        tab._cursorless.click.assert_called_once_with((300, 200))
        tab._cursorless.right_click.assert_called_once_with((310, 210))
        tab._cursorless.move.assert_called_once_with((320, 220))
        tab._cursorless.key.assert_called_once_with(ord("B"), (600, 450))  # Giữa client khi chưa rê đâu.

    def test_capture_clips_to_client_and_never_falls_back_to_screen(self):
        tab = make_tab()
        tab.ocr = Mock()
        tab._wgc.grab.return_value = DARK
        tab._capture((900, 600, 400, 460))  # Vùng tự tính cạnh ô món lòi ra ngoài client.
        self.assertEqual(tab._wgc.grab.call_args.args[0], (900, 600, 200, 250))
        with self.assertRaisesRegex(ValueError, "ngoài client"):
            tab._capture((2000, 600, 400, 460))
        tab._cursorless = None
        with self.assertRaisesRegex(ValueError, "chỉ chụp bằng WGC"):
            tab._capture((200, 200, 50, 50))
        tab.ocr.capture_region.assert_not_called()

    def test_no_mouse_mode_never_yields(self):
        tab = make_tab()
        tab._expected_mouse_pos = (0, 0)
        with patch("tu_linh_tab.win32api.GetCursorPos", return_value=(999, 999)) as cursor:
            self.assertFalse(tab._yield_if_user_active())
        cursor.assert_not_called()


class ScanTooltipTests(unittest.TestCase):
    def make(self, images, *, green=True):
        tab = make_tab(TuLinhConfig(no_mouse_mode=True, click_point=(700, 700), hover_wait=0.1))
        tab._resolve_scan_region = Mock(return_value=(300, 100, 60, 60))
        tab._wait_real_cursor_off_game = Mock(return_value=False)
        tab._real_cursor_on_game = Mock(return_value=False)
        tab._capture = Mock(side_effect=list(images))
        tab._crop_green_opt_panel1 = Mock(side_effect=lambda img: (img, green))
        tab.ocr = Mock()
        tab.ocr.recognize_image.return_value = (["Ngoại Công +20"], None, 0)
        return tab, TuLinhItemProfile(slot_point=(400, 300))

class ConfigTests(unittest.TestCase):
    def test_no_mouse_mode_round_trips_and_defaults_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tu_linh_config.json"
            self.assertFalse(TuLinhConfig.load(path).no_mouse_mode)
            TuLinhConfig(no_mouse_mode=True).save(path)
            self.assertTrue(TuLinhConfig.load(path).no_mouse_mode)


if __name__ == "__main__":
    unittest.main()
