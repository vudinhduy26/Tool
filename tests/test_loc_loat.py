"""Lọc loạt bằng bộ nhớ: chạy nguyên vòng F7 trên game giả có độ trễ. Không gắn vào game nào."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import bag_filter_tab as bft
import test_fast_destroy as fast
from bag_config import BagFilterConfig
from bag_memory import Unreadable
from gia_lap_nhip import item, play
from test_bag_frida_filter import desc

BAD, MIXED, BIG = fast.BAD, fast.MIXED, fast.BIG


def run(items, **kw):
    return text(play(items, batch=True, **kw))


def memory(**changes):
    """setup: đặt các thuộc tính của bộ nhớ giả."""
    def setup(game, _tab):
        for name, value in changes.items():
            setattr(game.memory, name, value)
    return setup


def both(*setups):
    return lambda game, tab: [setup(game, tab) for setup in setups]


def queue(quota, at=0):
    """Hàng đợi 7 món đang ở món thứ at + 1, mỗi món 'Giữ' quota."""
    def setup(_game, tab):
        c = tab.config
        c.target_good_per_item, c.current_shop_index, c.buy_qty_value = quota, at, 100
        c.shop_items = [SimpleNamespace(name=f"Món #{n}") for n in range(1, 8)]
    return setup


def text(game):
    game.text = "\n".join(game.log)
    return game


class BatchTests(unittest.TestCase):
    check, stops = fast.FastDestroyTests.check, fast.FastDestroyTests.stops

    def emptied(self, game, items):
        """Túi trống, mọi món rác đã hủy, mọi món đạt đã cất; dừng vì tắt Tự mua sau khi chuyển món."""
        self.check(game, items, finished=False)
        self.assertEqual(sorted(n for n, _t in game.destroyed), fast.numbers(items, False), game.reason)
        self.assertEqual(sorted(c[1] for c in game.vault if c), fast.numbers(items, True))
        self.assertIn("đang tắt Tự mua", game.reason)
        self.assertNotIn("Hủy nhanh đồ thừa", game.text)
        return game

    def fell_back(self, game, why):
        self.assertIn("Thôi dùng bộ nhớ, rê đọc từng món", game.text)
        self.assertIn(why, game.text)

    def test_moves_every_good_item_before_destroying_any(self):
        game = self.check(run(BIG), BIG)
        self.assertNotIn("Thôi dùng bộ nhớ", game.text)
        self.assertTrue(game.memory_closed)
        for part in range(1, 3):
            lines = [line for line in game.log if f"Lượt {part}]" in line or "NGON" in line]
            lines = lines[:next(i for i, line in enumerate(lines) if f"Lượt {part}] Thời gian: chụp lưới" in line)]
            moves = [i for i, line in enumerate(lines) if "Đã cất AN TOÀN" in line]
            kills = [i for i, line in enumerate(lines) if f"Lượt {part}]" in line and ": Hủy (" in line]
            self.assertTrue(moves and kills)
            self.assertLess(max(i for i in moves if i < max(kills)), min(k for k in kills if k > min(moves)))
        for word in ("chụp lưới", "đọc bộ nhớ và lọc", "rê đối chiếu", "cất", "hủy", "mỗi món"):
            self.assertIn(word, game.text)

    def test_only_new_kinds_and_good_items_are_hovered(self):
        game = self.check(run(BIG, setup=memory(kinds={7: 5, 9: 5, 45: 6})), BIG)
        # Ba loại món, mỗi loại rê món đầu (đều là món rác), cộng mọi món đạt.
        self.assertEqual(game.text.count("bộ nhớ khớp bảng thật"), 3 + len(fast.numbers(BIG, True)))

    def test_hundred_items_are_much_faster_than_hovering(self):
        items = [item(n) for n in range(100)]
        game = self.check(run(items), items)
        self.assertLess(game.seconds, 75)

    def test_base_lines_never_count_as_opts(self):
        """Bộ lọc đòi Sinh Lực và Nội Lực, mọi món chỉ có hai dòng đó ở phần gốc: không món nào đạt."""
        items = [desc([f"Lực Đạo + {100 + n}", "Thể Phách + 300", "Kháng Thổ+ 20%", f"Khí hải + {4000 + n}"],
                      "[Hoa Sơn]Hữu Phong+3") for n in range(5)]

        def setup(_game, tab):
            tab.config.rules = [bft.StatRule(name="Sinh Lực", min_value=1000), bft.StatRule(name="Nội Lực", min_value=1000)]
        game = run(items, setup=setup)
        self.assertEqual((len(game.destroyed), [c for c in game.vault if c]), (5, []))

    def test_any_mismatch_goes_back_to_hovering_before_anything_is_touched(self):
        wrong = {"trị": item(9), "kỹ năng": MIXED[0].replace("Hữu Phong", "Phong Tống"), "cấp": MIXED[0].replace("+3", "+2")}
        for what, text in wrong.items():
            with self.subTest(what):
                game = self.check(run(MIXED, setup=memory(wrong={0: text})), MIXED)
                self.fell_back(game, "ô #1 không khớp với bảng thật")
                self.assertNotIn("| bộ nhớ:", game.text)
        # Bộ nhớ nói món rác là đạt: rê xác nhận trước khi cất phát hiện ra.
        game = self.check(run(MIXED, setup=memory(wrong={3: item(3, good=True)})), MIXED)
        self.fell_back(game, "ô #4 không khớp với bảng thật")

        def other_name(game, _tab):
            made = game.memory.odd
            made[0] = lambda found: found._replace(name="Kim Giao Chi Thúc")
        self.fell_back(self.check(run(MIXED, setup=other_name), MIXED), "tên trong bộ nhớ 'Kim Giao Chi Thúc'")

    def test_unknown_skill_is_read_from_the_board_first(self):
        name = "[Hoa Sơn]Hữu Phong"
        game = self.check(run(MIXED, setup=memory(nameless={name})), MIXED)
        self.assertEqual(list(game.memory.learned.values()), [name])
        self.assertEqual(game.text.count("bộ nhớ khớp bảng thật"), 1 + 2)  # Món đầu để biết tên, và hai món đạt.
        self.assertNotIn("Thôi dùng bộ nhớ", game.text)
        wrong = {0: MIXED[0].replace("+3", "+2")}
        self.fell_back(self.check(run(MIXED, setup=memory(nameless={name}, wrong=wrong)), MIXED), "ô #1 không khớp")

    def test_doubtful_items_stay_in_the_bag(self):
        odd = {0: lambda found: found._replace(opts=found.opts[:3]), 2: lambda found: None,
               3: lambda found: found._replace(equip=False), 5: lambda found: found._replace(name="")}
        game = self.check(run(MIXED, setup=memory(odd=odd)), MIXED, finished=False)
        self.assertEqual(game.destroyed, [])
        self.assertEqual(sorted(c[1] for c in game.vault if c), [1, 4])
        self.assertIn("đều là món tool không chắc", game.reason)
        for why in ("có 3 OPT và 1 kỹ năng", "bộ OPT sai dạng", "không phải trang bị", "không đọc được tên món"):
            self.assertIn(why, game.text)
        # Còn món rác khác thì vẫn hủy hết chúng rồi mới dừng.
        game = self.check(run(BAD, setup=memory(odd={2: lambda found: None})), BAD, finished=False)
        self.assertEqual(sorted(n for n, _text in game.destroyed), [0, 1, 3, 4, 5])

    def test_item_that_changed_right_before_the_click_is_not_destroyed(self):
        """Sau khi lọc, món đạt chui vào ô của món rác: đọc lại ngay trước khi nhấc phải thấy."""
        items = [item(0), item(1), item(2), item(3)]
        good = item(9, good=True)

        def swap(game, _tab):
            def on_read(indexes):
                if indexes == [1] and game.destroyed and not game.swapped:
                    game.swapped = True
                    state, _n, _text, gone = game.bag[1]
                    game.bag[1] = (state, 9, good, gone)
            game.swapped, game.memory.on_read = False, on_read
            game.numbers[good] = 9
        game = run(items, setup=swap)
        self.assertNotIn(9, [n for n, _text in game.destroyed])
        self.assertIn(9, [c[1] for c in game.vault if c])
        self.assertIn("đã đổi sau khi lọc → không hủy", game.text)

    def test_wrong_box_never_gets_enter(self):
        text = f"Xác nhận tiêu hủy {fast.NAME} không?"
        for change, why in (({"asked_as": {"slot": 1, "pack": fast.PACK, "text": text}}, "đang hỏi về món khác"),
                            ({"asked_name": "Kim Giao Chi Thúc-Ngoại"}, "khác tên món đã đọc")):
            with self.subTest(why):
                game = self.stops(run(BAD, setup=lambda game, _tab: vars(game).update(change)), BAD, why)
                self.assertEqual((game.enters, game.destroyed), (0, []))

    def test_wrong_item_lifted_stops_before_the_destroy_button(self):
        def lift_another(game, _tab):
            click = game.click

            def wrong():
                click()
                if game.held is None and game.buttons["hủy"].contains(game.point) is False:
                    game.events = [(at, n, lambda: setattr(game, "held", 1)) if "held" in repr(act) else (at, n, act)
                                   for at, n, act in game.events]
            game.click = wrong
            game.d["held"] = 0.0
            later = game.later
            game.later = lambda delay, act: later(delay, (lambda: setattr(game, "held", 1)) if delay == 0.0 and game.held is None
                                                  and not game.box else act)
        game = run(BAD, setup=lift_another)
        self.assertEqual((game.enters, game.destroyed), (0, []))
        self.assertIn("chuột trong game đang cầm món của", game.reason)

    def test_slow_or_failing_game_is_never_guessed(self):
        for delays in ({"box": 0.6, "close": 0.6}, {"sort": 2.5}, {"held": 0.3}, {"hint": 1.0}):
            with self.subTest(delays):
                self.check(run(BIG, delays=delays), BIG)
        self.check(run(BIG, faults=[("hủy", 4)]), BIG)
        for fault in (("nhấc", 2), ("hộp", 3), ("enter", 2)):
            with self.subTest(fault):
                self.check(run(BAD, faults=[fault]), BAD)
        self.stops(run(BAD, faults=[("nhấc", 1), ("nhấc", 2)]), BAD, "2 lần game không cho nhấc món")

    def test_memory_that_cannot_be_read_means_hovering(self):
        def broken(game, _tab):
            game.memory.on_read = lambda _i: (_ for _ in ()).throw(Unreadable("chưa có kho đồ"))
        self.fell_back(self.check(run(MIXED, setup=broken), MIXED), "chưa có kho đồ")

        def closed(_game, tab):
            tab._text_reader.pid = 777
            bft.Batch.open = staticmethod(lambda *_a: (_ for _ in ()).throw(Unreadable("Không mở được PID")))
        with patch.object(bft.Batch, "open"):
            real = bft.BagFilterTab._new_batch

            def new(tab):
                closed(None, tab)
                return real(tab)
            with patch.object(bft.BagFilterTab, "_new_batch", new):
                game = self.check(run(MIXED), MIXED)
        self.assertIn("Không đọc được bộ nhớ game (Không mở được PID)", game.text)

    def test_picture_and_memory_must_agree_on_filled_cells(self):
        def hide(game, _tab):
            cell = game.memory.cell
            game.memory.cell = lambda i: cell(i)._replace(address=0, item=None) if i == 2 else cell(i)
        self.fell_back(self.check(run(MIXED, setup=hide), MIXED), "bộ nhớ và ảnh lưới không khớp ở ô #3")

    def test_keep_in_bag_mode_hovers_a_good_item_only_once(self):
        game = run(BIG, keep="leave")
        self.assertEqual(sorted(n for n, _t in game.destroyed), fast.numbers(BIG, False))
        self.assertEqual(game.text.count("bộ nhớ khớp bảng thật"), 1 + len(fast.numbers(BIG, True)))

    def test_owners_run_with_quota_met_in_the_second_round(self):
        """25/12 11:51: đạt ở #13 lượt 1, #5 và #7 lượt 2, Giữ = 2. Bản 4a2bd61 dọn 33 món bằng cách bấm mù, 1,6 s mỗi món."""
        items = [item(n, good=n in (12, 39, 41)) for n in range(100)]
        game = self.emptied(run(items, setup=queue(2, at=2)), items)
        self.assertEqual(game.tab.config.current_shop_index, 3)
        self.assertEqual(game.text.count("CHUYỂN SANG MÓN TIẾP THEO"), 1)
        self.assertEqual(game.text.count("--- Bắt đầu đợt"), 1)
        self.assertEqual(game.text.count(" ô từ bộ nhớ "), 3)  # Mỗi lưới đọc đúng một lần.
        self.assertLess(game.seconds, 80)  # Bản cũ 114,6 s.

    def test_quota_met_midway_still_reads_and_stores_good_items_of_later_pages(self):
        items = [item(n, good=n in (2, 20, 50, 80)) for n in range(90)]
        for batch in (True, False):
            with self.subTest(batch=batch):
                game = self.emptied(run(items, setup=queue(1)) if batch else text(play(items, setup=queue(1))), items)
                # Món đạt thêm của lô cũ không làm nhảy tiếp qua món thứ ba.
                self.assertEqual(game.tab.config.current_shop_index, 1)
        # Bộ nhớ hỏng giữa chừng: phần còn lại vẫn đọc bằng cách rê.
        game = self.emptied(run(items, setup=both(queue(1), memory(wrong={60: item(99)}, kinds={60: 7}))), items)
        self.fell_back(game, "không khớp với bảng thật")

    def test_full_vault_after_quota_leaves_good_items_and_destroys_only_junk(self):
        items = [item(n, good=n in (2, 20, 50)) for n in range(60)]

        def fill(free):
            def setup(game, _tab):
                game.vault = [None] * free + [("món", 1000 + n, item(1000 + n), None) for n in range(20 - free)]
            return setup
        for batch in (True, False):
            with self.subTest(batch=batch):
                game = text(play(items, batch=batch, setup=both(queue(1), fill(1))))
                self.assertEqual(sorted(n for n, _t in game.destroyed), fast.numbers(items, False))
                self.assertEqual([c[1] for c in game.bag if c], [20, 50])
                self.assertIn("để yên trong Túi B, không hủy", game.text)
                self.assertIn("món đạt mà Túi Đế Vương hết chỗ", game.reason)
        # Chưa đủ Giữ mà đầy thì vẫn dừng ngay như trước.
        game = run(items, setup=both(queue(3), fill(1)))
        self.assertIn("Túi Đế Vương đã ĐẦY", game.reason)
        self.assertEqual(game.destroyed, [])

    def test_quota_with_doubtful_items_never_destroys_them(self):
        items = [item(n, good=n == 1) for n in range(45)]
        game = run(items, setup=both(queue(1), memory(odd={0: lambda found: None, 40: lambda found: None})))
        self.assertEqual(sorted(n for n, _t in game.destroyed), [n for n in range(45) if n not in (0, 1, 40)])
        self.assertEqual([c[1] for c in game.bag if c], [0, 40])
        self.assertIn("đều là món tool không chắc", game.reason)
        self.assertIn("không mua thêm", game.reason)

    def test_last_item_of_the_queue_and_old_speed_behave_as_before(self):
        game = run(MIXED, setup=queue(1, at=6))
        self.assertIn("ĐÃ SĂN ĐỦ TOÀN BỘ 7 MÓN", game.reason)
        self.assertEqual(game.destroyed, [])
        game = text(play(MIXED, fast=False, setup=queue(1)))
        self.assertIn("Hủy nhanh đồ thừa trong Túi B", game.text)
        # Tick Lọc loạt mà Hủy nhanh tắt: chậm, nhưng không còn hủy món chưa đọc.
        game = self.emptied(run(MIXED, fast=False, setup=queue(1)), MIXED)
        self.assertNotIn("Hủy nhanh đồ thừa", game.text)

    def test_storing_follows_the_game_and_confirms_the_right_cell(self):
        game = self.check(run(MIXED), MIXED)
        self.assertEqual(game.text.count("[Lọc loạt] Cất ô"), 2)
        self.assertNotIn("Click phải", game.text)
        for delays in ({"held": 0.4}, {"store": 1.5}, {"store": 2.9}):
            with self.subTest(delays):
                self.check(run(MIXED, delays=delays), MIXED)
        for fault in (("nhấc", 1), ("nhấc", 2)):
            with self.subTest(fault):
                self.check(run(MIXED, faults=[fault]), MIXED)
        # Game không cất món: không hủy gì, dừng khẩn cấp như trước.
        game = self.check(run(MIXED, faults=[("cất", 1)]), MIXED, finished=False)
        self.assertIn("LÀ ĐỒ NGON nhưng chưa chuyển được", game.reason)
        self.assertEqual(game.destroyed, [])

    def test_storing_falls_back_to_the_picture_when_the_vault_cannot_be_read(self):
        def broken(game, _tab):
            game.memory.keep_cells = lambda *_a: (_ for _ in ()).throw(Unreadable("loại Túi Đế Vương lạ"))
        game = self.check(run(MIXED, setup=broken), MIXED)
        self.assertIn("cất theo cách thường", game.text)

        def blind_after_drop(game, _tab):
            real, asked = game.memory.keep_cells, []

            def cells(dialog, indexes):
                asked.append(1)
                if len(asked) > 1:
                    raise Unreadable("mất dữ liệu")
                return real(dialog, indexes)
            game.memory.keep_cells = cells
        game = self.check(run(MIXED[:3], setup=blind_after_drop), MIXED[:3])
        self.assertIn("bộ nhớ chưa xác nhận → kiểm bằng ảnh", game.text)

    def test_stop_key_at_any_moment_sends_nothing_more(self):
        shots = []
        run(MIXED, setup=lambda game, _tab: setattr(game, "on_event", shots.append))
        for at in range(1, len(shots), 5):
            count, sent = [], []

            def setup(game, tab):
                def stop(_name):
                    count.append(1)
                    if len(count) == at:
                        tab._stop_event.set()
                        sent.append(game.enters + len([m for m in game.queue if m[0] == 0x100]))
                game.on_event = stop
            game = self.check(run(MIXED, setup=setup), MIXED, finished=False)
            self.assertEqual(game.enters, sent[0], f"Enter sau khi dừng, lần hỏi {at}")

    def test_real_mouse_over_the_game_pauses(self):
        def setup(game, tab):
            begin, end = game.clock.now + 6.5, game.clock.now + 11.0
            tab._real_cursor_on_game = lambda: begin <= game.clock.now < end
        game = self.check(run(MIXED, setup=setup), MIXED)
        self.assertIn("Chuột thật đang nằm trên cửa sổ game", game.text)

    def test_option_is_off_by_default_and_saved(self):
        self.assertFalse(BagFilterConfig().batch_filter)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bag.json"
            BagFilterConfig(batch_filter=True).save(path)
            self.assertTrue(BagFilterConfig.load(path).batch_filter)
        game = play(MIXED)
        self.assertIn("[Lọc loạt] Tắt", "\n".join(game.log))
        self.assertEqual(game.memory.reads, 0)


if __name__ == "__main__":
    unittest.main()
