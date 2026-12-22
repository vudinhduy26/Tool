import json
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import bag_cursorless as bc
from config import StatRule
from tu_linh_tab import TuLinhConfig, TuLinhItemProfile, TuLinhTab

HWND = 77
CLIENT = (100, 50, 1000, 800)
DARK = Image.new("RGB", (60, 60), "#101010")
BRIGHT = Image.new("RGB", (60, 60), "#30d040")


def make_tab(config=None, *, cursorless=True):
    tab = object.__new__(TuLinhTab)
    tab.config = config or TuLinhConfig(frida_mode=False, no_mouse_mode=True)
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
                patch("tu_linh_tab.right_click") as right_click, patch("tu_linh_tab.drag_and_drop") as drag, \
                patch("tu_linh_tab.press_vk") as press_vk:
            tab._click(300, 200)
            tab._right_click(310, 210)
            tab._move(320, 220)
            tab._drag(1, 2, 3, 4)
            tab._press(ord("B"))
        for real in (click_at, move_to, right_click, drag, press_vk):
            real.assert_not_called()
        tab._cursorless.click.assert_called_once_with((300, 200))
        tab._cursorless.right_click.assert_called_once_with((310, 210))
        tab._cursorless.move.assert_called_once_with((320, 220))
        tab._cursorless.drag.assert_called_once_with((1, 2), (3, 4), steps=12, hold=0.06)
        tab._cursorless.key.assert_called_once_with(ord("B"), (600, 450))  # Giữa client khi chưa rê đâu.

    def test_select_slot_uses_posted_right_click(self):
        tab = make_tab()
        tab._select_item_slot((400, 300))
        tab._cursorless.right_click.assert_called_once_with((400, 300))
        tab.config.select_item_right_click = False
        tab._select_item_slot((400, 300))
        tab._cursorless.click.assert_called_once_with((400, 300))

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
        tab = make_tab(TuLinhConfig(frida_mode=False, no_mouse_mode=True, click_point=(700, 700), hover_wait=0.1))
        tab._resolve_scan_region = Mock(return_value=(300, 100, 60, 60))
        tab._wait_real_cursor_off_game = Mock(return_value=False)
        tab._real_cursor_on_game = Mock(return_value=False)
        tab._capture = Mock(side_effect=list(images))
        tab._crop_green_opt_panel1 = Mock(side_effect=lambda img: (img, green))
        tab.ocr = Mock()
        tab.ocr.recognize_image.return_value = (["Ngoại Công +20"], None, 0)
        return tab, TuLinhItemProfile(slot_point=(400, 300))

    def test_baseline_is_taken_at_the_reforge_button_before_hovering(self):
        tab, prof = self.make([DARK, BRIGHT])
        with patch("tu_linh_tab.time.sleep"):
            lines, _img, _t = tab._scan_item_tooltip(prof)
        self.assertEqual(lines, ["Ngoại Công +20"])
        moves = [c.args[0] for c in tab._cursorless.move.call_args_list]
        self.assertEqual(moves, [(700, 700), (403, 300), (400, 300)])
        self.assertEqual(tab._capture.call_count, 2)

    def test_unchanged_tooltip_stops_instead_of_reading_old_image(self):
        tab, prof = self.make([DARK] * 4)
        with patch("tu_linh_tab.time.sleep"), self.assertRaisesRegex(ValueError, "tooltip không hiện/không đổi"):
            tab._scan_item_tooltip(prof)
        self.assertEqual(tab._capture.call_count, 4)  # Ảnh nền + 3 lần rê.
        tab.ocr.recognize_image.assert_not_called()

    def test_real_cursor_on_game_does_not_count_as_an_attempt(self):
        tab, prof = self.make([DARK, BRIGHT, BRIGHT])
        tab._real_cursor_on_game.side_effect = [True, False]
        with patch("tu_linh_tab.time.sleep"):
            tab._scan_item_tooltip(prof)
        self.assertEqual(tab._wait_real_cursor_off_game.call_count, 2)
        self.assertEqual(tab._capture.call_count, 3)


class AutoLoopTests(unittest.TestCase):
    def run_loop(self, readings, *, match_at=None):
        cfg = TuLinhConfig(frida_mode=False, no_mouse_mode=True, click_point=(700, 700), auto_next_item=False, auto_open_forge=True,
                           beep_on_match=False, save_match_screenshot=False, delay_after_click=0.05,
                           delay_between_loops=0.02)
        cfg.profiles["thanh_long"] = TuLinhItemProfile(rules=[StatRule(name="Ngoại Công")], min_matched_rules=1,
                                                       slot_point=(400, 300))
        tab = make_tab(cfg, cursorless=False)
        tab.ocr = Mock()
        order = []
        tab._snap_game = Mock(side_effect=lambda: order.append("snap") or False)
        tab._cursorless_session = Mock(side_effect=lambda label: order.append(("session", label)) or nullcontext())
        tab._ensure_forge_open = Mock(side_effect=lambda snap: order.append(("forge", snap)) or True)
        tab._select_item_slot = Mock()
        tab._wait_real_cursor_off_game = Mock(return_value=False)
        tab._click = Mock(side_effect=lambda x, y: order.append(("click", x, y)))
        reads = iter(readings)
        tab._scan_item_tooltip = Mock(side_effect=lambda prof, do_hover, previous_key=None: (next(reads), DARK, 0.1))
        tab._update_preview = Mock()
        tab.stop_auto = Mock()
        tab._record_item_match = Mock()
        tab.var_active_item = tab.var_min_matched = Mock()
        tab._refresh_profile_header = tab._refresh_rules_tree = Mock()
        tab.lbl_status = Mock()
        with patch("tu_linh_tab.enable_thread_dpi_awareness"), patch("tu_linh_tab.bring_window_to_front") as front:
            tab._auto_loop()
        front.assert_not_called()
        return tab, order

    def test_snaps_before_session_and_stops_when_clicks_change_nothing(self):
        tab, order = self.run_loop([["Lực Đạo +5"]] * 10)
        self.assertEqual(order[:3], ["snap", ("session", "[Tứ Linh]"), ("forge", False)])
        self.assertEqual([o for o in order if o[0] == "click"], [("click", 700, 700)] * 3)
        reason = tab.stop_auto.call_args.args[0]
        self.assertIn("OPT đọc được không đổi", reason)
        tab._record_item_match.assert_not_called()

    def test_changing_reads_keep_rolling_until_match(self):
        tab, order = self.run_loop([["Lực Đạo +5"], ["Thể Phách +3"], ["Lực Đạo +5"], ["Ngoại Công +20"]])
        self.assertEqual(len([o for o in order if o[0] == "click"]), 3)
        tab.stop_auto.assert_not_called()
        tab._record_item_match.assert_called_once()


class ForgeOpenTests(unittest.TestCase):
    def test_bag_key_not_working_stops_before_any_click(self):
        tab = make_tab(TuLinhConfig(frida_mode=False, no_mouse_mode=True, cap_tb_point=(500, 500)))
        tab._find_template_on_screen = Mock(return_value=None)
        with tempfile.TemporaryDirectory() as tmp, patch("tu_linh_tab.TEMPLATES_DIR", Path(tmp)):
            (Path(tmp) / "bag_title.png").write_bytes(b"x")
            with patch("tu_linh_tab.time.sleep"), self.assertRaisesRegex(ValueError, "chưa thấy Túi B"):
                tab._ensure_forge_open(snap=False)
        tab._cursorless.key.assert_called_once()
        tab._cursorless.click.assert_not_called()

    def test_forge_panel_missing_after_posted_clicks_stops(self):
        tab = make_tab(TuLinhConfig(frida_mode=False, no_mouse_mode=True, cap_tb_point=(500, 500), truyen_ky_point=(510, 510),
                                    duc_lai_point=(520, 520)))
        tab._find_template_on_screen = Mock(return_value=None)
        with tempfile.TemporaryDirectory() as tmp, patch("tu_linh_tab.TEMPLATES_DIR", Path(tmp)):
            (Path(tmp) / "forge_title.png").write_bytes(b"x")
            with self.assertRaisesRegex(ValueError, "chưa thấy bảng Nâng cấp"):
                tab._ensure_forge_open(snap=False)
        self.assertEqual([c.args[0] for c in tab._cursorless.click.call_args_list],
                         [(500, 500), (510, 510), (520, 520)])

    def test_bag_title_target_reads_client_fraction_config(self):
        tab = make_tab()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bag_config.json"
            path.write_text(json.dumps({"coordinate_space": "client_fraction_v1", "bag_title_target": [0.5, 0.25]}),
                            encoding="utf-8")
            with patch("tu_linh_tab.BAG_CONFIG_PATH", path), \
                    patch("tu_linh_tab.get_physical_client_rect", return_value=CLIENT), \
                    patch("tu_linh_tab.find_tngh_game_hwnd", return_value=HWND):
                self.assertEqual(tab._bag_title_target(), (600, 250))
            path.write_text(json.dumps({"bag_title_target": [1488, 533]}), encoding="utf-8")
            with patch("tu_linh_tab.BAG_CONFIG_PATH", path):
                self.assertEqual(tab._bag_title_target(), (1488, 533))


class ConfigTests(unittest.TestCase):
    def test_no_mouse_mode_round_trips_and_defaults_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "tu_linh_config.json"
            self.assertFalse(TuLinhConfig.load(path).no_mouse_mode)
            TuLinhConfig(frida_mode=False, no_mouse_mode=True).save(path)
            self.assertTrue(TuLinhConfig.load(path).no_mouse_mode)


if __name__ == "__main__":
    unittest.main()
