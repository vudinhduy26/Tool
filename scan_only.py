"""Chế độ Chỉ quét thử của Túi B: quyết định DỰ KIẾN từ chữ tooltip của game, không thao tác đồ. Thiếu dữ liệu hoặc không chắc là
của đúng ô thì dự kiến GIỮ (hủy không hoàn tác được).
"""
from __future__ import annotations

from typing import Callable, Optional

SCAN_ONLY_TITLE = " [BẢN QUÉT THỬ FRIDA - không hủy/mua/chuyển]"
KEEP, DISCARD = "GIỮ", "HỦY"


# Chờ theo tín hiệu thay vì chờ cố định, có giới hạn.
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
            "frida_summary": getattr(ev, "summary", None)}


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
    """Một dòng log cho một ô."""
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

