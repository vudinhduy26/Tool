"""Bước mua tự phục hồi: chạy mua_hang.Purchase thật trên game giả có Shop J, hộp Mua và ô số lượng. Không gắn vào game nào."""
import random
import unittest

import layout_source as layout
from bag_cursorless import WM_LBUTTONDOWN, WM_LBUTTONUP
from fast_destroy import Stopped
from gia_lap_nhip import item, play
from mua_hang import NotBought, Unconfirmed


def attempt(game, tab, **kw):
    """Mua một lần; trả (kết quả hoặc lỗi)."""
    try:
        return tab._buy_recovering(lambda: (game.used, 130), **kw)
    except (NotBought, Unconfirmed, Stopped) as exc:
        return exc


def buy(setup=lambda game, tab: None, **kw):
    """Một lần mua 100 món từ túi trống. Trả game, thêm `result` và `text`."""
    def body(game, tab):
        game.result = attempt(game, tab, **kw)
    game = play([], shop=True, batch=True, setup=setup, body=body)
    game.text = "\n".join(game.log)
    return game


def shop(**changes):
    def setup(game, _tab):
        for name, value in changes.items():
            setattr(game.shop, name, value)
    return setup


def once(*faults):
    """Game bỏ qua các việc này, mỗi mục (việc, lần thứ mấy) một lần."""
    def setup(game, _tab):
        count = {}

        def on(what):
            count[what] = count.get(what, 0) + 1
            return (what, count[what]) in faults
        game.shop.on = on
    return setup


def when(ready, act):
    """Làm act(game, tab) một lần khi ready(game) đúng, giữa lúc tool đang làm."""
    def setup(game, tab):
        done = []
        pump = game.pump

        def frame():
            pump()
            if not done and ready(game):
                done.append(1)
                act(game, tab)
        game.clock.on_frame = frame
    return setup


def holding(game):
    down, up = (game.dispatched.get(f"dispatch:{m}", 0) for m in (WM_LBUTTONDOWN, WM_LBUTTONUP))
    return down > up


class PurchaseTests(unittest.TestCase):
    def bought(self, game):
        self.assertEqual(game.result, (100, 130), f"{game.result}\n{game.text}")
        self.assertEqual(game.shop.orders, ["100"])
        self.assertIsNone(game.shop.popup)
        return game

    def refused(self, game, kind, why, orders=()):
        self.assertIsInstance(game.result, kind, game.text)
        self.assertIn(why, str(game.result))
        self.assertEqual(game.shop.orders, list(orders))
        return game

    def test_plain_purchase(self):
        game = self.bought(buy())
        self.assertLess(game.seconds, 6)
        for word in ("Vòng 1/3", "đúng tên món", "Ô số lượng đã đúng 100", "bấm Mua một lần", "'Dùng' tăng đúng 100"):
            self.assertIn(word, game.text)

    def test_lost_keys_are_sent_again(self):
        """Mất phím bất kỳ: xóa, từng chữ số, kể cả nhiều phím."""
        for faults in ([("phím", 1)], [("phím", 2)], [("phím", 3)], [("phím", 4)], [("phím", 2), ("ký tự", 1)],
                       [("phím", n) for n in range(1, 4)]):
            with self.subTest(faults=faults):
                self.bought(buy(once(*faults)))

    def test_digit_keys_that_become_other_characters(self):
        """Log 25/12 12:29: game nhận đủ phím số mà ô vẫn trống. Shift thật đang giữ thì phím số ra ký tự khác."""
        game = self.bought(buy(shop(shift=True)))
        self.assertEqual(game.text.count("không ra chữ số"), 1)
        self.assertIn("gửi lại bằng ký tự", game.text)
        self.assertIn("Chẩn đoán", game.text)

    def test_box_that_never_takes_input_closes_the_popup_and_gives_up(self):
        game = self.refused(buy(lambda game, _tab: setattr(game.shop, "on", lambda what: what in ("phím", "ký tự"))),
                            NotBought, "CHƯA bấm Mua")
        self.assertEqual(game.text.count("chưa xong"), 3)
        self.assertIsNone(game.shop.popup)

    def test_focus_lost_while_typing(self):
        for text in ("", "1", "10"):
            with self.subTest(text=text):
                self.bought(buy(when(lambda g: g.shop.focus and g.shop.text == text and g.shop.popup,
                                     lambda g, _t: setattr(g.shop, "focus", False))))
        self.bought(buy(once(("tiêu điểm", 1), ("tiêu điểm", 2))))

    def test_wrong_number_is_cleared_before_typing_again(self):
        for text, wrong in (("1", "7"), ("10", "1000"), ("10", "15"), ("100", "10")):
            with self.subTest(wrong=wrong):
                def spoil(game, _tab):
                    game.shop.text, game.shop.caret = wrong, len(wrong)
                self.bought(buy(when(lambda g: g.shop.focus and g.shop.text == text, spoil)))

    def test_number_that_changes_right_before_the_click_is_not_bought(self):
        """Ô đổi số khi chuột đã ở nút Mua: phải thấy và làm lại."""
        def spoil(game, _tab):
            game.shop.text, game.shop.caret = "1000", 4
        game = self.bought(buy(when(lambda g: g.shop.text == "100" and g.shop.at(layout.CONFIRM), spoil)))
        self.assertIn("ngay trước khi bấm Mua", game.text)

    def test_number_that_changes_while_the_button_is_down_is_not_bought(self):
        def spoil(game, _tab):
            game.shop.text, game.shop.caret = "10", 2
        game = self.refused(buy(when(lambda g: g.shop.at(layout.CONFIRM) and holding(g), spoil)),
                            Unconfirmed, "KHÔNG bấm Mua lần hai")
        self.assertIn("nhả chuột ngoài nút", game.text)

    def test_popup_closed_midway_starts_over(self):
        for text in ("1", "10", "100"):
            with self.subTest(text=text):
                game = self.bought(buy(when(lambda g: g.shop.popup and g.shop.focus and g.shop.text == text,
                                            lambda g, _t: g.shop.close())))
                self.assertIn("Vòng 2/3", game.text)

    def test_popup_swapped_for_another_one_is_not_used(self):
        def swap(game, _tab):
            game.shop.open(5)
            game.shop.text = "100"
        game = self.bought(buy(when(lambda g: g.shop.text == "100" and g.shop.at(layout.CONFIRM), swap)))
        self.assertIn("Vòng 2/3", game.text)
        self.assertEqual(game.shop.row, 2)

    def test_leftover_popup_is_closed_first(self):
        game = self.bought(buy(lambda game, _tab: game.shop.open(5)))
        self.assertIn("Hộp Mua còn mở từ trước", game.text)
        self.assertEqual(game.shop.row, 2)

    def test_popup_of_another_item_is_never_bought(self):
        self.refused(buy(shop(wrong_name=True)), NotBought, "tên món khác")

    def test_popup_that_does_not_open_is_tried_again(self):
        self.bought(buy(once(("mở", 1), ("mở", 2))))
        self.refused(buy(once(("mở", 1), ("mở", 2), ("mở", 3))), NotBought, "hộp Mua không hiện")

    def test_items_that_arrive_late_never_cause_a_second_click(self):
        for late in (3.0, 9.0, 18.0):
            with self.subTest(late=late):
                self.bought(buy(shop(arrive=late)))
        self.refused(buy(shop(arrive=30.0)), Unconfirmed, "KHÔNG bấm Mua lần hai", ["100"])

    def test_ignored_buy_click_and_short_delivery_stop_after_one_click(self):
        game = self.refused(buy(once(("mua", 1))), Unconfirmed, "Đã bấm Mua MỘT lần")
        self.assertEqual(game.text.count("bấm Mua một lần tại"), 1)
        self.refused(buy(shop(lost=1)), Unconfirmed, "'Dùng' là 99/130, cần 100", ["100"])
        self.refused(buy(shop(money=False)), Unconfirmed, "Game_NoMoney", ["100"])

    def test_shop_must_be_open_and_the_bag_must_have_room(self):
        def closed(game, _tab):
            game.scene.shop["layer"] = game.scene.shop_list["layer"] = False
        self.refused(buy(closed), NotBought, "Shop J không mở")

        def by_key(game, tab):
            closed(game, tab)
            tab.config.buy_toggle_j = True
        game = self.bought(buy(by_key))
        self.assertFalse(game.scene.shop["layer"])  # Tool mở thì tool đóng.

        def full(game, _tab):
            game.bag[:40] = [("món", n, item(n), None) for n in range(40)]
            game.used = 40
        self.refused(buy(full), NotBought, "chỉ còn 90 ô trống")

    def test_question_box_or_held_item_stops_before_anything(self):
        self.refused(buy(lambda game, _tab: setattr(game, "box", "Game_NoMoney")), NotBought, "Game_NoMoney")
        self.refused(buy(lambda game, _tab: setattr(game, "held", 3)), NotBought, "đang cầm món")

    def test_dry_run_types_and_closes_without_buying(self):
        game = buy(confirm=False)
        self.assertEqual((game.result, game.shop.orders, game.shop.popup), (None, [], None))
        self.assertIn("Ô số lượng đã đúng 100", game.text)

    def test_hidden_window_is_waited_for_at_any_step(self):
        """Thu nhỏ 5 s ở từng thời điểm trong lúc mua: vẫn mua đúng một lần. Đúng lúc đang nhấn nút Mua thì bỏ cú bấm và báo."""
        total, cancelled = buy().seconds, []
        for part in range(1, 12):
            with self.subTest(part=part):
                def hide(game, _tab):
                    at = game.clock.now + total * part / 12
                    game.later(at - game.clock.now, lambda: (setattr(game, "shown", False),
                                                            game.later(5.0, lambda: setattr(game, "shown", True))))
                game = buy(hide)
                if "nhả chuột ngoài nút" in game.text or "Lỗi trong lúc bấm Mua" in game.text:
                    self.refused(game, Unconfirmed, "KHÔNG bấm Mua lần hai")
                    cancelled.append(part)
                else:
                    self.bought(game)
                self.assertIn("Tool tạm dừng", game.text)
        self.assertLessEqual(len(cancelled), 1)

    def test_stop_key_at_any_moment(self):
        for part in range(1, 14):
            with self.subTest(part=part):
                game = buy(lambda game, tab: setattr(tab._stop_event, "at", game.clock.now + part * 0.3))
                self.assertLessEqual(len(game.shop.orders), 1)
                self.assertEqual("ĐÃ bấm Mua một lần" in game.text,
                                 isinstance(game.result, Stopped) and "bấm Mua một lần tại" in game.text)

    def test_hundred_purchases_in_a_row_with_random_faults(self):
        """Không lần nào mua sai số, không lần nào mua hai lần, dù kết thúc thế nào."""
        rng = random.Random(25122026)
        ends = {"xong": 0, NotBought: 0, Unconfirmed: 0}

        def trouble(game):
            """Một khung hình của game: đôi khi có chuyện."""
            s = game.shop
            if s.popup and rng.random() < 0.006:
                rng.choice([s.close, lambda: setattr(s, "focus", False), lambda: s.open(rng.randint(1, 10)),
                            lambda: s.char(rng.choice("0123456789")), lambda: s.char("\b"),
                            lambda: setattr(s, "shift", not s.shift)])()
            if game.shown and rng.random() < 0.001:
                game.shown = False
                game.later(rng.uniform(0.2, 4), lambda: setattr(game, "shown", True))

        def body(game, tab):
            s, pump = game.shop, game.pump
            game.clock.on_frame = lambda: (pump(), trouble(game))
            for _number in range(100):
                game.bag[:], game.events[:], game.shown, game.box = [None] * 130, [], True, None
                game.frame()
                s.orders.clear()
                s.shift, s.arrive = rng.random() < 0.2, rng.choice([0.2, 1.0, 6.0, 15.0])
                s.on = lambda what: rng.random() < (0.01 if what == "mua" else 0.06)
                result = attempt(game, tab)
                self.assertIn(s.orders, ([], ["100"]), "\n".join(game.log[-40:]))
                if isinstance(result, tuple):
                    self.assertEqual((result, s.orders, game.used), ((100, 130), ["100"], 100))
                    ends["xong"] += 1
                else:
                    ends[type(result)] += 1
                    if isinstance(result, NotBought) and "Đồ đã về đủ" not in str(result):
                        self.assertEqual(s.orders, [], result)
        play([], shop=True, batch=True, body=body, limit=1e9)
        self.assertEqual(sum(ends.values()), 100)
        self.assertGreater(ends["xong"], 90, ends)


if __name__ == "__main__":
    unittest.main()
