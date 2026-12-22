"""Bộ đếm Frida 'Dùng X/130' của Túi B: kiểm chứng nguồn, chỉ dùng số mới, và F7 dùng nó an toàn.

Giả lập game có đồng hồ: món bấm Hủy vẫn hiện và vẫn được đếm tới khi game xóa (~4 s, dao động); Sắp xếp dồn món
còn lại (kể cả món đang chờ xóa) lên đầu túi từ ô #1. Agent Frida giả trả nguồn '%d/%d' như game thật: Túi B ở một
chỗ gọi, Túi Đế Vương ở chỗ gọi khác; túi đóng thì game không vẽ (không có số mới).
"""
import random
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from PIL import Image

from bag_config import BagFilterConfig, compute_grid_centers
from bag_counter import BagCounter, parse_pair, pick_source
from bag_filter_tab import BagFilterTab
from config import StatRule
from test_bag_frida_filter import GOOD, LOW_SKILL
from tooltip_text import AGENT_SOURCE, TooltipTextReader, parse_bag_tooltip

CAP = 130
GRID = 35
BAG_B = "0x498c55"
DE_VUONG = "0xf27a5e"


class GameBag:
    """Túi B 130 ô (35 ô đầu hiện trên lưới). Ô: None hoặc {'desc', 'gone_at'}."""

    def __init__(self, items, *, delays=None, sort_pending_first=True):
        self.now = 0.0
        self.cells = [{"desc": d, "gone_at": None} if d is not None else None for d in items]
        self.cells += [None] * (CAP - len(self.cells))
        self.delays = delays or (lambda: 4.0)
        self.sort_pending_first = sort_pending_first
        self.events = []
        self.open = True
        self.changed_at = 0.0
        self.ghost_pixels = set()     # Ô trông như có đồ trên ảnh (chuột thật/con trỏ game che).
        self.ghost_clears_on_cursor_wait = True
        self.hidden_counted = []      # Thời điểm hết đếm của món đã biến mất khỏi lưới nhưng 'Dùng' còn tính.
        self.count_lag = {}           # idx -> số giây 'Dùng' còn tính sau khi món biến mất khỏi lưới.
        self.count_freeze_at = None   # Game ngừng vẽ số (đơ) từ lúc này.
        self.ocr_offset = 0           # OCR đọc lệch.

    def advance(self, seconds):
        self.now += seconds
        for i, cell in enumerate(self.cells):
            if cell and cell["gone_at"] is not None and cell["gone_at"] <= self.now:
                self.cells[i] = None
                lag = cell.get("count_lag", 0.0)
                if lag:
                    self.hidden_counted.append(cell["gone_at"] + lag)
                else:
                    self.changed_at = cell["gone_at"]
        for t in list(self.hidden_counted):
            if t <= self.now:
                self.hidden_counted.remove(t)
                self.changed_at = t

    def used(self):
        self.advance(0)
        return sum(cell is not None for cell in self.cells) + len(self.hidden_counted)

    def visible_empty(self):
        self.advance(0)
        if not self.open:
            return [True] * GRID
        return [cell is None and i not in self.ghost_pixels for i, cell in enumerate(self.cells[:GRID])]

    def sort(self):
        self.advance(0)
        items = [cell for cell in self.cells if cell is not None]
        if self.sort_pending_first:  # Chủ quan sát: món đang chờ xóa bị dồn lên đầu túi từ ô #1.
            items = [x for x in items if x["gone_at"] is not None] + [x for x in items if x["gone_at"] is None]
        self.cells = items + [None] * (CAP - len(items))

    def add(self, items):
        self.advance(0)
        free = [i for i, cell in enumerate(self.cells) if cell is None]
        for i, desc in zip(free, items):
            self.cells[i] = {"desc": desc, "gone_at": None}
        self.changed_at = self.now


class FakeAgent:
    """Agent Frida giả: cùng kiểu kết quả với counterDiscover/Watch/Read của AGENT_SOURCE."""

    def __init__(self, bag, *, extra=None, bag_b_addr=BAG_B):
        self.bag = bag
        self.mode = None
        self.addr = None
        self.armed_at = 0
        self.extra = extra if extra is not None else [(DE_VUONG, lambda: "0/100")]
        self.bag_b_addr = bag_b_addr
        self.calls = []

    def counter_call(self, name, *args):
        self.calls.append(name)
        bag = self.bag
        now = int(bag.now * 1000)
        if name == "counter_problem":
            return ""
        if name in ("counter_discover", "counter_watch"):
            self.mode = name
            self.addr = args[0] if name == "counter_watch" else None
            self.armed_at = now
            return True
        if name == "counter_stop":
            return True
        assert name == "counter_read", name
        sources = []
        rows = [(self.bag_b_addr, lambda: f"{bag.used()}/{CAP}", True)] + [(a, f, False) for a, f in self.extra]
        for addr, value, is_bag_b in rows:
            if self.addr is not None and addr != self.addr:
                continue
            if is_bag_b and not bag.open:
                continue  # Túi đóng: game không vẽ số này.
            last = now
            if is_bag_b and bag.count_freeze_at is not None and bag.now >= bag.count_freeze_at:
                last = int(bag.count_freeze_at * 1000)
            if last < self.armed_at:
                continue
            out = value()
            n = max(3, (now - self.armed_at) // 25)
            changed = int(bag.changed_at * 1000) if is_bag_b else self.armed_at
            sources.append({"ra": "xajh.exe+" + addr, "addr": addr, "out": out, "n": n, "first": self.armed_at,
                            "last": last, "changed": max(changed, self.armed_at), "changes": 0,
                            "values": {out: n} if self.mode == "counter_discover" else {}})
        return {"now": now, "armedAt": self.armed_at, "hooked": True, "calls": 1000, "errors": 0, "lastError": "",
                "sources": sources}


def run(bag, *, keep_mode="leave", reads=None, max_batches=1, agent=None, guard=lambda: None, buy_items=None,
        counter_on=True, unconfirmed=0):
    tab = Mock()
    c = tab.config = BagFilterConfig(
        frida_text_mode=True, frida_usage_counter=counter_on, bag_grid_region=(0, 0, 200, 280),
        sort_btn_point=(300, 300), page_mode="sort", auto_buy_enabled=True, buy_qty_value=100,
        max_batches=max_batches, hover_delay=0, keep_move_mode=keep_mode, no_mouse_mode=True,
        auto_arrange_windows=False, sect_filter_enabled=True, selected_sects=["Hoa Sơn"],
        sect_skills={"Hoa Sơn": "Hữu Phong"}, sect_min_level=3,
        rules=[StatRule(name="Lực Đạo", min_value=200, required=True)], min_matched_rules=1,
        save_match_screenshot=False, beep_on_match=False)
    slots = compute_grid_centers(c.bag_grid_region, 7, 5)
    ev = bag.events
    agent = agent or FakeAgent(bag)
    tab._batch_count = tab._scanned_count = tab._empty_count = tab._destroyed_count = tab._kept_count = 0
    tab._unconfirmed_destroys = unconfirmed
    tab._last_destroy_at = 0.0 if unconfirmed else None
    tab._stop_event.is_set.return_value = False
    tab._stop_event.set.side_effect = lambda: setattr(tab._stop_event.is_set, "return_value", True)

    def wait(seconds):
        bag.advance(seconds)
        return tab._stop_event.is_set.return_value

    tab._stop_event.wait.side_effect = wait
    tab._yield_if_user_active.return_value = tab._sleep_with_yield.return_value = False
    tab._cursorless_session.return_value = nullcontext()
    tab._real_cursor_on_game.return_value = False

    def cursor_off():
        ev.append(("cursor_wait", bag.now))
        if bag.ghost_clears_on_cursor_wait:
            bag.advance(1.0)
            bag.ghost_pixels.clear()
        return False

    tab._wait_real_cursor_off_game.side_effect = cursor_off
    tab.root.after.side_effect = lambda delay, callback, *args: callback(*args)
    tab._reg.side_effect = tab._pt.side_effect = lambda point: point
    tab._game_geometry.return_value = (None, None)
    tab._grab_region.return_value = Image.new("RGB", (1, 1))
    tab._px.side_effect = round
    tab._count_filled_visible_slots.side_effect = lambda *args: bag.visible_empty().count(False)

    def ocr(reg):
        ev.append(("ocr_usage", bag.now))
        return (bag.used() + bag.ocr_offset, CAP) if bag.open else None

    tab._read_bag_usage.side_effect = ocr
    tab._frida_text_active = True
    tab._frida_text_session.return_value = nullcontext()
    tab._text_hook.return_value = agent
    tab._frida_guard_problem.side_effect = lambda: guard()
    tab._read_bag_tooltip.side_effect = AssertionError("không được dùng OCR tooltip")
    tab._random_opt_indices = BagFilterTab._random_opt_indices
    tab._check_sect_skill_match.side_effect = lambda lines: BagFilterTab._check_sect_skill_match(tab, lines)
    tab._evaluate_tooltip_lines.side_effect = lambda lines: BagFilterTab._evaluate_tooltip_lines(tab, lines)

    def snapshot(reg, cells):
        bag.advance(0.4)
        ev.append(("snapshot", bag.now))
        return bag.visible_empty()

    def read(idx, sx, sy, reg, previous=None, suspect_empty=False):
        bag.advance(0.8)
        cell = bag.cells[idx]
        ev.append(("read", idx))
        if cell is not None and cell["gone_at"] is not None:
            ev.append(("read_pending", idx))
        if reads and idx in reads:
            return reads[idx]
        if cell is None:
            return {"lines": None, "confirmed": False, "image": None, "attempts": [{}], "empty": suspect_empty,
                    "wait_ms": 600, "confirm_ms": 0, "retries": 0, "slot_ms": 600}
        return {"lines": parse_bag_tooltip([{"out": cell["desc"]}]), "confirmed": True,
                "image": Image.new("RGB", (4, 4)), "attempts": [{}], "empty": False, "wait_ms": 600,
                "confirm_ms": 120, "retries": 0, "slot_ms": 800}

    def destroy(x, y):
        bag.advance(0.1)
        idx = slots.index((x, y))
        cell = bag.cells[idx]
        if cell is None:
            ev.append(("destroy_empty", idx))
            return
        if cell["gone_at"] is not None:
            ev.append(("double_destroy", idx))
            return
        cell["gone_at"] = bag.now + bag.delays()
        if idx in bag.count_lag:
            cell["count_lag"] = bag.count_lag.pop(idx)
        ev.append(("destroy", idx))

    def keep(idx, sx, sy, raw_img, ev_, keep_slots):
        ev.append(("keep", idx))

    def click(x, y):
        bag.sort()
        ev.append(("sort", bag.now))

    def buy(reg, prev):
        ev.append(("buy", bag.now))
        if buy_items is None:
            return None
        bag.add(buy_items)
        return bag.visible_empty().count(False)

    tab._scan_only_empty_map.side_effect = snapshot
    tab._is_slot_empty_fast.side_effect = lambda x, y: bag.visible_empty()[slots.index((x, y))]
    tab._frida_read_slot.side_effect = read
    tab._perform_destroy_slot.side_effect = destroy
    tab._handle_good_item.side_effect = keep
    tab._do_click.side_effect = click
    tab._buy_and_wait_for_items.side_effect = buy
    with patch("bag_filter_tab.time.sleep"), patch("bag_filter_tab.time.monotonic", lambda: bag.now), \
            patch("bag_filter_tab.get_monitor_rects"), patch("bag_filter_tab.enable_thread_dpi_awareness"):
        BagFilterTab._auto_loop(tab)
    logs = [str(call.args[0]) for call in tab._log.call_args_list]
    reason = tab.stop_auto.call_args.args[0] if tab.stop_auto.called else None
    return reason, logs, tab


def kinds(bag, *names):
    return [e for e in bag.events if e[0] in names]


class PickSourceTests(unittest.TestCase):
    def src(self, addr, *values, n=40):
        return {"ra": "xajh.exe+" + addr, "addr": addr, "out": values[-1], "n": n, "values": {v: n for v in values}}

    def test_only_the_source_matching_ocr_is_trusted(self):
        found, why = pick_source([self.src(BAG_B, "13/130"), self.src(DE_VUONG, "0/100", "9/100")], (13, 130))
        self.assertEqual(found["addr"], BAG_B)
        self.assertEqual(why, "")

    def test_rejects_unverifiable_sources(self):
        cases = {
            "OCR không đọc được": ([self.src(BAG_B, "13/130")], None),
            "không khớp OCR (nguồn khác/ô SL mua)": ([self.src(BAG_B, "100/130")], (13, 130)),
            "một chỗ gọi vẽ nhiều số (hàm dùng chung)": ([self.src(BAG_B, "13/130", "0/100")], (13, 130)),
            "hai nguồn cùng số": ([self.src(BAG_B, "13/130"), self.src(DE_VUONG, "13/130")], (13, 130)),
            "vẽ quá ít lần (túi vừa đóng)": ([self.src(BAG_B, "13/130", n=1)], (13, 130)),
            "không có nguồn": ([], (0, 130)),
        }
        for name, (sources, ocr) in cases.items():
            with self.subTest(name):
                found, why = pick_source(sources, ocr)
                self.assertIsNone(found)
                self.assertTrue(why)

    def test_parse_pair(self):
        self.assertEqual(parse_pair("13/130"), (13, 130))
        for bad in ("", "131/130", "a/b", "1/0", None, "100"):
            self.assertIsNone(parse_pair(bad))


class BagCounterTests(unittest.TestCase):
    def make(self, bag, agent=None):
        logs = []
        agent = agent or FakeAgent(bag)

        def wait(s):
            bag.advance(s)
            return False
        counter = BagCounter(agent, logs.append, wait)
        with patch("bag_counter.time.monotonic", lambda: bag.now):
            counter.verify(lambda: (bag.used() + bag.ocr_offset, CAP) if bag.open else None)
        return counter, logs, agent

    def read(self, counter, bag):
        with patch("bag_counter.time.monotonic", lambda: bag.now):
            return counter.read()

    def test_verified_reads_fresh_values_and_changes(self):
        bag = GameBag([LOW_SKILL] * 13)
        counter, logs, _agent = self.make(bag)
        self.assertTrue(counter.verified)
        self.assertIn("đã kiểm chứng nguồn Túi B xajh.exe+0x498c55 = 13/130", logs[-1])
        self.assertIn("0xf27a5e=0/100", logs[-1])  # Túi Đế Vương thấy nhưng không dùng.
        self.assertEqual(self.read(counter, bag).pair(), (13, 130))
        bag.cells[0]["gone_at"] = bag.now + 0.5
        bag.advance(1.0)
        sample = self.read(counter, bag)
        self.assertEqual(sample.pair(), (12, 130))
        self.assertLess(sample.stable_ms, 600)

    def test_closed_bag_or_frozen_game_gives_no_number_never_zero_or_old(self):
        bag = GameBag([LOW_SKILL] * 13)
        counter, _logs, _agent = self.make(bag)
        bag.open = False
        self.assertIsNone(self.read(counter, bag))
        bag.open = True
        bag.count_freeze_at = bag.now
        bag.advance(2.0)
        self.assertIsNone(self.read(counter, bag))

    def test_not_trusted_when_ocr_disagrees_or_agent_missing(self):
        bag = GameBag([LOW_SKILL] * 13)
        bag.ocr_offset = 1
        counter, logs, _agent = self.make(bag)
        self.assertFalse(counter.verified)
        self.assertIn("chưa kiểm chứng", logs[-1])
        self.assertIsNone(self.read(counter, bag))
        counter2 = BagCounter(Mock(), [].append, lambda s: False)
        self.assertFalse(counter2.verify(lambda: (13, 130)))

    def test_wrong_capacity_is_rejected(self):
        bag = GameBag([LOW_SKILL] * 13)
        counter, logs, agent = self.make(bag)
        agent.bag_b_addr = BAG_B
        counter.total = 100
        self.assertIsNone(self.read(counter, bag))

    def test_agent_source_has_counter_exports(self):
        for name in ("counterDiscover", "counterWatch", "counterRead", "counterStop", "counterProblem", "'%d/%d'"):
            self.assertIn(name, AGENT_SOURCE)
        reader = TooltipTextReader(lambda m: None, frida_loader=Mock(), pid_of=lambda h: 1, describe=str)
        self.assertIn("error", reader.counter_call("counter_read", 1000))  # Chưa gắn → lỗi, không ném.


class F7CounterTests(unittest.TestCase):
    def assert_safe(self, bag):
        self.assertEqual(kinds(bag, "double_destroy", "destroy_empty", "read_pending"), [])

    def test_100_items_with_4s_delay_and_jitter_use_the_counter(self):
        rng = random.Random(3)
        for delays in (lambda: 4.0, lambda: rng.uniform(2.5, 6.0)):
            with self.subTest(delays=delays):
                bag = GameBag([LOW_SKILL] * 100, delays=delays)
                reason, logs, _tab = run(bag)
                self.assert_safe(bag)
                self.assertIn("Đã hoàn thành 1 đợt", reason)
                self.assertEqual(len(kinds(bag, "destroy")), 100)
                self.assertEqual(len(kinds(bag, "sort")), 3)
                self.assertEqual(kinds(bag, "buy"), [])
                self.assertTrue(any("đã kiểm chứng nguồn Túi B" in line for line in logs))
                summary = [line for line in logs if "| Quét" in line]
                self.assertEqual([s.split("Dùng: ")[1].split(" |")[0] for s in summary],
                                 ["100/130 → 65/130", "65/130 → 30/130", "30/130 → 0/130"])
                # OCR 'Dùng' chỉ dùng để kiểm chứng (đọc trước/sau lúc dò), không đọc lại mỗi lượt.
                self.assertLessEqual(len(kinds(bag, "ocr_usage")), 3)

    def test_last_7_pending_sorted_to_top_with_kept_items_between(self):
        items = [LOW_SKILL] * 100
        items[95] = items[97] = GOOD
        order = iter([4.0] * 91 + [3.5, 6.5, 4.0, 7.0, 5.0, 3.0, 6.0] + [4.0] * 20)
        bag = GameBag(items, delays=lambda: next(order), sort_pending_first=True)
        reason, logs, _tab = run(bag)
        self.assert_safe(bag)
        self.assertEqual(len(kinds(bag, "destroy")), 98)
        self.assertEqual([e for e in bag.events if e[0] == "keep"][:2], [("keep", 25), ("keep", 27)])
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertEqual([cell["desc"] for cell in bag.cells if cell], [GOOD, GOOD])

    def test_empty_bag_buys_without_probing_or_sorting(self):
        bag = GameBag([])
        reason, logs, _tab = run(bag, max_batches=0)
        self.assertEqual(len(kinds(bag, "buy")), 1)
        self.assertEqual(kinds(bag, "read", "sort"), [])

    def test_ghost_slot_10_with_usage_0_rechecks_only_that_slot(self):
        # Log 12:23: Dùng 0/130 nhưng ô #10 trông như có đồ (chuột thật). Không rê #1–#9, không Sắp xếp.
        bag = GameBag([])
        bag.ghost_pixels = {9}
        reason, logs, _tab = run(bag, max_batches=0)
        self.assertEqual(kinds(bag, "read", "sort"), [])
        self.assertEqual(len(kinds(bag, "cursor_wait")), 1)
        self.assertEqual(len(kinds(bag, "buy")), 1)
        self.assertTrue(any("chụp lại lưới" in line for line in logs))

    def test_persistent_ghost_without_tooltip_probes_only_it_then_stops(self):
        bag = GameBag([])
        bag.ghost_pixels = {9}
        bag.ghost_clears_on_cursor_wait = False
        reason, logs, _tab = run(bag, max_batches=0)
        self.assertEqual(kinds(bag, "read"), [("read", 9)])
        self.assertEqual(kinds(bag, "sort", "buy"), [])
        self.assertIn("KHÔNG mua", reason)
        self.assertIn("chưa xác minh", reason)

    def test_ghost_with_tooltip_is_a_contradiction(self):
        bag = GameBag([])
        bag.ghost_pixels = {9}
        bag.ghost_clears_on_cursor_wait = False
        tooltip = {"lines": parse_bag_tooltip([{"out": LOW_SKILL}]), "confirmed": True, "image": None,
                   "attempts": [{}], "empty": False, "wait_ms": 600, "confirm_ms": 100, "retries": 0, "slot_ms": 700}
        reason, _logs, _tab = run(bag, max_batches=0, reads={9: tooltip})
        self.assertEqual(kinds(bag, "buy", "destroy", "sort"), [])
        self.assertIn("mâu thuẫn", reason)

    def test_bag_closed_mid_run_stops_without_buying(self):
        bag = GameBag([LOW_SKILL] * 40)
        original_sort = bag.sort

        def sort_then_close():
            original_sort()
            bag.open = False  # Chủ đóng Túi B (hoặc game thu nhỏ) sau lượt 1.
        bag.sort = sort_then_close
        reason, _logs, _tab = run(bag)
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertEqual(len(kinds(bag, "destroy")), 35)
        self.assertIn("không còn số mới", reason)
        self.assertIn("KHÔNG mua", reason)

    def test_wrong_pid_after_verification_stops(self):
        bag = GameBag([LOW_SKILL] * 40)
        state = {"bad": False}
        original_sort = bag.sort

        def sort_then_switch():
            original_sort()
            state["bad"] = True
        bag.sort = sort_then_switch
        reason, _logs, _tab = run(bag, guard=lambda: "Frida đang gắn PID 47904 nhưng game đang chọn là PID 31600"
                                  if state["bad"] else None)
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertIn("PID 47904", reason)
        self.assertIn("KHÔNG", reason)

    def test_frozen_counter_is_not_used(self):
        bag = GameBag([LOW_SKILL] * 40)
        bag.count_freeze_at = 20.0  # Game ngừng vẽ số giữa lượt 1.
        reason, _logs, _tab = run(bag)
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertIn("không còn số mới", reason)

    def test_unverified_counter_falls_back_to_ocr(self):
        bag = GameBag([LOW_SKILL] * 40)
        agent = FakeAgent(bag, extra=[(DE_VUONG, lambda: f"{bag.used()}/{CAP}")])  # Hai nguồn cùng số → không tin.
        reason, logs, _tab = run(bag, agent=agent)
        self.assertTrue(any("chưa kiểm chứng" in line for line in logs))
        self.assertFalse(any("đã kiểm chứng nguồn" in line for line in logs))
        self.assertIn("Đã hoàn thành 1 đợt", reason)
        self.assertEqual(len(kinds(bag, "destroy")), 40)
        self.assert_safe(bag)

    def test_counter_rises_after_buy_and_falls_after_destroy(self):
        bag = GameBag([])
        reason, logs, _tab = run(bag, max_batches=1, buy_items=[LOW_SKILL] * 100)
        self.assert_safe(bag)
        self.assertEqual(len(kinds(bag, "buy")), 1)
        self.assertEqual(len(kinds(bag, "destroy")), 100)
        self.assertIn("Đã hoàn thành 1 đợt", reason)
        self.assertTrue(any("Dùng: 100/130 → 65/130" in line for line in logs))

    def test_count_not_dropping_after_sort_stops(self):
        # Món biến mất khỏi lưới nhưng 'Dùng' vẫn tính quá thời gian chờ: không quét lại, không hủy lại.
        bag = GameBag([LOW_SKILL] * 40)
        bag.count_lag = {34: 30.0}
        reason, _logs, _tab = run(bag)
        self.assertEqual(len(kinds(bag, "destroy")), 35)
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertIn("thay vì 5", reason)
        self.assertIn("KHÔNG hủy lại", reason)

    def test_restart_right_after_halt_waits_for_pending_items_at_top(self):
        # F7 trước dừng giữa trang; game dồn 2 món đang chờ xóa lên ô #1, #2. F7 mới không được đọc/hủy lại chúng.
        bag = GameBag([LOW_SKILL] * 32)
        for i in (0, 1):
            bag.cells[i]["gone_at"] = 4.0
        reason, logs, _tab = run(bag, unconfirmed=2)
        self.assert_safe(bag)
        self.assertEqual(len(kinds(bag, "destroy")), 30)
        self.assertTrue(any("Lần chạy trước vừa bấm Hủy 2 món" in line for line in logs))
        self.assertIn("Đã hoàn thành 1 đợt", reason)

    def test_counter_can_be_turned_off(self):
        bag = GameBag([LOW_SKILL] * 10)
        reason, logs, _tab = run(bag, counter_on=False)
        self.assertFalse(any("Bộ đếm Frida" in line for line in logs))
        self.assertIn("Đã hoàn thành 1 đợt", reason)


if __name__ == "__main__":
    unittest.main()
