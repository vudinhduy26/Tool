import unittest
from types import SimpleNamespace

from PIL import Image

from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab
from config import AppConfig, WeaponSkillFilter
from weapon_scan import WeaponReading, evaluate_weapon_reading, parse_weapon_skill


# Dòng kỹ năng trích nguyên văn từ logs/2026-12-18.log, kèm số dòng trong log.
MATCHES = (
    (4796, "[Hoa Son]Hüu Phong+3", "Hoa Sơn", "Hữu Phong"),
    (5433, "[H03 Son]HüuPhong+3", "Hoa Sơn", "Hữu Phong"),
    (7019, "[Hoa Son]HüuPhong+3", "Hoa Sơn", "Hữu Phong"),
    (1299, "[Hånh Son]8it Phuong+3", "Hành Sơn", "Bát Phương"),
    (1971, "(Hanh Son]8it Phuong+3", "Hành Sơn", "Bát Phương"),
    (2402, "[Hänh Son]8it Phuong+3", "Hành Sơn", "Bát Phương"),
    (8969, "[Hinh Son]8it Phuong+3", "Hành Sơn", "Bát Phương"),
)
OTHER_SKILLS = (
    (349, "(Hänh Son]flgu Phong+3", "Hành Sơn", "Bát Phương", 3),
    (5536, "(Hanh Son]flgy Phong+3", "Hành Sơn", "Bát Phương", 3),
    (3176, "[Thiéu Lâm ]Cung Phong+3", "Hoa Sơn", "Hữu Phong", 3),
    (383, "[Hoa Son]Phong Tong+2", "Hoa Sơn", "Hữu Phong", 2),
    (5029, "(Hoa Son]Thanh PhongTóng+3", "Hoa Sơn", "Hữu Phong", 3),
    (2284, "[Hoa Son]Phong Luu Vin+3", "Hoa Sơn", "Hữu Phong", 3),
)

PHUONG_NIET_BAN_OCR = (
    ("00:36:45", "(Dôc CöjPhurong Niét Bàn+3"),
    ("05:22:45", "[Dôc CojPhurong Niét Bàn+3"),
    ("06:06:37", "[Dôc C8]Phugng Niét Bàn+3"),
    ("07:55:40", "(Dôc Co]Phurong Niét Bàn+3"),
    ("08:48:10", "(Dôc Co]Phurong Niêt Bàn+3"),
    ("10:01:57", "[Dôc Co]Phuong Niét Bàn+3"),
)


def bag_match(line, sect, skill, level=3):
    cfg = BagFilterConfig(
        sect_filter_enabled=True, selected_sects=[sect], sect_skills={sect: skill},
        sect_min_level=level,
    )
    return BagFilterTab._check_sect_skill_match(SimpleNamespace(config=cfg), [line])


def weapon_matches(line, sect, skill, level=3):
    cfg = AppConfig(weapon_use_opts=False, weapon_skill_filter=WeaponSkillFilter(True, sect, skill, level))
    image = Image.new("RGB", (1, 1))
    reading = WeaponReading(image, image, [], parse_weapon_skill(line))
    return evaluate_weapon_reading(cfg, reading).is_match


class SharedSkillOCRTests(unittest.TestCase):
    def test_december_16_phuong_niet_ban(self):
        for time, line in PHUONG_NIET_BAN_OCR:
            with self.subTest(time=time, line=line):
                self.assertIsNotNone(bag_match(line, "Độc Cô", "Phượng Niết Bàn"))
                self.assertTrue(weapon_matches(line, "Độc Cô", "Phượng Niết Bàn"))

    def test_fuzzy_sect_prefix_with_lost_closing_bracket(self):
        for closer in ("j", "J", "I", "l", ""):
            for name in ("Phurong Niét Bàn", "phurong niét bàn"):
                with self.subTest(closer=closer, name=name):
                    line = f"(Dôc C8{closer}{name}+3"
                    self.assertIsNotNone(bag_match(line, "Độc Cô", "Phượng Niết Bàn"))
                    self.assertTrue(weapon_matches(line, "Độc Cô", "Phượng Niết Bàn"))

    def test_similar_names_from_same_sect_do_not_match(self):
        for sect, wanted, other in (
            ("Hoa Sơn", "Hữu Phong", "Ngự Phong"),
            ("Hoa Sơn", "Hữu Phong", "flgu Phong"),
            ("Hoa Sơn", "Hữu Phong", "Cuồng Phong"),
            ("Độc Cô", "Phượng Niết Bàn", "Phượng Cửu Thiên"),
            ("Độc Cô", "Phượng Niết Bàn", "Phượng Vũ Phi"),
            ("Độc Cô", "Phượng Niết Bàn", "Phugng Vu Phi"),
            ("Hành Sơn", "Bát Phương", "Phong Tống"),
            ("Hành Sơn", "Bát Phương", "Thanh Phong Tống"),
        ):
            with self.subTest(sect=sect, wanted=wanted, other=other):
                line = f"[{sect}]{other}+3"
                self.assertIsNone(bag_match(line, sect, wanted))
                self.assertFalse(weapon_matches(line, sect, wanted))

    def test_long_skill_name_edit_budget(self):
        for line, expected in (
            ("[Độc Cô]Phuoong Niat Ban+3", True),
            ("[Độc Cô]Phuoong Niat Bax+3", False),
        ):
            with self.subTest(line=line):
                self.assertEqual(bool(bag_match(line, "Độc Cô", "Phượng Niết Bàn")), expected)
                self.assertEqual(weapon_matches(line, "Độc Cô", "Phượng Niết Bàn"), expected)


class BagSkillOCRTests(unittest.TestCase):
    def test_log_variants_match_full_skill_names(self):
        for row, line, sect, skill in MATCHES:
            with self.subTest(row=row, line=line):
                self.assertEqual(bag_match(line, sect, skill), (0, f"[{sect}] {skill} +3", 3.0))

    def test_log_variants_of_other_skills_do_not_match(self):
        for row, line, sect, skill, level in OTHER_SKILLS:
            with self.subTest(row=row, line=line):
                self.assertIsNone(bag_match(line, sect, skill, level))

    def test_level_is_read_separately_from_name(self):
        for suffix, level in (("+2", 2), ("+l", 1), ("+]", 1), (" 3", 3), ("+8", 3)):
            with self.subTest(suffix=suffix):
                line = "[Hinh Son]8it Phuong" + suffix
                self.assertEqual(bag_match(line, "Hành Sơn", "Bát Phương", level)[2], level)
        for suffix in ("+2", "+4", "3", ""):
            with self.subTest(suffix=suffix):
                self.assertIsNone(bag_match("[Hinh Son]8it Phuong" + suffix, "Hành Sơn", "Bát Phương"))

    def test_no_brackets_and_extra_punctuation(self):
        self.assertIsNotNone(bag_match("HoaSon Hűu-Phong+3", "Hoa Sơn", "Hữu Phong"))
        self.assertIsNone(bag_match("HoaSon X Hűu-Phong+3", "Hoa Sơn", "Hữu Phong"))


class WeaponSkillOCRTests(unittest.TestCase):
    def test_log_variants_match_full_skill_names(self):
        for row, line, sect, skill in MATCHES:
            with self.subTest(row=row, line=line):
                self.assertEqual(parse_weapon_skill(line).level, 3)
                self.assertTrue(weapon_matches(line, sect, skill))

    def test_log_variants_of_other_skills_do_not_match(self):
        for row, line, sect, skill, level in OTHER_SKILLS:
            with self.subTest(row=row, line=line):
                self.assertIsNotNone(parse_weapon_skill(line))
                self.assertFalse(weapon_matches(line, sect, skill, level))

    def test_level_requires_plus_and_keeps_multi_digit_values(self):
        self.assertFalse(weapon_matches("[H03 Son]HüuPhong+2", "Hoa Sơn", "Hữu Phong"))
        self.assertEqual(parse_weapon_skill("[H03 Son]HüuPhong + 13").level, 13)
        self.assertIsNone(parse_weapon_skill("[H03 Son]HüuPhong 3"))
        self.assertIsNone(parse_weapon_skill("[H03 Son]HüuPhong+l"))

    def test_right_skill_from_wrong_sect_does_not_match(self):
        line = "[Hoa Son]Bát Phương+3"
        self.assertFalse(weapon_matches(line, "Hành Sơn", "Bát Phương"))
        self.assertIsNone(bag_match(line, "Hành Sơn", "Bát Phương"))
