"""Chế độ Chỉ quét thử của Túi B: quyết định DỰ KIẾN từ Frida text và OCR, không thao tác đồ.

Dùng để so hai nguồn đọc tooltip trên game thật trước khi tin Frida text: mỗi ô ghi dòng đọc được, kết luận
giữ/hủy của từng bên và thời gian đọc. Hai bên lệch hoặc thiếu dữ liệu thì dự kiến GIỮ (hủy không hoàn tác được).
"""
from __future__ import annotations

from typing import Callable, Optional

from tooltip_text import describe_comparison

SCAN_ONLY_TITLE = " [BẢN QUÉT THỬ FRIDA - không hủy/mua/chuyển]"
SKILL_ONLY = "kỹ năng"  # Như bag_filter_tab.SKILL_ONLY: OCR chỉ đọc dòng kỹ năng là đủ kết luận.
KEEP, DISCARD = "GIỮ", "HỦY"


# Frida độc lập: chờ theo tín hiệu thay vì chờ cố định, có giới hạn.
FRIDA_POLL_S = 0.02       # Hỏi chuỗi đã ghi mỗi 20 ms.
FRIDA_TIMEOUT_S = 2.0     # Tối đa chờ một tooltip đủ 4 OPT + kỹ năng cho một lần rê.
FRIDA_STABLE_S = 0.04     # Kết quả phải giữ nguyên chừng này (chống chuỗi dở dang/đang dựng).
SCREEN_CONFIRM_S = 0.4    # Sau khi Frida đủ, chờ tối đa chừng này để thấy tooltip mới trên màn hình.
EMPTY_PROBE_S = 0.6       # Ô trông như trống: rê thử chừng này, không có tooltip thì là trống thật.
BOARD_WAIT_S = 0.6        # Chờ tối đa chừng này để thấy game vẽ bảng của đúng ô.
NEUTRAL_WAIT_S = 0.25     # Rê ra dòng 'Dùng' chờ tooltip cũ tắt trước lần thử lại.
CLOSE_TIMEOUT_S = 1.0     # Rồi chờ tối đa chừng này để thấy tooltip cũ tắt trên ảnh.
MAX_ATTEMPTS = 3          # Một lần rê + tối đa 2 lần thử lại.


class ScanOnlyBlocked(RuntimeError):
    """Một thao tác bấm/kéo/gõ/lăn bị chặn vì đang chỉ quét thử."""


def ocr_readable(lines: Optional[list[str]], mode: Optional[str]) -> bool:
    """Như vòng lọc thật: đọc được khi chỉ có dòng kỹ năng, hoặc >= 2 dòng và >= 12 ký tự."""
    if not lines:
        return False
    if mode == SKILL_ONLY:
        return True
    return len(lines) >= 2 and sum(len(line.strip()) for line in lines) >= 12


def scan_only_decision(frida_lines: Optional[list[str]], ocr_lines: Optional[list[str]], ocr_mode: Optional[str], *,
                       tooltip_changed: bool, evaluate: Callable[[list[str]], object]) -> dict:
    """Kết luận dự kiến cho một ô. Chỉ HỦY khi bên có dữ liệu đều nói hủy và tooltip chắc chắn là của ô này."""
    frida_ev = evaluate(frida_lines) if frida_lines else None
    ocr_ok = ocr_readable(ocr_lines, ocr_mode)
    ocr_ev = evaluate(ocr_lines) if ocr_ok else None
    frida_decision = None if frida_ev is None else KEEP if frida_ev.is_match else DISCARD
    ocr_decision = None if ocr_ev is None else KEEP if ocr_ev.is_match else DISCARD

    if not tooltip_changed:
        action, reason = KEEP, "thiếu dữ liệu: tooltip không đổi khi rê (ảnh có thể là tooltip ô trước)"
    elif frida_decision is None and ocr_decision is None:
        action, reason = KEEP, "thiếu dữ liệu: Frida và OCR đều không đọc được tooltip"
    elif frida_decision is None:
        action, reason = ocr_decision, "thiếu Frida, theo OCR"
    elif ocr_decision is None:
        action, reason = frida_decision, "thiếu OCR, theo Frida"
    elif frida_decision == ocr_decision:
        action, reason = frida_decision, "Frida và OCR cùng kết luận"
    else:
        action, reason = KEEP, f"lệch: Frida {frida_decision}, OCR {ocr_decision} → giữ cho an toàn"

    return {
        "action": action, "reason": reason,
        "frida": frida_lines, "frida_decision": frida_decision,
        "frida_summary": getattr(frida_ev, "summary", None),
        "ocr": ocr_lines or [], "ocr_mode": ocr_mode, "ocr_decision": ocr_decision,
        "ocr_summary": getattr(ocr_ev, "summary", None),
        "compare": describe_comparison(frida_lines, ocr_lines) if frida_lines and ocr_ok else None,
    }


def frida_only_decision(lines: Optional[list[str]], *, confirmed: bool, attempts: int,
                        evaluate: Callable[[list[str]], object], conflict: str = "") -> dict:
    """Kết luận chỉ từ Frida. Thiếu hoặc không chắc là của ô này thì dự kiến GIỮ."""
    ev = evaluate(lines) if lines else None
    decision = None if ev is None else KEEP if ev.is_match else DISCARD
    if conflict:
        action, reason = KEEP, f"không chắc: {conflict}"
    elif lines is None:
        action, reason = KEEP, f"thiếu dữ liệu: Frida không bắt được tooltip đủ 4 OPT + kỹ năng sau {attempts} lần rê"
    elif not confirmed:
        action, reason = KEEP, (f"không chắc: tooltip trên màn hình không đổi sau {attempts} lần rê "
                                "(chuỗi có thể của ô trước)")
    else:
        action, reason = decision, "chỉ Frida"
    return {"action": action, "reason": reason, "frida": lines, "frida_decision": decision,
            "frida_summary": getattr(ev, "summary", None), "ocr": None, "ocr_mode": None, "ocr_decision": None,
            "ocr_summary": None, "compare": None}


def frida_read_problem(read: dict) -> Optional[str]:
    """Vì sao KHÔNG được hủy/chuyển ô này theo kết quả đọc Frida; None nếu đủ và chắc là của đúng ô."""
    attempts = len(read.get("attempts") or []) or 1
    if read.get("conflict"):
        return (f"{read['conflict']} (sau {attempts} lần rê). Hãy cởi món đang mặc cùng loại rồi chạy lại")
    if read.get("lines") is None:
        return (f"Frida không bắt được tooltip đủ 4 OPT + kỹ năng sau {attempts} lần rê "
                f"({read.get('missing') or 'thiếu dòng, chuỗi dở dang hoặc game không hiện tooltip'})")
    if not read.get("confirmed"):
        return (f"không chắc tooltip là của ô này: màn hình không đổi sau {attempts} lần rê "
                "(có thể chuỗi trễ của ô trước / lẫn ô)")
    return None


def format_frida_row(slot: str, row: dict) -> str:
    """Một dòng log cho ô quét bằng Frida độc lập."""
    lines = row.get("frida") or []
    opts = " ; ".join(lines[:-1]) if lines else "—"
    skill = lines[-1] if lines else "—"
    verdict = f" → {row['frida_decision']} ({row['frida_summary']})" if row.get("frida_decision") else ""
    return (f"{slot}: DỰ KIẾN {row['action']} ({row['reason']}) | chờ Frida {row.get('wait_ms')} ms, "
            f"xác nhận màn hình {row.get('confirm_ms')} ms, thử lại {row.get('retries', 0)}, cả ô {row.get('slot_ms')} ms"
            f" | OPT: {opts} | Kỹ năng: {skill}{verdict}")


def slot_position(number: int, cols: int) -> str:
    """'hàng 2 cột 1' cho ô số 6 của lưới 5 cột (đếm trái → phải, trên → dưới, từ 1)."""
    row, col = divmod(int(number) - 1, max(1, int(cols)))
    return f"hàng {row + 1} cột {col + 1}"


def format_scan_row(slot: str, row: dict) -> str:
    """Một dòng log dễ đọc cho một ô."""
    frida_ms = "—" if row.get("frida_ms") is None else f"{row['frida_ms']} ms"
    if row.get("frida") is None:
        frida = "không bắt được" if row.get("frida_attached") else "chưa gắn"
        if row.get("frida_attached"):
            frida += f" ({row.get('frida_records', 0)} chuỗi)"
    else:
        frida = f"{' ; '.join(row['frida'])} → {row['frida_decision']} ({row['frida_summary']})"
    if row.get("ocr_decision") is None:
        ocr = "không đọc được" + (f": {' ; '.join(row['ocr'])}" if row.get("ocr") else "")
    else:
        ocr = f"{' ; '.join(row['ocr'])} → {row['ocr_decision']} ({row['ocr_summary']})"
    text = (f"{slot}: DỰ KIẾN {row['action']} ({row['reason']}) | rê→tooltip {row.get('tooltip_ms')} ms, "
            f"Frida {frida_ms}, OCR {row.get('ocr_ms')} ms | Frida: {frida} | OCR ({row.get('ocr_mode')}): {ocr}")
    if row.get("compare"):
        text += f" | so dòng: {row['compare']}"
    return text
