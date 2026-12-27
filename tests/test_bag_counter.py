"""Bộ đếm Frida 'Dùng X/130' của Túi B: kiểm chứng nguồn, chỉ dùng số mới, và F7 dùng nó an toàn.

Giả lập game có đồng hồ: món bấm Hủy vẫn hiện và vẫn được đếm tới khi game xóa (~4 s, dao động). Chủ xác nhận
món đang chờ xóa KHÔNG về ô #1: mặc định nó giữ chỗ cũ khi Sắp xếp (món thật dồn quanh nó); các biến thể 'top'/'end'
là trường hợp xấu (đổi chỗ) để chắc tool không phụ thuộc vị trí. Agent Frida giả trả nguồn '%d/%d' như game thật:
Túi B ở một chỗ gọi, nguồn 100 ô ở chỗ gọi khác; túi đóng thì game không vẽ (không có số mới). 'blips': số nhảy +1
tạm ~250 ms như log DemTuiB 13:01.
"""
import random
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from PIL import Image

from bag_config import BagFilterConfig, compute_grid_centers
from bag_counter import USAGE_WAIT_S, BagCounter, BagUsage, parse_pair, pick_source
from bag_filter_tab import BagFilterTab
from bag_memory import Unreadable
from config import StatRule
from layout_source import StopProbe
from test_bag_frida_filter import GOOD, LOW_SKILL
from tooltip_text import AGENT_SOURCE, TooltipTextReader, parse_bag_tooltip

CAP = 130
GRID = 35
BAG_B = "0x498c55"
DE_VUONG = "0xf27a5e"


class GameBag:
    """Túi B 130 ô (35 ô đầu hiện trên lưới). Ô: None hoặc {'desc', 'gone_at'}."""

    def __init__(self, items, *, delays=None, sort_pending="stay"):
        self.now = 0.0
        self.cells = [{"desc": d, "gone_at": None} if d is not None else None for d in items]
        self.cells += [None] * (CAP - len(self.cells))
        self.delays = delays or (lambda: 4.0)
        self.sort_pending = sort_pending  # 'stay' (mặc định) | 'top' | 'end': chỗ của món chờ xóa khi Sắp xếp.
        self.blips = []                   # [(bắt đầu, kết thúc)]: 'Dùng' tạm +1.
        self.events = []
        self.open = True
        self.changed_at = 0.0
        self.ghost_pixels = set()     # Ô trông như có đồ trên ảnh (chuột thật/con trỏ game che).
        self.ghost_clears_on_cursor_wait = True
        self.hidden_counted = []      # Thời điểm hết đếm của món đã biến mất khỏi lưới nhưng 'Dùng' còn tính.
        self.count_lag = {}           # idx -> số giây 'Dùng' còn tính sau khi món biến mất khỏi lưới.
        self.count_freeze_at = None   # Game ngừng vẽ số (đơ) từ lúc này.
        self.direct_offset = 0        # Số đọc thẳng lệch bộ đếm.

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
        blip = sum(1 for start, end in self.blips if start <= self.now < end)
        return sum(cell is not None for cell in self.cells) + len(self.hidden_counted) + blip

    def last_change(self):
        edges = [t for start, end in self.blips for t in (start, end) if t <= self.now]
        return max([self.changed_at] + edges)

    def visible_empty(self):
        self.advance(0)
        if not self.open:
            return [True] * GRID
        return [cell is None and i not in self.ghost_pixels for i, cell in enumerate(self.cells[:GRID])]

    def sort(self):
        self.advance(0)
        pending = {i: cell for i, cell in enumerate(self.cells) if cell is not None and cell["gone_at"] is not None}
        normal = [cell for cell in self.cells if cell is not None and cell["gone_at"] is None]
        if self.sort_pending == "stay":  # Món chờ xóa giữ ô cũ; món thật dồn vào các ô còn lại từ ô #1.
            cells = [None] * CAP
            for i, cell in pending.items():
                cells[i] = cell
            free = (i for i in range(CAP) if cells[i] is None)
            for cell in normal:
                cells[next(free)] = cell
            self.cells = cells
            return
        items = list(pending.values()) + normal if self.sort_pending == "top" else normal + list(pending.values())
        self.cells = items + [None] * (CAP - len(items))

    def add(self, items):
        self.advance(0)
        free = [i for i, cell in enumerate(self.cells) if cell is None]
        for i, desc in zip(free, items):
            self.cells[i] = {"desc": desc, "gone_at": None}
        self.changed_at = self.now


class FakeAgent:
    """Agent Frida giả: cùng kiểu kết quả với counterDiscover/Watch/Read của AGENT_SOURCE."""

    def __init__(self, bag, *, extra=None, bag_b_addr=BAG_B, gaps=(), twin=None):
        self.bag = bag
        self.mode = None
        self.addr = None
        self.total = None
        self.gaps = list(gaps)  # [(bắt đầu, kết thúc)]: game tạm không vẽ số Túi B (gián đoạn).
        self.twin = twin        # (bắt đầu, giá trị): từ lúc này cùng chỗ gọi còn vẽ thêm một số '/130' khác.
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
            self.total = args[2] if name == "counter_watch" and len(args) > 2 else None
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
            if is_bag_b:
                for start, end in self.gaps:
                    if start <= bag.now < end:
                        last = int((start - 2.0) * 1000)  # Lần vẽ cuối đã cũ hơn FRESH_MS ngay khi gián đoạn.
            if is_bag_b and bag.count_freeze_at is not None and bag.now >= bag.count_freeze_at:
                last = int(bag.count_freeze_at * 1000)
            if last < self.armed_at:
                continue
            out = value()
            n = max(3, (now - self.armed_at) // 25)
            changed = int(bag.last_change() * 1000) if is_bag_b else self.armed_at
            values = {}
            if self.mode == "counter_discover":
                values = {out: n}
                if is_bag_b:  # Lúc dò có nhịp +1 tạm: nguồn đã vẽ hai số khác nhau.
                    seen = [(s, e) for s, e in bag.blips if s * 1000 < now and e * 1000 > self.armed_at]
                    active = any(s <= bag.now < e for s, e in bag.blips)
                    if seen:
                        base = int(out.split("/")[0]) - (1 if active else 0)
                        values[f"{base + (0 if active else 1)}/{CAP}"] = 6
            recent = {out: last}
            if is_bag_b and self.twin is not None and bag.now >= self.twin[0]:
                recent[self.twin[1]] = now
            sources.append({"ra": "xajh.exe+" + addr, "addr": addr, "out": out, "n": n, "first": self.armed_at,
                            "last": last, "changed": max(changed, self.armed_at), "changes": 0, "values": values,
                            "recent": recent if self.mode == "counter_watch" else {}})
        return {"now": now, "armedAt": self.armed_at, "hooked": True, "calls": 1000, "errors": 0, "lastError": "",
                "sources": sources}


def run(bag, *, keep_mode="leave", reads=None, max_batches=1, agent=None, guard=lambda: None, buy_items=None,
        counter_on=True, pending=None, page_mode="sort", direct=lambda real: real):
    tab = Mock()
    tab._wait_hidden = False  # Không có bộ tìm khung.
    c = tab.config = BagFilterConfig(
        frida_usage_counter=counter_on, bag_grid_region=(0, 0, 200, 280),
        sort_btn_point=(300, 300), page_mode=page_mode, scroll_pages=1, auto_buy_enabled=True, buy_qty_value=100,
        max_batches=max_batches, hover_delay=0, keep_move_mode=keep_mode, no_mouse_mode=True,
        auto_arrange_windows=False, sect_filter_enabled=True, selected_sects=["Hoa Sơn"],
        sect_skills={"Hoa Sơn": "Hữu Phong"}, sect_min_level=3,
        rules=[StatRule(name="Lực Đạo", min_value=200, required=True)], min_matched_rules=1,
        save_match_screenshot=False, beep_on_match=False)
    slots = compute_grid_centers(c.bag_grid_region, 7, 5)
    ev = bag.events
    agent = agent or FakeAgent(bag)
    tab._batch_count = tab._scanned_count = tab._empty_count = tab._destroyed_count = tab._kept_count = 0
    tab._pending_destroys = pending
    tab._stop_event.is_set.return_value = False
    tab._stop_event.set.side_effect = lambda: setattr(tab._stop_event.is_set, "return_value", True)

    def wait(seconds):
        bag.advance(seconds)
        return tab._stop_event.is_set.return_value

    tab._stop_event.wait.side_effect = wait
    tab._yield_if_user_active.return_value = False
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

    def direct_usage():
        ev.append(("direct_usage", bag.now))
        return direct((bag.used() + bag.direct_offset, CAP)) if bag.open else None

    tab._read_bag_usage.side_effect = direct_usage
    tab._usage_problem = "lý do giả"
    tab._frida_text_active = True
    tab._frida_text_session.return_value = nullcontext()
    tab._text_hook.return_value = agent
    tab._frida_guard_problem.side_effect = lambda: guard()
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

    def keep(idx, sx, sy, raw_img, ev_, keep_slots, **_kw):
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
    tab._being_destroyed_cells = Mock(return_value=[])  # Không có ô tạm 'Đang tiêu hủy'.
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


class BagUsageTests(unittest.TestCase):
    """Chữ trên giao diện và bộ nhớ túi phải ra cùng một số, nếu không thì không có số nào."""

    def read(self, labels, counts):
        labels, counts, clock = list(labels), list(counts), {"now": 0.0}
        step = lambda values: values.pop(0) if len(values) > 1 else values[0]  # noqa: E731

        def usage(_dialog):
            if isinstance(found := step(counts), Exception):
                raise found
            return found

        def wait(seconds):
            clock["now"] += seconds
            return False

        snap = Mock()
        snap.label.side_effect = lambda kind, name: step(labels) if (kind, name) == ("bag", "Txt_BagNum") else ""
        with patch("bag_counter.time.monotonic", lambda: clock["now"]):
            found = BagUsage(Mock(snapshot=lambda: snap), Mock(usage=usage)).read(wait)
        return found, clock["now"]

    def test_two_sources_that_agree_give_the_number_at_once(self):
        self.assertEqual(self.read(["0/130"], [(0, 130)]), (((0, 130), ""), 0.0))

    def test_a_late_label_is_waited_for(self):
        (found, why), took = self.read(["12/130", "12/130", "13/130"], [(13, 130)])
        self.assertEqual((found, why), ((13, 130), ""))
        self.assertGreater(took, 0)

    def test_no_number_when_a_source_is_missing_or_they_never_agree(self):
        for label, count, text in (("12/130", (13, 130), "giao diện ghi 12/130 mà bộ nhớ túi đếm 13/130"), ("", (0, 130), "dòng 'Dùng'"),
                                   ("0/130", Unreadable("không đọc được"), "bộ nhớ túi: không đọc được"),
                                   ("13/100", (13, 130), "13/100"), ("abc", (0, 130), "'abc'")):
            with self.subTest(label=label, count=count):
                (found, why), took = self.read([label], [count])
                self.assertIsNone(found)
                self.assertIn(text, why)
                self.assertGreaterEqual(took, USAGE_WAIT_S)

    def test_stop_ends_the_wait_and_a_closed_bag_is_an_error(self):
        snap = Mock()
        snap.label.return_value = ""
        usage = BagUsage(Mock(snapshot=lambda: snap), Mock(usage=lambda _d: (0, 130)))
        self.assertIsNone(usage.read(lambda _s: True)[0])
        snap.dialog.side_effect = StopProbe("Túi B chưa mở")
        with self.assertRaises(StopProbe):
            usage.read(lambda _s: False)


class ReadBagUsageTests(unittest.TestCase):
    def tab(self):
        tab = BagFilterTab.__new__(BagFilterTab)
        tab._log_from_thread, tab._boards, tab._stop_event = Mock(), Mock(), Mock()
        tab._stop_event.is_set.return_value = False
        return tab

    def test_every_failure_gives_none_with_a_reason(self):
        tab = self.tab()
        tab._boards = None
        self.assertIsNone(tab._read_bag_usage())
        self.assertIn("chưa mở được", tab._usage_problem)
        tab = self.tab()
        with patch("bag_filter_tab.BagUsage.open", side_effect=Unreadable("bản game chưa đối chiếu.")):
            self.assertIsNone(tab._read_bag_usage())
        self.assertEqual(tab._usage_problem, "bản game chưa đối chiếu")
        tab._usage = Mock()
        tab._usage.read.side_effect = StopProbe("Túi B chưa mở")
        self.assertIsNone(tab._read_bag_usage())
        self.assertIn("Túi B chưa mở", tab._log_from_thread.call_args.args[0])

    def test_reader_is_opened_once_and_closed_with_the_session(self):
        tab, usage = self.tab(), Mock()
        usage.read.return_value = ((5, 130), "")
        with patch("bag_filter_tab.BagUsage.open", return_value=usage) as opened:
            self.assertEqual([tab._read_bag_usage() for _ in range(3)], [(5, 130)] * 3)
        opened.assert_called_once_with(tab._boards)
        tab._close_usage()
        tab._close_usage()
        usage.close.assert_called_once_with()


class PickSourceTests(unittest.TestCase):
    def src(self, addr, *values, n=40):
        return {"ra": "xajh.exe+" + addr, "addr": addr, "out": values[-1], "n": n, "values": {v: n for v in values}}

    def test_only_the_source_matching_the_direct_reading_is_trusted(self):
        found, why = pick_source([self.src(BAG_B, "13/130"), self.src(DE_VUONG, "0/100", "9/100")], (13, 130))
        self.assertEqual(found["addr"], BAG_B)
        self.assertEqual(why, "")

    def test_rejects_unverifiable_sources(self):
        cases = {
            "không đọc thẳng được": ([self.src(BAG_B, "13/130")], None),
            "không khớp số đọc thẳng (nguồn khác/ô SL mua)": ([self.src(BAG_B, "100/130")], (13, 130)),
            "một chỗ gọi vẽ nhiều số cùng sức chứa": ([self.src(BAG_B, "13/130", "12/130")], (13, 130)),
            "hai nguồn cùng số": ([self.src(BAG_B, "13/130"), self.src(DE_VUONG, "13/130")], (13, 130)),
            "vẽ quá ít lần (túi vừa đóng)": ([self.src(BAG_B, "13/130", n=1)], (13, 130)),
            "không có nguồn": ([], (0, 130)),
        }
        for name, (sources, direct) in cases.items():
            with self.subTest(name):
                found, why = pick_source(sources, direct)
                self.assertIsNone(found)
                self.assertTrue(why)

    def test_shared_call_site_with_other_capacity_is_accepted(self):
        # 13:25: chỗ gọi 0x98c55 dùng chung; '%d/%d' của ô chứa khác (sức chứa khác) không làm hỏng kiểm chứng.
        found, why = pick_source([self.src(BAG_B, "0/130", "0/100"), self.src(DE_VUONG, "9/100")], (0, 130))
        self.assertEqual(found["addr"], BAG_B)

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
            counter.verify(lambda: (bag.used() + bag.direct_offset, CAP) if bag.open else None)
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

    def test_not_trusted_when_the_direct_reading_disagrees_or_agent_missing(self):
        bag = GameBag([LOW_SKILL] * 13)
        bag.direct_offset = 1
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

    def test_watch_passes_the_verified_capacity_to_the_agent(self):
        bag = GameBag([])
        counter, _logs, agent = self.make(bag)
        self.assertTrue(counter.verified)
        self.assertEqual((agent.addr, agent.total), (BAG_B, CAP))
        self.assertEqual(self.read(counter, bag).pair(), (0, CAP))  # 0 là số hợp lệ.

    def test_short_gap_is_waited_out_without_old_values(self):
        bag = GameBag([LOW_SKILL] * 13)
        agent = FakeAgent(bag, gaps=[(3.0, 4.5)])
        counter, logs, _agent = self.make(bag, agent)
        bag.now = 3.1  # Số cuối vẽ lúc 1.0 (cũ hơn FRESH_MS).
        sample = self.read(counter, bag)  # Chờ (≤ 2 s) tới khi game vẽ lại, không trả số cũ.
        self.assertIsNotNone(sample)
        self.assertGreaterEqual(bag.now, 4.5)
        self.assertLessEqual(sample.age_ms, 100)

    def test_long_gap_gives_none_with_reason(self):
        bag = GameBag([LOW_SKILL] * 13)
        agent = FakeAgent(bag, gaps=[(3.0, 30.0)])
        counter, _logs, _agent = self.make(bag, agent)
        bag.now = 3.1
        self.assertIsNone(self.read(counter, bag))
        self.assertIn("không vẽ số mới", counter.last_reason)

    def test_two_130_values_at_once_are_not_used(self):
        bag = GameBag([LOW_SKILL] * 13)
        agent = FakeAgent(bag, twin=(2.0, "90/130"))
        counter, logs, _agent = self.make(bag, agent)
        bag.now = 2.5
        self.assertIsNone(self.read(counter, bag))
        self.assertIn("cùng lúc", counter.last_reason)
        self.assertEqual(sum("đang vẽ cùng lúc" in line for line in logs), 1)  # Cảnh báo một lần, không spam log.

    def test_agent_source_has_counter_exports(self):
        for name in ("counterDiscover", "counterWatch", "counterRead", "counterStop", "counterProblem", "'%d/%d'"):
            self.assertIn(name, AGENT_SOURCE)
        reader = TooltipTextReader(lambda m: None, frida_loader=Mock(), pid_of=lambda h: 1, describe=str)
        self.assertIn("error", reader.counter_call("counter_read", 1000))  # Chưa gắn → lỗi, không ném.


LOG_13_01 = [  # (giây kể từ 13:01:28.786, số Túi B) theo dem_tui_b_20261222_130127.jsonl
    (0.0, 0), (18.698, 10), (27.779, 9), (28.787, 8), (29.796, 7), (31.816, 6), (33.073, 7), (33.327, 6),
    (35.090, 7), (35.345, 6), (37.866, 5), (38.874, 4), (39.881, 2), (40.893, 1), (41.900, 0), (46.941, 10),
    (50.472, 11), (50.724, 10), (53.750, 9), (55.516, 10), (55.768, 8), (56.777, 6), (57.784, 5), (59.802, 4),
    (60.814, 2), (67.627, 0)]
BLIPS_13_01 = [(33.073, 7), (35.090, 7), (50.472, 11), (55.516, 10)]


class TimelineAgent:
    def __init__(self, timeline):
        self.timeline = timeline
        self.now = 0.0
        self.armed = 0

    def value_at(self, t):
        return [v for start, v in self.timeline if start <= t][-1]

    def counter_call(self, name, *args):
        now = int(self.now * 1000)
        if name == "counter_problem":
            return ""
        if name in ("counter_discover", "counter_watch"):
            self.armed = now
            return True
        if name == "counter_stop":
            return True
        changed = int(max(start for start, _v in self.timeline if start <= self.now) * 1000)
        out = f"{self.value_at(self.now)}/{CAP}"
        return {"now": now, "armedAt": self.armed, "sources": [
            {"ra": "xajh.exe+0x98c55", "addr": BAG_B, "out": out, "n": 50, "last": now, "changed": max(changed, self.armed),
             "values": {out: 50}}]}


class LogReplayTests(unittest.TestCase):
    def test_stable_filter_never_accepts_the_250ms_blips_but_accepts_real_values(self):
        from bag_filter_tab import COUNTER_STABLE_MS
        agent = TimelineAgent(LOG_13_01)
        counter = BagCounter(agent, lambda m: None, lambda s: False)
        counter.addr, counter.total, counter.source = BAG_B, CAP, "xajh.exe+0x98c55"
        accepted = {}
        with patch("bag_counter.time.monotonic", lambda: agent.now):
            while agent.now < 68.0:
                sample = counter.read()
                self.assertIsNotNone(sample)
                if sample.stable_ms >= COUNTER_STABLE_MS:
                    accepted.setdefault(sample.used, []).append(round(agent.now, 2))
                agent.now += 0.05
        for start, value in BLIPS_13_01:
            self.assertFalse([t for t in accepted.get(value, []) if start <= t < start + 0.26],
                             f"nhận nhầm nhịp tạm {value} lúc {start}")
        plateaus = [(a, b, v) for (a, v), (b, _w) in zip(LOG_13_01, LOG_13_01[1:]) if b - a > 0.5]
        for a, b, value in plateaus:
            self.assertTrue([t for t in accepted.get(value, []) if a <= t < b], f"không nhận {value} ({a}–{b})")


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
                # Số đọc thẳng chỉ dùng để kiểm chứng (đọc trước/sau lúc dò), không đọc lại mỗi lượt.
                self.assertLessEqual(len(kinds(bag, "direct_usage")), 3)

    def test_last_7_pending_with_kept_items_between_any_sort_behaviour(self):
        for mode in ("stay", "top", "end"):
            with self.subTest(sort_pending=mode):
                items = [LOW_SKILL] * 100
                items[95] = items[97] = GOOD
                order = iter([4.0] * 91 + [3.5, 6.5, 4.0, 7.0, 5.0, 3.0, 6.0] + [4.0] * 20)
                bag = GameBag(items, delays=lambda: next(order), sort_pending=mode)
                reason, logs, _tab = run(bag)
                self.assert_safe(bag)
                self.assertEqual(len(kinds(bag, "destroy")), 98)
                self.assertEqual([e for e in bag.events if e[0] == "keep"][:2], [("keep", 25), ("keep", 27)])
                self.assertEqual(kinds(bag, "buy"), [])
                self.assertEqual([cell["desc"] for cell in bag.cells if cell], [GOOD, GOOD])

    def test_holes_and_item_at_end_of_bag(self):
        for mode in ("stay", "top", "end"):
            with self.subTest(sort_pending=mode):
                items = [LOW_SKILL] * 60
                for hole in (3, 7, 12, 20, 34, 40):
                    items[hole] = None
                items[17] = GOOD
                items += [None] * 60 + [LOW_SKILL]  # Món ở cuối túi (ô #121), ngoài lưới 35 ô.
                bag = GameBag(items, sort_pending=mode, delays=lambda: 4.0)
                total = bag.used()
                reason, logs, _tab = run(bag)
                self.assert_safe(bag)
                self.assertEqual(len(kinds(bag, "destroy")), total - 1)
                self.assertEqual([cell["desc"] for cell in bag.cells if cell], [GOOD])
                self.assertEqual(kinds(bag, "buy"), [])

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

    def test_unverified_counter_uses_the_direct_reading(self):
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

    def test_count_not_dropping_after_sort_sorts_and_rereads(self):
        # Món biến mất khỏi lưới nhưng 'Dùng' vẫn tính quá thời gian chờ: Sắp xếp rồi đọc lại cả lưới bằng tooltip
        # (không Hủy lại theo ô cũ), lọc tiếp tới hết.
        bag = GameBag([LOW_SKILL] * 40)
        bag.count_lag = {34: 30.0}
        reason, logs, _tab = run(bag)
        self.assertEqual(len(kinds(bag, "destroy")), 40)
        self.assertEqual(kinds(bag, "double_destroy", "destroy_empty", "buy"), [])
        self.assertIn("Đã hoàn thành 1 đợt", reason)
        self.assertTrue(any("thay vì 5" in line and "bấm Sắp xếp rồi đọc lại cả lưới" in line for line in logs))

    def test_count_never_matching_sorts_once_then_stops(self):
        # 'Dùng' luôn dư 1 dù lưới đã trống: Sắp xếp + đọc lại một lượt, không có tiến triển thì DỪNG, không mua.
        bag = GameBag([LOW_SKILL] * 40)
        bag.count_lag = {34: 1e9}
        reason, logs, _tab = run(bag)
        self.assertEqual(len(kinds(bag, "destroy")), 40)
        self.assertEqual(kinds(bag, "double_destroy", "destroy_empty", "buy"), [])
        self.assertIn("kẹt", reason)
        self.assertEqual(sum("bấm Sắp xếp rồi đọc lại cả lưới" in line for line in logs), 1)

    BAD_READ = {"lines": None, "confirmed": False, "image": None, "attempts": [{}, {}, {}], "empty": False,
                "wait_ms": 6000, "confirm_ms": 1200, "retries": 2, "slot_ms": 7400}

    def test_stop_mid_page_then_restart_immediately_does_not_reread_or_redestroy(self):
        for mode in ("stay", "top", "end"):
            with self.subTest(sort_pending=mode):
                bag = GameBag([LOW_SKILL] * 40, sort_pending=mode)
                reason1, _logs, tab1 = run(bag, reads={20: self.BAD_READ})
                self.assertIn("Ô #21", reason1)
                self.assertEqual(len(kinds(bag, "destroy")), 20)
                rec = tab1._pending_destroys
                self.assertEqual((rec["count"], rec["expected"], rec["slots"]), (20, 20, list(range(20))))
                reason2, logs2, tab2 = run(bag, pending=rec)  # Chạy lại NGAY: 4–5 món cuối còn đang chờ xóa.
                self.assert_safe(bag)
                self.assertEqual(len(kinds(bag, "destroy")), 40)
                self.assertIn("Đã hoàn thành 1 đợt", reason2)
                self.assertTrue(any("Đã xác nhận 20 món Hủy từ lần trước biến mất" in line for line in logs2))
                self.assertIsNone(tab2._pending_destroys)

    def test_restart_with_pending_items_moved_elsewhere_waits_for_the_count(self):
        # Ô đã bấm Hủy (#34, #35) đã trống nhưng 2 món chờ xóa đang ở ô #1, #2: chỉ lưới thì tưởng xong; 'Dùng' giữ lại.
        bag = GameBag([LOW_SKILL] * 32)
        for i in (0, 1):
            bag.cells[i]["gone_at"] = 5.0
        reason, logs, _tab = run(bag, pending={"slots": [33, 34], "expected": 30, "count": 2, "at": 0.0})
        self.assert_safe(bag)
        self.assertEqual(len(kinds(bag, "destroy")), 30)
        self.assertIn("Đã hoàn thành 1 đợt", reason)
        self.assertTrue(any("Dùng 30/130 ≤ 30" in line for line in logs))

    def test_restart_never_accepts_timeout_or_a_still_count(self):
        bag = GameBag([LOW_SKILL] * 32)
        for i in (0, 1):
            bag.cells[i]["gone_at"] = 500.0  # Không bao giờ biến mất trong lúc chạy; số 'Dùng' đứng yên 32.
        reason, _logs, _tab = run(bag, pending={"slots": [0, 1], "expected": 30, "count": 2, "at": 0.0})
        self.assertEqual(kinds(bag, "read", "destroy", "sort", "buy"), [])
        self.assertIn("vẫn có đồ", reason)
        self.assertIn("KHÔNG hủy lại", reason)
        self.assertIn("KHÔNG mua", reason)

    def test_restart_count_still_high_stops(self):
        bag = GameBag([LOW_SKILL] * 32)
        reason, _logs, _tab = run(bag, pending={"slots": [33], "expected": 31, "count": 1, "at": 0.0})
        self.assertEqual(kinds(bag, "read", "destroy", "sort", "buy"), [])
        self.assertIn("vẫn lớn hơn 31", reason)

    def test_old_unconfirmed_destroys_are_read_normally(self):
        bag = GameBag([LOW_SKILL] * 10)
        bag.now = 100.0
        reason, logs, tab = run(bag, pending={"slots": [0], "expected": 9, "count": 1, "at": 0.0})
        self.assertTrue(any("đã qua 100 s" in line for line in logs))
        self.assertEqual(len(kinds(bag, "destroy")), 10)
        self.assertIsNone(tab._pending_destroys)

    def test_restart_after_scrolling_stop_cannot_confirm_positions(self):
        bag = GameBag([LOW_SKILL] * 10)
        reason, _logs, _tab = run(bag, page_mode="scroll", pending={"slots": None, "expected": None, "count": 3,
                                                                     "at": 0.0})
        self.assertEqual(kinds(bag, "read", "destroy", "buy"), [])
        self.assertIn("lăn trang", reason)

    def test_short_plus_one_blips_like_log_13_01_do_not_cause_actions(self):
        # Log DemTuiB 13:01: 4 lần 'Dùng' nhảy +1 khoảng 250 ms (6→7→6 hai lần, 10→11→10, 9→10→8).
        rng = random.Random(5)
        for start in (0.3, 2.0, 50.0):
            with self.subTest(first_blip=start):
                bag = GameBag([LOW_SKILL] * 40, delays=lambda: rng.uniform(3.0, 5.0))
                bag.blips = [(t, t + 0.25) for t in (start, start + 2.017, start + 23.0, start + 30.0)]
                bag.blips += [(t, t + 0.25) for t in range(5, 160, 3)]
                reason, logs, _tab = run(bag)
                self.assert_safe(bag)
                self.assertEqual(len(kinds(bag, "destroy")), 40)
                self.assertIn("Đã hoàn thành 1 đợt", reason)
                self.assertEqual(kinds(bag, "buy"), [])

    def test_blip_from_zero_before_buy_does_not_block_or_rush_the_buy(self):
        bag = GameBag([])
        bag.blips = [(0.2, 0.45), (1.5, 1.75)]
        reason, logs, _tab = run(bag, max_batches=0)
        self.assertEqual(len(kinds(bag, "buy")), 1)
        self.assertEqual(kinds(bag, "read", "sort"), [])

    def test_direct_reading_must_agree_with_the_counter_right_before_buying(self):
        for wrong in ((1, CAP), None):
            with self.subTest(direct=wrong):
                bag = GameBag([])
                seen = []

                def direct(real, seen=seen, wrong=wrong):  # Hai lần đầu là lúc kiểm chứng bộ đếm, sau đó tới bước trước khi mua.
                    seen.append(real)
                    return real if len(seen) <= 2 else wrong
                reason, logs, tab = run(bag, max_batches=0, direct=direct)
                self.assertTrue(any("đã kiểm chứng nguồn Túi B" in line for line in logs))
                self.assertEqual(kinds(bag, "buy", "destroy", "sort"), [])
                self.assertIn("KHÔNG mua", reason)
                self.assertIn("Trước khi mua", reason)

    def test_13_25_empty_bag_with_two_de_vuong_bags_buys(self):
        # Lỗi 13:25: Túi B 0/130, hai Túi Đế Vương 9/100 và 0/100 → phải kiểm chứng, đọc được 0 và mua bình thường.
        bag = GameBag([])
        agent = FakeAgent(bag, extra=[(DE_VUONG, lambda: "9/100"), ("0xf279f9", lambda: "0/10")])
        reason, logs, _tab = run(bag, max_batches=0, agent=agent)
        self.assertTrue(any("đã kiểm chứng nguồn Túi B" in line for line in logs))
        self.assertFalse(any("không còn số mới" in line for line in logs))
        self.assertEqual(len(kinds(bag, "buy")), 1)

    def test_temporary_gap_reverifies_then_continues(self):
        bag = GameBag([LOW_SKILL] * 40)
        agent = FakeAgent(bag, gaps=[(40.0, 44.0)])  # Game ngừng vẽ 4 s giữa lượt 1 (VD bị che/chạy nền).
        reason, logs, _tab = run(bag, agent=agent)
        self.assertIn("Đã hoàn thành 1 đợt", reason)
        self.assertEqual(len(kinds(bag, "destroy")), 40)
        self.assertEqual(kinds(bag, "double_destroy", "read_pending", "buy"), [])

    def test_interruption_during_wait_triggers_bounded_reverify(self):
        bag = GameBag([LOW_SKILL] * 40)
        state = {"t": None}
        original_sort = bag.sort

        def sort_then_gap():
            original_sort()
            if state["t"] is None:
                state["t"] = bag.now
                agent.gaps.append((bag.now, bag.now + 3.5))  # Mất số 3,5 s ngay sau Sắp xếp lượt 1.
        bag.sort = sort_then_gap
        agent = FakeAgent(bag)
        reason, logs, _tab = run(bag, agent=agent)
        self.assertTrue(any("kiểm chứng lại nguồn (còn 1 lần)" in line for line in logs))
        self.assertIn("Đã hoàn thành 1 đợt", reason)
        self.assertEqual(kinds(bag, "double_destroy", "read_pending", "buy"), [])

    def test_lost_counter_that_cannot_be_reverified_stops(self):
        bag = GameBag([LOW_SKILL] * 40)
        original_sort = bag.sort

        def sort_then_close():
            original_sort()
            bag.open = False
        bag.sort = sort_then_close
        reason, logs, _tab = run(bag)
        self.assertEqual(kinds(bag, "buy"), [])
        self.assertIn("không còn số mới hợp lệ", reason)
        self.assertLessEqual(sum("kiểm chứng lại nguồn" in line for line in logs), 2)

    def test_counter_can_be_turned_off(self):
        bag = GameBag([LOW_SKILL] * 10)
        reason, logs, _tab = run(bag, counter_on=False)
        self.assertFalse(any("Bộ đếm Frida" in line for line in logs))
        self.assertIn("Đã hoàn thành 1 đợt", reason)


if __name__ == "__main__":
    unittest.main()
