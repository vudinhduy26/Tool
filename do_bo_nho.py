"""Dò chỉ đọc: OPT và kỹ năng của từng ô Túi B đọc thẳng từ bộ nhớ game, in cạnh kết quả rê để đối chiếu.

    TNGH-Tool.exe --do-bo-nho <PID>          (bản nguồn: python exe/launch.py --do-bo-nho <PID>)

Trước khi chạy: mở Túi B, đưa chuột thật ra ngoài cửa sổ game, tắt tool chính.
Phần bộ nhớ chỉ dùng ReadProcessMemory. Phần rê giống hệt F7 lúc đọc: rê ảo để game hiện bảng. Không click, không gõ phím,
không gọi hàm của game, không gửi gói tin. Tự dừng trong khoảng hai phút rưỡi.
Kết quả: logs/DoBoNho/<giờ chạy>/ketqua.txt và doichieu.txt. So 4 OPT, kỹ năng và tên món, không xét thứ tự; dòng gốc của món
in riêng, không so. Kết quả chỉ để đối chiếu, F7 không đọc các tệp này.
"""
from __future__ import annotations

import time
from collections import Counter

from bag_memory import BagMemory, ProcessReader, game_base
from fast_destroy import same_name
from kiem_tra_doc import FAIL, NOTHING, PASS, Report, SLOT_S
from loc_loat import plain

FLAG = "--do-bo-nho"
NAME = "Đối chiếu bộ nhớ Túi B"
TOTAL_S, HARD_S = 150.0, 165.0
SAME, DIFFERENT, UNKNOWN = "KHỚP", "KHÁC", "KHÔNG SO"


def judge(item, hovered, title: str) -> str:
    """item: món trong bộ nhớ hoặc None nếu không đọc được; hovered: 4 OPT + kỹ năng trên bảng game hoặc None."""
    if item is None or hovered is None:
        return UNKNOWN
    return SAME if plain(item.lines) == plain(hovered) and same_name(item.name, title) else DIFFERENT


def check(tab, report: Report, stop, deadline: float, *, reader=ProcessReader, base_of=game_base) -> None:
    import layout_source as layout
    c = tab.config
    c.no_mouse_mode = c.frida_text_mode = c.frida_layout_mode = c.scan_only = True
    c.no_mouse_click_style, c.frida_text_compare = "plain", False
    tab._stop_event = stop
    table, tally, kinds, changed, memory_ms, read = [], Counter(), {}, 0, 0, None
    try:
        with tab._cursorless_session("[Đối chiếu]"), tab._frida_text_session("[Đối chiếu]"):
            while tab._real_cursor_on_game() and deadline - time.perf_counter() > SLOT_S:
                report.note("Chuột thật đang ở trên game, chờ đưa ra ngoài.")
                if stop.wait(1.0):
                    break
            frames = tab._layout.cells("bag", stop.wait, timeout=0.5)
            tab._check_leftover()  # Hộp hỏi còn mở thì game không hiện bảng khi rê.
            region, points = layout.bounds(frames), [f.center for f in frames]
            pid = tab._layout.pid
            read = reader(pid)
            memory = BagMemory(read, base_of(pid), tab._layout.digest)
            every = range(len(points))
            start = time.perf_counter()
            before = memory.cells(tab._layout.snapshot().dialog("bag"), every)
            memory_ms = round((time.perf_counter() - start) * 1000)
            report.note(f"Đọc bộ nhớ {len(points)} ô hết {memory_ms} ms, trước khi rê ô nào.")
            previous = None
            for index, cell in enumerate(before):
                slot, _pack, address, item, error = cell
                if stop.is_set() or deadline - time.perf_counter() < SLOT_S:
                    report.note("Hết thời gian, chưa rê hết các ô.")
                    break
                if not address and not error:
                    continue
                found = tab._frida_read_slot(index, *points[index], region, previous=previous)
                if found is None:
                    break
                previous = found["lines"]
                hovered = found["lines"] if found.get("game_board") else None
                snap = tab._layout.snapshot()
                board = snap.board_at(points[index])  # Nguyên bảng, để xem món không có đủ 4 OPT + kỹ năng.
                parts = [list(part) for part in board[0].parts] if board else []
                title = next((text for i, text in parts if i == 0), "")
                again = memory.cells(snap.dialog("bag"), [index])[0]
                moved = again[:3] != cell[:3]
                same_after = again == cell
                changed += not same_after
                verdict = UNKNOWN if moved else judge(item, hovered, title)
                tally[verdict] += 1
                kinds.setdefault(item and item.template, Counter())[verdict] += 1
                report.row(cell=index + 1, slot=slot, template=item and item.template, equip=item and item.equip, error=error,
                           name=item and item.name, memory=item and item.lines, base=item and item.base, hover=hovered,
                           board=parts, verdict=verdict, same_after_hover=same_after, ms=found["slot_ms"], raw=item and item.raw)
                table += [f"Ô #{index + 1} (kho {slot}, {item.name or 'không rõ tên' if item else 'không đọc được'}): {verdict}"
                          + ("" if same_after else " | dữ liệu trong bộ nhớ ĐỔI sau khi rê"),
                          f"   bộ nhớ: {'; '.join(item.lines) or 'không có OPT' if item else error or 'không đọc được'}",
                          f"   rê    : {'; '.join(hovered) if hovered else 'không đủ 4 OPT + kỹ năng'}"]
                if item and item.base:
                    table.append(f"   dòng gốc (không so): {'; '.join(item.base)}")
                (report.folder / "doichieu.txt").write_text("\n".join(table) + "\n", encoding="utf-8")
        compared = tally[SAME] + tally[DIFFERENT]
        text = (f"{tally[SAME]}/{compared} món khớp, {tally[DIFFERENT]} khác, {tally[UNKNOWN]} không so được. Đọc bộ nhớ cả "
                f"túi hết {memory_ms} ms. {changed} món có dữ liệu đổi sau khi rê. Chi tiết: doichieu.txt.")
        for template, votes in kinds.items():
            report.note(f"Loại món {template}: " + ", ".join(f"{votes[v]} {v}" for v in (SAME, DIFFERENT, UNKNOWN) if votes[v]) + ".")
        report.result(NAME, NOTHING if not compared else FAIL if tally[DIFFERENT] or changed else PASS, text)
    except Exception as exc:
        report.result(NAME, FAIL, f"{type(exc).__name__}: {exc}")
    finally:
        if read is not None and hasattr(read, "close"):
            read.close()
