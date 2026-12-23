"""Phần Túi B của lệnh chạy thử thật (thu_that.py): mua đúng một lượt 5 món, chỉ xử lý đúng 5 món đó.

Từng bước là hàm F7 đang dùng: _perform_buy_batch, _frida_read_slot, _evaluate_tooltip_lines, _perform_destroy_slot,
_handle_good_item. Không chạy vòng _auto_loop, vì vòng đó lọc cả món đã có sẵn trong túi, bấm Sắp xếp và mua nhiều lượt.

Món cũ và món mới phân biệt theo ô: ô có đồ trước khi mua là ô cũ. Sau khi mua phải có thêm đúng 5 ô, 'Dùng' tăng đúng 5, và
bảng của mọi món cũ còn y nguyên; khác một điểm là dừng, không hủy. Mỗi bước chỉ được bấm các nút trong danh sách của bước
đó, mỗi nút một số lần cố định, nên ô cũ, nút Mua lần hai, Sắp xếp, lăn chuột và chuột phải đều bị từ chối.
"""
from __future__ import annotations

import re
import time

import layout_source as layout
from kiem_tra_doc import CURSORLESS_NAMES
from scan_only import frida_read_problem
from tooltip_text import bag_item_lines

QTY = 5
LABEL = "[Thử thật Túi B]"
POPUP, DROP_BOX = "Win_QshopCheckSingle", "Game_DropItem"  # Hộp nhập số lượng mua; hộp hỏi bỏ món.
VK_RETURN = 0x0D
BOARD_S, SETTLE_S = 1.0, 0.25
CURSOR_S, BUY_S, GONE_S, BOX_S = 10.0, 15.0, 6.0, 1.5
TIMED = re.compile(r"\b(ngày|giờ|phút|giây)\b", re.IGNORECASE)  # Dòng đếm giờ tự đổi, không dùng để so món.


def describe_bag_filter(c) -> str:
    rules = [r for r in c.rules if r.enabled and r.name.strip()]
    names = "; ".join(f"{r.name}{f' từ {r.min_value:g}' if r.min_value is not None else ''}"
                      f"{' (bắt buộc)' if r.required else ''}" for r in rules)
    text = f"ít nhất {c.min_matched_rules} OPT trong: {names}"
    if c.sect_filter_enabled and c.selected_sects:
        skills = ", ".join(f"[{s}]{c.sect_skills.get(s, '')}" for s in c.selected_sects)
        text += f" VÀ kỹ năng một trong: {skills} từ +{c.sect_min_level}"
    return text


class BagTrial:
    CONFIG = "bag_config.json"
    TITLE = "Túi B"
    TOTAL_S, HARD_S = 100.0, 120.0
    ALLOW = ("click", "drag", "key", "clear_number", "type_digits", "_press", "_key", "_activate", "set_key")

    def __init__(self, app, guard, report, *, refused):
        self.app, self.tab, self.guard, self.report, self.Refused = app, app.bag_tab, guard, report, refused
        self.clicks, self.armed, self.reason, self.done = 0, False, "", False
        self.items: dict[int, dict] = {}
        self.budget: dict = {}

    def configure(self, path):
        c = type(self.tab.config).load(path)
        if c.keep_move_mode not in ("click", "drag"):
            raise self.Refused("Cấu hình đang để món đạt nằm lại Túi B, không chuyển sang Túi Đế Vương.")
        if c.destroy_order != "item_then_btn" or c.destroy_confirm_point or not c.destroy_press_enter:
            raise self.Refused("Lệnh này chỉ hỗ trợ cách hủy: bấm món, bấm nút Hủy, rồi Enter.")
        c.no_mouse_mode = c.frida_text_mode = c.frida_layout_mode = c.scan_only = True  # arm() mới mở khóa bấm.
        c.frida_text_compare = c.auto_arrange_windows = c.buy_toggle_j = c.beep_on_match = c.save_match_screenshot = False
        c.buy_qty_value, c.max_batches = QTY, 1
        self.tab.config = c
        if problem := self.tab._layout_start_problem():
            raise self.Refused(problem)
        self.shop = self.tab._current_shop_target()
        return c

    # ---- đọc game ----

    def _wait(self, seconds: float) -> None:
        if self.guard.stopped.wait(seconds):
            raise self.Refused(f"Đã dừng: {self.guard.reason or self.reason or 'tool dừng giữa bước'}")

    def _park(self) -> None:
        x, y = self.region[:2]
        self.tab._do_move(x + self.tab._px(40), y - self.tab._px(17))

    def _filled(self) -> set[int]:
        empty = self.tab._scan_only_empty_map(self.region, self.points)
        self._wait(0)
        return {i for i, is_empty in enumerate(empty) if not is_empty}

    def _used(self):
        first, second = (self.tab._read_bag_usage(self.region) for _ in range(2))
        return first if first == second else None

    def _expect_used(self, used: int, when: str) -> None:
        end = time.perf_counter() + GONE_S
        while (seen := self._used()) != (used, self.usage[1]):
            if time.perf_counter() > end:
                raise self.Refused(f"'Dùng' {when} là {seen and f'{seen[0]}/{seen[1]}'}, cần {used}/{self.usage[1]}.")
            self._wait(0.2)

    def _board(self, point, timeout=BOARD_S):
        """Chữ trên bảng game vẽ cho đúng ô này, hai lần hỏi giống nhau; None nếu không có bảng."""
        self.tab._do_move(*point)
        end, previous = time.perf_counter() + timeout, None
        while time.perf_counter() < end:
            self._wait(0.04)
            found = self.tab._layout.snapshot().board_at(point)
            parts = found and found[0].parts
            if parts and parts == previous:
                return parts
            previous = parts
        return None

    @staticmethod
    def _name(parts) -> str:
        text = next((t for i, t in parts if i == 0), "")
        return " ".join(re.sub(r"\^[0-9A-Fa-f]{6}", "", text).split()) or "không rõ tên"

    @staticmethod
    def _same(parts):
        return tuple((i, tuple(line for line in re.split(r"[\r\n]+", t) if not TIMED.search(line))) for i, t in parts)

    def _old_items(self) -> dict[int, tuple]:
        found = {}
        for i in sorted(self.old):
            parts = self._board(self.points[i])
            if parts is None:
                raise self.Refused(f"Ô #{i + 1} có đồ nhưng game không hiện bảng của món, không ghi lại được món cũ.")
            found[i] = parts
        self._park()
        return found

    def _check_old(self, when: str) -> None:
        for i, parts in self._old_items().items():
            if self._same(parts) != self._same(self.old_items[i]):
                raise self.Refused(f"{when}, món cũ ở ô #{i + 1} đổi từ {self._name(self.old_items[i])!r} sang "
                                   f"{self._name(parts)!r}: không phân biệt được món cũ và món mới.")

    def _keep_cell(self) -> int:
        """Ô trống thật của Túi Đế Vương: ảnh trống và rê vào game không hiện bảng nào."""
        empty = self.tab._scan_only_empty_map(self.keep_region, self.keep_points)
        self._wait(0)
        for i, is_empty in enumerate(empty):
            if is_empty and self._board(self.keep_points[i], 0.4) is None:
                self._park()
                self._wait(SETTLE_S)
                return i
        raise self.Refused("Túi Đế Vương không còn ô trống trong phần đang hiện.")

    # ---- xem trước ----

    def preview(self, hwnd: int) -> None:
        tab, guard, note, c = self.tab, self.guard, self.report.note, self.tab.config
        self.hwnd = hwnd
        guard.check(hwnd)
        end = time.perf_counter() + CURSOR_S
        while tab._real_cursor_on_game():
            if time.perf_counter() > end:
                raise self.Refused("Chuột thật đang ở trên game. Hãy đưa ra ngoài.")
            self._wait(0.5)
        guard.dialogs(tab._layout.snapshot())
        frames = tab._layout.cells("bag", tab._layout_wait)
        self.region, self.points = layout.bounds(frames), [f.center for f in frames]
        frames = tab._layout.cells("keep", tab._layout_wait, c.keep_layout_bag)
        self.keep_region, self.keep_points = layout.bounds(frames), [f.center for f in frames]
        buy = tab._layout.point(self.shop, tab._layout_wait)
        tab._layout.point(layout.DESTROY, tab._layout_wait)
        self.old = self._filled()
        self._wait(SETTLE_S)
        if self._filled() != self.old:
            raise self.Refused("Hai lần chụp Túi B thấy số ô có đồ khác nhau.")
        self.report.image("xem_truoc", self._picture())
        self.usage = self._used()
        if self.usage is None or self.usage[0] != len(self.old):
            raise self.Refused(f"'Dùng' đọc được {self.usage and f'{self.usage[0]}/{self.usage[1]}'}, nhưng thấy {len(self.old)} "
                               "ô có đồ trong phần đang hiện. Hãy cuộn túi lên đầu và bấm Sắp xếp rồi chạy lại.")
        free = len(self.points) - len(self.old)
        if free < QTY or self.usage[1] - self.usage[0] < QTY:
            raise self.Refused(f"Túi B chỉ thấy {free} ô trống, cần ít nhất {QTY}.")
        self.old_items = self._old_items()
        item = c.shop_items[c.current_shop_index]
        keep = self._keep_cell()
        note(f"Nhân vật: {guard.name}, PID {guard.pid}")
        note(f"Túi B: Dùng {self.usage[0]}/{self.usage[1]}, {free} ô trống đang hiện. Món cũ, sẽ không bấm vào:")
        for i, parts in self.old_items.items():
            note(f"  ô #{i + 1}: {self._name(parts)}")
            self.report.row(step="món cũ", slot=i + 1, name=self._name(parts), parts=parts)
        if not self.old:
            note("  không có")
        note(f"Sẽ mua: một lượt {QTY} món {item.name!r}, nút Mua số {item.slot} của Shop J ở {buy} px.")
        note(f"Bộ lọc: {describe_bag_filter(c)}")
        note(f"Món đạt: chuyển vào {c.keep_layout_bag}, bắt đầu từ ô #{keep + 1}. Món không đạt: hủy. Chỉ xử lý {QTY} món vừa mua.")

    def _picture(self):
        return self.tab._grab_region(tuple(self.tab._game_geometry()[1]))

    # ---- giới hạn từng cú bấm ----

    def arm(self) -> None:
        """Mở khóa bấm, nhưng mọi thao tác đi qua _gate. Gọi đúng một lần, trong phiên đang mở."""
        cursorless = self.tab._cursorless
        real = {name: getattr(cursorless, name) for name in CURSORLESS_NAMES}

        def gate(name, targets_of, extra=lambda *_a: None):
            def act(*args, **kwargs):
                extra(*args)
                return self._gate(name, targets_of(*args), lambda: real[name](*args, **kwargs))
            setattr(cursorless, name, act)

        def only_qty(text, *_a):
            if str(text) != str(QTY):
                raise self.Refused(f"Tool định gõ số {text!r}, không phải {QTY}.")

        gate("click", lambda point, *_a: [point])
        gate("drag", lambda start, end, *_a: [start, end])
        gate("key", lambda vk, *_a: [vk])
        gate("clear_number", lambda *_a: ["xóa số"])
        gate("type_digits", lambda *_a: ["gõ số"], only_qty)
        self.tab.config.scan_only = False
        self.armed = True

    def _gate(self, action: str, wants, send):
        """Kiểm tra lần cuối, chụp ảnh trước, bấm, chụp ảnh sau. Không đúng danh sách của bước thì không gửi gì."""
        if self.tab._real_cursor_on_game():
            raise self.Refused("Chuột thật đang ở trên game.")
        names = []
        snap = self.tab._layout.snapshot()
        for want in wants:
            target = want if not isinstance(want, tuple) else next(
                (t for t in self.budget if isinstance(t, layout.Target) and snap.frame(t).contains(want)), None)
            if not self.budget.get(target):
                raise self.Refused(f"Bước {self.step} không được phép {action} {want}.")
            names.append(target)
        self._check_boxes(names, snap)
        number = self.clicks + 1
        label = " → ".join("Enter" if n == VK_RETURN else str(n) for n in names)
        self.report.image(f"lan_{number:02d}_truoc", self._picture())
        self.guard.check(self.hwnd)  # Sau cùng, sát cú bấm nhất.
        for target in names:
            self.budget[target] -= 1
        self.clicks = number  # Đếm trước: gửi lỗi giữa chừng vẫn tính là một lần.
        result = send()
        self.report.note(f"ĐÃ BẤM lần {number}: {self.step}, {label}.")
        self.report.row(step="bấm", number=number, phase=self.step, action=action, target=label)
        self.guard.stopped.wait(0.15)
        self.report.image(f"lan_{number:02d}_sau", self._picture())
        return result

    def _check_boxes(self, names, snap) -> None:
        """Trước Enter phải thấy đúng hộp hỏi bỏ món; trước các nút khác không được có hộp hỏi nào."""
        if VK_RETURN not in names:
            inside = layout.CONFIRM in names or layout.QUANTITY in names or any(isinstance(n, str) for n in names)
            self.guard.dialogs(snap, {POPUP} if inside else ())
            return
        end = time.perf_counter() + BOX_S
        while True:
            self.guard.dialogs(snap, {DROP_BOX})
            if any(d["layer"] and d["name"] == DROP_BOX for d in snap.dialogs):
                return
            if time.perf_counter() > end:
                raise self.Refused(f"Không thấy hộp hỏi hủy món ({DROP_BOX}). Không bấm Enter.")
            self._wait(0.1)
            snap = self.tab._layout.snapshot()

    def _allow(self, step: str, budget: dict) -> None:
        self.step, self.budget = step, budget

    # ---- chạy thật ----

    def run(self) -> None:
        self.buy()
        self.read_new()
        for i in sorted(self.items, key=lambda i: not self.items[i]["match"]):  # Cất món đạt trước rồi mới hủy.
            (self.keep if self.items[i]["match"] else self.destroy)(i)
        self._check_old("Sau khi xong")
        kept = sum(item["match"] for item in self.items.values())
        self._expect_used(self.usage[0], "lúc xong")
        self.done = True
        self.reason = f"xong: giữ {kept}, hủy {QTY - kept}; {len(self.old)} món cũ còn nguyên"

    def buy(self) -> None:
        if self._filled() != self.old or self._used() != self.usage:
            raise self.Refused("Túi B vừa đổi so với lúc xem trước. Chưa mua.")
        self._allow("mua", {self.shop: 1, layout.QUANTITY: 1, "xóa số": 1, "gõ số": 1, layout.CONFIRM: 1})
        self.tab._perform_buy_batch()
        self._allow("chờ đồ về", {})
        end, seen = time.perf_counter() + BUY_S, None
        while True:
            self.guard.dialogs(self.tab._layout.snapshot(), {POPUP})
            filled = self._filled()
            if not self.old <= filled:
                raise self.Refused("Có ô cũ bị trống sau khi mua.")
            if filled == seen and len(filled) == len(self.old) + QTY:
                break
            seen = filled
            if len(filled) > len(self.old) + QTY or time.perf_counter() > end:
                raise self.Refused(f"Sau khi mua thấy thêm {len(filled - self.old)} ô có đồ, cần đúng {QTY}. "
                                   "Không mua lại, không hủy.")
        self._expect_used(self.usage[0] + QTY, "sau khi mua")
        self.new = sorted(filled - self.old)
        self._check_old("Sau khi mua")
        self.report.note(f"Đã mua {QTY} món, vào các ô {', '.join(f'#{i + 1}' for i in self.new)}. Món cũ còn nguyên.")

    def read_new(self) -> None:
        """Đọc hết 5 món trước khi hủy hay chuyển món nào: một món đọc không chắc thì chưa mất gì."""
        previous = None
        for i in self.new:
            read = self.tab._frida_read_slot(i, *self.points[i], self.region, previous=previous)
            self._wait(0)
            problem = frida_read_problem(read) or ("" if read["game_board"] else "không theo bảng của game")
            if problem:
                raise self.Refused(f"Món mới ở ô #{i + 1} đọc không chắc: {problem}.")
            previous = read["lines"]
            ev = self.tab._evaluate_tooltip_lines(read["lines"])
            self.items[i] = {"lines": read["lines"], "match": ev.is_match, "ev": ev, "image": read["image"],
                             "end": "chưa xử lý"}
            self.report.image(f"mon_o{i + 1}", read["image"])
            self.report.row(step="đọc", slot=i + 1, lines=read["lines"], match=ev.is_match, why=ev.summary)
            self.report.note(f"Ô #{i + 1}: {'ĐẠT, sẽ chuyển' if ev.is_match else 'không đạt, sẽ hủy'}: "
                             f"{'; '.join(read['lines'])} ({ev.summary})")

    def _recheck(self, i: int) -> None:
        parts = self._board(self.points[i])
        lines = parts and next((found for _i, text in parts if (found := bag_item_lines(text))), None)
        if i in self.old or lines != self.items[i]["lines"]:
            raise self.Refused(f"Món ở ô #{i + 1} không còn đúng là món vừa đọc. Không bấm.")

    def _gone(self, i: int) -> None:
        """Chờ đúng ô này trống, mọi ô khác giữ nguyên."""
        left = self.old | {n for n in self.items if self.items[n]["end"] == "chưa xử lý" and n != i}
        end = time.perf_counter() + GONE_S
        while (filled := self._filled()) != left:
            if not left <= filled:
                raise self.Refused(f"Ô {', '.join(f'#{n + 1}' for n in sorted(left - filled))} vừa trống ngoài ý muốn.")
            if time.perf_counter() > end:
                raise self.Refused(f"Ô #{i + 1} chưa trống sau {GONE_S:g} giây.")
            self._wait(0.2)

    def keep(self, i: int) -> None:
        c, item, k = self.tab.config, self.items[i], self._keep_cell()
        self._recheck(i)
        self._park()  # Bảng của món đang rê có thể vẽ đè lên Túi Đế Vương trong ảnh.
        self._wait(SETTLE_S)
        self._allow(f"chuyển ô #{i + 1} vào Đế Vương ô #{k + 1}",
                    {layout.bag_cell(i): 1, layout.keep_cell(c.keep_layout_bag, k): 2})  # 2: thả lại khi món còn trên chuột.
        self.tab._handle_good_item(i, *self.points[i], item["image"], item["ev"], [self.keep_points[k]])
        self._allow("kiểm tra", {})
        if self.guard.stopped.is_set() and not self.guard.reason:
            raise self.Refused(f"Món đạt ở ô #{i + 1} chưa chuyển được; món có thể đang dính trên chuột, hãy tự thả lại vào túi.")
        self._gone(i)
        parts = self._board(self.keep_points[k])
        if not parts or not any(bag_item_lines(text) == item["lines"] for _i, text in parts):
            raise self.Refused(f"Ô #{k + 1} của Túi Đế Vương không hiện đúng món vừa chuyển.")
        item["end"] = f"đã chuyển vào Đế Vương ô #{k + 1}"

    def destroy(self, i: int) -> None:
        self._recheck(i)
        self._allow(f"hủy ô #{i + 1}", {layout.bag_cell(i): 1, layout.DESTROY: 1, VK_RETURN: 1})
        self.tab._perform_destroy_slot(*self.points[i])
        self._allow("kiểm tra", {})
        self._gone(i)
        self.items[i]["end"] = "đã hủy"

    # ---- gọi từ thu_that.run ----

    def work(self, hwnd: int, real: bool, pause) -> bool:
        """Xem trước rồi bấm trong cùng một phiên Frida. Trả False: không còn gì để chạy trên luồng chính."""
        self.tab._stop_event = self.guard.stopped
        with self.tab._cursorless_session(LABEL), self.tab._frida_text_session(LABEL):
            self.preview(hwnd)
            if real:
                pause()
                self.arm()
                self.run()
        return False

    def summary(self) -> tuple[str, str]:
        lines = [f"đã thao tác {self.clicks} lần"]
        lines += [f"ô #{i + 1}: {'; '.join(item['lines'])} → {'ĐẠT' if item['match'] else 'không đạt'}, {item['end']}"
                  for i, item in sorted(self.items.items())]
        return "XONG" if self.done else "DỪNG GIỮA CHỪNG", ". ".join(lines) + f". Lý do dừng: {self.reason or 'không rõ'}"
