"""Nút Đúc lại và ô vũ khí của bảng Thần Khí lấy từ game. Số liệu bảng: log dò của chủ 23/12 21:59."""
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frida_tooltip as ft
import layout_source as layout
from app import AutoTayLuyenApp
from config import AppConfig
from layout_fakes import BUILD, FakeLayoutGame, Scene
from quantity_source import Geometry, StopProbe

LOG = Geometry((1600, 900), 144, 96, (159, 131), 0)
WINDOWS = {
    "1600x900 ở 150% (log của chủ)": (LOG, 0.78125),
    "1920x1080": (Geometry((1920, 1080), 96, 96, (0, 0), 0), 1.0),
    "2560x1080 màn hình phụ": (Geometry((2560, 1080), 96, 96, (-2560, 120), 0), 1.0),
    "cửa sổ nhỏ 1024x600": (Geometry((1024, 600), 96, 96, (300, 90), 0), 0.78125),
}


def forge(pos=LOG, scale=0.78125, at=(0, 0)):
    """Hai hộp như log: hộp con nằm khít Sub_Content của hộp chính."""
    scene = Scene(pos, scale, keep=False, shop=False)
    scene.dialogs.clear()
    scene.artifact = scene.add("artifact", "Win_EquipServ_ArtifactRebuild", (0, 0))
    scene.forge = scene.add("forge", "Win_EquipServ_Main", at)
    host = scene.control(scene.forge, 0, *layout.HOSTS["artifact"][1:])
    scene.forge["controls"].append(host)
    size = host["rect"][2:]
    scene.artifact.update(parent=scene.forge["id"], host=host["rect"][:2], size=size,
                          pos=[a + b for a, b in zip(at, host["rect"])], base=[int(v / scale + 0.5) for v in size])
    return scene


class LayoutTests(unittest.TestCase):
    def test_roll_counts_of_two_sessions_never_look_the_same(self):
        seen = []
        for _ in range(2):
            game = FakeLayoutGame(forge(), 9, Path("xajh.exe"))
            reader = layout.LayoutReader(game, 9, 1, BUILD, LOG)
            with patch("layout_source.verify"), patch.object(Path, "read_bytes", return_value=b""), \
                    patch("layout_source.hashlib.sha256") as sha:
                sha.return_value.hexdigest.return_value = BUILD
                with reader:
                    first, game.sent = reader.rolls(), 2
                    self.assertEqual((reader.rolls()[:-1], reader.rolls()[-1] - first[-1]), (first[:-1], 2))
                    game.rolls = Mock(side_effect=RuntimeError("Sai hàm"))
                    with self.assertRaisesRegex(StopProbe, "không đếm được"):
                        reader.rolls()
            with self.assertRaises(StopProbe):
                reader.rolls()
            seen.append(first)
        self.assertNotEqual(*seen)

    def test_numbers_match_the_owner_log(self):
        scene = forge()
        self.assertEqual((scene.artifact["pos"], scene.artifact["size"], scene.artifact["base"]),
                         ([92, 108], [284, 275], [364, 352]))
        snap = scene.snapshot()
        click, item = snap.frame(layout.ARTIFACT_CONFIRM), snap.frame(layout.ARTIFACT_ITEM)
        # Control trong log: Btn_Confirm (146, 158, 75, 25), Img_Equip (159, 90, 50, 50); 1 đơn vị game = 1,5 px.
        self.assertEqual(tuple(click), ((92 + 146) * 1.5 + 159, (108 + 158) * 1.5 + 131, 75 * 1.5, 25 * 1.5))
        self.assertEqual(tuple(item), ((92 + 159) * 1.5 + 159, (108 + 90) * 1.5 + 131, 75, 75))

    def test_material_count_comes_from_the_game_text(self):
        scene = forge()
        self.assertEqual(layout.artifact_material(scene.snapshot()), (229173, 10))  # Bảng của Nhên 24/12.
        for change in (dict(text="22917.3/10"), dict(text="229173"), dict(text=""), dict(text="0/1", need=10), dict(item=0),
                       dict(text="5/0", need=0), None):
            item = scene.material(scene.artifact, 229173, 10)
            item["material"] = {**item["material"], **change} if change else {"error": "không đọc được"}
            with self.subTest(change), self.assertRaisesRegex(layout.StopProbe, "Số nguyên liệu"):
                layout.artifact_material(scene.snapshot())

    def test_every_window_size(self):
        for name, (pos, scale) in WINDOWS.items():
            with self.subTest(name):
                scene = forge(pos, scale, (40, 20))
                snap = scene.snapshot()
                self.assertIsNone(snap.cover(layout.ARTIFACT_CONFIRM))
                for target in (layout.ARTIFACT_CONFIRM, layout.ARTIFACT_ITEM):
                    self.assertEqual(snap.frame(target).center, scene.center(scene.artifact, target.control))

    def test_wrong_layout_or_missing_host_is_refused(self):
        def moved(s): s.move(s.artifact, 5, 0)
        def no_parent(s): s.dialogs.remove(s.forge)
        def button(s): s.artifact["controls"][0]["base"][0] += 5
        def hidden(s): s.artifact["controls"][0]["shown"] = False
        for change in (moved, no_parent, button, hidden):
            with self.subTest(change.__name__):
                scene = forge()
                change(scene)
                with self.assertRaises(StopProbe):
                    scene.snapshot().frame(layout.ARTIFACT_CONFIRM)

    def test_message_box_over_the_button_is_reported(self):
        scene = forge()
        scene.add(None, "Win_MessageBox", (200, 240), size=(200, 100), top=True)
        self.assertIn("Win_MessageBox", scene.snapshot().cover(layout.ARTIFACT_CONFIRM))


class ReaderTests(unittest.TestCase):
    """Đi qua LayoutReader thật với agent giả."""

    def setUp(self):
        folder = Path(self.enterContext(__import__("tempfile").TemporaryDirectory()))
        (folder / "xajh.exe").write_bytes(b"")
        self.enterContext(patch("layout_source.verify"))
        self.enterContext(patch("layout_source.hashlib.sha256")).return_value.hexdigest.return_value = BUILD
        self.scene = forge()
        self.enterContext(patch("layout_source.geometry", side_effect=lambda _h: self.scene.pos))
        self.game = FakeLayoutGame(self.scene, 9, folder / "xajh.exe")
        text = SimpleNamespace(attached=True, pid=9, attach=lambda _h: "",
                               layout_reader=lambda h: layout.LayoutReader(self.game, 9, h, BUILD))
        self.reader = ft.FridaTabReader("T", Mock(), reader_factory=lambda: text)
        self.reader.ensure(1)

    def ask(self):
        return self.reader.artifact_points(1, lambda _s: None)

    def test_open_closed_and_covered(self):
        click, item = self.ask()
        self.assertEqual(click.center, self.scene.center(self.scene.artifact, "Btn_Confirm"))
        self.assertEqual(item.center, self.scene.center(self.scene.artifact, "Img_Equip"))
        self.scene.add(None, "Win_MessageBox", (200, 240), size=(200, 100), top=True)
        with self.assertRaisesRegex(StopProbe, "che"):
            self.ask()
        self.scene.dialogs[:] = [self.scene.forge]
        self.assertIsNone(self.ask())

    def test_one_snapshot_tells_the_board_and_the_shown_item(self):
        lines = [f"Lực Đạo + {n}" for n in range(11, 16)]
        item = ft.TooltipItem(tuple(lines), "[Hoa Sơn]Hữu Phong+3")
        parse = lambda records: ft.parse_latest(records, opt_count=5, need_skill=True)  # noqa: E731
        self.assertIsNone(self.reader.game())
        self.scene.panel("^1EFF00" + "\r".join(lines) + "\r^BBBBBB" + item.skill, (400, 100, 200, 300))
        snap = self.reader.snapshot(1)
        self.assertEqual(self.reader.game(), (9, BUILD))
        self.assertIsNone(self.reader.shows(snap, item, parse))   # Chưa đối chiếu bảng của game lần nào.
        self.reader._panel_proven = True
        self.assertTrue(self.reader.shows(snap, item, parse))
        self.assertFalse(self.reader.shows(snap, ft.TooltipItem(item.opts, "[Hoa Sơn]Hữu Phong+1"), parse))
        self.scene.panels.clear()
        self.assertFalse(self.reader.shows(self.reader.snapshot(1), item, parse))

    def test_unreadable_snapshot_leaves_the_hand_picked_points(self):
        self.game.steps = {1: {"error": "idle"}}
        self.assertIsNone(self.ask())


CLIENT = (159, 131, 1600, 900)


class AppTests(unittest.TestCase):
    def setUp(self):
        snap = forge().snapshot()
        self.frames = snap.frame(layout.ARTIFACT_CONFIRM), snap.frame(layout.ARTIFACT_ITEM)
        self.enterContext(patch("app.is_tngh_game_window", return_value=True))
        self.enterContext(patch("app.get_client_screen_rect", return_value=CLIENT))
        self.app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
        self.app.root, self.app._log = Mock(), Mock()
        self.app._frida_weapon = self.reader = Mock()
        self.reader.artifact_points.return_value = self.frames

    def cfg(self, point=None, size=CLIENT):
        return AppConfig(click_point=point, click_reference_client=size if point else None,
                         weapon_hover_point=(5, 5) if point else None, weapon_hover_client_size=size[2:] if point else None)

    def test_works_without_hand_picked_points_and_after_a_resize(self):
        inside = self.frames[0].center
        for cfg in (self.cfg(), self.cfg(inside), self.cfg((10, 10), (0, 0, 800, 600))):
            target = self.app._weapon_scan_target(cfg, 1)
            self.assertEqual((self.app._weapon_game_click, target[3]), (self.frames[0].center, self.frames[1].center))

    def test_another_button_picked_by_hand_stops(self):
        with self.assertRaisesRegex(ValueError, "không phải nút Đúc lại"):
            self.app._weapon_scan_target(self.cfg((900, 700)), 1)

    def test_closed_window_uses_the_hand_picked_points(self):
        self.reader.artifact_points.return_value = None
        cfg = self.cfg((900, 700))
        self.assertEqual(self.app._weapon_scan_target(cfg, 1)[3], (164, 136))
        self.assertIsNone(self.app._weapon_game_click)
        with self.assertRaisesRegex(ValueError, "chọn điểm rê"):
            self.app._weapon_scan_target(self.cfg(), 1)
        with self.assertRaisesRegex(ValueError, "nút Tẩy Luyện"):
            self.app._weapon_click_point(self.cfg(), CLIENT, (1, 1))

    def test_unsure_button_stops(self):
        self.reader.artifact_points.side_effect = StopProbe("nút đang bị hộp X che")
        with self.assertRaisesRegex(ValueError, "che"):
            self.app._weapon_scan_target(self.cfg((900, 700)), 1)

    def run_loop(self, before_click):
        """Một vòng F9 với đọc giả; trả các điểm đã bấm."""
        app, cfg, stop = self.app, self.cfg(), threading.Event()
        cfg.max_clicks, cfg.weapon_capture_mode, cfg.weapon_hover_mode, cfg.click_mode = 1, "wgc", "background", "background"
        target = app._weapon_scan_target(cfg, 1)
        clicks, reading = [], SimpleNamespace(issue="", raw=None)
        app._click_count, app._running, app._stop_event = 0, True, stop
        app._post_weapon_run = lambda _s, callback, *a: self.stops.append(a[0]) if callback == app.stop_auto else None
        app.stop_auto = Mock()
        app._scan_weapon = Mock(side_effect=lambda *a, **k: (before_click(), reading)[1])
        app._evaluate_weapon = Mock(return_value=SimpleNamespace(issue="", is_match=False))
        app._check_weapon_view = app._confirm_weapon_wgc = Mock()
        self.stops = []
        with patch("app.weapon_background_click", side_effect=lambda _h, *p: clicks.append(p) or "ok"), \
                patch("app.cursor_state", return_value=(None, False)):
            app._auto_loop(cfg, target, stop, wgc=Mock())
        return clicks

    def test_click_goes_to_the_game_button(self):
        self.assertEqual(self.run_loop(lambda: None), [self.frames[0].center])

    def test_closed_or_moved_window_is_never_clicked(self):
        other = tuple(f._replace(left=f.left + 40) for f in self.frames)
        for now in (None, other):
            with self.subTest(now):
                self.reader.artifact_points.return_value = self.frames
                clicks = self.run_loop(lambda: setattr(self.reader.artifact_points, "return_value", now))
                self.assertEqual(clicks, [])
                self.assertIn("Không bấm", self.stops[-1])


if __name__ == "__main__":
    unittest.main()
