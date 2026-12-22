import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from app import AutoTayLuyenApp
from config import AppConfig, StatRule, WeaponSkillFilter
from weapon_scan import UNCLEAR_OPT, WeaponReading, evaluate_weapon_reading, is_complete_opt, parse_weapon_skill


class FakeClock:
    def __init__(self):
        self.now = 0.0
        self.stopped = False

    def monotonic(self):
        return self.now

    def wait(self, seconds):
        self.now += seconds
        return self.stopped

    def is_set(self):
        return self.stopped


class WeaponRetryTests(unittest.TestCase):
    def setUp(self):
        self.app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
        self.app._click_count = 0
        self.app._post_weapon_run = Mock()
        self.app._check_weapon_view = Mock()
        self.app._on_match_found = Mock()
        self.app.root = Mock()
        self.app.ocr = Mock()
        self.clock = FakeClock()
        self.clicks = []
        self.reads = []
        self.target = (123, (0, 0, 600, 400), (10, 10, 120, 120), (20, 20))
        self.cfg = AppConfig(click_point=(200, 200), weapon_use_opts=False,
                             weapon_skill_filter=WeaponSkillFilter(True, "Hoa Sơn", "Hữu Phong", 3))

    def run_simulation(self, level_at, *, recognize_level=None, blur=False):
        images = {}
        for level, width in ((2, 70), (3, 95), (4, 108)):
            frame = Image.new("RGB", (120, 120), "#142a48")
            draw = ImageDraw.Draw(frame)
            for y in range(12, 87, 15):
                draw.rectangle((20, y, 80, y + 5), fill="#22e022")
            draw.rectangle((20, 87, width, 92), fill="#22e022")
            images[level] = frame

        def current_level():
            if not self.clicks:
                return 2
            return level_at(len(self.clicks), self.clock.now - self.clicks[-1])

        def recognize(image, **_kwargs):
            level = current_level()
            self.reads.append((len(self.clicks), self.clock.now, level))
            if recognize_level is not None:
                level = recognize_level(level)
            lines = ["Lực Đạo +1", "Căn Cốt +2", "Thể Phách +3", "Ngoại Công +4", "Sinh Lực +5",
                     f"[Hoa Sơn] Hữu Phong +{level}"]
            if blur:
                lines[1] = "Nội Lue + ?"
            return lines, image, 0.0

        def click(_hwnd, _x, _y):
            self.clicks.append(self.clock.now)
            return True

        def capture(bounds):
            image = images[current_level()]
            if blur and bounds[2:] != image.size:
                scene = Image.new("RGB", bounds[2:], "#142a48")
                scene.paste(image, (10, 10))
                return scene
            return image

        self.app.ocr.capture_region.side_effect = capture
        self.app.ocr.recognize_image.side_effect = recognize
        with (
            patch("weapon_scan.monotonic", self.clock.monotonic),
            patch("app.send_weapon_hover", return_value=(123, (20, 20))),
            patch("app.weapon_background_click", side_effect=click),
            patch("app.click_at") as real_click,
            patch("app.move_to") as cursor,
        ):
            self.app._auto_loop(self.cfg, self.target, self.clock)
        real_click.assert_not_called()
        cursor.assert_not_called()

    def stop_reason(self):
        self.assertEqual(self.app._post_weapon_run.call_args.args[1], self.app.stop_auto)
        return self.app._post_weapon_run.call_args.args[2]

    def test_split_value_and_wrong_skill(self):
        self.assertTrue(is_complete_opt("Nội Lue + 27 10"))
        self.assertTrue(is_complete_opt("Sinh Lực + 1 668"))
        self.assertFalse(is_complete_opt("Sinh Lực + 1 66B"))
        lines = ["Kháng Thổ+ 22 %", "Nội Lue + 27 10", "Thể Phách + 218",
                 "Cuong Trye + 661", "Gim kháng Thổ + 21%"]
        self.cfg.weapon_use_opts = True
        self.cfg.rules = [StatRule("Nội Lue", 2700)]
        self.cfg.weapon_skill_filter.min_level = 1
        reading = WeaponReading(None, None, lines, parse_weapon_skill("[Hoa Sơn]Thi Kiếm+1"))
        ev = evaluate_weapon_reading(self.cfg, reading)
        self.assertEqual(ev.opts.line_details[1].detected_value, 2710)
        lines[1] = "Nội Lue + ?"
        ev = evaluate_weapon_reading(self.cfg, WeaponReading(None, None, lines, reading.skill, issue=UNCLEAR_OPT))
        self.assertFalse(ev.issue or ev.is_match)
        self.assertIn("sai kỹ năng", ev.summary)

    def test_saved_config_round_trip_and_old_config_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "config.json")
            path.write_text("{}", encoding="utf-8")
            cfg = AppConfig.load(path)
            self.assertEqual((cfg.weapon_change_timeout, cfg.weapon_change_retries), (3.0, 2))
            cfg.weapon_change_timeout = 4.5
            cfg.weapon_change_retries = 0
            cfg.save(path)
            cfg = AppConfig.load(path)
            self.assertEqual((cfg.weapon_change_timeout, cfg.weapon_change_retries), (4.5, 0))


if __name__ == "__main__":
    unittest.main()
