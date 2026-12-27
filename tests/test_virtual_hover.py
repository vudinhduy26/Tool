import json
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import virtual_hover as vh
from app import WEAPON_HOVER_LABELS, AutoTayLuyenApp
from config import AppConfig
from weapon_scan import WeaponReading


class FakeApi:
    def __init__(self):
        self.calls = []
        self.hits = 0

    def set_fake(self, hwnd, x, y, ttl):
        self.calls.append(("set_fake", hwnd, x, y, ttl))
        self.hits += 1
        return [1000 + x, 2000 + y]

    def set_key(self, vk, down):
        self.calls.append(("set_key", vk, down))
        return True

    def clear(self):
        self.calls.append(("clear",))
        return True

    def stats(self):
        return {"hits": self.hits, "last": [1000, 2000], "errors": 0, "lastError": ""}


class FakeScript:
    def __init__(self, fail_load=False):
        self.exports_sync = FakeApi()
        self.fail_load = fail_load
        self.source = None
        self.loaded = self.unloaded = False
        self.handlers = {}

    def on(self, signal, handler):
        self.handlers[signal] = handler

    def load(self):
        if self.fail_load:
            raise RuntimeError("access denied")
        self.loaded = True

    def unload(self):
        self.unloaded = True


class FakeSession:
    def __init__(self, script):
        self.script = script
        self.detached = False
        self.handlers = {}

    def create_script(self, source):
        self.script.source = source
        return self.script

    def on(self, signal, handler):
        self.handlers[signal] = handler

    def detach(self):
        self.detached = True


class FakeFrida:
    def __init__(self, fail_load=False):
        self.sessions = []
        self.fail_load = fail_load

    def attach(self, pid):
        session = FakeSession(FakeScript(self.fail_load))
        session.pid = pid
        self.sessions.append(session)
        return session


def make_hook(frida=None, pid=4321, **kwargs):
    logs = []
    frida = frida or FakeFrida()
    with patch("virtual_hover.atexit.register") as register:
        hook = vh.VirtualHoverHook(
            logs.append, frida_loader=lambda: frida,
            client_point=kwargs.pop("client_point", lambda hwnd, point: (point[0] - 100, point[1] - 50)),
            send_move=kwargs.pop("send_move", lambda hwnd, point: (hwnd, (point[0] - 100, point[1] - 50))),
            describe=lambda p: f"PID={p} (xajh.exe, 32-bit)", pid_of=lambda hwnd: pid, **kwargs,
        )
    register.assert_called_once_with(hook.detach, "Tool thoát.")
    return hook, frida, logs


class VirtualHoverHookTests(unittest.TestCase):
    def test_attach_logs_pid_and_hooked_functions(self):
        hook, frida, logs = make_hook()
        message = hook.attach(77)
        session = frida.sessions[0]
        self.assertTrue(hook.attached)
        self.assertEqual((session.pid, hook.pid), (4321, 4321))
        self.assertIs(session.script.source, vh.AGENT_SOURCE)
        self.assertTrue(session.script.loaded)
        self.assertIn("PID=4321", message)
        for name in vh.HOOKED_FUNCTIONS:
            self.assertIn(name, message)
        self.assertEqual(logs, [message])
        self.assertIn("detached", session.handlers)

    def test_reattach_same_process_reuses_session_and_new_process_replaces_it(self):
        pids = iter((10, 10, 20))
        hook, frida, logs = make_hook()
        hook._pid_of = lambda hwnd: next(pids)
        hook.attach(1)
        hook.attach(1)
        self.assertEqual(len(frida.sessions), 1)
        hook.attach(2)
        self.assertEqual(len(frida.sessions), 2)
        self.assertTrue(frida.sessions[0].detached and frida.sessions[0].script.unloaded)
        self.assertEqual(hook.pid, 20)
        self.assertTrue(any("Đổi cửa sổ game" in line for line in logs))

    def test_point_converts_screen_to_game_client_and_sets_ttl(self):
        hook, frida, _ = make_hook(ttl_ms=5000)
        hook.attach(77)
        client, fake = hook.point(77, (640, 450))
        self.assertEqual(client, (540, 400))
        self.assertEqual(fake, (1540, 2400))
        self.assertEqual(frida.sessions[0].script.exports_sync.calls, [("set_fake", 77, 540, 400, 5000)])

    def test_hover_sets_fake_then_sends_move_and_reports_coordinates(self):
        order = []
        hook, frida, _ = make_hook(send_move=lambda hwnd, point: order.append("move") or (hwnd, (5, 6)))
        hook.attach(77)
        api = frida.sessions[0].script.exports_sync
        original = api.set_fake
        api.set_fake = lambda *args: order.append("fake") or original(*args)
        message = hook.hover(77, (640, 450))
        self.assertEqual(order, ["fake", "move"])
        self.assertIn("client game=(540, 400)", message)
        self.assertIn("GetCursorPos trả=(1540, 2400)", message)
        self.assertIn("WM_MOUSEMOVE HWND=77 client=(5, 6)", message)

    def test_point_requires_attached_hook_and_same_window(self):
        hook, _, _ = make_hook()
        with self.assertRaisesRegex(vh.VirtualHoverError, "chưa gắn"):
            hook.point(77, (640, 450))
        hook.attach(77)
        with self.assertRaisesRegex(vh.VirtualHoverError, "HWND=77"):
            hook.point(78, (640, 450))

    def test_release_turns_fake_off_but_keeps_hook(self):
        hook, frida, _ = make_hook()
        hook.release()  # Chưa gắn: không làm gì.
        hook.attach(77)
        hook.release()
        self.assertTrue(hook.attached)
        self.assertEqual(frida.sessions[0].script.exports_sync.calls, [("clear",)])

    def test_detach_clears_unloads_and_is_idempotent(self):
        hook, frida, logs = make_hook()
        self.assertEqual(hook.detach("chưa gắn"), "")
        hook.attach(77)
        hook.point(77, (640, 450))
        message = hook.detach("Dừng tool.")
        session = frida.sessions[0]
        self.assertEqual(session.script.exports_sync.calls[-1], ("clear",))
        self.assertTrue(session.script.unloaded and session.detached)
        self.assertFalse(hook.attached)
        self.assertIsNone(hook.pid)
        self.assertIn("PID=4321 (Dừng tool.)", message)
        self.assertIn("GetCursorPos giả 1 lần", message)
        self.assertEqual(hook.detach("lần hai"), "")
        self.assertEqual(logs[-1], message)

    def test_detach_reports_problems_but_still_forgets_session(self):
        hook, frida, _ = make_hook()
        hook.attach(77)
        session = frida.sessions[0]
        session.script.unload = Mock(side_effect=RuntimeError("script destroyed"))
        session.detach = Mock(side_effect=RuntimeError("gone"))
        message = hook.detach("Đóng tool.")
        self.assertIn("gỡ script: script destroyed", message)
        self.assertIn("tách phiên: gone", message)
        self.assertFalse(hook.attached)

    def test_attach_failure_cleans_up_and_explains(self):
        hook, frida, logs = make_hook(FakeFrida(fail_load=True))
        with self.assertRaisesRegex(vh.VirtualHoverError, "PID=4321.*access denied.*thiếu quyền Admin"):
            hook.attach(77)
        self.assertFalse(hook.attached)
        self.assertTrue(frida.sessions[0].detached)
        self.assertEqual(logs, [])

    def test_missing_frida_gives_install_hint(self):
        with patch.dict("sys.modules", {"frida": None}):
            with self.assertRaisesRegex(vh.VirtualHoverError, "requirements-hook.txt"):
                vh.load_frida()
            self.assertIn("Chưa cài Frida", vh.frida_problem())

    def test_game_exit_detaches_and_ignores_stale_sessions(self):
        hook, frida, logs = make_hook()
        hook.attach(77)
        first = frida.sessions[0]
        hook.detach("Dừng tool.")
        first.handlers["detached"]("application-requested", None)
        self.assertFalse(any("mất kết nối" in line for line in logs))
        hook.attach(77)
        frida.sessions[1].handlers["detached"]("process-terminated", None)
        self.assertFalse(hook.attached)
        self.assertIn("mất kết nối hook với PID=4321 (process-terminated)", logs[-1])

    def test_agent_only_overrides_after_real_call_and_expires(self):
        source = vh.AGENT_SOURCE
        for name in ("GetCursorPos", "GetActiveWindow", "GetFocus", "ClientToScreen"):
            self.assertIn(f"'{name}'", source)
        self.assertIn("onLeave", source)
        self.assertIn("Date.now() > state.expires", source)
        self.assertIn("Process.arch === 'ia32' ? 'stdcall'", source)
        self.assertNotIn("Interceptor.replace", source)


class VirtualHoverConfigTests(unittest.TestCase):
    def test_virtual_mode_is_saved_but_never_the_default(self):
        self.assertEqual(AppConfig().effective_weapon_hover_mode, "background")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            path.write_text(json.dumps({"weapon_hover_mode": "quick_restore"}), encoding="utf-8")
            cfg = AppConfig.load(path)
            with patch.dict("os.environ", {"LOCALAPPDATA": folder}):
                cfg.save_weapon_hover_mode("virtual", path)
                self.assertEqual(AppConfig.load(path).effective_weapon_hover_mode, "virtual")
                cfg.save_weapon_hover_mode("quick_restore", path)
            self.assertEqual(AppConfig.load(path).effective_weapon_hover_mode, "quick_restore")
        self.assertEqual(WEAPON_HOVER_LABELS["virtual"], "Rê ảo (hook, thử nghiệm)")
        self.assertEqual(WEAPON_HOVER_LABELS["background"], "Rê ngầm")


class VirtualHoverAppTests(unittest.TestCase):
    def setUp(self):
        self.app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
        self.app.root = Mock()
        self.app.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        self.app._log = Mock()
        self.app._set_status = Mock()
        self.app._restore_weapon_ui = Mock()
        self.app._virtual_hover = Mock()
        self.app._virtual_hover.hover.return_value = "Rê ảo: ..."
        self.app._virtual_hover.point.return_value = ((1, 2), (300, 400))
        self.app.var_weapon_hover_mode = Mock()
        self.app.config = AppConfig(weapon_hover_mode="quick_restore")
        self.app.config.save_weapon_hover_mode = Mock(side_effect=self._save_mode)
        self.target = (123, (-500, 0, 600, 400), (-490, 10, 120, 120), (-480, 20))

    def _save_mode(self, mode):
        self.app.config.weapon_hover_mode = mode

    def test_selecting_virtual_needs_frida_and_confirmation(self):
        self.app.var_weapon_hover_mode.get.return_value = WEAPON_HOVER_LABELS["virtual"]
        with patch("app.frida_problem", return_value="Chưa cài Frida."), patch("app.messagebox") as box:
            self.app._save_weapon_hover_mode()
        box.askokcancel.assert_not_called()
        box.showerror.assert_called_once()
        self.app.var_weapon_hover_mode.set.assert_called_with(WEAPON_HOVER_LABELS["quick_restore"])
        self.assertEqual(self.app.config.weapon_hover_mode, "quick_restore")

        with patch("app.frida_problem", return_value=""), patch("app.messagebox") as box:
            box.askokcancel.return_value = False
            self.app._save_weapon_hover_mode()
            self.assertEqual(box.askokcancel.call_args.kwargs["default"], "cancel")
            self.assertIn("Perfect Protector", box.askokcancel.call_args.args[1])
        self.assertEqual(self.app.config.weapon_hover_mode, "quick_restore")

        with patch("app.frida_problem", return_value=""), patch("app.messagebox") as box:
            box.askokcancel.return_value = True
            self.app._save_weapon_hover_mode()
        self.assertEqual(self.app.config.weapon_hover_mode, "virtual")
        self.app._virtual_hover.attach.assert_not_called()

    def test_leaving_virtual_mode_detaches_hook(self):
        self.app.config.weapon_hover_mode = "virtual"
        self.app.var_weapon_hover_mode.get.return_value = WEAPON_HOVER_LABELS["foreground"]
        self.app._save_weapon_hover_mode()
        self.app._virtual_hover.detach.assert_called_once_with("Tắt chế độ Rê ảo.")
        self.assertEqual(self.app.config.weapon_hover_mode, "foreground")

    def test_attach_failure_keeps_the_chosen_mode_and_saves_nothing(self):
        self.app.config.weapon_hover_mode = "virtual"
        self.app._virtual_hover.attach.side_effect = vh.VirtualHoverError("Gắn hook thất bại: bị chặn")
        with patch("app.messagebox") as box:
            self.assertFalse(self.app._attach_virtual_hover(123, "[F9]"))
        box.showerror.assert_called_once()
        self.assertEqual(self.app.config.weapon_hover_mode, "virtual")
        self.app.config.save_weapon_hover_mode.assert_not_called()
        self.app.var_weapon_hover_mode.set.assert_not_called()
        self.app._log.assert_any_call("[F9] Gắn hook thất bại: bị chặn")

    def test_low_memory_says_restart_the_game_and_the_next_f9_still_uses_virtual(self):
        self.app.config.weapon_hover_mode = "virtual"
        frida = FakeFrida()
        frida.attach = Mock(side_effect=RuntimeError("unable to allocate target memory"))
        self.app._virtual_hover = make_hook(frida)[0]
        for label, action in (("[F9]", "bấm F9"), ("[Test rê ảo]", "bấm thử lại")):
            with patch("app.messagebox") as box:
                self.assertFalse(self.app._attach_virtual_hover(77, label))
            shown = box.showerror.call_args.args[1]
            self.assertIn(f"khởi động lại game, chọn lại PID rồi {action}.", shown)
            self.assertNotIn("RuntimeError", shown)
            self.assertNotIn("quyền Admin", shown)
        self.assertTrue(any("unable to allocate target memory" in c.args[0] for c in self.app._log.call_args_list))
        self.assertEqual(self.app.config.weapon_hover_mode, "virtual")
        self.app.config.save_weapon_hover_mode.assert_not_called()

    def start_f9(self, fast, mode):
        cfg = AppConfig(weapon_fast=fast, weapon_hover_mode=mode)
        app = self.app
        app._running = app._weapon_testing = False
        app._worker_thread = None
        app._offer_first_hover_mode = Mock()
        app._weapon_config_snapshot = Mock(return_value=cfg)
        # Điểm dừng ngay sau các bước kiểm tra: tới đây nghĩa là F9 được phép chạy.
        app._weapon_configured_hwnd = Mock(side_effect=ValueError("tới bước chọn cửa sổ"))
        with patch("app.messagebox") as box, patch("app.skill_filter_error", return_value=""), \
                patch("app.weapon_skill_rule_warning", return_value=""):
            app.start_auto()
        self.assertFalse(app._running)
        return box.showwarning.call_args.args

    def test_f9_with_fast_mode_needs_virtual_hover(self):
        for mode in ("background", "quick_restore", "foreground"):
            title, text = self.start_f9(True, mode)
            self.assertEqual(title, "Tẩy nhanh cần Rê ảo")
            self.assertIn(WEAPON_HOVER_LABELS[mode], text)
            self.assertIn(f"chọn '{WEAPON_HOVER_LABELS['virtual']}'", text)
            self.assertIn("bấm F9 lại", text)
            self.app._weapon_configured_hwnd.assert_not_called()
        for fast, mode in ((True, "virtual"), (False, "background")):
            self.assertIn("tới bước chọn cửa sổ", self.start_f9(fast, mode)[1])
        self.app.config.save_weapon_hover_mode.assert_not_called()

    def test_background_click_moves_fake_cursor_to_button_first(self):
        image = Image.new("RGB", (120, 120), "#142a48")
        draw = ImageDraw.Draw(image)
        for y in range(12, 102, 15):
            draw.rectangle((20, y, 80, y + 5), fill="#22e022")
        reading = WeaponReading(image, image, [], None)
        self.app._click_count = 0
        self.app._post_weapon_run = Mock()
        self.app._check_weapon_view = Mock()
        self.app._evaluate_weapon = Mock(return_value=SimpleNamespace(issue="", is_match=False))
        self.app._scan_weapon = Mock(return_value=reading)
        wgc = Mock()
        wgc.grab.return_value = image
        order = []
        self.app._virtual_hover.point.side_effect = lambda *args: order.append(("fake", args)) or ((1, 2), (3, 4))
        cfg = AppConfig(weapon_capture_mode="wgc", weapon_hover_mode="virtual", click_point=(-100, 200), max_clicks=1)
        with patch("app.weapon_background_click", side_effect=lambda *args: order.append(("click", args)) or "ok"):
            self.app._auto_loop(cfg, self.target, Event(), wgc=wgc)
        self.assertEqual(order, [("fake", (123, (-100, 200))), ("click", (123, -100, 200))])

        order.clear()
        cfg.click_mode = "sendinput"
        with patch("app.click_at", side_effect=lambda *args, **kwargs: order.append("real click")):
            self.app._click_count = 0
            self.app._auto_loop(cfg, self.target, Event(), wgc=wgc)
        self.app._virtual_hover.release.assert_called_once_with()
        self.assertEqual(order, ["real click"])

    def test_stop_and_close_detach_hook(self):
        self.app._running = True
        self.app._stop_event = Event()
        self.app.btn_start = Mock()
        self.app.btn_stop = Mock()
        self.app.stop_auto("F10")
        self.app._virtual_hover.detach.assert_called_once_with("Dừng tool.")

        self.app._virtual_hover.detach.reset_mock()
        self.app._weapon_test_stop = Event()
        self.app.bag_tab = self.app.tulinh_tab = Mock()
        self.app._sync_ui_to_config = Mock()
        self.app._hotkey_listener = None
        self.app._on_close()
        self.app._virtual_hover.detach.assert_called_once_with("Đóng tool.")
        self.app.root.destroy.assert_called_once_with()

    def test_virtual_test_attaches_scans_once_without_click_and_detaches(self):
        cfg = AppConfig(weapon_capture_mode="wgc", weapon_hover_mode="background")
        reading = WeaponReading(Image.new("RGB", (10, 10)), Image.new("RGB", (10, 10)), [], None)
        self.app._running = self.app._weapon_testing = False
        self.app._weapon_test_stop = Event()
        self.app.bag_tab = self.app.tulinh_tab = SimpleNamespace(is_running=False)
        self.app._weapon_config_snapshot = Mock(return_value=cfg)
        self.app._weapon_configured_hwnd = Mock(return_value=123)
        self.app._wait_for_weapon_game = Mock(return_value=self.target)
        self.app._check_weapon_view = Mock()
        self.app._update_weapon_preview = Mock()
        self.app._evaluate_weapon = Mock(return_value=SimpleNamespace(issue="", summary="Đủ 5 OPT"))
        session = Mock()
        session.__enter__ = Mock(return_value=Mock())
        session.__exit__ = Mock(return_value=False)
        self.app._weapon_capture_session = Mock(return_value=session)
        self.app._test_background_weapon_hover = Mock()
        self.app._scan_weapon = Mock(return_value=reading)
        self.app.btn_test_virtual_hover = Mock()
        self.app._start_weapon_worker = Mock(side_effect=lambda cfg, hwnd, stop, worker: worker())
        with patch("app.frida_problem", return_value=""), patch("app.weapon_background_click") as bg_click, \
                patch("app.click_at") as click:
            self.app._test_ocr(virtual_hover=True)
        scan_cfg = self.app._scan_weapon.call_args.args[0]
        self.assertEqual(scan_cfg.effective_weapon_hover_mode, "virtual")
        self.assertEqual(cfg.effective_weapon_hover_mode, "background")
        self.app._scan_weapon.assert_called_once()
        self.app._test_background_weapon_hover.assert_not_called()
        bg_click.assert_not_called()
        click.assert_not_called()
        self.app._virtual_hover.attach.assert_called_once_with(123)
        self.app._virtual_hover.detach.assert_called_once_with("Xong Test rê ảo.")
        self.assertFalse(self.app._weapon_testing)
        self.assertEqual([entry.args for entry in self.app.btn_test_virtual_hover.state.call_args_list],
                         [(["disabled"],), (["!disabled"],)])

    def test_virtual_test_attach_failure_does_not_scan(self):
        cfg = AppConfig(weapon_capture_mode="wgc")
        self.app._running = self.app._weapon_testing = False
        self.app._weapon_test_stop = Event()
        self.app.bag_tab = self.app.tulinh_tab = SimpleNamespace(is_running=False)
        self.app._weapon_config_snapshot = Mock(return_value=cfg)
        self.app._weapon_configured_hwnd = Mock(return_value=123)
        self.app._wait_for_weapon_game = Mock()
        self.app._scan_weapon = Mock()
        self.app.btn_test_virtual_hover = Mock()
        self.app._virtual_hover.attach.side_effect = vh.VirtualHoverError("bị chặn")
        self.app._start_weapon_worker = Mock(side_effect=lambda cfg, hwnd, stop, worker: worker())
        with patch("app.frida_problem", return_value=""), patch("app.messagebox"):
            self.app._test_ocr(virtual_hover=True)
        self.app._wait_for_weapon_game.assert_not_called()
        self.app._scan_weapon.assert_not_called()
        self.app._log.assert_any_call("[Test rê ảo] Gắn Rê ảo thất bại; không rê, không chụp.")
        self.assertFalse(self.app._weapon_testing)


if __name__ == "__main__":
    unittest.main()
