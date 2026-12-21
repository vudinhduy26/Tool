import json
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from PIL import Image

import bag_cursorless as bc
import virtual_hover as vh
from bag_config import BagFilterConfig, compute_grid_centers
from bag_filter_tab import NO_MOUSE_DIALOG_HINT, WGC_STALL_RETRIES, BagFilterTab, GameWindowError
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
        self.assertEqual(posts, [(HWND, bc.WM_KEYDOWN, bc.VK_RETURN, 0x001C0001), (HWND, bc.WM_CHAR, 13, 0x001C0001),
                                 (HWND, bc.WM_KEYUP, bc.VK_RETURN, 0xC01C0001)])
        posts.clear()
        cursorless.key(ord("B"), (300, 200))
        self.assertEqual([(m, w) for _h, m, w, _l in posts],
                         [(bc.WM_KEYDOWN, ord("B")), (bc.WM_CHAR, ord("b")), (bc.WM_KEYUP, ord("B"))])

    def test_type_number_clears_then_types_digits(self):
        cursorless, posts, _, _ = recorder()
        cursorless.type_number("120", (300, 200))
        chars = [w for _h, m, w, _l in posts if m == bc.WM_CHAR]
        self.assertEqual(chars, [8] * 5 + [ord("1"), ord("2"), ord("0")])
        self.assertEqual(sum(1 for _h, m, w, _l in posts if m == bc.WM_KEYDOWN and w == bc.VK_DELETE), 5)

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
        self.hook.attach.side_effect = vh.VirtualHoverError("bị chặn")
        with self.assertRaisesRegex(ValueError, "chưa thao tác gì.*bị chặn"):
            with self.tab._cursorless_session("[Test]"):
                self.fail("không được chạy thân phiên")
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
        c = tab.config = BagFilterConfig(no_mouse_mode=True, auto_arrange_windows=False)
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
        tab._count_filled_visible_slots.side_effect = lambda *args: sum(1 for item in bag[:35] if item is not None)
        tab._read_bag_usage.side_effect = lambda reg: (sum(1 for item in bag if item is not None), 130)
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


class BuyQuantityTests(unittest.TestCase):
    def test_buy_is_not_confirmed_when_quantity_reads_wrong(self):
        tab = make_tab(BagFilterConfig(buy_qty_value=100))
        tab._game_geometry = Mock(return_value=(HWND, (0, 0, 1000, 800)))
        tab._grab_region = Mock(return_value=Image.new("RGB", (120, 28)))
        tab.ocr = Mock()
        tab.ocr.recognize_image.return_value = (["1"], None, 0)
        with self.assertRaisesRegex(ValueError, "Chưa bấm Mua"):
            tab._verify_buy_qty(500, 400, 100)
        tab._grab_region.assert_called_once_with((440, 386, 120, 28))
        tab.ocr.recognize_image.return_value = (["SL: 100"], None, 0)
        tab._verify_buy_qty(500, 400, 100)

    def test_perform_buy_checks_quantity_before_clicking_buy(self):
        tab = make_tab(BagFilterConfig(buy_qty_point=(0.5, 0.5), buy_confirm_point=(0.6, 0.6), buy_qty_value=100))
        tab._cursorless = Mock()
        tab._get_current_buy_point = Mock(return_value=None)
        tab._pt = Mock(side_effect=lambda p: (int(p[0] * 1000), int(p[1] * 1000)))
        clicks = []
        tab._do_click = Mock(side_effect=lambda x, y: clicks.append((x, y)))
        tab._do_type_number = Mock()
        tab._verify_buy_qty = Mock(side_effect=ValueError("sai số lượng"))
        with patch("bag_filter_tab.time.sleep"), self.assertRaises(ValueError):
            tab._perform_buy_batch()
        self.assertEqual(clicks, [(500, 500)])


if __name__ == "__main__":
    unittest.main()
