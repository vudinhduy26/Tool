"""Nhận ra cửa sổ của game mở trong Sandboxie.

Theo mã nguồn Sandboxie 5.53.1 (core/dll/guiclass.c, guititle.c; core/drv/box.c): chương trình trong hộp đăng ký lớp cửa sổ
thành 'Sandbox:<hộp>:<lớp gốc>', tiêu đề thành '[#] <tiêu đề> [#]'. Tên hộp chỉ gồm chữ không dấu, số và '_', tối đa 32 ký
tự. Hộp đặt OpenWinClass=* hoặc # thì lớp không có tiền tố, khi đó chỉ còn dấu ở tiêu đề.
"""
from __future__ import annotations

import ctypes
import re

import win32gui

UNKNOWN = "?"  # Có dấu Sandboxie ở tiêu đề nhưng không biết tên hộp.
_CLASS = re.compile(r"Sandbox:([0-9A-Za-z_]{1,32}):(.+)", re.S)


def split_class(name: str) -> tuple[str, str]:
    """(tên hộp, lớp gốc). Không có đúng tiền tố Sandboxie thì tên hộp rỗng và lớp giữ nguyên. Chỉ bỏ một lớp tiền tố."""
    match = _CLASS.fullmatch(name or "")
    return (match[1], match[2]) if match else ("", name or "")


def box_of(class_name: str, title: str = "") -> str:
    """Tên hộp chứa cửa sổ; rỗng nếu cửa sổ nằm ngoài Sandboxie."""
    title = title.strip()
    return split_class(class_name)[0] or (UNKNOWN if title.startswith("[#] ") and title.endswith(" [#]") else "")


def window_box(hwnd: int, title: str = "") -> str:
    try:
        name = win32gui.GetClassName(int(hwnd))
    except Exception:
        name = ""  # Cửa sổ vừa đóng.
    return box_of(name, title)


def tool_is_boxed() -> bool:
    """Chính tool đang chạy trong hộp: Sandboxie nạp SbieDll.dll vào mọi tiến trình trong hộp."""
    find = ctypes.WinDLL("kernel32").GetModuleHandleW
    find.argtypes, find.restype = (ctypes.c_wchar_p,), ctypes.c_void_p
    return bool(find("SbieDll.dll"))
