"""Gói gửi máy khác không có lệnh bấm thật trên nhân vật của chủ, và mở ra ở chế độ không đụng đồ."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from bag_config import BagFilterConfig, placed

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("may_khac", ROOT / "exe" / "may_khac.py")
may_khac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(may_khac)


class PackageTests(unittest.TestCase):
    def test_package_content(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        doc = (ROOT / "exe" / "DOC_TRUOC.txt").read_text(encoding="utf-8")
        with zipfile.ZipFile(folder / "a.zip", "w") as z:
            for name, data in (("TNGH-Tool.exe", "x"), ("TNGH-Thu.exe", "y"), ("_internal/a.dll", "z"), ("DOC_TRUOC.txt", doc)):
                z.writestr("TNGH-Tool/" + name, data)
        may_khac.make(folder / "a.zip", folder / "b.zip")
        with zipfile.ZipFile(folder / "b.zip") as z:
            self.assertEqual(sorted(z.namelist()), [f"TNGH-Tool/{n}" for n in (
                "DOC_TRUOC.txt", "TNGH-Tool.exe", "_internal/a.dll", "bag_config.json")])
            text = z.read("TNGH-Tool/DOC_TRUOC.txt").decode("utf-8")
            (folder / "bag_config.json").write_bytes(z.read("TNGH-Tool/bag_config.json"))
        for word in ("TNGH-Thu", "66B", "Nhen", "--thu", "de len thu muc cu"):
            self.assertNotIn(word, text)
        for word in ("--kiem-tra-doc", "--self-test", "thu muc MOI", "Do may nay", "Tao file gui ve"):
            self.assertIn(word, text)
        c = BagFilterConfig.load(folder / "bag_config.json")
        self.assertEqual((c.auto_buy_enabled, c.scan_only, c.frida_layout_mode, c.auto_arrange_windows), (False, True, True, False))
        self.assertTrue(all(placed(c, name) for name in ("bag_grid_region", "sort_btn_point", "destroy_btn_point")))
        self.assertEqual((c.shop_items, c.keep_layout_bag), ([], ""))

    def test_main_exe_refuses_the_trial_command(self):
        code = (f"import sys, runpy; sys.frozen = True; sys.executable = r'C:\\x\\TNGH-Tool.exe'; "
                f"sys.argv = ['x', '--thu', 'vu-khi']; runpy.run_path(r'{ROOT / 'exe' / 'launch.py'}')")
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8",
                              env={**__import__("os").environ, "PYTHONUTF8": "1"}, timeout=30)
        self.assertEqual(done.returncode, 1)
        self.assertIn("không có lệnh chạy thử thật", done.stderr)


if __name__ == "__main__":
    unittest.main()
