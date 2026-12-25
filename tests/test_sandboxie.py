"""Game mở trong Sandboxie: nhận đúng cửa sổ, không lẫn hộp, và công cụ kiểm tra chỉ đọc. Mọi thứ đều là bản giả."""
import ast
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import game_target
import kiem_tra_sandbox as check
import probe_quantity
import quantity_source as source
import win_input
from game_target import GameProcess, GameTarget, game_problems, list_game_processes
from kiem_tra_doc import CURSORLESS_NAMES, INPUT_NAMES
from sandboxie import UNKNOWN, box_of, split_class

ROOT = Path(__file__).resolve().parent.parent
CLASS = source.CLASS
EXE = r"D:\Games\Nguyen Van A\TNGH\bin\xajh.exe"
TITLE = "LouLx Game - VN - Kiếm Ảnh Tình Xưa - ThuNghiem"
BOXED = f"[#] {TITLE} [#]"


def game(pid, box="", exe=EXE):
    return GameProcess(pid, exe, pid * 10, TITLE, (1581, 900), box)


class ClassNameTests(unittest.TestCase):
    def test_only_the_exact_sandboxie_prefix_is_removed(self):
        self.assertEqual(split_class(f"Sandbox:DefaultBox:{CLASS}"), ("DefaultBox", CLASS))
        self.assertEqual(split_class(CLASS), ("", CLASS))
        for name in (f"sandbox:DefaultBox:{CLASS}", f"Sandbox::{CLASS}", f"Sandbox:Hộp:{CLASS}", f"Sandbox:a b:{CLASS}",
                     f"Sandbox:{'x' * 33}:{CLASS}", f"x Sandbox:DefaultBox:{CLASS}", "Sandbox:DefaultBox:", "", None):
            self.assertEqual(split_class(name), ("", name or ""), name)
        # Chỉ bỏ một lớp tiền tố, phần còn lại phải đúng y nguyên mới là game.
        self.assertNotEqual(split_class(f"Sandbox:a:Sandbox:b:{CLASS}")[1], CLASS)

    def test_box_without_class_prefix_is_still_noticed_by_its_title(self):
        self.assertEqual(box_of(CLASS, BOXED), UNKNOWN)
        self.assertEqual(box_of(CLASS, TITLE), "")
        self.assertEqual(box_of(f"Sandbox:Hop_1:{CLASS}", BOXED), "Hop_1")

    def test_reading_the_quantity_accepts_a_boxed_game_and_nothing_else(self):
        pos = source.Geometry((1581, 900), 96, 96, (0, 0), 2)
        with patch.object(source, "win32gui") as gui, patch.object(source, "window_pid", return_value=7), \
                patch.object(source, "geometry", return_value=pos):
            gui.IsIconic.return_value = False
            for name in (CLASS, f"Sandbox:Hop_1:{CLASS}"):
                gui.GetClassName.return_value = name
                source.verify(7, 1, pos)
            for name in ("Notepad", "Sandbox:Hop_1:Notepad", f"Sandbox:Hop_1:{CLASS}2", f"Sandbox:Hop_1: {CLASS}"):
                gui.GetClassName.return_value = name
                with self.assertRaises(source.StopProbe):
                    source.verify(7, 1, pos)
            gui.GetClassName.return_value = f"Sandbox:Hop_1:{CLASS}"
            with self.assertRaises(source.StopProbe):
                source.verify(8, 1, pos)  # Cửa sổ của PID khác.

    def test_probe_lists_boxed_windows(self):
        names = {1: CLASS, 2: f"Sandbox:Hop_1:{CLASS}", 3: "Sandbox:Hop_1:Notepad"}
        with patch.object(probe_quantity, "win32gui") as gui, patch.object(probe_quantity, "window_pid", side_effect=lambda h: h * 10):
            gui.EnumWindows.side_effect = lambda callback, arg: [callback(h, arg) for h in names]
            gui.GetClassName.side_effect = names.get
            gui.IsIconic.return_value = False
            self.assertEqual(probe_quantity.game_windows(), [(10, 1), (20, 2)])

    def test_exe_name_and_hash_are_checked_as_before(self):
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder) / "xajh.exe"
            fake.write_bytes(b"ban la")
            with patch.object(source, "executable", return_value=fake), self.assertRaisesRegex(source.StopProbe, "SHA-256"):
                source.supported_build(7)
            with patch.object(source, "executable", return_value=Path(folder) / "khac.exe"), self.assertRaises(source.StopProbe):
                source.supported_build(7)


class ListTests(unittest.TestCase):
    windows = [(10, TITLE), (20, BOXED), (30, BOXED), (40, "Notepad")]
    classes = {10: CLASS, 20: f"Sandbox:Hop_1:{CLASS}", 30: f"Sandbox:Hop_2:{CLASS}", 40: "Notepad"}

    def test_same_title_and_exe_are_told_apart_by_pid_and_box(self):
        games = list_game_processes(windows=lambda: self.windows, pid_of=lambda h: h // 10,
                                    path_of=lambda pid: r"C:\Windows\notepad.exe" if pid == 4 else EXE,
                                    size_of=lambda h: (1581, 900), class_of=self.classes.get)
        self.assertEqual([(g.pid, g.hwnd, g.box) for g in games], [(1, 10, ""), (2, 20, "Hop_1"), (3, 30, "Hop_2")])
        self.assertEqual(len({g.label() for g in games}), 3)
        self.assertIn("hộp Sandboxie Hop_2", games[2].label())

    def problems(self, windows, *, running=(), games=(), path=EXE, boxed=False):
        return game_problems(list(games), windows=lambda: windows, running=lambda: list(running), pid_of=lambda h: h // 10,
                             path_of=lambda pid: path, boxed=lambda: boxed)

    def test_every_rejected_game_has_a_reason(self):
        window = (20, BOXED, f"Sandbox:Hop_1:{CLASS}", True)
        self.assertRegex(self.problems([window], path="")[2], r"PID 2 \(hộp Sandboxie Hop_1\).*quyền Admin")
        self.assertIn("không phải xajh.exe", self.problems([window], path=r"C:\x\khac.exe")[2])
        self.assertIn("không thấy cửa sổ", self.problems([], running=[5])[5])
        self.assertIn("chưa có tiêu đề", self.problems([(20, "", f"Sandbox:Hop_1:{CLASS}", True)])[2])
        self.assertIn("bên ngoài Sandboxie", self.problems([], boxed=True)[0])
        self.assertEqual(self.problems([window], running=[2], games=[game(2, "Hop_1")]), {})
        self.assertEqual(self.problems([(40, "Notepad", "Notepad", True)]), {})

    def test_missing_game_says_why(self):
        with patch.object(game_target, "list_game_processes", return_value=[]), \
                patch.object(game_target, "game_problems", return_value={2: "PID 2: lý do"}):
            self.assertEqual(game_target.why_no_game(), "PID 2: lý do")
        with patch.object(game_target, "list_game_processes", return_value=[game(1), game(2, "Hop_1")]), \
                patch.object(game_target, "game_problems", return_value={}):
            self.assertIn("chọn đúng game", game_target.why_no_game())

    def test_own_process_is_seen_by_the_real_snapshot(self):
        pid = os.getpid()
        self.assertIn(pid, game_target.running_pids(Path(game_target.process_path(pid)).name.lower()))
        self.assertEqual(game_target.running_pids("khong-co.exe"), [])


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "game_target.json"
        self.games = [game(1), game(2, "Hop_1"), game(3, "Hop_2")]
        self.enterContext(patch.object(game_target, "game_problems", return_value={}))

    def target(self):
        return GameTarget.load(self.path, processes=lambda: list(self.games))

    def test_reopened_game_is_found_only_in_its_own_box(self):
        self.target().select(self.games[1])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["box"], "Hop_1")
        target = self.target()
        self.assertEqual(target.resolve_hwnd(), 20)
        self.games[1] = game(9, "Hop_1")
        self.assertEqual(target.resolve_hwnd(), 90)
        self.games = [game(1), game(3, "Hop_2")]
        self.assertIsNone(target.resolve_hwnd())
        self.assertIn("Hop_1", target.describe())

    def test_reused_pid_in_another_box_is_not_taken(self):
        target = self.target()
        target.select(self.games[1])
        self.games = [game(2, "Hop_2"), game(5)]
        self.assertIsNone(target.resolve_hwnd())

    def test_unboxed_choice_never_moves_into_a_box(self):
        target = self.target()
        target.select(self.games[0])
        self.games = self.games[1:]
        self.assertIsNone(target.resolve_hwnd())

    def test_unknown_box_must_be_chosen_again_after_a_restart(self):
        self.games = [game(2, UNKNOWN)]
        target = self.target()
        target.select(self.games[0])
        self.assertEqual(target.resolve_hwnd(), 20)
        self.games = [game(9, UNKNOWN)]
        self.assertIsNone(target.resolve_hwnd())

    def test_file_of_an_older_version_still_works(self):
        self.path.write_text(json.dumps({"pid": 2, "exe": EXE}), encoding="utf-8")
        self.assertEqual(self.target().resolve_hwnd(), 20)
        self.games = [game(8, "Hop_1"), game(9)]
        self.assertIsNone(self.target().resolve_hwnd())  # Hai game cùng exe: không đoán.


class GuessTests(unittest.TestCase):
    def detect(self, windows, classes):
        with patch.object(win_input, "list_visible_windows", return_value=windows), \
                patch.object(win_input, "get_window_process_name", return_value="xajh.exe"), \
                patch("sandboxie.win32gui") as gui, patch.object(win_input, "win32process") as process:
            gui.GetClassName.side_effect = classes.get
            process.GetWindowThreadProcessId.side_effect = lambda hwnd: (0, hwnd // 10)
            return win_input.auto_detect_tngh_game_hwnd()

    def test_several_games_with_a_boxed_one_are_never_guessed(self):
        boxed = f"Sandbox:Hop_1:{CLASS}"
        self.assertIsNone(self.detect([(10, TITLE), (20, BOXED)], {10: CLASS, 20: boxed}))
        self.assertEqual(self.detect([(20, BOXED)], {20: boxed}), 20)
        self.assertEqual(self.detect([(20, BOXED), (21, "IME")], {20: boxed, 21: "IME"}), 20)
        self.assertEqual(self.detect([(10, TITLE), (20, TITLE)], {10: CLASS, 20: CLASS}), 10)  # Ngoài Sandboxie: như cũ.

    def test_a_title_shared_by_two_windows_matches_none(self):
        for windows, wanted in (([(1, BOXED), (2, BOXED)], None), ([(1, BOXED), (2, TITLE)], 2), ([(1, BOXED)], 1),
                                ([(1, BOXED), (2, BOXED + " ")], None), ([], None)):
            with patch.object(win_input, "list_visible_windows", return_value=windows):
                self.assertEqual(win_input.find_window_by_title(TITLE), wanted, windows)


class FakeTools:
    """Hai hộp: một game chạy tốt, một game Frida bị chặn; thêm một tiến trình không mở được."""
    USER = "Nguyen Van A"

    def __init__(self):
        self.attached, self.captured = [], []
        self.minimized = self.denied = False
        self.space = ("900 MB", "")

    running = staticmethod(lambda: [1, 2, 3])
    listed = staticmethod(lambda: {1, 2})
    admin = staticmethod(lambda: True)
    boxed = staticmethod(lambda: False)
    pid_of = staticmethod(lambda hwnd: hwnd // 10)
    level = staticmethod(lambda pid: 0 if pid in (1, 2) else 0x3000)
    modules = staticmethod(lambda pid: {"xajh.exe", "sbiedll.dll"})
    digest = staticmethod(lambda path: next(iter(source.BUILDS)))

    @staticmethod
    def windows():
        return [(10, BOXED, f"Sandbox:DefaultBox:{CLASS}", True), (20, BOXED, f"Sandbox:HopCuaThuNghiem:{CLASS}", True),
                (21, "", "Sandbox:HopCuaThuNghiem:IME", False), (90, "Ghi chú riêng", "Notepad", True)]

    def path_of(self, pid):
        return "" if pid == 3 else EXE

    def low_space(self, pid):
        return self.space

    def attach(self, pid):
        self.attached.append(pid)
        if pid == 2:
            raise PermissionError(13, "Từ chối ThuNghiem trong HopCuaThuNghiem", rf"C:\Users\{self.USER}\AppData\x.dll")

    def client(self, hwnd):
        return (1581, 900), self.minimized, 144

    def capture(self, hwnd):
        self.captured.append(hwnd)
        image = Image.new("RGB", (100, 50))
        if hwnd == 10:
            image.paste("white", (0, 0, 50, 50))
        return image


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(check.getpass, "getuser", return_value=FakeTools.USER))
        self.tools = FakeTools()

    def report(self, only=None, step=5):
        path = self.folder / "KetQua.txt"
        check.Check(path, tools=self.tools, step=step).run(only)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["KetQua.txt"])  # Đúng một file.
        return path.read_text(encoding="utf-8-sig")

    def test_report_answers_every_question(self):
        text = self.report()
        first, second, third = text.split("=== PID ")[1:]
        for part in ("Hộp Sandboxie: DefaultBox", "danh sách chọn game của tool: có", "SHA-256: KHỚP bản TNGH", "SbieDll.dll vào game: có",
                     "Gắn Frida: ĐƯỢC, đã gỡ ngay", "Chụp WGC: ĐƯỢC, 100x50", f"Sandbox:<DefaultBox>:{CLASS}",
                     "gửi thao tác vào cửa sổ: có"):
            self.assertIn(part, first)
        self.assertIn("Gắn Frida: KHÔNG ĐƯỢC. PermissionError", second)
        self.assertIn("TRỐNG MỘT MÀU", second)
        self.assertIn("Mở được tiến trình: KHÔNG", third)
        self.assertIn("Gắn Frida: BỎ QUA", third)
        self.assertEqual((self.tools.attached, self.tools.captured), ([1, 2], [10, 20]))
        self.assertIn("XONG", text)

    def test_file_has_nothing_personal(self):
        text = self.report()
        for word in ("ThuNghiem", "Nguyen", "Kiếm Ảnh", "D:\\", "C:\\", "Users", "Ghi chú", "AppData"):
            self.assertNotIn(word.lower(), text.lower())
        self.assertIn("hộp số 1 (tên tự đặt, đã che)", text)

    def test_errors_are_cleaned(self):
        for raw in (r"Unable to open '\\?\C:\Users\Lê Văn B\a b.dll' now", r"bad C:/Users/Lê Văn B/x", r"\Device\HarddiskVolume3\Users\Lê Văn B"):
            self.assertNotIn("Văn B", check.clean(raw))
        self.assertEqual(check.clean("tên abc, abcd", ["abc"]), "tên <đã che>, abcd")

    def test_minimized_window_and_low_memory_are_left_alone(self):
        self.tools.minimized, self.tools.space = True, ("20 MB", "sắp hết")
        text = self.report()
        self.assertEqual((self.tools.attached, self.tools.captured), ([], []))
        self.assertIn("đang THU NHỎ", text)
        self.assertIn("Khởi động lại game", text)

    def test_a_hung_attach_does_not_stop_the_report(self):
        self.tools.attach = lambda pid: time.sleep(2)
        text = self.report(only=1, step=0.1)
        self.assertIn("Gắn Frida: KHÔNG ĐƯỢC. TimeoutError", text)
        self.assertIn("XONG", text)

    def test_one_pid_only(self):
        self.report(only=2)
        self.assertEqual((self.tools.attached, self.tools.captured), ([2], [20]))
        self.assertEqual(check.pid_argument(["x", check.FLAG, "42"]), 42)
        self.assertIsNone(check.pid_argument(["x", check.FLAG]))

    def test_no_game_is_said_plainly(self):
        self.tools.running, self.tools.windows = lambda: [], lambda: []
        self.assertIn("KHÔNG THẤY xajh.exe", self.report())

    def test_the_tool_has_no_way_to_send_input(self):
        tree = ast.parse((ROOT / "kiem_tra_sandbox.py").read_text(encoding="utf-8"))
        used = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        used |= {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        banned = {*INPUT_NAMES, *CURSORLESS_NAMES, "PostMessage", "SendMessage", "SendInput", "SetCursorPos", "keybd_event", "mouse_event",
                  "SetForegroundWindow", "ShowWindow", "create_script", "WriteProcessMemory", "TerminateProcess"}
        self.assertEqual(used & banned, set())

    def test_package_has_the_launcher(self):
        build, bat = ((ROOT / "exe" / name).read_text(encoding="utf-8") for name in ("build.py", "KiemTraSandbox.bat"))
        self.assertIn("KiemTraSandbox.bat", build)
        self.assertIn("BAT_DAU_TAI_DAY.txt", build)
        self.assertIn(f"TNGH-Tool.exe\" {check.FLAG}", bat)
        self.assertTrue(bat.isascii())


if __name__ == "__main__":
    unittest.main()
