import unittest
from unittest.mock import Mock

from PIL import Image, ImageDraw

from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab
from bag_tooltip import tooltip_regions
from config import StatRule
from ocr_engine import VietnameseOCREngine


STATS = ["Lực Đạo + 208", "Nội Lực + 442", "Sinh Lực + 111", "Ngoại Công + 255"]
GOOD = "[Hoa Son]Hüu Phong+3"


def tooltip(count=4, green_skill=False):
    image = Image.new("RGB", (360, 460))
    draw = ImageDraw.Draw(image)
    for i in range(count):
        draw.rectangle((119, 30 + i * 22, 234, 40 + i * 22), fill="lime")
    draw.rectangle((119, 118, 267, 128), fill="lime" if green_skill else "white")
    return image


class BagQuickReadTests(unittest.TestCase):
    def setUp(self):
        self.tab = BagFilterTab.__new__(BagFilterTab)
        self.tab.config = BagFilterConfig(
            tooltip_mode="left", sect_filter_enabled=True, selected_sects=["Hoa Sơn"],
            rules=[StatRule(name="Lực Đạo", min_value=200)], min_matched_rules=1,
        )
        self.tab.ocr = self.ocr = Mock()
        self.ocr.recognize_image.return_value = (STATS + [GOOD], None, 0)
        self.image = tooltip()

    def test_layout(self):
        for green in (True, False):
            skill, stats = tooltip_regions(tooltip(green_skill=green), "left")
            self.assertEqual(skill.height, 22)
            self.assertEqual(stats.height, 88)
            self.assertEqual(skill.getpixel((10, 10))[1], 255)
        self.assertIsNone(tooltip_regions(tooltip(3), "left"))

    def test_early_reject(self):
        for line in ("[Hoa Sơn]Hữu Phong+2", "[Hành Sơn]Bát Phương+3", "[Hoa Sơn]Phong Lưu Vân+3"):
            with self.subTest(line=line):
                self.ocr.recognize_single_line.return_value = [line]
                lines, _ = self.tab._read_bag_tooltip(self.image)
                self.assertEqual(lines, [line])
                self.ocr.recognize_image.assert_not_called()
                self.assertFalse(self.tab._evaluate_tooltip_lines(lines).is_match)

    def test_matching_skill_only_reads_stats(self):
        self.ocr.recognize_single_line.return_value = [GOOD]
        self.ocr.recognize_image.return_value = STATS, None, 0
        lines, _ = self.tab._read_bag_tooltip(self.image)
        self.assertEqual(lines, STATS + [GOOD])
        self.assertEqual(self.ocr.recognize_image.call_args.args[0].height, 88)
        self.assertTrue(self.tab._evaluate_tooltip_lines(lines).is_match)

    def test_uncertain_or_conflicting_skill(self):
        for reads in ([[]], [["[???]Phong+1"]], [["[Hoa Sơn]Phong+8"]],
                      [["[Hoa Sơn]Hữu Phong+2"], [GOOD]], [["[Hoa Sơn]???+3"]] * 2):
            self.ocr.recognize_single_line.side_effect = reads
            lines, _ = self.tab._read_bag_tooltip(self.image)
            self.assertIs(self.ocr.recognize_image.call_args.args[0], self.image)
            self.assertTrue(self.tab._evaluate_tooltip_lines(lines).is_match)

    def test_failed_stat_check_retries_full(self):
        self.ocr.recognize_single_line.return_value = [GOOD]
        for stats in ([], STATS[1:], ["Lực Đạo + 108"] + STATS[1:]):
            self.ocr.recognize_image.side_effect = [(stats, None, 0), (STATS + [GOOD], None, 0)]
            lines, _ = self.tab._read_bag_tooltip(self.image)
            self.assertTrue(self.tab._evaluate_tooltip_lines(lines).is_match)
            self.assertIs(self.ocr.recognize_image.call_args.args[0], self.image)

    def test_missing_green_or_disabled(self):
        self.tab._read_bag_tooltip(tooltip(3))
        self.tab.config.fast_skill_first = False
        self.tab._read_bag_tooltip(self.image)
        self.tab.config.fast_skill_first = True
        self.tab.config.sect_filter_enabled = False
        self.tab._read_bag_tooltip(self.image)
        self.ocr.recognize_single_line.assert_not_called()

    def test_low_score(self):
        engine = VietnameseOCREngine()
        engine._engine = Mock()
        engine._engine.recognize_txt.return_value = Mock(txts=[GOOD], scores=[.7])
        self.assertEqual(engine.recognize_single_line(self.image, 1, True, .85), [])
