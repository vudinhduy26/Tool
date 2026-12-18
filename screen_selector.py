from __future__ import annotations

import tkinter as tk
from typing import Optional, Tuple

from win_input import get_virtual_screen_rect


class ScreenOverlaySelector:
    """Lớp phủ toàn màn hình giúp kéo chọn vùng quét OCR hoặc click chọn điểm nút Tẩy Luyện."""

    def __init__(self, parent: tk.Misc, mode: str = "region", *, use_root_coordinates: bool = False,
                 prompt: str | None = None) -> None:
        self.parent = parent
        self.mode = mode  # "region" | "point"
        self.use_root_coordinates = use_root_coordinates
        self.result_region: Optional[Tuple[int, int, int, int]] = None
        self.result_point: Optional[Tuple[int, int]] = None

        self.v_left, self.v_top, self.v_width, self.v_height = get_virtual_screen_rect()
        self._start_x = 0
        self._start_y = 0
        self._start_screen = (0, 0)
        self._rect_id: Optional[int] = None

        self.top = tk.Toplevel(parent)
        self.top.overrideredirect(True)
        self.top.attributes("-topmost", True)
        self.top.attributes("-alpha", 0.28)
        if use_root_coordinates:
            # A negative Tk geometry offset is relative to the far edge, not an absolute position.
            import win32gui

            self.top.geometry(f"{self.v_width}x{self.v_height}+0+0")
            self.top.update_idletasks()
            hwnd = win32gui.GetAncestor(self.top.winfo_id(), 2)
            win32gui.SetWindowPos(hwnd, 0, self.v_left, self.v_top, self.v_width, self.v_height, 0x0014)
        else:
            self.top.geometry(f"{self.v_width}x{self.v_height}+{self.v_left}+{self.v_top}")
        self.top.configure(bg="#000000", cursor="crosshair")

        self.canvas = tk.Canvas(
            self.top,
            bg="#000000",
            highlightthickness=0,
            cursor="crosshair",
        )
        self.canvas.pack(fill=tk.BOTH, expand=True)

        msg = (
            "Kéo chuột để khoanh VÙNG CHỨA CÁC DÒNG THUỘC TÍNH vũ khí  |  Nhấn ESC hoặc chuột phải để hủy"
            if mode == "region"
            else "Click chuột trái vào đúng NÚT TẨY LUYỆN trong game  |  Nhấn ESC hoặc chuột phải để hủy"
        )
        self.canvas.create_rectangle(20, 20, 920, 64, fill="#111827", outline="#38bdf8", width=2)
        self.canvas.create_text(
            470,
            42,
            text=prompt or msg,
            fill="#ffffff",
            font=("Segoe UI", 12, "bold"),
        )

        self.coord_text = self.canvas.create_text(
            120,
            85,
            text="",
            fill="#facc15",
            font=("Consolas", 11, "bold"),
            anchor="w",
        )

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Button-3>", self._cancel)
        self.top.bind("<Escape>", self._cancel)
        self.top.focus_force()

    def _on_motion(self, event: tk.Event) -> None:
        sx, sy = self._screen_point(event)
        self.canvas.itemconfigure(self.coord_text, text=f"Tọa độ: ({sx}, {sy})")

    def _on_press(self, event: tk.Event) -> None:
        self._start_screen = self._screen_point(event)
        if self.mode == "point":
            self.result_point = self._start_screen
            self.top.destroy()
            return

        self._start_x = event.x
        self._start_y = event.y
        if self._rect_id is not None:
            self.canvas.delete(self._rect_id)
        self._rect_id = self.canvas.create_rectangle(
            self._start_x,
            self._start_y,
            event.x,
            event.y,
            outline="#22c55e",
            width=3,
            fill="#22c55e",
            stipple="gray12",
        )

    def _on_drag(self, event: tk.Event) -> None:
        if self.mode != "region" or self._rect_id is None:
            return
        self.canvas.coords(self._rect_id, self._start_x, self._start_y, event.x, event.y)
        sx, sy, w, h = self._screen_region(event)
        self.canvas.itemconfigure(
            self.coord_text,
            text=f"Vùng chọn: X={sx}, Y={sy}, W={w}, H={h}",
        )

    def _on_release(self, event: tk.Event) -> None:
        if self.mode != "region" or self._rect_id is None:
            return
        x, y, w, h = self._screen_region(event)
        if w >= 10 and h >= 10:
            self.result_region = (x, y, w, h)
        self.top.destroy()

    def _screen_point(self, event: tk.Event) -> tuple[int, int]:
        if self.use_root_coordinates:
            return event.x_root, event.y_root
        return self.v_left + event.x, self.v_top + event.y

    def _screen_region(self, event: tk.Event) -> tuple[int, int, int, int]:
        x0, y0 = self._start_screen
        x1, y1 = self._screen_point(event)
        return min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)

    def _cancel(self, _event: tk.Event) -> None:
        self.result_region = None
        self.result_point = None
        self.top.destroy()

    def run(self) -> Optional[Tuple]:
        self.parent.wait_window(self.top)
        return self.result_region if self.mode == "region" else self.result_point
