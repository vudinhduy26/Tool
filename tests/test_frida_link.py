import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import bag_cursorless as bc
import frida_link as fl
import probe_layout as probe
from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab
from layout_fakes import BUILD, FakeLayoutGame, Scene
from quantity_source import StopProbe


class TransportError(Exception):
    pass


class ProcessNotRespondingError(Exception):
    pass


class InvalidOperationError(Exception):
    pass


LOW = "unable to allocate target memory"


class Session:
    """Phiên giả: detach báo sự kiện như Frida thật."""

    def __init__(self, game=None, fail=None):
        self.game, self.fail, self.is_detached, self.handler = game, fail, False, None

    def on(self, _name, handler):
        self.handler = handler

    def create_script(self, source):
        return self.game.create_script(source)

    def drop(self, reason):
        self.is_detached = True
        self.handler(reason, None)

    def detach(self):
        if self.fail:
            raise self.fail
        if not self.is_detached:
            self.drop("application-requested")


class LinkCase(unittest.TestCase):
    def link(self, *outcomes, **kwargs):
        self.frida = Mock()
        self.frida.attach.side_effect = list(outcomes)
        self.enterContext(patch("frida_link.load_frida", return_value=self.frida))
        self.enterContext(patch("frida_link.free_space_mb", return_value=(24.0, 90.0)))
        self.rows, self.waits, self.said = [], [], []
        return fl.FridaLink(77, self.rows.append, wait=self.waits.append, say=self.said.append, **kwargs)


class FridaLinkTests(LinkCase):
    def test_low_memory_is_retried_then_works(self):
        check = Mock()
        link = self.link(TransportError(LOW), TransportError(LOW), Session(), check=check)
        with link:
            pass
        self.assertEqual((self.waits, check.call_count, link.status()), ([3, 6], 2, "Hook đã gỡ."))
        self.assertIn({"error": f"TransportError: {LOW}", "at": "attach", "attempt": 1},
                      [{k: v for k, v in r.items() if k != "ms"} for r in self.rows])
        self.assertEqual([r["free_mb"] for r in self.rows if r.get("step") == "attach"], [(24.0, 90.0)] * 3)

    def test_retry_is_bounded_and_says_nothing_was_hooked(self):
        link = self.link(*[TransportError(LOW)] * 9)
        with self.assertRaises(TransportError), link:
            self.fail("chưa gắn mà vẫn chạy")
        self.assertEqual((self.frida.attach.call_count, self.waits), (4, [3, 6, 10]))
        self.assertIn("chưa đặt hook nào", link.status())

    def test_not_responding_is_retried_only_after_low_memory(self):
        refused = ProcessNotRespondingError("refused to load frida-agent")
        link = self.link(TransportError(LOW), refused, Session())
        with link:
            pass
        self.assertEqual((self.waits, link.status()), ([3, 6], "Hook đã gỡ."))
        link = self.link(refused, Session())
        with self.assertRaises(ProcessNotRespondingError), link:
            pass
        self.assertEqual((self.waits, link.low_memory), ([], False))

    def test_other_attach_errors_are_not_retried(self):
        for error in (TransportError("the connection is closed"), PermissionError("denied"), RuntimeError(LOW),
                      InvalidOperationError("refused to load frida-agent")):
            link = self.link(error, Session())
            with self.assertRaises(type(error)), link:
                pass
            self.assertEqual((self.frida.attach.call_count, self.waits), (1, []))

    def test_changed_window_stops_the_retry(self):
        link = self.link(TransportError(LOW), Session(), check=Mock(side_effect=StopProbe("PID cửa sổ đã đổi")))
        with self.assertRaisesRegex(StopProbe, "đã đổi"), link:
            pass
        self.assertEqual(self.frida.attach.call_count, 1)

    def test_status_is_only_clean_when_the_session_really_closed(self):
        for reason, fail, expected in ((None, None, "Hook đã gỡ."), ("process-terminated", None, "Game đã đóng"),
                                       ("connection-terminated", None, "KHÔNG xác nhận.*connection-terminated"),
                                       (None, TransportError("đứt"), "KHÔNG xác nhận.*TransportError: đứt")):
            with self.subTest(reason=reason, fail=fail):
                session = Session(fail=fail)
                link = self.link(session)
                with self.assertRaises(InvalidOperationError), link:
                    link.trace({"step": "rpc snapshot"})
                    if reason:
                        session.drop(reason)
                    raise InvalidOperationError("script has been destroyed")
                self.assertRegex(link.status(), expected)
                errors = [r for r in self.rows if "error" in r]
                self.assertEqual((errors[0]["at"], errors[0]["error"]),
                                 ("rpc snapshot", "InvalidOperationError: script has been destroyed"))
                if reason:
                    self.assertIn({"detached": reason, "crash": None, "expected": False}, self.rows)

    def test_status_before_exit_never_claims_clean(self):
        link = self.link(Session())
        link.__enter__()
        self.assertIn("KHÔNG xác nhận", link.status())
        link.close()

    def test_largest_free_block_of_own_process(self):
        largest, total = fl.free_space_mb(os.getpid())
        self.assertTrue(0 < largest <= total)
        self.assertIsNone(fl.free_space_mb(3))

    def test_home_folder_is_not_logged(self):
        self.assertNotIn(str(Path.home()), fl.describe_error(ValueError(f"{Path.home()}\\x")))


class ProbeFailureTests(LinkCase):
    def run_main(self, *outcomes):
        """main() thật; chỉ game, Frida và ảnh chụp là giả. Trả (mã thoát, chữ in ra, các dòng log)."""
        self.link(*outcomes)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        scene = Scene()
        for target, value in {
            "choose": Mock(return_value=(77, 5, scene.pos, BUILD)), "LOG_DIR": folder, "verify": Mock(),
            "get_physical_client_rect": Mock(return_value=(*scene.pos.origin, *scene.pos.size)),
            "capture": Mock(side_effect=lambda _h, c: (probe.Image.new("RGB", c[2:]), "ảnh")),
        }.items():
            self.enterContext(patch.object(probe, target, value))
        self.enterContext(patch("frida_link.time.sleep"))
        self.enterContext(patch.object(fl.FridaLink.__init__, "__kwdefaults__",
                                       fl.FridaLink.__init__.__kwdefaults__ | {"wait": lambda _s: None}))
        self.enterContext(patch("layout_source.verify"))
        self.enterContext(patch("layout_source.hashlib.sha256")).return_value.hexdigest.return_value = BUILD
        self.enterContext(patch("probe_layout.time.sleep"))
        with patch("sys.argv", ["probe"]), patch("sys.stdout", new_callable=io.StringIO) as out:
            code = probe.main()
        rows = [json.loads(line) for line in next(folder.glob("*.jsonl")).read_text(encoding="utf-8").splitlines()]
        self.pictures = list(folder.glob("*.png"))
        return code, out.getvalue(), rows

    def game(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "xajh.exe").write_bytes(b"")
        return FakeLayoutGame(Scene(), 77, folder / "xajh.exe")

    def test_attach_failure_reports_step_message_and_keeps_a_picture(self):
        code, text, rows = self.run_main(TransportError(LOW), *[ProcessNotRespondingError("refused")] * 3)
        self.assertEqual(code, 1)
        self.assertIn("Lỗi ở bước attach: ProcessNotRespondingError: refused", text)
        self.assertTrue(any(r.get("error") == f"TransportError: {LOW}" for r in rows))
        self.assertIn("khởi động lại game", text)
        self.assertIn("chưa đặt hook nào", text)
        self.assertNotIn("Hook đã gỡ", text)
        self.assertEqual(len(self.pictures), 1)
        self.assertEqual(sum(r.get("step") == "attach" for r in rows), 4)

    def test_success_after_retry_reports_clean_hook(self):
        game = self.game()
        code, text, rows = self.run_main(TransportError(LOW), Session(game))
        self.assertEqual(code, 0, text)
        self.assertIn("ĐÃ DỪNG. Hook đã gỡ.", text)
        self.assertEqual((game.live, game.stopped), (set(), 1))
        steps = [r["step"] for r in rows if "step" in r]
        self.assertEqual(steps[:7], ["attach", "attach", "create_script", "load", "rpc info", "rpc start", "rpc snapshot"])

    def test_every_later_step_is_named_and_cleaned_up(self):
        lost = InvalidOperationError("script has been destroyed")
        for step, prepare in {
            "create_script": lambda g: setattr(g, "create_script", Mock(side_effect=lost)),
            "load": lambda g: setattr(g, "create_script", lambda _s: Mock(load=Mock(side_effect=lost))),
            "rpc info": lambda g: setattr(g, "info", Mock(side_effect=lost)),
            "rpc start": lambda g: setattr(g, "start", Mock(side_effect=lost)),
            "rpc snapshot": lambda g: g.steps.update({2: lost}),
        }.items():
            with self.subTest(step):
                game = self.game()
                prepare(game)
                session = Session(game)
                code, text, rows = self.run_main(session)
                self.assertEqual(code, 1)
                self.assertIn(f"Lỗi ở bước {step}: InvalidOperationError: script has been destroyed", text)
                self.assertEqual((game.live, session.is_detached, self.frida.attach.call_count), (set(), True, 1))
                self.assertTrue(any(r.get("at") == step for r in rows))

    def test_script_error_message_is_logged(self):
        game = self.game()
        script = Mock(exports_sync=game)
        script.load.side_effect = lambda: script.on.call_args.args[1]({"type": "error", "description": "hỏng"}, None)
        game.create_script = lambda _s: script
        _code, _text, rows = self.run_main(Session(game))
        self.assertIn({"type": "error", "description": "hỏng"}, [r.get("script_message") for r in rows])


class F7Tests(unittest.TestCase):
    def test_f7_never_uses_the_retrying_link(self):
        root = Path(fl.__file__).parent
        users = {p.name for p in root.glob("*.py") if "frida_link" in p.read_text(encoding="utf-8")}
        self.assertEqual(users - {"frida_link.py"}, {"probe_layout.py", "probe_panel.py"})

    def test_attach_failure_stops_after_one_try(self):
        for on in (True, False):
            tab = object.__new__(BagFilterTab)
            tab.config = BagFilterConfig(frida_layout_mode=on)
            tab._text_reader = Mock()
            tab._text_reader.attach.side_effect = TransportError(LOW)
            tab._game_geometry, tab._log_from_thread = lambda: (5, (0, 0, 9, 9)), Mock()
            with patch("bag_filter_tab.frida_problem", return_value=""):
                if on:
                    with self.assertRaisesRegex(ValueError, "không dùng vị trí đã lưu"), tab._frida_text_session("[T]"):
                        self.fail("không được chạy tiếp")
                else:
                    with tab._frida_text_session("[T]"):
                        self.assertFalse(tab._frida_text_active)  # F7 tự dừng khi thấy cờ này.
            tab._text_reader.attach.assert_called_once()

    def test_layout_mode_never_reattaches_then_clicks(self):
        for on, attaches in ((True, 0), (False, 1)):
            tab = object.__new__(BagFilterTab)
            tab.config, tab._session_lock = BagFilterConfig(frida_layout_mode=on), Mock()
            hook = Mock(attached=False)
            hook.point.side_effect = [InvalidOperationError("mất hook"), ((1, 1), (1, 1))]
            cursorless, posts = bc.CursorlessInput(hook, 5, Mock(), post=lambda *a: posts.append(a)), []
            tab._virtual_hook, tab._game_geometry = Mock(), lambda: (5, (0, 0, 9, 9))
            tab._check_game_window, tab._log_from_thread = Mock(), Mock()
            session = Mock(__enter__=Mock(return_value=(cursorless, None)), __exit__=Mock(return_value=False))
            with patch("bag_filter_tab.cursorless_session", return_value=session), \
                    patch("bag_filter_tab.frida_problem", return_value=""), patch("bag_filter_tab.wgc_problem", return_value=""), \
                    patch("bag_cursorless.default_message_point", return_value=(1, 1)), tab._cursorless_session("[T]"):
                if on:
                    with self.assertRaisesRegex(InvalidOperationError, "mất hook"):
                        cursorless.click((3, 3))
                    self.assertEqual(posts, [])
                else:
                    cursorless._aim((3, 3))
            self.assertEqual(hook.attach.call_count, attaches)


if __name__ == "__main__":
    unittest.main()
