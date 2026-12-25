"""Đo máy này: game, WGC và rê ảo giả trên các cỡ màn khác nhau. Không gắn vào tiến trình nào, không gửi phím hay chuột."""
import json
import tempfile
import threading
import unittest
import zipfile
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import do_may
import kiem_tra_doc
import layout_source as layout
import win_input
from app import AutoTayLuyenApp
from bag_cursorless import CursorlessInput
from config import AppConfig
from dpi_scale import GameDpi
from layout_fakes import BUILD, Scene
from quantity_source import Geometry
from test_artifact_buttons import forge
from virtual_hover import VirtualHoverHook

PICTURE = Image.open(Path(__file__).parent / "data" / "tui_66b_20261224.png").convert("RGB")


def cells():
    """(ô, ảnh ô kèm viền 1/12 mỗi bên) của 75 ô trong ảnh thật; ảnh bắt đầu tại (1000, 366) của khung 1601x900."""
    snap = Scene(Geometry((1601, 900), 144, 96, (0, 0), 0), 0.78125).snapshot()
    targets = [t for key in ("tui_b", "tui_dv1", "tui_dv2") for t in do_may.BOXES[key][2] if t.control.startswith("Item_")]
    for target in targets:
        x, y, w, h = snap.frame(target)
        x, y = x - 1000 + (0 if target.kind == "bag" else 1.5), y - 366
        yield target, PICTURE.crop([round(v) for v in (x - w / 12, y - h / 12, x + w * 13 / 12, y + h * 13 / 12)])


def screens():
    """(khung client, tỷ lệ) của 4 màn được yêu cầu, mỗi màn ở DPI 100, 125, 150, 175, 200%."""
    for width, height in ((1366, 768), (1920, 1080), (2560, 1080), (2560, 1440)):
        for dpi in (96, 120, 144, 168, 192):
            size = width, height - round(63 * dpi / 96)  # Phóng to: trừ thanh tác vụ và thanh tiêu đề.
            fit = min(size[0] * 96 / dpi / 1024, size[1] * 96 / dpi / 768)
            yield f"{width}x{height} {dpi * 100 // 96}%", Geometry(size, dpi, 96, (0, 23), 0), min(fit, 1.0)


CELLS = list(cells())


class Machine:
    """Máy và game giả. shift: ảnh chụp lệch bao nhiêu px. events: {số lần chụp giao diện: hàm(self)}."""

    def __init__(self, pos=None, scale=0.78125, shift=(0, 0), digest=BUILD, scene=None):
        self.pos = pos or Geometry((1600, 900), 144, 96, (159, 131), 0)
        self.scene = scene or Scene(self.pos, scale)
        self.shift, self.build, self.shots, self.events, self.hovers, self.asked = shift, digest, 0, {}, [], []
        self.opened = self.closed = 0
        self.slow = 0

    # -- Tools --
    def geometry(self, _hwnd):
        return self.pos

    def monitor(self, _hwnd):
        return GameDpi((0, 0, self.pos.size[0], self.pos.size[1] + 63), self.pos.monitor_dpi, 96, 96, self.pos.awareness)

    def identity(self, _hwnd, unit=None):
        k = self.pos.monitor_dpi / 96
        return {"windows": 22631, "man_hinh": [self.pos.size[0], self.pos.size[1] + 63], "dpi": self.pos.monitor_dpi,
                "dpi_cua_so": 96, "nhan_dpi": 0, "khung_game": list(self.pos.size),
                "ty_le": unit and round(unit / k, 3), "ban_game": self.build}

    digest = lambda self, _pid: self.build  # noqa: E731
    space = staticmethod(lambda _pid: (300.0, 900.0))
    space_warning = staticmethod(lambda _pid: "")
    windows = staticmethod(lambda: 22631)
    monitors = staticmethod(lambda: [(0, 0, 1920, 1080)])
    guard = staticmethod(lambda _hwnd: Mock(wait_clear=Mock(return_value="")))

    def game(self, *_args):
        self.opened += 1
        machine = self

        class Session:
            def __enter__(self):
                return machine, machine

            def __exit__(self, *_exc):
                machine.closed += 1
        return Session()

    # -- LayoutReader --
    def snapshot(self, full=False):
        self.shots += 1
        if event := self.events.pop(self.shots, None):
            event(self)
        if self.pos != self.scene.pos:
            raise layout.StopProbe("Thông số cửa sổ thay đổi (size). Dừng nhập.")
        return self.scene.snapshot()

    def frames(self, targets, wait, **options):
        reader = SimpleNamespace(snapshot=lambda _full=False: self.snapshot(), INTERVAL_S=0.001)
        reader._steady = lambda *a, **k: layout.LayoutReader._steady(reader, *a, **k)
        return layout.LayoutReader.frames(reader, targets, wait, **options)

    def named_frames(self, names, wait, **options):
        reader = SimpleNamespace(snapshot=lambda _full=False: self.snapshot(), INTERVAL_S=0.001, hwnd=1)
        reader._steady = lambda *a, **k: layout.LayoutReader._steady(reader, *a, **k)
        with patch.object(layout, "geometry", return_value=self.pos):
            return layout.LayoutReader.named_frames(reader, names, wait, **options)

    # -- VirtualHoverHook --
    def attach(self, _hwnd):
        self.asked.append("attach")

    def release(self):
        self.asked.append("release")

    def hover(self, _hwnd, point):
        self.hovers.append(point)
        self.scene.panels.clear()
        snap = self.scene.snapshot()
        for d in snap.dialogs:
            for c in d["controls"]:
                if d["kind"] in ("bag", "keep", "artifact") and c["name"].startswith(("Item_", "Img_Equip")) \
                        and snap.control_frame(d, c).contains(point):
                    self.scene.panel("Lực Đạo + 1", (5, 5, 200, 150), c["name"], d["name"])
                    return

    # -- WGC --
    def capture(self, _hwnd):
        client = (*self.pos.origin, *self.pos.size)
        return nullcontext(Mock(geometry=SimpleNamespace(client=client, dwm=client, window=client), _content=self.pos.size,
                                _surface=self.pos.size, _pool_size=self.pos.size, grab=lambda bounds, stop: self.draw()))

    def draw(self):
        """Từng ô cắt từ ảnh túi thật, thu phóng rồi dán vào khung ô như game vẽ, cả ảnh dời theo `shift`."""
        screen, snap = Image.new("RGB", self.pos.size, (9, 24, 34)), self.scene.snapshot()
        for target, picture in CELLS:
            if not snap.shown(target.kind, target.bag):
                continue
            x, y, w, h = snap.frame(target)
            left, top = x - self.pos.origin[0] + self.shift[0], y - self.pos.origin[1] + self.shift[1]
            box = [round(v) for v in (left - w / 12, top - h / 12, left + w * 13 / 12, top + h * 13 / 12)]
            screen.paste(picture.resize((box[2] - box[0], box[3] - box[1]), Image.Resampling.LANCZOS), box[:2])
        return screen


class MeasureTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(do_may, "HOVER_S", 0.1))
        # Module đo không được gọi hàm bấm, gõ, dời chuột nào của tool: gọi là hỏng test.
        for owner, names in ((win_input, kiem_tra_doc.INPUT_NAMES), (CursorlessInput, kiem_tra_doc.CURSORLESS_NAMES),
                             (VirtualHoverHook, ("set_key",))):
            for name in names:
                self.enterContext(patch.object(owner, name, side_effect=AssertionError(f"đã gọi {name}")))

    def measure(self, machine, stop=None, **options):
        run = do_may.Measure(1, 2, self.folder / "do", stop or threading.Event(), tools=machine, **options)
        run.wait_real, sleep = run.wait, run.stop.wait
        with patch.object(run.stop, "wait", lambda s=None: sleep(0)):
            return run.run()

    @staticmethod
    def verdicts(result):
        by_title = {title: key for key, title in do_may.TITLES.items()}
        return {by_title[r["muc"]]: r["ket_qua"] for r in result["muc"]}

    def test_every_screen_and_dpi(self):
        count = 0
        for name, pos, scale in screens():
            with self.subTest(name):
                machine = Machine(pos, scale)
                result = self.measure(machine)
                found = self.verdicts(result)
                self.assertEqual(set(found), set(do_may.TITLES))
                self.assertEqual({k for k, v in found.items() if v == do_may.FAIL}, set(), result["muc"])
                self.assertEqual({k for k, v in found.items() if v == do_may.CLOSED},
                                 {"hop_mua", "duc_lai", "bang_khac", "diem_tay"})
                self.assertLessEqual(max(map(abs, result["do_lech"])), 1)
                self.assertEqual(result["do_lech_bu"], [0, 0])
                self.assertEqual(result["ma"], do_may.code_of(result["nhan_dang"]))
                self.assertEqual((machine.opened, machine.closed), (1, 1))
                self.assertIn("release", machine.asked)
                count += 1
        self.assertEqual(count, 20)

    def test_shifted_picture_is_measured_and_only_then_corrected(self):
        for name, pos, scale in screens():
            if pos.monitor_dpi not in (96, 144):
                continue
            with self.subTest(name):
                base = self.measure(Machine(pos, scale))["do_lech"]
                for shift in ((3, 0), (0, -3), (-3, 3)):
                    result = self.measure(Machine(pos, scale, shift))
                    if result["do_lech"] is None:
                        self.assertEqual(result["do_lech_bu"], [0, 0])
                        continue
                    self.assertLessEqual(max(abs(a - b - s) for a, b, s in zip(result["do_lech"], base, shift)), 0.5)

    def test_unclear_picture_never_gives_a_number(self):
        machine = Machine()
        noise = Image.effect_noise(machine.pos.size, 90).convert("RGB")
        machine.draw = lambda: noise
        result = self.measure(machine)
        self.assertEqual((self.verdicts(result)["do_lech"], result["do_lech"], result["do_lech_bu"]),
                         (do_may.FAIL, None, [0, 0]))

    def test_window_resized_while_measuring_starts_again(self):
        big = Geometry((1920, 1017), 96, 96, (0, 23), 0)

        def resize(machine):
            machine.pos, machine.scene = big, Scene(big, 1.0)
        calm = Machine()
        self.measure(calm)
        for shot in (1, 3, calm.shots // 2, calm.shots):
            with self.subTest(shot=shot):
                machine = Machine()
                machine.events = {shot: resize}
                result = self.measure(machine)
                self.assertEqual(result["nhan_dang"]["khung_game"], [1920, 1017])
                self.assertEqual(self.verdicts(result)["tui_b"], do_may.PASS)
                self.assertEqual((machine.opened, machine.closed), (2, 2))

    def test_window_that_never_rests_or_is_gone_gives_nothing_to_save(self):
        def shake(machine):
            x, y = machine.pos.origin
            machine.pos = machine.pos._replace(origin=(x + 9, y))
            machine.scene.pos = machine.pos
            machine.events = {machine.shots + 3: shake}
        machine = Machine()
        machine.events = {3: shake}
        result = self.measure(machine)
        self.assertIsNone(result["nhan_dang"])
        self.assertEqual(self.verdicts(result)["khung_game"], do_may.FAIL)
        self.assertEqual(machine.opened, machine.closed)
        gone = Machine()
        gone.geometry = Mock(side_effect=layout.StopProbe("mất cửa sổ"))
        self.assertIsNone(self.measure(gone, limit=0.2)["nhan_dang"])

    def test_stop_and_time_limit(self):
        stop = threading.Event()
        stop.set()
        for options in ({"stop": stop}, {"limit": -1}):
            result = self.measure(Machine(), **options)
            self.assertIsNone(result["nhan_dang"])
            self.assertTrue(result["do_dang"])
            self.assertIn("CHƯA XONG", (self.folder / "do" / "ketqua.txt").read_text(encoding="utf-8"))

    def test_unknown_build_is_reported_with_its_sha_and_never_attached(self):
        machine = Machine(digest="ab" * 32)
        result = self.measure(machine)
        found = self.verdicts(result)
        self.assertEqual((found["ban_game"], found["ket_noi"], found["chup_anh"], machine.opened),
                         (do_may.FAIL, do_may.FAIL, do_may.PASS, 0))
        self.assertIn("ab" * 32, json.dumps(result))

    def test_covered_or_cut_boxes_fail_with_a_way_out(self):
        machine = Machine()
        machine.scene.move(machine.scene.bag, 0, 300)
        rows = {r["muc"]: r for r in self.measure(machine)["muc"]}
        bag = rows[do_may.TITLES["tui_b"]]
        self.assertEqual(bag["ket_qua"], do_may.FAIL)
        self.assertIn("Kéo bảng vào hẳn", bag["cach_xu_ly"])
        machine = Machine()
        machine.scene.dialogs.remove(machine.scene.shop)
        machine.scene.dialogs.insert(0, machine.scene.shop)
        machine.scene.shop["pos"] = machine.scene.bag["pos"][:]
        rows = {r["muc"]: r for r in self.measure(machine)["muc"]}
        self.assertIn("Kéo hộp đang che", rows[do_may.TITLES["tui_b"]]["cach_xu_ly"])

    def test_nothing_open(self):
        machine = Machine()
        machine.scene.dialogs = [machine.scene.hud]
        found = self.verdicts(self.measure(machine))
        self.assertEqual({k for k, v in found.items() if v == do_may.FAIL}, set())
        self.assertEqual(found["ty_le"], do_may.CLOSED)
        self.assertEqual(machine.hovers, [])

    def test_report_has_no_text_from_the_game_and_only_cropped_pictures(self):
        machine = Machine()
        machine.scene.add(None, "Win_Chat", (0, 400), size=(200, 100))["text"] = "BÍ MẬT CHAT"
        self.measure(machine)
        folder = self.folder / "do"
        for path in folder.glob("ketqua.*"):
            text = path.read_text(encoding="utf-8")
            for secret in ("BÍ MẬT", "Lực Đạo", "Tên món"):
                self.assertNotIn(secret, text)
        shots = {}
        for path in folder.glob("*.png"):
            with Image.open(path) as image:
                shots[path.stem] = image.size
        self.assertIn("Win_Inventory", shots)
        self.assertTrue(all(w * h < 1600 * 900 / 4 for w, h in shots.values()), shots)

    # -- Vũ Khí --
    def other_table(self, pos=None, scale=0.78125):
        """Bảng nâng cấp mà tool chưa đối chiếu bố cục, cỡ theo EquipServ_ArtifactCompose.xml."""
        pos = pos or Geometry((1600, 900), 144, 96, (159, 131), 0)
        scene = forge(pos, scale)
        table = scene.artifact
        table.update(kind=None, name="Win_EquipServ_ArtifactCompose")
        for c, (name, rect) in zip(table["controls"], (("Btn_Ok", (91, 238, 97, 32)), ("Img_Equip1", (116, 60, 64, 64)),
                                                       ("Img_Item", (218, 40, 36, 36)))):
            c.update(name=name, rect=[int(v * scale) for v in rect], base=list(rect))
        return Machine(pos, scale, scene=scene), table

    def points(self, machine, table, *names):
        origin = machine.pos.origin
        return [tuple(a - b for a, b in zip(machine.scene.center(table, n), origin)) for n in names]

    def test_unknown_table_is_recorded_and_hand_picked_points_are_checked(self):
        machine, table = self.other_table()
        button, item = self.points(machine, table, "Btn_Ok", "Img_Equip1")
        result = self.measure(machine, manual={"nut": button, "o": item})
        found = self.verdicts(result)
        self.assertEqual((found["bang_khac"], found["diem_tay"]), (do_may.PASS, do_may.PASS))
        self.assertEqual(result["vu_khi"], ["Win_EquipServ_ArtifactCompose", "Btn_Ok", "Img_Equip1"])
        box = next(h for h in result["hop"] if h["ten"] == "Win_EquipServ_ArtifactCompose")
        self.assertEqual(set(box["o"]), {"Btn_Ok", "Img_Equip1", "Img_Item"})
        for manual in ({"nut": item, "o": button}, {"nut": (1500, 5), "o": item}, {}, {"nut": button}):
            with self.subTest(manual):
                result = self.measure(self.other_table()[0], manual=manual)
                self.assertEqual((self.verdicts(result)["diem_tay"], result["vu_khi"]), (do_may.FAIL, None))

    def test_reforge_table_needs_no_hand_picking(self):
        result = self.measure(Machine(scene=forge()))
        found = self.verdicts(result)
        self.assertEqual((found["duc_lai"], found["diem_tay"], result["vu_khi"]), (do_may.PASS, do_may.PASS, None))
        result = self.measure(Machine(scene=forge()), manual={"loi": ["Túi B: Vùng Tooltip chọn ở cỡ 9x9, giờ là 1x1."]})
        self.assertEqual(self.verdicts(result)["diem_tay"], do_may.FAIL)


class FileTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.folder / "thong_so_may.json"
        self.enterContext(patch.object(do_may, "PROFILE_PATH", self.path))
        self.who = Machine().identity(1, 1.171875)
        self.enterContext(patch.object(do_may, "identity", side_effect=lambda hwnd, unit=None: {
            **self.who, "ty_le": unit and round(unit / 1.5, 3)}))

    def save(self, **data):
        do_may.save_profile({"nhan_dang": dict(self.who), "ma": "x", "do_lech_bu": [2, -3], "bang_ms": 900, "vu_khi": None, **data})

    def test_used_only_while_the_configuration_matches(self):
        self.assertEqual(do_may.params(1), do_may.Params())
        self.assertIn("chưa đo", do_may.reminder(1))
        self.save()
        self.assertEqual((do_may.params(1), do_may.reminder(1)), (do_may.Params((2, -3), 1.35, None), ""))
        for key, value, word in (("dpi", 96, "DPI"), ("khung_game", [1920, 1080], "cỡ khung"), ("ban_game", "0" * 64, "bản game"),
                                 ("man_hinh", [9, 9], "màn hình"), ("windows", 19045, "Windows")):
            with self.subTest(key), patch.dict(self.who, {key: value}):
                self.assertEqual(do_may.params(1), do_may.Params())
                self.assertIn(word, do_may.reminder(1))
        self.assertEqual(do_may.scale_reminder(1, 1.171875), "")
        self.assertIn("Tỷ lệ giao diện", do_may.scale_reminder(1, 1.8))
        with patch.dict(self.who, khung_game=[1601, 900]):  # Windows làm tròn.
            self.assertEqual(do_may.params(1).offset, (2, -3))

    def test_copied_broken_or_silly_file_is_ignored(self):
        self.save()
        with patch.object(do_may, "machine_id", return_value="máy khác"):
            self.assertEqual(do_may.params(1), do_may.Params())
            self.assertIn("chưa đo", do_may.reminder(1))
        self.save(do_lech_bu=[50, 0], bang_ms="nhanh", vu_khi=["Win_Chat", "Btn_Ok", "Img_Equip"])
        self.assertEqual(do_may.params(1), do_may.Params())
        for text in ("", "{", "[]", '{"phien_ban": 99}'):
            self.path.write_text(text, encoding="utf-8")
            self.assertEqual(do_may.params(1), do_may.Params())

    def test_several_configurations_are_kept(self):
        self.save()
        with patch.dict(self.who, khung_game=[1920, 1080]):
            self.save(do_lech_bu=[0, 0])
        self.assertEqual(do_may.params(1).offset, (2, -3))
        self.save(do_lech_bu=[1, 1])
        self.assertEqual((do_may.params(1).offset, len(do_may.load_profiles())), ((1, 1), 2))

    def test_package_has_results_and_logs_but_no_filters_or_names(self):
        self.save()
        run = self.folder / "logs" / "DoMay" / "20261224_100000"
        run.mkdir(parents=True)
        Image.new("RGB", (9, 9)).save(run / "Win_Inventory.png")
        Image.new("RGB", (9, 9)).save(self.folder / "logs" / "move_fail_1.png")
        for name in ("config.json", "bag_config.json", "tu_linh_config.json", "logs/bag_config.json"):
            (self.folder / name).write_text("BỘ LỌC", encoding="utf-8")
        (self.folder / "logs" / "a.log").write_text(
            "Đã chọn game PID 5 (HWND 6, 'LouLx Game - VN - Kiếm Ảnh Tình Xưa - Nhên', D:\\game\\xajh.exe)\n"
            "Cửa sổ: Nhên đang đứng\nlỗi C:\\Users\\Nguyen Van A\\x.py\n", encoding="utf-8")
        with zipfile.ZipFile(do_may.make_package(root=self.folder)) as z:
            self.assertEqual(sorted(z.namelist()), ["logs/DoMay/20261224_100000/Win_Inventory.png", "logs/a.log",
                                                    "thong_so_may.json"])
            text = z.read("logs/a.log").decode("utf-8")
        for secret in ("Nhên", "Kiếm Ảnh", "Nguyen"):
            self.assertNotIn(secret, text)
        self.assertIn("PID 5", text)
        self.assertIn("D:\\game\\xajh.exe", text)
        self.assertEqual(list(self.folder.glob("*.tmp")), [])


class UseTests(unittest.TestCase):
    """File đo không thay vị trí hỏi từ game và không bỏ bước kiểm nào."""

    def app(self, cfg, named=None, opened=None):
        app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
        app.root, app._log = Mock(), Mock()
        app._frida_weapon = Mock(artifact_points=Mock(return_value=opened), named_points=Mock(side_effect=named))
        self.enterContext(patch("app.get_client_screen_rect", return_value=(0, 0, 1000, 700)))
        self.enterContext(patch("app.is_tngh_game_window", return_value=True))
        return app

    CFG = dict(click_point=(50, 60), click_reference_client=(0, 0, 800, 600), weapon_hover_point=(10, 10),
               weapon_hover_client_size=(800, 600))
    NAMES = ("Win_EquipServ_X", "Btn_Ok", "Img_Equip")

    def test_picked_at_another_size_uses_the_live_position_of_the_measured_button(self):
        frames = layout.Frame(400, 500, 80, 30), layout.Frame(300, 200, 60, 60)
        with patch.object(do_may, "params", return_value=do_may.Params(weapon=self.NAMES)):
            app = self.app(AppConfig(**self.CFG), named=[frames])
            target = app._weapon_scan_target(AppConfig(**self.CFG), 1)
        self.assertEqual((app._weapon_game_click, target[3]), ((440, 515), (330, 230)))
        self.assertEqual(app._frida_weapon.named_points.call_args.args[1], self.NAMES)

    def test_covered_button_closed_table_or_no_file_stops(self):
        for named, params, message in ((layout.StopProbe("đang bị che"), do_may.Params(weapon=self.NAMES), "đang bị che"),
                                       ([None], do_may.Params(weapon=self.NAMES), "chọn lại"),
                                       (AssertionError("không được hỏi"), do_may.Params(), "chọn lại")):
            with self.subTest(message), patch.object(do_may, "params", return_value=params):
                app = self.app(None, named=named)
                with self.assertRaisesRegex(ValueError, message):
                    app._weapon_scan_target(AppConfig(**self.CFG), 1)

    def test_live_table_and_valid_hand_picks_come_before_the_file(self):
        with patch.object(do_may, "params", side_effect=AssertionError("không cần file")):
            frames = layout.Frame(400, 500, 80, 30), layout.Frame(300, 200, 60, 60)
            app = self.app(None, opened=frames)
            self.assertEqual(app._weapon_scan_target(AppConfig(), 1)[3], (330, 230))
            same = {**self.CFG, "click_reference_client": (0, 0, 1000, 700), "weapon_hover_client_size": (1000, 700)}
            app = self.app(None)
            self.assertEqual(app._weapon_scan_target(AppConfig(**same), 1)[3], (10, 10))
            self.assertIsNone(app._weapon_game_click)
            with self.assertRaisesRegex(ValueError, "chọn điểm rê"):  # Chưa từng chọn thì không chọn thay.
                app._weapon_scan_target(AppConfig(), 1)

    def test_running_is_reminded_but_never_blocked_except_while_measuring(self):
        app, log = self.app(None), Mock()
        app.game_target = Mock(resolve_hwnd=Mock(return_value=5))
        app.root.after = lambda _ms, f, *a: f(*a)
        app.btn_measure, app._fit_banner = Mock(), Mock()
        for effect, times in ((["chưa đo"], 1), ([""], 0), (OSError("hỏng"), 0)):
            log.reset_mock()
            with patch.object(do_may, "reminder", side_effect=effect), \
                    patch("app.threading.Thread", side_effect=lambda target, args, daemon: Mock(start=lambda: target(*args))):
                self.assertTrue(app._may_start(log))
            self.assertEqual(log.call_count, times)
        app._measure = SimpleNamespace(running=True)
        self.assertFalse(app._may_start(log))
        self.assertTrue(app._measuring)

    def test_capture_moves_the_crop_by_the_measured_offset(self):
        import wgc_capture
        box = {}
        geometry = wgc_capture.WindowGeometry((1, 2), (100, 100, 800, 600), (100, 100, 800, 600), (100, 100, 800, 600))
        for offset in ((0, 0), (2, -3)):
            window = wgc_capture.WgcWindowCapture(1, geometry, threading.Event(), Mock(), Mock(), Mock(), 0, offset=offset)
            window.verify = lambda: None
            frame = window._pool.try_get_next_frame.return_value
            frame.content_size = SimpleNamespace(width=800, height=600)
            window._read_bitmap = lambda _f, _s, area, *_a: (box.update({offset: area}), Image.new("RGB", (5, 5), "white"))[1]
            with patch.object(wgc_capture, "_usable_frame", return_value=True):
                frame.system_relative_time = SimpleNamespace(days=0, seconds=1, microseconds=0)
                window.grab((150, 160, 40, 30), threading.Event())
        self.assertEqual(box, {(0, 0): (50, 60, 90, 90), (2, -3): (52, 57, 92, 87)})

    def test_slow_machine_only_waits_longer(self):
        from bag_filter_tab import BagFilterTab
        tab = object.__new__(BagFilterTab)
        tab._boards = SimpleNamespace(hwnd=5)
        with patch.object(do_may, "params", return_value=do_may.Params(panel_s=1.4)) as asked:
            self.assertEqual((tab._panel_wait_s(), tab._panel_wait_s()), (1.4, 1.4))
        asked.assert_called_once_with(5)


if __name__ == "__main__":
    unittest.main()
