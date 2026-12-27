"""Tẩy nhanh Vũ Khí với game giả: bảng Đúc lại, bộ nhớ món và máy chủ trả chậm. Không mở tiến trình game nào."""
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import bag_memory as mem
import layout_source as layout
import tay_nhanh
import test_bo_nho as bn
from app import AutoTayLuyenApp
from config import AppConfig, StatRule, WeaponSkillFilter
from quantity_source import StopProbe
from test_artifact_buttons import CLIENT, forge
from vu_khi_bo_nho import CHECK_EVERY, PARTS, ForgeMemory, StepTimer, WeaponMemory
from weapon_scan import WeaponReading, parse_weapon_skill

# 6 mã OPT, mỗi lần tẩy ra 5: Lực Đạo, Sinh Lực, Kháng Thổ, Nội Lực, Thể Phách, Kháng Hỏa.
ADDONS = {501: (1, 100, 200), 502: (9, 8000, 9000), 503: (61, 1000, 3000), 504: (10, 4000, 4500), 505: (2, 100, 200),
          506: (59, 1000, 3000)}
PLACES = tuple(range(6))
SKILL, OTHER = 2035, 1353


def roll(*rands, skill=SKILL, level=1):
    """rands: mức của 6 OPT, None = không có OPT đó."""
    return rands, skill, level


FIRST = roll(10, 20, 30, 40, 50, None)
SECOND = roll(15, 25, 35, 45, 55, None)
THIRD = roll(16, 26, 36, 46, 56, None)
WANTED = roll(100, 25, 35, 45, 55, None, level=3)      # Lực Đạo 200 và Hoàng Thạch +3: đạt.
NEW_OPT = roll(15, 25, 35, 45, None, 60)


class Game:
    """Món nằm ở túi 2 ô 1. Bấm nút thì sau `delay` giây máy chủ trả kết quả kế tiếp trong `results`."""

    def __init__(self, results, *, part=0x8, delay=0.02):
        self.results, self.part, self.delay = list(results), part, delay
        self.clicks, self.hovers, self.due = 0, 0, None
        self.sent, self.dropped, self.ups_lost, self.last = 0, set(), 0, None   # dropped: các lần bấm game bỏ lỡ.
        self.scene = forge()
        self.scene.material(self.scene.artifact, 500, 10)
        control = next(c for c in self.scene.artifact["controls"] if c["name"] == "Img_Equip")
        self.control = int(control["id"], 16)
        self.lie = {}                 # Số thứ tự lần rê -> kết quả mà bảng hiện, khác bộ nhớ.
        item = self.item(FIRST)
        self.memory = bn.world([None, item], addons=ADDONS, places=PLACES)
        self.address = bn.ITEMS + 0x1000
        self.memory.put(self.address, item)
        self.memory.put(self.control + 0x12C, struct.pack("<7I", 1, self.address, 0, 1, 0, 2, 0))
        self.now = FIRST

    def item(self, result):
        rands, skill, level = result
        item = bn.equipment((), level=level, skill=skill)
        section = bytes(item[0x18D:0x18D + mem.SECTION])
        item[0x18D:0x18D + mem.SECTION] = bytes(mem.SECTION)
        section = bytearray(section)
        for i, rand in enumerate(rands):
            if rand is not None:
                section[0xF + i], section[0x2F + i] = 1, rand
        struct.pack_into("<I", item, 0xF8, self.part)
        item[PARTS[self.part]:PARTS[self.part] + mem.SECTION] = section
        struct.pack_into("<I", item, 0xE8, bn.ESSENCE)
        return item

    def show(self, result):
        self.now = result
        self.memory.put(self.address, self.item(result))

    def serve(self):
        if self.due is not None and time.perf_counter() >= self.due:
            self.due = None
            self.show(self.results.pop(0))

    def __call__(self, address, size):
        self.serve()
        return self.memory(address, size)

    def click(self, *_args, again="", ready=None):
        if self.last:
            self.last(self)
        if ready is not None and not ready():
            return False
        if self.due is not None:
            raise AssertionError("Bấm tiếp khi máy chủ chưa trả kết quả lần trước")
        self.clicks += 1
        if self.clicks not in self.dropped:
            self.sent += 1
            if self.results:
                self.due = time.perf_counter() + self.delay
        return True

    def lines(self, result):
        rands, skill, level = result
        opts = [mem.addon_text(kind, mem.rolled(rand, low, high)) for rand, (kind, low, high) in zip(rands, ADDONS.values())
                if rand is not None]
        title = {SKILL: "[Thiếu Lâm]Hoàng Thạch", OTHER: "[Hoa Sơn]Phong Tống"}[skill]
        return [*reversed(opts), f"{title}+{level}"]     # Bảng xếp dòng khác thứ tự trong bộ nhớ.


class FastTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, value in (("is_tngh_game_window", True), ("get_client_screen_rect", CLIENT)):
            self.enterContext(patch(f"app.{name}", return_value=value))
        self.enterContext(patch("tay_nhanh.app_logger.LOGS_DIR", self.folder))

    def start(self, game, *, memory=True, max_clicks=0, change_timeout=0.3, fast=True, **cfg):
        self.game, self.logs, self.stops, self.hits, self.shown = game, [], [], [], []
        app = self.app = AutoTayLuyenApp.__new__(AutoTayLuyenApp)
        app.root, app._log = Mock(), self.logs.append
        app._log_from_thread = self.logs.append
        app._click_count, app._running, app._fast_pending = 0, True, None
        self.stop = app._stop_event = threading.Event()
        app.stop_auto = Mock()
        app._virtual_hover = Mock()
        app._virtual_hover.stats.side_effect = lambda: {"msgs": {tay_nhanh.UP: game.clicks - game.ups_lost}}
        app._check_weapon_view = Mock()
        app._confirm_weapon_wgc = self.confirm = Mock()
        self.wgc = Mock()
        reader = app._frida_weapon = Mock()
        reader.snapshot.side_effect = lambda _hwnd: game.scene.snapshot()
        reader.problem.return_value = ""
        reader.shows.return_value = True
        reader.last_attempts = []
        reader.rolls.side_effect = lambda _hwnd: (1, 1, game.sent)
        snap = game.scene.snapshot()
        frames = [snap.frame(t).center for t in (layout.ARTIFACT_CONFIRM, layout.ARTIFACT_ITEM)]
        app._weapon_game_click = frames[0]
        self.point = frames[0]

        def scan(_cfg, _target, _stop, previous=None, *, wgc=None, keep_scene=False):
            game.hovers += 1
            game.serve()
            result = game.lie.get(game.hovers, game.now)
            lines = game.lines(result)
            if previous is not None and previous.text_key == "\n".join(lines):
                time.sleep(game.delay + 0.01)   # Rê lại như FridaTabReader tới khi hết giờ.
                game.serve()
                lines = game.lines(game.now)
                reader.last_attempts = [{"same_as_previous": True}, {}]
            same = previous is not None and previous.text_key == "\n".join(lines)
            image = Image.new("RGB", (8, 8))
            return WeaponReading(image, image, lines[:-1], parse_weapon_skill(lines[-1]), 0.01,
                                 "[Frida] vẫn đọc ra kết quả cũ." if same else "", text_key="\n".join(lines))

        def post(_stop, callback, *args):
            if callback == app.stop_auto:
                self.stops.append(args[0])
            elif callback == app._log:
                self.logs.append(args[0])
            elif callback == app._on_iteration_ui:
                self.shown.append(args[0])

        app._scan_weapon, app._post_weapon_run = scan, post
        app._on_match_found = lambda image, found, _cfg, _stop: self.hits.append((image, found))
        app._press_weapon_button = game.click
        if memory:
            app._weapon_memory = WeaponMemory(ForgeMemory(game, bn.BASE, bn.DIGEST), 9)
            reader.game.return_value = (9, bn.DIGEST)
        else:
            reader.game.return_value = None
        rules = [StatRule(name="Lực Đạo", min_value=190, required=True)]
        self.cfg = AppConfig(rules=rules, min_matched_rules=1, weapon_use_opts=True, weapon_fast=fast,
                             weapon_skill_filter=WeaponSkillFilter(True, "", "Hoàng Thạch", 3), max_clicks=max_clicks,
                             weapon_hover_mode="virtual", weapon_capture_mode="wgc", click_mode="background",
                             delay_between_loops=0.0, delay_after_click=0.2, weapon_change_timeout=change_timeout, **cfg)
        target = 1, CLIENT, CLIENT, frames[1]
        with patch("weapon_scan.recognize_weapon_skill", side_effect=lambda name, _school: name), \
                patch("weapon_scan.match_skill_name", side_effect=lambda name, _sect, names: name in names):
            app._auto_loop(self.cfg, target, self.stop, wgc=self.wgc)
        return game

    def said(self, text):
        return any(text in line for line in self.logs)


class MemoryLoopTests(FastTests):
    def test_known_results_are_read_without_hovering_and_a_match_is_shown_on_the_board(self):
        game = self.start(Game([SECOND, THIRD, SECOND, WANTED]))
        self.assertEqual((game.clicks, len(self.hits), self.stops), (4, 1, []))
        self.assertEqual(game.hovers, 2)                       # Lần đầu và lần đạt.
        self.assertEqual(self.hits[0][0].size, (8, 8))         # Ảnh của bảng thật, không phải ảnh trống.
        self.assertTrue(self.said("món đạt theo bộ nhớ"))
        self.assertEqual(sorted(self.shown[1].lines), sorted(game.lines(SECOND)[:-1]))

    def test_an_opt_or_skill_seen_for_the_first_time_is_hovered_once(self):
        game = self.start(Game([NEW_OPT, roll(17, 27, 37, 47, None, 61), roll(18, 28, 38, 48, 58, None, skill=OTHER),
                                roll(19, 29, 39, 49, 59, None, skill=OTHER)]), max_clicks=4)
        self.assertEqual((game.clicks, game.hovers), (4, 3))
        self.assertTrue(self.said("gặp lần đầu OPT") and self.said("gặp lần đầu kỹ năng"))

    def test_every_section_of_the_item_can_hold_the_board_lines(self):
        for part in PARTS:
            with self.subTest(hex(part)):
                game = self.start(Game([SECOND, THIRD], part=part), max_clicks=2)
                self.assertEqual((game.clicks, game.hovers), (2, 1))

    def test_a_long_run_without_hovering_is_checked_again(self):
        game = self.start(Game([SECOND, THIRD] * CHECK_EVERY, delay=0.0), max_clicks=CHECK_EVERY + 2)
        self.assertEqual((game.clicks, game.hovers), (CHECK_EVERY + 2, 2))

    def test_an_identical_result_is_never_taken_as_new(self):
        game = self.start(Game([SECOND, SECOND, WANTED]))
        self.assertEqual((game.clicks, self.hits), (2, []))
        self.assertIn("kết quả cũ", self.stops[-1])

    def test_no_answer_from_the_server_stops_without_a_second_click(self):
        game = self.start(Game([]))
        self.assertEqual((game.clicks, self.hits), (1, []))
        self.assertIn("kết quả cũ", self.stops[-1])

    def test_a_slow_server_is_waited_for(self):
        game = self.start(Game([SECOND, THIRD], delay=0.2), max_clicks=2, change_timeout=1.0)
        self.assertEqual((game.clicks, game.hovers), (2, 1))

    def test_first_mismatch_goes_back_to_hovering_and_saves_the_raw_item(self):
        game = Game([SECOND, THIRD, WANTED])
        game.lie[1] = THIRD
        self.start(game)
        self.assertEqual((game.clicks, game.hovers, len(self.hits)), (3, 4, 1))
        self.assertTrue(self.said("từ đây chỉ dùng cách rê"))
        self.assertEqual(len(list(self.folder.glob("vu_khi_bo_nho_*.jsonl"))), 1)

    def test_a_match_that_the_board_denies_is_not_reported(self):
        game = Game([WANTED, SECOND])
        game.lie[2] = THIRD
        self.start(game, max_clicks=2)
        self.assertEqual((self.hits, game.clicks), ([], 2))
        self.assertTrue(self.said("từ đây chỉ dùng cách rê"))

    def test_board_changed_while_memory_did_not_stops(self):
        game = Game([])
        game.lie[2] = SECOND
        self.start(game)
        self.assertEqual((game.clicks, self.hits), (1, []))
        self.assertIn("không chắc kết quả nào mới", self.stops[-1])

    def test_half_written_item_is_not_accepted(self):
        game = Game([SECOND])
        self.start(game, max_clicks=1)
        memory = self.app._weapon_memory
        before = memory.read(game.control)
        game.show(roll(17, 27, None, None, None, None))
        half = memory.wait_new(game.control, before, 0.1, time.sleep)
        self.assertIn("chưa biết chắc", memory.must_check(half))

    def test_another_item_in_the_slot_stops(self):
        game = Game([SECOND])
        self.start(game, max_clicks=1)
        memory = self.app._weapon_memory
        before = memory.read(game.control)
        other = game.item(THIRD)
        struct.pack_into("<I", other, 0xC, 9002)
        game.memory.put(game.address, other)
        with self.assertRaisesRegex(StopProbe, "không còn là món"):
            memory.wait_new(game.control, before, 0.1, time.sleep)


class MissedClickTests(FastTests):
    """Game bỏ lỡ cú bấm: chỉ bấm lại khi chưa có yêu cầu tẩy nào được gửi và món chắc chắn còn y nguyên."""

    def run_missed(self, change=None, results=(SECOND, WANTED), dropped=(1,), at_hover=2, **kwargs):
        """change(game) chạy lúc rê để kiểm sau cú bấm bị rơi."""
        game = Game(results)
        game.dropped = set(dropped)
        lines = game.lines

        def look(result):
            if change and game.hovers == at_hover:
                change(game)
            return lines(result)
        game.lines = look
        return self.start(game, **kwargs)

    def test_a_dropped_click_is_pressed_again_and_does_not_count_as_a_roll(self):
        game = self.run_missed(results=(SECOND, THIRD, SECOND), dropped=(1, 3), max_clicks=2)
        self.assertEqual((game.clicks, game.sent, self.app._click_count), (4, 2, 2))
        self.assertEqual(self.stops, ["Đã đạt giới hạn 2 lần bấm."])
        self.assertTrue(self.said("Lần #1, bấm lại 1/2") and self.said("Lần #2, bấm lại 1/2"))

    def test_two_drops_in_a_row_are_pressed_twice_and_a_third_stops(self):
        game = self.run_missed(dropped=(1, 2), max_clicks=1)
        self.assertEqual((game.clicks, game.sent), (3, 1))
        game = self.run_missed(dropped=range(1, 9))
        self.assertEqual((game.clicks, game.sent, self.app._click_count), (3, 0, 1))
        self.assertIn("Đã tự bấm lại 2 lần", self.stops[-1])

    def test_a_request_already_sent_is_never_pressed_again(self):
        game = self.run_missed(results=(), dropped=())
        self.assertEqual((game.clicks, game.sent), (1, 1))
        self.assertIn("đã gửi yêu cầu tẩy", self.stops[-1])

    def test_a_wanted_result_that_arrives_late_is_kept(self):
        # Máy chủ trả món đạt đúng lúc đang rê để kiểm: rê xong bảng còn dòng cũ, bộ nhớ đã là món mới.
        game = Game([WANTED], delay=0.35)
        hover = game.lines

        def late(result):
            lines = hover(result)
            if game.hovers == 2 and game.due is not None:
                time.sleep(0.2)
            return lines
        game.lines = late
        self.start(game)
        self.assertEqual((game.clicks, len(self.hits), self.stops), (1, 1, []))
        self.assertTrue(self.said("món đã đổi trong lúc kiểm"))

    def test_item_changed_at_the_last_moment_is_not_pressed(self):
        # Món đổi sau mọi bước kiểm, ngay trước cú bấm lại: _untouched phải chặn.
        def last(game):
            if game.clicks == 1 and game.now != WANTED:
                game.show(WANTED)
        game = Game([SECOND])
        game.dropped, game.last = {1}, last
        self.start(game)
        self.assertEqual((game.clicks, len(self.hits)), (1, 1))
        self.assertTrue(self.said("không bấm, đọc lại món"))

    def test_request_sent_at_the_last_moment_is_not_pressed(self):
        def last(game):
            if game.clicks == 1:
                game.sent += 1
        game = Game([SECOND])
        game.dropped, game.last = {1}, last
        self.start(game)
        self.assertEqual((game.clicks, self.hits), (1, []))
        self.assertIn("đã gửi yêu cầu tẩy", self.stops[-1])

    def test_two_requests_after_pressing_again_stop(self):
        game = Game([SECOND, THIRD])
        game.dropped = {1}
        press = game.click

        def both(*args, **kwargs):
            done = press(*args, **kwargs)
            game.sent += done and game.clicks == 2
            return done
        game.click = both
        self.start(game)
        self.assertEqual((game.clicks, self.hits), (2, []))
        self.assertIn("chỉ gửi một yêu cầu", self.stops[-1])

    def test_any_doubt_stops_without_pressing_again(self):
        def reader(): return self.app._frida_weapon
        def out_of_material(game): game.scene.material(game.scene.artifact, 9, 10)
        def unreadable_material(game): game.scene.artifact["controls"][-1]["material"] = None
        def new_box(game): game.scene.add(None, "Game_Holy", (600, 400), size=(200, 100), top=True)
        def covered(game): game.scene.add(None, "Win_MessageBox", (200, 240), size=(200, 100), top=True)
        def stalled(_game): reader().snapshot.side_effect = lambda _hwnd: None
        def pending(game): game.ups_lost = 1
        def no_counter(_game): reader().rolls.side_effect = lambda _hwnd: None
        def other_script(_game): reader().rolls.side_effect = lambda _hwnd: (2, 1, 0)
        def no_panel(_game): reader().shows.return_value = False
        def other_pid(_game): reader().problem.return_value = "Frida đang gắn PID khác"
        for change, reason in ((out_of_material, "hết nguyên liệu (9/10)"), (unreadable_material, "nguyên liệu"),
                               (new_box, "Game_Holy"), (covered, "che"), (stalled, "không hỏi được"),
                               (pending, "chưa xử lý xong"), (no_counter, "không đếm được"), (other_script, "không đếm được"),
                               (no_panel, "không còn hiện"), (other_pid, "PID khác")):
            with self.subTest(change.__name__):
                game = self.run_missed(change)
                self.assertEqual((game.clicks, self.hits), (1, []))
                self.assertIn("Không tự bấm lại", self.stops[-1])
                self.assertIn(reason, self.stops[-1])

    def test_minimised_window_stops(self):
        def minimised(_game): self.app._check_weapon_view.side_effect = ValueError("Cửa sổ game đã thay đổi")
        with patch("app.AutoTayLuyenApp.stop_auto", create=True):
            self.assertEqual(self.run_missed(minimised).clicks, 1)
        self.assertIn("Cửa sổ game đã thay đổi", self.stops[-1])

    def test_board_and_memory_that_disagree_stop(self):
        # Bảng khác món cũ, bộ nhớ thì chưa đổi: không biết nguồn nào đúng.
        game = Game([SECOND])
        game.dropped, game.lie[2] = {1}, THIRD
        self.start(game)
        self.assertEqual((game.clicks, self.hits), (1, []))
        self.assertIn("không chắc", self.stops[-1])

    def test_without_memory_a_missed_click_still_stops(self):
        game = self.run_missed(memory=False)
        self.assertEqual(game.clicks, 1)
        self.assertIn("kết quả cũ", self.stops[-1])


class BeforeClickTests(FastTests):
    """Bảng đóng, dời, bị che, đổi PID hoặc món đổi giữa lúc đọc và lúc bấm: không bấm thêm."""

    def run_with(self, change, **kwargs):
        game, ready = Game([SECOND, THIRD, SECOND]), tay_nhanh.FastRun._ready

        def before(run, reading, state):
            if game.clicks == 1:
                change(game)
            ready(run, reading, state)
        with patch.object(tay_nhanh.FastRun, "_ready", before):
            self.start(game, **kwargs)
        return game

    def test_nothing_is_clicked(self):
        def closed(game): game.scene.dialogs[:] = [game.scene.forge]
        def moved(game): game.scene.move(game.scene.forge, 9, 0), game.scene.move(game.scene.artifact, 9, 0)
        def covered(game): game.scene.add(None, "Win_MessageBox", (200, 240), size=(200, 100), top=True)
        def swapped(game): game.show(THIRD)
        def other_pid(_game): self.app._frida_weapon.problem.return_value = "Frida đang gắn PID khác"
        def silent(_game): self.app._frida_weapon.snapshot.side_effect = lambda _hwnd: None
        for memory in (True, False):
            for change in (closed, moved, covered, other_pid, silent, *((swapped,) if memory else ())):
                with self.subTest(change.__name__, memory=memory):
                    self.assertEqual(self.run_with(change, memory=memory).clicks, 1)
                    self.assertIn("Không bấm", self.stops[-1])

    def test_hover_mode_needs_the_panel_to_be_there(self):
        def gone(_game): self.app._frida_weapon.shows.return_value = False
        def unknown(_game): self.app._frida_weapon.shows.return_value = None
        self.assertEqual(self.run_with(gone, memory=False).clicks, 1)
        self.assertEqual(self.run_with(unknown, memory=False, max_clicks=3).clicks, 3)
        self.confirm.assert_called()                           # Chưa tin bảng của game: so ảnh như cách thường.


class HoverLoopTests(FastTests):
    def test_without_memory_every_result_is_hovered(self):
        game = self.start(Game([SECOND, THIRD, WANTED], delay=0.0), memory=False)
        self.assertEqual((game.clicks, game.hovers, len(self.hits)), (3, 4, 1))

    def test_hovering_too_early_waits_longer_next_time(self):
        game = self.start(Game([SECOND, THIRD], delay=0.06), memory=False, max_clicks=2)
        self.assertEqual(game.clicks, 2)
        self.assertTrue(self.said("chờ thêm 0.15 s"))

    def test_old_result_stops(self):
        game = self.start(Game([]), memory=False)
        self.assertEqual(game.clicks, 1)
        self.assertIn("kết quả cũ", self.stops[-1])

    def test_same_lines_in_another_order_are_still_the_old_result(self):
        game = Game([])
        lines = game.lines
        game.lines = lambda result: lines(result) if game.hovers < 2 else [*lines(result)[-2::-1], lines(result)[-1]]
        self.start(game, memory=False)
        self.assertEqual(game.clicks, 1)
        self.assertIn("kết quả cũ", self.stops[-1])

    def test_window_moved_after_the_click_still_needs_a_new_result(self):
        game = self.start(Game([SECOND]), memory=False, max_clicks=1)
        before = self.shown[-1]
        self.app._fast_pending = before
        self.stops.clear()
        self.app._auto_loop(self.cfg, (1, CLIENT, CLIENT, (0, 0)), self.stop, wgc=self.wgc)
        self.assertEqual(game.clicks, 1)
        self.assertIn("kết quả cũ", self.stops[-1])


class SwitchTests(FastTests):
    def test_off_or_unsupported_setup_uses_the_old_loop(self):
        for fast, problem in ((False, ""), (True, "Kiểu rê khác")):
            game = Game([SECOND, THIRD])
            snap = game.scene.snapshot()
            frames = tuple(snap.frame(t).center for t in (layout.ARTIFACT_CONFIRM, layout.ARTIFACT_ITEM))
            with self.subTest(fast=fast), patch("app.fast_problem", return_value=problem), \
                    patch("app.FastRun", side_effect=AssertionError("không được chạy vòng nhanh")), \
                    patch.object(AutoTayLuyenApp, "_weapon_game_points", return_value=frames):
                self.start(game, fast=fast, max_clicks=2)
                self.assertEqual((game.clicks, self.stops), (2, ["Đã đạt giới hạn 2 lần bấm."]))
                self.assertTrue(self.said("Đo thời gian (cách thường), 1 lần tẩy"))
                self.assertEqual(self.said("Dùng cách thường"), fast)

    def test_problems_are_named(self):
        good = dict(weapon_hover_mode="virtual", click_mode="background")
        self.assertEqual(tay_nhanh.fast_problem(AppConfig(**good), (1, 1), Mock()), "")
        self.assertIn("Rê ảo", tay_nhanh.fast_problem(AppConfig(**{**good, "weapon_hover_mode": "background"}), (1, 1), Mock()))
        self.assertIn("Click ngầm", tay_nhanh.fast_problem(AppConfig(**{**good, "click_mode": "win32"}), (1, 1), Mock()))
        self.assertIn("WGC", tay_nhanh.fast_problem(AppConfig(**good), (1, 1), None))
        self.assertIn("Đúc lại", tay_nhanh.fast_problem(AppConfig(**good), None, Mock()))

    def test_config_is_off_by_default_and_survives_saving(self):
        self.assertFalse(AppConfig().weapon_fast)
        path = self.folder / "config.json"
        AppConfig(weapon_fast=True).save(path)
        self.assertTrue(AppConfig.load(path).weapon_fast)

    def test_read_test_compares_without_clicking(self):
        game = self.start(Game([]), max_clicks=1)
        reading = self.app._scan_weapon(self.cfg, None, None)
        clicks = game.clicks
        self.assertIn("KHỚP", tay_nhanh.compare_once(self.app, 1, reading))
        game.show(THIRD)
        self.assertIn("LỆCH", tay_nhanh.compare_once(self.app, 1, reading))
        self.assertEqual(game.clicks, clicks)


class TimerTests(unittest.TestCase):
    def test_summary_has_each_step_and_skips_the_first_incomplete_roll(self):
        now, logs = [0.0], []
        timer = StepTimer(logs.append, "thử", every=2, clock=lambda: now[0])

        def step(name, seconds, inner=None):
            now[0] += seconds
            timer.mark(name, inner)
        step("bấm", 9)
        timer.end_roll()
        for total in (1.0, 2.0):
            step("rê", total, {"chờ bảng": 0.4})
            step("bấm", 0.1)
            timer.end_roll()
        self.assertEqual(logs, ["Đo thời gian (thử), 2 lần tẩy: giữa 1.60 s/lần, nhanh nhất 1.10, chậm nhất 2.10. "
                                "Từng bước: chờ bảng 400 ms; rê 1100 ms; bấm 100 ms."])
        timer.report()
        self.assertEqual(len(logs), 1)


if __name__ == "__main__":
    unittest.main()
