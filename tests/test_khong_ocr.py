"""Tool không còn OCR: không mã nào nạp thư viện OCR, không danh sách cài đặt nào kéo chúng về."""
import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GONE = {"rapidocr", "onnxruntime", "shapely", "pyclipper", "omegaconf", "ocr_engine", "bag_tooltip"}


class NoOcrTests(unittest.TestCase):
    def test_no_module_imports_an_ocr_library(self):
        files = [*ROOT.glob("*.py"), *(ROOT / "exe").glob("*.py"), *(ROOT / "tests").glob("*.py")]
        self.assertGreater(len(files), 50)
        for path in files:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else (
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
                self.assertFalse({n.split(".")[0] for n in names} & GONE, path.name)

    def test_no_install_list_brings_one_back(self):
        lists = [*ROOT.glob("requirements*.txt"), ROOT / "exe" / "requirements.lock", ROOT / "exe" / "build.py",
                 ROOT / "CaiDat.bat"]
        self.assertEqual(len(lists), 6)
        for path in lists:
            self.assertIsNone(re.search("rapidocr|onnxruntime|VietnameseOCREngine", path.read_text(encoding="utf-8-sig")), path.name)


if __name__ == "__main__":
    unittest.main()
