"""Dò chỉ đọc: OPT và kỹ năng của từng ô Túi B đọc thẳng từ bộ nhớ game, in cạnh kết quả rê để đối chiếu.

    TNGH-Tool.exe --do-bo-nho <PID>          (bản nguồn: python exe/launch.py --do-bo-nho <PID>)

Trước khi chạy: mở Túi B, đưa chuột thật ra ngoài cửa sổ game, tắt tool chính.
Phần bộ nhớ chỉ dùng ReadProcessMemory. Phần rê giống hệt F7 lúc đọc: rê ảo để game hiện bảng. Không click, không gõ phím,
không gọi hàm của game, không gửi gói tin. Tự dừng trong khoảng hai phút rưỡi.
Kết quả: logs/DoBoNho/<giờ chạy>/ketqua.txt và doichieu.txt. Kết quả này CHỈ để đối chiếu, F7 không dùng để hủy.
"""
from __future__ import annotations

import ctypes
import time
import unicodedata
from collections import Counter

from bag_memory import BagMemory, ProcessReader, Unreadable
from kiem_tra_doc import FAIL, NOTHING, PASS, Report, SLOT_S

FLAG = "--do-bo-nho"
NAME = "Đối chiếu bộ nhớ Túi B"
TOTAL_S, HARD_S = 150.0, 165.0
SAME, DIFFERENT, UNKNOWN = "KHỚP", "KHÁC", "KHÔNG SO"


def plain(lines) -> Counter:
    """Bỏ khoảng trắng và kiểu gõ dấu; chữ, số và số dòng phải giống hệt."""
    return Counter("".join(unicodedata.normalize("NFC", line).split()) for line in lines)


def judge(memory, hovered) -> str:
    """memory: các dòng từ bộ nhớ hoặc None nếu không đọc được; hovered: các dòng từ bảng game hoặc None."""
    if not memory and not hovered:
        return UNKNOWN
    if memory is None or hovered is None:
        return UNKNOWN
    return SAME if plain(memory) == plain(hovered) else DIFFERENT


def game_base(pid: int) -> int:
    """Nền của xajh.exe (mô-đun đầu tiên của tiến trình 32-bit)."""
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.restype = ctypes.c_void_p
    api.CloseHandle.argtypes = (ctypes.c_void_p,)
    api.K32EnumProcessModulesEx.argtypes = (ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong,
                                            ctypes.POINTER(ctypes.c_ulong), ctypes.c_ulong)
    handle = api.OpenProcess(0x0410, False, pid)  # Hỏi thông tin + đọc.
    if not handle:
        raise Unreadable(f"không hỏi được PID {pid} (lỗi Windows {ctypes.get_last_error()}), cần quyền Admin như game")
    try:
        first, needed = ctypes.c_void_p(), ctypes.c_ulong()
        if not api.K32EnumProcessModulesEx(handle, ctypes.byref(first), ctypes.sizeof(first), ctypes.byref(needed), 1):
            raise Unreadable(f"không lấy được nền của xajh.exe (lỗi Windows {ctypes.get_last_error()})")
        return first.value
    finally:
        api.CloseHandle(handle)


def read_cells(memory: BagMemory, dialog: dict, count: int) -> list[tuple]:
    """[(số ô trong kho, địa chỉ món, món hoặc None, lỗi)] của mọi ô trên màn hình, theo thứ tự Item_00, Item_01..."""
    controls = {c["name"]: int(c["id"], 16) for c in dialog["controls"] if c["mine"]}
    slots = memory.slots(memory.open_pack(int(dialog["id"], 16)))
    out = []
    for index in range(count):
        slot = memory.cell_slot(controls[f"Item_{index:02d}"])
        if slot >= len(slots):
            out.append((slot, 0, None, f"số ô {slot} ngoài kho {len(slots)} ô"))
            continue
        address = slots[slot]
        try:
            out.append((slot, address, memory.item(slot, address) if address else None, ""))
        except Unreadable as exc:
            out.append((slot, address, None, str(exc)))
    return out


def check(tab, report: Report, stop, deadline: float, *, reader=ProcessReader, base_of=game_base) -> None:
    import layout_source as layout
    c = tab.config
    c.no_mouse_mode = c.frida_text_mode = c.frida_layout_mode = c.scan_only = True
    c.no_mouse_click_style, c.frida_text_compare = "plain", False
    tab._stop_event = stop
    table, tally, changed, memory_ms, read = [], Counter(), 0, 0, None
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
            start = time.perf_counter()
            before = read_cells(memory, tab._layout.snapshot().dialog("bag"), len(points))
            memory_ms = round((time.perf_counter() - start) * 1000)
            report.note(f"Đọc bộ nhớ {len(points)} ô hết {memory_ms} ms, trước khi rê ô nào.")
            previous = None
            for index, (slot, address, item, error) in enumerate(before):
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
                again = read_cells(memory, tab._layout.snapshot().dialog("bag"), len(points))[index]
                moved = again[:2] != (slot, address)
                same_after = not moved and again[2] == item
                changed += not same_after
                verdict = UNKNOWN if moved else judge(None if item is None else item.lines, hovered)
                tally[verdict] += 1
                report.row(cell=index + 1, slot=slot, template=item and item.template, equip=item and item.equip, error=error,
                           memory=item and item.lines, hover=hovered, verdict=verdict, same_after_hover=same_after,
                           ms=found["slot_ms"], raw=item and item.raw)
                table += [f"Ô #{index + 1} (kho {slot}): {verdict}"
                          + ("" if same_after else " | dữ liệu trong bộ nhớ ĐỔI sau khi rê"),
                          f"   bộ nhớ: {'; '.join(item.lines) or 'không có OPT' if item else error or 'không đọc được'}",
                          f"   rê    : {'; '.join(hovered) if hovered else 'không đủ 4 OPT + kỹ năng'}"]
                (report.folder / "doichieu.txt").write_text("\n".join(table) + "\n", encoding="utf-8")
        compared = tally[SAME] + tally[DIFFERENT]
        text = (f"{tally[SAME]}/{compared} món khớp, {tally[DIFFERENT]} khác, {tally[UNKNOWN]} không so được. Đọc bộ nhớ cả "
                f"túi hết {memory_ms} ms. {changed} món có dữ liệu đổi sau khi rê. Chi tiết: doichieu.txt.")
        report.result(NAME, NOTHING if not compared else FAIL if tally[DIFFERENT] or changed else PASS, text)
    except Exception as exc:
        report.result(NAME, FAIL, f"{type(exc).__name__}: {exc}")
    finally:
        if read is not None and hasattr(read, "close"):
            read.close()
