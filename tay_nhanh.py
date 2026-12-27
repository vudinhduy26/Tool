"""Vòng tẩy nhanh của tab Vũ Khí. Chỉ chạy khi bật ô "Tẩy nhanh"; tắt ô đó thì app._auto_loop chạy y như trước.

Hai mức, tự chọn trong lúc chạy:
  1. Vẫn rê: bấm xong, chờ game xử lý xong cú bấm rồi rê ngay (game luôn đợi khoảng nửa giây mới hiện bảng, để khoảng đó
     chạy cùng lúc với lúc máy chủ trả kết quả), và kiểm trước khi bấm bằng MỘT bản chụp giao diện.
  2. Đọc bộ nhớ (vu_khi_bo_nho.py): chờ đúng lúc dữ liệu OPT của món đổi. Chỉ dùng cho phần đã được bảng thật xác nhận;
     món đạt luôn phải rê để đối chiếu. Bộ nhớ lệch bảng một lần là về mức 1 tới hết lượt chạy.

Không nới gì so với cách thường: không có kết quả MỚI, đủ dòng và chắc chắn thì dừng, không bấm tiếp.

Bấm lại: game có lúc nhận cú bấm mà nút không chạy. Tool đếm số yêu cầu tẩy game tự gửi lên máy chủ (LayoutReader.rolls).
Đếm không tăng nghĩa là cú bấm đó chưa thành yêu cầu nào, nên không thể có kết quả tới muộn: chỉ khi đó, và món còn y
nguyên cả trong bộ nhớ lẫn trên bảng vừa rê, mới bấm lại. Đã gửi mà chưa có kết quả thì không bao giờ bấm lại.
"""
from __future__ import annotations

import time
from dataclasses import replace

from PIL import Image

import app_logger
from frida_tooltip import TooltipItem, parse_latest
from loc_loat import plain
from layout_source import artifact_material
from quantity_source import StopProbe
from vu_khi_bo_nho import StepTimer, WeaponMemory, check_board
from weapon_scan import OPT_COUNT, WeaponReading, parse_weapon_skill

UP = "dispatch:514"      # Bộ đếm WM_LBUTTONUP mà game đã nhận, trong virtual_hover.
FRAMES_S = 0.035         # Thêm khoảng hai khung hình để game xử lý xong cú bấm.
SETTLE_S = 0.0           # Chờ thêm trước khi rê ở mức 1; tự tăng nếu rê sớm quá toàn gặp kết quả cũ.
SETTLE_STEP_S = 0.15
MAX_AGAIN = 2            # Số lần bấm lại liên tiếp cho một lần tẩy.
MAX_LATE = 3             # Số lần đọc lại khi món đổi đúng lúc sắp bấm lại.
CHANGED = object()       # Món đã đổi: đọc và xét như kết quả bình thường.
OLD = ("vẫn đọc ra kết quả cũ (giống trước khi bấm): có thể chưa bấm được, hết nguyên liệu hoặc có hộp thoại che. "
       "Đã dừng, không bấm tẩy tiếp.")


def open_boxes(snap) -> set[tuple]:
    """Các hộp đang hiện, trừ bảng thuộc tính và hình món dính chuột."""
    return {(d["id"], d["name"]) for d in snap.dialogs if d["layer"] and d["kind"] not in ("hint", "drag")}


def parse(records):
    return parse_latest(records, opt_count=OPT_COUNT, need_skill=True)


def fast_problem(cfg, game_click, wgc) -> str:
    """Vì sao lượt chạy này không tẩy nhanh được; rỗng = được."""
    if cfg.effective_weapon_hover_mode != "virtual":
        return "Kiểu rê không phải Rê ảo"
    if cfg.click_mode != "background":
        return "Kiểu click không phải Click ngầm"
    if wgc is None:
        return "Chụp ảnh xác nhận không phải WGC"
    return "" if game_click else "không thấy bảng Đúc lại Thần Khí của game đang mở"


def board_lines(reading) -> list[str]:
    """Các OPT rồi dòng kỹ năng, đúng chữ đã đọc."""
    return reading.text_key.split("\n")


def open_memory(app, hwnd: int) -> WeaponMemory:
    """Bộ nhớ của PID đang gắn; giữ lại giữa các lượt chạy để khỏi đối chiếu lại từ đầu."""
    game = app._weapon_frida_reader().game()
    if game is None:
        raise StopProbe("chưa hỏi được giao diện game")
    memory = getattr(app, "_weapon_memory", None)
    if memory is not None and (memory.broken or memory.pid != game[0]):
        memory.close()
        memory = None
    if memory is None:
        memory = WeaponMemory.open(*game)
    app._weapon_memory = memory
    return memory


def compare_once(app, hwnd: int, reading) -> str:
    """Cho Test đọc: so bảng vừa đọc với bộ nhớ, không bấm gì."""
    try:
        memory = open_memory(app, hwnd)
        snap = app._weapon_frida_reader().snapshot(hwnd)
        if snap is None:
            raise StopProbe("không hỏi được giao diện game")
        state = memory.read(memory.control(snap))
        problem = memory.compare(state, board_lines(reading))
        if problem:
            memory.save_mismatch(app_logger.LOGS_DIR, state, board_lines(reading))
            return f"Bộ nhớ LỆCH bảng thật, tẩy nhanh sẽ chỉ dùng cách rê. {problem}"
        return "Bộ nhớ KHỚP bảng thật: đủ OPT và kỹ năng."
    except (OSError, ValueError, StopProbe) as exc:
        return f"Chưa so được bộ nhớ với bảng thật: {exc}"


class FastRun:
    def __init__(self, app, cfg, target, stop, wgc, point):
        self.app, self.cfg, self.target, self.stop, self.wgc, self.point = app, cfg, target, stop, wgc, point
        self.hwnd, self.client, self.region, self.hover = target
        self.reader = app._weapon_frida_reader()
        self.log = app._log_from_thread
        self.steps = StepTimer(self.log, "tẩy nhanh")
        self.settle = SETTLE_S
        self.memory = None
        self.control = 0
        self.boxes: set[tuple] = set()   # Các hộp đang hiện lúc sắp bấm.

    # ---- đọc ----

    def _open(self) -> None:
        try:
            self.memory = open_memory(self.app, self.hwnd)
            self.control = self.memory.control(self._snapshot())
            self.log("Tẩy nhanh: đọc được bộ nhớ game, đang đối chiếu với bảng thật trước khi dùng.")
            if self.reader.rolls(self.hwnd) is None:
                self.log("Tẩy nhanh: không đếm được yêu cầu tẩy game gửi, nên sẽ không tự bấm lại khi game bỏ lỡ cú bấm.")
        except (OSError, ValueError, StopProbe) as exc:
            self.memory = None
            self.log(f"Tẩy nhanh: không đọc được bộ nhớ game ({exc}). Vẫn rê để đọc, chỉ bỏ các khoảng chờ thừa.")

    def _snapshot(self):
        snap = self.reader.snapshot(self.hwnd)
        if snap is None:
            raise StopProbe("không hỏi được giao diện game")
        return snap

    def _board(self, previous=None):
        """Rê và đọc bảng thật."""
        self.app._capture_s = 0.0
        reading = self.app._scan_weapon(self.cfg, self.target, self.stop, previous, wgc=self.wgc)
        self.steps.mark("rê và đọc bảng", {"chờ game hiện bảng": reading.elapsed if reading is not None else 0.0,
                                           "chụp ảnh": self.app._capture_s})
        return reading

    def _verified(self, reading):
        """Món trong bộ nhớ khi nó khớp bảng vừa đọc; None = không dùng bộ nhớ nữa trong lượt này."""
        if self.memory is None or reading.issue:
            return None
        try:
            state = self.memory.read(self.control)
            problem = self.memory.compare(state, board_lines(reading))
        except StopProbe as exc:
            state, problem = None, str(exc)
        if not problem:
            return state
        if state is not None:
            self.memory.save_mismatch(app_logger.LOGS_DIR, state, board_lines(reading))
        self.memory = None
        self.log(f"Tẩy nhanh: bộ nhớ không khớp bảng thật, từ đây chỉ dùng cách rê. {problem}")
        return None

    def _from_memory(self, state, seconds: float) -> WeaponReading:
        opts, line = self.memory.lines(state)
        skill = parse_weapon_skill(line)
        blank = Image.new("RGB", (max(1, self.region[2]), max(1, self.region[3])), (15, 23, 42))
        return WeaponReading(blank, blank, list(opts), skill, seconds,
                             "" if skill else f"[Bộ nhớ] không tách được tên/cấp kỹ năng «{line}».",
                             text_key="\n".join((*opts, line)))

    def _old(self, reading, previous):
        """Bảng vẫn đúng các dòng trước khi bấm thì không phải kết quả mới. Không xét thứ tự dòng."""
        if not reading.issue and plain(board_lines(reading)) == plain(board_lines(previous)):
            return replace(reading, issue=OLD)
        return reading

    def _after_click(self, previous, before, ups: int):
        """(kết quả sau lần bấm, món trong bộ nhớ hoặc None)."""
        if self.memory is None or before is None:
            return self._after_click_by_hover(previous, ups)
        start = time.perf_counter()
        state = self.memory.wait_new(self.control, before, self.cfg.weapon_change_timeout, self.stop.wait)
        seconds = time.perf_counter() - start
        self.steps.mark("chờ món đổi OPT")
        if self.stop.is_set():
            return None, None
        if state is not None:
            why = self.memory.must_check(state)
            if not why:
                reading = self._from_memory(state, seconds)
                found = self.app._evaluate_weapon(self.cfg, reading)
                if not found.is_match and not found.issue:
                    self.memory.unchecked += 1
                    *opts, skill = board_lines(reading)
                    self.log(f"[Bộ nhớ Vũ Khí] món đổi sau {seconds * 1000:.0f} ms | OPT: {' ; '.join(opts)} | Kỹ năng: {skill}")
                    return reading, state
                why = "món đạt theo bộ nhớ" if found.is_match else found.issue
            self.log(f"[Bộ nhớ Vũ Khí] món đổi sau {seconds * 1000:.0f} ms, rê để đối chiếu với bảng thật: {why}.")
        # Không đưa kết quả trước vào lần rê này: nó có thể đến từ bộ nhớ, thứ tự dòng khác bảng. So ở _old().
        reading = self._board()
        if reading is None:
            return None, None
        reading = self._old(reading, previous)
        found = self._verified(reading)
        if state is None and not reading.issue and found is None:
            reading = replace(reading, issue="Bộ nhớ báo món chưa đổi nhưng bảng thật đã khác, không chắc kết quả nào mới. "
                                             "Đã dừng, không bấm tẩy tiếp.")
        return reading, found

    def _after_click_by_hover(self, previous, ups: int):
        if self._click_handled(ups):
            return None, None
        self.steps.mark("chờ game nhận cú bấm")
        if self.settle and self.stop.wait(self.settle):
            return None, None
        self.steps.mark("chờ thêm trước khi rê")
        reading = self._board(previous)
        if reading is None:
            return None, None
        tries = self.reader.last_attempts
        if len(tries) > 1 and tries[0].get("same_as_previous") and self.settle < self.cfg.delay_after_click:
            self.settle = min(self.settle + SETTLE_STEP_S, self.cfg.delay_after_click)
            self.log(f"Tẩy nhanh: rê sớm quá còn gặp kết quả cũ, từ lần sau chờ thêm {self.settle:.2f} s trước khi rê.")
        return self._old(reading, previous), None

    def _ups(self) -> int:
        return int((self.app._virtual_hover.stats().get("msgs") or {}).get(UP, 0))

    def _click_handled(self, before: int) -> bool:
        """Chờ game nhận xong cú bấm rồi mới dời chuột giả đi. Không thấy thì chờ đủ như cách thường. True = bị dừng."""
        deadline = time.perf_counter() + self.cfg.delay_after_click
        while time.perf_counter() < deadline:
            if self._ups() > before:
                return self.stop.wait(FRAMES_S)
            if self.stop.wait(0.01):
                return True
        return self.stop.is_set()

    # ---- bấm lại khi game bỏ lỡ cú bấm ----

    def _result(self, previous, before, ups: int, sent):
        """Như _after_click, và bấm lại khi chắc chắn game chưa gửi yêu cầu nào cho cú bấm vừa rồi."""
        again = late = 0
        while True:
            reading, state = self._after_click(previous, before, ups)
            if reading is None or self.stop.is_set():
                return None, None
            if again:
                now = self.reader.rolls(self.hwnd)
                if sent is None or now is None or now[:-1] != sent[:-1] or now[-1] - sent[-1] > 1:
                    # Không được xảy ra: mỗi lần bấm lại chỉ khi chưa có yêu cầu nào. Có thì món còn có thể đổi thêm.
                    return replace(reading, issue="Sau khi bấm lại không chắc game chỉ gửi một yêu cầu tẩy "
                                                  f"({sent} -> {now}). Đã dừng, không bấm tẩy tiếp."), None
            if reading.issue != OLD:
                return reading, state
            why = self._why_not_again(reading, before, ups, sent)
            if why is CHANGED and late < MAX_LATE:
                late += 1
                self.log(f"Lần #{self.app._click_count}: món đã đổi trong lúc kiểm để bấm lại, xét món mới, không bấm.")
                continue
            if why is CHANGED:
                why = "món đổi liên tục trong lúc kiểm"
            if why:
                return replace(reading, issue=f"{OLD} Không tự bấm lại vì {why}."), None
            if again >= MAX_AGAIN:
                return replace(reading, issue=f"{OLD} Đã tự bấm lại {again} lần mà game vẫn không gửi yêu cầu tẩy."), None
            mark = f"Lần #{self.app._click_count}, bấm lại {again + 1}/{MAX_AGAIN}"
            self.log(f"{mark}: game chưa gửi yêu cầu tẩy nào cho cú bấm trước, món còn y nguyên trong bộ nhớ và trên bảng.")
            handled = self._ups()
            if self.stop.is_set():
                return None, None
            if self.app._press_weapon_button(self.cfg, self.stop, self.hwnd, self.point, again=mark,
                                             ready=lambda: self._untouched(before, sent)):
                again, ups = again + 1, handled
            else:
                late += 1
                self.log(f"{mark}: đổi ngay trước khi bấm nên không bấm, đọc lại món.")
                if late > MAX_LATE:
                    return replace(reading, issue=f"{OLD} Không tự bấm lại vì không chắc món còn đứng yên."), None
            self.steps.mark("bấm lại")

    def _untouched(self, before, sent) -> bool:
        """Câu hỏi cuối, sát lúc bấm: chưa có yêu cầu tẩy nào và món trong bộ nhớ còn y nguyên."""
        try:
            return self.memory.same(self.memory.read(self.control), before) and self.reader.rolls(self.hwnd) == sent
        except StopProbe:
            return False

    def _why_not_again(self, reading, before, ups: int, sent):
        """Vì sao không được bấm lại; rỗng = được. CHANGED: món đã đổi."""
        if self.memory is None or before is None:
            return "không đọc được bộ nhớ game để chắc món chưa đổi"
        try:
            state = self.memory.read(self.control)
            if not self.memory.same(state, before):
                return CHANGED
            problem = self.memory.compare(state, board_lines(reading))
            if problem:
                self.memory.save_mismatch(app_logger.LOGS_DIR, state, board_lines(reading))
                return f"bộ nhớ và bảng thật không khớp nhau: {problem}"
            if self.memory.lines(state) is None:
                return "chưa đọc đủ dòng và kỹ năng"
            if self._ups() <= ups:
                return "game chưa xử lý xong cú bấm trước"
            now = self.reader.rolls(self.hwnd)
            if sent is None or now is None or now[:-1] != sent[:-1]:
                return "không đếm được yêu cầu tẩy game gửi"
            if now != sent:
                return "game đã gửi yêu cầu tẩy lên máy chủ mà chưa thấy kết quả, bấm lại có thể thành hai lần tẩy"
            self.wgc.verify()
            self.app._check_weapon_view(self.hwnd, self.client, (*self.point, 1, 1), require_foreground=False)
            problem = self.reader.problem(self.hwnd)
            if problem:
                return problem
            snap = self._snapshot()
            check_board(snap, self.point, self.hover)
            new = sorted(name or "không tên" for _id, name in open_boxes(snap) - self.boxes)
            if new:
                return f"có hộp mới hiện: {', '.join(new)}"
            have, need = artifact_material(snap)
            if have < need:
                return f"hết nguyên liệu ({have}/{need})"
            *opts, skill = board_lines(reading)
            if self.reader.shows(snap, TooltipItem(tuple(opts), skill), parse) is not True:
                return "bảng thuộc tính của món không còn hiện"
            self.control = self.memory.control(snap)
            return "" if self.memory.same(self.memory.read(self.control), before) else CHANGED
        except (StopProbe, OSError) as exc:
            return str(exc).rstrip(".")

    # ---- bấm ----

    def _ready(self, reading, state) -> None:
        """Ngay trước khi bấm: đúng cửa sổ, đúng PID, bảng còn mở, nút đúng chỗ, món còn y nguyên. Sai thì ném lỗi."""
        app = self.app
        self.wgc.verify()
        app._check_weapon_view(self.hwnd, self.client, (*self.point, 1, 1), require_foreground=False)
        problem = self.reader.problem(self.hwnd)
        if problem:
            raise ValueError(f"{problem}. Không bấm.")
        try:
            snap = self._snapshot()
            check_board(snap, self.point, self.hover)
            self.boxes = open_boxes(snap)
            if state is not None:
                self.control = self.memory.control(snap)
                if not self.memory.same(self.memory.read(self.control), state):
                    raise StopProbe("món trong ô vũ khí đã đổi")
                return
            *opts, skill = board_lines(reading)
            shown = self.reader.shows(snap, TooltipItem(tuple(opts), skill), parse)
        except StopProbe as exc:
            raise ValueError(f"Bảng Đúc lại Thần Khí: {exc}. Không bấm.") from exc
        if shown is False:
            raise ValueError("Bảng thuộc tính đã mất hoặc đổi món trước khi bấm. Không bấm.")
        if shown is None:
            app._confirm_weapon_wgc(self.cfg, self.target, reading, self.wgc, self.stop)

    def run(self) -> None:
        try:
            self._loop()
        finally:
            self.steps.report()

    def _loop(self) -> None:
        app, cfg, stop = self.app, self.cfg, self.stop
        self._open()
        # Cửa sổ game dời chỗ ngay sau khi bấm thì vòng này chạy lại từ đầu: vẫn phải đợi kết quả MỚI của lần bấm đó.
        pending = getattr(app, "_fast_pending", None)
        previous = pending
        reading = self._board(previous)
        if reading is None:
            return
        if previous is not None:
            reading = self._old(reading, previous)
        state = self._verified(reading)
        while not stop.is_set():
            app._check_weapon_view(self.hwnd, self.client, self.region, require_foreground=False)
            found = app._evaluate_weapon(cfg, reading)
            app._post_weapon_run(stop, app._on_iteration_ui, reading, found, app._click_count)
            if found.issue:
                tail = (" Dừng vì chưa đọc chắc thuộc tính sau khi chờ. Có thể hết nguyên liệu, có hộp thoại che hoặc game "
                        "lag nặng." if previous is not None and reading.issue and not reading.issue.startswith(OLD) else "")
                app._post_weapon_run(stop, app.stop_auto, found.issue + tail)
                return
            app._fast_pending = None
            if found.is_match:
                app._on_match_found(reading.raw, found, cfg, stop)
                return
            if cfg.max_clicks > 0 and app._click_count >= cfg.max_clicks:
                app._post_weapon_run(stop, app.stop_auto, f"Đã đạt giới hạn {cfg.max_clicks} lần bấm.")
                return
            self.steps.mark("xét kết quả")
            if state is not None and previous is not None:
                # Đọc bằng bộ nhớ thì không còn khoảng chờ nào khác giữa hai lần bấm.
                if stop.wait(cfg.delay_between_loops):
                    return
                self.steps.mark("nghỉ vòng")
            self._ready(reading, state)
            ups, sent = self._ups(), self.reader.rolls(self.hwnd)
            self.steps.mark("kiểm lại trước khi bấm")
            if stop.is_set():
                return
            app._press_weapon_button(cfg, stop, self.hwnd, self.point)
            app._click_count += 1
            app._fast_pending = previous = reading
            self.steps.mark("bấm")
            self.steps.end_roll()
            reading, state = self._result(previous, state, ups, sent)
            if reading is None or stop.is_set():
                return
