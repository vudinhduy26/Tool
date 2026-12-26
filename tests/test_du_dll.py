"""Gói EXE phải mở được trên Windows chưa cài Visual C++."""
import ctypes
import importlib.util
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import win32con
import win32gui

import win_input

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "exe" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kiem_dll = load("kiem_dll")
launch = load("launch")


class BundleDllTests(unittest.TestCase):
    def lost(self, files):
        dist = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in files:
            (dist / name).parent.mkdir(parents=True, exist_ok=True)
            (dist / name).touch()
        return kiem_dll.missing(dist, lambda p: files[p.relative_to(dist).as_posix()])

    def test_missing_dll_is_named_with_its_user(self):
        files = {"_internal/pythonwin/win32ui.pyd": {"mfc140u.dll", "kernel32.dll", "api-ms-win-crt-heap-l1-1-0.dll"}}
        self.assertEqual(self.lost(files), {"mfc140u.dll": ["_internal/pythonwin/win32ui.pyd"]})
        self.assertEqual(self.lost(files | {"_internal/MFC140u.dll": set()}), {})

    def test_dll_in_a_folder_windows_does_not_search_counts_as_missing(self):
        user = {"_internal/a/x.pyd": {"b.dll"}}
        self.assertEqual(self.lost(user | {"_internal/other/b.dll": set()}), {"b.dll": ["_internal/a/x.pyd"]})
        for place in ("_internal/a", "_internal/numpy.libs", "_internal/pywin32_system32"):
            self.assertEqual(self.lost(user | {f"{place}/b.dll": set()}), {}, place)

    def test_build_stops_on_a_missing_dll(self):
        with mock.patch.object(kiem_dll, "missing", return_value={"mfc140u.dll": ["win32ui.pyd"]}):
            with self.assertRaisesRegex(SystemExit, "mfc140u.dll: win32ui.pyd"):
                kiem_dll.check(Path("x"))

    def test_no_module_uses_win32ui(self):
        users = [p.name for p in ROOT.glob("*.py")
                 if re.search(r"^\s*(import|from) win32ui", p.read_text(encoding="utf-8"), re.M)]
        self.assertEqual(users, [])


class StartMessageTests(unittest.TestCase):
    def shown(self, exc):
        with mock.patch.object(launch.ctypes, "windll") as windll, self.assertRaises(SystemExit) as stop:
            with launch._startup_imports():
                raise exc
        self.assertEqual(stop.exception.code, 1)
        return windll.user32.MessageBoxW.call_args.args[1]

    def test_missing_dll_is_explained_in_vietnamese(self):
        text = self.shown(ImportError("DLL load failed while importing win32gui: not found", name="win32gui"))
        self.assertIn("Phần bị thiếu: win32gui", text)
        self.assertIn("Giải nén lại", text)
        self.assertNotIn("Media Feature Pack", text)
        self.assertIn("Media Feature Pack", self.shown(ImportError("DLL load failed", name="cv2")))
        self.assertIn("chưa mở được", self.shown(OSError(0, "thiếu", "a.dll", 126)))

    def test_long_wrapped_error_shows_only_its_cause(self):
        wrapped = ImportError("\n\nIMPORTANT: PLEASE READ THIS\n\nC:\\Users\\ai do")
        wrapped.__cause__ = ImportError("DLL load failed while importing _umath\nthêm", name="numpy._umath")
        text = self.shown(wrapped)
        self.assertIn("Phần bị thiếu: numpy._umath\n", text)
        self.assertTrue(text.endswith("Chi tiết: DLL load failed while importing _umath"))

    def test_other_errors_and_self_test_keep_the_original_error(self):
        with self.assertRaises(PermissionError), launch._startup_imports():
            raise PermissionError(13, "không có quyền")
        with mock.patch.object(launch, "SELF_TEST", True), self.assertRaises(ImportError), launch._startup_imports():
            raise ImportError("x")


class PrintWindowTests(unittest.TestCase):
    def setUp(self):
        # Cửa sổ của chính bài test, nằm ngoài màn hình.
        self.hwnd = win32gui.CreateWindowEx(win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE, "STATIC", "",
                                            win32con.WS_POPUP | win32con.SS_WHITERECT, -4000, -4000, 123, 57, 0, 0, 0, None)
        self.addCleanup(win32gui.DestroyWindow, self.hwnd)
        win32gui.CreateWindowEx(0, "STATIC", "", win32con.WS_CHILD | win32con.WS_VISIBLE | win32con.SS_BLACKRECT,
                                0, 0, 40, 20, self.hwnd, 0, 0, None)
        win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)

    def test_size_orientation_and_no_handle_leak(self):
        deadline = time.monotonic() + 5
        while True:  # DWM cần một khung hình để có nội dung cửa sổ vừa mở.
            win32gui.PumpWaitingMessages()
            img = win_input._print_window(self.hwnd, 123, 57)
            if img.getextrema() != ((0, 0),) * 3 or time.monotonic() > deadline:
                break
            time.sleep(0.02)
        self.assertEqual((img.mode, img.size), ("RGB", (123, 57)))
        black, white = img.getpixel((5, 5)), img.getpixel((100, 50))
        self.assertLess(max(black), min(white))  # Góc trên trái đen, góc dưới phải trắng: ảnh không bị lật.
        self.assertEqual(img.getpixel((5, 50)), white)
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        user32 = ctypes.WinDLL("user32")
        user32.GetGuiResources.argtypes = (ctypes.c_void_p, ctypes.c_uint)
        count = lambda: user32.GetGuiResources(kernel32.GetCurrentProcess(), 0)
        before = count()
        for _ in range(30):
            win_input._print_window(self.hwnd, 123, 57)
        self.assertLessEqual(count(), before + 2)


if __name__ == "__main__":
    unittest.main()
