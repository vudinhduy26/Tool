"""Game khựng: cửa sổ vẫn hiện mà không vẽ khung hình nào (25/12 16:02 và 16:10). Chạy trên game giả, không gắn vào game nào."""
import os
import unittest
from unittest.mock import patch

import bag_filter_tab as bft
import layout_source as layout
import tai_may
import test_fast_destroy as fast
import test_mua_hang as mua
from bag_cursorless import VK_RETURN, WM_KEYDOWN, WM_LBUTTONUP, WM_MOUSEMOVE
from fast_destroy import Item
from gia_lap_nhip import PACK, play
from mua_hang import Unconfirmed

BAD, MIXED = fast.BAD, fast.MIXED
OVER = "không vẽ khung hình nào dù cửa sổ không thu nhỏ"


def on_post(ready, act):
    """Làm act(game) một lần, ngay khi tool vừa gửi thông điệp mà ready(game, message, wparam) đúng: game chưa kịp nhận nó."""
    def setup(game, _tab):
        post, done = game.post, []

        def posted(hwnd, message, wparam, lparam):
            post(hwnd, message, wparam, lparam)
            if not done and ready(game, message, wparam):
                done.append(1)
                act(game)
        game.post = posted
    return setup


def lifting(game, message, _w):
    return message == WM_LBUTTONUP and any(f.contains(game.point) for (kind, _i), f in game.cells.items() if kind == "bag")


def destroying(game, message, _w):
    return message == WM_LBUTTONUP and game.buttons["hủy"].contains(game.point)


def storing(game, message, _w):
    return message == WM_LBUTTONUP and any(f.contains(game.point) for (kind, _i), f in game.cells.items() if kind == "keep")


def entering(_game, message, wparam):
    return message == WM_KEYDOWN and wparam == VK_RETURN


def stall(seconds):
    return lambda game: game.stall(seconds)


def counted(setup):
    """Đếm số lần bấm nút Hủy và số Enter tool đã gửi."""
    def both(game, tab):
        setup(game, tab)
        post, game.presses, game.keys = game.post, 0, 0

        def posted(hwnd, message, wparam, lparam):
            game.presses += destroying(game, message, wparam)
            game.keys += entering(game, message, wparam)
            post(hwnd, message, wparam, lparam)
        game.post = posted
    return both


class StallTests(unittest.TestCase):
    check = fast.FastDestroyTests.check

    def run_f7(self, items, setup, **kw):
        game = play(items, setup=counted(setup), **{"batch": True, **kw})
        game.text = "\n".join(game.log)
        return game

    def test_short_stall_at_each_step_goes_on_without_pressing_twice(self):
        steps = {"nhấc món": lifting, "nút Hủy": destroying, "Enter": entering}
        for batch in (True, False):
            for name, ready in steps.items():
                for seconds in (0.7, 2.5, 12.0):
                    with self.subTest(batch=batch, step=name, seconds=seconds):
                        game = self.check(self.run_f7(BAD, on_post(ready, stall(seconds)), batch=batch), BAD)
                        self.assertEqual((game.presses, game.keys, game.enters), (len(BAD),) * 3, game.text)
                        self.assertEqual("Game vẽ lại sau khi khựng" in game.text, seconds > 1)

    def test_stall_while_storing_a_good_item(self):
        for seconds in (2.5, 12.0):
            with self.subTest(seconds=seconds):
                game = self.check(self.run_f7(MIXED, on_post(storing, stall(seconds))), MIXED)
                self.assertIn("Game vẽ lại sau khi khựng", game.text)

    def test_stall_at_any_moment(self):
        """Khựng 4 s ở từng thời điểm, gồm lúc đọc túi, sắp xếp, đọc 'Dùng', cất món."""
        for batch in (True, False):
            total = play(MIXED, batch=batch).seconds
            for part in range(20):
                with self.subTest(batch=batch, part=part):
                    game = self.run_f7(MIXED, lambda game, _tab: game.later(total * (part + .5) / 21, lambda: game.stall(4.0)),
                                       batch=batch)
                    self.check(game, MIXED)
                    self.assertEqual((game.presses, game.keys), (4, 4), game.text)

    def test_machine_that_keeps_stalling(self):
        def setup(game, _tab):
            def again():
                game.stall(1.6)
                game.later(4.3, again)
            game.later(1.0, again)
        for batch in (True, False):
            with self.subTest(batch=batch):
                self.check(self.run_f7(MIXED, setup, batch=batch), MIXED)

    def test_box_that_asks_about_another_item_after_the_stall_stops(self):
        for change in ({"slot": 3, "pack": PACK, "text": "Xác nhận tiêu hủy món nào đó không?"},
                       {"slot": 0, "pack": PACK + 1, "text": ""}):
            with self.subTest(change=change):
                def act(game, change=change):
                    game.asked_as = change
                    game.stall(3.0)
                game = self.check(self.run_f7(BAD, on_post(destroying, act)), BAD, finished=False)
                self.assertIn("hộp hỏi hủy đang hỏi về món khác", game.reason)
                self.assertEqual((game.keys, game.destroyed), (0, []))

    def test_item_that_fell_off_during_the_stall_is_done_again(self):
        """Người dùng bấm chuột phải trong game đúng lúc khựng, sau khi nhấc và trước khi bấm nút Hủy."""
        moving = lambda game, message, wparam: message == WM_MOUSEMOVE and not wparam and game.held is not None
        drop = on_post(moving, lambda game: (game.stall(3.0), game.later(3.0, lambda: setattr(game, "held", None))))
        game = self.check(self.run_f7(BAD, drop), BAD)
        self.assertIn("món rời chuột khi tool chưa bấm gì", game.text)
        self.assertEqual((game.presses, game.keys), (len(BAD),) * 2)

    def test_stall_over_the_limit_stops_and_says_so(self):
        for name, ready in {"nhấc": lifting, "hủy": destroying, "enter": entering}.items():
            with self.subTest(step=name):
                sent = []

                def act(game):
                    game.stall(200.0)
                    sent.append((game.presses + (name == "hủy"), game.keys + (name == "enter")))
                game = self.run_f7(BAD, on_post(ready, act))
                self.assertIn(OVER, game.reason)
                self.assertNotIn("thu nhỏ,", game.reason)
                self.assertLess(game.seconds, bft.STALL_MAX_S + 25)
                self.assertLessEqual(game.presses, 1)
                self.assertLessEqual(game.keys, 1)
                self.assertEqual(game.destroyed, [])

    def test_window_minimized_during_the_stall_is_waited_for_as_hidden(self):
        def act(game):
            game.stall(3.0)
            game.shown = False
            game.later(6.0, lambda: setattr(game, "shown", True))
        game = self.check(self.run_f7(BAD, on_post(destroying, act)), BAD)
        self.assertIn("thu nhỏ. Tool tạm dừng", game.text)
        self.assertEqual((game.presses, game.keys), (len(BAD),) * 2)

    def test_stop_key_during_the_stall(self):
        def setup(game, tab):
            on_post(destroying, lambda g: (g.stall(20.0), setattr(tab._stop_event, "at", g.clock.now + 5)))(game, tab)
        game = self.check(self.run_f7(BAD, setup), BAD, finished=False)
        self.assertEqual((game.presses, game.keys), (1, 0))
        self.assertLess(game.seconds, 15)

    def test_only_a_silent_game_counts_as_stalled(self):
        """Lỗi khác của bộ tìm khung vẫn dừng ngay, và lỗi khựng kèm số đo CPU."""
        with patch.object(layout, "verify"):
            reader = layout.LayoutReader(None, os.getpid(), 1, digest="x", pos=mua.play([], body=lambda *_a: None).scene.pos)
            for error, kind in (("idle", layout.GameStalled), ("nogame", layout.StopProbe), ("read", layout.StopProbe)):
                reader._api = type("Api", (), {"snapshot": staticmethod(lambda *_a, e=error: {"error": e})})
                with self.subTest(error=error), self.assertRaises(layout.StopProbe) as caught:
                    reader.snapshot()
                self.assertIs(type(caught.exception), kind)


class BuyingTests(unittest.TestCase):
    bought, refused = mua.PurchaseTests.bought, mua.PurchaseTests.refused

    def test_stall_at_any_moment_buys_exactly_once(self):
        total, cancelled = mua.buy().seconds, []
        for seconds in (1.5, 6.0):
            for part in range(1, 24):
                with self.subTest(seconds=seconds, part=part):
                    game = mua.buy(lambda game, _tab: game.later(total * part / 24, lambda: game.stall(seconds)))
                    if isinstance(game.result, Unconfirmed):
                        self.refused(game, Unconfirmed, "KHÔNG bấm Mua lần hai")
                        self.assertIn("nhả chuột ngoài nút", game.text + "nhả chuột ngoài nút" * ("Lỗi trong lúc" in game.text))
                        cancelled.append(part)
                    else:
                        self.bought(game)
        self.assertLessEqual(len(cancelled), 2)

    def test_stall_right_after_the_buy_click(self):
        pressed = lambda game, message, _w: message == WM_LBUTTONUP and game.shop.popup and game.shop.at(layout.CONFIRM)
        for seconds in (3.0, 15.0, 25.0):
            with self.subTest(seconds=seconds):
                self.bought(mua.buy(on_post(pressed, stall(seconds))))
        game = mua.buy(on_post(pressed, stall(300.0)))
        self.refused(game, Unconfirmed, "KHÔNG bấm Mua lần hai")
        self.assertIn(OVER, str(game.result))


class LeftInHandTests(unittest.TestCase):
    check = fast.FastDestroyTests.check

    def start(self, held, left, setup=lambda game, tab: None):
        def before(game, tab):
            game.held = held
            game.tab = tab
            if left is not None:
                target = layout.bag_cell(left)
                tab._left_by_pid[777] = target, Item(layout.cell_key(target), (left, PACK), "")
            setup(game, tab)
        game = play(BAD, batch=True, setup=before)
        game.text = "\n".join(game.log)
        return game

    def test_item_left_by_the_previous_run_is_put_back(self):
        game = self.check(self.start(3, 3), BAD)
        self.assertIn("Tool đã đặt món đang cầm về đúng ô #4", game.text)

    def test_anything_else_is_left_alone(self):
        def box(game, _tab):
            game.box, game.asked = "Game_DropItem", 3
        for name, game in {"món khác": self.start(2, 3), "không phải tool nhấc": self.start(3, None),
                           "còn hộp hỏi": self.start(None, 3, box)}.items():
            with self.subTest(name=name):
                self.check(game, BAD, finished=False)
                self.assertIn("Tool chưa rê, chưa bấm gì", game.reason)
                self.assertEqual((game.destroyed, game.enters), ([], 0))

    def test_only_the_item_the_tool_lifted_is_remembered(self):
        def stop_with_item(game, tab):
            mua.when(lambda g: g.held is not None, lambda _g, t: t._stop_event.set())(game, tab)
        game = play(BAD, batch=True, setup=stop_with_item)
        target, left = game.tab._left_by_pid[777]
        self.assertEqual((target, left.place), (layout.bag_cell(game.held), (game.held, PACK)))
        self.assertEqual(play(BAD, batch=True).tab._left_by_pid, {})


class LoadTests(unittest.TestCase):
    def test_describes_machine_and_game_load(self):
        a = tai_may.Load(10.0, 100.0, 200.0, 5.0)
        self.assertEqual(tai_may.describe(a, tai_may.Load(11.0, 101.2, 212.0, 5.25)),
                         "trong 1.0 s đó CPU cả máy 90%, game dùng 25% một nhân")
        self.assertEqual((tai_may.describe(a, None), tai_may.describe(a, a)), ("", ""))
        self.assertIsNotNone(tai_may.sample(os.getpid()))
        self.assertIsNone(tai_may.sample(0))


if __name__ == "__main__":
    unittest.main()
