"""Lệnh chạy thử thật: giới hạn bấm, đúng nhân vật, dừng an toàn. F9 thật chạy trên game giả (gia_lap_thu_that.py)."""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image

import thu_that as trial

HERE = Path(__file__).resolve().parent
NEN = "LouLx Game - VN - Kiếm Ảnh Tình Xưa - Nhên"
CASES = ("xem trước", "không đạt", "đạt sẵn", "đạt sau 2", "đổi nhân vật", "sai nhân vật", "sai PID", "hộp lạ", "hộp có sẵn",
         "hộp thường", "thiếu ngay", "hết nguyên liệu", "không đọc được nguyên liệu", "đổi món", "phím dừng", "không đổi",
         "chưa mở bảng", "khác món", "đổi OPT trước khi bấm", "chỉ OCR", "chủ xác nhận", "chủ xác nhận thiếu")


def play(cases):
    env = {**os.environ, "PYTHONUTF8": "1", "TNGH_SCAN_ONLY": "0", "PYTHONPATH": os.pathsep.join((str(HERE.parent), str(HERE)))}
    with tempfile.TemporaryDirectory() as folder:
        done = subprocess.run([sys.executable, str(HERE / "gia_lap_thu_that.py"), folder, *cases], env=env, cwd=HERE.parent,
                              capture_output=True, encoding="utf-8", timeout=100)
    runs = [json.loads(line[4:]) for line in done.stdout.splitlines() if line.startswith("JSON")]
    if [run["case"] for run in runs] != list(cases):
        raise AssertionError(f"{done.stdout}\n{done.stderr}")
    return {run["case"]: run for run in runs}


class WeaponRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with ThreadPoolExecutor(3) as pool:
            parts = pool.map(play, (CASES[::3], CASES[1::3], CASES[2::3]))
        cls.runs = {case: run for part in parts for case, run in part.items()}

    def check(self, case, clicks, code, *texts):
        run = self.runs[case]
        with self.subTest(case):
            self.assertEqual((len(run["clicks"]), run["code"]), (clicks, code), run["result"])
            self.assertTrue(all(p == run["button"] for p in run["clicks"]))
            self.assertTrue(run["untouched"])
            for text in texts:
                self.assertIn(text, run["result"])
            for n in range(1, clicks + 1):
                self.assertIn(f"lan_{n}_truoc.png", run["files"])
                self.assertIn(f"lan_{n}_sau.png", run["files"])
        return run

    def test_preview_prints_the_plan_and_never_clicks(self):
        run = self.check("xem trước", 0, 0, "Chưa bấm gì")
        for text in ("Vũ khí trong ô: Xích Ma Luyện Hồn", "OPT hiện tại: Lực Đạo + 100", "[Võ Đang]Trùng Kiếm+1",
                     "Lực Đạo từ 500 (bắt buộc)", "có 30, mỗi lần cần 10", "tối đa 3 lần"):
            self.assertIn(text, run["log"])

    def test_three_clicks_at_most_then_the_last_result_is_read(self):
        self.check("không đạt", 3, 0, "đã bấm 3 lần", "trước khi bấm: Lực Đạo + 100", "sau lần 3: Lực Đạo + 103")

    def test_stops_as_soon_as_the_filter_matches(self):
        self.check("đạt sẵn", 0, 0, "đạt bộ lọc")
        self.check("đạt sau 2", 2, 0, "sau lần 2: Lực Đạo + 900", "ĐẠT")

    def test_wrong_character_or_window(self):
        self.check("sai nhân vật", 0, 1, "'66B'", "Chưa bấm gì")
        self.check("sai PID", 0, 1, "Không thấy cửa sổ")
        self.check("đổi nhân vật", 1, 1, "không phải 'Nhên'")

    def test_unknown_boxes(self):
        self.check("hộp có sẵn", 0, 1, "Game_InviteTeam")
        self.check("hộp lạ", 1, 1, "Game_BindConfirm")
        self.check("hộp thường", 3, 0)

    def test_materials(self):
        self.check("thiếu ngay", 0, 1, "có 0, cần 10")
        self.check("hết nguyên liệu", 2, 1, "có 3, cần 10")
        self.check("không đọc được nguyên liệu", 0, 1, "Không đọc chắc")
        self.assertIn("đọc từ chữ trong game (Frida): 30/10", self.runs["không đạt"]["log"])
        self.assertIn("đọc bằng OCR: 30/10", self.check("chỉ OCR", 3, 0)["log"])

    def test_count_confirmed_by_the_owner_is_logged_and_reduced_by_each_click(self):
        run = self.check("chủ xác nhận", 3, 0)
        for text in ("CHỦ XÁC NHẬN BẰNG MẮT: --nguyen-lieu 229173/10", "đã bấm 2 lần, còn tính là 229153"):
            self.assertIn(text, run["log"])
        self.check("chủ xác nhận thiếu", 1, 1, "có 5, cần 10")
        self.assertNotIn("CHỦ XÁC NHẬN", self.runs["không đạt"]["log"])

    def test_other_reasons_to_stop(self):
        self.check("đổi món", 1, 1, "Kiếm khác")
        self.check("phím dừng", 1, 1, "phím F12")
        self.check("không đổi", 1, 1, "kết quả cũ")
        self.check("chưa mở bảng", 0, 1)

    def test_only_the_permitted_item_is_reforged(self):
        self.check("khác món", 0, 1, "khác món được phép đúc")
        self.check("đổi OPT trước khi bấm", 0, 1, "khác món được phép đúc")


class MaterialPictureTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("rapidocr"), "cần rapidocr")
    def test_ocr_fallback_on_the_real_picture(self):
        """Ảnh thật của Nhên 24/12 00:03: chữ 229173/10 đè lên biểu tượng cuộn, bản b4247b4 từ chối."""
        from layout_source import Frame
        from ocr_engine import VietnameseOCREngine
        engine = VietnameseOCREngine()
        engine.ensure_loaded()
        image = Image.open(HERE / "data" / "nguyen_lieu_20261224.png")
        item = {"name": "Img_Item", "shown": True}
        # Img_Item theo log: (170, 31, 28, 28) trong hộp ở (92, 108), nhân 1,5 px; ảnh cắt từ (330, 190).
        snap = SimpleNamespace(dialog=lambda _kind: {"controls": [item]},
                               control_frame=lambda *_a: Frame((92 + 170) * 1.5 - 4 - 330, (108 + 31) * 1.5 - 1.5 - 190, 42, 42))
        found = trial.WeaponTrial.material_ocr(SimpleNamespace(app=SimpleNamespace(ocr=engine)), image, (0, 0), snap)
        self.assertEqual(found, (229173, 10))

    def test_ocr_needs_two_clear_reads_that_agree(self):
        from layout_source import Frame
        snap = SimpleNamespace(dialog=lambda _kind: {"controls": [{"name": "Img_Item", "shown": True}]},
                               control_frame=lambda *_a: Frame(60, 20, 42, 42))
        for reads, wanted in (((["229173/10"], ["22917.3/10"], [], ["229173/10"]), (229173, 10)),
                              ((["229173/10"], [], [], []), None),
                              ((["229173/10"], ["229173/10"], ["29173/10"], []), None),
                              (([], None, ["229173"], []), None)):
            ocr = Mock(recognize_image=Mock(side_effect=[(r, None, 0) for r in reads]))
            found = trial.WeaponTrial.material_ocr(SimpleNamespace(app=SimpleNamespace(ocr=ocr)),
                                                   Image.new("RGB", (200, 90)), (0, 0), snap)
            self.assertEqual(found, wanted, reads)


class RuleTests(unittest.TestCase):
    def test_confirmed_material_only_for_the_weapon_command(self):
        weapon = ["--thu", "vu-khi", "--pid", "5", "--nhan-vat", "Nhên", "--cau-hinh", "."]
        self.assertEqual(trial.parse_args([*weapon, "--nguyen-lieu", "229173/10"]).material, (229173, 10))
        for bad in ([*weapon, "--nguyen-lieu", "229173"], [*weapon, "--nguyen-lieu", "5/0"],
                    ["--thu", "tui-b", "--pid", "5", "--nhan-vat", "66B", "--cau-hinh", ".", "--nguyen-lieu", "9/1"]):
            with self.subTest(bad), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                trial.parse_args(bad)

    def test_character_comes_from_the_end_of_the_title(self):
        for title, name in ((NEN, "Nhên"), ("LouLx Game - VN - Kiếm Ảnh Tình Xưa - 66B  [ID:1050758]", "66B"),
                            (NEN + "2", "Nhên2"), ("LouLx Game", ""), ("", ""), (NEN.replace("ê", "e\u0302"), "Nhên")):
            with self.subTest(title):
                self.assertEqual(trial.character_of(title), name)

    def test_each_part_belongs_to_one_character(self):
        base = ["--pid", "5", "--cau-hinh", "."]
        self.assertFalse(trial.parse_args(["--thu", "vu-khi", "--nhan-vat", "Nhên", *base]).real)
        self.assertTrue(trial.parse_args(["--thu", "tui-b", "--nhan-vat", "66B", "--bam-that", *base]).real)
        for bad in (["--thu", "vu-khi", "--nhan-vat", "66B", *base], ["--thu", "tui-b", "--nhan-vat", "Nhên", *base],
                    ["--thu", "vu-khi", *base], ["--thu", "vu-khi", "--nhan-vat", "Nhên", "--cau-hinh", "."],
                    ["--nhan-vat", "Nhên", *base]):
            with self.subTest(bad), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                trial.parse_args(bad)

    def test_a_real_weapon_run_needs_the_item(self):
        base = ["--thu", "vu-khi", "--nhan-vat", "Nhên", "--pid", "5", "--cau-hinh", ".", "--bam-that"]
        self.assertTrue(trial.parse_args([*base, "--mon", "Sinh Lực + 5957"]).real)
        for bad in (base, [*base, "--mon", " ; "]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                trial.parse_args(bad)

    def test_items_compare_by_every_opt_and_skill(self):
        item = "Sinh Lực + 5957; Kháng Hỏa + 20%; [Hoa Sơn]Già Nguyệt+1"
        self.assertEqual(trial.item_parts(item), trial.item_parts("[Hoa Sơn] Già Nguyệt+1;Kháng Hỏa +20%;Sinh Lực+5957"))
        for other in ("Sinh Lực + 5957; Kháng Hỏa + 20%", item.replace("20%", "20"), item.replace("+1", "+2"),
                      item + "; Kháng Hỏa + 20%"):
            self.assertNotEqual(trial.item_parts(item), trial.item_parts(other))

    def test_guard_checks_pid_title_and_stop(self):
        guard = trial.Guard(5, "Nhên", Mock(), title_of=lambda _h: NEN, pid_of=lambda h: h)
        guard.check(5)
        with self.assertRaisesRegex(trial.Refused, "PID"):
            guard.check(6)
        guard.stop("phím F12")
        with self.assertRaisesRegex(trial.Refused, "F12"):
            guard.check(5)

    def test_hidden_boxes_do_not_count(self):
        guard = trial.Guard(5, "Nhên", Mock(), title_of=lambda _h: NEN, pid_of=lambda h: h)
        def snap(*names, layer=True, held=None):
            return SimpleNamespace(dialogs=[{"name": n, "id": "0x1", "kind": None, "layer": layer} for n in names],
                                   held=lambda: held)
        guard.dialogs(snap("Win_Main"))
        guard.dialogs(snap("Game_Quit", layer=False))
        guard.dialogs(snap("Game_DropItem"), expected={"Game_DropItem"})
        with self.assertRaisesRegex(trial.Refused, "Win_La"):
            guard.dialogs(snap("Win_Main", "Win_La"))
        cell = ("Win_Inventory", "Item_00")
        guard.dialogs(snap("Win_Main", held=cell), holding=cell)
        for holding in (None, ("Win_Inventory", "Item_01"), ("Win_InventoryExtra1", "Item_00")):
            with self.assertRaisesRegex(trial.Refused, "món của ô #1 Túi B"):
                guard.dialogs(snap("Win_Main", held=cell), holding=holding)


if __name__ == "__main__":
    unittest.main()
