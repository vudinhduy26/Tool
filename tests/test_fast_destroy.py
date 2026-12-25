"""Hủy nhanh theo tín hiệu game: chạy nguyên vòng F7 trên game giả có độ trễ (gia_lap_nhip.py). Không gắn vào game nào."""
import unittest

import bag_filter_tab as bft
import fast_destroy
from bag_config import BagFilterConfig
from gia_lap_nhip import NAME, PACK, item, play

BAD = [item(n) for n in range(6)]
MIXED = [item(0), item(1, good=True), item(2), item(3), item(4, good=True), item(5)]
BIG = [item(n, good=n % 13 == 5) for n in range(60)]


def numbers(items, good):
    return [n for n, text in enumerate(items) if ("Lực Đạo + 5" in text) is good]


class FastDestroyTests(unittest.TestCase):
    def check(self, game, items, *, finished=True):
        """Bất kể chuyện gì xảy ra: món đạt không bị hủy, không món nào mất ngoài lệnh hủy."""
        gone = [n for n, _text in game.destroyed]
        self.assertFalse(set(gone) & set(numbers(items, True)), "hủy nhầm món đạt")
        self.assertEqual(game.restored, [], "bấm vào ô tạm")
        self.assertEqual(len(gone), len(set(gone)))
        left = {c[1] for c in game.bag if c and c[0] == "món"} | {c[1] for c in game.vault if c}
        self.assertEqual(left | set(gone), set(range(len(items))))
        if finished:
            self.assertIn("Đã lọc xong", game.reason, "\n".join(game.log[-15:]))
            self.assertEqual(sorted(gone), numbers(items, False))
            self.assertEqual(sorted(c[1] for c in game.vault if c), numbers(items, True))
            self.assertIsNone(game.held)
        return game

    def stops(self, game, items, why):
        self.check(game, items, finished=False)
        self.assertIn(why, game.reason)
        self.assertIn("Đã DỪNG an toàn", game.reason)
        return game

    def test_reads_moves_destroys_and_sorts_everything(self):
        game = self.check(play(BIG), BIG)
        text = "\n".join(game.log)
        self.assertIn("[Tốc độ] Hủy nhanh", text)
        self.assertNotIn("tốc độ cũ 1", text)
        for word in ("kiểm lại", "nhấc món", "hộp hỏi", "Enter", "chờ món vừa hủy biến mất", "sắp xếp và đếm lại"):
            self.assertIn(word, text)

    def test_works_whether_or_not_the_item_leaves_the_mouse_when_the_box_opens(self):
        """Lỗi thật 25/12 10:07: game bỏ món khỏi chuột lúc mở hộp hỏi, bản 4510c81 đòi còn cầm nên dừng ở món đầu."""
        for keep_held in (False, True):
            for delays in ({}, {"box": 0.6, "close": 0.6}, {"box": 3.12}, {"close": 4.0}):
                with self.subTest(keep_held=keep_held, delays=delays):
                    game = self.check(play(MIXED, keep_held=keep_held, delays=delays), MIXED)
                    self.assertGreaterEqual(game.enters, 4)

    def refuses_enter(self, why, **changes):
        def setup(game, _tab):
            for name, value in changes.items():
                setattr(game, name, value)
        game = self.stops(play(BAD, setup=setup), BAD, why)
        self.assertEqual((game.enters, game.destroyed), (0, []))
        return game

    def test_box_that_asks_about_another_item_never_gets_enter(self):
        text = f"Xác nhận tiêu hủy {NAME} không?"
        for wrong in ({"slot": 1, "pack": PACK, "text": text}, {"slot": 0, "pack": PACK + 1, "text": text}):
            with self.subTest(wrong=wrong):
                self.refuses_enter("đang hỏi về món khác", asked_as=wrong)
        self.refuses_enter("khác tên món đã đọc", asked_name="Kim Giao Chi Thúc-Ngoại")
        for broken in ({"error": "x"}, {"slot": -1, "pack": PACK, "text": text}):
            self.refuses_enter("không đọc được hộp hỏi hủy đang hỏi về ô nào", asked_as=broken)

    def test_box_without_readable_text_still_needs_the_right_slot(self):
        game = play(BAD[:1], setup=lambda game, _tab: setattr(game, "asked_as", {"slot": 0, "pack": PACK, "text": ""}))
        self.check(game, BAD[:1])

    def test_many_kinds_of_items_in_a_row(self):
        """Tên lấy từ bảng vừa đọc của chính ô đó: Áo, Đầu, Tay, Quần, Bội, cả Ngoại và Nội, có và không có cấp cường hóa."""
        kinds = [f"{base}-{side}" for side in ("Ngoại", "Nội")
                 for base in ("Phạn Thiên Chi Áo", "Kim Giao Chi Đầu", "Bạch Hổ Chi Tay", "Huyền Vũ Chi Quần", "Lưu Vân Chi Bội")]
        shapes = (lambda n: (f"^a335ee{n}", f"^a335ee{n}"), lambda n: (f"^ff8000{n} ^00ff00+7", n),
                  lambda n: (n, f"^a335ee{n} (+12)"), lambda n: (f"  {n.replace(' ', '  ')}\n+3", n), lambda n: ("", n),
                  lambda n: (n, ""))
        items = [item(n, good=n % 7 == 3) for n in range(40)]
        names = {n: shapes[n % len(shapes)](kinds[n % len(kinds)]) for n in range(len(items))}
        game = self.check(play(items, setup=lambda game, _tab: game.names.update(names)), items)
        self.assertNotIn("Trước khi dừng", "\n".join(game.log))

    def test_names_differ_only_when_both_are_clearly_read(self):
        ask = "Xác nhận\nXác nhận tiêu hủy ^ff00ff{}^ffffff không?\nHủy".format
        for board, box, differs in (
                ("Kim Giao Chi Áo-Ngoại", ask("Kim Giao Chi Áo-Nội"), True),
                ("Kim Giao Chi Áo-Ngoại", ask("Kim Giao Chi Quần-Ngoại"), True),
                ("Kim Giao Chi Áo-Ngoại +7", ask("Kim Giao Chi Quần-Ngoại +7"), True),
                ("^ff00ffKim Giao  Chi Áo-Ngoại (+7)", ask("Kim Giao Chi Áo-Ngoại"), False),
                ("Kim Giao Chi Áo-Ngoại", ask("Kim Giao Chi Áo-Ngoại+10"), False),
                ("Không Động Chi Áo-Nội", ask("Không Động Chi Áo-Nội"), False),
                ("", ask("Kim Giao Chi Áo-Nội"), False), ("Kim Giao Chi Áo-Nội", "", False),
                ("Kim Giao Chi Áo-Nội", "Xác nhận\nHủy", False), ("Kim Giao Chi Áo-Nội", ask(""), False)):
            with self.subTest(board=board, box=box):
                self.assertIs(fast_destroy._name_differs(board, box), differs)

    def test_second_enter_checks_the_box_again(self):
        """Enter đầu bị bỏ qua, rồi hộp đổi sang hỏi món khác: không được bấm Enter lần hai."""
        def setup(game, _tab):
            enter = game.enter

            def first():
                enter()
                game.asked_as = {"slot": 3, "pack": PACK, "text": ""}
            game.enter = first
        game = self.stops(play(BAD, faults=[("enter", 1)], setup=setup), BAD, "đang hỏi về món khác")
        self.assertEqual((game.enters, game.destroyed), (1, []))

    def test_each_reason_to_stop_has_its_own_message_and_the_log_shows_the_last_looks(self):
        def close_before_enter(game, tab):
            seen = []
            wait = tab._wait_real_cursor_off_game

            def away():
                if game.box and not seen:
                    seen.append(1)
                    game.box = None
                    game.clock.sleep(0.2)
                return wait()
            tab._wait_real_cursor_off_game = away
        game = self.stops(play(BAD, setup=close_before_enter), BAD, "đã đóng trước khi tool bấm Enter")
        self.assertEqual(game.enters, 0)
        text = "\n".join(line for line in game.log if "Trước khi dừng" in line)
        self.assertRegex(text, r"sau 'bấm nút Hủy lần 1' \d+ .*hộp hỏi Game_DropItem; chuột không cầm món; .*\(0, 2\), "
                               "chữ: Xác nhận tiêu hủy Phạn Thiên Chi Thúc-Ngoại không\\?")
        self.assertIn("cầm món của ô #1 Túi B (số ô, túi: (0, 2))", text)

        def drop_without_box(game, _tab):
            game.ask = lambda: setattr(game, "held", None)
        game = self.stops(play(BAD, setup=drop_without_box), BAD, "chuột hết cầm món của ô #1 Túi B mà không thấy hộp hỏi")
        self.assertEqual(game.enters, 0)

        def lift_another(game, _tab):
            def ask():
                game.box, game.asked, game.held = game.box_name, 0, 4
            game.ask = ask
        game = self.stops(play(BAD, setup=lift_another), BAD, "đang cầm món của ô #5")
        self.assertEqual(game.enters, 0)

    def test_leftover_box_or_item_is_reported_before_anything_is_touched(self):
        for fast in (True, False):
            for left, why in ((dict(box="Game_DropItem", asked=0), "Xác nhận tiêu hủy Phạn Thiên Chi Thúc-Ngoại không?"),
                              (dict(held=2), "còn cầm món của ô #3 Túi B")):
                with self.subTest(fast=fast, left=left):
                    posted = []

                    def setup(game, _tab):
                        for name, value in left.items():
                            setattr(game, name, value)
                        game.post = lambda *message: posted.append(message)
                    game = play(BAD, fast=fast, setup=setup)
                    self.assertIn(why, game.reason)
                    self.assertIn("Tool chưa rê, chưa bấm gì", game.reason)
                    self.assertEqual((posted, game.destroyed), ([], []))
                    self.assertLess(game.seconds, 3)

    def test_hundred_items_take_about_two_minutes_in_the_model(self):
        items = [item(n) for n in range(100)]
        old, new = play(items, fast=False), play(items)
        self.check(old, items)
        self.check(new, items)
        self.assertGreater(old.seconds, 240)  # Log chủ 25/12: 273 s.
        self.assertLess(new.seconds, 135)
        self.assertIn("tốc độ cũ", "\n".join(old.log))

    def test_slow_question_box_is_waited_for(self):
        for box, close in ((0.6, 0.0), (2.5, 2.5), (4.0, 0.0), (0.0, 4.0)):
            with self.subTest(box=box, close=close):
                self.check(play(MIXED, delays={"box": box, "close": close}), MIXED)

    def test_question_box_that_never_comes_stops_without_enter(self):
        game = self.stops(play(BAD, faults=[("hộp", 2), ("hộp", 3)]), BAD, "hộp hỏi hủy món không hiện")
        self.assertEqual(game.enters, 1)
        self.assertIn("dính món của ô #2", "\n".join(game.log))

    def test_missed_clicks_and_enter_are_repeated_only_for_the_same_item(self):
        for fault in (("nhấc", 3), ("hộp", 2), ("enter", 2)):
            with self.subTest(fault=fault):
                self.check(play(MIXED, faults=[fault]), MIXED)

    def test_item_that_cannot_be_lifted_stops(self):
        """Trượt vài lần thì tự bấm lại; không bao giờ nhấc được thì để lại, thử các lượt sau rồi mới dừng."""
        self.check(play(BAD, faults=[("nhấc", 2), ("nhấc", 3)]), BAD)
        self.check(play(BAD, faults=[("nhấc", n) for n in range(2, 6)]), BAD)
        game = self.check(play(BAD, faults=[("nhấc", n) for n in range(2, 999)]), BAD, finished=False)
        self.assertIn("không còn món nào làm được", game.reason)
        self.assertIn("game không cho nhấc món sau 4 lần bấm", game.reason)
        self.assertEqual((len(game.destroyed), game.held), (1, None))

    def test_item_lifted_late_is_waited_for(self):
        for held in (0.8, 2.5, 3.6):
            with self.subTest(held=held):
                self.check(play(BAD, delays={"held": held}), BAD)

    def test_good_item_lifted_late_is_never_destroyed(self):
        game = self.check(play(MIXED, delays={"held": 0.8}), MIXED, finished=False)
        self.assertIn("LÀ ĐỒ NGON nhưng chưa chuyển được", game.reason)

    def test_other_question_box_stops(self):
        game = self.stops(play(BAD, setup=lambda game, _tab: setattr(game, "box_name", "Game_BindDrop")), BAD, "Game_BindDrop")
        self.assertEqual((game.enters, game.destroyed), (0, []))

    def test_previous_items_table_is_never_used(self):
        for stale in (0.2, 0.9, 2.6):
            with self.subTest(stale=stale):
                self.check(play(BIG, stale=stale), BIG)

    def test_slow_sort_is_waited_for(self):
        for sort in (0.8, 2.5, 6.0):
            with self.subTest(sort=sort):
                self.check(play(BIG, delays={"sort": sort}), BIG)
        game = play(BIG, delays={"sort": 25.0})  # Quá giới hạn: có thể dừng, nhưng không được hủy nhầm.
        self.check(game, BIG, finished=False)

    def test_item_changed_after_reading_is_not_destroyed(self):
        """Sắp xếp trễ đổi món trong ô ngay sau khi đọc: bảng game đã khác nên phải rê đọc lại."""
        items = [item(0), item(1), item(2, good=True), item(3)]

        def swap(game, tab):
            read = tab._evaluate_tooltip_lines
            done = []

            def evaluate(lines):
                if "Lực Đạo + 101" in lines and not done:
                    done.append(1)
                    game.bag[1], game.bag[2] = game.bag[2], game.bag[1]
                    game.panel_now = game.cell_at, game.bag[1][2]
                    game.records.append({"out": game.bag[1][2]})
                return read(lines)
            tab._evaluate_tooltip_lines = evaluate
        game = self.check(play(items, setup=swap), items)
        self.assertIn("chưa nhấc được đúng món vừa đọc", "\n".join(game.log))

    def test_ignored_destroy_goes_back_to_the_old_speed(self):
        game = self.check(play(BIG, faults=[("hủy", 4)]), BIG)
        text = "\n".join(game.log)
        self.assertIn("về tốc độ cũ cho phần còn lại", text)
        self.assertIn("hủy: tốc độ cũ", text)

    def test_second_click_on_destroy_is_skipped_when_the_box_comes_late(self):
        for box in (3.05, 3.12, 3.2, 3.3):
            with self.subTest(box=box):
                game = self.check(play(BAD, delays={"box": box}), BAD)
                self.assertEqual(game.enters, len(BAD))

    def test_stop_key_at_any_moment_sends_nothing_more(self):
        shots = []
        play(MIXED, setup=lambda game, _tab: setattr(game, "on_event", shots.append))
        self.assertGreater(len(shots), 60)
        for at in range(1, len(shots), 7):
            count, sent = [], []

            def setup(game, tab):
                post = game.post

                def stop(_name):
                    count.append(1)
                    if len(count) == at:
                        tab._stop_event.set()
                        sent.append(game.enters + len([m for m in game.queue if m[0] == 0x100]))
                game.on_event, game.post = stop, post
            game = play(MIXED, setup=setup)
            self.check(game, MIXED, finished=False)
            self.assertEqual(game.enters, sent[0], f"Enter sau khi dừng, lần hỏi {at}")

    def test_real_mouse_over_the_game_pauses_between_steps(self):
        def setup(game, tab):
            begin, end = game.clock.now + 5.0, game.clock.now + 11.0
            tab._real_cursor_on_game = lambda: begin <= game.clock.now < end
            tab.enters_paused = []
            enter = game.enter
            game.enter = lambda: (tab.enters_paused.append(begin + 0.2 <= game.clock.now < end), enter())
        game = self.check(play(MIXED, setup=setup), MIXED)
        self.assertIn("Chuột thật đang nằm trên cửa sổ game", "\n".join(game.log))
        self.assertFalse(any(game.tab.enters_paused))

    def test_covered_or_moved_button_stops(self):
        def move(game, _tab):
            game.on_event = lambda _n: game.destroyed and game.held is not None and game.scene.bag["pos"][0] == start[0] and game.scene.move(
                game.scene.bag, -30, 0)
            start = game.scene.bag["pos"][:]
        self.stops(play(BAD, setup=move), BAD, "đã dời")

    def test_pending_destroys_of_another_game_are_not_used(self):
        record = {"slots": [0], "expected": 0, "count": 1, "at": 1000.0, "page_mode": "sort"}
        game = self.check(play(BAD, setup=lambda _g, tab: tab._pending_by_pid.update({12: record})), BAD)
        self.assertEqual(game.tab._pending_by_pid, {12: record, 777: None})
        self.assertNotIn("Lần chạy trước", "\n".join(game.log))

    def test_speed_choice_and_requirements(self):
        self.assertTrue(BagFilterConfig().fast_destroy)
        tab = bft.BagFilterTab.__new__(bft.BagFilterTab)
        tab._layout = tab._cursorless = object()
        good = dict(no_mouse_mode=True, frida_text_mode=True, frida_layout_mode=True, destroy_order="item_then_btn")
        for change, ok in (({}, True), ({"fast_destroy": False}, False), ({"no_mouse_mode": False}, False),
                           ({"frida_layout_mode": False}, False), ({"destroy_order": "btn_then_item"}, False),
                           ({"destroy_press_enter": False}, False), ({"destroy_confirm_point": (0.1, 0.1)}, False)):
            tab.config = BagFilterConfig(**{**good, **change})
            self.assertEqual(tab._fast_problem() == "", ok, change)

    def test_scan_only_never_reaches_a_click(self):
        tab = bft.BagFilterTab.__new__(bft.BagFilterTab)
        tab.config = BagFilterConfig(scan_only=True)
        with self.assertRaises(bft.ScanOnlyBlocked):
            tab._fast_destroy_slot(0, 1, 1, ["x"])


if __name__ == "__main__":
    unittest.main()
