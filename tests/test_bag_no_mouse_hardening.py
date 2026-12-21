import threading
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


if __name__ == "__main__":
    unittest.main()
