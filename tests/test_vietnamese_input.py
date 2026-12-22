"""Nhập OPT/kỹ năng có dấu tiếng Việt: giữ nguyên khi lưu, khớp đúng chuỗi Frida (dựng sẵn) trên cả ba tab."""
import json
import tempfile
import unicodedata
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab
from config import AppConfig, StatRule, WeaponSkillFilter
from matcher import evaluate_ocr_lines
from tu_linh_tab import TuLinhConfig, TuLinhTab
from weapon_scan import WeaponReading, evaluate_weapon_reading, parse_weapon_skill

NFD = lambda text: unicodedata.normalize("NFD", text)  # Kiểu dán từ một số trình soạn thảo/bộ gõ.
FRIDA = ["Lực Đạo + 210", "Ngoại Công + 1227", "Sinh Lực + 8495", "Kháng Thổ+ 20%"]


def match(name, ignore, lines=FRIDA, min_value=200):
    return evaluate_ocr_lines(lines, [StatRule(name=name, min_value=min_value, required=True)], 1, ignore).is_match


class MatchTests(unittest.TestCase):
    def test_accented_names_match_frida_text_with_or_without_ignoring_diacritics(self):
        for ignore in (True, False):
            for name in ("Lực Đạo", NFD("Lực Đạo"), "  Lực   Đạo ", "LỰC ĐẠO", "lực đạo", "Ngoại Công",
                         NFD("Ngoại Công"), "Nội Công | Ngoại Công", "Nội Công|Ngoại Công"):
                with self.subTest(ignore=ignore, name=name):
                    self.assertTrue(match(name, ignore))

    def test_d_with_stroke_and_wrong_diacritics(self):
        self.assertTrue(match("Lực đạo", False))
        self.assertFalse(match("Lực Dao", False))   # Tôn trọng 'không bỏ qua dấu': Đ khác D.
        self.assertTrue(match("Lực Dao", True))
        self.assertFalse(match("Nội Công", False))  # Không có dòng Nội Công.

    def test_old_unaccented_filters_still_work_when_ignoring_diacritics(self):
        self.assertTrue(match("Luc Dao", True))
        self.assertTrue(match("Ngoai Cong", True))
        self.assertFalse(match("Luc Dao", False))

    def test_value_threshold_still_applies(self):
        self.assertFalse(match("Lực Đạo", True, min_value=300))


def bag_tab(**cfg):
    tab = BagFilterTab.__new__(BagFilterTab)
    tab.config = BagFilterConfig(sect_filter_enabled=True, selected_sects=["Hoa Sơn", "Thiếu Lâm", "Hành Sơn"],
                                 sect_min_level=3, **cfg)
    return tab


class BagSkillTests(unittest.TestCase):
    def test_sect_skills_with_diacritics_and_several_names(self):
        tab = bag_tab(sect_skills={"Hoa Sơn": "Hữu Phong | Cuồng Phong", "Thiếu Lâm": NFD("Cuồng Phong"),
                                   "Hành Sơn": "  Bát   Phương "})
        for line in ("[Hoa Sơn]Hữu Phong+3", "[Hoa Sơn]Cuồng Phong+3", "[Thiếu Lâm ]Cuồng Phong+3",
                     "[Hành Sơn]Bát Phương +3"):
            with self.subTest(line=line):
                self.assertIsNotNone(tab._check_sect_skill_match([line]))
        for line in ("[Hoa Sơn]Tiêu Sử+3", "[Hành Sơn]Bát Phương +2", "[Đường Môn]Hữu Phong+3"):
            with self.subTest(line=line):
                self.assertIsNone(tab._check_sect_skill_match([line]))

    def test_old_unaccented_skill_names_still_match(self):
        tab = bag_tab(sect_skills={"Hoa Sơn": "Huu Phong", "Thiếu Lâm": "", "Hành Sơn": "Bat Phuong"})
        self.assertIsNotNone(tab._check_sect_skill_match(["[Hoa Sơn]Hữu Phong+3"]))
        self.assertIsNotNone(tab._check_sect_skill_match(["[Hành Sơn]Bát Phương +3"]))


class WeaponSkillTests(unittest.TestCase):
    def reading(self, skill):
        image = Mock()
        return WeaponReading(image, image, FRIDA + ["Bạo Kích + 360"], parse_weapon_skill(skill))

    def test_accented_skill_filter(self):
        for name in ("Hữu Phong | Cuồng Phong", NFD("Cuồng Phong"), "Huu Phong|Cuong Phong"):
            cfg = AppConfig(weapon_use_opts=False, weapon_skill_filter=WeaponSkillFilter(True, "Hoa Sơn", name, 3))
            with self.subTest(name=name):
                self.assertTrue(evaluate_weapon_reading(cfg, self.reading("[Hoa Sơn]Cuồng Phong+3")).is_match)
                self.assertFalse(evaluate_weapon_reading(cfg, self.reading("[Hoa Sơn]Cuồng Phong+2")).is_match)
                self.assertFalse(evaluate_weapon_reading(cfg, self.reading("[Hoa Sơn]Già Nguyệt+3")).is_match)

    def test_accented_opt_rules(self):
        cfg = AppConfig(weapon_use_opts=True, rules=[StatRule(name="Lực Đạo", min_value=200, required=True),
                                                     StatRule(name=NFD("Ngoại Công"), min_value=1000)],
                        min_matched_rules=2, weapon_skill_filter=WeaponSkillFilter(False, "", "", 1))
        self.assertTrue(evaluate_weapon_reading(cfg, self.reading("[Hoa Sơn]Hữu Phong+1")).is_match)


class TuLinhMatchTests(unittest.TestCase):
    def test_accented_profile_rules(self):
        lines = ["Sinh Lực + 300", "Sát Thương Thổ + 120", "Giảm Kháng Thổ + 15%", "Thể Phách + 50"]
        rules = [StatRule(name="Sát Thương Thổ", required=True), StatRule(name=NFD("Giảm Kháng Thổ"), required=True),
                 StatRule(name="Sinh Lực", required=True)]
        for ignore in (True, False):
            self.assertTrue(evaluate_ocr_lines(lines, rules, 3, ignore).is_match)


class SaveReloadTests(unittest.TestCase):
    NAMES = ["Lực Đạo", NFD("Ngoại Công"), "Hữu Phong | Cuồng Phong", "Bát Phương"]

    def test_all_three_configs_keep_names_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            bag_path = Path(tmp) / "bag_config.json"
            bag = BagFilterConfig(rules=[StatRule(name=n) for n in self.NAMES],
                                  sect_skills={"Hoa Sơn": "Hữu Phong | Cuồng Phong", "Hành Sơn": "Bát Phương"})
            bag.save(bag_path)
            loaded = BagFilterConfig.load(bag_path)
            self.assertEqual([r.name for r in loaded.rules], self.NAMES)
            self.assertEqual(loaded.sect_skills["Hoa Sơn"], "Hữu Phong | Cuồng Phong")
            self.assertIn("Lực Đạo", bag_path.read_text(encoding="utf-8"))  # Lưu chữ có dấu, không mã \\u.

            app_path = Path(tmp) / "config.json"
            cfg = AppConfig(rules=[StatRule(name=n) for n in self.NAMES],
                            weapon_skill_filter=WeaponSkillFilter(True, "Hoa Sơn", "Cuồng Phong", 3))
            cfg.save(app_path)
            loaded = AppConfig.load(app_path)
            self.assertEqual([r.name for r in loaded.rules], self.NAMES)
            self.assertEqual(loaded.weapon_skill_filter.name, "Cuồng Phong")

            tl_path = Path(tmp) / "tu_linh_config.json"
            tl = TuLinhConfig()
            tl.current_profile().rules = [StatRule(name=n) for n in self.NAMES]
            tl.save(tl_path)
            self.assertEqual([r.name for r in TuLinhConfig.load(tl_path).current_profile().rules], self.NAMES)

    def test_add_rule_keeps_what_was_typed_or_pasted(self):
        for typed in ("Lực Đạo", NFD("Ngoại Công"), "Hữu Phong | Cuồng Phong"):
            tab = BagFilterTab.__new__(BagFilterTab)
            tab.config = BagFilterConfig(rules=[])
            tab.var_new_name = SimpleNamespace(get=lambda t=typed: f"  {t}  ")
            tab.var_new_min = SimpleNamespace(get=lambda: "200", set=lambda v: None)
            tab.var_new_req = SimpleNamespace(get=lambda: True, set=lambda v: None)
            tab._refresh_rules_tree = tab.sync_ui_to_config = lambda: None
            tab._add_rule()
            self.assertEqual(tab.config.rules[-1].name, typed)  # Chỉ bỏ khoảng trắng hai đầu, không bỏ dấu.

            tl = TuLinhTab.__new__(TuLinhTab)
            tl.config = TuLinhConfig()
            tl.config.current_profile().rules = []
            tl.var_new_name, tl.var_new_min, tl.var_new_req = tab.var_new_name, tab.var_new_min, tab.var_new_req
            tl._refresh_rules_tree = tl.sync_ui_to_config = lambda: None
            tl._add_rule()
            self.assertEqual(tl.config.current_profile().rules[-1].name, typed)


if __name__ == "__main__":
    unittest.main()
