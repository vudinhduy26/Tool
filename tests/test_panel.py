"""Bảng thuộc tính lấy thẳng từ game: khung theo client, đúng ở mọi cỡ cửa sổ."""
import threading
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import frida_tooltip as ft
import layout_source as layout
import region_picker as rp
from app import AutoTayLuyenApp
from bag_config import BagFilterConfig
from bag_filter_tab import BagFilterTab
from config import AppConfig
from tu_linh_tab import TuLinhConfig, TuLinhTab
from layout_fakes import Scene
from quantity_source import Geometry, StopProbe

ITEM = ("^ffffffKiếm\\r^00ff00Lực Đạo + 120\\r^00ff00Thân Pháp + 80\\r^00ff00Căn Cốt + 70\\r"
        "^00ff00Bạo Kích + 12%\\r^00ff00Ngộ Tính + 60\\r^ffff00[Hoa Sơn]Hi Di Kiếm+5")
SIZES = {
    "1920x1080": Geometry((1920, 1080), 96, 96, (0, 0), 0),
    "2560x1080": Geometry((2560, 1080), 96, 96, (0, 0), 0),
    "2560x1080 màn hình phụ": Geometry((2560, 1080), 96, 96, (-2560, 120), 0),
    "cửa sổ nhỏ 1024x600 ở 125%": Geometry((1024, 600), 120, 96, (300, 90), 0),
    "cửa sổ 1581x900 ở 150%": Geometry((1581, 900), 144, 96, (120, 40), 0),
}


class PanelFrameTests(unittest.TestCase):
    def test_frame_is_in_client_pixels_for_every_window(self):
        for name, pos in SIZES.items():
            with self.subTest(name):
                scene = Scene(pos, 0.8)
                k = pos.monitor_dpi / pos.window_dpi
                scene.panel(ITEM, (100, 50, 220, 300))
                panel, = scene.snapshot().panels()
                self.assertEqual(panel.crop(pos.origin, pos.size),
                                 (round(100 * k), round(50 * k), round(320 * k) - round(100 * k),
                                  round(350 * k) - round(50 * k)))
                self.assertEqual((panel.parts, panel.control), (((0, "Tên món"), (11, ITEM)), "Img_Equip"))
                body = layout.Panel(panel.body, (), None, None).crop(pos.origin, pos.size)
                self.assertEqual(body[:2], (round(104 * k), round(184 * k)))

    def test_moving_the_window_does_not_change_the_client_frame(self):
        crops = set()
        for origin in ((0, 0), (500, 300), (-1920, 40)):
            pos = SIZES["1920x1080"]._replace(origin=origin)
            scene = Scene(pos, 1.0)
            scene.panel(ITEM, (900, 200, 240, 400))
            crops.add(scene.snapshot().panels()[0].crop(origin, pos.size))
        self.assertEqual(crops, {(900, 200, 240, 400)})

    def test_part_outside_the_window_is_cut_and_nonsense_is_refused(self):
        scene = Scene(SIZES["1920x1080"], 1.0)
        scene.panel(ITEM, (1800, 900, 240, 400))
        self.assertEqual(scene.snapshot().panels()[0].crop((0, 0), (1920, 1080)), (1800, 900, 120, 180))
        for rect in ((0, 0, 0, 0), (5000, 10, 200, 200), (10, -900, 200, 300)):
            scene.panels.clear()
            scene.panel(ITEM, rect)
            with self.subTest(rect), self.assertRaisesRegex(StopProbe, "không hợp lệ"):
                scene.snapshot().panels()

    def test_comparison_table_is_marked_and_two_main_tables_are_refused(self):
        scene = Scene(SIZES["1920x1080"], 1.0)
        scene.panel(ITEM, (100, 50, 220, 300))
        scene.panel(OTHER, (322, 50, 220, 300), compare=True)
        self.assertEqual([p.compare for p in scene.snapshot().panels()], [False, True])
        scene.panel(ITEM, (500, 50, 220, 300))
        with self.assertRaisesRegex(StopProbe, "hai bảng"):
            scene.snapshot().panels()
        scene.panels[:] = [scene.panels[0] | {"board": "Win_Khac"}]
        with self.assertRaisesRegex(StopProbe, "tên lạ"):
            scene.snapshot().panels()

    def test_listed_board_that_is_not_drawn_is_not_a_table(self):
        """Log 23/12 21:59: Win_HintBoard có trong mọi bản ghi, kể cả khi không rê."""
        scene = Scene(SIZES["1920x1080"], 1.0)
        scene.add(None, layout.HINT_BOARD, (261, 79), size=(165, 388))["kind"] = "hint"
        self.assertEqual(scene.snapshot().panels(), [])

    def test_unreadable_panel_stops_only_the_panel(self):
        scene = Scene()
        data = scene.data() | {"panel_error": "Độ dài chữ lạ"}
        snap = layout.Snapshot(data, scene.pos)
        snap.frame(layout.bag_cell(0))  # Tìm ô Túi B không bị ảnh hưởng.
        with self.assertRaisesRegex(StopProbe, "Độ dài chữ lạ"):
            snap.panels()


NEXT = ITEM.replace("+ 120", "+ 121")
OTHER = ITEM.replace("+ 120", "+ 999")


def parse(records):
    return ft.parse_latest(records, opt_count=5, need_skill=True)


def panel(text=ITEM, control="Img_Equip", rect=(100, 50, 220, 300), compare=False):
    return layout.Panel(layout.Frame(*rect), ((0, "Kiếm"), (11, text)), control, "Win_EquipServ_LegendRebuild", compare)


class Hover:
    """Game giả: rê vào thì có chuỗi Lua `lua` (None = game không dựng chuỗi) và bảng `shown`."""

    def __init__(self, lua=ITEM, shown=ITEM, *, supported=True, control="Img_Equip"):
        self.lua, self.shown, self.supported, self.control = lua, shown, supported, control
        self.t, self.open, self.records, self.pid, self.attached = 0.0, False, [], 9, True
        self.opened = self.closed = self.image_asks = 0
        self.worn = None  # Đồ đang mặc: game dựng chuỗi và vẽ bảng so sánh SAU bảng của món đang rê.

    # Phần của TooltipTextReader
    def attach(self, _hwnd):
        return ""

    def detach(self, _reason=""):
        self.attached = False

    def arm(self, clear=True):
        if clear:
            self.records = []

    def take(self):
        return {"records": list(self.records)}

    def layout_reader(self, _hwnd):
        game = self

        class Layout:
            digest = "abc123"

            def __enter__(self):
                game.opened += 1
                if not game.supported:
                    raise StopProbe("PID 9 chạy bản game chưa đối chiếu khung giao diện, SHA-256 ffee")
                return self

            def panels(self):
                worn = [panel(game.worn, game.control, (330, 50, 220, 300), True)] if game.worn else []
                return worn + [panel(game.shown, game.control)] if game.open and game.shown else []

            def close(self):
                game.closed += 1

        return Layout()

    def hover(self):
        if not self.open and self.lua:
            self.records += [{"out": text} for text in (self.lua, self.worn) if text]
        self.open = True

    def neutral(self):
        self.open = False

    def wait(self, seconds):
        self.t += max(seconds, 0.01)
        return False

    def by_image(self):
        self.image_asks += 1
        return self.open, "ảnh"


class ReaderPanelTests(unittest.TestCase):
    def setUp(self):
        self.log = []
        self.enterContext(patch.object(ft.FridaTabReader, "_save_sample"))

    def reader(self, game):
        reader = ft.FridaTabReader("T", self.log.append, reader_factory=lambda: game, pid_of=lambda _h: 9)
        reader.ensure(1)
        return reader

    def read(self, reader, game, previous=None, drawn=True, target=(300, 300)):
        guard = Mock(target=target, interrupted=False)
        guard.wait_clear.return_value, guard.watching.side_effect = "", lambda wait: wait
        guard.disturbed.return_value, guard.describe.return_value, guard.calm_since.return_value = False, "", True
        return reader.read(1, game.hover, wait=game.wait, parse=parse, shows_tooltip=game.by_image, neutral=game.neutral,
                           guard=guard, previous_key=previous, clock=lambda: game.t,
                           panel_image=lambda p: (drawn, f"khung {p.frame.left}"), one_item=True)

    def test_frame_comes_from_the_game_and_the_image_search_is_not_used_again(self):
        game = Hover()
        reader = self.reader(game)
        first = self.read(reader, game)
        self.assertTrue(first.ok)
        self.assertEqual((first.panel.control, first.image), ("Img_Equip", "khung 100"))
        asked = game.image_asks
        game.lua = game.shown = NEXT
        second = self.read(reader, game, previous=first.item.key)
        self.assertTrue(second.ok)
        self.assertIsNotNone(second.panel)
        self.assertEqual(game.image_asks, asked)
        self.assertEqual(game.opened, 1)  # Một lần mở cho cả phiên, không gắn gỡ mỗi lần đọc.
        self.assertTrue(any("abc123" in line for line in self.log))
        reader.detach()
        self.assertEqual(game.closed, 1)

    def test_table_of_another_item_is_never_accepted(self):
        game = Hover()
        reader = self.reader(game)
        self.assertTrue(self.read(reader, game).ok)
        game.shown = OTHER  # Lua dựng một món, bảng đang hiện là món khác.
        read = self.read(reader, game)
        self.assertFalse(read.ok)
        self.assertIn("không hiện", read.problem)

    def test_worn_item_of_the_comparison_table_is_never_taken(self):
        game = Hover()
        game.worn = OTHER
        reader = self.reader(game)
        first = self.read(reader, game)
        self.assertTrue(first.ok, first.problem)
        self.assertEqual(first.item, parse([{"out": ITEM}]))
        game.lua = game.shown = NEXT  # Sau lần bấm: món đổi OPT, đồ đang mặc giữ nguyên.
        second = self.read(reader, game, previous=first.item.key)
        self.assertEqual((second.ok, second.item), (True, parse([{"out": NEXT}])))

    def test_comparison_without_a_matching_main_table_stops(self):
        game = Hover(shown="Gợi ý lạ")
        game.worn = OTHER
        self.assertFalse(self.read(self.reader(game), game).ok)

    def test_two_items_on_an_unsupported_game_stop_instead_of_guessing(self):
        game = Hover(supported=False)
        game.worn = OTHER
        read = self.read(self.reader(game), game)
        self.assertFalse(read.ok)
        self.assertIn("đồ đang mặc", read.problem)

    def test_short_hint_is_never_an_item_table(self):
        """Log 23/12 21:59: gợi ý 8 ký tự của ô khóa Img_Equip15, không có dòng OPT."""
        self.assertEqual(ft.board_items(panel("Chưa mở!", "Img_Equip15"), parse), {})
        game = Hover(shown="Chưa mở!")
        read = self.read(self.reader(game), game)
        self.assertIsNone(read.panel)  # Vẫn đọc được theo cách tìm trên ảnh, không lấy khung của gợi ý.
        self.assertGreater(game.image_asks, 0)
        blind = Hover(shown="Chưa mở!")
        blind.by_image = lambda: (False, None)
        self.assertFalse(self.read(self.reader(blind), blind).ok)

    def test_leftover_table_without_hover_is_not_new_data(self):
        """Bảng chỉ có khi game đang vẽ: thả chuột ra là hết, dù hộp còn trong danh sách với chữ cũ."""
        game = Hover()
        reader = self.reader(game)
        self.assertTrue(self.read(reader, game).ok)
        game.neutral()
        self.assertEqual(reader.panels(1), [])
        self.assertIsNone(reader._item_on_panel(1, parse, (300, 300), game.wait))

    def test_item_split_over_several_parts_is_joined_in_order(self):
        lines = ITEM.split("\\r")
        parts = ((0, lines[0]), (11, "\\r".join(lines[1:6])), (13, lines[6]))
        split = panel()._replace(parts=parts)
        self.assertEqual(ft.board_items(split, parse), {-1: parse([{"out": ITEM}])})

    def test_unproven_or_unsupported_game_falls_back_to_the_image(self):
        for game in (Hover(supported=False), Hover(shown=None)):
            with self.subTest(game.supported):
                self.log.clear()
                read = self.read(self.reader(game), game)
                self.assertTrue(read.ok)
                self.assertIsNone(read.panel)
                self.assertGreater(game.image_asks, 0)
                self.assertEqual(any("SHA-256 ffee" in line for line in self.log), not game.supported)
                self.assertEqual(game.opened, 1)

    def test_frame_without_green_text_on_the_image_is_not_proof(self):
        game = Hover()
        self.assertFalse(self.read(self.reader(game), game, drawn=False).ok)

    def test_new_result_is_read_from_the_table_when_lua_builds_nothing(self):
        game = Hover()
        reader = self.reader(game)
        first = self.read(reader, game)
        game.lua, game.shown = None, NEXT
        read = self.read(reader, game, previous=first.item.key)
        self.assertTrue(read.ok, read.problem)
        self.assertEqual(read.item, parse([{"out": NEXT}]))
        self.assertTrue(read.attempts[-1]["from_panel"])

    def test_table_only_reading_needs_proof_the_same_slot_and_a_new_result(self):
        cases = {"chưa từng khớp": {}, "ô khác": {"control": "Img_Equip3"}, "điểm rê khác": {"target": (9, 9)},
                 "kết quả cũ": {"shown": ITEM}}
        for name, change in cases.items():
            with self.subTest(name):
                game = Hover()
                reader = self.reader(game)
                key = parse([{"out": ITEM}]).key
                if name != "chưa từng khớp":
                    self.assertTrue(self.read(reader, game).ok)
                game.lua, game.shown = None, change.get("shown", NEXT)
                game.control = change.get("control", "Img_Equip")
                self.assertFalse(self.read(reader, game, previous=key, target=change.get("target", (300, 300))).ok)


def scene(rows=5, at=(420, 200), size=(800, 600)):
    image = Image.new("RGB", size, "#142a48")
    draw = ImageDraw.Draw(image)
    for row in range(rows):
        draw.rectangle((at[0], at[1] + row * 22, at[0] + 110, at[1] + 12 + row * 22), fill=(0, 255, 0))
    return image


OPTS = [f"OPT {i} + 10" for i in range(5)]


class DrawnRegionTests(unittest.TestCase):
    def test_check_explains_what_is_wrong(self):
        image = scene()
        good = rp.check_region(image, (400, 180, 160, 150), OPTS)
        self.assertEqual((good.ok, good.rows, good.crop.size), (True, 5, (160, 150)))
        for rect, opts, why in (((10, 10, 100, 100), OPTS, "Không thấy dòng OPT"), ((450, 180, 160, 150), OPTS, "cắt mất"),
                                ((400, 180, 160, 75), OPTS, "cắt mất"), ((400, 180, 5, 5), OPTS, "quá nhỏ"),
                                ((700, 500, 200, 200), OPTS, "ngoài khung"), ((400, 180, 160, 150), [], "Chưa đọc được"),
                                ((400, 180, 160, 150), OPTS + ["x"], "có 6 dòng")):
            with self.subTest(rect), self.subTest(why):
                self.assertIn(why, " ".join(rp.check_region(image, rect, opts).errors))
        # Vùng dừng đúng khoảng trống giữa hai dòng: không chạm chữ nhưng vẫn thiếu dòng của cùng khối.
        self.assertIn("cắt mất", " ".join(rp.check_region(image, (400, 180, 160, 82), OPTS[:3]).errors))

    def test_drawn_rect_maps_to_screen_pixels(self):
        self.assertEqual(rp.to_client((100, 50, 200, 100), 0.5, (10, 20, 1000, 800)), (210, 120, 400, 200))
        self.assertEqual(rp.to_client((0, 0, 1000, 800), 1.0, (-1920, 0, 1000, 800)), (-1920, 0, 1000, 800))

    def test_only_a_complete_region_can_be_saved(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        root.withdraw()
        self.addCleanup(root.destroy)
        saved = []
        picker = rp.RegionPicker(root, "t", scene(), OPTS, saved.append, guess=(417, 197, 117, 107))
        self.assertTrue(picker.check.ok)
        event = lambda x, y: SimpleNamespace(x=x * picker.zoom, y=y * picker.zoom)  # noqa: E731
        picker._press(event(450, 180))
        picker._release(event(600, 330))
        picker.save()
        self.assertEqual(saved, [])
        self.assertTrue(picker.top.winfo_exists())
        picker._press(event(560, 330))  # Kéo ngược từ dưới phải lên trên trái.
        picker._release(event(400, 180))
        picker.save()
        self.assertEqual(len(saved), 1)
        self.assertTrue(rp.check_region(scene(), saved[0], OPTS).ok)


class WeaponPositionTests(unittest.TestCase):
    SAVED = (100, 80, 1920, 1080)

    def cfg(self):
        return AppConfig(scan_region=(700, 280, 300, 200), scan_reference_client=self.SAVED, click_point=(500, 500),
                         click_reference_client=self.SAVED, weapon_hover_point=(300, 220),
                         weapon_hover_client_size=self.SAVED[2:])

    def app(self, cfg):
        app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
        app.root, app.config, app._log = Mock(), cfg, Mock()
        app._frida_weapon = Mock(**{"ensure.side_effect": RuntimeError("không gắn được")})
        app.root.after.side_effect = lambda _delay, callback, *args: callback(*args)
        return app

    def target(self, cfg, client):
        with patch("app.is_tngh_game_window", return_value=True), patch("app.get_client_screen_rect", return_value=client):
            return self.app(cfg)._weapon_scan_target(cfg, 1)

    def test_moved_window_keeps_hand_picked_positions(self):
        cfg, client = self.cfg(), (0, 0, 1920, 1080)
        _hwnd, _client, region, hover = self.target(cfg, client)
        self.assertEqual((region, hover), ((600, 200, 300, 200), (300, 220)))
        self.assertEqual(AutoTayLuyenApp._weapon_click_point(cfg, client, hover), (400, 420))

    def test_other_size_stops_and_asks_to_pick_again(self):
        for size in ((2560, 1080), (1024, 600), (1920, 1200)):
            with self.subTest(size):
                cfg, client = self.cfg(), (0, 0, *size)
                with self.assertRaisesRegex(ValueError, "Điểm rê vũ khí .*1920x1080.*chọn lại"):
                    self.target(cfg, client)
                with self.assertRaisesRegex(ValueError, "Nút Tẩy Luyện .*chọn lại"):
                    AutoTayLuyenApp._weapon_click_point(cfg, client, (1, 1))
                self.assertIn(f"{size[0]}x{size[1]}", AutoTayLuyenApp._weapon_region_problem(cfg, client))

    def test_drawn_region_is_optional_and_a_stale_one_is_never_used(self):
        client = (0, 0, 800, 600)
        for cfg in (AppConfig(), AppConfig(scan_region=(0, 0, 200, 200), scan_reference_client=(0, 0, 640, 480))):
            app = self.app(cfg)
            app._frida_weapon = Mock()
            seen = []

            def read(*_a, shows_tooltip, **_k):
                seen.append(shows_tooltip()[0])
                return ft.FridaItemRead(parse([{"out": ITEM}]), "tooltip không hiện")

            app._frida_weapon.read.side_effect = read
            # 3 dòng xanh lẻ trong vùng cũ: đủ cho vùng vẽ tay nhưng không phải khối OPT.
            capture = lambda b: scene(3, (20, 20)).crop((b[0], b[1], b[0] + b[2], b[1] + b[3]))  # noqa: E731
            reading = app._read_weapon_frida(cfg, 1, client, Mock(), capture, threading.Event(), None, 1.0, client=client,
                                             whole_client=lambda: True)
            self.assertEqual(seen, [False])
            self.assertIn("Vùng dự phòng không dùng được", reading.issue)
            self.assertEqual(len(reading.opts_seen), 5)

    def test_game_frame_is_captured_and_rechecked_before_the_click(self):
        for name, pos in SIZES.items():
            with self.subTest(name):
                client = (*pos.origin, *pos.size)
                state = {"rows": 6}

                def capture(b):
                    whole = scene(state["rows"], (420, 200), pos.size)
                    x, y = b[0] - client[0], b[1] - client[1]
                    return whole.crop((x, y, x + b[2], y + b[3]))

                app = self.app(AppConfig())
                app._frida_weapon = Mock()
                found = layout.Panel(layout.Frame(client[0] + 400, client[1] + 150, 200, 250), ((11, ITEM),), "Img_Equip", "Win_X")

                def read(*_a, panel_image, **_k):
                    drawn, image = panel_image(found)
                    self.assertTrue(drawn)
                    return ft.FridaItemRead(parse([{"out": ITEM}]), image=image, panel=found)

                app._frida_weapon.read.side_effect = read
                reading = app._read_weapon_frida(app.config, 1, client, Mock(), capture, threading.Event(), None, 1.0,
                                                 client=client, whole_client=lambda: True)
                self.assertEqual(reading.search, (client[0] + 400, client[1] + 150, 200, 250))
                wgc = Mock()
                wgc.grab.side_effect = lambda b, _stop: capture(b)
                target = (1, client, client, (client[0] + 5, client[1] + 5))
                app._confirm_weapon_wgc(app.config, target, reading, wgc, threading.Event())
                state["rows"] = 0
                with self.assertRaisesRegex(ValueError, "mất hoặc thay đổi"):
                    app._confirm_weapon_wgc(app.config, target, reading, wgc, threading.Event())


class OtherTabTests(unittest.TestCase):
    def test_tu_linh_region_drawn_at_another_size_is_refused(self):
        tab = TuLinhTab.__new__(TuLinhTab)
        tab.config = TuLinhConfig(scan_region=(1, 2, 300, 300), scan_region_client=(1920, 1080))
        for size, refused in (((1920, 1080), False), ((2560, 1080), True), ((1024, 600), True)):
            with patch("tu_linh_tab.get_physical_client_rect", return_value=(5, 6, *size)):
                self.assertEqual(bool(tab._scan_region_problem(1)), refused)
        tab.config.scan_region_client = None  # Cấu hình cũ của chủ: dùng như trước.
        with patch("tu_linh_tab.get_physical_client_rect", return_value=(5, 6, 800, 600)):
            self.assertEqual(tab._scan_region_problem(1), "")

    def test_bag_fixed_region_drawn_at_another_size_is_refused(self):
        tab = BagFilterTab.__new__(BagFilterTab)
        tab.config = BagFilterConfig(tooltip_fixed_region=(0.1, 0.1, 0.3, 0.5), tooltip_fixed_client=(1920, 1080))
        with patch("bag_filter_tab.get_monitor_rects", return_value=[(0, 0, 4000, 2000)]):
            tab._check_coordinates((0, 0, 1920, 1080), ["tooltip_fixed_region"])
            with self.assertRaisesRegex(ValueError, "chọn lại"):
                tab._check_coordinates((0, 0, 2560, 1080), ["tooltip_fixed_region"])

    def test_sizes_survive_saving(self):
        folder = Path(self.enterContext(__import__("tempfile").TemporaryDirectory()))
        for config, name in ((TuLinhConfig(scan_region_client=(1920, 1080)), "scan_region_client"),
                             (BagFilterConfig(tooltip_fixed_client=(1920, 1080)), "tooltip_fixed_client")):
            path = folder / f"{name}.json"
            config.save(path)
            self.assertEqual(getattr(type(config).load(path), name), (1920, 1080))


if __name__ == "__main__":
    unittest.main()
