import json
import tempfile
import threading
import unittest
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np
from PIL import Image

import bag_cursorless as bc
import virtual_hover as vh
from bag_config import BagFilterConfig, ShopItemTarget, compute_grid_centers
from bag_filter_tab import NO_MOUSE_DIALOG_HINT, WGC_STALL_RETRIES, BagFilterTab, GameWindowError
from quantity_fakes import FakeGame
from quantity_source import BUILDS, Geometry, QuantityReader, StopProbe
from test_virtual_hover import FakeFrida
from wgc_capture import WgcCaptureError

HWND = 77


REAL_MESSAGE_POINT = bc.default_message_point


def setUpModule():
    # Test không có cửa sổ game thật: lParam lấy như client giả của hook (điểm trừ (100, 50)).
    global _message_point_patch
    _message_point_patch = patch("bag_cursorless.default_message_point",
                                 side_effect=lambda hwnd, p: (p[0] - 100, p[1] - 50))
    _message_point_patch.start()


def tearDownModule():
    _message_point_patch.stop()


def scaled_user32(scale):
    def convert(_hwnd, ref):
        point = ref._obj
        point.x, point.y = round(point.x / scale), round(point.y / scale)
        return 1

    return SimpleNamespace(PhysicalToLogicalPointForPerMonitorDPI=convert)


def real_hook():
    """VirtualHoverHook thật (đổi tọa độ bằng win_input.hover_client_point), chỉ thay Frida bằng bản giả."""
    frida = FakeFrida()
    with patch("virtual_hover.atexit.register"):
        hook = vh.VirtualHoverHook(Mock(), frida_loader=lambda: frida, describe=lambda pid: f"PID={pid}",
                                   pid_of=lambda hwnd: 4321)
    hook.attach(HWND)
    return hook, frida.sessions[0].script.exports_sync


def recorder(hook=None, **kwargs):
    posts = []
    log = Mock()
    hook = hook or Mock(point=Mock(side_effect=lambda hwnd, p: ((p[0] - 100, p[1] - 50), (p[0] + 7, p[1] + 9))))
    cursorless = bc.CursorlessInput(hook, HWND, log, post=lambda *args: posts.append(args), sleep=lambda _s: None,
                                    scan_code=lambda vk: 0x1C if vk == bc.VK_RETURN else 0x30, **kwargs)
    return cursorless, posts, log, hook


def make_tab(config=None):
    tab = object.__new__(BagFilterTab)
    tab.config = config or BagFilterConfig()
    tab.root = Mock()
    tab.root.after.side_effect = lambda _delay, callback, *args: callback(*args)
    tab._log = Mock()
    tab._run_geometry = None
    tab._stop_event = threading.Event()
    tab._last_hover_pt = (0, 0)
    tab._expected_mouse_pos = None
    tab._last_bot_move_ts = 0.0
    tab._destroy_mode_active = False
    return tab


class LParamTests(unittest.TestCase):
    def test_packing_keeps_signed_16_bit_words(self):
        self.assertEqual(bc.lparam_xy(440, 400), (400 << 16) | 440)
        self.assertEqual(bc.lparam_xy(-5, 3), 0x0003FFFB)
        self.assertEqual(bc.wheel_wparam(-120), 0xFF880000)
        self.assertEqual(bc.wheel_wparam(120), 0x00780000)
        self.assertEqual(bc.key_lparam(0x1C, up=False), 0x001C0001)
        self.assertEqual(bc.key_lparam(0x1C, up=True), 0xC01C0001)
        self.assertEqual([bc.key_char(v) for v in (bc.VK_RETURN, ord("B"), ord("J"), ord("7"), 0x2E)],
                         ["\r", "b", "j", "7", None])


class ClientCoordinateTests(unittest.TestCase):
    def test_fake_cursor_uses_logical_client_and_lparam_the_physical_client_point(self):
        cases = {1.0: ((160, 100), (440, 400)), 1.25: ((200, 125), (320, 300)), 1.5: ((240, 150), (240, 234))}
        target = {1.0: (600, 500), 1.25: (600, 500), 1.5: (600, 501)}
        for scale, (origin, client) in cases.items():
            with (
                self.subTest(scale=scale),
                patch("win_input.ctypes.WinDLL", return_value=scaled_user32(scale)),
                patch("win_input.win32gui.GetClientRect", return_value=(0, 0, 1600, 1000)),
                patch("win_input.win32gui.ScreenToClient", side_effect=lambda h, p, o=origin: (p[0] - o[0], p[1] - o[1])),
                patch("win_input.win32gui.ClientToScreen", return_value=origin),
            ):
                hook, api = real_hook()
                cursorless, posts, log, _ = recorder(hook, verbose=True, message_point=REAL_MESSAGE_POINT)
                cursorless.click(target[scale])
                # Chuột giả (hook) theo client logic; lParam theo client VẬT LÝ vì Windows tự chia lParam theo DPI
                # khi gửi tới game không hỗ trợ DPI (bấm tay: game nhận (1024, 527); gửi sẵn logic: game nhận (684, 348)).
                physical = (target[scale][0] - origin[0], target[scale][1] - origin[1])
                lp = (physical[1] << 16) | physical[0]
                self.assertEqual(api.calls, [("set_fake", HWND, *client, vh.DEFAULT_TTL_MS),
                                             ("set_key", 1, True), ("set_key", 1, False)])
                self.assertEqual(posts, [(HWND, bc.WM_MOUSEMOVE, 0, lp), (HWND, bc.WM_LBUTTONDOWN, bc.MK_LBUTTON, lp),
                                         (HWND, bc.WM_MOUSEMOVE, bc.MK_LBUTTON, lp), (HWND, bc.WM_LBUTTONUP, 0, lp)])
                fake = (1000 + client[0], 2000 + client[1])
                self.assertIn(f"tool={target[scale]} client={client} GetCursorPos giả={fake} lParam=0x{lp:08X}",
                              log.call_args.args[0])

    def test_point_outside_client_is_refused_before_any_message(self):
        with (
            patch("win_input.ctypes.WinDLL", return_value=scaled_user32(1.25)),
            patch("win_input.win32gui.GetClientRect", return_value=(0, 0, 100, 100)),
            patch("win_input.win32gui.ScreenToClient", return_value=(150, 20)),
        ):
            hook, api = real_hook()
            cursorless, posts, _, _ = recorder(hook)
            with self.assertRaisesRegex(ValueError, "ngoài client"):
                cursorless.click((900, 900))
        self.assertEqual(posts, [])
        self.assertEqual(api.calls, [])


class MessageOrderTests(unittest.TestCase):
    def test_fake_cursor_is_set_before_each_message_group(self):
        order = []
        cursorless, posts, _, hook = recorder()
        hook.point.side_effect = lambda hwnd, p: order.append(("fake", p)) or ((p[0] - 100, p[1] - 50), (1, 2))
        cursorless._post = lambda *args: order.append(args[1])
        cursorless.right_click((300, 200))
        self.assertEqual(order, [("fake", (300, 200)), bc.WM_MOUSEMOVE, bc.WM_RBUTTONDOWN, bc.WM_MOUSEMOVE,
                                 bc.WM_RBUTTONUP])

    def test_right_click_carries_mk_rbutton(self):
        cursorless, posts, _, _ = recorder()
        cursorless.right_click((300, 200))
        lp = bc.lparam_xy(200, 150)
        self.assertEqual(posts, [(HWND, bc.WM_MOUSEMOVE, 0, lp), (HWND, bc.WM_RBUTTONDOWN, bc.MK_RBUTTON, lp),
                                 (HWND, bc.WM_MOUSEMOVE, bc.MK_RBUTTON, lp), (HWND, bc.WM_RBUTTONUP, 0, lp)])

    def test_drag_moves_fake_cursor_along_and_releases_at_destination(self):
        cursorless, posts, _, hook = recorder()
        cursorless.drag((100, 100), (180, 140), steps=4)
        points = [entry.args[1] for entry in hook.point.call_args_list]
        self.assertEqual(points, [(100, 100), (120, 110), (140, 120), (160, 130), (180, 140)])
        messages = [(m, w) for _h, m, w, _l in posts]
        self.assertEqual(messages, [(bc.WM_MOUSEMOVE, 0), (bc.WM_LBUTTONDOWN, bc.MK_LBUTTON)]
                         + [(bc.WM_MOUSEMOVE, bc.MK_LBUTTON)] * 4 + [(bc.WM_LBUTTONUP, 0)])
        self.assertEqual(posts[-1][3], bc.lparam_xy(80, 90))
        self.assertEqual(cursorless.last_point, (180, 140))

    def test_wheel_lparam_is_the_physical_screen_point(self):
        cursorless, posts, _, _ = recorder()
        cursorless.wheel((300, 200), -2)
        self.assertEqual(posts[0], (HWND, bc.WM_MOUSEMOVE, 0, bc.lparam_xy(200, 150)))
        # Như lParam chuột khác: tọa độ màn hình vật lý (điểm của tool), Windows tự quy đổi cho game.
        self.assertEqual(posts[1:], [(HWND, bc.WM_MOUSEWHEEL, 0xFF880000, bc.lparam_xy(300, 200))] * 2)

    def test_keys_post_down_char_up_after_enabling_fake_focus(self):
        cursorless, posts, _, hook = recorder()
        cursorless.key(bc.VK_RETURN, (300, 200))
        hook.point.assert_called_once_with(HWND, (300, 200))
        # Không tự gửi WM_CHAR: game gọi TranslateMessage và tự sinh ký tự (gửi thêm thì gõ lặp, 21/12 16:00).
        self.assertEqual(posts, [(HWND, bc.WM_KEYDOWN, bc.VK_RETURN, 0x001C0001),
                                 (HWND, bc.WM_KEYUP, bc.VK_RETURN, 0xC01C0001)])
        posts.clear()
        cursorless.key(ord("B"), (300, 200))
        self.assertEqual([(m, w) for _h, m, w, _l in posts], [(bc.WM_KEYDOWN, ord("B")), (bc.WM_KEYUP, ord("B"))])

    def test_type_number_clears_then_types_digits(self):
        cursorless, posts, _, _ = recorder()
        cursorless.type_number("120", (300, 200))
        downs = [w for _h, m, w, _l in posts if m == bc.WM_KEYDOWN]
        self.assertEqual(downs, [bc.VK_BACK, bc.VK_DELETE] * bc.CLEAR_KEYS + [ord("1"), ord("2"), ord("0")])
        self.assertFalse([m for _h, m, _w, _l in posts if m == bc.WM_CHAR])  # Mỗi số đúng một lần nhấn phím.

    def test_type_chars_sends_only_wm_char_once_per_digit(self):
        cursorless, posts, _, _ = recorder()
        cursorless.type_chars("100", (300, 200))
        sent = [(m, w) for _h, m, w, _l in posts if m in (bc.WM_KEYDOWN, bc.WM_KEYUP, bc.WM_CHAR)]
        self.assertEqual(sent, [(bc.WM_CHAR, ord("1")), (bc.WM_CHAR, ord("0")), (bc.WM_CHAR, ord("0"))])

    def test_run_logs_first_of_each_kind_and_tests_log_every_step(self):
        cursorless, _, log, _ = recorder()
        for _ in range(3):
            cursorless.move((300, 200))
            cursorless.click((300, 200))
        self.assertEqual(log.call_count, 2)
        verbose, _, log, _ = recorder(verbose=True)
        for _ in range(3):
            verbose.move((300, 200))
        self.assertEqual(log.call_count, 3)
        self.assertTrue(all(entry.args[0].startswith(bc.LOG_PREFIX) for entry in log.call_args_list))


class ModeTests(unittest.TestCase):
    def test_mode_is_off_by_default_and_saved(self):
        self.assertFalse(BagFilterConfig().no_mouse_mode)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bag_config.json"
            path.write_text(json.dumps({"background_mode": True}), encoding="utf-8")
            self.assertFalse(BagFilterConfig.load(path).no_mouse_mode)
            cfg = BagFilterConfig(no_mouse_mode=True)
            cfg.save(path)
            self.assertTrue(BagFilterConfig.load(path).no_mouse_mode)

    def test_inputs_use_cursorless_only_inside_a_session(self):
        tab = make_tab(BagFilterConfig(background_mode=False))
        tab._game_geometry = Mock(return_value=(HWND, (0, 0, 1000, 800)))
        with patch("bag_filter_tab.get_monitor_rects", return_value=[(0, 0, 1920, 1080)]), \
                patch("bag_filter_tab.click_at") as real_click, patch("bag_filter_tab.scroll_at") as real_scroll, \
                patch("bag_filter_tab.press_vk") as real_key:
            tab._do_click(300, 200)
            real_click.assert_called_once_with(300, 200, mode="sendinput")
            tab._cursorless = Mock(last_point=(300, 200))
            real_click.reset_mock()
            tab._do_click(310, 210)
            tab._do_scroll(310, 210, -3)
            tab._do_press_vk(ord("J"))
            tab._do_right_click()
            tab._do_drag(310, 210, 400, 300)
        real_click.assert_not_called()
        real_scroll.assert_not_called()
        real_key.assert_not_called()
        tab._cursorless.click.assert_called_once_with((310, 210))
        tab._cursorless.wheel.assert_called_once_with((310, 210), -3)
        tab._cursorless.key.assert_called_once_with(ord("J"), (300, 200))
        tab._cursorless.right_click.assert_called_once_with((300, 200))
        tab._cursorless.drag.assert_called_once_with((310, 210), (400, 300))

    def test_no_yield_and_no_screen_capture_fallback(self):
        tab = make_tab(BagFilterConfig(no_mouse_mode=True, yield_to_user_mouse=True))
        tab._expected_mouse_pos = (0, 0)
        with patch("bag_filter_tab.get_physical_cursor_pos", return_value=(900, 900)):
            self.assertFalse(tab._user_moved_mouse())
        tab._game_geometry = Mock(return_value=(HWND, (0, 0, 1000, 800)))
        tab.ocr = Mock()
        with self.assertRaisesRegex(GameWindowError, "WGC"):
            tab._grab_region((1, 2, 3, 4))
        tab.ocr.capture_region.assert_not_called()

    def test_minimized_or_closed_game_stops_with_clear_reason(self):
        tab = make_tab(BagFilterConfig(no_mouse_mode=True))
        tab._resolve_game_hwnd = Mock(return_value=HWND)
        with patch("bag_filter_tab.win32gui.IsWindow", return_value=True), \
                patch("bag_filter_tab.win32gui.IsIconic", return_value=True):
            with self.assertRaisesRegex(GameWindowError, "thu nhỏ"):
                tab._game_geometry()
        with patch("bag_filter_tab.win32gui.IsWindow", return_value=False):
            with self.assertRaisesRegex(GameWindowError, "Mất cửa sổ game"):
                tab._game_geometry()

    def test_wgc_errors_stop_instead_of_guessing(self):
        tab = make_tab(BagFilterConfig(no_mouse_mode=True))
        tab._cursorless = Mock(hwnd=HWND)
        tab._wgc = Mock()
        tab._wgc.grab.side_effect = WgcCaptureError("WGC: hết thời gian chờ frame mới")
        with patch("bag_filter_tab.win32gui.IsWindow", return_value=True), \
                patch("bag_filter_tab.win32gui.IsIconic", return_value=False):
            with self.assertRaisesRegex(GameWindowError, "hết thời gian"):
                tab._grab_wgc((1, 2, 3, 4))
        self.assertEqual(tab._wgc.grab.call_count, 1 + WGC_STALL_RETRIES)
        tab._wgc.grab.reset_mock()
        tab._wgc.grab.side_effect = WgcCaptureError("WGC: vùng yêu cầu nằm ngoài client")
        with patch("bag_filter_tab.win32gui.IsWindow", return_value=True),                 patch("bag_filter_tab.win32gui.IsIconic", return_value=False):
            with self.assertRaisesRegex(GameWindowError, "ngoài client"):
                tab._grab_wgc((1, 2, 3, 4))
        self.assertEqual(tab._wgc.grab.call_count, 1)  # Lỗi không phải khựng frame thì dừng ngay.
        tab._grab_region = Mock(side_effect=GameWindowError("mất game"))
        with self.assertRaises(GameWindowError):
            tab._is_slot_empty_fast(10, 10)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.tab = make_tab(BagFilterConfig(no_mouse_mode=True))
        self.tab._game_geometry = Mock(return_value=(HWND, (0, 0, 1000, 800)))
        self.tab._check_game_window = Mock()
        self.hook = Mock()
        self.tab._hook = self.hook
        self.wgc_events = []

        def open_wgc(hwnd, client):
            self.wgc_events.append(("open", hwnd, client))
            return self._wgc_context()

        self.patches = [patch("bag_filter_tab.frida_problem", return_value=""),
                        patch("bag_filter_tab.wgc_problem", return_value=""),
                        patch("bag_filter_tab.open_wgc_window", side_effect=open_wgc)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def _wgc_context(self):
        events = self.wgc_events

        class Context:
            def __enter__(self):
                return "wgc"

            def __exit__(self, *exc):
                events.append(("close",))
                return False

        return Context()

    def test_session_attaches_opens_wgc_and_always_detaches(self):
        with self.tab._cursorless_session("[Test]") as cursorless:
            self.assertIs(self.tab._cursorless, cursorless)
            self.assertEqual(self.tab._wgc, "wgc")
            self.hook.attach.assert_called_once_with(HWND)
        self.assertIsNone(self.tab._cursorless)
        self.assertIsNone(self.tab._wgc)
        self.hook.detach.assert_called_once_with("Xong [Test]")
        self.assertEqual(self.wgc_events, [("open", HWND, (0, 0, 1000, 800)), ("close",)])

        with self.assertRaisesRegex(RuntimeError, "boom"):
            with self.tab._cursorless_session("[Lỗi]"):
                raise RuntimeError("boom")
        self.assertEqual(self.hook.detach.call_args, call("Xong [Lỗi]"))
        self.assertIsNone(self.tab._cursorless)

    def test_attach_failure_does_nothing_in_game(self):
        self.tab.config.no_mouse_mode = True
        before = deepcopy(self.tab.config)
        self.hook.attach.side_effect = vh.VirtualHoverError("bị chặn")
        with self.assertRaisesRegex(ValueError, "chưa thao tác gì.*bị chặn"):
            with self.tab._cursorless_session("[Test]"):
                self.fail("không được chạy thân phiên")
        self.assertEqual(self.tab.config, before)  # Gắn hỏng không được tự đổi chế độ đã chọn.
        self.assertEqual(self.wgc_events, [])
        self.hook.detach.assert_called_once()
        self.hook.attach.side_effect = None
        with self.tab._cursorless_session("[Lại]"):
            pass  # Khóa phiên đã được trả.

    def test_only_one_session_at_a_time_and_missing_libraries_refuse(self):
        with self.tab._cursorless_session("[Một]"):
            with self.assertRaisesRegex(ValueError, "phiên Không chiếm chuột khác"):
                with self.tab._cursorless_session("[Hai]"):
                    pass
        with patch("bag_filter_tab.frida_problem", return_value="Chưa cài Frida."):
            with self.assertRaisesRegex(ValueError, "Chưa cài Frida"):
                with self.tab._cursorless_session("[Ba]"):
                    pass
        self.assertEqual(self.hook.attach.call_count, 1)

    def test_auto_loop_snaps_before_wgc_and_closes_session(self):
        order = []
        tab = self.tab
        tab.config.auto_arrange_windows = True
        tab.config.bag_grid_region = (0, 0, 100, 100)
        tab.ocr = Mock()
        tab._snap_game_for_arrange = Mock(side_effect=lambda: order.append("snap") or False)
        tab._ensure_bag_and_shop_positioned = Mock(side_effect=lambda **kw: order.append(("arrange", kw))
                                                   or tab._stop_event.set())
        tab._reg = Mock(return_value=(0, 0, 100, 100))
        with patch("bag_filter_tab.enable_thread_dpi_awareness"):
            tab._auto_loop()
        self.assertEqual(order, ["snap", ("arrange", {"starting_auto": True, "snap": False})])
        self.assertEqual(self.wgc_events[-1], ("close",))
        self.hook.detach.assert_called_once_with("Xong [Túi B]")


class ScanSafetyTests(unittest.TestCase):
    def simulate(self, *, tooltip_changes):
        tab = Mock()
        c = tab.config = BagFilterConfig(no_mouse_mode=True, auto_arrange_windows=False, frida_text_mode=False)
        c.bag_grid_region = (0, 0, 200, 280)
        c.sort_btn_point = (300, 300)
        c.page_mode = "sort"
        c.auto_buy_enabled = False
        c.hover_delay = 0
        slots = compute_grid_centers(c.bag_grid_region, 7, 5)
        bag = list(range(10))
        destroyed = []
        tab._batch_count = tab._scanned_count = tab._empty_count = tab._destroyed_count = 0
        tab._stop_event.is_set.return_value = tab._stop_event.wait.return_value = False
        tab._yield_if_user_active.return_value = tab._sleep_with_yield.return_value = False
        tab._wait_real_cursor_off_game.return_value = tab._real_cursor_on_game.return_value = False
        tab._cursorless_session.side_effect = lambda label: nullcontext()
        tab.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        tab._reg.side_effect = tab._pt.side_effect = lambda point: point
        tab._game_geometry.return_value = (None, None)
        grabs = iter(range(10_000))
        dark, bright = Image.new("RGB", (40, 40), "#101010"), Image.new("RGB", (40, 40), "#30d040")
        tab._grab_region.side_effect = lambda reg: bright if tooltip_changes and next(grabs) % 2 else dark
        tab._grab_tooltip.side_effect = lambda reg: tab._grab_region(reg)
        tab._px.side_effect = round
        tab._count_filled_visible_slots.side_effect = lambda *args: sum(1 for item in bag[:35] if item is not None)
        tab._read_bag_usage.side_effect = lambda reg: (sum(1 for item in bag if item is not None), 130)
        tab._being_destroyed_cells = Mock(return_value=[])  # Không có ô tạm 'Đang tiêu hủy'.
        tab._is_slot_empty_fast.side_effect = lambda x, y: (slots.index((x, y)) >= len(bag)
                                                            or bag[slots.index((x, y))] is None)
        tab._read_bag_tooltip.return_value = (["Thuộc tính", "Không đạt yêu cầu"], "full")
        tab._evaluate_tooltip_lines.return_value.is_match = False

        def destroy(x, y):
            destroyed.append(slots.index((x, y)))
            bag[slots.index((x, y))] = None

        tab._perform_destroy_slot.side_effect = destroy
        with patch("bag_filter_tab.time.sleep"), patch("bag_filter_tab.get_monitor_rects"), \
                patch("bag_filter_tab.enable_thread_dpi_awareness"):
            BagFilterTab._auto_loop(tab)
        tab.stop_auto.assert_called_once()
        return destroyed, tab.stop_auto.call_args.args[0], tab

    def test_unchanged_tooltip_is_never_destroyed(self):
        destroyed, reason, tab = self.simulate(tooltip_changes=False)
        self.assertEqual(destroyed, [])
        self.assertIn("không hiện tooltip khi rê ảo", reason)
        tab._read_bag_tooltip.assert_not_called()
        warnings = [entry.args[0] for entry in tab._log.call_args_list if "KHÔNG hủy" in entry.args[0]]
        self.assertEqual(len(warnings), 3)

    def test_changed_tooltip_scans_and_destroys_as_before(self):
        destroyed, reason, _ = self.simulate(tooltip_changes=True)
        self.assertEqual(destroyed, list(range(10)))
        self.assertIn("Đã lọc xong", reason)


class GoodItemTests(unittest.TestCase):
    def test_failed_cursorless_move_stops_at_once_without_retry_clicks(self):
        tab = make_tab(BagFilterConfig(keep_move_mode="drag", keep_grid_region=(500, 0, 100, 100),
                                       save_match_screenshot=False, beep_on_match=False))
        tab._cursorless = Mock()
        tab._reg = Mock(side_effect=lambda r: r)
        tab._do_drag = Mock()
        tab._do_move = Mock()
        tab._do_click = Mock()
        tab._exit_destroy_mode = Mock()
        tab._save_move_fail_snapshot = Mock()
        tab._being_destroyed_cells = Mock(return_value=[])  # Không có ô tạm 'Đang tiêu hủy'.
        tab._is_slot_empty_fast = Mock(side_effect=lambda x, y: x >= 500)  # Nguồn còn đồ, đích trống.
        tab.stop_auto = Mock(side_effect=lambda reason: self.assertTrue(tab._stop_event.is_set()))
        keep_slots = compute_grid_centers((500, 0, 100, 100), 2, 2)
        with patch("bag_filter_tab.time.sleep"):
            tab._handle_good_item(0, 20, 20, Image.new("RGB", (4, 4)), SimpleNamespace(summary="ngon"), keep_slots)
        tab._do_drag.assert_called_once()
        tab._do_click.assert_not_called()
        tab._exit_destroy_mode.assert_not_called()
        self.assertTrue(tab._stop_event.is_set())
        self.assertIn("DỪNG KHẨN CẤP", tab.stop_auto.call_args.args[0])
        self.assertIn(NO_MOUSE_DIALOG_HINT, tab.stop_auto.call_args.args[0])
        tab._save_move_fail_snapshot.assert_called_once()


def quantity_frame(ink=True):
    # Popup 22/12, ô tối giữa đuôi nhãn và hai nút tăng giảm.
    image = Image.new("RGB", (120, 28), "#182030")
    image.paste("white", (0, 5, 9, 19))
    image.paste("white", (100, 3, 109, 11))
    image.paste("gray", (100, 18, 109, 24))
    image.paste("#111111", (25, 4, 32, 24))
    image.paste("#151515", (31, 4, 32, 24))
    for y in range(2, 26):
        image.paste((y//2,)*3, (33, y, 92, y+1))
    if ink:
        image.paste("white", (40, 6, 55, 20))
    return image


def caret_frame(tail="caret"):
    """Ô SL '100' như ảnh 22/12 17:40 (chữ số cao 11 px) + nét cuối: 'caret' = vạch 2 px dài xuống dưới chân chữ số
    8 px (con trỏ), 'one' = vạch cao bằng chữ số (có thể là chữ số 1), None = không có nét, 'blank' = ô trống."""
    image = quantity_frame(False)
    if tail == "blank":
        return image
    for x0 in (45, 52, 60):
        image.paste("white", (x0, 7, x0 + 5, 18))
    if tail == "caret":
        image.paste("white", (67, 7, 69, 26))
    elif tail == "one":
        image.paste("white", (67, 7, 69, 18))
    return image


class BuyQuantityTests(unittest.TestCase):
    def test_buy_is_not_confirmed_when_quantity_reads_wrong(self):
        tab = make_tab(BagFilterConfig(buy_qty_value=100))
        tab._game_geometry = Mock(return_value=(HWND, (0, 0, 1000, 800)))
        tab._grab_region = Mock(return_value=quantity_frame())
        tab.ocr = Mock()
        tab.ocr.recognize_image.return_value = (["1"], None, 0)
        with self.assertRaisesRegex(ValueError, "Chưa bấm Mua"):
            tab._verify_buy_qty(500, 400, 100)
        tab._grab_region.assert_called_once_with((440, 386, 120, 28))
        tab.ocr.recognize_image.return_value = (["100"], None, 0)
        tab._verify_buy_qty(500, 400, 100)

    def buy_tab(self, readings, qty=100, *, qty_point=(0.5, 0.5)):
        """readings: lần lượt các dòng OCR ô SL (sau khi xóa, rồi 2 lần sau khi gõ)."""
        tab = make_tab(BagFilterConfig(frida_text_mode=False, buy_qty_point=qty_point, buy_confirm_point=(0.6, 0.6), buy_qty_value=qty))
        tab._cursorless = Mock()
        tab._get_current_buy_point = Mock(return_value=(0.3, 0.1))
        tab._pt = Mock(side_effect=lambda p: (int(p[0] * 1000), int(p[1] * 1000)))
        tab._game_geometry = Mock(return_value=(HWND, (0, 0, 1000, 800)))
        tab._grab_region = Mock(side_effect=[quantity_frame(lines != [""]) for lines in readings])
        tab.ocr = Mock()
        tab.ocr.recognize_image.side_effect = [(lines, None, 0) for lines in readings if lines != [""]]
        order = []
        tab._do_click = Mock(side_effect=lambda x, y: order.append(("click", (x, y))))
        tab._do_clear_number = Mock(side_effect=lambda **kw: order.append(("clear",)))
        tab._do_type_digits = Mock(side_effect=lambda text: order.append(("type", text)))
        tab._do_type_chars = Mock(side_effect=lambda text: order.append(("chars", text)))
        tab._stop_event = Mock()
        tab._stop_event.wait.return_value = False
        tab._do_type_number = Mock(side_effect=AssertionError("không được gõ nối không xóa"))
        tab._qty_total_value = Mock(return_value=None)  # Dòng 'Nguyên Bảo' không đọc được trừ khi test đặt.
        return tab, order

    def run_buy(self, tab, **kwargs):
        with patch("bag_filter_tab.time.sleep"):
            tab._perform_buy_batch(**kwargs)

    def frida_buy_tab(self, qty=100):
        """Tab Túi B thật + bộ đọc ô SL thật; chỉ game và Frida là giả. Phím của tool đổi chữ trong ô giả."""
        tab, order = self.buy_tab([], qty=qty)
        digest = next(d for d, build in BUILDS.items() if "popup" in build)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "xajh.exe").write_bytes(b"")
        self.build = self.enterContext(patch("bag_filter_tab.supported_build", return_value=digest))
        self.enterContext(patch("bag_filter_tab.window_pid", return_value=60480))
        self.enterContext(patch("quantity_source.verify"))
        self.enterContext(patch("quantity_source.geometry",
                                return_value=Geometry((1000, 800), 96, 96, (0, 0), 0)))
        self.enterContext(patch("quantity_source.hashlib.sha256")).return_value.hexdigest.return_value = digest
        game = FakeGame(60480, folder / "xajh.exe", spot={"id": "A", "rect": [479, 491, 42, 18], "scale": 0.75})
        tab.config.frida_text_mode = tab._frida_text_active = True
        tab._text_reader = Mock(pid=60480, attached=True)
        tab._text_reader.quantity_reader.side_effect = lambda hwnd, build: QuantityReader(game, 60480, hwnd, build)
        tab._qty_box_numbers = Mock(side_effect=AssertionError("OCR không được tham gia khi dùng Frida"))
        tab._do_clear_number.side_effect = lambda **kw: (order.append(("clear",)), setattr(game, "text", ""))
        tab._do_type_digits.side_effect = lambda text: (order.append(("type", text)), setattr(game, "text", text))
        tab._dpi_scale = Mock(return_value=1)
        return tab, order, game

    def assert_stopped(self, tab, order, game, reason, **kwargs):
        with self.assertRaisesRegex(ValueError, f"(?s){reason}.*[Cc]hưa bấm Mua"):
            self.run_buy(tab, **kwargs)
        self.assertNotIn(("click", (600, 600)), order)
        self.assertEqual(game.live, set())
        tab.ocr.recognize_image.assert_not_called()

    def logs(self, tab):
        return "\n".join(c.args[0] for c in tab._log.call_args_list)

    @patch("bag_filter_tab.foreground_region_problem", new=lambda *_: "")
    @patch("bag_filter_tab.win32gui.GetForegroundWindow", return_value=HWND)
    @patch("bag_filter_tab.win32gui.WindowFromPoint", return_value=HWND)
    def test_frida_quantity_buys_exact_amount_in_each_mode(self, point, foreground):
        for background in (True, False):
            for qty in (1, 10, 100, 999):
                for confirm in (True, False):
                    with self.subTest(background=background, qty=qty, confirm=confirm):
                        tab, order, game = self.frida_buy_tab(qty)
                        if not background:
                            tab._cursorless = None
                        tab.config.background_mode = background
                        with patch("bag_filter_tab.time.sleep"):
                            tab._test_buy_batch(confirm)
                        expected = [("click", (300, 100)), ("click", (500, 500)), ("clear",), ("type", str(qty))]
                        self.assertEqual(order, expected + [("click", (600, 600))] * confirm)
                        self.assertEqual(game.live, set())
                        text = self.logs(tab)
                        self.assertIn("Nguồn đọc: CDlgQshopCheckSingle/Edt_InputNum", text)
                        self.assertIn(f"sau khi nhập: đọc ['{qty}']", text)
                        self.assertEqual("ngay trước khi bấm Mua" in text, confirm)
                        tab.ocr.recognize_image.assert_not_called()
                        tab._grab_region.assert_not_called()

    def test_layout_mode_buys_only_through_verified_buttons(self):
        for fail in (None, "Btn_Buy2", "Edt_InputNum", "Btn_Buy"):
            for confirm in (True, False):
                with self.subTest(fail=fail, confirm=confirm):
                    tab, order, game = self.frida_buy_tab()
                    tab.config.frida_layout_mode = True
                    tab.config.shop_items = [ShopItemTarget("A", (0.1, 0.1), 2)]
                    tab.config.buy_confirm_point = None
                    checked = []

                    def point(target, _wait):
                        checked.append(target.control)
                        if target.control == fail:
                            raise StopProbe("đang bị che")
                        return {"Btn_Buy2": (310, 110), "Edt_InputNum": (501, 499), "Btn_Buy": (610, 610)}[target.control]

                    tab._layout = Mock(point=point)
                    if fail:
                        self.assert_stopped(tab, order, game, "đang bị che", confirm=confirm)
                        self.assertEqual(len(order), {"Btn_Buy2": 0, "Edt_InputNum": 1, "Btn_Buy": 4}[fail])
                        self.assertNotIn(("click", (610, 610)), order)
                        continue
                    self.run_buy(tab, confirm=confirm)
                    expected = [("click", (310, 110)), ("click", (501, 499)), ("clear",), ("type", "100")]
                    self.assertEqual(order, expected + [("click", (610, 610))] * confirm)
                    self.assertEqual(checked, ["Btn_Buy2", "Edt_InputNum", "Btn_Buy"])
                    self.assertEqual("(610, 610) px, không bị che. KHÔNG bấm" in self.logs(tab), not confirm)

    def test_layout_mode_stops_when_the_two_quantity_sources_disagree(self):
        tab, order, game = self.frida_buy_tab()
        tab.config.frida_layout_mode, tab._layout = True, Mock()
        tab.config.shop_items = [ShopItemTarget("A", (0.1, 0.1), 2)]
        tab._layout.point.return_value = (310, 110)
        self.assert_stopped(tab, order, game, "không khớp")
        self.assertEqual(order, [("click", (310, 110))])

    def test_no_buy_build_never_starts_a_real_purchase(self):
        tab, order, game = self.frida_buy_tab()
        with patch("bag_filter_tab.NO_BUY_FORCED", True):
            with self.assertRaisesRegex(ValueError, "khóa mua thật"):
                self.run_buy(tab)
            self.assertEqual(order, [])
            self.run_buy(tab, confirm=False)
        self.assertNotIn(("click", (600, 600)), order)

    def test_layout_mode_without_assigned_shop_button_never_clicks(self):
        tab, order, game = self.frida_buy_tab()
        tab.config.frida_layout_mode, tab._layout = True, Mock()
        self.assert_stopped(tab, order, game, "chưa được gán")
        self.assertEqual(order, [])

    def test_trial_never_presses_buy_or_enter(self):
        tab, order, _ = self.frida_buy_tab()
        tab._do_press_vk = Mock()
        self.run_buy(tab, confirm=False)
        tab._do_press_vk.assert_not_called()
        self.assertNotIn(("click", (600, 600)), order)

    def test_frida_wrong_or_blank_after_typing_stops(self):
        for shown in ("1100", "10", "", "1001"):
            tab, order, game = self.frida_buy_tab()
            tab._do_type_digits.side_effect = lambda text, shown=shown: setattr(game, "text", shown)
            self.assert_stopped(tab, order, game, "cần '100'")

    def test_frida_field_not_cleared_stops_before_typing(self):
        tab, order, game = self.frida_buy_tab()
        tab._do_clear_number.side_effect = None
        self.assert_stopped(tab, order, game, "đọc \\['1'\\], cần ''")
        tab._do_type_digits.assert_not_called()

    def test_value_changed_right_before_buy_stops(self):
        tab, order, game = self.frida_buy_tab()
        log = tab._log.side_effect
        tab._log.side_effect = lambda text, *a: setattr(game, "text", "1001") if text.startswith("[SL] Xóa") else log
        self.assert_stopped(tab, order, game, "đọc \\['1001'\\], cần '100'")

    def test_dialog_closed_changed_or_frida_lost_after_typing_stops(self):
        old = dict(id="A", seq=0, text="100", focus=True)
        for change, reason in [(dict(samples=[], fresh=0), "đã đóng"), (dict(blocked="Nhiều ô hoặc ô SL thay đổi"), "Nhiều ô"),
                               (dict(samples=[old]), "mẫu cũ"), (dict(samples=[old | dict(id="B", seq=999)]), "Đổi ô"),
                               (dict(active=False), "Mất nguồn")]:
            with self.subTest(reason):
                tab, order, game = self.frida_buy_tab()
                tab._do_type_digits.side_effect = lambda text: (setattr(game, "text", text), game.sticky.update(change))
                self.assert_stopped(tab, order, game, reason)
        tab, order, game = self.frida_buy_tab()
        game.overrides = {8: RuntimeError("script is destroyed")}
        self.assert_stopped(tab, order, game, "destroyed")

    def test_no_popup_or_click_point_outside_field_stops_before_field_click(self):
        tab, order, game = self.frida_buy_tab()
        game.sticky = dict(spot=None, popupHits=0, spotHits=0, fresh=0)
        self.assert_stopped(tab, order, game, "Không thấy hộp Mua")
        self.assertEqual(order, [("click", (300, 100))])
        tab, order, game = self.frida_buy_tab()
        game.spot = game.spot | {"rect": [600, 491, 42, 18]}
        self.assert_stopped(tab, order, game, "nằm ngoài ô thật")
        self.assertEqual(order, [("click", (300, 100))])

    def test_unusable_frida_stops_before_any_click_with_reason(self):
        for prepare, reason in [
                (lambda tab: setattr(self.build, "side_effect", StopProbe("bản game chưa đối chiếu hộp Mua")), "chưa đối chiếu"),
                (lambda tab: setattr(self.build, "side_effect", PermissionError("secret")), "chặn quyền"),
                (lambda tab: setattr(tab, "_frida_text_problem", "không gắn được Frida (denied)"), "không gắn được"),
                (lambda tab: setattr(tab._text_reader, "attached", False), "mất kết nối"),
                (lambda tab: setattr(tab._text_reader, "pid", 60481), "60481")]:
            tab, order, game = self.frida_buy_tab()
            prepare(tab)
            self.assert_stopped(tab, order, game, reason)
            self.assertEqual(order, [])

    def test_frida_turned_off_keeps_ocr_and_logs_reason(self):
        tab, order = self.buy_tab([[""], ["100"], ["100"]])
        self.run_buy(tab)
        self.assertEqual(order[-1], ("click", (600, 600)))
        self.assertIn("Nguồn đọc: OCR. Lý do", self.logs(tab))

    def test_stop_button_during_frida_read_unhooks(self):
        tab, order, game = self.frida_buy_tab()
        tab._stop_event.wait.side_effect = lambda seconds: game.takes >= 6
        self.assert_stopped(tab, order, game, "Đã dừng")

    def test_custom_narrow_stroke_never_counts_as_number_or_blank(self):
        tab, _ = self.buy_tab([])
        mark = quantity_frame(False)
        mark.paste("white", (44, 4, 46, 23))
        tab._grab_region.side_effect = [mark] * 8 + [mark] * 2 + [quantity_frame(False)]
        for expected in (None, 100):
            with self.assertRaisesRegex(ValueError, "Nét quá hẹp"):
                tab._qty_box_numbers(500, 500, expected=expected, allow_total=False)
        self.assertEqual(tab._qty_box_numbers(500, 500, allow_total=False), [])
        tab.ocr.recognize_image.assert_not_called()

    @patch("bag_filter_tab.window_pid", return_value=60480)
    @patch("bag_filter_tab.win32gui.SetForegroundWindow")
    @patch("bag_filter_tab.win32gui.GetForegroundWindow")
    def test_real_qty_activation_waits_and_fails_closed(self, foreground, activate, pid):
        tab, order, _ = self.frida_buy_tab()
        tab._cursorless = None
        tab.config.no_mouse_mode = tab.config.background_mode = False
        tab._check_game_window = Mock()
        args = HWND, 60480, (0, 0, 1000, 800)
        foreground.side_effect = [12, 0, HWND]
        tab._prepare_qty_foreground(*args)
        activate.assert_called_once_with(HWND)
        foreground.side_effect = None
        foreground.return_value = 12
        with self.assertRaisesRegex(ValueError, "tiền cảnh"):
            tab._prepare_qty_foreground(*args)
        with patch("bag_filter_tab.window_pid", return_value=123), self.assertRaisesRegex(ValueError, "Đổi game"):
            tab._prepare_qty_foreground(*args)
        self.assertEqual(activate.call_count, 2)
        self.assertEqual(order, [])

    @patch("bag_filter_tab.window_pid", return_value=60480)
    @patch("bag_filter_tab.win32gui.GetForegroundWindow", return_value=HWND)
    @patch("bag_filter_tab.win32gui.WindowFromPoint", return_value=HWND)
    @patch("bag_filter_tab.foreground_region_problem", return_value="bị che")
    def test_real_qty_obstructed_before_click(self, region, point, foreground, pid):
        tab, order, _ = self.frida_buy_tab()
        tab._cursorless = None
        tab.config.no_mouse_mode = tab.config.background_mode = False
        tab._get_current_buy_point.return_value = None
        with self.assertRaisesRegex(ValueError, "bị che"):
            self.run_buy(tab, confirm=False)
        self.assertEqual(order, [])
        foreground.return_value = 123
        with self.assertRaisesRegex(ValueError, "mất tiền cảnh"):
            self.run_buy(tab, confirm=False)
        self.assertEqual(order, [])

    def test_missing_or_ambiguous_frame_cannot_authorize_typing(self):
        flat = quantity_frame(False)
        flat.paste("black", (33, 2, 92, 26))
        for bad in (None, Image.new("RGB", (120, 28)), Image.new("RGB", (119, 28)), flat):
            tab, order = self.buy_tab([])
            tab._grab_region = Mock(return_value=bad)
            with self.assertRaisesRegex(ValueError, "không rõ"):
                self.run_buy(tab)
            self.assertEqual([o[0] for o in order], ["click", "click", "clear"])

    def test_no_ocr_result_on_visible_marks_never_retypes(self):
        for lines in ([], [""], ["g �"], ["SL:"], ["1", "00"]):
            tab, order = self.buy_tab([])
            tab._grab_region = Mock(side_effect=[quantity_frame(False), quantity_frame()])
            tab.ocr.recognize_image = Mock(return_value=(lines, None, 0))
            with self.assertRaisesRegex(ValueError, "không rõ"):
                self.run_buy(tab)
            self.assertEqual([o[0] for o in order], ["click", "click", "clear", "type"])
            self.assertEqual(tab.ocr.recognize_image.call_args.args[0].size, (59, 24))

    def test_popup_region_at_primary_and_secondary_dpi(self):
        tab, _ = self.buy_tab([])
        tab._game_geometry.return_value = (HWND, (170, 131, 1581, 900))
        for scale, size in ((1, (120, 28)), (0.5, (240, 56)), (1.5, (80, 19))):
            tab._dpi_scale = Mock(return_value=scale)
            tab._grab_region = Mock(return_value=quantity_frame(False).resize(size))
            self.assertEqual(tab._qty_box_numbers(897, 591), [])
            w, h = size
            tab._grab_region.assert_called_once_with((897 - w//2, 591 - h//2, w, h))
        tab.ocr.recognize_image.assert_not_called()

    def test_caret_must_disappear_before_blank(self):
        mark = quantity_frame(False)
        mark.paste("white", (40, 5, 42, 21))
        tab, _ = self.buy_tab([])
        tab._grab_region = Mock(side_effect=[mark, mark, mark, quantity_frame(False)])
        with self.assertRaisesRegex(ValueError, "không rõ"):
            tab._qty_box_numbers(500, 500)
        self.assertEqual(tab._qty_box_numbers(500, 500), [])
        tab.ocr.recognize_image.assert_not_called()

    def test_default_1_is_cleared_before_typing_100_and_buy_only_after_exact_reads(self):
        tab, order = self.buy_tab([[""], ["100"], ["100"]])
        self.run_buy(tab)
        self.assertEqual(order, [("click", (300, 100)), ("click", (500, 500)), ("clear",), ("type", "100"),
                                 ("click", (600, 600))])

    def test_quantity_one_is_also_cleared_then_typed(self):
        tab, order = self.buy_tab([[""], ["1"], ["1"]], qty=1)
        self.run_buy(tab)
        self.assertEqual([o[0] for o in order], ["click", "click", "clear", "type", "click"])
        self.assertEqual(order[3], ("type", "1"))

    def test_value_left_after_clearing_stops_before_typing(self):
        # Xóa không được hoặc game tự điền lại '1': không gõ thêm (tránh '1100'), không bấm Mua.
        tab, order = self.buy_tab([["1"], ["1"]])
        with self.assertRaisesRegex(ValueError, "vẫn đọc được \\['1'\\].*Không gõ thêm.*chưa bấm Mua"):
            self.run_buy(tab)
        self.assertEqual([o[0] for o in order], ["click", "click", "clear", "clear"])

    def test_clear_stops_early_or_finishes_budget(self):
        for reads, pairs in [([[""]], [2]), ([["12"], [""]], [2, 6])]:
            tab, order = self.buy_tab(reads + [["100"], ["100"]])
            self.run_buy(tab, confirm=False)
            self.assertEqual([c.kwargs["pairs"] for c in tab._do_clear_number.call_args_list], pairs)
            self.assertNotIn(("click", (600, 600)), order)

    def test_stop_during_second_read_never_buys(self):
        tab, order = self.buy_tab([[""], ["100"], ["100"]])
        tab._stop_event.wait.side_effect = lambda seconds: tab._grab_region.call_count >= 3
        with self.assertRaisesRegex(ValueError, "dừng"):
            self.run_buy(tab)
        self.assertNotIn(("click", (600, 600)), order)

    def test_unclear_text_cannot_pass_as_empty_or_exact(self):
        for reads in [[["?"]], [[""], ["100?"]], [[""], ["100"], ["l100"]]]:
            tab, order = self.buy_tab(reads)
            with self.assertRaisesRegex(ValueError, "không rõ"):
                self.run_buy(tab)
            self.assertNotIn(("click", (600, 600)), order)

    def test_wrong_or_unclear_quantity_never_clicks_buy(self):
        cases = {"1100 (gõ lặp)": [[""], ["1100"]], "1 (chưa nhận phím)": [[""], ["1"]],
                 "OCR không có số": [[""], ["SL:"], ["SL:"], [""], ["SL:"]], "OCR rác": [[""], ["l0O"]],
                 "hai số": [[""], ["100 1100"]], "lần 2 khác": [[""], ["100"], ["1100"]]}
        for name, readings in cases.items():
            with self.subTest(name):
                tab, order = self.buy_tab(readings)
                with self.assertRaisesRegex(ValueError, "Chưa bấm Mua"):
                    self.run_buy(tab)
                self.assertNotIn(("click", (600, 600)), order)

    def test_digit_keys_without_chars_are_retyped_as_chars_then_bought(self):
        # 21/12 22:54: game nhận 19 WM_KEYDOWN nhưng chỉ 8 WM_CHAR (Backspace); ô vẫn trống sau khi gõ '100'.
        tab, order = self.buy_tab([[""], [""], [""], [""], ["100"], ["100"]])
        self.run_buy(tab)
        self.assertEqual(order, [("click", (300, 100)), ("click", (500, 500)), ("clear",), ("type", "100"),
                                 ("click", (500, 500)), ("clear",), ("chars", "100"), ("click", (600, 600))])
        self.assertTrue(any("gõ lại bằng ký tự" in c.args[0] for c in tab._log.call_args_list))

    def test_slow_box_is_read_again_before_retyping(self):
        tab, order = self.buy_tab([[""], [""], ["100"], ["100"]])
        self.run_buy(tab)
        self.assertEqual([o[0] for o in order], ["click", "click", "clear", "type", "click"])

    def test_retype_never_buys_unless_exact(self):
        cases = {"vẫn trống": [[""], [""], [""], [""], [""]],
                 "phím trễ cộng ký tự": [[""], [""], [""], [""], ["100100"]],
                 "phím trễ trước khi xóa lại": [[""], [""], [""], ["100"]],
                 "lần 2 khác": [[""], [""], [""], [""], ["100"], ["1"]]}
        for name, readings in cases.items():
            with self.subTest(name):
                tab, order = self.buy_tab(readings)
                with self.assertRaisesRegex(ValueError, "Chưa bấm Mua|chưa bấm Mua"):
                    self.run_buy(tab)
                self.assertNotIn(("click", (600, 600)), order)
        tab, _ = self.buy_tab(cases["vẫn trống"])
        with self.assertRaisesRegex(ValueError, "không có số thay vì đúng 100. Chưa bấm Mua.*bộ gõ") as caught:
            self.run_buy(tab)
        self.assertNotIn("Nguyên Bảo", str(caught.exception))

    def test_quantity_1100_is_bought_only_when_it_is_the_wanted_amount(self):
        tab, order = self.buy_tab([[""], ["1100"], ["1100"]], qty=1100)
        self.run_buy(tab)
        self.assertEqual(order[-1], ("click", (600, 600)))

    def caret_tab(self, reads, tails):
        tab, order = self.buy_tab([[""]] + [[v] for v in reads])
        tab._grab_region = Mock(side_effect=[quantity_frame(False)] + [caret_frame(t) for t in tails])
        return tab, order

    def test_caret_after_number_is_a_correct_read_at_once(self):
        # Chủ 22/12: ô hiện '100|' bấm Mua vẫn mua đúng 100. Con trỏ không cần tắt, không chụp lại vì con trỏ.
        for reads in (["100|", "100|"], ["100|", "100"], ["100", "100I"], ["100l", "100|"]):
            with self.subTest(reads=reads):
                tab, order = self.caret_tab(reads, ["caret" if not v.isdigit() else None for v in reads])
                self.run_buy(tab)
                self.assertEqual(order[-1], ("click", (600, 600)))
                self.assertEqual(tab._grab_region.call_count, 3)  # Trống + đúng hai lần đọc.
                tab._qty_total_value.assert_not_called()
        logs = [c.args[0] for c in tab._log.call_args_list]
        self.assertTrue(any("cuối là con trỏ" in line for line in logs))

    def test_caret_shape_rule(self):
        drop = BagFilterTab._trailing_caret_drop
        field = np.asarray(caret_frame("caret").crop((33, 2, 92, 26)).convert("L"))
        self.assertGreaterEqual(drop(field), 4)
        for tail in ("one", None):
            field = np.asarray(caret_frame(tail).crop((33, 2, 92, 26)).convert("L"))
            self.assertIsNone(drop(field))

    def test_bar_that_may_be_a_digit_needs_the_total_line(self):
        # Nét cuối cao bằng chữ số (có thể ô là '1001'), hoặc OCR trả '1001': chỉ Mua khi dòng tổng xác nhận đúng 100.
        for reads, tails in ((["100|", "100|"], ["one", "one"]), (["1001", "1001"], ["caret", "caret"])):
            with self.subTest(reads=reads):
                tab, order = self.caret_tab(reads, tails)
                tab._qty_total_value = Mock(return_value=100)
                self.run_buy(tab)
                self.assertEqual(order[-1], ("click", (600, 600)))
                self.assertEqual(tab._qty_total_value.call_count, 4)  # Hai lần cho mỗi lần xác nhận.
        for totals in ([None, None], [100, 99], [1000, 1000], [1001, 1001], [0, 0], [150, 150]):
            with self.subTest(totals=totals):
                tab, order = self.caret_tab(["100|"], ["one"])
                tab._qty_total_value = Mock(side_effect=totals)
                with self.assertRaisesRegex(ValueError, "không chắc là con trỏ.*Nguyên Bảo"):
                    self.run_buy(tab)
                self.assertEqual([o[0] for o in order], ["click", "click", "clear", "type"])

    def test_wrong_digits_with_caret_still_stop(self):
        # 22/12 17:35: '10|' khi đặt 100 (mất một phím) → dừng, không gõ thêm, không Mua; dòng tổng không cứu được.
        for reads in (["10|"], ["1100|"], ["100|", "1100"], ["100|", "1001|"], ["100|", ""], ["100||"], ["100?"]):
            with self.subTest(reads=reads):
                tab, order = self.caret_tab(reads, ["caret" if v else "blank" for v in reads])
                tab._qty_total_value = Mock(return_value=100)
                with self.assertRaises(ValueError):
                    self.run_buy(tab)
                self.assertEqual([o[0] for o in order], ["click", "click", "clear", "type"])

    def test_total_unambiguous_rule(self):
        ok = BagFilterTab._qty_total_unambiguous
        self.assertTrue(ok(100, 100))
        self.assertTrue(ok(500, 100))
        self.assertFalse(ok(1000, 100))  # Giá 10 × 100 hay giá 1 × 1000: không phân biệt được.
        self.assertFalse(ok(1001, 100))
        self.assertFalse(ok(99, 100))
        self.assertFalse(ok(0, 100))

    def test_total_line_region_and_reading(self):
        tab, _ = self.buy_tab([])
        del tab._qty_total_value
        tab._game_geometry.return_value = (HWND, (170, 131, 1581, 900))
        tab._dpi_scale = Mock(return_value=1)
        for lines, value in ((["100"], 100), (["100 "], 100), (["1OO"], None), (["100", "8"], None), ([], None)):
            tab._grab_region = Mock(return_value=Image.new("RGB", (70, 18)))
            tab.ocr.recognize_image = Mock(return_value=(lines, None, 0))
            self.assertEqual(tab._qty_total_value(897, 591), value)
            tab._grab_region.assert_called_once_with((917, 615, 70, 18))
        tab._game_geometry.return_value = (HWND, (0, 0, 900, 600))
        self.assertIsNone(tab._qty_total_value(897, 591))  # Vùng ngoài client: không đọc.

    @patch.dict("os.environ", TNGH_QTY_DIAG="1")
    def test_diagnostic_only_saves_quantity_and_blocks_purchase(self):
        with tempfile.TemporaryDirectory() as folder, patch("bag_filter_tab.LOGS_DIR", Path(folder)):
            tab, order = self.buy_tab([[""], ["100"], ["100"]])
            tab.start_auto()
            tab._log.assert_called_once()
            with self.assertRaises(ValueError):
                self.run_buy(tab)
            self.assertEqual(order, [])
            self.run_buy(tab, confirm=False)
            files = list(Path(folder).glob("qty_*.png"))
            self.assertEqual(len(files), 3)
            for file in files:
                with Image.open(file) as image:
                    self.assertEqual(image.size, (120, 28))
            self.assertNotIn(("click", (600, 600)), order)

    def test_trial_entry_never_clicks_buy(self):
        tab, order = self.buy_tab([[""], ["100"], ["100"]])
        self.run_buy(tab, confirm=False)
        self.assertNotIn(("click", (600, 600)), order)
        self.assertTrue(any("KHÔNG bấm Mua" in c.args[0] for c in tab._log.call_args_list))

    def test_no_quantity_box_means_no_purchase(self):
        tab, order = self.buy_tab([], qty_point=None)
        with self.assertRaisesRegex(ValueError, "KHÔNG mua"):
            self.run_buy(tab)
        self.assertEqual(order, [])

    def test_f7_buys_once_and_does_not_buy_again_when_items_are_late(self):
        tab = make_tab(BagFilterConfig())
        tab._exit_destroy_mode = Mock()
        tab._perform_buy_batch = Mock()
        tab._count_filled_visible_slots = Mock(return_value=0)  # Đồ chưa về.
        tab._stop_event.wait = Mock(return_value=False)
        with patch("bag_filter_tab.time.perf_counter", side_effect=[0.0] + [100.0] * 10):
            self.assertEqual(tab._buy_and_wait_for_items((0, 0, 10, 10), 0), 0)
        tab._perform_buy_batch.assert_called_once_with()
        self.assertTrue(any("KHÔNG tự mua lại" in c.args[0] for c in tab._log.call_args_list))


if __name__ == "__main__":
    unittest.main()
