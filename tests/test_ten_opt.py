"""Mỗi luật chỉ khớp đúng dòng OPT mang tên đó, trên cả ba tab."""
import json
import unittest
from pathlib import Path
from unittest.mock import Mock

from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab
from config import AppConfig, StatRule, WeaponSkillFilter
from matcher import evaluate_ocr_lines, opt_name
from weapon_scan import WeaponReading, evaluate_weapon_reading, parse_weapon_skill

# Log thật 27/12 14:08:03, lần #65, và bộ lọc lúc đó.
LINES_65 = ["Sinh Lực + 8494", "Thể Phách + 293", "Lực Đạo + 292", "Nghạnh Trực + 768", "Tỷ lệ nhân vật Cương Trực + 5%"]
RULES = [StatRule(name, value, required) for name, value, required in (
    ("Lực Đạo", None, True), ("Ngoại Công", None, False), ("Cương Trực", 1.0, True),
    ("Tỷ lệ nhân vật Cương Trực", 1.0, False), ("Tỷ lệ nhân vật Nghạnh Trực", None, False), ("Nghạnh Trực", None, True),
    ("Thể Phách", None, False), ("Sinh Lực", None, False), ("Sát Thương Thổ", None, False), ("Giảm Kháng Thổ", None, False))]
# (tên ngắn, dòng của OPT khác có chứa tên đó)
NESTED = (("Cương Trực", "Tỷ lệ nhân vật Cương Trực + 5%"), ("Nghạnh Trực", "Tỷ lệ nhân vật Nghạnh Trực + 5%"),
          ("Kháng Thổ", "Giảm kháng Thổ + 21%"), ("Kháng Băng", "Giảm kháng Băng + 21%"),
          ("Kháng Hỏa", "Giảm kháng Hỏa + 21%"), ("Kháng Độc", "Giảm kháng Độc + 21%"),
          ("Bạo Kích", "Sát thương Bạo Kích + 12%"), ("Ngoại Công", "Sát thương bạo kích Ngoại Công + 25 điểm"),
          ("Sinh Lực", "Tốc độ phục hồi Sinh Lực trong chiến đấu + 20"), ("Nội Lực", "Hạn mức Nội Lực + 12%"))
FILL = ["Căn Cốt + 210", "Tinh Thông + 1100", "Nội Thủ + 1300"]


def weapon(rules, lines, minimum, skill="[Hoa Sơn]Phong Lưu Vân+3"):
    image = Mock()
    cfg = AppConfig(weapon_use_opts=True, rules=rules, min_matched_rules=minimum,
                    weapon_skill_filter=WeaponSkillFilter(True, "Hoa Sơn", "Hữu Phong", 1))
    return evaluate_weapon_reading(cfg, WeaponReading(image, image, lines, parse_weapon_skill(skill)))


def bag(rules, lines):
    tab = BagFilterTab.__new__(BagFilterTab)
    tab.config = BagFilterConfig(rules=rules, min_matched_rules=1, sect_filter_enabled=False)
    return tab._evaluate_tooltip_lines([*lines, "[Hoa Sơn]Hữu Phong+3"])


class OptNameTests(unittest.TestCase):
    def test_roll_65_lacks_the_required_stat(self):
        ev = weapon(RULES, LINES_65, 5)
        self.assertEqual(ev.opts.missing_required, ["Cương Trực"])
        self.assertFalse(ev.opts.is_match or ev.is_match)
        rate = next(d for d in ev.opts.line_details if d.raw_line.startswith("Tỷ lệ"))
        self.assertEqual(rate.matched_rule.name, "Tỷ lệ nhân vật Cương Trực")
        lines = [*LINES_65[1:], "Cương Trực + 900"]
        self.assertTrue(weapon(RULES, lines, 5, "[Hoa Sơn]Hữu Phong+1").is_match)

    def test_enough_stats_with_a_wrong_skill_does_not_read_as_a_hit(self):
        ev = weapon(RULES, [*LINES_65[1:], "Cương Trực + 900"], 5)
        self.assertTrue(ev.opts.is_match)
        self.assertFalse(ev.is_match)
        self.assertIn("Đủ OPT nhưng chưa đúng kỹ năng", ev.summary)
        self.assertNotIn("ĐẠT YÊU CẦU", ev.summary)

    def test_nested_names_on_every_tab(self):
        for short, line in NESTED:
            lines, wide = [*FILL, line], [StatRule(opt_name(line), None, True)]
            narrow = [StatRule(short, None, True)]
            for tab, check in (("Vũ Khí", lambda r: weapon(r, [*lines, "Chống Đỡ + 380"], 1).opts), ("Túi B", lambda r: bag(r, lines)),
                               ("Tứ Linh", lambda r: evaluate_ocr_lines(lines, r, 1))):
                with self.subTest(tab=tab, rule=short, line=line):
                    self.assertEqual(check(narrow).missing_required, [short])
                    self.assertTrue(check(wide).is_match)

    def test_no_two_stats_of_the_game_are_confused(self):
        data = json.loads((Path(__file__).parent.parent / "item_addons.json").read_text(encoding="utf-8"))
        lines = sorted({style.replace("%%", "%").replace("%d", "25") for _group, style in data.values()
                        if style.strip() != "%d%%" and not style.startswith("[")})
        names = {line: opt_name(line).casefold() for line in lines}
        self.assertGreater(len(lines), 90)
        for ignore in (True, False):
            for name in sorted(set(names.values())):
                ev = evaluate_ocr_lines(lines, [StatRule(name)] * len(lines), 1, ignore)
                hit = {d.raw_line for d in ev.line_details if d.matched_rule}
                self.assertEqual(hit, {line for line in lines if names[line] == name}, (ignore, name))

    def test_spelling_differences_are_still_accepted(self):
        for rule, line in (("cương trực", "Cương Trực + 654"), ("CUONG TRUC", "Cương Trực + 654"), ("  Kháng   Thổ ", "Kháng Thổ+ 22%"),
                           ("KhángThổ", "Kháng Thổ+ 22%"), ("Ngạnh Trực", "Nghạnh Trực + 545"),
                           ("Tỷ lệ nhân vật Ngạnh Trực", "Tỷ lệ nhân vật Nghạnh Trực + 5%"),
                           ("Nội Công | Cương Trực", "Cương Trực + 654"), ("Hữu Phong", "[Hoa Sơn]Hữu Phong+3"),
                           ("Kỹ năng Võ Học", "Kỹ năng Võ Học + 1 cấp"), ("Bát Phương", "8it Phương +3")):
            with self.subTest(rule=rule, line=line):
                self.assertTrue(evaluate_ocr_lines([line], [StatRule(rule)], 1).is_match)


if __name__ == "__main__":
    unittest.main()
