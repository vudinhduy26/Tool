"""Chạy thử thật Túi B trên game giả (gia_lap_tui_b.py): chỉ đụng 5 món vừa mua, không chắc thì dừng trước khi hủy."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Tình huống: (số lần mua, món bị hủy, món vào Đế Vương, chữ phải có trong kết quả). Xếp để ba tiến trình chia đều.
ALL_BAD, MOVED = ["mới 0", "mới 2", "mới 3"], ["mới 1", "mới 4"]
CASES = {
    "đủ": (1, ALL_BAD, MOVED, "giữ 2, hủy 3; 4 món cũ còn nguyên"),
    "túi trống": (1, ALL_BAD, MOVED, "giữ 2, hủy 3; 0 món cũ còn nguyên"),
    "món cũ biến mất": (1, ["mới 0"], MOVED, "#8 vừa trống ngoài ý muốn"),
    "không hiện hộp hủy": (1, [], MOVED, "Không bấm Enter"),
    "hộp hủy lạ": (1, [], MOVED, "Game_BindDrop"),
    "món mới chen lên đầu": (1, [], [], "không phân biệt được món cũ và món mới"),
    "xem trước": (0, [], [], "Chưa bấm gì"),
    "về thiếu một món": (1, [], [], "thêm 4 ô có đồ, cần đúng 5"),
    "món mới thiếu dòng": (1, [], [], "đọc không chắc"),
    "không chuyển được": (1, [], [], "chưa chuyển được"),
    "đổi nhân vật": (1, [], [], "không phải '66B'"),
    "phím dừng": (1, [], [], "phím F12"),
    "hết tiền": (1, [], [], "Game_NoMoney"),
    "gõ sai số": (0, [], [], "Chưa bấm Mua"),
    "đồ ở trang dưới": (0, [], [], "Chưa bấm gì"),
    "ít ô trống": (0, [], [], "cần ít nhất 5"),
    "Đế Vương đầy": (0, [], [], "không còn ô trống"),
    "chuột trên game": (0, [], [], "Chuột thật"),
    "không chuyển món": (0, [], [], "không chuyển sang Túi Đế Vương"),
    "chuột dính sẵn": (0, [], [], "Chuột đang dính món của ô #1 Túi B ngoài lúc"),
    "cầm món khác": (1, [], [], "Chuột đang dính món của ô #7 Túi B, không phải ô #"),
    "không nhấc được": (1, [], [], "chuột không cầm món nào"),
    "không thả được": (1, [], [], "ĐANG DÍNH TRÊN CHUỘT: món của ô #"),
    "phím dừng khi cầm": (1, [], [], "ĐANG DÍNH TRÊN CHUỘT: món của ô #"),
    "tiếp tục": (0, ["mới 0", "mới 2", "mới 3", "mới 4"], ["mới 1"], "giữ 1, hủy 4; 2 món cũ còn nguyên"),
    "tiếp tục hai món": (0, ["mới 3", "mới 4"], [], "giữ 0, hủy 2; 2 món cũ còn nguyên"),
    "tiếp tục thiếu món": (0, [], [], "Không thấy: Lực Đạo + 113"),
    "tiếp tục trùng món cũ": (0, [], [], "không phân biệt được: Lực Đạo + 111"),
}


def play(cases):
    env = {**os.environ, "PYTHONUTF8": "1", "TNGH_SCAN_ONLY": "0", "TNGH_NO_BUY": "0",
           "PYTHONPATH": os.pathsep.join((str(HERE.parent), str(HERE)))}
    with tempfile.TemporaryDirectory() as folder:
        done = subprocess.run([sys.executable, str(HERE / "gia_lap_tui_b.py"), folder, *cases], env=env, cwd=HERE.parent,
                              capture_output=True, encoding="utf-8", timeout=240)
    runs = [json.loads(line[4:]) for line in done.stdout.splitlines() if line.startswith("JSON")]
    if [run["case"] for run in runs] != list(cases):
        raise AssertionError(f"{done.stdout}\n{done.stderr}")
    return {run["case"]: run for run in runs}


class BagRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        names = list(CASES)
        with ThreadPoolExecutor(4) as pool:
            parts = pool.map(play, [names[i::4] for i in range(4)])
        cls.runs = {case: run for part in parts for case, run in part.items()}

    def test_each_case_ends_as_expected(self):
        for case, (bought, destroyed, moved, text) in CASES.items():
            run = self.runs[case]
            with self.subTest(case):
                self.assertIn(text, run["result"])
                self.assertEqual(run["bought"], bought)
                self.assertEqual(run["destroyed"], destroyed)
                self.assertEqual([v for v in run["vault"].values() if v.startswith("mới")], moved)
                self.assertEqual(run["code"], 0 if case in ("đủ", "túi trống", "xem trước", "tiếp tục",
                                                           "tiếp tục hai món") else 1)

    def test_old_items_are_never_touched(self):
        for case, run in self.runs.items():
            with self.subTest(case):
                self.assertFalse([name for name in run["destroyed"] if not name.startswith("mới")])
                lost = {"cũ D"} if case == "món cũ biến mất" else set()  # Game giả tự làm mất, không phải tool.
                before = {name for name in run["before"].values() if not name.startswith("mới")}  # Lượt tiếp: món đã mua.
                self.assertEqual(before - set(run["after"].values()), lost)
                self.assertFalse([name for name in run["vault"].values() if name.startswith("cũ ")])

    def test_never_more_than_one_purchase_of_five(self):
        for case, run in self.runs.items():
            with self.subTest(case):
                self.assertLessEqual(run["bought"], 1)
                self.assertIn(run["qty"], ("1", "5"))
                self.assertNotIn("cấm", run["sent"])  # Chuột phải, lăn chuột, WM_CHAR.

    def test_nothing_is_sent_when_the_preview_refuses(self):
        for case in ("xem trước", "đồ ở trang dưới", "ít ô trống", "Đế Vương đầy", "chuột trên game", "không chuyển món",
                     "chuột dính sẵn", "tiếp tục thiếu món", "tiếp tục trùng món cũ"):
            with self.subTest(case):
                self.assertEqual((self.runs[case]["sent"], self.runs[case]["enters"]), ([], 0))

    def test_one_attach_pictures_and_untouched_config(self):
        for case, run in self.runs.items():
            with self.subTest(case):
                self.assertLessEqual(run["attaches"], 1)
                self.assertTrue(run["untouched"])
                clicks = sum("ĐÃ BẤM lần" in line for line in run["log"].splitlines())
                self.assertEqual(sum(name.endswith("_sau.png") for name in run["files"]), clicks)
                self.assertGreaterEqual(sum(name.endswith("_truoc.png") for name in run["files"]), clicks)

    def test_preview_prints_the_plan(self):
        log = self.runs["xem trước"]["log"]
        for text in ("Dùng 4/130", "ô #8: cũ D", "một lượt 5 món 'Áo hai'", "nút Mua số 2", "Lực Đạo từ 400 (bắt buộc)",
                     "[Hoa Sơn]Hữu Phong từ +3", "bắt đầu từ ô #2"):
            self.assertIn(text, log)


if __name__ == "__main__":
    unittest.main()
