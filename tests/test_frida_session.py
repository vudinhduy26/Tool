import unittest
from unittest.mock import Mock, patch

import bag_filter_tab as bf
import frida_session as fs
import tooltip_text as tt
import virtual_hover as vh
from bag_config import BagFilterConfig


class Session:
    """Phiên giả như Frida thật: đóng hoặc đứt thì báo sự kiện cho mọi handler."""

    def __init__(self, script=None):
        self.is_detached, self.handlers, self.scripts, self.next_script = False, [], [], script

    def on(self, _name, handler):
        self.handlers.append(handler)

    def create_script(self, _source):
        if self.is_detached:
            raise RuntimeError("session is gone")
        script = self.next_script or Mock()
        script.exports_sync.problem.return_value = ""
        script.exports_sync.hooked.return_value = []
        script.exports_sync.stats.return_value = {}
        self.scripts.append(script)
        return script

    def drop(self, reason):
        if not self.is_detached:
            self.is_detached = True
            for handler in self.handlers:
                handler(reason, None)

    def detach(self):
        self.drop("application-requested")


class SharedCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("frida_session.free_space_mb", return_value=(300.0, 900.0)))
        self.enterContext(patch("virtual_hover.atexit.register"))
        self.pool, self.sessions, self.log, self.pid = fs.SharedSessions(), [], [], 77
        self.frida = Mock()
        self.frida.attach.side_effect = lambda _pid: self.sessions.append(Session()) or self.sessions[-1]
        shared = dict(frida_loader=lambda: self.frida, pid_of=lambda _hwnd: self.pid, describe=str, sessions=self.pool)
        self.hover = vh.VirtualHoverHook(self.log.append, client_point=lambda _hwnd, p: p, **shared)
        self.text = tt.TooltipTextReader(self.log.append, **shared)

    def run_once(self):
        self.hover.attach(5)
        self.text.attach(5)
        self.text.detach("Xong")
        self.hover.detach("Xong")


class LowMemoryTests(SharedCase):
    def test_space_is_logged_before_and_after_the_only_attach(self):
        self.run_once()
        self.run_once()
        lines = [line for line in self.log if "2 GB thấp" in line]
        self.assertEqual(len(lines), 2)
        self.assertIn("trước khi gắn vào PID=77", lines[0])
        self.assertIn("sau khi gắn", lines[1])
        self.assertFalse([line for line in self.log if "khởi động lại" in line])

    def test_space_is_logged_even_when_the_attach_fails(self):
        self.frida.attach.side_effect = RuntimeError("unable to allocate target memory")
        with self.assertRaises(vh.VirtualHoverError):
            self.hover.attach(5)
        self.assertTrue(any("trước khi gắn vào PID=77" in line for line in self.log))

    def test_warns_early_when_the_low_part_is_nearly_full(self):
        for space, warned in (((7.9, 900.0), True), ((300.0, 99.0), True), ((8.0, 100.0), False), (None, False)):
            with self.subTest(space), patch("frida_session.free_space_mb", return_value=space):
                self.assertEqual(bool(fs.low_space_warning(77)), warned)

    def test_only_the_low_part_is_counted(self):
        import os
        self.doCleanups()
        whole, low = fs.free_space_mb(os.getpid()), fs.free_space_mb(os.getpid(), fs.LOW_END)
        self.assertLessEqual(low[1], 2048)
        self.assertLessEqual(low[1], whole[1])


class SharedSessionTests(SharedCase):
    def test_many_runs_attach_once_and_leave_no_script(self):
        for _ in range(5):
            self.run_once()
        self.frida.attach.assert_called_once_with(77)
        session, = self.sessions
        self.assertEqual(len(session.scripts), 10)
        for script in session.scripts:
            script.unload.assert_called_once()
        self.assertFalse(session.is_detached)
        self.assertEqual(sum("mở phiên dùng chung cho PID=77" in line for line in self.log), 1)
        self.pool.close()
        self.assertTrue(session.is_detached)

    def test_failed_unload_closes_the_session_and_stops_the_other_user(self):
        self.hover.attach(5)
        self.text.attach(5)
        self.sessions[0].scripts[1].unload.side_effect = RuntimeError("timeout")
        self.text.detach("Xong")
        self.assertTrue(self.sessions[0].is_detached)
        self.assertFalse(self.hover.attached)
        self.run_once()
        self.assertEqual(self.frida.attach.call_count, 2)

    def test_failed_helper_script_unload_also_closes_the_session(self):
        for name in ("quantity_reader", "layout_reader"):
            with self.subTest(name):
                self.text.attach(5)
                session = self.sessions[-1]
                reader = getattr(self.text, name)(5, *(["x"] if name == "quantity_reader" else []))
                reader._script, reader._api = Mock(unload=Mock(side_effect=RuntimeError("timeout"))), Mock()
                reader.close()
                self.text.detach("Xong")
                self.assertTrue(session.is_detached)

    def test_lost_session_stops_both_users_and_is_never_reused(self):
        self.hover.attach(5)
        self.text.attach(5)
        self.sessions[0].drop("process-terminated")
        self.assertEqual((self.hover.attached, self.text.attached), (False, False))
        with self.assertRaises(vh.VirtualHoverError):
            self.hover.point(5, (1, 1))
        self.run_once()
        self.assertEqual(self.frida.attach.call_count, 2)

    def test_other_game_closes_only_the_idle_session(self):
        self.run_once()
        self.hover.attach(5)
        self.pid = 88
        self.text.attach(6)
        self.assertEqual([s.is_detached for s in self.sessions], [False, False])  # Rê ảo còn dùng PID 77.
        self.hover.attach(6)
        self.text.detach()
        self.hover.detach()
        self.pid = 99
        self.text.attach(7)
        self.assertEqual([s.is_detached for s in self.sessions], [True, True, False])

    def test_failed_attach_is_tried_once_and_leaves_nothing(self):
        self.frida.attach.side_effect = RuntimeError("unable to allocate target memory")
        for user in (self.text, self.hover):
            with self.assertRaisesRegex(vh.VirtualHoverError, "khởi động lại game"):
                user.attach(5)
        self.assertEqual(self.frida.attach.call_count, 2)
        self.assertEqual(fs.attach_hint(RuntimeError("process not found")), "")
        self.assertEqual(self.pool._entries, {})

    def test_failed_script_keeps_the_session_for_the_other_user(self):
        self.hover.attach(5)
        bad = Mock()
        bad.load.side_effect = RuntimeError("hỏng")
        self.sessions[0].next_script = bad
        with self.assertRaises(vh.VirtualHoverError):
            self.text.attach(5)
        bad.unload.assert_called_once()
        self.assertTrue(self.hover.attached)
        self.hover.detach()
        self.assertFalse(self.sessions[0].is_detached)

    def test_bag_tab_shares_one_pool(self):
        tab = object.__new__(bf.BagFilterTab)
        self.assertIs(tab._virtual_hook()._sessions, fs.SHARED)
        self.assertIs(tab._text_hook()._sessions, fs.SHARED)


class ClickSourceTests(unittest.TestCase):
    def tab(self, on):
        tab = object.__new__(bf.BagFilterTab)
        tab.config, tab._cursorless, self.logs = BagFilterConfig(frida_layout_mode=on), Mock(), []
        tab._log_from_thread, tab._input_window = self.logs.append, Mock()
        tab._layout, tab._pt = Mock(), lambda _p: (3, 4)
        tab._layout.point.return_value = tab._layout.cell_point.return_value = (7, 8)
        return tab

    def test_verified_point_is_logged_and_good_for_one_click(self):
        tab = self.tab(True)
        tab._do_click(*bf.layout_point(tab, bf.layout.SORT, (.1, .1)))
        tab._cursorless.click.assert_called_once_with((7, 8))
        self.assertIn("Click bằng vị trí Frida: nút Btn_Arrange của Túi B (7, 8) px", self.logs[-1])
        with self.assertRaisesRegex(ValueError, "không phải điểm Frida"):
            tab._do_click(7, 8)
        tab._cursorless.click.assert_called_once()

    def test_saved_point_never_clicks_or_drags_while_on(self):
        tab = self.tab(True)
        for action in (lambda: tab._do_click(3, 4), lambda: tab._do_drag(3, 4, 7, 8),
                       lambda: tab._do_drag(*bf.layout_cell(tab, "bag", 7, 8), 3, 4)):
            with self.assertRaisesRegex(ValueError, "không bấm"):
                action()
        self.assertEqual(tab._cursorless.mock_calls, [])

    def test_off_keeps_the_old_clicks(self):
        tab = self.tab(False)
        tab._do_click(*bf.layout_point(tab, bf.layout.SORT, (.1, .1)))
        tab._do_drag(1, 2, 3, 4)
        tab._cursorless.click.assert_called_once_with((3, 4))
        tab._cursorless.drag.assert_called_once_with((1, 2), (3, 4))
        self.assertEqual(self.logs, [])
        with tab._layout_session("[T]"):
            self.assertIn("vị trí đã lưu", self.logs[-1])


if __name__ == "__main__":
    unittest.main()
