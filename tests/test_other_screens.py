"""Hai máy khác đã báo lỗi: laptop Windows 10 1366x768 (game phóng to, vùng vẽ 1366x705, DPI 96) và màn 2560x1080.

Giao diện dựng theo đúng công thức làm tròn của game (layout_fakes); ảnh túi là ảnh thật của 66B 24/12 thu phóng về cỡ đó.
"""
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import bag_filter_tab as bft
import layout_source as layout
from bag_config import BagFilterConfig, ShopItemTarget, placed
from bag_filter_tab import BagFilterTab
from config import AppConfig
from dpi_scale import GameDpi, interface_scale
from layout_fakes import Scene
from layout_source import KEEP_BAGS, StopProbe
from quantity_source import Geometry
from test_artifact_buttons import forge
from test_frida_tabs import FakeReader, weapon_app

LAPTOP = Geometry((1366, 705), 96, 96, (0, 23), 0)
WIDE = Geometry((2560, 1017), 96, 96, (0, 23), 0)
FIT = min(1366 / 1024, 705 / 768)
MACHINES = {"1366x705": (LAPTOP, FIT), "2560x1017 cỡ thường": (WIDE, 1.0), "2560x1017 cỡ lớn nhất": (WIDE, 1017 / 768),
            "2560x1017 cỡ giữa": (WIDE, 1.15)}
# Cùng cửa sổ 1366x705 theo game, trên màn có Scale khác nhau.
SCALED = {f"1366x705 màn {dpi * 100 // 96}%": (Geometry((round(1366 * dpi / 96), round(705 * dpi / 96)), dpi, 96, (0, 23), 0), FIT)
          for dpi in (96, 120, 144, 192)}
ALL = {**MACHINES, **SCALED}
BAG = [*(layout.bag_cell(i) for i in range(35)), layout.SORT, layout.DESTROY]
KEEP = [layout.keep_cell(bag, i) for bag in KEEP_BAGS for i in range(20)]
SHOP = [layout.shop_buy(n) for n in range(1, 11)]


def boxes(snap):
    return {d["name"]: snap.dialog_frame(d) for d in snap.dialogs if d["kind"]}


def overlap(a, b):
    return (min(a.left + a.width, b.left + b.width) - max(a.left, b.left) > 1
            and min(a.top + a.height, b.top + b.height) - max(a.top, b.top) > 1)


class PlacementTests(unittest.TestCase):
    def test_scales_are_the_ones_the_game_uses(self):
        self.assertAlmostEqual(FIT, 0.918, 3)
        self.assertEqual(layout.expected_scale(1366, 705), (FIT, FIT))
        self.assertEqual(layout.expected_scale(2560, 1017), (1.0, 1017 / 768))

    def test_every_button_and_cell_is_found_inside_the_window_and_uncovered(self):
        for name, (pos, scale) in ALL.items():
            with self.subTest(name):
                scene = Scene(pos, scale)
                snap = scene.snapshot()
                dialogs = {"bag": scene.bag, "shop_list": scene.shop_list, KEEP_BAGS[0]: scene.keep1, KEEP_BAGS[1]: scene.keep2}
                for target in (*BAG, *KEEP, *SHOP):
                    self.assertEqual(snap.frame(target).center, scene.center(dialogs[target.bag or target.kind], target.control))
                    self.assertIsNone(snap.cover(target), target)

    def test_boxes_do_not_overlap_and_none_is_cut_by_the_window_edge(self):
        for name, (pos, scale) in ALL.items():
            with self.subTest(name):
                snap = Scene(pos, scale).snapshot()
                found = boxes(snap)
                self.assertEqual(len(found), 5)
                (x, y), (w, h) = pos.origin, pos.size
                for box in found.values():
                    self.assertGreaterEqual(min(box.left - x, box.top - y), 0)
                    self.assertLessEqual(max(box.left + box.width - x - w, box.top + box.height - y - h), 1)
                separate = [found[n] for n in ("Win_Inventory", *KEEP_BAGS, "Win_QShop")]
                self.assertFalse([(a, b) for i, a in enumerate(separate) for b in separate[i + 1:] if overlap(a, b)])

    def test_buy_box_and_reforge_table(self):
        for name, (pos, scale) in ALL.items():
            with self.subTest(name):
                scene = Scene(pos, scale, popup=True)
                snap = scene.snapshot()
                for target in (layout.CONFIRM, layout.QUANTITY):
                    self.assertEqual(snap.frame(target).center, scene.center(scene.popup, target.control))
                    self.assertIsNone(snap.cover(target))
                scene = forge(pos, scale)
                snap = scene.snapshot()
                for target in (layout.ARTIFACT_CONFIRM, layout.ARTIFACT_ITEM, layout.ARTIFACT_MATERIAL):
                    self.assertEqual(snap.frame(target).center, scene.center(scene.artifact, target.control))
                    self.assertIsNone(snap.cover(target))

    def test_box_dragged_over_another_or_past_the_edge_is_refused_not_clicked(self):
        """Màn thấp: người chơi kéo Shop J đè lên túi, hoặc túi thò ra ngoài mép."""
        scene = Scene(LAPTOP, FIT)
        scene.dialogs.remove(scene.shop)
        scene.dialogs.insert(0, scene.shop)
        scene.move(scene.shop, 500, 0)
        self.assertIn("Win_QShop", scene.snapshot().cover(layout.keep_cell(KEEP_BAGS[1], 0)))
        for dx, dy in ((0, 200), (200, 0)):
            scene = Scene(LAPTOP, FIT)
            scene.move(scene.bag, dx, dy)
            with self.assertRaisesRegex(StopProbe, "ngoài vùng game"):
                for target in BAG:
                    scene.snapshot().frame(target)

    def test_attribute_table_pushed_by_the_window_edge(self):
        """Game đẩy bảng vào khi chạm mép; bảng cao hơn màn thì phần thừa nằm ngoài và ảnh chỉ cắt phần còn trong khung."""
        for name, (pos, scale) in ALL.items():
            w, h = round(211 * scale / 0.78125), round(372 * scale / 0.78125)
            for cell in (0, 4, 30, 34):
                for at in ((0, 0), (-20, 5), (None, 0), (0, None), (None, None)):
                    with self.subTest(name, cell=cell, at=at):
                        scene = Scene(pos, scale)
                        spot = [scene.width - w if at[0] is None else at[0], scene.height - h + 40 if at[1] is None else at[1]]
                        scene.panel("Lực Đạo + 1", (*spot, w, h), layout.CELL_NAMES[cell], "Win_Inventory")
                        snap = scene.snapshot()
                        point = snap.frame(layout.bag_cell(cell)).center
                        panel, comparing = snap.board_at(point)
                        self.assertFalse(comparing)
                        left, top, width, height = panel.crop(pos.origin, pos.size)
                        self.assertGreaterEqual(min(left, top, width - 50, height - 50), 0)
                        self.assertLessEqual(max(left + width - pos.size[0], top + height - pos.size[1]), 0)
                        other = snap.frame(layout.bag_cell((cell + 1) % 35)).center
                        self.assertIsNone(snap.board_at(other))


def scene_tab(pos, scale, **config):
    """Tab Túi B hỏi cỡ giao diện từ một game giả; chưa chọn tay chỗ nào."""
    scene = Scene(pos, scale)
    tab = object.__new__(BagFilterTab)
    tab.config = BagFilterConfig(**{"frida_layout_mode": True, "auto_arrange_windows": False, "keep_layout_bag": KEEP_BAGS[0],
                                    "shop_items": [ShopItemTarget("A", (.5, .5), 2)]} | config)
    tab._boards = Mock(snapshot=scene.snapshot)
    tab._game_geometry = lambda: (5, (*pos.origin, *pos.size))
    tab._resolve_game_hwnd = lambda: 5
    tab._log_from_thread = tab._do_move = Mock()
    tab._stop_event = Mock(wait=Mock(return_value=False), is_set=Mock(return_value=False))
    return tab, scene


class UiScaleTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(bft, "describe_game_dpi", return_value=""))

    def test_unit_comes_from_the_game_not_from_the_monitor(self):
        for name, (pos, scale) in ALL.items():
            with self.subTest(name), patch.object(bft, "tooltip_scale", side_effect=AssertionError("DPI")):
                tab, _ = scene_tab(pos, scale)
                self.assertAlmostEqual(tab._dpi_scale(), 1.171875 / (scale * pos.monitor_dpi / 96), delta=0.02)
        owner = Geometry((1600, 900), 144, 96, (159, 131), 0)
        self.assertEqual(scene_tab(owner, 0.78125)[0]._dpi_scale(), 1.0)
        self.assertEqual(interface_scale(1.1718), 1.0)

    def test_without_frida_or_known_box_the_dpi_rule_stays(self):
        with patch.object(bft, "tooltip_scale", return_value=1.5):
            tab, scene = scene_tab(LAPTOP, FIT)
            scene.dialogs.clear()
            self.assertEqual(tab._dpi_scale(), 1.5)
            tab._boards = None
            self.assertEqual(tab._dpi_scale(), 1.5)

    def test_real_bag_picture_at_other_interface_sizes(self):
        """Ô trống hay có đồ đọc đúng cả 75 ô ở mọi cỡ giao diện. Túi 5 món (ô 1 đang mờ vì cầm trên chuột)."""
        picture = Image.open(Path(__file__).parent / "data" / "tui_66b_20261224.png").convert("RGB")
        full_bag = [i < 5 for i in range(35)]
        keep2 = [i in (0, 1, 2, 3, 4, 5, 7, 9, 14, 15) for i in range(20)]
        for name, (pos, scale) in ALL.items():
            with self.subTest(name):
                tab, scene = scene_tab(pos, scale)
                ratio = scale * pos.monitor_dpi / 96 / 1.171875
                small = picture.resize((round(600 * ratio), round(530 * ratio)), Image.Resampling.LANCZOS)
                screen = Image.new("RGB", pos.size)
                # Ảnh gốc tính từ góc dưới phải của khung 1601x900: phần cắt kết thúc ở (1600, 896).
                screen.paste(small, (round(pos.size[0] - 601 * ratio), round(pos.size[1] - 534 * ratio)))
                tab._grab_region = lambda r: screen.crop((r[0] - pos.origin[0], r[1] - pos.origin[1],
                                                          r[0] - pos.origin[0] + r[2], r[1] - pos.origin[1] + r[3]))
                snap = scene.snapshot()
                for targets, expected in ((BAG[:35], full_bag), (KEEP[20:], keep2), (KEEP[:20], [False] * 20)):
                    frames = [snap.frame(t) for t in targets]
                    points = [f.center for f in frames]
                    empty = tab._scan_only_empty_map(layout.bounds(frames), points)
                    self.assertEqual([not e for e in empty], expected)
                    self.assertEqual([not tab._is_slot_empty_fast(*p) for p in points], expected)
                frames = [snap.frame(t) for t in BAG[:35]]
                self.assertEqual(tab._count_filled_visible_slots(layout.bounds(frames), 7, 5), 5)

    def test_weapon_scale_uses_the_same_unit(self):
        app = weapon_app(FakeReader(["x"]), AppConfig())
        for unit, expected in ((FIT, 1.171875 / FIT), (1.171875, 1.0), (None, 0.7)):
            app._frida_weapon = Mock(ui_unit=Mock(return_value=unit))
            with patch("app.tooltip_scale", return_value=0.7):
                self.assertAlmostEqual(app._weapon_scale(1), expected)
        self.assertAlmostEqual(forge(LAPTOP, FIT).snapshot().unit(), FIT)


class ManualPlaceTests(unittest.TestCase):
    """Bật tự tìm nút thì máy mới không phải chọn tay chỗ nào; chỗ còn chọn tay thì nhớ cỡ khung game lúc chọn."""

    def start(self, method, **config):
        tab, _ = scene_tab(LAPTOP, FIT, **config)
        tab._running, tab._worker_thread, tab._on_before_start, tab.root = False, None, None, Mock()
        tab.sync_ui_to_config = tab._log = Mock()
        tab.btn_start = tab.btn_stop = tab.lbl_status = Mock()
        with patch.object(bft.messagebox, "showwarning") as warn, patch.object(bft, "get_window_rect"), \
                patch.object(bft, "get_monitor_rects", return_value=[(0, 0, 1366, 768)]), \
                patch.object(bft, "get_monitor_scale", return_value=100), patch.object(bft, "frida_problem", return_value=""), \
                patch.object(bft, "wgc_problem", return_value=""), patch.object(bft, "bring_window_to_front"), \
                patch.object(threading.Thread, "start") as started, patch.object(bft, "describe_game_dpi", return_value=""):
            getattr(tab, method)()
        return warn.call_args_list, started.called

    def test_new_machine_starts_without_picking_anything(self):
        for scan_only in (True, False):
            self.assertEqual(self.start("start_auto", scan_only=scan_only), ([], True))

    def test_without_auto_find_the_same_places_are_still_required(self):
        for scan_only in (True, False):
            warnings, started = self.start("start_auto", scan_only=scan_only, frida_layout_mode=False)
            self.assertEqual((len(warnings), started), (1, False))
        self.assertFalse(placed(BagFilterConfig(), "sort_btn_point"))
        self.assertFalse(placed(BagFilterConfig(frida_layout_mode=True), "tooltip_fixed_region"))

    def test_place_picked_at_another_size_must_be_picked_again(self):
        tab, _ = scene_tab(LAPTOP, FIT, frida_layout_mode=False, bag_grid_region=(.8, .4, .1, .3), sort_btn_point=(.9, .9))
        client = (0, 23, 1366, 705)
        before = {name: None for name in (*bft.POINT_LABELS, *bft.REGION_LABELS)} | {"items": []}
        tab._remember_size(before, client)
        self.assertEqual(tab.config.picked_sizes, {"bag_grid_region": (1366, 705), "sort_btn_point": (1366, 705)})
        self.assertEqual(tab.config.shop_items[0].picked, (1366, 705))
        with patch.object(bft, "get_monitor_rects", return_value=[(-3000, -3000, 9000, 9000)]):
            check = lambda c: tab._check_coordinates(c, ["bag_grid_region", "sort_btn_point"], shop_items=True)
            check(client)
            check((200, 100, 1366, 705))   # Dời cửa sổ.
            check((0, 23, 1367, 705))      # Đo lệch 1 px.
            with self.assertRaisesRegex(ValueError, "Lưới Túi B.*1366x705, giờ là 2560x1017.*chọn lại"):
                check((0, 23, 2560, 1017))
            # Sang màn 150%: Windows phóng to đều, game vẫn thấy 1366x705.
            big = GameDpi((0, 0, 2560, 1440), 144, 96, 96, 0)
            with patch("dpi_scale.measure_game_dpi", return_value=big):
                check((0, 34, 2049, 1058))

    def test_sizes_survive_saving(self):
        path = Path(self.enterContext(__import__("tempfile").TemporaryDirectory()), "c.json")
        BagFilterConfig(picked_sizes={"sort_btn_point": (1366, 705)}, shop_items=[ShopItemTarget("A", (.1, .1), 2, (5, 6))]).save(path)
        loaded = BagFilterConfig.load(path)
        self.assertEqual((loaded.picked_sizes, loaded.shop_items[0].picked), ({"sort_btn_point": (1366, 705)}, (5, 6)))
        path.write_text('{"picked_sizes": {"a": 3}, "shop_items": [{"name": "A", "point": [0, 0], "picked": "x"}]}')
        loaded = BagFilterConfig.load(path)
        self.assertEqual((loaded.picked_sizes, loaded.shop_items[0].picked), ({}, None))


if __name__ == "__main__":
    unittest.main()
