"""Offline tests only. No actual game interaction or Frida attachment."""
import io
import tempfile
import unittest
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
        self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.user = self.enterContext(patch.object(probe, "ctypes")).windll.user32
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
        self.assertEqual(probe.choose(None), (99, 42, (100, 150)))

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
        api.take.return_value = dict(samples=[[{"text": "10"}]], blocked=False, active=True)
        log = io.StringIO()
        self.assertEqual(probe.collect(api, 99, 42, (100, 150), log), 180)
        self.assertEqual(len(log.getvalue().splitlines()), 180)
        api.stop.assert_called_once()

    def test_drop_ambiguous_and_private_data_or_changed_pid(self):
        for reason in ("pid", "private", "blocked", "interrupt"):
            api = Mock()
            log = io.StringIO()
            self.pid.side_effect = [99, 88 if reason == "pid" else 99]
            api.take.return_value = dict(samples=[[{"text": "private"}]],
                                         blocked=reason == "blocked", active=True)
            if reason == "interrupt":
                api.take.side_effect = KeyboardInterrupt
            with self.assertRaises((probe.StopProbe, KeyboardInterrupt)):
                probe.collect(api, 99, 42, (100, 150), log)
            self.assertFalse(log.getvalue())
            api.stop.assert_called_once()
