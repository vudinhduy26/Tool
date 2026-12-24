"""Bản dò DoBang32: tự rê bằng Rê ảo, đối chiếu chuột thật, chỉ tính bảng game đang vẽ. Game giả hoàn toàn."""
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

import layout_source as layout
import probe_panel as probe
from layout_fakes import BUILD, FakeLayoutGame, Scene
from quantity_source import Geometry, StopProbe
from test_panel import ITEM, OTHER, SIZES

LINH = "^ffffffGiới Chỉ\\r^00ff00Lực Đạo + 12\\r^00ff00Bạo Kích + 3%"


class Game:
    """Có bảng Tẩy Luyện, Truyền Kỳ và Túi B; bảng thuộc tính chỉ hiện khi chuột (thật hoặc giả) ở đúng ô có món."""

    def __init__(self, folder, pos=SIZES["1920x1080"], items=None):
        self.scene = Scene(pos, 1.0, keep=False, shop=False)
        self.board = self.scene.add(None, layout.HINT_BOARD, (261, 79), size=(165, 388))
        self.board.update(kind="hint", hint=[1, 0, 0, 0, 1, 30], hit=False)
        self.items = items if items is not None else {
            ("Win_EquipServ_ArtifactRebuild", "Img_Equip"): ITEM, ("Win_EquipServ_LegendRebuild", "Img_Equip"): LINH,
            ("Win_Inventory", "Item_00"): ITEM}
        for i, name in enumerate(("Win_EquipServ_ArtifactRebuild", "Win_EquipServ_LegendRebuild")):
            dialog = self.scene.add(None, name, (100, 100 + 300 * i), size=(364, 200))
            dialog["controls"] = [self.scene.control(dialog, 0, "Btn_Confirm", (180, 20, 97, 32)),
                                  self.scene.control(dialog, 1, "Img_Equip", (204, 110, 64, 64))]
        (folder / "xajh.exe").write_bytes(b"")
        self.api = FakeLayoutGame(self.scene, 77, folder / "xajh.exe")
        real = self.api.snapshot
        self.api.snapshot = lambda timeout, full=False: (self.draw(), real(timeout, full))[1]
        self.fake = self.real = None  # Điểm game đọc: Rê ảo, hoặc chuột thật trong cửa sổ game.
        self.t, self.hovers, self.released, self.on_wait = 0.0, [], 0, lambda: None

    def draw(self):
        self.scene.panels.clear()
        point = self.fake or self.real
        for d in self.scene.dialogs if point else ():
            for c in d["controls"]:
                text = self.items.get((d["name"], c["name"]))
                x, y, w, h = self.scene.snapshot().control_frame(d, c) if text else (0, 0, 0, 0)
                if text and x <= point[0] < x + w and y <= point[1] < y + h:
                    self.scene.panel(text, (300, 200, 165, 388), c["name"], d["name"])

    # Phần của VirtualHoverHook; không có hàm bấm nào.
    def hover(self, _hwnd, point):
        self.fake = point
        self.hovers.append(point)

    def release(self):
        self.fake = None
        self.released += 1

    def wait(self, seconds):
        self.t += max(seconds, 0.01)
        self.on_wait()


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("layout_source.verify", "probe_panel.verify"):
            self.enterContext(patch(name))
        self.enterContext(patch("probe_panel.get_physical_client_rect", return_value=(0, 0, 100, 100)))
        self.enterContext(patch("layout_source.hashlib.sha256")).return_value.hexdigest.return_value = BUILD
        self.rows, self.said = [], []

    def probe(self, game, *, hook=True, seconds=120):
        self.enterContext(patch("probe_panel.geometry", side_effect=lambda _h: game.scene.pos))
        made = probe.Probe(game.api, 77, 5, BUILD, self.rows.append, lambda n: self.folder / f"{n}.png",
                           hook=game if hook else None, seconds=seconds, wait=game.wait, clock=lambda: game.t,
                           say=self.said.append, grab=lambda *_a: (Image.new("RGB", (400, 400)), ""),
                           cursor=lambda _h: ((0, 0), game.real is not None))
        return made

    def test_hovers_every_group_by_itself_and_stops_when_complete(self):
        game = Game(self.folder)

        def owner():
            done = made.done
            if {"weapon", "tu_linh", "bag"} <= set(done) and "resize" not in done and game.scene.pos == SIZES["1920x1080"]:
                game.scene.pos, game.scene.width, game.scene.height = SIZES["2560x1080"], 2560, 1080
                made.wait_error = True
            elif "resize" in done and "real" not in done and game.fake is None:
                game.real = game.hovers[-2]  # Chủ tự rê vào đúng món Rê ảo vừa đọc.

        game.on_wait = owner
        real = game.api.snapshot

        def snapshot(timeout, full=False):
            if getattr(made, "wait_error", False):
                made.wait_error = False
                raise StopProbe("Thông số cửa sổ thay đổi (size). Dừng nhập.")
            return real(timeout, full)

        game.api.snapshot = snapshot
        made = self.probe(game)
        made.run()
        self.assertTrue(made.finished, made.summary())
        self.assertIn("1920x1080, 2560x1080", made.done["resize"])
        self.assertIn("giống hệt", made.done["real"])
        self.assertIsNone(game.fake)
        self.assertTrue((self.folder / "1.png").exists())
        self.assertIn("ĐỦ DỮ LIỆU", "\n".join(self.said))
        hovered = [r for r in self.rows if r.get("hover") == "ảo"]
        self.assertTrue(all(r["stable"] for r in hovered))
        states = [r["states"] for r in self.rows if "states" in r and r["target"][1] == "Img_Equip"][0]
        self.assertEqual({k: v["drawn"] for k, v in states.items()}, {"trước": 0, "đang rê": 1, "sau khi thả": 0})
        self.assertEqual(states["trước"]["boards"][layout.HINT_BOARD]["flags"][0], 1)  # Có tên mà không hiện.

    def test_real_mouse_in_the_game_stops_hovering_at_once(self):
        game = Game(self.folder, items={})
        game.on_wait = lambda: setattr(game, "real", (5, 5)) if game.hovers else None
        made = self.probe(game, seconds=5)
        made.run()
        self.assertEqual(len(game.hovers), 2)  # Chỗ trống rồi ô đầu tiên; chuột thật vào là không rê thêm lần nào.
        self.assertIsNone(game.fake)
        self.assertEqual(made.done, {})
        self.assertIn("chỉ quan sát", "\n".join(self.said))

    def test_table_of_another_slot_is_not_accepted(self):
        game = Game(self.folder, items={})
        game.draw = lambda: (game.scene.panels.clear(), game.scene.panel(ITEM, (9, 9, 165, 388), "Img_Equip7", "Win_X"))
        made = self.probe(game, seconds=8)
        made.run()
        self.assertEqual((made.done, [r for r in self.rows if "hover" in r]), ({}, []))

    def test_empty_place_is_tried_again_and_bag_search_is_limited(self):
        game = Game(self.folder, items={})
        made = self.probe(game, seconds=60)
        made.run()
        counts = {}
        for r in self.rows:
            if "states" in r:
                counts[tuple(r["target"])] = counts.get(tuple(r["target"]), 0) + 1
        self.assertGreater(counts["Win_EquipServ_ArtifactRebuild", "Img_Equip"], 1)
        self.assertEqual(sum(v for (d, _c), v in counts.items() if d == "Win_Inventory"), probe.BAG_TRIES)

    def test_ctrl_c_gives_the_mouse_back(self):
        game = Game(self.folder)

        def stop():
            if game.fake and len(game.hovers) > 1:
                raise KeyboardInterrupt

        game.on_wait = stop
        game.items = {}
        with self.assertRaises(KeyboardInterrupt):
            self.probe(game).run()
        self.assertIsNone(game.fake)
        self.assertEqual(game.api.live, set())  # Script dò khung cũng đã gỡ.

    def test_watch_only_mode_never_fakes_the_mouse(self):
        game = Game(self.folder)
        target = next(d for d in game.scene.dialogs if d["name"] == "Win_EquipServ_ArtifactRebuild")
        game.real = game.scene.snapshot().control_frame(target, target["controls"][1]).center
        made = self.probe(game, hook=False, seconds=5)
        made.run()
        self.assertEqual((game.hovers, list(made.done)), ([], ["weapon"]))
        self.assertNotIn("real", made.steps)

    def test_steps_need_the_right_window_and_opt_lines(self):
        row = {"compare": False, "opts": ["x"], "skill": "s", "control": "Img_Equip", "dialog": "Win_EquipServ_ArtifactRebuild"}
        for change, legend, step in (({}, False, "weapon"), ({"opts": []}, False, None), ({"compare": True}, False, None),
                                     ({"skill": None}, False, None), ({"dialog": probe.LEGEND}, True, "tu_linh"),
                                     ({"dialog": "Win_EquipServ_Main", "control": "Img_Equip4"}, True, "tu_linh"),
                                     ({"dialog": "Win_EquipServ_Main", "control": "Img_Equip4"}, False, None),
                                     ({"dialog": "Win_Inventory", "control": "Item_03"}, False, "bag"),
                                     ({"dialog": "Win_InventoryExtra1", "control": "Item_03"}, False, "bag"),
                                     ({"dialog": "Win_QShop"}, False, None)):
            with self.subTest(change):
                self.assertEqual(probe.step_of(row | change, legend), step)

    def test_lua_match_tells_the_worn_item_apart(self):
        game = Game(self.folder)
        made = self.probe(game)
        made.lua = Mock()
        made.lua.take.return_value = {"records": [{"out": ITEM}, {"out": OTHER}]}
        game.scene.panel(ITEM, (9, 9, 165, 388))
        game.scene.panel(OTHER, (180, 9, 165, 388), compare=True)
        self.assertEqual(made._lua_match(game.scene.snapshot().panels()),
                         {"records": 2, "items": 2, "match": True, "last_is_worn": True})

    def test_foreign_text_is_masked_in_the_log(self):
        scene = Scene(Geometry((1920, 1080), 96, 96, (0, 0), 0), 1.0)
        scene.panel("^ffffffNguyễnVănA: bán kiếm giá rẻ nhé", (9, 9, 165, 388))
        row = probe.panel_row(scene.snapshot().panels()[0], (0, 0), (1920, 1080))
        self.assertNotIn("NguyễnVănA", json.dumps(row, ensure_ascii=False))

    def test_probe_only_hovers(self):
        code = Path(probe.__file__).read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"set_key|click|press_|SendInput|SetCursorPos|PostMessage|SendMessage",
                                    re.sub(r'""".*?"""|#.*|KHÔNG click', "", code, flags=re.S)))


if __name__ == "__main__":
    unittest.main()
