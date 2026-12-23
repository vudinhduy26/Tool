"""Bảng thuộc tính lấy thẳng từ game: khung theo client, đúng ở mọi cỡ cửa sổ, và bản dò DoBang32."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

import layout_source as layout
import probe_panel as probe
from layout_fakes import BUILD, FakeLayoutGame, Scene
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
                self.assertEqual((panel.text, panel.control), (ITEM, "Img_Equip"))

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

    def test_unreadable_panel_stops_only_the_panel(self):
        scene = Scene()
        data = scene.data() | {"panel_error": "Độ dài chữ lạ"}
        snap = layout.Snapshot(data, scene.pos)
        snap.frame(layout.bag_cell(0))  # Tìm ô Túi B không bị ảnh hưởng.
        with self.assertRaisesRegex(StopProbe, "Độ dài chữ lạ"):
            snap.panels()


class ProbeTests(unittest.TestCase):
    def test_probe_records_each_item_once_and_follows_a_resize(self):
        path = Path(self.enterContext(__import__("tempfile").TemporaryDirectory()))
        (path / "xajh.exe").write_bytes(b"")
        self.enterContext(patch("layout_source.verify"))
        self.enterContext(patch("probe_panel.verify"))
        self.enterContext(patch("probe_panel.get_physical_client_rect", return_value=(0, 0, 100, 100)))
        self.enterContext(patch("layout_source.hashlib.sha256")).return_value.hexdigest.return_value = BUILD
        scene = Scene(SIZES["1920x1080"], 1.0)
        geo = self.enterContext(patch("probe_panel.geometry", side_effect=lambda _h: scene.pos))
        game = FakeLayoutGame(scene, 77, path / "xajh.exe")
        chat = "^ffffffNguyễnVănA: bán kiếm giá rẻ nhé"

        def show(s):
            s.panel(ITEM, (100, 50, 220, 300))

        def resize(s):
            s.pos, s.width, s.height = SIZES["2560x1080"], 2560, 1080
            s.panels[0]["text"] = chat
            raise_later.append(1)

        raise_later = []
        real = game.snapshot

        def snapshot(timeout, full=False):
            data = real(timeout, full)
            if raise_later:
                raise_later.clear()
                raise StopProbe("Thông số cửa sổ thay đổi (size). Dừng nhập.")
            return data

        game.snapshot = snapshot
        game.steps = {4: show, 9: resize}
        rows, said, ticks = [], [], iter(range(10_000))
        stats = probe.observe(game, SimpleNamespace(pid=77), 5, BUILD, rows.append, lambda n: path / f"{n}.png",
                              seconds=30, wait=lambda _s: None, clock=lambda: next(ticks), say=said.append,
                              grab=lambda *_a: (Image.new("RGB", (100, 100)), ""))
        panels = [r for r in rows if "panel" in r]
        self.assertEqual([r["size"] for r in panels], [(1920, 1080), (2560, 1080)])
        first = panels[0]["panel"][0]
        self.assertEqual((first["frame"], len(first["opts"]), first["skill"]),
                         ((100, 50, 220, 300), 5, "[Hoa Sơn]Hi Di Kiếm+5"))
        self.assertEqual(stats["sizes"], {(1920, 1080), (2560, 1080)})
        self.assertTrue((path / "1.png").exists())
        text = json.dumps(rows, ensure_ascii=False)
        self.assertNotIn("NguyễnVănA", text)
        self.assertIn("Btn_Arrange", text)
        self.assertGreaterEqual(geo.call_count, 2)


if __name__ == "__main__":
    unittest.main()
