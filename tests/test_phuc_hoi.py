"""Các kiểu dừng của bản dda9a77 (25/12): cửa sổ game tạm ẩn, thứ vẽ đè lên ô, game không cho nhấc món. Chạy trên game giả."""
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bag_filter_tab as bft
import layout_source as layout
import quantity_source
import test_fast_destroy as fast
import virtual_hover
from bag_memory import Unreadable
from gia_lap_nhip import item, play
from quantity_source import CLASS, StopProbe, WindowHidden

BAD, MIXED = fast.BAD, fast.MIXED


def hide(at, back=5.0):
    def setup(game, _tab):
        game.later(at, lambda: setattr(game, "shown", False))
        if back:
            game.later(at + back, lambda: setattr(game, "shown", True))
    return setup


class Case(unittest.TestCase):
    check = fast.FastDestroyTests.check

    def run_f7(self, items, **kw):
        game = play(items, **{"batch": True, **kw})
        game.text = "\n".join(game.log)
        self.assertEqual(game.bell_clicks, 0, "đã bấm vào thứ che")
        return game


class HiddenWindowTests(Case):
    def test_hidden_at_any_moment_is_waited_for(self):
        """Thu nhỏ 5 s ở từng thời điểm, kể cả lúc đang cầm món: chờ rồi làm tiếp, hoặc dừng mà không hủy nhầm."""
        for batch in (True, False):
            total = self.run_f7(MIXED, batch=batch).seconds
            finished = 0
            for part in range(20):
                with self.subTest(batch=batch, part=part):
                    game = self.run_f7(MIXED, batch=batch, setup=hide(total * (part + .5) / 21))
                    done = "Đã lọc xong" in game.reason
                    self.check(game, MIXED, finished=done)
                    self.assertIn("thu nhỏ. Tool tạm dừng", game.text)
                    self.assertIn("đã hiện lại sau", game.text)
                    if not done:
                        self.assertRegex(game.reason, "DỪNG|Đã dừng, không bấm")
                    finished += done
            self.assertGreaterEqual(finished, 17)

    def test_window_that_never_comes_back_stops_after_the_limit(self):
        game = self.run_f7(MIXED, setup=hide(2.0, back=None))
        self.check(game, MIXED, finished=False)
        self.assertIn("thu nhỏ", game.reason)
        self.assertLess(game.seconds, bft.HIDDEN_MAX_S + 20)

    def test_item_in_hand_is_put_back_only_when_sure(self):
        """Dừng khi vừa nhấc món mà chưa bấm nút Hủy."""
        def cover_button(name):
            def setup(game, _tab):
                pump = game.pump

                def frame():
                    pump()
                    if game.held is not None and not game.box and not any(d["name"] == name for d in game.scene.dialogs):
                        d = next(d for d in game.scene.dialogs if d["name"] == "Win_Inventory")
                        c = next(c for c in d["controls"] if c["name"] == layout.DESTROY.control)
                        game.scene.add(None, name, (d["pos"][0] + c["rect"][0], d["pos"][1] + c["rect"][1]),
                                       size=tuple(c["rect"][2:]), top=True)
                game.clock.on_frame = frame
            return setup
        game = self.run_f7(BAD, setup=cover_button("Win_Chuong"))
        self.check(game, BAD, finished=False)
        self.assertEqual((game.held, game.destroyed), (None, []))
        self.assertIn("đặt món đang cầm về đúng", game.reason)
        self.assertIn("Win_Chuong", game.reason)

    def test_error_names_the_failing_condition(self):
        gui = SimpleNamespace(IsWindow=lambda _h: True, GetClassName=lambda _h: CLASS, IsWindowVisible=lambda _h: True,
                              IsIconic=lambda _h: False)
        for change, kind, why in (({"GetClassName": lambda _h: "Khac"}, StopProbe, "giờ có lớp 'Khac'"),
                                  ({"IsIconic": lambda _h: True}, WindowHidden, "đang thu nhỏ"),
                                  ({"IsWindowVisible": lambda _h: False}, WindowHidden, "đang bị ẩn")):
            with self.subTest(why=why), patch.object(quantity_source, "win32gui", SimpleNamespace(**{**vars(gui), **change})), \
                    patch.object(quantity_source, "window_pid", lambda _h: 777):
                with self.assertRaisesRegex(StopProbe, why) as caught:
                    quantity_source.verify(777, 1, None)
                self.assertIs(type(caught.exception), kind)


class DrawnOverTests(Case):
    def ghosts(self, *cells, **memory):
        def setup(game, tab):
            game.ghosts.update(cells)
            tab.config.auto_buy_enabled = False
            for name, value in memory.items():
                setattr(game.memory, name, value)
        return setup

    def test_picture_without_item_is_an_empty_cell(self):
        """'Dùng' 0/130, ảnh thấy hình ở ô #10 và #15, bộ nhớ túi trống."""
        game = self.run_f7([], setup=self.ghosts(9, 14))
        self.assertIn("đang tắt Tự mua", game.reason)  # Coi là túi trống, đi tới bước mua.
        self.assertIn("Ô #10, #15: ảnh thấy có hình nhưng bộ nhớ túi nói trống", game.text)
        self.assertIn("không thấy hộp nào của game che", game.text)
        self.assertEqual(game.images, ["ô có hình mà không có món"])
        self.check(self.run_f7(MIXED, setup=self.ghosts(9, 14)), MIXED)

    def test_picture_over_empty_cells_does_not_block_buying(self):
        def setup(game, tab):
            game.ghosts.update((9, 14))
            tab.config.max_batches, tab.config.target_good_per_item = 2, 0
        game = self.run_f7(BAD, shop=True, setup=setup)
        self.assertEqual(game.shop.orders, ["100"], game.text[-1500:])
        self.assertEqual(len(game.destroyed), 106)

    def test_unreadable_memory_or_a_real_item_still_stops(self):
        def broken(_i):
            raise Unreadable("chưa có kho đồ")
        game = self.run_f7([], setup=self.ghosts(9, on_read=broken))
        self.assertIn("DỪNG", game.reason)
        self.assertEqual(len(game.images), 1)

        def lying(game, tab):
            tab._read_bag_usage = lambda _r: (0, 130)
        game = self.run_f7(BAD[:1], setup=lying)
        self.check(game, BAD[:1], finished=False)
        self.assertIn("bộ nhớ túi đều thấy món ở ô #1", game.reason)
        self.assertEqual((game.destroyed, len(game.images)), ([], 1))

    def test_bell_over_part_of_a_cell_is_worked_around(self):
        for batch in (True, False):
            for part in (0.4, 0.6):
                with self.subTest(batch=batch, part=part):
                    self.check(self.run_f7(MIXED, batch=batch, setup=lambda game, _tab: game.bell(1, 2, part)), MIXED)

    def test_item_fully_under_the_bell_is_left_and_named(self):
        for batch in (True, False):
            with self.subTest(batch=batch):
                game = self.run_f7(BAD, batch=batch, setup=lambda game, _tab: game.bell(0, 0))
                self.check(game, BAD, finished=False)
                self.assertEqual(len(game.destroyed), 5)
                self.assertIn("Win_Chuong", game.reason)
                self.assertIn("không còn món nào làm được", game.reason)

    def test_item_under_the_bell_is_done_after_it_goes_away(self):
        def setup(game, _tab):
            bell = game.bell(0, 1)
            game.later(12.0, lambda: game.scene.dialogs.remove(bell))
        for batch in (True, False):
            with self.subTest(batch=batch):
                game = self.check(self.run_f7(MIXED, batch=batch, setup=setup), MIXED)
                self.assertIn("để món lại", game.text)

    def over(self, kind, target):
        """setup: thứ che nằm kín một nút."""
        def setup(game, _tab):
            d = next(d for d in game.scene.dialogs if d["kind"] == kind)
            c = next(c for c in d["controls"] if c["name"] == target.control)
            game.scene.add(None, "Win_Chuong", (d["pos"][0] + c["rect"][0], d["pos"][1] + c["rect"][1]), size=tuple(c["rect"][2:]),
                           top=True)
        return setup

    def test_covered_destroy_or_sort_button_is_never_clicked_through(self):
        for target in (layout.DESTROY, layout.SORT):
            with self.subTest(target=str(target)):
                game = self.run_f7(BAD, setup=self.over("bag", target))
                self.check(game, BAD, finished=False)
                self.assertIn("Win_Chuong", game.reason + game.text)
                self.assertIsNone(game.held)

    def test_free_spot_is_inside_the_control_and_never_under_the_cover(self):
        def look(**size):
            holder = []
            play([], setup=lambda game, _tab: (game.bell(3, 3, **size), holder.append(game.scene.snapshot())), body=lambda *_a: None)
            snap = holder[0]
            return snap.frame(layout.bag_cell(3)), *snap.spot(layout.bag_cell(3))
        frame, spot, by = look(part=0.6)
        self.assertTrue(frame.contains(spot))
        self.assertGreater(spot[0], frame.left + frame.width * 0.6)
        self.assertIsNone(by)
        self.assertEqual(look(part=1.0)[1:], (None, "hộp Win_Chuong"))


class LiftTests(Case):
    def test_owner_playing_another_game(self):
        """Phím thật lọt vào game làm nó không cho nhấc: giữ một lúc thì tự qua, giữ mãi thì dừng, không hủy nhầm."""
        for batch in (True, False):
            for fps in (22, 15, 10):
                with self.subTest(batch=batch, fps=fps):
                    def setup(game, _tab):
                        game.later(2.0, lambda: setattr(game, "modifier", True))
                        game.later(8.0, lambda: setattr(game, "modifier", False))
                    self.check(self.run_f7(MIXED, batch=batch, fps=fps, setup=setup), MIXED)
        game = self.run_f7(MIXED, setup=lambda game, _tab: setattr(game, "modifier", True))
        self.check(game, MIXED, finished=False)
        self.assertIn("không cho nhấc món", game.reason)
        self.assertEqual((game.destroyed, game.held), ([], None))

    def test_lost_clicks_are_repeated_with_growing_pauses(self):
        items = [item(n) for n in range(30)]
        faults = [("nhấc", n) for n in (3, 9, 10, 17, 18, 19)]
        game = self.check(self.run_f7(items, faults=faults), items)
        self.assertEqual(game.text.count("không cho nhấc món. Chẩn đoán"), 6)
        self.assertNotIn("để món lại", game.text)

    def test_one_stubborn_item_does_not_stop_the_others(self):
        game = self.check(self.run_f7(BAD, faults=[("nhấc", n) for n in range(1, 5)]), BAD)
        self.assertEqual(game.text.count("để món lại"), 1)

    def test_slow_game_buys_and_destroys(self):
        def setup(_game, tab):
            tab.config.max_batches, tab.config.target_good_per_item = 2, 0
        game = self.run_f7(BAD[:3], fps=10, shop=True, setup=setup)
        self.assertEqual((game.shop.orders, len(game.destroyed)), (["100"], 103))


def real_mouse(*visits, act=None):
    """setup: chuột thật vào cửa sổ game mỗi khi tool vừa nhấc món lần thứ n, ở lại chừng này giây; giữa lúc đó người dùng
    bấm chuột phải (act để trống: game bỏ món khỏi chuột, 0x9a3ed0) hoặc làm act(game). visits: (n, số giây)."""
    def setup(game, tab):
        visits_left, lifts, until, was = dict(visits), [0], [0.0], [None]
        pump = game.pump

        def frame():
            pump()
            if game.held is not None and was[0] is None:
                lifts[0] += 1
                if stay := visits_left.pop(lifts[0], None):
                    until[0] = game.clock.now + stay
                    game.later(stay / 2, lambda: (act or (lambda g: setattr(g, "held", None)))(game))
            was[0] = game.held
        game.clock.on_frame = frame
        tab._real_cursor_on_game = lambda: game.clock.now < until[0]
        game.clicks_with_mouse, handle = 0, game.handle

        def watch(message, wparam, point):
            if message == 0x201 and game.clock.now > until[0] - 3 and game.clock.now < until[0] - 0.2:
                game.clicks_with_mouse += 1
            handle(message, wparam, point)
        game.handle = watch
    return setup


class DroppedItemTests(Case):
    """Log 25/12 13:47:02 và 13:56:32: chuột thật vào cửa sổ game 14 s và 4 s lúc tool vừa nhấc món, khi ra thì món hết trên chuột."""

    def test_item_dropped_by_a_real_right_click_is_done_again(self):
        items = [item(n) for n in range(35)]
        for lift, stay in ((14, 14.0), (30, 4.0)):
            for batch in (True, False):
                with self.subTest(lift=lift, stay=stay, batch=batch):
                    game = self.check(self.run_f7(items, batch=batch, setup=real_mouse((lift, stay))), items)
                    self.assertIn(f"ô #{lift} Túi B: món rời chuột khi tool chưa bấm gì", game.text)
                    self.assertEqual((game.enters, game.clicks_with_mouse), (35, 0))
                    self.assertNotIn("để món lại", game.text)

    def test_good_item_dropped_while_storing_is_stored_and_never_destroyed(self):
        game = self.check(self.run_f7(MIXED, setup=real_mouse((1, 6.0))), MIXED)
        self.assertIn("ô #2 Túi B: món rời chuột", game.text)

    def test_item_that_keeps_falling_is_left_for_later(self):
        game = self.check(self.run_f7(BAD, setup=real_mouse(*((n, 2.0) for n in range(1, 4)))), BAD)
        self.assertIn("món rời chuột 3 lần", game.text)
        self.assertEqual(game.text.count("để món lại"), 1)
        game = self.check(self.run_f7(BAD, setup=real_mouse(*((n, 2.0) for n in range(1, 999)))), BAD, finished=False)
        self.assertIn("không còn món nào làm được", game.reason)
        self.assertEqual(game.destroyed, [])

    def test_changed_item_is_never_destroyed(self):
        """Trong lúc đó người dùng đổi chỗ hai món: ô vừa làm giờ là món đạt."""
        def swap(game):
            game.held = None
            a, b = 0, next(i for i, c in enumerate(game.bag) if c and c[1] == 1)
            game.bag[a], game.bag[b] = game.bag[b], game.bag[a]
        items = [item(0), item(1, good=True), item(2)]
        for batch in (True, False):
            with self.subTest(batch=batch):
                def setup(game, tab):
                    tab.config.keep_move_mode = "leave"
                    real_mouse((1, 3.0), act=swap)(game, tab)
                game = self.run_f7(items, batch=batch, setup=setup)
                self.check(game, items, finished=False)
                self.assertNotIn(1, [n for n, _t in game.destroyed])
                self.assertIn("không còn là món đã đọc", game.text)

    def test_question_box_or_another_item_still_stops(self):
        """Người dùng bấm trái làm game hỏi hủy, hoặc nhấc món khác: dừng, không Enter."""
        for act, why in ((lambda g: g.ask(), "đang hiện hộp hỏi Game_DropItem"),
                         (lambda g: setattr(g, "held", 3), "đang cầm món của ô #4")):
            with self.subTest(why=why):
                game = self.run_f7(BAD, setup=real_mouse((1, 3.0), act=act))
                self.check(game, BAD, finished=False)
                self.assertIn(why, game.reason)
                self.assertEqual((game.enters, game.destroyed), (0, []))

    def test_right_click_at_any_moment(self):
        """Chuột thật vào 3 s rồi bấm chuột phải ở từng thời điểm của lần chạy."""
        for batch in (True, False):
            total = self.run_f7(MIXED, batch=batch).seconds
            for part in range(16):
                with self.subTest(batch=batch, part=part):
                    def setup(game, tab):
                        at = game.clock.now + total * (part + .5) / 17
                        tab._real_cursor_on_game = lambda: at <= game.clock.now < at + 3
                        game.later(at + 1.5 - game.clock.now, lambda: setattr(game, "held", None))
                    self.check(self.run_f7(MIXED, batch=batch, setup=setup), MIXED)

    def test_mouse_that_only_passes_over_changes_nothing(self):
        game = self.check(self.run_f7(MIXED, setup=real_mouse((1, 3.0), (3, 5.0), act=lambda _g: None)), MIXED)
        self.assertNotIn("món rời chuột", game.text)

    def test_mouse_seen_before_lifting_is_waited_for_with_empty_hands(self):
        """Chuột thật vào sau lúc kiểm món, trước lúc nhấc: chờ khi chưa cầm món."""
        def fixed(game, tab):
            begin, held, cell = [], [], game.memory.cell

            def read(i):
                if i == 0 and game.records and not begin:
                    begin.append(game.clock.now)
                return cell(i)

            def over():
                on = bool(begin) and game.clock.now < begin[0] + 3
                if on:
                    held.append(game.held)
                return on
            game.memory.cell, tab._real_cursor_on_game, game.waited_holding = read, over, held
        game = self.check(self.run_f7(BAD, setup=fixed), BAD)
        self.assertTrue(game.waited_holding)
        self.assertEqual(set(game.waited_holding), {None})


class DiagnosisTests(unittest.TestCase):
    def test_says_what_is_needed_and_nothing_private(self):
        tab = bft.BagFilterTab.__new__(bft.BagFilterTab)
        msgs = {"dispatch:513": 5, "char other": 3}
        tab._cursorless = SimpleNamespace(hwnd=1, hook=SimpleNamespace(stats=lambda: {"msgs": msgs, "realKeyHits": 4}))
        tab._stop_event = SimpleNamespace(wait=lambda _s: False)
        snaps = iter([SimpleNamespace(frames=10), SimpleNamespace(frames=20)])
        tab._layout = SimpleNamespace(snapshot=lambda: next(snaps))
        with patch.object(bft, "win32api", SimpleNamespace(GetAsyncKeyState=lambda vk: -1 if vk in (0x10, 0xA0, 1, ord("Q")) else 0,
                                                           GetKeyboardLayout=lambda _t: 0x0409042A)), \
                patch.object(bft, "win32process", SimpleNamespace(GetWindowThreadProcessId=lambda _h: (5, 6))), \
                patch.object(bft, "win32gui", SimpleNamespace(GetForegroundWindow=lambda: 99)), \
                patch.object(bft, "leftover", lambda _s: ""), patch.object(bft.time, "perf_counter", iter([0.0, 0.5]).__next__):
            text = tab._input_diagnosis({"dispatch:513": 4})
        for word in ("chuột trái, Shift, 1 phím khác", "game không ở tiền cảnh", "WM_LBUTTONDOWN×1", "ký tự khác×3",
                     "đã chặn phím thật 4 lần", "game vẽ 20 khung hình/s", "chuột không cầm món"):
            self.assertIn(word, text)
        self.assertNotRegex(text, r"\bQ\b|99")


@unittest.skipUnless(shutil.which("node"), "cần Node.js để chạy agent JS")
class RealKeysTests(unittest.TestCase):
    """Chạy đúng mã hook trong Node với user32 giả."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            agent = Path(tmp, "agent.js")
            agent.write_text(virtual_hover.AGENT_SOURCE, encoding="utf-8")
            harness = Path(__file__).parent / "js" / "hover_agent_harness.js"
            done = subprocess.run(["node", str(harness), str(agent)], capture_output=True, text=True, encoding="utf-8", timeout=60)
        if done.returncode:
            raise AssertionError(done.stderr)
        cls.out = json.loads(done.stdout)

    def test_real_keys_and_buttons_are_hidden_only_while_faking(self):
        real = {"GetAsyncKeyState": 0x8000, "GetKeyState": 0xFF80}
        self.assertEqual(set(self.out["before"].values()), set(real.values()))
        self.assertEqual(set(self.out["faking"].values()), {0})
        self.assertEqual(len(self.out["faking"]), 14)  # Shift, Ctrl, Alt, ba nút chuột, một phím chữ; hai hàm.
        self.assertEqual(self.out["cleared"], self.out["before"])
        self.assertEqual(self.out["expired"], self.out["before"])
        self.assertEqual(self.out["stats"]["realKeyHits"], 14)
        self.assertEqual(self.out["stats"]["errors"], 0)

    def test_tool_keys_still_reach_the_game(self):
        self.assertTrue(all(value & 0x8000 for value in self.out["tool"].values()), self.out["tool"])

    def test_typed_characters_are_counted_by_kind_only(self):
        msgs = self.out["stats"]["msgs"]
        self.assertEqual({k: v for k, v in msgs.items() if k.startswith("char")}, {"char digit": 2, "char delete": 1, "char other": 1})


if __name__ == "__main__":
    unittest.main()
