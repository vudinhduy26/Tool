import tempfile
import threading
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from PIL import Image

import bag_cursorless as bc
import virtual_hover as vh
from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab, GameWindowError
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


def make_tab(config):
    tab = object.__new__(BagFilterTab)
    tab.config = config
    tab.root = Mock()
    tab.root.after.side_effect = lambda _delay, callback, *args: callback(*args)
    tab._log = Mock()
    tab._run_geometry = None
    tab._stop_event = threading.Event()
    tab._last_hover_pt = (0, 0)
    tab._expected_mouse_pos = None
    tab._last_bot_move_ts = 0.0
    return tab


class HookReconnectTests(unittest.TestCase):
    def real_hook(self):
        self.frida = FakeFrida()
        with patch("virtual_hover.atexit.register"):
            hook = vh.VirtualHoverHook(Mock(), frida_loader=lambda: self.frida, describe=lambda pid: f"PID={pid}",
                                       pid_of=lambda hwnd: 4321, client_point=lambda hwnd, p: (p[0] - 100, p[1] - 50))
        hook.attach(HWND)
        return hook

    def cursorless(self, hook):
        posts = []
        log = Mock()
        return bc.CursorlessInput(hook, HWND, log, post=lambda *a: posts.append(a), sleep=lambda _s: None), posts, log

    def test_lost_hook_is_reattached_and_the_hover_still_lands_on_the_slot(self):
        hook = self.real_hook()
        cursorless, posts, log = self.cursorless(hook)
        session = self.frida.sessions[0]
        hook._on_detached(session, "connection-terminated")  # Frida báo mất kết nối giữa chừng.
        self.assertFalse(hook.attached)
        cursorless.move((300, 200))
        self.assertTrue(hook.attached)
        self.assertEqual(len(self.frida.sessions), 2)
        self.assertEqual(posts, [(HWND, bc.WM_MOUSEMOVE, 0, bc.lparam_xy(200, 150))])
        self.assertEqual(self.frida.sessions[1].script.exports_sync.calls[-1][:4], ("set_fake", HWND, 200, 150))
        self.assertIn("Mất kết nối hook", log.call_args_list[0].args[0])

    def test_reattach_is_limited_and_failure_stops_without_posting(self):
        hook = self.real_hook()
        cursorless, posts, _ = self.cursorless(hook)
        for _ in range(bc.MAX_REATTACH):
            hook._on_detached(self.frida.sessions[-1], "connection-terminated")
            cursorless.move((300, 200))
        hook._on_detached(self.frida.sessions[-1], "connection-terminated")
        with self.assertRaises(vh.VirtualHoverError):
            cursorless.move((300, 200))
        self.assertEqual(len(posts), bc.MAX_REATTACH)

        hook2 = self.real_hook()
        cursorless2, posts2, _ = self.cursorless(hook2)
        hook2._on_detached(self.frida.sessions[-1], "process-terminated")
        hook2.attach = Mock(side_effect=vh.VirtualHoverError("game đã đóng"))
        with self.assertRaisesRegex(bc.CursorlessStepError, "gắn lại thất bại.*game đã đóng"):
            cursorless2.click((300, 200))
        self.assertEqual(posts2, [])

    def test_other_hook_errors_are_not_retried(self):
        hook = Mock(attached=True)
        hook.point.side_effect = ValueError("Điểm rê nằm ngoài client")
        cursorless, posts, _ = self.cursorless(hook)
        with self.assertRaisesRegex(ValueError, "ngoài client"):
            cursorless.move((5000, 5000))
        hook.attach.assert_not_called()
        self.assertEqual(posts, [])


class WgcStallTests(unittest.TestCase):
    def test_short_game_stall_is_waited_out(self):
        tab = make_tab(BagFilterConfig(no_mouse_mode=True))
        tab._cursorless = Mock(hwnd=HWND)
        tab._wgc = Mock()
        image = Image.new("RGB", (3, 4))
        tab._wgc.grab.side_effect = [WgcCaptureError("WGC: hết thời gian chờ frame mới")] * 3 + [image]
        with patch("bag_filter_tab.win32gui.IsWindow", return_value=True), \
                patch("bag_filter_tab.win32gui.IsIconic", return_value=False):
            self.assertIs(tab._grab_wgc((1, 2, 3, 4)), image)
        self.assertEqual(tab._wgc.grab.call_count, 4)
        stall_logs = [c.args[0] for c in tab._log.call_args_list if "chưa vẽ frame mới" in c.args[0]]
        self.assertEqual(len(stall_logs), 1)


class NoRealMouseFallbackTests(unittest.TestCase):
    def test_no_mouse_mode_never_falls_back_to_real_input_outside_a_session(self):
        tab = make_tab(BagFilterConfig(no_mouse_mode=True, bag_grid_region=(0.1, 0.1, 0.2, 0.2)))
        tab._game_geometry = Mock(return_value=(HWND, (0, 0, 1000, 800)))
        real = {name: patch(f"bag_filter_tab.{name}").start() for name in
                ("click_at", "move_to", "right_click", "drag_and_drop", "press_vk", "scroll_at",
                 "select_all_and_type_number", "background_click_screen_point")}
        self.addCleanup(patch.stopall)
        for action in (lambda: tab._do_click(10, 10), lambda: tab._do_move(10, 10), tab._do_right_click,
                       lambda: tab._do_drag(1, 1, 5, 5), lambda: tab._do_press_vk(0x0D),
                       lambda: tab._do_type_number("100"), lambda: tab._do_scroll(10, 10, -3)):
            with self.assertRaisesRegex(GameWindowError, "chỉ thao tác trong phiên hook"):
                action()
        for mock in real.values():
            mock.assert_not_called()


class FakeButtonStateTests(unittest.TestCase):
    """Game đọc nút/phím bằng GetAsyncKeyState/GetKeyState: hook phải báo đang nhấn suốt lúc DOWN→UP."""

    def record(self):
        order = []
        hook = Mock(attached=True)
        hook.point.side_effect = lambda hwnd, p: ((p[0] - 100, p[1] - 50), (p[0], p[1]))
        hook.set_key.side_effect = lambda vk, down: order.append(("key", vk, down))
        sleeps = []
        cursorless = bc.CursorlessInput(hook, HWND, Mock(), post=lambda h, m, w, l: order.append(m),
                                        sleep=lambda s: sleeps.append(s) or order.append(("sleep", s)),
                                        scan_code=lambda vk: 0x30)
        return cursorless, order

    def test_click_holds_fake_left_button_between_down_and_up(self):
        cursorless, order = self.record()
        cursorless.click((300, 200))
        self.assertEqual(order, [bc.WM_MOUSEMOVE, ("sleep", bc.SETTLE), ("key", bc.VK_LBUTTON, True),
                                 bc.WM_LBUTTONDOWN, ("sleep", bc.CLICK_HOLD / 2), bc.WM_MOUSEMOVE,
                                 ("sleep", bc.CLICK_HOLD / 2), ("key", bc.VK_LBUTTON, False), bc.WM_LBUTTONUP,
                                 ("sleep", bc.RELEASE)])
        cursorless, order = self.record()
        cursorless.right_click((300, 200))
        self.assertIn(("key", bc.VK_RBUTTON, True), order)
        self.assertLess(order.index(("key", bc.VK_RBUTTON, True)), order.index(bc.WM_RBUTTONDOWN))
        self.assertEqual(order.index(("key", bc.VK_RBUTTON, False)) + 1, order.index(bc.WM_RBUTTONUP))

    def test_drag_keeps_left_button_down_for_every_move(self):
        cursorless, order = self.record()
        cursorless.drag((100, 100), (180, 140), steps=4)
        down, up = order.index(("key", bc.VK_LBUTTON, True)), order.index(("key", bc.VK_LBUTTON, False))
        moves = [i for i, item in enumerate(order) if item == bc.WM_MOUSEMOVE]
        self.assertLess(moves[0], down)  # Rê tới ô nguồn trước khi nhấn.
        self.assertTrue(all(down < i < up for i in moves[1:]))
        self.assertEqual(order.index(bc.WM_LBUTTONUP), up + 1)  # Nhả nút giả rồi mới gửi lượt nhả.

    def test_keys_are_held_and_typed_slowly_enough_for_a_frame(self):
        cursorless, order = self.record()
        cursorless.type_number("100", (300, 200))
        digit_one = order.index(("key", ord("1"), True))
        self.assertEqual(order[digit_one + 1:digit_one + 6],
                         [bc.WM_KEYDOWN, bc.WM_CHAR, ("sleep", bc.KEY_HOLD), ("key", ord("1"), False), bc.WM_KEYUP])
        self.assertEqual(order.count(("key", ord("0"), True)), 2)

    def test_button_is_released_even_if_posting_fails(self):
        hook = Mock(attached=True)
        hook.point.return_value = ((1, 1), (1, 1))

        def post(h, m, w, l):
            if m == bc.WM_LBUTTONUP:
                raise bc.CursorlessStepError("PostMessage thất bại")

        cursorless = bc.CursorlessInput(hook, HWND, Mock(), post=post, sleep=lambda s: None)
        with self.assertRaises(bc.CursorlessStepError):
            cursorless.click((5, 5))
        self.assertEqual(hook.set_key.call_args_list[-1].args, (bc.VK_LBUTTON, False))


class ClickStyleTests(unittest.TestCase):
    def make(self, style, foreground=0):
        order = []
        hook = Mock(attached=True)
        hook.point.side_effect = lambda hwnd, p: ((p[0] - 100, p[1] - 50), (p[0], p[1]))
        clock = [100.0]
        cursorless = bc.CursorlessInput(hook, HWND, Mock(), post=lambda h, m, w, l: order.append(("post", m, w)),
                                        send=lambda h, m, w, l: order.append(("send", m, w)),
                                        sleep=lambda s: None, style=style, clock=lambda: clock[0],
                                        foreground=lambda: foreground, scan_code=lambda vk: 0x30)
        return cursorless, order, clock

    def test_activate_style_fakes_activation_before_the_press(self):
        cursorless, order, clock = self.make("activate")
        cursorless.click((300, 200))
        names = [m for _k, m, _w in order]
        activation = [bc.WM_ACTIVATEAPP, bc.WM_NCACTIVATE, bc.WM_ACTIVATE, bc.WM_SETFOCUS]
        self.assertEqual(names[1:5], activation)  # Sau lần rê tới nút, trước khi nhấn.
        self.assertEqual(names[5:7], [bc.WM_MOUSEACTIVATE, bc.WM_SETCURSOR])
        self.assertEqual(names[7], bc.WM_LBUTTONDOWN)
        self.assertEqual(order[1][2], 1)  # WM_ACTIVATEAPP(TRUE)
        self.assertEqual({k for k, _m, _w in order}, {"post"})
        order.clear()
        cursorless.click((300, 200))  # Vừa kích hoạt xong thì không gửi lại.
        self.assertNotIn(bc.WM_ACTIVATEAPP, [m for _k, m, _w in order])
        clock[0] += bc.REACTIVATE_AFTER + 0.1
        cursorless.key(0x0D, (300, 200))
        self.assertIn(bc.WM_ACTIVATEAPP, [m for _k, m, _w in order])

    def test_send_style_uses_sendmessage_and_plain_sends_no_activation(self):
        cursorless, order, _ = self.make("send")
        cursorless.click((300, 200))
        self.assertEqual({k for k, _m, _w in order}, {"send"})
        cursorless, order, _ = self.make("plain")
        cursorless.click((300, 200))
        names = [m for _k, m, _w in order]
        self.assertEqual(names, [bc.WM_MOUSEMOVE, bc.WM_LBUTTONDOWN, bc.WM_MOUSEMOVE, bc.WM_LBUTTONUP])

    def test_deactivate_restores_only_when_activated_and_game_is_not_foreground(self):
        cursorless, order, _ = self.make("activate")
        cursorless.deactivate()
        self.assertEqual(order, [])
        cursorless.click((300, 200))
        order.clear()
        cursorless.deactivate()
        self.assertEqual([m for _k, m, _w in order],
                         [bc.WM_KILLFOCUS, bc.WM_ACTIVATE, bc.WM_NCACTIVATE, bc.WM_ACTIVATEAPP])
        self.assertEqual(order[-1][2], 0)
        cursorless, order, _ = self.make("activate", foreground=HWND)
        cursorless.click((300, 200))
        order.clear()
        cursorless.deactivate()  # Game thật sự đang ở tiền cảnh: không giả mất kích hoạt.
        self.assertEqual(order, [])

    def test_unknown_style_falls_back_and_config_validates(self):
        cursorless, _, _ = self.make("lạ")
        self.assertEqual(cursorless.style, "plain")
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bag.json"
            path.write_text(json.dumps({"no_mouse_click_style": "send"}), encoding="utf-8")
            self.assertEqual(BagFilterConfig.load(path).no_mouse_click_style, "send")
            path.write_text(json.dumps({"no_mouse_click_style": "xyz"}), encoding="utf-8")
            self.assertEqual(BagFilterConfig.load(path).no_mouse_click_style, "plain")


class SortStyleProbeTests(unittest.TestCase):
    def run_probe(self, works_with):
        tab = make_tab(BagFilterConfig(no_mouse_mode=True, bag_grid_region=(0.1, 0.1, 0.2, 0.2),
                                       sort_btn_point=(0.5, 0.5)))
        tab._confirm_no_mouse = Mock(return_value=True)
        tab._game_geometry = Mock(return_value=(HWND, (0, 0, 1000, 800)))
        tab._check_coordinates = Mock()
        tab._reg = Mock(return_value=(100, 80, 200, 160))
        tab._read_bag_usage = Mock(return_value=(15, 130))
        tab._cursorless = Mock(style="activate")
        state = {"sorted": False, "msgs": {}}
        hook = Mock()
        hook.stats.side_effect = lambda: {"msgs": dict(state["msgs"]), "buttonQueries": 0}
        hook.trace_stop.return_value = {"events": [[5, "peek", 513, {"message": 513, "hwnd": HWND, "wParam": 1,
                                                                     "lParam": 0, "pt": [1, 2]}]], "calls": {}}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.logs_dir = tmp.name
        logs_patch = patch("bag_filter_tab.LOGS_DIR", Path(tmp.name))
        logs_patch.start()
        self.addCleanup(logs_patch.stop)
        tab._virtual_hook = Mock(return_value=hook)

        def click(x, y):
            state["msgs"]["peek:513"] = state["msgs"].get("peek:513", 0) + 1
            if tab._cursorless.style == works_with:
                state["sorted"] = True

        tab._do_click = Mock(side_effect=click)
        dark, bright = Image.new("RGB", (20, 20), "#101010"), Image.new("RGB", (20, 20), "#80c080")
        tab._grab_region = Mock(side_effect=lambda reg: bright if state["sorted"] else dark)
        tab._count_filled_visible_slots = Mock(side_effect=lambda *a: 14 if state["sorted"] else 15)
        tab._start_no_mouse_test = Mock(side_effect=lambda label, body: body())
        tab.sync_ui_to_config = Mock()
        tab.config.save = Mock()
        tab._test_no_mouse_sort()
        return tab, [c.args[0] for c in tab._log.call_args_list]

    def test_tries_styles_in_order_and_saves_the_first_that_sorts(self):
        tab, logs = self.run_probe("activate")
        tried = [line for line in logs if "Cách " in line and "chênh lệch" in line]
        self.assertEqual(len(tried), 2)
        self.assertIn("'PostMessage thường'", tried[0])  # Cách ít can thiệp nhất thử trước.
        self.assertIn("KHÔNG đổi", tried[0])
        self.assertIn("peek WM_LBUTTONDOWN×1", tried[0])
        self.assertIn("NHẬN click", tried[1])
        self.assertEqual(tab.config.no_mouse_click_style, "activate")
        tab.config.save.assert_called_once()

    def test_reports_when_no_style_works(self):
        tab, logs = self.run_probe("none")
        self.assertEqual(len([line for line in logs if "Cách " in line and "chênh lệch" in line]), 3)
        self.assertEqual(len([line for line in logs if "Ghi vết:" in line]), 3)
        self.assertTrue(any("peek WM_LBUTTONDOWN" in line for line in logs))
        self.assertEqual(len(list(Path(self.logs_dir).glob("trace_click_ngam_*.json"))), 3)
        self.assertIn("Cả 3 cách đều không", logs[-1])
        self.assertEqual(tab.config.no_mouse_click_style, "plain")
        tab.config.save.assert_not_called()


class TraceTests(unittest.TestCase):
    def test_format_trace_shows_order_values_and_cursor_near_button_events(self):
        trace = {"events": [
            [0, "GetCursorPos", "", [10, 10]],
            [500, "GetCursorPos", "", [1139, 609]],
            [520, "GetAsyncKeyState", 1, 0x8001],
            [521, "peek", 513, {"hwnd": HWND, "message": 513, "wParam": 1, "lParam": (522 << 16) | 1026,
                                "pt": [1139, 609]}],
            [522, "ScreenToClient", "", [[1139, 609], [1026, 522]]],
            [5000, "ScreenToClient", "", [[1, 1], [0, 0]]],
            [640, "GetAsyncKeyState", 1, 0],
        ], "calls": {"GetAsyncKeyState": 300, "PeekMessageW": 900}}
        lines = vh.format_trace(trace)
        self.assertIn("GetAsyncKeyState×300", lines[0])
        self.assertEqual(lines[1], "  +520ms GetAsyncKeyState(nút trái)=0x8001 | GetCursorPos=(1139, 609)")
        self.assertIn("peek WM_LBUTTONDOWN", lines[2])
        self.assertIn("lParam=(1026, 522) pt=(1139, 609)", lines[2])
        self.assertIn("ScreenToClient (1139, 609) → (1026, 522)", lines[3])
        self.assertFalse(any("(1, 1)" in line for line in lines))  # Xa sự kiện nút: không in.

    def test_record_real_mouse_only_traces_without_faking(self):
        tab = make_tab(BagFilterConfig(no_mouse_mode=True, sort_btn_point=(0.5, 0.5)))
        tab._confirm_no_mouse = Mock(return_value=True)
        tab._game_geometry = Mock(return_value=(HWND, (0, 0, 1000, 800)))
        tab._check_game_window = Mock()
        tab._pt = Mock(return_value=(500, 400))
        tab.sync_ui_to_config = Mock()
        tab._running = False
        hook = Mock()
        hook.trace_stop.return_value = {"events": [[100, "GetAsyncKeyState", 1, 0x8000]], "calls": {}}
        tab._virtual_hook = Mock(return_value=hook)
        tab._stop_event.wait = Mock(return_value=False)
        with tempfile.TemporaryDirectory() as tmp, patch("bag_filter_tab.LOGS_DIR", Path(tmp)),                 patch("bag_filter_tab.threading.Thread", side_effect=lambda target, daemon: Mock(start=target)):
            tab._record_real_mouse()
            self.assertEqual(len(list(Path(tmp).glob("trace_chuot_that_*.json"))), 1)
        hook.attach.assert_called_once_with(HWND)
        hook.set_target.assert_called_once_with(HWND)
        hook.set_fake.assert_not_called()
        hook.point.assert_not_called()
        hook.detach.assert_called_once()
        logs = [c.args[0] for c in tab._log.call_args_list]
        self.assertTrue(any("(500, 400)" in line for line in logs))
        self.assertTrue(any("GetAsyncKeyState(nút trái)=0x8000" in line for line in logs))
        self.assertFalse(tab._session_lock.locked())


if __name__ == "__main__":
    unittest.main()
