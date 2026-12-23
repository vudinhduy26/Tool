"""Offline tests only. No actual game interaction or Frida attachment."""
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import probe_quantity as probe
import quantity_source as source
from quantity_fakes import SPOT, FakeGame, take

FREE = next(d for d, profile in probe.BUILDS.items() if profile["label"] == "TNGH_FREE")

class FakeApi(Mock):
    """Agent giả: chỉ trả chữ sau khi arm đúng ô."""

    def script(self, texts):
        self.armed_id, self.seq, self.texts = None, 0, iter(texts)
        self.arm.side_effect = lambda spot: setattr(self, "armed_id", spot) or True
        self.take.side_effect = self.next_take
        return self

    def next_take(self):
        step = next(self.texts)
        if isinstance(step, dict):
            return take(**step)
        if self.armed_id is None:
            return take()
        self.seq += 1
        return take(armed=True, samples=[dict(id="A", seq=self.seq, text=step, focus=True)])


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.gui = self.enterContext(patch.object(probe, "win32gui"))
        self.enterContext(patch.object(source, "win32gui", self.gui))
        self.windows = [42]
        self.gui.EnumWindows.side_effect = lambda callback, arg: [callback(h, arg) for h in self.windows]
        self.gui.GetClassName.return_value = probe.CLASS
        self.gui.GetWindowText.return_value = "secret title"
        self.gui.ClientToScreen.return_value = (170, 131)
        self.gui.GetClientRect.return_value = (0, 0, 1581, 900)
        self.gui.IsIconic.return_value = False
        self.pid = self.enterContext(patch.object(probe, "window_pid", return_value=99))
        self.enterContext(patch.object(source, "window_pid", self.pid))
        self.enterContext(patch.object(probe.time, "sleep"))
        self.stdout = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(patch.object(probe, "enable_thread_dpi_awareness"))
        self.pos = source.Geometry((1581, 900), 144, 96, (170, 131), 0)
        self.dpi = self.enterContext(patch.object(source, "measure_game_dpi"))
        self.dpi.return_value = SimpleNamespace(monitor_dpi=144, window_dpi=96, awareness=0)
        self.input = self.enterContext(patch("builtins.input", return_value="1"))
        self.identify = self.enterContext(patch.object(probe, "identify", return_value=FREE))
        self.loader = self.enterContext(patch.object(probe, "load_frida"))
        self.enterContext(patch("sys.argv", ["probe_quantity.py"]))
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(probe, "LOG_DIR", self.folder))

    def collect(self, api, log=None):
        path = self.folder / "xajh.exe"
        path.write_bytes(b"")
        api.info.return_value = {"pid": 99, "path": str(path)}
        self.loader.return_value.attach.return_value.create_script.return_value.exports_sync = api
        with patch.object(source.hashlib, "sha256") as sha:
            sha.return_value.hexdigest.return_value = FREE
            return probe.run(99, 42, self.pos, log or io.StringIO(), FREE)

    def test_choose_without_cursor_or_decline(self):
        self.assertEqual(probe.choose(None), (99, 42, self.pos, FREE))
        self.gui.GetCursorPos.assert_not_called()
        self.gui.WindowFromPoint.assert_not_called()
        with self.assertRaisesRegex(probe.StopProbe, "Không thấy cửa sổ"):
            probe.choose(77)
        for answer in ("", "0", "2", "x", EOFError):
            self.input.side_effect = [answer]
            self.assertEqual(probe.main(), 1)
        self.loader.assert_not_called()
        self.assertFalse(list(self.folder.iterdir()))

    def test_second_window_is_selected_by_number(self):
        self.windows = [42, 43]
        self.pid.side_effect = lambda hwnd: {42: 99, 43: 100}[hwnd]
        self.input.return_value = "2"
        self.assertEqual(probe.choose(None)[:2], (100, 43))

    def test_unverified_builds_stop_before_attach(self):
        for digest in ("0" * 64, next(d for d in probe.BUILDS if d != FREE)):
            self.identify.return_value = digest
            with self.assertRaisesRegex(probe.StopProbe, "chưa đối chiếu"):
                probe.choose(None)
            self.assertIn("chưa hỗ trợ", self.stdout.getvalue())
        self.loader.assert_not_called()

    def test_blocked_permission_does_not_log_exception_details(self):
        self.loader.return_value.attach.side_effect = PermissionError("secret")
        self.assertEqual(probe.main(), 1)
        log, = self.folder.glob("*.jsonl")
        text = log.read_text(encoding="utf8")
        self.assertIn("Windows chặn quyền", text)
        self.assertNotIn("secret", text)

    def test_two_stable_polls_before_arm_and_two_values_before_prompt(self):
        api = FakeApi().script(["1"] * 180)
        log = io.StringIO()
        self.assertEqual(self.collect(api, log), 178)
        api.start.assert_called_once_with(FREE, ["", "1", "10", "100", "1001"])
        api.arm.assert_called_once_with("A")
        api.stop.assert_called_once()
        rows = [json.loads(line) for line in log.getvalue().splitlines()]
        accepted = [i for i, row in enumerate(rows) if "accepted" in row]
        self.assertEqual(accepted, [3])  # Sau dòng frida_pid và hai đợt chưa đọc chữ.
        self.assertTrue(all(not row["samples"] for row in rows[1:3]))
        # Tâm suy ra từ bố cục khớp ô trong ảnh game cũ (729, 459) trong vài pixel.
        x, y = rows[3]["center_px"]
        self.assertLess(abs(x - 729), 6)
        self.assertLess(abs(y - 459), 6)
        self.assertEqual(self.stdout.getvalue().count("ĐÃ NHẬN Ô"), 1)

    def test_logged_runs_never_arm_or_prompt(self):
        """10:26 không thấy hộp; 10:33 chỉ QShop (0,0); popup sai bố cục."""
        for changes, reason in [
                (dict(calls=0, editHits=0, popupHits=0, spotHits=0, fresh=0, spot=None), "Render"),
                (dict(editHits=0, popupHits=0, spotHits=0, fresh=0, spot=None), "loại AUI"),
                (dict(editHits=8796, popupHits=0, spotHits=0, fresh=0, spot=None), "Không thấy hộp Mua"),
                (dict(editHits=98196, popupHits=0, spotHits=0, fresh=0, spot=None), "Không thấy hộp Mua"),
                (dict(popupHits=209, spotHits=0, fresh=0, spot=None), "bố cục")]:
            api = FakeApi().script([changes] * 12)
            with self.assertRaisesRegex(probe.StopProbe, reason):
                self.collect(api)
            api.arm.assert_not_called()
            api.stop.assert_called_once()
            self.assertEqual(api.take.call_count, 12)
        self.assertNotIn("ĐÃ NHẬN Ô", self.stdout.getvalue())

    def test_unstable_or_offscreen_spot_never_arms(self):
        api = FakeApi().script([dict(spot=SPOT | {"id": str(i)}) for i in range(12)])
        with self.assertRaisesRegex(probe.StopProbe, "chưa ổn định"):
            self.collect(api)
        api.arm.assert_not_called()
        for rect in ([-5, 296, 42, 18], [467, 590, 42, 18], [1040, 296, 42, 18], [467, 296, 0, 18]):
            api = FakeApi().script([dict(spot=SPOT | {"rect": rect})] * 12)
            with self.assertRaisesRegex(probe.StopProbe, "ngoài vùng game"):
                self.collect(api)
            api.arm.assert_not_called()

    def test_spot_center_at_other_dpi(self):
        for monitor, window, awareness, size, expected in [
                (96, 96, 0, (1054, 600), (488, 305)), (144, 96, 0, (1581, 900), (732, 458)),
                (120, 96, 0, (1318, 750), (610, 381)), (144, 144, 2, (1054, 600), (488, 305))]:
            pos = source.Geometry(size, monitor, window, (-1500, 20), awareness)
            self.assertEqual(source.spot_center(SPOT, pos), expected)

    def test_popup_closed_changed_or_other_spot_stops(self):
        for steps, reason in [
                (["1"] * 5 + [dict(fresh=0, armed=True)] * 3, "đã đóng"),
                (["1"] * 5 + [dict(blocked="Nhiều ô hoặc ô SL thay đổi")], "Nhiều ô"),
                (["1"] * 5 + [dict(samples=[dict(id="B", seq=99, text="1")])], "Đổi ô"),
                (["1"] * 3 + [dict(samples=[dict(id="A", seq=1, text="1")])], "mẫu cũ"),
                (["1"] * 3 + ["private"], "ngoài danh sách"),
                (["1"] * 3 + [dict(errors=1)], "Mất nguồn"),
                ([dict(samples=[dict(id="A", seq=1, text="1")])], "không rõ nguồn")]:
            api, log = FakeApi().script(steps), io.StringIO()
            with self.assertRaisesRegex(probe.StopProbe, reason):
                self.collect(api, log)
            self.assertNotIn("private", log.getvalue())
            api.stop.assert_called_once()

    def test_changed_pid_or_interrupt_stops(self):
        api = FakeApi().script(["1"] * 5)
        self.pid.side_effect = [99, 99, 88]
        with self.assertRaisesRegex(probe.StopProbe, "PID"):
            self.collect(api)
        api.take.assert_not_called()
        api.stop.assert_called_once()
        self.pid.side_effect = None
        api = FakeApi()
        api.take.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.collect(api)
        api.stop.assert_called_once()

    def test_frida_pid_name_digest_and_signature_rechecked(self):
        session = self.loader.return_value.attach.return_value
        api = session.create_script.return_value.exports_sync
        log = io.StringIO()
        path = self.folder / "xajh.exe"
        path.write_bytes(b"unverified")
        for pid, name, reason in [(88, path, "PID"), (99, "other.exe", "Tên"), (99, path, "SHA-256")]:
            api.info.return_value = {"pid": pid, "path": str(name)}
            with self.assertRaisesRegex(probe.StopProbe, reason):
                probe.run(99, 42, self.pos, log, FREE)
        api.start.assert_not_called()
        self.assertEqual(session.detach.call_count, 3)
        with patch.object(source.hashlib, "sha256") as sha:
            sha.return_value.hexdigest.return_value = FREE
            for message in ("Sai bản Render", "Sai lớp popup"):
                api.start.side_effect = RuntimeError(message)
                with self.assertRaisesRegex(probe.StopProbe, "chữ ký"):
                    probe.run(99, 42, self.pos, log, FREE)
            api.take.assert_not_called()

    def test_geometry_change_rejected_before_attach(self):
        for field, value in [("origin", (171, 131)), ("size", (1582, 900)), ("awareness", 1),
                             ("monitor_dpi", 96), ("window_dpi", 144)]:
            log = io.StringIO()
            with patch.object(source, "geometry", return_value=self.pos._replace(**{field: value})):
                with self.assertRaisesRegex(probe.StopProbe, field):
                    probe.run(99, 42, self.pos, log, FREE)
        self.loader.assert_not_called()


class ReaderTests(unittest.TestCase):
    """Bộ đọc dùng chung: chỉ tin mẫu mới sau thời điểm yêu cầu."""

    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()), "xajh.exe")
        self.path.write_bytes(b"")
        self.enterContext(patch.object(source, "supported_build", return_value=FREE))
        self.enterContext(patch.object(source, "verify"))
        self.enterContext(patch.object(source, "geometry", return_value=source.Geometry(
            (1581, 900), 144, 96, (170, 131), 0)))
        self.enterContext(patch.object(source.hashlib, "sha256")).return_value.hexdigest.return_value = FREE
        self.game = FakeGame(99, self.path)
        self.waits = 0
        self.on_wait = {}

    def wait(self, _seconds):
        self.waits += 1
        self.on_wait.get(self.waits, lambda: None)()

    def opened(self, game=None, pid=99):
        reader = self.enterContext(source.QuantityReader(game or self.game, pid, 42))
        reader.locate(self.wait)
        self.waits = 0
        return reader

    def show(self, text):
        return lambda: setattr(self.game, "text", text)

    def test_correct_value_needs_two_fresh_polls(self):
        reader = self.opened()
        self.game.text = "100"
        got = reader.expect("100", self.wait)
        self.assertEqual((got.values, self.waits), (["100"], 2))

    def test_slow_typing_is_waited_for_then_must_hold(self):
        reader = self.opened()
        self.game.text = ""
        self.on_wait = {2: self.show("1"), 3: self.show("10"), 4: self.show("100")}
        self.assertEqual(reader.expect("100", self.wait).values, ["", "1", "10", "100"])
        # Đã đúng rồi mà đổi thì dừng ngay, kể cả khi sau đó lại đúng.
        self.waits, self.on_wait = 0, {2: self.show("1001"), 3: self.show("100")}
        with self.assertRaisesRegex(source.StopProbe, "'100', '1001'.*cần '100'"):
            reader.expect("100", self.wait)

    def test_wrong_blank_and_final_check(self):
        for text in ("1", "1100", "", "10"):
            reader = self.opened()
            self.game.text = text
            with self.assertRaisesRegex(source.StopProbe, "cần '100'"):
                reader.expect("100", self.wait)
            self.waits = 0
            with self.assertRaisesRegex(source.StopProbe, "cần '100'"):
                reader.expect("100", self.wait, settle=0)
            self.assertEqual(self.waits, 1)

    def test_values_drawn_before_the_request_do_not_count(self):
        reader = self.opened()
        self.game.text = "100"
        self.game.overrides = {self.game.takes + n: dict(samples=[], fresh=0) for n in range(2, 20)}
        with self.assertRaisesRegex(source.StopProbe, "ngừng vẽ"):
            reader.expect("100", self.wait)
        reader = self.opened(FakeGame(99, self.path, text="1001"))
        reader._api.overrides = {reader._api.takes + 1: dict(samples=[dict(id="A", seq=1, text="100", focus=True)])}
        with self.assertRaisesRegex(source.StopProbe, "'1001'.*cần '100'"):
            reader.expect("100", self.wait, settle=0, polls=1)

    def test_stale_sequence_changed_dialog_and_lost_frida_stop(self):
        old = dict(id="A", seq=0, text="100", focus=True)
        for change, reason in [(dict(samples=[old]), "mẫu cũ"), (dict(samples=[old | dict(id="B", seq=99)]), "Đổi ô"),
                               (dict(blocked="Nhiều ô hoặc ô SL thay đổi"), "Nhiều ô"),
                               (dict(errors=1), "lỗi đọc"), (dict(active=False), "Mất nguồn"),
                               (dict(samples=[old | dict(seq=99, text="1 0")]), "ngoài danh sách"),
                               (RuntimeError("script is destroyed"), "destroyed")]:
            reader = self.opened()
            self.game.text = "100"
            self.game.overrides = {self.game.takes + 2: change}
            with self.assertRaisesRegex(Exception, reason):
                reader.expect("100", self.wait)

    def test_opening_popup_may_settle_but_two_candidates_never_do(self):
        self.game.overrides = {1: dict(blocked="ô SL thay đổi"), 2: dict(spot=None, fresh=0)}
        self.opened()
        game = FakeGame(99, self.path)
        game.overrides = {n: dict(blocked="Nhiều ô hoặc ô SL thay đổi") for n in range(1, 99)}
        with self.assertRaises(source.StopProbe):
            self.opened(game)
        self.assertIsNone(game.armed)

    def test_two_games_keep_separate_state(self):
        other = FakeGame(100, self.path, text="7", spot=SPOT | {"id": "B"})
        first, second = self.opened(), self.opened(other, pid=100)
        self.game.text = "100"
        self.assertEqual(first.expect("100", self.wait).values, ["100"])
        self.assertEqual(second.expect("7", self.wait).values, ["7"])
        first.close()
        self.assertEqual((self.game.live, other.live), (set(), {1}))
        self.assertEqual(second.expect("7", self.wait).values, ["7"])

    def test_failed_open_leaves_no_script(self):
        for change in (dict(pid=5), dict(path=Path("other.exe")), dict(start=Mock(side_effect=RuntimeError("Sai bản Render")))):
            game = FakeGame(99, self.path)
            vars(game).update(change)
            with self.assertRaises(source.StopProbe):
                source.QuantityReader(game, 99, 42).__enter__()
            self.assertEqual(game.live, set())

    def test_click_point_must_be_inside_the_field(self):
        reader = self.opened()
        self.assertTrue(reader.contains((170 + 726, 131 + 460)))
        self.assertFalse(reader.contains((170 + 780, 131 + 460)))
        self.assertFalse(reader.contains((170 + 28, 131 + 4)))


@unittest.skipUnless(shutil.which("node"), "cần Node.js để chạy agent JS")
class AgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            agent, params = Path(tmp, "agent.js"), Path(tmp, "params.json")
            agent.write_text(source.SOURCE, encoding="utf-8")
            params.write_text(json.dumps(dict(digest=FREE, profile=probe.BUILDS[FREE], layout=source.LAYOUT)))
            harness = Path(__file__).with_name("js") / "quantity_agent_harness.js"
            done = subprocess.run(["node", str(harness), str(agent), str(params)],
                                  capture_output=True, text=True, encoding="utf-8", timeout=60)
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.out = json.loads(done.stdout)

    def test_wrong_or_missing_popup_blocked_before_any_content_read(self):
        """Gồm lượt 10:33: tấm nền QShop gốc (0,0) trống, dù ở đúng điểm (28,4)."""
        for name in ("qshopOnly", "hidden", "controlHidden", "wrongMember", "wrongLayout",
                     "wrongDialogSize", "wrongScale"):
            with self.subTest(name):
                case = self.out[name]
                self.assertIsNone(case["first"]["spot"])
                self.assertFalse(case["armed"])
                self.assertEqual(case["after"]["samples"], [])
                self.assertEqual(case["contentReads"], 0)
                self.assertEqual(case["after"]["errors"], 0)
        self.assertEqual(self.out["qshopOnly"]["after"]["popupHits"], 0)
        self.assertEqual(self.out["qshopOnly"]["after"]["editHits"], 3)

    def test_two_candidates_block_before_read(self):
        case = self.out["twoPopups"]
        self.assertIn("Nhiều ô", case["first"]["blocked"])
        self.assertFalse(case["armed"])
        self.assertEqual(case["contentReads"], 0)

    def test_real_field_found_at_each_scale(self):
        for scale in ("0.75", "1", "1.25", "1.5"):
            case = self.out["scale" + scale]
            self.assertTrue(case["armed"], scale)
            self.assertEqual([row["text"] for row in case["after"]["samples"]], ["10"])
        # Lượt 10:40: điểm (493, 308) nằm trong ô tìm được ở tỷ lệ 0,75.
        x, y, w, h = self.out["scale0.75"]["first"]["spot"]["rect"]
        self.assertTrue(x <= 493 <= x + w and y <= 308 <= y + h)
        self.assertFalse(x <= 19 <= x + w or y <= 3 <= y + h)

    def test_reads_only_after_arm_and_only_quantity(self):
        flow = self.out["armedFlow"]
        self.assertEqual((flow["before"], flow["wrong"], flow["afterWrong"]), (0, False, 0))
        self.assertEqual(flow["texts"], [[""], ["10"], ["100"], ["1001"], ["7"]])
        self.assertEqual(self.out["limited"], [["10"], []])  # ThuSL32 chỉ nhận vài giá trị thử.
        self.assertEqual(flow["back"], 0)
        self.assertIn("thay đổi", flow["moved"]["blocked"])
        self.assertEqual((flow["moved"]["samples"], flow["readsAfterMove"]), ([], 0))

    def test_closed_popup_and_wrong_class_name_stop(self):
        self.assertTrue(self.out["closed"]["after"]["blocked"])
        self.assertEqual(self.out["closed"]["contentReads"], 0)
        self.assertEqual(self.out["rtti"], "Sai lớp popup")
