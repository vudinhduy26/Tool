"""Offline tests only. No actual game interaction or Frida attachment."""
import io
import tempfile
import unittest
from types import SimpleNamespace
from win_input import _physical_to_logical_offset
from pathlib import Path
from unittest.mock import Mock, patch

import probe_quantity as probe


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.gui = self.enterContext(patch.object(probe, "win32gui"))
        self.gui.GetCursorPos.return_value = (300, 400)
        self.gui.WindowFromPoint.return_value = 42
        self.gui.GetClassName.return_value = probe.CLASS
        self.gui.ScreenToClient.return_value = (100, 150)
        self.gui.GetClientRect.return_value = (0, 0, 400, 300)
        self.gui.IsIconic.return_value = False
        self.pid = self.enterContext(patch.object(probe, "window_pid", return_value=99))
        self.enterContext(patch.object(probe.time, "sleep"))
        self.stdout = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(patch.object(probe, "enable_thread_dpi_awareness"))
        self.pos = probe.Geometry((100, 150), (100, 150), (400, 300), 96, 96)
        self.dpi = self.enterContext(patch.object(probe, "measure_game_dpi"))
        self.dpi.return_value = SimpleNamespace(monitor_dpi=96, window_dpi=96, awareness=0)
        self.convert = self.enterContext(patch.object(probe, "hover_client_point", return_value=(100, 150)))
        self.user = self.enterContext(patch.object(probe, "ctypes")).windll.user32
        self.digest = next(d for d, profile in probe.BUILDS.items() if profile["label"] == "TNGH_FREE")
        self.identify = self.enterContext(patch.object(probe, "identify", return_value=self.digest))
        self.loader = self.enterContext(patch.object(probe, "load_frida"))
        self.enterContext(patch("sys.argv", ["probe_quantity.py"]))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(probe, "LOG_DIR", self.folder))

    def test_choose_or_decline(self):
        with self.assertRaises(probe.StopProbe):
            probe.choose(77)
        self.user.MessageBoxW.assert_not_called()
        self.user.MessageBoxW.return_value = 7
        self.assertEqual(probe.main(), 1)
        self.loader.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))
        self.user.MessageBoxW.return_value = 6
        self.assertEqual(probe.choose(None), (99, 42, self.pos, self.digest))

    def test_blocked_permission_does_not_log_exception_details(self):
        self.user.MessageBoxW.return_value = 6
        self.loader.return_value.attach.side_effect = PermissionError("secret")
        self.assertEqual(probe.main(), 1)
        log, = self.folder.glob("*.jsonl")
        text = log.read_text(encoding="utf8")
        self.assertIn("Windows chặn quyền", text)
        self.assertNotIn("secret", text)

    def test_bounded_session(self):
        api = Mock()
        api.take.side_effect = [dict(samples=[[dict(text="10", seq=i, key="A")]],
                                     blocked=False, active=True, errors=0) for i in range(1, 181)]
        log = io.StringIO()
        self.assertEqual(probe.collect(api, 99, 42, self.pos, log, self.digest), 180)
        self.assertEqual(len(log.getvalue().splitlines()), 180)
        api.stop.assert_called_once()

    def test_drop_ambiguous_and_private_data_or_changed_pid(self):
        for reason in ("pid", "private", "blocked", "interrupt"):
            api = Mock()
            log = io.StringIO()
            self.pid.side_effect = [99, 88 if reason == "pid" else 99]
            api.take.return_value = dict(samples=[[dict(text="private", seq=1, key="A")]],
                                         blocked=reason == "blocked", active=True)
            if reason == "interrupt":
                api.take.side_effect = KeyboardInterrupt
            with self.assertRaises((probe.StopProbe, KeyboardInterrupt)):
                probe.collect(api, 99, 42, self.pos, log, self.digest)
            self.assertFalse(log.getvalue())
            api.stop.assert_called_once()

    def test_covered_point_unknown_build_and_two_profiles(self):
        self.gui.GetClassName.return_value = "ConsoleWindowClass"
        with self.assertRaisesRegex(probe.StopProbe, "bị che"):
            probe.choose(None)
        self.identify.assert_not_called()
        self.gui.GetClassName.return_value = probe.CLASS
        self.identify.return_value = "0" * 64
        with self.assertRaisesRegex(probe.StopProbe, "chưa hỗ trợ"):
            probe.choose(None)
        self.user.MessageBoxW.assert_not_called()
        self.user.MessageBoxW.return_value = 6
        for digest, profile in probe.BUILDS.items():
            self.identify.return_value = digest
            self.assertEqual(probe.choose(None)[-1], digest)
            prompt = self.user.MessageBoxW.call_args.args[1]
            self.assertIn(profile["label"], prompt)
            self.assertIn(digest[:12], prompt)
        self.loader.assert_not_called()

    def test_frida_pid_name_digest_and_render_rechecked(self):
        session = self.loader.return_value.attach.return_value
        api = session.create_script.return_value.exports_sync
        log = io.StringIO()
        path = self.folder / "xajh.exe"
        path.write_bytes(b"unverified")
        for pid, name, reason in [(88, path, "PID"), (99, "other.exe", "Tên"), (99, path, "SHA-256")]:
            api.info.return_value = {"pid": pid, "path": str(name)}
            with self.assertRaisesRegex(probe.StopProbe, reason):
                probe.run(99, 42, self.pos, log, self.digest)
        api.start.assert_not_called()
        self.assertEqual(session.detach.call_count, 3)
        with patch.object(probe.hashlib, "sha256") as sha:
            sha.return_value.hexdigest.return_value = self.digest
            api.start.side_effect = RuntimeError("Sai bản Render")
            with self.assertRaisesRegex(probe.StopProbe, "chữ ký Render"):
                probe.run(99, 42, self.pos, log, self.digest)
            api.start.assert_called_once_with(100, 150, self.digest)
            api.take.assert_not_called()

    def test_game_units_from_150_percent_and_secondary_monitor(self):
        self.gui.ScreenToClient.return_value = (726, 460)
        self.gui.GetClientRect.return_value = (0, 0, 1581, 900)
        self.dpi.return_value.monitor_dpi = 144

        def scale(hwnd, ref):
            pt = ref._obj
            pt.x, pt.y = round(pt.x / 1.5), round(pt.y / 1.5)
            return True

        user = SimpleNamespace(PhysicalToLogicalPointForPerMonitorDPI=scale)
        for origin in [(123, 48), (-1500, 120)]:
            screen = origin[0]+726, origin[1]+460
            self.convert.side_effect = lambda hwnd, pt: _physical_to_logical_offset(user, hwnd, origin, pt)
            pos = probe.geometry(42, screen)
            self.assertEqual(pos.game, (484, 307))
            self.gui.ClientToScreen.return_value = screen
            api = Mock()
            api.take.side_effect = KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                probe.collect(api, 99, 42, pos, io.StringIO(), self.digest)
            api.start.assert_called_once_with(484, 307, self.digest)
        self.convert.side_effect = None
        self.convert.return_value = (726, 460)
        with self.assertRaisesRegex(probe.StopProbe, "DPI"):
            probe.geometry(42, screen)

    def test_no_input_prompt_without_verified_samples(self):
        for edit, point, dialog, reason in [(0, 0, 0, "loại AUI"), (5, 0, 0, "điểm SL"),
                                            (5, 3, 0, "hộp thoại"), (5, 3, 1, "ổn định")]:
            api = Mock()
            api.take.return_value = dict(calls=500, editHits=edit, pointHits=point, dialogHits=dialog,
                                         samples=[], errors=0, blocked=False, active=True)
            with self.assertRaisesRegex(probe.StopProbe, reason):
                probe.collect(api, 99, 42, self.pos, io.StringIO(), self.digest)
            api.stop.assert_called_once()
            self.assertEqual(api.take.call_count, 12)
            self.assertNotIn("ĐÃ NHẬN Ô", self.stdout.getvalue())

    def test_same_batch_or_stale_samples_never_prompt(self):
        api = Mock()
        api.take.return_value = dict(samples=[[dict(text="1", key="A", seq=i) for i in (1, 2)]],
                                     blocked=False, active=True, errors=0)
        with self.assertRaisesRegex(probe.StopProbe, "mẫu cũ"):
            probe.collect(api, 99, 42, self.pos, io.StringIO(), self.digest)
        self.assertNotIn("ĐÃ NHẬN Ô", self.stdout.getvalue())
