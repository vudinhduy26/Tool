"""Hồi quy từ log máy khác 23/12 (Win10, 2560x1080, Rê ngầm + chụp màn hình): sau lần bấm tẩy, Frida đọc thiếu tooltip.

Game giả theo vết ghi thật 21/12: game hỏi GetCursorPos mỗi khung hình, chỉ dựng chuỗi khi tooltip MỞ RA.
"""
import json
import tempfile
import threading
import unittest
from itertools import repeat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import bag_filter_tab as bft
import cursor_guard as cg
import frida_tooltip as ft
import scan_only as so
from app import AutoTayLuyenApp
from config import AppConfig, WeaponSkillFilter
from tooltip_text import dump_line, records_for_log, tooltip_log_lines
from wgc_capture import WgcCaptureError, WgcWindowCapture, WindowGeometry, WindowGeometryChanged, _crop_box, _FrameSizeChanged


def weapon(value, skill="[Hoa Sơn]Hữu Phong+1"):
    return (f"^1EFF00^6ab3ffNgoại Công + 1350\r^1EFF00Sinh Lực + {value}\rThể Phách + 206\rKháng Hỏa + 20%\r"
            f"Cương Trực + 664\rGiảm kháng Thổ + 21%\r^1EFF00{skill}")


OLD, NEW, OTHER = weapon(5957), weapon(6001), weapon(7777, "[Hoa Sơn]Bạch Yên+2")
CHAT = "^ffffff[Thế Giới]Nguyễn Văn A: bán kiếm Lực Đạo + 200 giá 500"
ICON, NEUTRAL = "icon", "neutral"


def parse(records):
    return ft.parse_latest(records, opt_count=5, need_skill=True)


AWAY = ((5, 5), False)  # Chuột thật ở ngoài cửa sổ game.
KEY = parse([{"out": OLD}]).key


class Game:
    """Đồng hồ ảo. `closes(n)`: lần rê ra chỗ trống thứ n có làm tooltip tắt không."""

    def __init__(self, desc=NEW, *, delay=1.2, open_now=False, closes=lambda n: True, draw_delay=0.0, noise=125):
        self.t, self.desc, self.delay = 0.0, desc, delay
        self.open, self.built_at, self.built = open_now, None, open_now
        self.shown_at = 0.0 if open_now else None
        self.closes, self.draw_delay, self.noise = closes, draw_delay, noise
        self.neutrals = 0
        self.records, self.pid, self.attached = [], 31600, True
        self.on_time = []

    def clock(self):
        return self.t

    def wait(self, s):
        self.t += max(s, 0.01)
        for at, action in list(self.on_time):
            if self.t >= at:
                self.on_time.remove((at, action))
                action()
        if self.open and not self.built and self.t >= self.built_at:
            self.build()
        return False

    def build(self, desc=None):
        self.built, self.shown_at = True, self.t + self.draw_delay
        self.records += [{"out": CHAT, "ra": "xajh.exe+0x1"}] * self.noise + [{"out": desc or self.desc, "ra": "xajh.exe+0x2"}]

    def hover(self):
        if not self.open:
            self.open, self.built, self.built_at, self.shown_at = True, False, self.t + self.delay, None

    def neutral(self):
        self.neutrals += 1
        if self.closes(self.neutrals):
            self.open, self.built, self.shown_at = False, False, None

    def shows_tooltip(self):
        self.wait(0.05)
        return self.open and self.shown_at is not None and self.t >= self.shown_at, None

    def attach(self, _hwnd):
        return "ok"

    def arm(self, clear=True):
        if clear:
            self.records = []

    def take(self):
        return {"records": list(self.records)}


class ReadCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch("app_logger.LOGS_DIR", Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def reader(self, game):
        reader = ft.FridaTabReader("Vũ Khí", Mock(), reader_factory=lambda: game, pid_of=lambda _hwnd: 31600)
        reader.ensure(1)
        return reader

    def read(self, game, reader=None, **kw):
        kw.setdefault("guard", cg.RealCursorGuard(1, cg.OFF_GAME, cursor=lambda: (5, 5), window_at=lambda _p: 2))
        kw.setdefault("missing", lambda records: ft.describe_missing(records, opt_count=5, need_skill=True))
        return (reader or self.reader(game)).read(1, game.hover, wait=game.wait, clock=game.clock, parse=parse,
                                                  shows_tooltip=game.shows_tooltip, neutral=game.neutral, **kw)


class AfterClickTests(ReadCase):
    def test_open_tooltip_is_closed_before_the_first_hover(self):
        # 19:31:48, 19:32:54, 19:35:18, 19:36:19, 19:43:40: tooltip còn mở sau lần bấm, lần rê đầu chỉ 0-24 chuỗi.
        game = Game(open_now=True)
        read = self.read(game, previous_key=KEY)
        self.assertTrue(read.ok, read.problem)
        self.assertEqual(len(read.attempts), 1)
        self.assertIs(read.attempts[0]["closed_before"], True)
        self.assertIn("Sinh Lực + 6001", read.item.opts)

    def test_second_neutral_point_is_tried(self):
        game = Game(open_now=True, closes=lambda n: n == 2)
        read = self.read(game, previous_key=KEY)
        self.assertTrue(read.ok, read.problem)
        self.assertEqual((len(read.attempts), game.neutrals), (1, 2))

    def test_tooltip_that_never_closes_stops_and_says_so(self):
        game = Game(open_now=True, closes=lambda n: False)
        read = self.read(game, previous_key=KEY)
        self.assertFalse(read.ok)
        self.assertIn("game không dựng lại tooltip", read.problem)
        self.assertIn("CHƯA tắt", ft.describe_read("Vũ Khí", read))

    def test_rebuild_in_place_right_after_click_is_kept(self):
        # Game dựng lại tooltip đang mở trước khi tool kịp rê (trong delay_after_click).
        for marked in (True, False):
            with self.subTest(marked=marked):
                game = Game(open_now=True, closes=lambda n: False)
                game.records = [{"out": OLD}]
                reader = self.reader(game)
                if marked:
                    reader.mark(AWAY)
                game.build(NEW)
                read = self.read(game, reader, previous_key=KEY)
                self.assertEqual(read.ok, marked)

    def test_marked_strings_equal_to_the_old_result_are_never_accepted(self):
        # Chuỗi có sau lần bấm nhưng máy chủ chưa trả kết quả mới: vẫn là dữ liệu cũ.
        game = Game(desc=OLD, open_now=True)
        reader = self.reader(game)
        reader.mark(AWAY)
        game.build(OLD)
        read = self.read(game, reader, previous_key=KEY, deadline_s=1.0)
        self.assertFalse(read.ok)
        self.assertIn("kết quả cũ", read.problem)

    def test_late_server_reply_is_read_on_a_later_hover(self):
        game = Game(desc=OLD, open_now=True)
        reader = self.reader(game)
        reader.mark(AWAY)
        game.on_time.append((3.0, lambda: setattr(game, "desc", NEW)))
        read = self.read(game, reader, previous_key=KEY, deadline_s=8.0)
        self.assertTrue(read.ok, read.problem)
        self.assertIn("Sinh Lực + 6001", read.item.opts)

    def test_mark_is_used_once(self):
        game = Game()
        reader = self.reader(game)
        reader.mark(AWAY)
        self.assertTrue(self.read(game, reader, previous_key=KEY).ok)
        self.assertIsNone(reader._mark)

    def test_region_with_permanent_green_text_is_learned(self):
        game = Game(closes=lambda n: True)
        real, reader = game.shows_tooltip, self.reader(game)
        always = lambda: (real()[0] or True, None)  # noqa: E731
        with patch.object(game, "shows_tooltip", always):
            self.assertTrue(self.read(game, reader).ok)
            used = game.neutrals
            game.neutral()
            self.assertTrue(self.read(game, reader).ok)
        self.assertEqual((used, game.neutrals), (ft.CLOSE_TRIES, ft.CLOSE_TRIES + 1))


class SlowMachineTests(ReadCase):
    def test_complete_text_before_the_tooltip_is_drawn(self):
        # 19:35:53 lần 2: 78 chuỗi ĐỦ DÒNG nhưng ảnh chụp ngay lúc đó chưa có tooltip.
        read = self.read(Game(draw_delay=0.4, noise=77))
        self.assertTrue(read.ok, read.problem)
        self.assertEqual(len(read.attempts), 1)

    def test_text_whose_tooltip_never_shows_is_refused(self):
        read = self.read(Game(draw_delay=1e9))
        self.assertIn("không hiện trong vùng quét", read.problem)

    def test_retry_waits_longer_than_the_slowest_logged_build(self):
        delays = iter([99, 2.6])
        game = Game()
        hover = game.hover

        def slow():
            if not game.open:
                game.delay = next(delays)
            hover()

        game.hover = slow
        self.assertTrue(self.read(game).ok)


class CursorTests(ReadCase):
    def guard(self, game, rule, path):
        """path(t) -> (điểm, có trong game)."""
        return cg.RealCursorGuard(1, rule, cursor=lambda: path(game.t)[0],
                                  window_at=lambda _point: 1 if path(game.t)[1] else 2)

    def test_background_hover_waits_for_the_real_cursor_to_leave(self):
        game = Game()
        read = self.read(game, guard=self.guard(game, cg.OFF_GAME, lambda t: ((5, 5), t < 2)))
        self.assertTrue(read.ok, read.problem)
        self.assertGreaterEqual(game.t, 2)

    def test_background_hover_stops_if_the_cursor_stays(self):
        game = Game()
        read = self.read(game, guard=self.guard(game, cg.OFF_GAME, lambda t: ((398, 338), True)))
        self.assertFalse(read.ok)
        self.assertEqual(read.attempts, [])
        self.assertIn("Rê ảo", read.problem)
        self.assertIn("TRONG cửa sổ game", read.problem)

    def test_other_item_read_while_the_cursor_wanders_is_not_accepted(self):
        # Chuột thật lướt qua món khác lúc đang đọc: mô tả đủ dòng, khác kết quả cũ, nhưng KHÔNG phải món cần đọc.
        game = Game()
        game.on_time.append((1.0, lambda: game.build(OTHER)))
        read = self.read(game, previous_key=KEY,
                         guard=self.guard(game, cg.OFF_GAME, lambda t: ((5, 5), 0.9 < t < 1.5)))
        self.assertTrue(read.attempts[0]["disturbed"])
        self.assertIn("CHUỘT THẬT CHEN VÀO", ft.describe_read("Vũ Khí", read))
        self.assertTrue(read.ok, read.problem)
        self.assertIn("Sinh Lực + 6001", read.item.opts)

    def test_disturbed_strings_never_survive_into_the_next_hover(self):
        # Tooltip không tắt được nên trước đây chuỗi được giữ: chuỗi của món khác sẽ bị nhận ở lần rê sau.
        for marked in (True, False):
            with self.subTest(marked=marked):
                game = Game(open_now=True, closes=lambda n: False)
                game.on_time.append((3.0, lambda g=game: g.build(OTHER)))
                reader = self.reader(game)
                if marked:
                    reader.mark(AWAY)
                read = self.read(game, reader, previous_key=KEY,
                                 guard=self.guard(game, cg.OFF_GAME, lambda t: ((5, 5), 2.9 < t < 3.2)))
                self.assertTrue(read.attempts[0]["disturbed"])
                self.assertFalse(read.ok)

    def test_strings_built_while_waiting_for_the_cursor_are_dropped(self):
        # Chuột thật vào game giữa hai lần rê: chuỗi của món khác dựng lúc tool đang chờ không được giữ.
        game = Game(desc=OLD, closes=lambda n: False)
        inside = lambda t: 1.6 < t < 6  # noqa: E731
        game.on_time.append((5.0, lambda: game.build(OTHER)))
        read = self.read(game, previous_key=KEY, guard=self.guard(game, cg.OFF_GAME, lambda t: ((5, 5), inside(t))))
        self.assertGreater(game.t, 5)
        self.assertFalse(read.ok)

    def test_mark_is_dropped_if_the_real_cursor_touched_the_game(self):
        for before, now in ((((9, 9), True), (5, 5)), (((5, 5), False), (9, 9))):
            game = Game(open_now=True, closes=lambda n: False)
            reader = self.reader(game)
            reader.mark(before)
            game.build(OTHER)
            guard = cg.RealCursorGuard(1, cg.STILL, cursor=lambda p=now: p, window_at=lambda p: 1 if p == (9, 9) else 2)
            self.assertFalse(self.read(game, reader, previous_key=KEY, guard=guard).ok)

    def test_virtual_hover_allows_a_resting_cursor_but_not_a_moving_one(self):
        game = Game()
        self.assertTrue(self.read(game, guard=self.guard(game, cg.STILL, lambda t: ((9, 9), True))).ok)
        game = Game()
        moving = self.guard(game, cg.STILL, lambda t: ((int(t * 1000), 9), True))
        self.assertIn("di chuyển liên tục", self.read(game, guard=moving).problem)

    def test_real_mouse_mode_notices_the_user_taking_the_mouse(self):
        guard = cg.RealCursorGuard(1, cg.OWNED, target=(100, 100), cursor=lambda: (103, 100), window_at=lambda _p: 1)
        self.assertEqual(guard.wait_clear(lambda s: False), "")
        self.assertFalse(guard.disturbed())
        guard._cursor = lambda: (300, 100)
        self.assertTrue(guard.disturbed())

    def test_stop_while_waiting(self):
        guard = cg.RealCursorGuard(1, cg.OFF_GAME, cursor=lambda: (1, 1), window_at=lambda _p: 1)
        self.assertIsNone(guard.wait_clear(lambda s: True))


class DiagnosticTests(ReadCase):
    def test_says_what_is_missing_without_chat(self):
        partial = NEW.rsplit("\r", 1)[0]
        text = ft.describe_missing([{"out": CHAT}, {"out": partial}, {"out": CHAT}], opt_count=5, need_skill=True)
        self.assertIn("thiếu dòng kỹ năng", text)
        self.assertIn("Sinh Lực + 6001", text)
        self.assertNotIn("Nguyễn", text)
        four = "\r".join(line for line in NEW.split("\r") if "Cương" not in line)
        self.assertIn("OPT xanh mới có 4/5", ft.describe_missing([{"out": four}], opt_count=5, need_skill=True))
        self.assertIn("không có chuỗi mô tả món nào trong 125 chuỗi",
                      ft.describe_missing([{"out": CHAT}] * 125, opt_count=5, need_skill=True))

    def test_chat_and_unknown_lines_are_masked(self):
        for chat in (CHAT, "Lực Đạo + 200", "[Hoa Sơn]Lệnh Hồ: bán kiếm +5", "^ffffffMua giúp với"):
            self.assertIsNone(tooltip_log_lines(chat), chat)
        self.assertEqual(tooltip_log_lines("^1EFF00Lực Đạo + 200\rChủ nhân: Tên Riêng 12"),
                         ["Lực Đạo + 200", "xxx xxxx: xxx xxxxx 00"])

    def test_dump_files_have_no_chat(self):
        game = Game(desc=NEW.rsplit("\r", 1)[0])
        self.assertFalse(self.read(game).ok)
        raw = next(Path(self.tmp.name).glob("frida_text_*.jsonl")).read_text(encoding="utf-8")
        self.assertNotIn("Nguyễn", raw)
        row = json.loads(raw)["records"]
        self.assertEqual(row["other_sources"], {"xajh.exe+0x1": 125})
        self.assertIn("Sinh Lực + 6001", row["tooltip"][-1]["lines"])
        self.assertNotIn("Nguyễn", dump_line("Ô 1", {"records": [{"out": CHAT}, {"out": NEW}]}, None, None))
        self.assertEqual(records_for_log([{"out": CHAT}])["tooltip"], [])

    def test_chat_noise_does_not_break_a_complete_description(self):
        self.assertEqual(parse([{"out": NEW}] + [{"out": CHAT}] * 300).key, parse([{"out": NEW}]).key)


def green(bands):
    image = Image.new("RGB", (200, 120))
    for row in range(bands):
        ImageDraw.Draw(image).rectangle((10, 10 + row * 18, 150, 20 + row * 18), fill=(0, 255, 0))
    return image


class WeaponWiringTests(unittest.TestCase):
    def app(self, cfg):
        app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
        app.root = Mock()
        app.root.after.side_effect = lambda _delay, callback, *args: callback(*args)
        app._log, app.config = Mock(), cfg
        app.var_weapon_hover_mode, app.var_weapon_capture_mode = Mock(), Mock()
        return app

    def test_every_hover_mode_gets_its_cursor_rule_and_neutral_points_change(self):
        target = (1, (0, 0, 800, 600), (0, 0, 200, 120), (300, 300))
        for mode, rule in (("background", cg.OFF_GAME), ("virtual", cg.STILL), ("foreground", cg.OWNED), ("quick_restore", None)):
            with self.subTest(mode):
                app = self.app(AppConfig(weapon_hover_mode=mode))
                app._check_weapon_view, app.ocr, app._virtual_hover = Mock(), Mock(), Mock()
                points, seen = [], {}

                def read(*_args, neutral, guard, **_kw):
                    seen["guard"] = guard
                    neutral()
                    neutral()

                app._read_weapon_frida = Mock(side_effect=read)
                record = lambda *args, **kw: points.append(args) or (1, (0, 0))  # noqa: E731
                app._virtual_hover.hover.side_effect = record
                cursor = Mock()
                cursor.return_value.__enter__ = Mock(return_value=(record, Mock()))
                cursor.return_value.__exit__ = Mock(return_value=False)
                with patch("app.tooltip_scale", return_value=1.0), patch("app.move_to", record), \
                        patch("app.send_weapon_hover", record), patch("app.temporary_cursor_position", cursor):
                    app._scan_weapon(app.config, target, threading.Event())
                self.assertEqual(getattr(seen["guard"], "rule", None), rule)
                self.assertEqual(len(set(map(str, points))), 2)  # Hai chỗ trống khác nhau, không nằm trong vùng quét.

    def test_two_green_lines_are_not_a_tooltip(self):
        app = self.app(AppConfig())
        app._frida_weapon = Mock()
        seen = []
        app._frida_weapon.read.side_effect = lambda *a, shows_tooltip, **k: seen.append(shows_tooltip()[0])
        for bands in (2, 6):
            app._read_weapon_frida(app.config, 1, (0, 0, 200, 120), Mock(), lambda _r, n=bands: green(n),
                                   threading.Event(), None, 1.0)
        self.assertEqual(seen, [False, True])

    def test_strings_are_marked_before_each_refine_click(self):
        cfg = AppConfig(click_point=(300, 300), max_clicks=1, weapon_use_opts=False,
                        weapon_skill_filter=WeaponSkillFilter(True, "Hoa Sơn", "Hữu Phong", 3))
        app = self.app(cfg)
        order = []
        app._frida_weapon = Mock(mark=lambda _cursor: order.append("mark"))
        app._scan_weapon = Mock(return_value=SimpleNamespace(issue=""))
        app._check_weapon_view = app._post_weapon_run = Mock()
        app._evaluate_weapon = Mock(return_value=SimpleNamespace(issue="", is_match=False))
        app._click_count = 0
        with patch("app.weapon_background_click", side_effect=lambda *a: order.append("click") or "ok"):
            app._auto_loop(cfg, (1, (0, 0, 800, 600), (0, 0, 200, 120), (50, 50)), threading.Event())
        self.assertEqual(order, ["mark", "click"])


    def test_region_that_misses_the_tooltip_no_longer_matters(self):
        # Vùng quét 205x121 chỉ trúng mép; chat hệ thống chữ xanh có dạng giống khối OPT.
        def scene(tooltip):
            image = Image.new("RGB", (800, 600), "#142a48")
            draw = ImageDraw.Draw(image)
            for row in range(6):
                draw.rectangle((40, 450 + row * 20, 200, 460 + row * 20), fill=(0, 220, 0))
            for row in range(5 if tooltip else 0):
                draw.rectangle((420, 200 + row * 22, 520 + tooltip * row, 212 + row * 22), fill=(0, 255, 0))
            return image

        app = self.app(AppConfig())
        app._frida_weapon = Mock()
        state = {"tooltip": 0}
        capture = lambda bounds: scene(state["tooltip"]).crop(  # noqa: E731
            (bounds[0], bounds[1], bounds[0] + bounds[2], bounds[1] + bounds[3]))
        seen = []

        def read(*_args, shows_tooltip, not_closed, **_kw):
            seen.append(shows_tooltip()[0])   # Chỉ có chat: lúc đầu tưởng là tooltip.
            not_closed()
            seen.append(shows_tooltip()[0])   # Đã biết chat là chữ cố định.
            state["tooltip"] = 5
            seen.append(shows_tooltip()[0])
            return ft.FridaItemRead(parse([{"out": NEW}]), image=shows_tooltip()[1])

        app._frida_weapon.read.side_effect = read
        client, region = (0, 0, 800, 600), (600, 20, 60, 60)
        reading = app._read_weapon_frida(app.config, 1, region, Mock(), capture, threading.Event(), None, 1.0,
                                         client=client, whole_client=lambda: True)
        self.assertEqual(seen, [True, False, True])
        self.assertEqual(reading.detected[:2], (417, 197))
        wgc = Mock()
        wgc.grab.side_effect = lambda bounds, _stop: capture(bounds)
        app._confirm_weapon_wgc(app.config, (1, client, region, (400, 190)), reading, wgc, threading.Event())
        for other in (0, 9):  # Tooltip mất hoặc OPT đổi trước khi bấm: dừng.
            state["tooltip"] = other
            with self.assertRaisesRegex(ValueError, "mất hoặc thay đổi"):
                app._confirm_weapon_wgc(app.config, (1, client, region, (400, 190)), reading, wgc, threading.Event())


class NewMachineTests(WeaponWiringTests):
    def test_defaults_without_config_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            cfg = AppConfig.load(path)
            self.assertEqual((cfg.weapon_capture_mode, cfg.weapon_hover_mode), ("wgc", None))
            self.assertEqual(cfg.effective_weapon_hover_mode, "background")  # Rê ảo không bao giờ tự bật.
            path.write_text("{}", encoding="utf-8")
            self.assertEqual(AppConfig.load(path).weapon_capture_mode, "screen")

    def offer(self, cfg, answer):
        app = self.app(cfg)
        cfg.save_weapon_hover_mode = Mock(side_effect=lambda m: setattr(cfg, "weapon_hover_mode", m))
        cfg.save_weapon_capture_mode = Mock(side_effect=lambda m: setattr(cfg, "weapon_capture_mode", m))
        with patch("app.frida_problem", return_value=""), patch("app.wgc_problem", return_value=""), \
                patch("app.messagebox.askyesno", return_value=answer) as ask:
            app._offer_first_hover_mode()
            app._offer_first_hover_mode()
        return ask

    def test_virtual_needs_consent_and_is_asked_once(self):
        cfg = AppConfig()
        ask = self.offer(cfg, True)
        ask.assert_called_once()
        self.assertIn("RỦI RO", ask.call_args.args[1])
        self.assertEqual(ask.call_args.kwargs["default"], "no")
        self.assertEqual((cfg.weapon_hover_mode, cfg.weapon_capture_mode), ("virtual", "wgc"))
        cfg = AppConfig()
        self.offer(cfg, False).assert_called_once()
        self.assertEqual((cfg.weapon_hover_mode, cfg.weapon_capture_mode), ("background", "screen"))

    def test_chosen_mode_is_never_asked_again(self):
        self.offer(AppConfig(weapon_hover_mode="quick_restore"), True).assert_not_called()

    def test_plain_read_test_attaches_the_hook_when_virtual_is_saved(self):
        cfg = AppConfig(weapon_hover_mode="virtual", weapon_capture_mode="wgc")
        app = self.app(cfg)
        app._running = app._weapon_testing = False
        app._weapon_test_stop = threading.Event()
        app.bag_tab = app.tulinh_tab = SimpleNamespace(is_running=False)
        app._weapon_config_snapshot = Mock(return_value=cfg)
        app._weapon_configured_hwnd = Mock(return_value=123)
        app._attach_virtual_hover = Mock(return_value=False)
        app._virtual_hover, app._set_status, app._restore_weapon_ui = Mock(), Mock(), Mock()
        app._start_weapon_worker = Mock(side_effect=lambda cfg, hwnd, stop, worker: worker())
        with patch("app.frida_problem", return_value=""), patch("app.weapon_skill_rule_warning", return_value=""):
            app._test_ocr()
        app._attach_virtual_hover.assert_called_once()
        app._virtual_hover.detach.assert_called_once()


class BagTests(unittest.TestCase):
    def tab(self, images):
        tab = bft.BagFilterTab.__new__(bft.BagFilterTab)
        tab.config = SimpleNamespace(tooltip_mode="left")
        tab._stop_event = threading.Event()
        tab._grab_tooltip = Mock(side_effect=images)
        return tab

    def test_retry_waits_for_the_old_tooltip_to_close(self):
        shown, blank = green(6), Image.new("RGB", (200, 120))
        with patch.object(so, "CLOSE_TIMEOUT_S", 5.0):
            tab = self.tab([shown, shown, blank])
            self.assertIs(tab._wait_bag_tooltip_closed((0, 0, 200, 120), shown), True)
            self.assertEqual(tab._grab_tooltip.call_count, 3)
        with patch.object(so, "CLOSE_TIMEOUT_S", 0.0):
            self.assertIs(self.tab([shown])._wait_bag_tooltip_closed((0, 0, 200, 120), shown), False)

    def test_problem_names_the_missing_part(self):
        text = so.frida_read_problem({"lines": None, "attempts": [1, 2, 3], "missing": "thiếu dòng kỹ năng"})
        self.assertIn("(thiếu dòng kỹ năng)", text)


class WgcResizeTests(unittest.TestCase):
    def grab(self, results, verify=None):
        import time
        frame = Mock()
        frame.content_size = SimpleNamespace(width=100, height=80)
        pool, resize = Mock(), Mock()
        pool.try_get_next_frame.return_value = frame
        capture = WgcWindowCapture(1, Mock(), threading.Event(), pool, None, None, None, resize)
        capture.verify = Mock(side_effect=verify)
        capture._read_bitmap = Mock(side_effect=results)

        def now(_self=None):
            us = time.perf_counter_ns() // 1000
            return SimpleNamespace(days=0, seconds=us // 1_000_000, microseconds=us % 1_000_000)

        type(frame).system_relative_time = property(now)
        with patch("wgc_capture._crop_box", return_value=(0, 0, 10, 10)), patch("wgc_capture.write_log") as self.log:
            self.resize, self.reads = resize, capture._read_bitmap
            return resize, capture.grab((0, 0, 10, 10), threading.Event())

    def bitmap(self, surface, content):
        """Ảnh thật từ một bề mặt: nội dung trắng ở góc trên trái, phần đệm thừa màu đỏ."""
        width, height = surface
        full = Image.new("RGB", surface, "red")
        full.paste("white", (0, 0, *content))
        data = full.convert("RGBA").tobytes("raw", "BGRA")

        class Buffer(bytearray):
            length = 0

        bmp = Mock(pixel_width=width, pixel_height=height)
        bmp.copy_to_buffer.side_effect = lambda buffer: buffer.__setitem__(slice(None), data)
        operation = Mock(status=1)
        operation.get_results.return_value = bmp
        software = Mock()
        software.create_copy_from_surface_async.return_value = operation
        geometry = SimpleNamespace(dwm=(441, 31, *content), window=(441, 31, *surface))
        return WgcWindowCapture(1, geometry, threading.Event(), Mock(), software, Buffer, 0, Mock(), surface)

    def test_surface_larger_than_content_is_cropped_from_the_top_left(self):
        # Windows 10, client 1664x936: 5 lượt đều lỗi dù cửa sổ đứng yên.
        capture = self.bitmap((1680, 975), (1666, 967))
        with patch("wgc_capture.write_log") as log:
            for _ in range(2):
                image = capture._read_bitmap(Mock(), (1666, 967), (1, 30, 1665, 966), threading.Event(), 0)
        self.assertEqual(image.size, (1664, 936))
        self.assertEqual(image.getcolors(), [(1664 * 936, (255, 255, 255))])
        log.assert_called_once()
        for part in ("1680x975", "1666x967", "bộ đệm (1680, 975)", "GetWindowRect"):
            self.assertIn(part, log.call_args.args[1])

    def test_ultrawide_screen_with_a_padded_surface(self):
        # Màn 2560x1080, DPI 96. Windows 10 có viền trong suốt 8 px nên khung DWM nhỏ hơn GetWindowRect.
        for client in ((448, 63, 1664, 936), (600, 60, 1248, 936), (0, 23, 2560, 1017)):
            x, y, w, h = client
            dwm, window = (x, y - 23, w, h + 23), (x - 8, y - 23, w + 16, h + 31)
            geometry = WindowGeometry((1, 2), client, dwm, window)
            target = (x + w - 205, y + h - 121, 205, 121)
            for content in (dwm, window):   # content_size theo khung nào thì tọa độ tính theo khung đó.
                with self.subTest(client=client, content=content):
                    size = content[2:]
                    surface = (size[0] + 16, size[1] + 8)
                    box = _crop_box(geometry, size, target)
                    self.assertEqual(box[:2], (target[0] - content[0], target[1] - content[1]))
                    capture = self.bitmap(surface, size)
                    mark = Image.new("RGB", (205, 121), "blue")
                    full = Image.new("RGB", surface, "red")
                    full.paste(mark, box[:2])
                    data = full.convert("RGBA").tobytes("raw", "BGRA")
                    bitmap = capture._software_bitmap.create_copy_from_surface_async.return_value.get_results.return_value
                    bitmap.copy_to_buffer.side_effect = lambda buffer, d=data: buffer.__setitem__(slice(None), d)
                    with patch("wgc_capture.write_log"):
                        image = capture._read_bitmap(Mock(), size, box, threading.Event(), 0)
                    self.assertEqual(image.getcolors(), [(205 * 121, (0, 0, 255))])
            with self.assertRaisesRegex(WgcCaptureError, "DWM .*GetWindowRect .*client"):
                _crop_box(geometry, (w - 100, h), target)  # Lạ hẳn thì dừng, không kéo giãn cho vừa.

    def test_smaller_surface_is_never_used(self):
        capture = self.bitmap((1000, 900), (1000, 900))
        with self.assertRaisesRegex(_FrameSizeChanged, "ảnh 1000x900, nội dung 1666x967"):
            capture._read_bitmap(Mock(), (1666, 967), (0, 0, 10, 10), threading.Event(), 0)

    def test_small_buffer_is_recreated_a_limited_number_of_times(self):
        image = Image.new("RGB", (10, 10), "white")
        resize, got = self.grab([_FrameSizeChanged("cỡ"), image])
        resize.assert_called_once_with((100, 80))
        self.assertIs(got, image)
        with self.assertRaisesRegex(WgcCaptureError, "Đã thử 3 lượt"):
            self.grab(repeat(_FrameSizeChanged("cỡ")))
        self.assertLessEqual(self.reads.call_count, 9)

    def test_final_failure_logs_what_is_needed_to_diagnose_another_machine(self):
        with self.assertRaises(WgcCaptureError) as caught:
            self.grab(repeat(_FrameSizeChanged("cỡ")))
        self.log.assert_called_once()
        for part in ("Windows ", "build ", "cỡ khung (100, 80)", "cỡ bề mặt", "bộ đệm", "DWM", "GetWindowRect", "client", "[DPI]"):
            self.assertIn(part, self.log.call_args.args[1])
            self.assertIn(part, str(caught.exception))

    def test_black_frame_is_retried_and_window_change_is_not(self):
        black, image = Image.new("RGB", (10, 10)), Image.new("RGB", (10, 10), "white")
        self.assertIs(self.grab([black, image])[1], image)
        with self.assertRaises(WindowGeometryChanged):
            self.grab([image], verify=[None, WindowGeometryChanged("đổi cỡ")])
        self.assertEqual(self.reads.call_count, 1)
        self.log.assert_not_called()

    def test_frame_one_pixel_off_keeps_the_top_left_corner(self):
        """Lệch 1 px giữa DWM và khung ảnh: chưa gặp thật trên máy này nên chỉ giả lập."""
        for client in ((0, 23, 1366, 705), (0, 23, 2560, 1017), (300, 150, 1600, 900)):
            x, y, w, h = client
            geometry = WindowGeometry((1, 2), client, (x - 1, y - 23, w + 2, h + 24), (x - 8, y - 23, w + 16, h + 31))
            for dw, dh in ((0, 0), (1, 0), (0, 1), (-1, 0), (0, -1), (-1, -1), (1, 1)):
                with self.subTest(client=client, off=(dw, dh)):
                    box = _crop_box(geometry, (w + 2 + dw, h + 24 + dh), client)
                    self.assertEqual(box[:2], (1, 23))
                    self.assertLessEqual(max(w - (box[2] - box[0]), h - (box[3] - box[1])), 1)
                    self.assertEqual(_crop_box(geometry, (w + 2 + dw, h + 24 + dh), (x + 50, y + 60, 70, 80)), (51, 83, 121, 163))
            for off in ((3, 0), (0, -3)):
                with self.assertRaises(WgcCaptureError):
                    _crop_box(geometry, (w + 2 + off[0], h + 24 + off[1]), client)


if __name__ == "__main__":
    unittest.main()
