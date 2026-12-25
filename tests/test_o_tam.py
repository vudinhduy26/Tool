"""Ô tạm 'Đang tiêu hủy' (66B, 24/12): sau khi Hủy, game đặt bản sao vào ô trống đầu tiên, tính vào 'Dùng', tự mất sau vài
giây. Bấm trái vào nó là khôi phục món. F7 không được đọc, hủy, chuyển hay đếm nó như món."""
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import bag_filter_tab as bft
from bag_config import BagFilterConfig, compute_grid_centers
from config import StatRule
from test_bag_frida_filter import GOOD, LOW_SKILL
from tooltip_text import being_destroyed, parse_bag_tooltip

DATA = Path(__file__).parent / "data"
Tab = bft.BagFilterTab
# Chữ thật trong log F7 22/12.
TEMP_LINES = "^FF0000Đang tiêu hủyPhạn Thiên Chi Thúc-Ngoại\rDùng: Nhấn phín trái ~ nhấn khôi phục đạo cụ!!"
COMMON = [{"out": "Đang tiêu hủy"}, {"out": "Đang tiêu hủy đã quá hạn"},
          {"out": "Đã kéo dài tiêu hủyPhạn Thiên Chi Thúc-Ngoại (Để đảm bảo an toàn Vật phẩm có thể hồi phục trong túi trong "
                  "thời gian hạn định)"}, {"out": "Các hạ nhận được Đang tiêu hủy"}]
REG = (0, 0, 200, 280)
TEMP_ICON = Image.open(DATA / "o_tam_dau_20261224.png").convert("RGB").crop((4, 4, 44, 44))
SLOTS = compute_grid_centers(REG, 7, 5)


class Bag:
    """Túi giả đúng hành vi thật: Hủy → món mờ đi, bản sao vào ô trống đầu tiên, tất cả tự mất sau `life` giây."""

    def __init__(self, items, *, life=5.0, moves=True, frida=True, mode="click", delay=0.0):
        self.cells = [("món", item) for item in items] + [None] * (130 - len(items))
        self.now, self.life, self.delay, self.events, self.logs = 0.0, life, delay, [], []
        self.queue = []
        tab = self.tab = Mock()
        tab.config = BagFilterConfig(
            frida_text_mode=frida, bag_grid_region=REG, sort_btn_point=(300, 300), keep_grid_region=(300, 0, 100, 100),
            page_mode="sort", auto_buy_enabled=False, hover_delay=0, keep_move_mode=mode, sect_filter_enabled=True,
            selected_sects=["Hoa Sơn"], sect_skills={"Hoa Sơn": "Hữu Phong"}, sect_min_level=3, min_matched_rules=1,
            rules=[StatRule(name="Lực Đạo", min_value=200, required=True)], save_match_screenshot=False, beep_on_match=False)
        tab._batch_count = tab._scanned_count = tab._empty_count = tab._destroyed_count = tab._kept_count = 0
        self.stopped = False
        tab._stop_event.is_set.side_effect = lambda: self.stopped
        tab._stop_event.set.side_effect = lambda: setattr(self, "stopped", True)
        tab._stop_event.wait.side_effect = self.wait
        tab._yield_if_user_active.return_value = tab._sleep_with_yield.return_value = False
        tab._wait_real_cursor_off_game.return_value = tab._real_cursor_on_game.return_value = False
        tab.root.after.side_effect = lambda delay, callback, *args: callback(*args)
        tab._log.side_effect = lambda text, *a: self.logs.append(text)
        tab._pt.side_effect = tab._reg.side_effect = lambda point: point
        tab._game_geometry.return_value = (None, None)
        tab._px.side_effect = round
        tab._grab_region.side_effect = self.picture
        tab._grab_tooltip.side_effect = lambda reg: Image.new("RGB", (4, 4))
        tab._read_bag_usage.side_effect = lambda reg: (sum(c is not None for c in self.tick()), 130)
        tab._frida_text_active = True
        tab._frida_text_session.return_value = nullcontext()
        tab._frida_guard_problem.return_value = None
        tab._random_opt_indices = Tab._random_opt_indices
        for name in ("_is_slot_empty_fast", "_count_filled_visible_slots", "_scan_only_empty_map", "_being_destroyed_cells",
                     "_check_sect_skill_match", "_evaluate_tooltip_lines"):
            getattr(tab, name).side_effect = lambda *a, _f=getattr(Tab, name), **k: _f(tab, *a, **k)
        tab._frida_read_slot.side_effect = self.read
        tab._read_bag_tooltip.side_effect = self.read_ocr
        tab._perform_destroy_slot.side_effect = self.destroy
        tab._handle_good_item.side_effect = self.move
        tab._do_click.side_effect = self.sort

    def wait(self, seconds):
        self.now += seconds
        return self.stopped

    def tick(self):
        for i, cell in enumerate(self.cells):
            if cell and cell[0] == "mờ" and self.now >= cell[2]:
                self.cells[i] = None
            elif cell and cell[0] == "tạm" and self.now >= cell[2]:
                self.cells[i] = None
        for due, item in [q for q in self.queue if self.now >= q[0]]:
            self.queue.remove((due, item))
            self.cells[self.cells.index(None)] = ("tạm", item, due + self.life)
        return self.cells

    def picture(self, reg):
        im = Image.new("RGB", (400, 320), (20, 20, 20))
        draw = ImageDraw.Draw(im)
        for (x, y), cell in zip(SLOTS, self.tick()):
            if cell:
                draw.rectangle((x - 12, y - 12, x + 12, y + 12), fill=(60, 10, 10) if cell[0] == "mờ" else (90, 80, 70))
                draw.rectangle((x - 5, y - 12, x + 2, y + 12), fill=(5, 5, 5))
                if cell[0] == "tạm":
                    im.paste(TEMP_ICON, (int(x) - 20, int(y) - 20))
        return im.crop((reg[0], reg[1], reg[0] + reg[2], reg[1] + reg[3]))

    def read(self, idx, sx, sy, reg, previous=None, suspect_empty=False):
        self.now += 0.8
        cell = self.tick()[idx]
        self.events.append(("đọc", cell and cell[0], cell and cell[1]))
        base = {"confirmed": True, "image": Image.new("RGB", (4, 4)), "attempts": [{}], "wait_ms": 1, "confirm_ms": 1,
                "retries": 0, "slot_ms": 1}
        if cell is None:
            return {**base, "lines": None, "confirmed": False, "empty": suspect_empty}
        return {**base, "lines": parse_bag_tooltip([{"out": cell[1]}]), "empty": False, "being_destroyed": cell[0] == "tạm"}

    def read_ocr(self, image):
        x, y = self.tab._do_move.call_args.args
        return self.read(SLOTS.index((x, y)), x, y, None)["lines"], "full"

    def destroy(self, x, y):
        self.now += 0.7
        i = SLOTS.index((x, y))
        cell = self.tick()[i]
        self.events.append(("hủy", cell and cell[0], cell and cell[1]))
        if cell[0] == "món":
            self.cells[i] = ("mờ", cell[1], self.now + 1 + self.delay)
            self.queue.append((self.now + self.delay, cell[1]))
        elif cell[0] == "tạm":
            self.cells[i] = ("món", cell[1])  # Bấm trái vào ô tạm: game khôi phục món.

    def move(self, idx, sx, sy, *rest, **_kw):
        cell = self.tick()[idx]
        self.events.append(("chuyển", cell and cell[0], cell and cell[1]))
        if self.tab.config.keep_move_mode != "leave":
            self.cells[idx] = None

    def sort(self, x, y):
        self.events.append(("sắp xếp", sum(bool(c) and c[0] == "tạm" for c in self.tick()), None))
        kept = [c for c in self.cells if c is not None]
        self.cells = kept + [None] * (130 - len(kept))

    def run(self):
        with patch("bag_filter_tab.time.sleep", side_effect=self.wait), patch("bag_filter_tab.get_monitor_rects"), \
                patch("bag_filter_tab.enable_thread_dpi_awareness"), \
                patch("bag_filter_tab.time.monotonic", side_effect=lambda: self.now), \
                patch("bag_filter_tab.layout_grid", side_effect=lambda tab, kind: (REG, SLOTS)), \
                patch("bag_filter_tab.layout_point", side_effect=lambda tab, name, point: point), \
                patch.object(Tab, "_tooltip_change", return_value=(100, 9.0)):
            Tab._auto_loop(self.tab)
        return self.tab.stop_auto.call_args.args[0]

    def acted(self, kind):
        return [e[1] for e in self.events if e[0] == kind]


class TemporaryCellTests(unittest.TestCase):
    def check(self, bag, destroyed, moved=0):
        reason = bag.run()
        self.assertIn("Đã lọc xong", reason, bag.logs[-5:])
        for kind in ("đọc", "hủy", "chuyển"):
            self.assertNotIn("tạm", bag.acted(kind), bag.logs)
        self.assertEqual(bag.acted("hủy").count("món"), destroyed)
        self.assertEqual(bag.acted("chuyển").count("món"), moved)
        self.assertEqual(len(bag.acted("đọc")), destroyed + moved)
        self.assertFalse([c for c in bag.tick() if c and c[0] == "món"])

    def test_filter_never_touches_the_temporary_cell(self):
        for frida in (True, False):
            for mode in ("click", "leave"):
                for delay in (0.0, 1.5, 4.0):
                    for count in (1, 5, 34, 60):
                        with self.subTest(frida=frida, mode=mode, delay=delay, count=count):
                            self.check(Bag([LOW_SKILL] * count, frida=frida, mode=mode, delay=delay), count)

    def test_good_items_are_moved_while_temporary_cells_come_and_go(self):
        self.check(Bag([LOW_SKILL, LOW_SKILL, GOOD, LOW_SKILL, GOOD, LOW_SKILL]), 4, 2)

    def test_start_right_after_a_destroy_waits_first(self):
        bag = Bag([LOW_SKILL] * 3)
        bag.cells[3] = ("tạm", GOOD, 5.0)
        self.check(bag, 3)
        self.assertIn("Đã chờ", bag.logs[0])
        self.assertIn("#4", bag.logs[0])

    def test_picture_misses_it_but_the_item_table_tells(self):
        bag = Bag([LOW_SKILL] * 2)
        bag.cells[2] = ("tạm", GOOD, 6.0)
        bag.tab._being_destroyed_cells.side_effect = lambda slots: []
        reason = bag.run()
        self.assertIn("Đã lọc xong", reason)
        self.assertNotIn("tạm", bag.acted("hủy") + bag.acted("chuyển"))

    def test_cell_that_never_goes_stops_without_a_click_on_it(self):
        for frida, text in ((True, "chưa tự mất"), (False, "vẫn là ô tạm")):
            with self.subTest(frida=frida):
                bag = Bag([LOW_SKILL], frida=frida)
                bag.cells[1] = ("tạm", GOOD, 1e9)
                self.assertIn(text, bag.run())
                self.assertNotIn("tạm", bag.acted("hủy") + bag.acted("chuyển"))

    def test_quick_clear_only_destroys_what_was_there_before(self):
        bag = Bag([GOOD] + [LOW_SKILL] * 9)
        c = bag.tab.config
        c.target_good_per_item, c.buy_qty_value = 1, 130
        c.shop_items = [Mock(), Mock()]
        c.save = Mock()
        c.current_shop_index = 0
        bag.run()
        self.assertEqual(bag.acted("hủy"), ["món"] * 9)

    def test_moved_item_counts_as_gone_when_a_temporary_cell_took_its_place(self):
        tab = Mock()
        tab.config = BagFilterConfig(keep_move_mode="click", action_delay=0)
        tab._is_slot_empty_fast.return_value = False
        tab._being_destroyed_cells.return_value = [0]
        with patch("bag_filter_tab.time.sleep"), patch("bag_filter_tab.layout_cell", side_effect=lambda t, k, x, y: (x, y)):
            tab._keep_state = lambda *a: Tab._keep_state(tab, *a)
            self.assertEqual(Tab._move_to_keep(tab, 1, 2, 3, 4, (0, 0, 9, 9), no_mouse=False), (True, False))
        self.assertEqual(tab._do_click.call_count, 2)  # Không bấm lại vào ô nguồn (sẽ khôi phục món đã hủy).


class RecogniseTests(unittest.TestCase):
    def test_only_the_restore_line_proves_it(self):
        self.assertTrue(being_destroyed([{"out": TEMP_LINES}]))
        self.assertFalse(being_destroyed(COMMON + [{"out": LOW_SKILL}, {"out": None}]))

    def test_real_pictures_at_every_interface_size(self):
        # Ảnh cuối có túi đỏ, quả cam, hộp quà đỏ trong Túi Đế Vương: không được nhận nhầm.
        for name, (x, y), rows, want in (("o_tam_moi_20261224.png", (24, 24), 7, [5]), ("o_tam_dau_20261224.png", (24, 24), 7, [0]),
                                         ("tui_66b_20261224.png", (363, 93), 7, []), ("tui_66b_20261224.png", (32, 86), 4, [])):
            whole = Image.open(DATA / name).convert("RGB")
            for unit in (0.918, 1.0, 1.171875, 1.324, 1.5, 1.875, 2.25):
                k = unit / 1.171875
                image = whole.resize((round(whole.width * k), round(whole.height * k)), Image.Resampling.BILINEAR)
                slots = [((x + 47 * c) * k, (y + 46.7 * r) * k) for r in range(rows) for c in range(5)]
                tab = Mock()
                tab._px.side_effect = lambda n, k=k: round(n * k)
                tab._grab_region.side_effect = lambda r, im=image: im.crop((r[0], r[1], r[0] + r[2], r[1] + r[3]))
                with self.subTest(name=name, unit=unit):
                    self.assertEqual(Tab._being_destroyed_cells(tab, slots), want)


if __name__ == "__main__":
    unittest.main()
