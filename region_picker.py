"""Vẽ vùng OPT trên ảnh đã chụp khung game, xem ngay phần cắt được rồi mới lưu. Ba tab dùng chung.

Đây là dự phòng khi không hỏi được game khung bảng thuộc tính. Vùng cắt mất chữ hoặc không có OPT thì không cho lưu.
"""
from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass, field
from tkinter import ttk
from typing import Callable, Optional, Sequence

from PIL import Image, ImageTk

from weapon_scan import contains_region, crop_rect, filter_green_text, find_tooltips

Rect = tuple[int, int, int, int]
MIN_SIDE = 20
NOTE = ("Game đặt bảng ngay dưới chuột và đẩy bảng lên hoặc sang trái khi chạm mép cửa sổ, nên món nhiều dòng OPT hơn "
        "có thể làm bảng cao hơn và dời chỗ. Hãy vẽ rộng quanh cả bảng.")


@dataclass
class RegionCheck:
    crop: Optional[Image.Image]
    rows: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _overlaps(a: Rect, b: Rect) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def check_region(scene: Image.Image, rect: Rect, opts: Sequence[str]) -> RegionCheck:
    """Vùng vẽ trên ảnh có chứa trọn các dòng OPT không. opts: các dòng đọc được bằng Frida của món đang hiện."""
    if min(rect[2:]) < MIN_SIDE or not contains_region((0, 0, *scene.size), rect):
        return RegionCheck(None, errors=["Vùng quá nhỏ hoặc nằm ngoài khung game."])
    crop = crop_rect(scene, rect)
    _ink, rows, touches = filter_green_text(crop)
    check = RegionCheck(crop, rows)
    if not rows:
        check.errors.append("Không thấy dòng OPT xanh nào trong vùng. Bảng thuộc tính chưa hiện hoặc vẽ sai chỗ.")
        return check
    cut = any(_overlaps(block, rect) and not contains_region(rect, block) for block in find_tooltips(scene))
    if touches or cut:
        check.errors.append("Vùng cắt mất chữ ở mép. Hãy vẽ rộng hơn.")
    if not opts:
        check.errors.append("Chưa đọc được dòng OPT nào bằng Frida nên không xác nhận được vùng này.")
    elif rows < len(opts):
        check.errors.append(f"Vùng chỉ có {rows} dòng xanh, món đang hiện có {len(opts)} dòng OPT.")
    return check


def to_client(rect: Rect, scale: float, client: Rect) -> Rect:
    """Khung trên ảnh (đã nhân scale khi chụp) -> khung px màn hình, giữ trong client."""
    x, y, w, h = client
    left, top = x + int(rect[0] / scale), y + int(rect[1] / scale)
    right = min(x + w, x + round((rect[0] + rect[2]) / scale))
    bottom = min(y + h, y + round((rect[1] + rect[3]) / scale))
    return left, top, right - left, bottom - top


class RegionPicker:
    """Cửa sổ vẽ vùng. on_save(khung trên ảnh) chỉ được gọi khi check_region() không có lỗi."""

    def __init__(self, parent: tk.Misc, title: str, scene: Image.Image, opts: Sequence[str],
                 on_save: Callable[[Rect], None], *, guess: Optional[Rect] = None, problem: str = "") -> None:
        self.scene, self.opts, self._on_save = scene, list(opts), on_save
        self.rect: Optional[Rect] = None
        self.check: Optional[RegionCheck] = None
        self.top = top = tk.Toplevel(parent)
        top.title(title)
        limit_w, limit_h = int(top.winfo_screenwidth() * 0.62), int(top.winfo_screenheight() * 0.78)
        self.zoom = min(1.0, limit_w / scene.width, limit_h / scene.height)
        size = (max(1, round(scene.width * self.zoom)), max(1, round(scene.height * self.zoom)))
        self.canvas = tk.Canvas(top, width=size[0], height=size[1], highlightthickness=0, cursor="crosshair")
        self.canvas.photo = ImageTk.PhotoImage(scene.resize(size), master=top)
        self.canvas.create_image(0, 0, anchor="nw", image=self.canvas.photo)
        self.canvas.grid(row=0, column=0, rowspan=2, padx=6, pady=6)
        side = ttk.Frame(top)
        side.grid(row=0, column=1, sticky="n", padx=(0, 6), pady=6)
        ttk.Label(side, text="Kéo chuột vẽ khung quanh bảng thuộc tính hoặc phần OPT.", wraplength=330).pack(anchor="w")
        self.preview = ttk.Label(side)
        self.preview.pack(anchor="w", pady=6)
        self.status = ttk.Label(side, wraplength=330, justify="left")
        self.status.pack(anchor="w")
        lines = "\n".join(f"• {line}" for line in self.opts) or f"Frida chưa đọc được OPT. {problem}"
        ttk.Label(side, text="Các dòng OPT đọc được:\n" + lines, wraplength=330, justify="left").pack(anchor="w", pady=6)
        ttk.Label(side, text=NOTE, wraplength=330, foreground="#64748b").pack(anchor="w")
        row = ttk.Frame(side)
        row.pack(anchor="w", pady=8)
        self.save_button = ttk.Button(row, text="Lưu vùng này", command=self.save)
        self.save_button.pack(side=tk.LEFT)
        ttk.Button(row, text="Hủy", command=top.destroy).pack(side=tk.LEFT, padx=6)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        top.bind("<Escape>", lambda _event: top.destroy())
        self._start = (0, 0)
        self._box = self.canvas.create_rectangle(0, 0, 0, 0, outline="#facc15", width=2)
        self.save_button.state(["disabled"])
        if guess is not None:
            pad = 12
            x, y = max(0, guess[0] - pad), max(0, guess[1] - pad)
            self.select((x, y, min(scene.width, guess[0] + guess[2] + pad) - x,
                         min(scene.height, guess[1] + guess[3] + pad) - y))

    def _press(self, event) -> None:
        self._start = (event.x, event.y)

    def _corners(self, event) -> tuple[int, int, int, int]:
        x = min(max(0, event.x), round(self.scene.width * self.zoom))
        y = min(max(0, event.y), round(self.scene.height * self.zoom))
        return min(x, self._start[0]), min(y, self._start[1]), max(x, self._start[0]), max(y, self._start[1])

    def _drag(self, event) -> None:
        self.canvas.coords(self._box, *self._corners(event))

    def _release(self, event) -> None:
        left, top, right, bottom = (v / self.zoom for v in self._corners(event))
        x, y = int(left), int(top)
        self.select((x, y, min(self.scene.width, round(right)) - x, min(self.scene.height, round(bottom)) - y))

    def select(self, rect: Rect) -> None:
        self.rect, self.check = rect, check_region(self.scene, rect, self.opts)
        x, y, w, h = rect
        self.canvas.coords(self._box, *(v * self.zoom for v in (x, y, x + w, y + h)))
        if self.check.crop is not None:
            shown = self.check.crop.copy()
            shown.thumbnail((330, 330))
            self.preview.photo = ImageTk.PhotoImage(shown, master=self.top)
            self.preview.configure(image=self.preview.photo)
        self.status.configure(text="\n".join(f"✘ {text}" for text in self.check.errors)
                              or f"✔ Vùng chứa trọn {self.check.rows} dòng xanh.",
                              foreground="#15803d" if self.check.ok else "#b91c1c")
        self.save_button.state(["!disabled" if self.check.ok else "disabled"])

    def save(self) -> None:
        if self.check is not None and self.check.ok:
            self._on_save(self.rect)
            self.top.destroy()
