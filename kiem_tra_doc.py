"""Tự kiểm tra phần ĐỌC của tab Vũ Khí và Túi B trên game đang mở, bằng đúng các hàm đọc của tool.

    TNGH-Tool.exe --kiem-tra-doc <PID>          (bản nguồn: python exe/launch.py --kiem-tra-doc <PID>)

Chỉ rê ảo để game hiện bảng của món. Không click, không gõ phím, không đụng chuột thật, không lưu cấu hình, không tự nâng
quyền. Tự dừng trong khoảng một phút. Kết quả: logs/KiemTraDoc/<giờ chạy>/ketqua.txt, kèm ảnh từng món.
"""
from __future__ import annotations

import datetime
import json
import os
import sys
import threading
import time
from pathlib import Path

FLAG = "--kiem-tra-doc"
WEAPON_S, TOTAL_S, HARD_S = 22.0, 55.0, 70.0
SLOT_S = 7.0           # Lâu nhất một ô có thể tốn (3 lần rê đều hỏng): còn ít hơn thì không mở ô mới.
BOARD_S = 0.8
MAX_ITEMS = 5          # Đủ để thấy có và không có bảng so sánh mà vẫn xong trong một phút.
PASS, FAIL, NOTHING = "ĐẠT", "KHÔNG ĐẠT", "CHƯA KIỂM ĐƯỢC"

# Mọi hàm có thể bấm, gõ hoặc dời chuột thật. Bị gọi là lỗi của chính lệnh này: dừng, không gửi gì vào game.
INPUT_NAMES = (
    "click_at", "move_to", "drag_and_drop", "pick_and_place", "right_click", "press_vk", "clear_number_field",
    "type_digits", "select_all_and_type_number", "scroll_at", "weapon_background_click", "background_click_screen_point",
    "background_right_click_screen_point", "background_drag_screen_points", "background_press_vk",
    "background_type_number", "background_clear_number", "background_type_digits", "set_physical_cursor_pos",
    "bring_window_to_front", "center_game_on_current_monitor", "snap_game_window", "_send_mouse_input",
    "_post_left_click", "temporary_cursor_position")
CURSORLESS_NAMES = ("click", "press_until", "right_click", "drag", "wheel", "key", "clear_number", "type_digits", "type_chars",
                    "type_number", "_press", "_key", "_activate")


class InputBlocked(RuntimeError):
    pass


def pid_argument(argv, flag: str = FLAG) -> int | None:
    """PID sau `flag`; None nếu không có cờ này. Sai PID thì ValueError."""
    if flag not in argv:
        return None
    rest = argv[argv.index(flag) + 1:]
    if not rest or not rest[0].isdigit() or int(rest[0]) <= 0:
        raise ValueError(f"Thiếu PID. Cách dùng: {flag} <PID của xajh.exe>")
    return int(rest[0])


def block_input(modules, cursorless, hook, *, allow=()) -> None:
    """Chặn ở tầng thấp nhất, kể cả khi mã đọc sau này lỡ gọi một hàm bấm. allow: hàm lệnh bấm thật cần."""
    def blocked(name):
        def refuse(*_args, **_kwargs):
            raise InputBlocked(f"Lệnh kiểm tra chỉ đọc đã chặn {name}.")
        return refuse
    for module in modules:
        for name in INPUT_NAMES:
            if hasattr(module, name) and name not in allow:
                setattr(module, name, blocked(name))
    for owner, names in ((cursorless, CURSORLESS_NAMES), (hook, ("set_key",))):
        for name in names:
            if name not in allow:
                setattr(owner, name, blocked(name))


class Report:
    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self._lock, self._start = threading.Lock(), time.perf_counter()
        self.results: dict[str, tuple[str, str]] = {}

    def note(self, text: str) -> None:
        with self._lock, open(self.folder / "nhatky.txt", "a", encoding="utf-8") as fh:
            fh.write(f"[{time.perf_counter() - self._start:5.1f} s] {text}\n")

    def row(self, **data) -> None:
        with self._lock, open(self.folder / "mon.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(data, ensure_ascii=False, default=str) + "\n")

    def image(self, name: str, image) -> None:
        if image is not None:
            image.save(self.folder / f"{name}.png", compress_level=1)  # Nhanh: đang giữa lượt chạy.

    def result(self, tab: str, verdict: str, text: str) -> None:
        self.results[tab] = (verdict, text)
        self.note(f"== {tab}: {verdict}. {text}")
        self.save()

    def save(self, ending: str = "Đang chạy…") -> None:
        lines = [f"{tab}: {verdict}. {text}" for tab, (verdict, text) in self.results.items()]
        (self.folder / "ketqua.txt").write_text("\n".join([*lines, ending]) + "\n", encoding="utf-8")

    @property
    def ok(self) -> bool:
        return bool(self.results) and all(verdict == PASS for verdict, _text in self.results.values())


def check_weapon(app, hwnd: int, report: Report, stop: threading.Event) -> None:
    """Như F9 tới ngay trước lúc bấm: tìm nút và ô, rê, đọc, kiểm lại bảng. Đọc hai lần phải ra cùng một món."""
    from copy import deepcopy
    tab = "Vũ Khí"
    cfg = deepcopy(app.config)
    cfg.weapon_hover_mode, cfg.weapon_capture_mode = "virtual", "wgc"
    try:
        app._virtual_hover.attach(hwnd)
        app._weapon_frida_reader().ensure(hwnd)
        target = app._weapon_scan_target(cfg, hwnd)
        button = app._weapon_game_click
        if not button:
            return report.result(tab, NOTHING, "Bảng Đúc lại Thần Khí chưa mở hoặc tool không hỏi được game (xem nhatky.txt). "
                                 "Hãy mở bảng, đặt vũ khí vào ô rồi chạy lại.")
        report.note(f"Nút Đúc lại {button} px, ô vũ khí {target[3]} px, client {target[1]}.")
        found = []
        with app._weapon_capture_session(cfg, target) as wgc:
            for turn in (1, 2):
                start = time.perf_counter()
                reading = app._scan_weapon(cfg, target, stop, None, wgc=wgc)
                if reading is None or stop.is_set():
                    return report.result(tab, FAIL, "Hết thời gian đọc.")
                skill = reading.skill and f"[{reading.skill.sect}]{reading.skill.name}+{reading.skill.level}"
                report.row(tab=tab, turn=turn, ms=round((time.perf_counter() - start) * 1000), opts=reading.lines,
                           skill=skill, frame=reading.detected, issue=reading.issue)
                report.image(f"vu_khi_{turn}", reading.raw)
                if reading.issue:
                    return report.result(tab, FAIL, f"Lần đọc {turn}: {reading.issue}")
                app._confirm_weapon_wgc(cfg, target, reading, wgc, stop)
                found.append((list(reading.lines), skill))
        if found[0] != found[1]:
            return report.result(tab, FAIL, f"Hai lần đọc khác nhau: {found[0]} và {found[1]}.")
        opts, skill = found[0]
        report.result(tab, PASS, f"{len(opts)} OPT: {'; '.join(opts)}; kỹ năng {skill}. Hai lần đọc giống nhau, nút Đúc lại "
                      f"theo game ở {button} px, không bấm.")
    except Exception as exc:
        report.result(tab, FAIL, f"{type(exc).__name__}: {exc}")
    finally:
        if app._frida_weapon is not None:
            app._frida_weapon.detach("Xong kiểm tra Vũ Khí.")
        app._virtual_hover.detach("Xong kiểm tra Vũ Khí.")


def _peek(tab, point, stop):
    """(4 OPT + kỹ năng trên bảng của ô hoặc None, có bảng so sánh, có bảng). Chỉ để chọn món đáng đọc."""
    from tooltip_text import bag_item_lines
    tab._do_move(*point)
    end = time.perf_counter() + BOARD_S
    while time.perf_counter() < end and not stop.wait(0.04):
        found = tab._boards.snapshot().board_at(point)
        if found is not None:
            panel, comparing = found
            return next((lines for _i, text in panel.parts if (lines := bag_item_lines(text))), None), comparing, True
    return None, False, False


def check_bag(tab, report: Report, stop: threading.Event, deadline: float) -> None:
    """Như F7 lúc đọc từng ô, ở mọi túi đang mở. Túi Đế Vương chỉ để có thêm món thử, F7 không lọc túi đó."""
    import layout_source as layout
    from scan_only import frida_read_problem
    name, label = "Túi B", "[Tự kiểm tra]"
    c = tab.config
    c.no_mouse_mode = c.frida_text_mode = c.frida_layout_mode = c.scan_only = True
    c.no_mouse_click_style, c.frida_text_compare = "plain", False
    tab._stop_event = stop
    left = lambda: deadline - time.perf_counter()
    good, bad, compared, opened, others = 0, [], 0, [], 0
    try:
        with tab._cursorless_session(label), tab._frida_text_session(label):
            while tab._real_cursor_on_game() and left() > SLOT_S:
                report.note("Chuột thật đang ở trên game, chờ đưa ra ngoài.")
                if stop.wait(1.0):
                    break
            for kind, bag, title in (("bag", None, "Túi B"), *(("keep", b, b) for b in layout.KEEP_BAGS)):
                try:
                    frames = tab._layout.cells(kind, stop.wait, bag, timeout=0.5)
                except layout.StopProbe as exc:
                    report.note(f"{title}: {exc}")
                    continue
                region, points = layout.bounds(frames), [f.center for f in frames]
                empty = tab._scan_only_empty_map(region, points)
                if empty is None:
                    break
                opened.append(title)
                report.note(f"{title}: thấy {empty.count(False)}/{len(points)} ô có đồ.")
                previous = None
                for idx in (i for i, is_empty in enumerate(empty) if not is_empty):
                    if stop.is_set() or left() < SLOT_S or good + len(bad) >= MAX_ITEMS:
                        break
                    expected, comparing, shown = _peek(tab, points[idx], stop)
                    # Rê ra ngoài cho bảng tắt, để lần đọc thật bắt đầu như trong F7.
                    tab._do_move(region[0] + tab._px(40), region[1] - tab._px(17))
                    stop.wait(0.3)
                    if expected is None:
                        others += 1
                        report.row(tab=name, bag=title, slot=idx + 1, board=shown, compare=comparing, skipped=True)
                        continue
                    read = tab._frida_read_slot(idx, *points[idx], region, previous=previous)
                    if read is None:
                        break
                    problem = frida_read_problem(read)
                    if not problem and read["lines"] != expected:
                        problem = f"kết quả {read['lines']} khác bảng game {expected}"
                    if not problem and not read["game_board"]:
                        problem = "đọc được nhưng không theo bảng của game"
                    report.row(tab=name, bag=title, slot=idx + 1, compare=comparing, lines=read["lines"], board=expected,
                               ms=read["slot_ms"], retries=read["retries"], problem=problem)
                    report.image(f"tui_{title}_o{idx + 1}", read["image"])
                    previous = read["lines"]
                    if problem:
                        bad.append(f"{title} ô #{idx + 1}: {problem}")
                    else:
                        good, compared = good + 1, compared + comparing
                        report.note(f"{title} ô #{idx + 1}: {'; '.join(read['lines'])}"
                                    f"{' (có bảng so sánh)' if comparing else ''}, {read['slot_ms']} ms.")
        if bad:
            report.result(name, FAIL, f"{len(bad)} món đọc hỏng, {good} món đúng. " + " | ".join(bad))
        elif not opened:
            report.result(name, NOTHING, "Chưa mở Túi B hoặc Túi Đế Vương (xem nhatky.txt).")
        elif not good:
            report.result(name, NOTHING, f"Đã mở {', '.join(opened)} nhưng không có món đủ 4 OPT + kỹ năng để đọc "
                          f"({others} món loại khác).")
        else:
            report.result(name, PASS, f"{good} món đúng với bảng game, {compared} món trong đó có bảng so sánh với món đang "
                          f"mặc{'' if compared else ' (chưa thử được trường hợp có bảng so sánh)'}; bỏ qua {others} món "
                          f"không đủ 4 OPT + kỹ năng. Túi đã mở: {', '.join(opened)}.")
    except Exception as exc:
        report.result(name, FAIL, f"{type(exc).__name__}: {exc}")


def open_app(app_module, pid: int, report: Report, *, allow=()):
    """Mở đúng app của tool nhưng ẩn cửa sổ, khóa một PID, chặn mọi hàm bấm ngoài `allow`, không hỏi, không phím tắt."""
    import tkinter.messagebox as boxes

    import bag_cursorless
    import bag_filter_tab
    import tu_linh_tab
    import virtual_hover
    import win_input
    from game_target import GameTarget

    report.note(f"PID {pid}, quyền Admin: {'có' if win_input.is_admin() else 'KHÔNG'}, tool: {sys.executable}")
    block_input((win_input, app_module, bag_filter_tab, tu_linh_tab), bag_cursorless.CursorlessInput,
                virtual_hover.VirtualHoverHook, allow=allow)
    for name in ("showinfo", "showwarning", "showerror"):  # Không ai bấm OK: hộp thoại sẽ làm treo lệnh.
        setattr(boxes, name, lambda title="", message="", **_kw: report.note(f"[{title}] {message}"))
    for name in ("askyesno", "askokcancel", "askretrycancel", "askquestion"):
        setattr(boxes, name, lambda *_a, **_kw: False)
    ui = app_module.AutoTayLuyenApp
    ui._start_hotkey_listener = ui._warmup_ocr_async = lambda self: None
    # Đúng PID được giao, không bao giờ rơi sang cửa sổ game khác; không đọc và không ghi game_target.json.
    app_module.GameTarget = type("OnePid", (GameTarget,), {
        "load": classmethod(lambda cls, *_a, **_kw: cls(pid)), "save": lambda self: None})
    root = app_module.tk.Tk()
    root.withdraw()
    app = ui(root)
    for owner in (app, app.bag_tab):
        owner._log = lambda message, *_rest: report.note(str(message))
    return root, app


def close_hooks(seconds: float = 5.0, *, note=None, pid: int = 0) -> None:
    """Đóng phiên Frida thì mọi hook trong game mất theo. Không chờ quá `seconds`."""
    from frida_session import SHARED, low_space_note
    closer = threading.Thread(target=SHARED.close, daemon=True)
    closer.start()
    closer.join(seconds)
    if note and (space := low_space_note(pid)):
        note(f"Frida: sau khi đóng phiên, {space}.")


def run(app_module, pid: int, *, only=None, folder: str = "KiemTraDoc", total: float = TOTAL_S, hard: float = HARD_S) -> int:
    """Chạy trên luồng chính (Tk). Trả mã thoát: 0 đạt hết, 1 còn lại. only: thay hai phần kiểm tra bằng một phần khác."""
    import win_input
    from app_logger import LOGS_DIR

    report = Report(LOGS_DIR / folder / f"{datetime.datetime.now():%Y%m%d_%H%M%S}")
    report.save()
    root, app = open_app(app_module, pid, report)
    weapon_stop, bag_stop = threading.Event(), threading.Event()
    start = time.perf_counter()

    def too_long() -> None:
        report.save(f"QUÁ {hard:.0f} GIÂY: đã buộc dừng.")
        close_hooks()
        os._exit(3)

    def worker() -> None:
        try:
            win_input.enable_thread_dpi_awareness()
            hwnd = app.game_target.resolve_hwnd()
            if not hwnd:
                report.result("Game", FAIL, f"Không thấy cửa sổ xajh.exe có PID {pid}.")
                return
            if only is not None:
                only(app.bag_tab, report, bag_stop, start + total)
                return
            check_weapon(app, hwnd, report, weapon_stop)
            check_bag(app.bag_tab, report, bag_stop, start + total)
        except Exception as exc:
            report.result("Lệnh kiểm tra", FAIL, f"{type(exc).__name__}: {exc}")
        finally:
            root.after(0, root.quit)

    timers = [threading.Timer(WEAPON_S, weapon_stop.set), threading.Timer(total, bag_stop.set),
              threading.Timer(hard, too_long)]
    for timer in timers:
        timer.daemon = True
        timer.start()
    threading.Thread(target=worker, daemon=True).start()
    root.mainloop()
    root.update()
    close_hooks(note=report.note, pid=pid)
    timers[-1].cancel()
    report.save(f"Xong sau {time.perf_counter() - start:.0f} giây, đã gỡ hook.{'' if only else ' Chưa kiểm tab Tứ Linh.'}")
    return 0 if report.ok else 1
