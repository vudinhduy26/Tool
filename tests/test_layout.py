import json
import re
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import layout_source as layout
import probe_layout as probe
from bag_config import BagFilterConfig, ShopItemTarget
from bag_filter_tab import BagFilterTab, layout_grid
from layout_fakes import BUILD, KEEP_SIZE, WINDOWS, FakeLayoutGame, Scene, assigned, rescaled
from quantity_source import Geometry, StopProbe

KEEP2 = "Win_InventoryExtra2"
# Vị trí chủ đã lưu ở cửa sổ 1581x900, dùng để đối chiếu công thức với game thật.
OWNER = BagFilterConfig(
    bag_grid_region=(0.83403, 0.47667, 0.15069, 0.37778), keep_grid_region=(0.62555, 0.76889, 0.14927, 0.21444),
    sort_btn_point=(0.97361, 0.86889), destroy_btn_point=(0.97222, 0.90222),
    shop_items=[ShopItemTarget(f"Món #{i + 1}", p) for i, p in enumerate((
        (0.41597, 0.10889), (0.60139, 0.11111), (0.41528, 0.20111), (0.60208, 0.20444),
        (0.41528, 0.29667), (0.60069, 0.29667), (0.41319, 0.39)))])


def no_wait(_seconds):
    pass


class ReaderCase(unittest.TestCase):
    def reader(self, scene=None, **kwargs):
        """LayoutReader thật trên game giả."""
        scene = scene or Scene()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "xajh.exe").write_bytes(b"")
        self.enterContext(patch("layout_source.verify"))
        self.enterContext(patch("layout_source.hashlib.sha256")).return_value.hexdigest.return_value = BUILD
        game = FakeLayoutGame(scene, 77, folder / "xajh.exe")
        return self.enterContext(layout.LayoutReader(game, 77, 5, BUILD, scene.pos, **kwargs)), game, scene


class FrameTests(ReaderCase):
    def test_every_window_scale_and_dpi_gives_the_real_screen_centers(self):
        for name, (pos, scale) in WINDOWS.items():
            with self.subTest(name):
                scene = Scene(pos, scale, popup=True)
                snap = scene.snapshot()
                for target, dialog in [(layout.bag_cell(0), scene.bag), (layout.bag_cell(34), scene.bag),
                                       (layout.SORT, scene.bag), (layout.DESTROY, scene.bag),
                                       (layout.CONFIRM, scene.popup), (layout.shop_buy(2), scene.shop_list),
                                       (layout.keep_cell(KEEP2, 19), scene.keep2)]:
                    self.assertEqual(snap.frame(target).center, scene.center(dialog, target.control))
                    self.assertIsNone(snap.cover(target))
                layout.check_grid([snap.frame(layout.bag_cell(i)) for i in range(35)], 7, 5)
                self.assertIsNone(layout.reference_problem(snap, "bag"))
                self.assertIsNone(layout.reference_problem(snap, "shop"))

    def test_matches_positions_the_owner_saved_in_the_real_window(self):
        scene = Scene()
        rows = probe.compare({t: scene.snapshot().frame(t) for t in probe.wanted(scene.snapshot())},
                             probe.saved_points(OWNER, (*scene.pos.origin, *scene.pos.size)))
        self.assertEqual([r["saved"] for r in rows if not r["ok"]], [])
        self.assertEqual(len(rows), 35 + 20 + 2 + 7)

    def test_every_scale_the_game_can_use_is_accepted(self):
        # 0,5 tới 1,41: cả tỷ lệ vừa khung lẫn tỷ lệ người chơi tự chỉnh.
        for step in range(500, 1410, 7):
            scale = step / 1000
            pos = Geometry((3000, 2000), 96, 96, (0, 0), 0)
            snap = Scene(pos, scale, popup=True).snapshot()
            for target in probe.wanted(snap):
                snap.frame(target)
            layout.check_grid([snap.frame(layout.bag_cell(i)) for i in range(35)], 7, 5)

    def sized(self, kind, size, base, scale):
        """Kết quả nhận cỡ của một hộp, không phụ thuộc vị trí trên màn hình."""
        scene = Scene(scale=scale, popup=True)
        dialog = next((d for d in scene.dialogs if d["kind"] == kind), None) or scene.add(kind, layout.LAYOUT[kind][0][0], (0, 0))
        scene.dialogs = [dialog]
        dialog.update(size=list(size), base=list(base))
        try:
            return bool(scene.snapshot().dialog(kind))
        except StopProbe as error:
            self.assertIn("kích thước đã biết", str(error))
            return False

    # Số đo thật của Túi Đế Vương: máy chủ 23/12; máy bạn của chủ 23/12 (vùng vẽ cao 705) và 27/12 (tỷ lệ 1).
    KEEP_SEEN = (((187, 179), [240, 229], 0.78125), ((220, 211), [240, 230], 705 / 768), ((240, 231), [240, 231], 1.0))
    # Năm lượt đo 27/12 trên máy bạn của chủ, đều tỷ lệ 1: vùng game, rồi (y, cao) của Extra1 và Extra2; None: chưa mở.
    FRIEND = (((1383, 804), (575, 229), (344, 231)), ((1375, 802), (573, 229), (342, 231)), ((1808, 1017), (786, 231), None),
              ((1356, 1017), None, None), ((1627, 1017), (786, 231), (555, 231)))

    def friend_scenes(self):
        for size, *bags in self.FRIEND:
            scene = Scene(Geometry(size, 96, 96, (0, 0), 0), 1.0)
            for box, seen in zip((scene.keep1, scene.keep2), bags):
                if seen:
                    box["pos"][1], height = seen
                    box["size"], box["base"] = [240, height], [240, height]
                    yield scene, box

    def test_both_heights_of_the_friend_machine_at_scale_1(self):
        seen = 0
        for scene, box in self.friend_scenes():
            snap = scene.snapshot()
            frames = [snap.frame(layout.keep_cell(box["name"], i)) for i in range(20)]
            layout.check_grid(frames, 4, 5)
            self.assertEqual((frames[0].left - box["pos"][0], frames[0].top - box["pos"][1]), (13, 56))
            self.assertEqual((frames[19].left - frames[0].left, frames[19].top - frames[0].top), (160, 120))
            seen += 1
        self.assertEqual(seen, 7)
        # 229 ở tỷ lệ 1 là cỡ game đặt lúc tỷ lệ nhỏ hơn rồi giữ nguyên khi cửa sổ đổi cỡ.
        self.assertEqual(rescaled(assigned(KEEP_SIZE, 0.78125)[1], 1.0)[1], 229)

    def test_keep_bag_with_any_cell_out_of_place_is_refused(self):
        for i in (0, 7, 19):
            scene = Scene(Geometry((1383, 804), 96, 96, (0, 0), 0), 1.0)
            scene.keep2["controls"][i]["rect"][1] += 2
            with self.assertRaisesRegex(StopProbe, "bố cục đã biết"):
                scene.snapshot().frame(layout.keep_cell(KEEP2, 3))  # Dù ô cần bấm vẫn đúng chỗ.
            scene = Scene(Geometry((1383, 804), 96, 96, (0, 0), 0), 1.0)
            del scene.keep2["controls"][i]
            with self.assertRaises(StopProbe):
                scene.snapshot().dialog("keep", KEEP2)

    def test_keep_bag_measured_on_the_real_machines(self):
        for size, base, scale in self.KEEP_SEEN:
            self.assertTrue(self.sized("keep", size, base, scale), (size, base, scale))
            # Một công thức duy nhất cho ra đúng cả ba số đo; chiều rộng do phép đổi tỷ lệ.
            shown, back = assigned(KEEP_SIZE, scale)
            self.assertEqual((shown[1], back[1]), (size[1], base[1]))
            self.assertEqual(rescaled([240], scale), [size[0]])
        # Đặt ở 0,78125 rồi cửa sổ đổi cỡ: gốc 229 giữ nguyên.
        self.assertTrue(self.sized("keep", (227, 217), [240, 229], 0.94921875))

    def test_keep_bag_still_refuses_other_boxes(self):
        # Cao 225 như XML (game chưa xếp ô), 232, và 191 khi túi chỉ có 3 hàng. Mỗi số đo thật lệch đi cũng bị từ chối
        # (hụt 1 px ở 0,78125 nằm trong sai số float: 229 x 0,78125 + 0,1 = 179,006).
        for height in (191, 225, 226, 232, 235):
            self.assertFalse(self.sized("keep", (240, height), [240, height], 1.0), height)
        for size, base, scale in self.KEEP_SEEN:
            for d in (-2, 1):
                self.assertFalse(self.sized("keep", (size[0], size[1] + d), base, scale), (size, d))

    def test_keep_cells_do_not_move_with_the_box_height(self):
        # Chiều cao tính từ hàng ô cuối nên 20 ô vẫn đúng chỗ XML và hàng cuối cách đáy hộp đúng phần lề.
        for _size, _base, scale in self.KEEP_SEEN:
            scene = Scene(Geometry((3000, 2000), 96, 96, (0, 0), 0), scale)
            snap, box = scene.snapshot(), scene.keep2
            frames = [snap.frame(layout.keep_cell(KEEP2, i)) for i in range(20)]
            layout.check_grid(frames, 4, 5)
            for i, frame in enumerate(frames):
                self.assertEqual(frame.center, scene.center(box, f"Item_{i:02d}"))
                self.assertAlmostEqual(frame.center[1] - box["pos"][1], (76 + 40 * (i // 5)) * scale, delta=2)
            self.assertEqual(box["size"][1] - int(216 * scale + 1e-6), int(15 * scale + 1e-6))

    def test_every_box_from_scale_06_to_20_with_the_exact_rounding_of_the_game(self):
        for kind, (_names, real, _controls) in layout.LAYOUT.items():
            if kind in layout.HOSTS:
                continue  # Lấy cỡ từ hộp chứa: test_shop_list_after_a_window_resize.
            real, whole = KEEP_SIZE if kind == "keep" else real, list(real)
            for step in range(600, 2001, 3):  # Bước 0,003 vẫn đi qua mọi kiểu phần lẻ.
                scale = step / 1000
                size, base = assigned(real, scale)
                self.assertTrue(self.sized(kind, size, base, scale), (kind, scale, "đặt cỡ"))
                self.assertTrue(self.sized(kind, rescaled(whole, scale), whole, scale), (kind, scale, "XML"))
                # Đặt cỡ lúc khác rồi mới đổi cửa sổ sang tỷ lệ này.
                for before in (0.6, 0.78125, 705 / 768, 1.0, 1.40625, 2.0):
                    old = assigned(real, before)[1]
                    self.assertTrue(self.sized(kind, rescaled(old, scale), old, scale), (kind, scale, before))
                # Không nới: cỡ hiện lệch 1 px, gốc lớn hơn thật hay hụt quá mức làm tròn đều bị từ chối.
                for i in (0, 1):
                    for d_size, d_base in ((1, 0), (0, 5), (0, -6), (-3, 0)):
                        s, b = list(size), list(base)
                        s[i], b[i] = s[i] + d_size, b[i] + d_base
                        if d_size > 0 and s[i] <= b[i] * scale + 0.11:
                            continue  # Phần lẻ từ 0,9: phép đổi tỷ lệ của game cũng ra đúng số này.
                        self.assertFalse(self.sized(kind, s, b, scale), (kind, scale, i, d_size, d_base))

    def test_shop_list_after_a_window_resize(self):
        # Gốc 355 đặt ở 0,78125 rồi cửa sổ đổi sang tỷ lệ khác: gốc giữ nguyên, cỡ tính lại từ gốc.
        for step in range(600, 2001, 7):
            scale = step / 1000
            scene = Scene(Geometry((3000, 2000), 96, 96, (0, 0), 0), scale)
            scene.snapshot().dialog("shop_list")
            scene.shop_list.update(base=[500, 355], size=rescaled([500, 355], scale))
            scene.snapshot().dialog("shop_list")
            scene.shop_list["size"][1] += 2
            with self.assertRaisesRegex(StopProbe, "kích thước đã biết"):
                scene.snapshot().dialog("shop_list")

    def test_control_base_inverted_from_its_frame(self):
        scene = Scene(scale=0.78125)
        cell = scene.bag["controls"][0]
        cell["base"] = [v / 0.78125 for v in cell["rect"]]  # Lệch tới 1,28 đơn vị so với XML.
        scene.snapshot().frame(layout.bag_cell(0))
        cell["base"][0] += 2
        with self.assertRaisesRegex(StopProbe, "bố cục đã biết"):
            scene.snapshot().frame(layout.bag_cell(0))

    def test_scale_formula(self):
        self.assertEqual(layout.expected_scale(1054, 600), (0.78125, 0.78125))
        self.assertEqual(layout.expected_scale(1280, 800)[0], 1.0)
        self.assertAlmostEqual(layout.expected_scale(1920, 1080)[1], 1.40625)

    def test_reference_warning_uses_corner_distance_not_percent(self):
        scene = Scene()
        scene.move(scene.bag, -60, 0)
        self.assertIn("dưới phải 77, 0", layout.reference_problem(scene.snapshot(), "bag"))
        scene.snapshot().frame(layout.bag_cell(0))  # Chỉ cảnh báo, không chặn.

    def test_viewport_different_from_window_stops(self):
        scene = Scene()
        scene.width = 1280
        with self.assertRaisesRegex(StopProbe, "khác vùng cửa sổ"):
            scene.snapshot()

    def test_emperor_bag_is_never_used_as_bag_b(self):
        scene = Scene()
        snap = scene.snapshot()
        bag = [snap.frame(layout.bag_cell(i)) for i in range(35)]
        for name in layout.KEEP_BAGS:
            for i in range(20):
                center = snap.frame(layout.keep_cell(name, i)).center
                self.assertFalse(any(f.contains(center) for f in bag))
                with self.assertRaisesRegex(StopProbe, "không phải tâm ô nào"):
                    layout.nearest_cell(bag, center)
        # Túi B đóng, chỉ còn Túi Đế Vương: không có ô nào để hủy.
        scene.dialogs.remove(scene.bag)
        for target in (layout.bag_cell(0), layout.DESTROY):
            with self.assertRaisesRegex(StopProbe, "Túi B không mở"):
                scene.snapshot().frame(target)
        # Kể cả khi hộp Đế Vương mang tên Túi B.
        scene.keep1["name"] = "Win_Inventory"
        with self.assertRaisesRegex(StopProbe, "Túi B không mở"):
            scene.snapshot().frame(layout.bag_cell(0))

    def test_unproven_dialog_or_control_is_refused(self):
        cell = "Item_07"

        def ctl(scene):
            return next(c for c in scene.bag["controls"] if c["name"] == cell)

        for reason, change in {
            "tên lạ": lambda s: s.bag.update(name="Win_Khac"),
            "tên lạ ": lambda s: s.bag.update(owner=False),
            "kích thước đã biết": lambda s: s.bag.update(base=[905, 520]),
            "kích thước đã biết ": lambda s: s.bag.update(scale=1.2),
            "2 hộp": lambda s: s.dialogs.append(dict(s.bag)),
            "không mở": lambda s: s.bag.update(layer=False),
            "0 control": lambda s: ctl(s).update(name="Khac"),
            "2 control": lambda s: s.bag["controls"].append(dict(ctl(s))),
            "không phải control": lambda s: ctl(s).update(id="0x1"),
            "không phải control ": lambda s: ctl(s).update(mine=False),
            "đang ẩn": lambda s: ctl(s).update(shown=False),
            "bố cục đã biết": lambda s: ctl(s).update(base=[57, 93, 40, 40]),
            "bố cục đã biết ": lambda s: ctl(s)["rect"].__setitem__(0, 5),
            "ngoài vùng game": lambda s: s.move(s.bag, 0, 400),
        }.items():
            with self.subTest(reason):
                scene = Scene()
                change(scene)
                with self.assertRaisesRegex(StopProbe, reason.strip()):
                    scene.snapshot().frame(layout.bag_cell(7))

    def test_shop_list_must_sit_inside_the_open_shop(self):
        for change in (lambda s: s.move(s.shop_list, 9, 0), lambda s: s.shop_list.update(parent="0x1")):
            scene = Scene()
            change(scene)
            with self.assertRaisesRegex(StopProbe, "không khớp vị trí Shop J"):
                scene.snapshot().frame(layout.shop_buy(1))

    def test_grid_shape(self):
        frames = [Scene().snapshot().frame(layout.bag_cell(i)) for i in range(35)]
        for wrong in (frames[:30], [frames[1], frames[0], *frames[2:]], frames[5:] + frames[:5]):
            with self.assertRaisesRegex(StopProbe, "7 hàng x 5 cột"):
                layout.check_grid(wrong, 7, 5)

    def test_cover(self):
        scene = Scene()
        x, y = scene.bag["pos"]
        over = scene.add(None, "Win_Set", (x, y), size=(280, 200), top=True)
        snap = scene.snapshot()
        self.assertEqual(snap.cover(layout.bag_cell(0)), "hộp Win_Set")
        self.assertIsNone(snap.cover(layout.DESTROY))
        self.assertEqual(snap.frame(layout.bag_cell(0)).center, scene.center(scene.bag, "Item_00"))  # Khung không đổi.
        for change in (dict(hit=False), dict(layer=False), dict(image=False)):
            self.assertIsNone(self.changed(scene, over, change).cover(layout.bag_cell(0)))
        # Hộp trong suốt vẫn che ở chỗ có control nhận chuột.
        over.update(image=False, controls=[scene.control(over, 0, "Btn", (0, 0, 280, 200))])
        self.assertEqual(scene.snapshot().cover(layout.bag_cell(0)), "hộp Win_Set")
        # Hộp nằm dưới Túi B không che.
        scene.dialogs.append(scene.dialogs.pop(0))
        self.assertIsNone(scene.snapshot().cover(layout.bag_cell(0)))

    @staticmethod
    def changed(scene, dialog, change):
        old = dict(dialog)
        dialog.update(change)
        snap = scene.snapshot()
        dialog.update(old)
        return snap

    def test_drag_copy_is_ignored_but_other_overlay_in_the_bag_is_not(self):
        scene = Scene()
        for name, expected in (("Item_X", None), ("Lbl_Khoa", "control Lbl_Khoa")):
            scene.bag["controls"].insert(0, scene.control(scene.bag, 90, name, (57, 93, 40, 40)))
            self.assertEqual(scene.snapshot().cover(layout.bag_cell(0)), expected)
            scene.bag["controls"].pop(0)


class RealLogTests(unittest.TestCase):
    """Hai bản chụp thật 23/12: phóng to (tỷ lệ 0,949) và cửa sổ thường (0,781), mở Túi B, Shop J, hai Túi Đế Vương."""
    LOGS = {"khung_20261223_142647": (0, 35, 1920, 1094), "khung_20261223_142940": (150, 101, 1601, 900)}

    def load(self, name):
        saved = json.loads((Path(__file__).parent / "data" / f"{name}.json").read_text(encoding="utf-8"))
        g = saved["geometry"]
        pos = Geometry(tuple(g["size"]), g["monitor_dpi"], g["window_dpi"], tuple(g["origin"]), g["awareness"])
        return layout.Snapshot(saved["raw"], pos)

    def test_every_control_is_found_uncovered_and_matches_the_saved_points(self):
        for name, client in self.LOGS.items():
            with self.subTest(name):
                snap = self.load(name)
                targets = probe.wanted(snap)
                self.assertEqual(len(targets), 35 + 2 + 40 + 10)
                frames = {t: snap.frame(t) for t in targets}
                self.assertEqual([str(t) for t in targets if snap.cover(t)], [])
                rows = probe.compare(frames, probe.saved_points(OWNER, client))
                self.assertEqual([r["saved"] for r in rows if not r["ok"]], [])
                self.assertEqual({r["bag"] for r in rows if r["kind"] == "keep"}, {"Win_InventoryExtra1"})
                text = "\n".join(probe.report(snap, frames, {}, rows, client, [(0, 0, 1920, 1200)]))
                self.assertIn("Lưới Túi Đế Vương (Win_InventoryExtra1): mọi ô lưu nằm trong ô thật", text)
                self.assertRegex(text, "nằm DƯỚI Túi B nên không che: .*Win_GameEventPop")
                self.assertNotIn("✘", text)

    def test_open_popup_gives_the_quantity_field_and_buy_button(self):
        """Lượt 15:11:59: hộp Mua mở, che nút Shop J số 7 tới 10."""
        snap = self.load("khung_20261223_151159")
        popup = snap.dialog("popup")  # Bản dò lúc đó chưa ghi con trỏ +0x294 của ô SL.
        popup["members"]["Edt_InputNum"] = next(c["id"] for c in popup["controls"] if c["name"] == "Edt_InputNum")
        self.assertEqual(snap.frame(layout.CONFIRM).center, (963, 663))
        self.assertTrue(snap.frame(layout.QUANTITY).contains((round(159 + .45972 * 1601), round(131 + .51111 * 900))))
        self.assertEqual([snap.cover(t) for t in (layout.CONFIRM, layout.QUANTITY)], [None, None])
        self.assertEqual([n for n in range(1, 11) if snap.cover(layout.shop_buy(n))], [7, 8, 9, 10])

    def test_shop_list_base_follows_the_host_rounding_and_nothing_else(self):
        for name, base in (("khung_20261223_142647", [500, 354]), ("khung_20261223_142940", [500, 355])):
            snap = self.load(name)
            d = snap.dialog("shop_list")
            self.assertEqual(d["base"], base)
            size = d["size"]
            for change in (dict(base=[base[0], base[1] + 1]), dict(base=[base[0] - 1, base[1]]),
                           dict(size=[size[0], size[1] + 1]), dict(size=[size[0] - 2, size[1]])):
                with self.subTest(name=name, change=change):
                    old = dict(d)
                    d.update(change)
                    with self.assertRaisesRegex(StopProbe, "kích thước đã biết"):
                        snap.frame(layout.shop_buy(1))
                    d.update(old)

    def test_open_but_refused_is_not_reported_as_closed(self):
        name = "khung_20261223_142940"
        snap = self.load(name)
        for d in snap.dialogs:
            if d["kind"] in ("keep", "shop_list"):
                d["base"] = [1, 1]
        targets = probe.wanted(snap)
        frames, problems = {}, {}
        for t in targets:
            try:
                frames[t] = snap.frame(t)
            except StopProbe as exc:
                problems[t] = str(exc)
        config = replace(OWNER, buy_confirm_point=(.5, .5))
        rows = probe.compare(frames, probe.saved_points(config, self.LOGS[name]), problems)
        text = "\n".join(probe.report(snap, frames, problems, rows, self.LOGS[name], []))
        self.assertIn("Shop J Món #1: chưa so được, đã mở nhưng không xác minh được: danh sách món Shop J không đúng", text)
        self.assertIn("Lưới Túi Đế Vương: chưa so được, đã mở nhưng không xác minh được: Túi Đế Vương", text)
        self.assertIn("✘ Lưới Túi Đế Vương Win_InventoryExtra1: đã mở nhưng không xác minh được", text)
        self.assertIn("Nút Mua (popup): chưa so được, hộp chưa mở", text)
        self.assertNotIn("túi chưa mở", text)

    def test_event_popup_is_below_the_bag_and_only_blocks_where_it_has_an_icon(self):
        snap = self.load("khung_20261223_142647")
        names = [d["name"] for d in snap.dialogs]
        self.assertGreater(names.index("Win_GameEventPop"), names.index("Win_Inventory"))
        cells = [layout.bag_cell(i) for i in range(35)]
        # Đưa lên trên: chỗ trong suốt của hộp không nhận chuột, biểu tượng đang hiện thì có.
        event = snap.dialogs.pop(names.index("Win_GameEventPop"))
        snap.dialogs.insert(0, event)
        self.assertEqual([t for t in cells if snap.cover(t)], [])
        for icon in event["controls"]:
            icon["shown"] = True
        self.assertEqual([t for t in cells if snap.cover(t) == "hộp Win_GameEventPop"], cells[15:25])


class ReaderTests(ReaderCase):
    def test_point_needs_two_equal_snapshots_and_follows_a_moved_dialog(self):
        reader, game, scene = self.reader()
        game.steps = {2: lambda s: s.move(s.bag, -50, -30)}
        self.assertEqual(reader.point(layout.DESTROY, no_wait), scene.center(scene.bag, "Btn_Destroy"))
        self.assertEqual(game.shots, 3)

    def test_dialog_that_never_rests_stops(self):
        reader, game, _ = self.reader()
        game.steps = {n: lambda s: s.move(s.bag, -1, 0) for n in range(1, 200)}
        with self.assertRaisesRegex(StopProbe, "chưa đứng yên"):
            reader.point(layout.DESTROY, no_wait)

    def test_moved_bag_invalidates_scanned_cells_even_by_exactly_one_cell(self):
        reader, _, scene = self.reader()
        centers = [f.center for f in reader.cells("bag", no_wait)]
        self.assertEqual(reader.cell_point("bag", centers[12], no_wait), centers[12])
        scene.move(scene.bag, -(scene.bag["controls"][1]["rect"][0] - scene.bag["controls"][0]["rect"][0]), 0)
        with self.assertRaisesRegex(StopProbe, "đã dời"):
            reader.cell_point("bag", centers[12], no_wait)
        with self.assertRaisesRegex(StopProbe, "đã dời"):
            reader.cells("bag", no_wait)

    def test_cell_needs_a_verified_grid_and_exact_center(self):
        reader, _, scene = self.reader()
        with self.assertRaisesRegex(StopProbe, "Chưa xác minh lưới"):
            reader.cell_point("bag", (1, 1), no_wait)
        x, y = reader.cells("bag", no_wait)[3].center
        for point in ((x + 8, y), scene.center(scene.keep2, "Item_03")):
            with self.assertRaisesRegex(StopProbe, "không phải tâm"):
                reader.cell_point("bag", point, no_wait)

    def test_bag_closed_midway_stops(self):
        reader, game, _ = self.reader()
        center = reader.cells("bag", no_wait)[0].center
        game.steps = {game.shots + 2: lambda s: s.dialogs.remove(s.bag)}
        with self.assertRaisesRegex(StopProbe, "Túi B không mở"):
            reader.cell_point("bag", center, no_wait)

    def test_cover_waits_then_stops(self):
        reader, game, scene = self.reader()
        cover = scene.add(None, "Win_Set", scene.bag["pos"], size=scene.bag["size"], top=True)
        with self.assertRaisesRegex(StopProbe, "bị hộp Win_Set che"):
            reader.point(layout.DESTROY, no_wait)
        game.steps = {game.shots + 3: lambda s: s.dialogs.remove(cover)}
        self.assertEqual(reader.point(layout.DESTROY, no_wait), scene.center(scene.bag, "Btn_Destroy"))

    def test_agent_errors_and_window_change_stop(self):
        for error, reason in (("idle", "không vẽ"), ("nogame", "chưa thấy giao diện"), ("read", "Không đọc được")):
            reader, game, _ = self.reader()
            game.steps = {1: {"error": error}}
            with self.assertRaisesRegex(StopProbe, reason):
                reader.point(layout.DESTROY, no_wait)
        with patch("layout_source.verify", side_effect=StopProbe("Thông số cửa sổ thay đổi")), \
                self.assertRaisesRegex(StopProbe, "cửa sổ thay đổi"):
            reader.point(layout.DESTROY, no_wait)

    def test_hook_removed_on_exit_and_error_and_state_is_per_process(self):
        reader, game, _ = self.reader()
        other, other_game, _ = self.reader()
        reader.cells("bag", no_wait)
        with self.assertRaisesRegex(StopProbe, "Chưa xác minh lưới"):
            other.cell_point("bag", (1, 1), no_wait)
        reader.close()
        self.assertEqual((game.live, game.stopped, len(other_game.live)), (set(), 1, 1))
        with self.assertRaisesRegex(StopProbe, "chưa mở"):
            reader.snapshot()

    def test_wrong_build_or_process_never_starts(self):
        scene = Scene()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, pid, digest, reason in (("xajh.exe", 78, BUILD, "tiến trình khác"), ("a.exe", 77, BUILD, "tiến trình khác"),
                                          ("xajh.exe", 77, "0" * 64, "SHA-256")):
            (folder / name).write_bytes(b"")
            game = FakeLayoutGame(scene, pid, folder / name)
            with patch("layout_source.verify"), patch("layout_source.hashlib.sha256") as sha, \
                    self.assertRaisesRegex(StopProbe, reason):
                sha.return_value.hexdigest.return_value = digest
                with layout.LayoutReader(game, 77, 5, BUILD, scene.pos):
                    pass
            game.start.assert_not_called()
            self.assertEqual(game.live, set())
        with patch("layout_source.identify", return_value="b6d2116f"), self.assertRaisesRegex(StopProbe, "chưa đối chiếu"):
            layout.supported_layout(1)

    def test_match_shop_and_keep(self):
        scene = Scene()
        snap = scene.snapshot()
        self.assertEqual(layout.match_shop_slot(snap, scene.center(scene.shop_list, "Btn_Buy7")), 7)
        self.assertIsNone(layout.match_shop_slot(snap, (0, 0)))
        centers = [scene.center(scene.keep2, f"Item_{i:02d}") for i in range(20)]
        self.assertEqual(layout.match_keep_bag(snap, centers), KEEP2)
        self.assertIsNone(layout.match_keep_bag(snap, centers[5:] + centers[:5]))
        for bad in (0, 11):
            with self.assertRaises(StopProbe):
                layout.shop_buy(bad)


class F7Tests(ReaderCase):
    """Các bước bấm thật của tab Túi B; chỉ game, Frida và chuột là giả."""

    def tab(self, **config):
        reader, game, scene = self.reader(Scene(popup=True))
        tab = object.__new__(BagFilterTab)
        tab.config = BagFilterConfig(**{
            "frida_layout_mode": True, "keep_layout_bag": KEEP2, "auto_arrange_windows": False, "action_delay": 0,
            "bag_grid_region": (0, 0, .1, .1), "keep_grid_region": (0, 0, .1, .1), "destroy_btn_point": (.01, .01),
            "sort_btn_point": (.01, .01), "shop_items": [ShopItemTarget("A", (.01, .01), 2)]} | config)
        tab._layout, tab._stop_event, tab._destroy_mode_active = reader, Mock(), False
        tab._stop_event.wait.return_value = False
        self.clicks = []
        tab._do_click = lambda x, y: self.clicks.append((x, y))
        tab._do_drag = lambda *p: self.clicks.append(p)
        tab._do_move = tab._do_press_vk = Mock()
        tab._game_geometry = lambda: (5, (*scene.pos.origin, *scene.pos.size))
        self.enterContext(patch("bag_filter_tab.time.sleep"))
        return tab, game, scene

    def test_off_by_default_and_loader_needs_an_explicit_true(self):
        self.assertFalse(BagFilterConfig().frida_layout_mode)
        path = Path(self.enterContext(tempfile.TemporaryDirectory()), "c.json")
        for value, expected in ((None, False), (1, False), ("true", False), (True, True)):
            path.write_text(json.dumps({"frida_layout_mode": value, "shop_items": [
                {"name": "A", "point": [0, 0], "slot": 3}, {"name": "B", "point": [0, 0], "slot": 11}]}))
            loaded = BagFilterConfig.load(path)
            self.assertIs(loaded.frida_layout_mode, expected)
            self.assertEqual([i.slot for i in loaded.shop_items], [3, None])

    def test_off_uses_saved_points_and_never_touches_the_reader(self):
        tab, game, _ = self.tab(frida_layout_mode=False)
        shots = game.shots
        tab._perform_destroy_slot(300, 200)
        self.assertEqual(self.clicks, [(round(120 + 15.81), 49), (300, 200)])
        self.assertEqual(game.shots, shots)

    def test_destroy_clicks_the_live_cell_and_button(self):
        for order in ("btn_then_item", "item_then_btn"):
            tab, _, scene = self.tab(destroy_order=order)
            _, cells = layout_grid(tab, "bag")
            tab._perform_destroy_slot(*cells[8])
            item, button = scene.center(scene.bag, "Item_08"), scene.center(scene.bag, "Btn_Destroy")
            self.assertEqual(self.clicks, [button, item] if order == "btn_then_item" else [item, button])

    def test_destroy_stops_without_click_when_anything_is_off(self):
        for reason, change in {
            "đã dời": lambda s: s.move(s.bag, -31, 0),
            "không mở": lambda s: s.dialogs.remove(s.bag),
            "che": lambda s: s.add(None, "Win_Set", s.bag["pos"], size=s.bag["size"], top=True),
        }.items():
            with self.subTest(reason):
                tab, _, scene = self.tab()
                _, cells = layout_grid(tab, "bag")
                change(scene)
                with self.assertRaisesRegex(StopProbe, reason):
                    tab._perform_destroy_slot(*cells[8])
                self.assertEqual(self.clicks, [])
                self.assertFalse(tab._destroy_mode_active)

    def test_bag_moved_between_destroy_button_and_item_stops_before_the_item(self):
        tab, _, scene = self.tab()
        _, cells = layout_grid(tab, "bag")
        tab._do_click = lambda x, y: (self.clicks.append((x, y)), scene.move(scene.bag, -31, 0))
        with self.assertRaisesRegex(StopProbe, "đã dời"):
            tab._perform_destroy_slot(*cells[8])
        self.assertEqual(len(self.clicks), 1)

    def test_keep_move_uses_only_the_chosen_emperor_bag(self):
        tab, _, scene = self.tab()
        tab._is_slot_empty_fast = Mock(side_effect=[True, False])
        _, cells = layout_grid(tab, "bag")
        region, keep = layout_grid(tab, "keep")
        self.assertEqual(tab._move_to_keep(*cells[0], *keep[4], region, no_mouse=False), (True, False))
        self.assertEqual(self.clicks, [(*scene.center(scene.bag, "Item_00"), *scene.center(scene.keep2, "Item_04"))])
        tab.config.keep_layout_bag = ""
        with self.assertRaisesRegex(StopProbe, "Chưa chọn đúng Túi Đế Vương"):
            layout_grid(tab, "keep")

    def test_rows_and_columns_must_match_the_game(self):
        for change in ({"bag_rows": 6}, {"bag_cols": 7}, {"bag_rows": 5, "bag_cols": 7}):
            tab, _, _ = self.tab(**change)
            with self.assertRaisesRegex(ValueError, "7 hàng x 5 cột"):
                layout_grid(tab, "bag")
            self.assertIn("7 hàng x 5 cột", tab._layout_start_problem())

    def test_missing_reader_stops_instead_of_using_saved_points(self):
        tab, _, _ = self.tab()
        tab._layout = None
        with self.assertRaisesRegex(ValueError, "chưa mở"):
            tab._perform_destroy_slot(300, 200)
        self.assertEqual(self.clicks, [])
        tab._frida_text_active, tab._frida_text_problem = False, "denied"
        with self.assertRaisesRegex(ValueError, "không dùng vị trí đã lưu"), tab._layout_session("[T]"):
            self.fail("không được chạy tiếp")

    def test_start_conditions(self):
        tab, _, _ = self.tab()
        self.assertIsNone(tab._layout_start_problem())
        for change, reason in (({"auto_arrange_windows": True}, "bỏ tick"),
                               ({"destroy_confirm_point": (.1, .1)}, "xác nhận Hủy"), ({"keep_layout_bag": ""}, "Đế Vương nào"),
                               ({"shop_items": [ShopItemTarget("A", (0, 0))]}, "chưa gán"), ({"shop_items": []}, "chưa gán")):
            tab, _, _ = self.tab(**change)
            self.assertIn(reason, tab._layout_start_problem())
            tab.config.frida_layout_mode = False
            self.assertIsNone(tab._layout_start_problem())

    def test_session_opens_and_always_closes_the_reader(self):
        tab, _, scene = self.tab()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (folder / "xajh.exe").write_bytes(b"")
        game = FakeLayoutGame(scene, 77, folder / "xajh.exe")
        tab._frida_text_active, tab._text_reader = True, Mock()
        tab._text_reader.layout_reader.side_effect = lambda hwnd: layout.LayoutReader(game, 77, hwnd, BUILD, scene.pos)
        with self.assertRaisesRegex(RuntimeError, "hỏng"), tab._layout_session("[T]"):
            self.assertEqual(len(game.live), 1)
            raise RuntimeError("hỏng")
        self.assertEqual((game.live, tab._layout), (set(), None))

    def test_mapping_is_saved_only_after_the_owner_agrees(self):
        for answer in (False, True):
            tab, _, _ = self.tab(keep_layout_bag="", shop_items=[ShopItemTarget("A", (.1, .1))])
            tab._running, tab.root, tab.var_keep_bag = False, None, Mock()
            tab._log = tab._refresh_shop_items_list = tab.sync_ui_to_config = Mock()
            with patch("bag_filter_tab.messagebox.askyesno", return_value=answer):
                tab._confirm_layout([(.1, .1)], [4], KEEP2)
            self.assertEqual((tab.config.shop_items[0].slot, tab.config.keep_layout_bag),
                             (4, KEEP2) if answer else (None, ""))


class ProbeTests(ReaderCase):
    def test_report_and_picture(self):
        reader, _, scene = self.reader()
        snap, frames, problems = probe.measure(reader, no_wait)
        self.assertEqual((len(frames), problems), (35 + 2 + 40 + 10, {}))
        client = (*scene.pos.origin, *scene.pos.size)
        rows = probe.compare(frames, probe.saved_points(OWNER, client))
        text = "\n".join(probe.report(snap, frames, problems, rows, client, [(0, 0, 1920, 1200)]))
        self.assertIn("✔ Lưới Túi B: 7 hàng x 5 cột", text)
        self.assertIn("mọi ô lưu nằm trong ô thật", text)
        self.assertNotIn("⚠", text)
        self.assertNotIn("TOÀN MÀN HÌNH", text)
        image = probe.draw(probe.Image.new("RGB", client[2:]), frames, rows, snap, client[:2])
        f = frames[layout.DESTROY]
        self.assertEqual(image.getpixel((round(f.left - client[0]) + 6, round(f.top - client[1]))), (239, 68, 68))

    def test_open_popup_reports_the_shop_buttons_it_covers(self):
        scene = Scene(popup=True)
        snap = scene.snapshot()
        frames = {t: snap.frame(t) for t in probe.wanted(snap)}
        text = "\n".join(probe.report(snap, frames, {}, [], (0, 0, 1581, 900), []))
        self.assertIn("nút Btn_Buy của hộp Mua: tâm", text)
        self.assertIn("Btn_Buy7 của danh sách món Shop J đang bị hộp Win_QshopCheckSingle che", text)

    def test_full_screen_closed_dialogs_and_shifted_saved_grid_are_reported(self):
        scene = Scene(*WINDOWS["full 1920x1080 màn hình phụ"], shop=False, keep=False)
        reader, _, _ = self.reader(scene)
        snap, frames, problems = probe.measure(reader, no_wait)
        client = (-1920, 0, 1920, 1080)
        rows = probe.compare(frames, probe.saved_points(OWNER, client))
        text = "\n".join(probe.report(snap, frames, problems, rows, client, [client]))
        self.assertIn("TOÀN MÀN HÌNH", text)
        self.assertIn("Shop J: chưa mở", text)
        self.assertRegex(text, r"Lưới Túi B: ⚠ \d+ ô lưu nằm ngoài ô thật")

    def test_failed_capture_still_draws(self):
        with patch("probe_layout.open_wgc_window", side_effect=ValueError("đen")):
            image, note = probe.capture(5, (0, 0, 40, 30))
        self.assertEqual(image.size, (40, 30))
        self.assertIn("KHÔNG được", note)

    def test_probe_has_no_input_or_memory_write(self):
        code = Path(probe.__file__).read_text(encoding="utf-8") + layout.SOURCE + Path(layout.__file__).read_text(encoding="utf-8")
        for banned in ("click_at", "press_vk", "PostMessage", "SendMessage", "SendInput", "SetCursorPos", "NativeFunction",
                       "Interceptor.replace", "Memory.", ".retval", "onLeave", "config.save", ".save(BAG"):
            self.assertNotIn(banned, code)
        self.assertIsNone(re.search(r"\.write(?!_)[A-Z]\w*\(", layout.SOURCE))


@unittest.skipUnless(shutil.which("node"), "cần Node.js để chạy agent JS")
class AgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scene = Scene(popup=True)
        scene.add("forge", "Win_EquipServ_Main", (0, 0))  # Agent nhận loại hộp này bằng tên.
        scene.add("artifact", "Win_EquipServ_ArtifactRebuild", (10, 10))
        scene.add(None, "Win_Top", (5, 5), size=(20, 20), top=True)
        for i, dialog in enumerate(d for d in scene.dialogs if not d["kind"]):
            dialog["controls"] = [scene.control(dialog, i, "Btn_Khac", (1, 1, 8, 8))]
        scene.dialogs.insert(1, {**scene.add(None, "DragDrop", (7, 7), size=(32, 32)), "kind": "drag",
                                 "held": {"dialog": "Win_Inventory", "control": "Item_03", "slot": 38, "pack": 2},
                                 "controls": []})
        box = scene.add(None, "Game_DropItem", (3, 3), size=(9, 9))
        box["controls"] = [{**scene.control(box, i, n, (1, 1, 8, 8)), "words": words} for i, (n, words) in enumerate(
            (("", "Xác nhận tiêu hủy ^ff00ffMón A không?"), ("IDYES", "Xác nhận"), ("IDNO", None)))]
        box["ask"] = {"slot": 38, "pack": 2, "text": "Xác nhận\nXác nhận tiêu hủy ^ff00ffMón A không?"}
        scene.dialogs[:] = [d for d in scene.dialogs if d["name"] != "DragDrop" or d["kind"]]
        bag = next(d for d in scene.dialogs if d["kind"] == "bag")
        bag["controls"].append({**scene.control(bag, 90, "Txt_BagNum", (1, 1, 8, 8)), "words": "13/130"})
        bag["used"] = True
        scene.panel("^00ff00Lực Đạo + 120", (30, 40, 200, 300))
        scene.panel("Đang mặc", (232, 40, 200, 280), control=None, dialog=None, compare=True)
        cls.scene = scene.data()
        members = {k: {n: s.offset for n, s in v[2].items() if s.offset is not None} for k, v in layout.LAYOUT.items()}
        with tempfile.TemporaryDirectory() as tmp:
            agent, params = Path(tmp, "agent.js"), Path(tmp, "params.json")
            agent.write_text(layout.SOURCE, encoding="utf-8")
            params.write_text(json.dumps(dict(digest=BUILD, profile=layout.BUILDS[BUILD], members=members, scene=cls.scene)),
                              encoding="utf-8")
            harness = Path(__file__).parent / "js" / "layout_agent_harness.js"
            done = subprocess.run(["node", str(harness), str(agent), str(params)], capture_output=True, text=True,
                                  encoding="utf-8", timeout=60)
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.out = json.loads(done.stdout)
        for dialog in cls.scene["dialogs"]:
            used = dialog.pop("used", False)
            for control in dialog["controls"]:
                words = control.pop("words", None)
                if used and words:
                    control["label"] = words

    def test_agent_returns_the_scene_in_top_to_bottom_order(self):
        for name in ("scene", "midframe"):
            data = self.out[name]["data"]
            self.assertEqual(data["viewport"], self.scene["viewport"])
            self.assertEqual(data["dialogs"], self.scene["dialogs"])
            self.assertEqual(data["panels"], self.scene["panels"])
        layout.Snapshot(self.out["scene"]["data"], Scene().pos).frame(layout.DESTROY)

    def test_item_stuck_to_the_cursor_names_the_cell_it_came_from(self):
        held = {name: layout.Snapshot(self.out[name]["data"], Scene().pos).held() for name in ("scene", "dragEmpty", "dragBad")}
        self.assertEqual(held, {"scene": ("Win_Inventory", "Item_03"), "dragEmpty": ("", ""), "dragBad": ("", "")})
        self.assertEqual(held["scene"], layout.cell_key(layout.bag_cell(3)))
        self.assertEqual(layout.held_title(held["scene"]), "ô #4 Túi B")
        self.assertIsNone(Scene().snapshot().held())

    def test_used_cells_line_is_read_only_from_the_control_the_game_writes(self):
        pos = Scene().pos
        self.assertEqual(layout.Snapshot(self.out["scene"]["data"], pos).label("bag", "Txt_BagNum"), "13/130")
        self.assertEqual(layout.Snapshot(self.out["otherLabel"]["data"], pos).label("bag", "Txt_BagNum"), "")

    def test_destroy_question_names_the_item_it_will_destroy(self):
        pos = Scene().pos
        snap = layout.Snapshot(self.out["scene"]["data"], pos)
        self.assertEqual(snap.held_item(), (38, 2))
        self.assertEqual(snap.asked_item(), ((38, 2), "Xác nhận\nXác nhận tiêu hủy ^ff00ffMón A không?"))
        self.assertEqual(layout.Snapshot(self.out["askBad"]["data"], pos).asked_item(), (None, ""))
        self.assertIsNone(layout.Snapshot(self.out["dragBad"]["data"], pos).held_item())
        self.assertEqual((Scene().snapshot().held_item(), Scene().snapshot().asked_item()), (None, (None, "")))

    def test_bad_material_text_does_not_break_the_snapshot(self):
        dialog = next(d for d in self.out["badMaterial"]["data"]["dialogs"] if d["kind"] == "artifact")
        item = next(c for c in dialog["controls"] if c["name"] == "Img_Item")
        self.assertIn("lạ", item["material"]["error"])

    def test_hidden_dialog_is_left_out_and_bad_name_is_not_fatal(self):
        self.assertEqual(self.out["hidden"]["data"]["dialogs"], self.scene["dialogs"][:-1])
        self.assertEqual(self.out["badName"]["data"]["dialogs"][-1]["name"], "?")

    def test_unreadable_or_missing_data_is_an_error_not_a_partial_result(self):
        self.assertEqual({k: self.out[k]["data"]["error"] for k in ("unreadable", "loop", "idle", "noGame")},
                         {"unreadable": "read", "loop": "read", "idle": "idle", "noGame": "nogame"})
        self.assertEqual(self.out["stalledLate"]["error"], "idle")

    def test_bad_panel_does_not_break_finding_buttons(self):
        snap = layout.Snapshot(self.out["badPanel"]["data"], Scene().pos)
        snap.frame(layout.DESTROY)
        with self.assertRaisesRegex(StopProbe, "bảng thuộc tính"):
            snap.panels()

    def test_board_that_is_not_drawn_is_not_reported(self):
        """Hộp luôn nằm trong danh sách với cờ hiện = 1; chỉ lần vẽ có đủ chữ mới được tính."""
        for name in ("unbuilt", "otherClass"):
            self.assertEqual((self.out[name]["data"]["panels"], self.out[name]["data"]["panel_error"]), ([], None))

    def test_wrong_signature_never_hooks(self):
        self.assertEqual([self.out[k] for k in ("wrongBytes", "wrongPanel", "wrongSlot", "wrongClass", "unknown")],
                         ["Sai bản Render"] * 3 + ["Sai lớp bag", "Unknown build"])

    def test_roll_requests_are_only_counted(self):
        self.assertEqual(self.out["rolls"], {"first": [1, 0], "second": [1, 3], "left": [True, False], "again": [2, 0]})
        self.assertEqual(self.out["badRoll"], ["Sai hàm gửi yêu cầu tẩy", True])

    def test_hook_only_lives_while_needed(self):
        self.assertFalse(self.out["lazy"])
        self.assertEqual(self.out["lifecycle"], {"during": True, "idle": False, "again": True, "stopped": "stopped",
                                                 "hooked": False, "detached": 4})


if __name__ == "__main__":
    unittest.main()
