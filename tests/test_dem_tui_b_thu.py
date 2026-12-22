"""Bản thử chỉ đọc bộ đếm Túi B: chạy được với Frida giả, chỉ gọi hàm đọc của agent, ghi log JSONL."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import dem_tui_b_thu
from game_target import GameProcess
from test_bag_counter import FakeAgent, GameBag, LOW_SKILL


class FakeScript:
    def __init__(self, agent):
        self.calls = []
        agent_ = agent

        class Exports:
            def __getattr__(_self, name):
                def call(*args):
                    self.calls.append(name)
                    if name == "counter_read":
                        agent_.bag.now += 0.25
                    return agent_.counter_call(name, *args)
                return call
        self.exports_sync = Exports()

    def load(self):
        pass

    def unload(self):
        pass


class DemThuTests(unittest.TestCase):
    def test_read_only_trial_logs_sources_and_detaches(self):
        bag = GameBag([LOW_SKILL] * 13)
        script = FakeScript(FakeAgent(bag))
        session = Mock()
        session.create_script.return_value = script
        frida = Mock()
        frida.attach.return_value = session
        game = GameProcess(31600, r"D:\game\xajh.exe", 1, "Game", (800, 600))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"frida": frida}), \
                patch("dem_tui_b_thu.APP_DIR", Path(tmp)), patch("dem_tui_b_thu.pick_game", return_value=game), \
                patch("dem_tui_b_thu.start_marks", lambda q: q.put(("13:05:00.123", "bam huy"))), \
                patch("dem_tui_b_thu.time.sleep"), patch("sys.argv", ["dem_tui_b_thu.py", "--minutes", "0.002"]):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(dem_tui_b_thu.main(), 0)
            rows = [json.loads(line) for f in Path(tmp, "logs").glob("dem_tui_b_*.jsonl")
                    for line in f.read_text(encoding="utf-8").splitlines()]
        frida.attach.assert_called_once_with(31600)
        session.detach.assert_called_once()
        self.assertTrue(set(script.calls) <= {"counter_problem", "counter_discover", "counter_read", "counter_stop"})
        self.assertIn("counter_stop", script.calls)
        new = [r for r in rows if r["event"] == "nguon_moi"]
        self.assertEqual({r["out"] for r in new}, {"13/130", "0/100"})
        self.assertTrue(any(r["candidate"] and r["out"] == "13/130" for r in new))
        self.assertIn("ứng viên Túi B", out.getvalue())
        start = rows[0]
        self.assertEqual((start["event"], start["pid"], start["exe"]), ("bat_dau", 31600, r"D:\game\xajh.exe"))
        marks = [r for r in rows if r["event"] == "moc"]
        self.assertEqual([(m["t"], m["note"], m["pid"]) for m in marks], [("13:05:00.123", "bam huy", 31600)])
        self.assertEqual(marks[0]["values"]["xajh.exe+0x498c55"], "13/130")


if __name__ == "__main__":
    unittest.main()
