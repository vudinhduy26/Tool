from __future__ import annotations

import datetime
import json
from pathlib import Path
import re
import os
import threading
import statistics
import time
import tkinter as tk
from contextlib import ExitStack, contextmanager
import ui_layout as ui
from tkinter import messagebox, scrolledtext, ttk
from typing import Callable, Optional, Tuple
import winsound

import cv2
import numpy as np
import win32api
import win32con
import win32gui
import win32process
from PIL import Image, ImageTk

from app_logger import LOGS_DIR, write_log

SKILL_ONLY = "kỹ năng"
MAX_SKILL_LEVEL = 3  # Cấp kỹ năng phái trên trang bị cao nhất là +3
RANDOM_OPT_COUNT = 4  # Số dòng opt ngẫu nhiên trên trang bị (chỉ các dòng này được xét điều kiện thuộc tính)
# Game có thể trễ khoảng 4 s (dao động) mới xóa hẳn món vừa bấm Hủy: món vẫn hiện trong lưới và vẫn tính trong
# 'Dùng: X/130'. Tool chờ theo ảnh lưới/số 'Dùng' tới khi khớp, mỗi trang một lần, không cộng thời gian cố định mỗi món.
# Ô tạm 'Đang tiêu hủy' (66B, 24/12): sau khi Hủy, game đặt bản sao có chữ đỏ cam vào ô TRỐNG ĐẦU TIÊN, tính thêm 1 vào
# 'Dùng', tự mất sau khoảng 5 s. Bấm trái vào nó là KHÔI PHỤC món, nên không được đọc, hủy hay chuyển nó như món thật.
# Hình chữ 'Đang / Tiêu Hủy' trong ô: tỉ lệ điểm đỏ cam (phần mười) ở 8x8 phần của ô, đo từ ảnh thật. Món có màu đỏ cam
# khác (túi đỏ, quả cam) khớp dưới 0.7, ô tạm thật từ 0.9.
TEMP_CELL_SHAPE = np.array([[int(n) for n in row] for row in (
    "01555600", "27636640", "03433220", "00000000", "00000000", "00000000", "00000000", "00000000")]) / 10
TEMP_CELL_RED, TEMP_CELL_MATCH = 0.05, 0.75
TEMP_CELL_EXTRA_S = 5.0      # Hết DESTROY_SETTLE_MAX_S mà ô còn lại đúng là ô tạm thì chờ thêm tối đa chừng này.
DESTROY_SETTLE_MAX_S = 10.0  # Tối đa chờ các ô vừa bấm Hủy trống hẳn; không bao giờ coi hết giờ là trống.
# Log 22/12 15:08: game bỏ qua lệnh Hủy ô #11 (34 ô khác đã xóa, 20 phút sau món vẫn còn). Chế độ Sắp xếp: hết thời gian
# chờ thì bấm Sắp xếp rồi đọc lại cả lưới từng ô (món đạt vẫn giữ, món không đạt mới Hủy), không Hủy lại theo tọa độ
# cũ. Tối đa chừng này lượt kẹt liên tiếp mà 'Dùng' KHÔNG giảm; lượt kẹt kế tiếp thì DỪNG an toàn như trước.
# Log 22/12 17:00–17:03 (game lag): lượt nào cũng kẹt vài ô nhưng 'Dùng' vẫn giảm 100 → 66 → 43 → 12; lượt kẹt mà
# 'Dùng' giảm là có tiến triển nên không tính vào giới hạn (tổng số lượt vẫn bị chặn bởi số lượt tối đa mỗi đợt).
DESTROY_STUCK_SORT_RETRIES = 2
STATE_SETTLE_MAX_S = 3.0     # Tối đa chờ 'Dùng' và lưới ổn định sau Sắp xếp / trước khi mua.
SETTLE_POLL_S = 0.3          # Khoảng giữa hai lần kiểm tra trạng thái.
COUNTER_STABLE_MS = 400      # Bộ đếm Frida: số phải đứng yên chừng này mới coi là ổn định (log 22/12: số nhảy +1
                             # tạm khoảng 250 ms rồi về lại; bộ lọc này không nhận các nhịp đó).
# Lệnh Hủy chưa xác nhận từ lần chạy trước: quá chừng này thì game chắc chắn đã xử lý (trễ xóa ~4 s), món còn thấy là
# món thật (Hủy không ăn) → đọc lại từng ô như bình thường. Trong khoảng này phải XÁC NHẬN bằng lưới/số mới được chạy.
PENDING_FORGET_S = 60.0
HIDDEN_MAX_S = 120.0    # Cửa sổ game thu nhỏ hoặc tạm ẩn giữa chừng: chờ hiện lại tối đa chừng này rồi mới dừng.
STALL_MAX_S = 30.0      # Cửa sổ vẫn hiện mà game không vẽ khung hình nào: chờ vẽ lại tối đa chừng này rồi mới dừng.
COVERED_SORT_S = 10.0   # Nút Sắp xếp đang bị che (VD quả chuông): chờ hở ra tối đa chừng này.
IDLE_ROUNDS, IDLE_WAIT_S = 4, 3.0  # Lượt không làm được món nào vì game không cho nhấc hoặc ô bị che: chờ rồi thử lại.

from bag_config import (
    NO_BUY_FORCED, SCAN_ONLY_FORCED, ALL_12_SECTS, POINT_LABELS, REGION_LABELS, BagFilterConfig, ShopItemTarget, TEMPLATES_DIR,
    LOCATED_FIELDS, compute_grid_centers, contains_region, default_hoa_son_bag_rules, pixel_region,
    placed, to_client_coordinates, to_screen_pixels, visible_on_monitors,
)
from config import MATCHES_DIR, StatRule, TNGH_STAT_PRESETS
from matcher import (
    EvaluationResult, evaluate_ocr_lines, extract_numbers,
    match_skill_name, split_skill_name,
)
from bag_tooltip import tooltip_regions
from bag_cursorless import CLEAR_KEYS, CLICK_STYLE_LABELS, LOG_PREFIX, NO_MOUSE_LABEL, SESSION_LOCK, CursorlessInput, cursorless_session, wgc_problem
from fast_destroy import DROP_BOX, FastDestroy, Item as LiftedItem, Known, Stopped, Unsure, leftover, question_boxes
from loc_loat import Batch
from mua_hang import MISSES, Purchase
from quantity_source import denied_error, hidden_reason, supported_build
import layout_source as layout
from frida_session import SHARED
from virtual_hover import VirtualHoverHook, describe_messages, format_trace, frida_problem, message_delta, window_pid
from tooltip_text import (HOOK_SOURCE_LABEL, TooltipTextReader, bag_conflict, bag_item_lines, describe_comparison,
                          being_destroyed, dump_line, parse_bag_tooltip, records_for_log, tooltip_lines)
from frida_tooltip import describe_missing
import scan_only as so
from bag_counter import BagCounter
from scan_only import (ScanOnlyBlocked, format_frida_row, format_scan_row, frida_only_decision, frida_read_problem,
                       scan_only_decision, slot_position)
from region_picker import RegionPicker, to_client
from weapon_scan import find_tooltips, size_changed
from dpi_scale import describe_game_dpi, describe_tooltip_image, interface_scale, logical_size, scale_image, scale_length, tooltip_scale
from wgc_capture import WgcCaptureError, open_wgc_window
from weapon_skill_catalog import weapon_skill_catalog
from ocr_engine import VietnameseOCREngine
from screen_selector import ScreenOverlaySelector
from win_input import (
    foreground_region_problem,
    background_click_screen_point,
    background_drag_screen_points,
    background_move_screen_point,
    background_press_vk,
    background_right_click_screen_point,
    background_type_number,
    background_clear_number,
    background_type_digits,
    clear_number_field,
    type_digits,
    bring_window_to_front,
    capture_window_screen_region,
    click_at,
    drag_and_drop,
    enable_thread_dpi_awareness,
    find_tngh_game_hwnd,
    get_monitor_rects,
    get_monitor_scale,
    get_physical_client_rect,
    get_physical_cursor_pos,
    get_virtual_screen_rect,
    get_window_at_point,
    get_window_rect,
    load_ref_client_rect,
    move_to,
    press_vk,
    right_click,
    scroll_at,
    snap_game_window,
    select_all_and_type_number,
)


NO_MOUSE_WARNING = (
    "Chế độ Không chiếm chuột gắn Frida vào tiến trình game (xajh.exe), sửa kết quả GetCursorPos, "
    "GetActiveWindow, GetFocus để game thấy chuột ở ô đang rê, rồi click/kéo/lăn/bấm phím bằng PostMessage "
    "và chụp bằng WGC. Chuột, bàn phím thật và cửa sổ đang dùng không bị đụng tới.\n\n"
    "RỦI RO: thư mục game có kèm phần mềm chống hack Perfect Protector. Gắn hook có thể bị phát hiện, "
    "làm game thoát hoặc khóa tài khoản. Chỉ dùng trên game/server bạn tự quản lý.\n\n"
    "Hook chỉ gắn khi chạy F7 hoặc bấm nút thử, và được gỡ khi xong, khi dừng hoặc khi đóng tool. "
    "Hãy thử từng nút thử trước khi chạy cả vòng.\n\nBật chế độ này?"
)


class GameWindowError(ValueError):
    """Game mất cửa sổ, bị thu nhỏ hoặc không chụp được: phải dừng, không đoán tiếp."""


# Game khựng (đổi cảnh, lag) thì WGC chờ frame mới thêm bấy nhiêu lần (mỗi lần 3 lượt ~0.85s trong grab) trước khi dừng.
WGC_STALL_RETRIES = 1
# Sau một click Sắp xếp ngầm, đọc lại lưới tối đa bấy nhiêu giây (mỗi lần cách nhau SORT_CONFIRM_POLL).
SORT_CONFIRM_SECONDS = 2.0
SORT_CONFIRM_POLL = 0.25
# Một ô lưới coi là đổi khi chênh lệch màu trung bình của ô vượt ngưỡng này (món dời chỗ / ô trống được lấp).
GRID_CELL_CHANGE = 12.0
# Thời gian ghi vết khi người dùng bấm Sắp xếp bằng chuột thật (nút 'Ghi chuột thật').
REAL_MOUSE_RECORD_SECONDS = 5.0
# Bỏ qua tối đa bấy nhiêu ô liên tiếp mà rê ảo không làm tooltip đổi rồi dừng hẳn.
NO_MOUSE_MAX_UNCONFIRMED = 3
NO_MOUSE_DIALOG_HINT = (" Nếu game đang hiện hộp xác nhận Hủy, hãy bấm Hủy/Không (KHÔNG bấm Đồng ý hay Enter)"
                        " rồi kiểm tra lại món đồ.")


PAGE_MODES = [
    ("sort", "Sắp xếp dồn đồ (nên dùng)"),
    ("scroll", "Lăn chuột xuống từng trang"),
    ("none", "Không cuộn (chỉ 35 ô đầu)"),
]
PAGE_LABEL_TO_KEY = {lbl: k for k, lbl in PAGE_MODES}
PAGE_KEY_TO_LABEL = {k: lbl for k, lbl in PAGE_MODES}


TOOLTIP_MODES = [
    ("left", "Trái chuột"),
    ("right", "Phải chuột"),
    ("fixed", "Vùng cố định"),
]
TOOLTIP_LABEL_TO_KEY = {lbl: k for k, lbl in TOOLTIP_MODES}
TOOLTIP_KEY_TO_LABEL = {k: lbl for k, lbl in TOOLTIP_MODES}

DESTROY_ORDERS = [
    ("btn_then_item", "Bấm Hủy → Click ô đồ"),
    ("item_then_btn", "Click ô đồ → Bấm Hủy"),
]
DESTROY_LABEL_TO_KEY = {lbl: k for k, lbl in DESTROY_ORDERS}
DESTROY_KEY_TO_LABEL = {k: lbl for k, lbl in DESTROY_ORDERS}

MOVE_MODES = [
    ("drag", "Kéo sang Đế Vương"),
    ("click", "Click nhấc → Click thả"),
    ("leave", "Giữ nguyên trong Túi B"),
]
MOVE_LABEL_TO_KEY = {lbl: k for k, lbl in MOVE_MODES}
MOVE_KEY_TO_LABEL = {k: lbl for k, lbl in MOVE_MODES}
KEEP_BAG_LABELS = {"": "Chưa chọn", "Win_InventoryExtra1": "Túi Đế Vương 1 (game mở sẵn ở dưới)",
                   "Win_InventoryExtra2": "Túi Đế Vương 2 (game mở sẵn ở trên)"}


def layout_on(config) -> bool:
    return getattr(config, "frida_layout_mode", False) is True


def layout_point(tab, target: layout.Target, saved) -> Tuple[int, int]:
    """Điểm bấm. Tắt: vị trí đã lưu. Bật: tâm nút vừa kiểm trong game, không xác minh được thì dừng."""
    if not layout_on(tab.config):
        return tab._pt(saved)
    options = {"timeout": COVERED_SORT_S} if target == layout.SORT else {}
    return tab._from_frida(tab._layout_reader().point(target, tab._layout_wait, **options), str(target))


def layout_cell(tab, kind: str, x: int, y: int) -> Tuple[int, int]:
    """Ngay trước khi bấm một ô: ô đã quét còn đúng chỗ, đúng túi và không bị che."""
    if not layout_on(tab.config):
        return x, y
    bag = tab.config.keep_layout_bag if kind == "keep" else None
    point = tab._layout_reader().cell_point(kind, (x, y), tab._layout_wait, bag)
    return tab._from_frida(point, f"ô {layout.TITLES[kind]}")


def layout_grid(tab, kind: str):
    """(vùng lưới, tâm từng ô) theo px màn hình."""
    c = tab.config
    region, rows, cols = ((c.bag_grid_region, c.bag_rows, c.bag_cols) if kind == "bag"
                          else (c.keep_grid_region, c.keep_rows, c.keep_cols))
    if not layout_on(c):
        pixels = tab._reg(region)
        return pixels, compute_grid_centers(pixels, rows, cols)
    expected = (layout.BAG_ROWS, layout.BAG_COLS) if kind == "bag" else (layout.KEEP_ROWS, layout.KEEP_COLS)
    if (rows, cols) != expected:
        raise ValueError(f"{layout.TITLES[kind]} trong game có {expected[0]} hàng x {expected[1]} cột, cấu hình đang "
                         f"là {rows} x {cols}. Đã dừng.")
    frames = tab._layout_reader().cells(kind, tab._layout_wait, c.keep_layout_bag if kind == "keep" else None)
    return layout.bounds(frames), [f.center for f in frames]


def run_mode_text(scan_only: bool, auto_buy: bool, move_mode: str) -> str:
    """F7 sẽ làm gì với cấu hình này."""
    if scan_only or SCAN_ONLY_FORCED:
        return "F7 CHỈ QUÉT THỬ: không hủy, không mua, không chuyển"
    actions = ["HỦY đồ", *(["CHUYỂN đồ"] if move_mode != "leave" else []), *(["MUA"] if auto_buy and not NO_BUY_FORCED else [])]
    return "F7 CHẠY THẬT: sẽ " + ", ".join(actions)


def wait_no_tooltip(tab, seconds: float) -> bool:
    """Chờ bảng thuộc tính tắt sau khi rê ra ngoài ô, tối đa `seconds`. Tốc độ nhanh: hai khung hình liền game không
    vẽ bảng nào là xong; tốc độ cũ: chờ đủ. True nếu bị dừng."""
    if not isinstance(tab._fast, FastDestroy):
        return tab._stop_event.wait(seconds)
    end, clear = time.perf_counter() + seconds, 0
    while time.perf_counter() < end:
        try:
            clear = 0 if tab._layout.snapshot().panels() else clear + 1
        except (Stopped, GameWindowError):
            raise
        except Exception:
            clear = 0
        if clear >= 2:
            return tab._stop_event.is_set()
        if tab._stop_event.wait(0.01):
            return True
    return tab._stop_event.is_set()


LEFT = "để lại"  # Kết quả cất món: chưa làm được lúc này, món còn nguyên ở chỗ cũ.


class BagFilterTab(ttk.Frame):
    """Tab Auto Mua Thương Thành & Lọc Đồ Túi B (cất đồ ngon sang Túi Đế Vương, hủy đồ rác)."""

    _hook: Optional[VirtualHoverHook] = None
    _text_reader: Optional[TooltipTextReader] = None
    _frida_text_active = False
    _frida_text_problem = ""
    _frida_dumps = 0
    _cursorless: Optional[CursorlessInput] = None
    _wgc = None
    _layout: Optional[layout.LayoutReader] = None
    _boards: Optional[layout.LayoutReader] = None  # Đọc bảng của món đang rê; None = bản game chưa được hỗ trợ.
    _board_proven = False  # Trong phiên này bảng đã khớp chuỗi Lua ít nhất một lần.
    _unit = None  # ((bộ đọc, khung client), px cho một đơn vị giao diện)
    _located: Tuple = ()  # ((điểm, tên), ...) vừa kiểm bằng Frida, dùng cho đúng một lần bấm kế tiếp.
    _dpi_note = None
    _tooltip_note = None
    # Mỗi lúc chỉ một phiên hook + WGC (chạy F7 hoặc một nút thử).
    _session_lock = SESSION_LOCK

    _wait_hidden = False  # Chỉ trong lúc F7: cửa sổ game tạm ẩn thì chờ thay vì dừng.
    _left_by_pid: dict[int, tuple] = {}  # Mỗi tab có bản riêng, đặt trong __init__.
    _hidden_count = 0     # Số lần đã chờ như vậy, hoặc chờ game khựng vẽ lại.
    _shop_key = False     # Phím J đã được tool bấm để mở Shop J trong lần mua này.
    _fast: Optional[FastDestroy] = None  # Chỉ có trong lúc F7 chạy ở tốc độ nhanh, mỗi phiên (PID) một cái.

    def __init__(
        self,
        parent: tk.Misc,
        root: tk.Tk,
        ocr: VietnameseOCREngine,
        on_before_start: Optional[Callable[[], None]] = None,
        game_target=None,
    ) -> None:
        super().__init__(parent, padding=8)
        self.root = root
        self.ocr = ocr
        self._on_before_start = on_before_start
        # Game tab này điều khiển (PID/HWND + khóa phiên hook); None = game mặc định của tool.
        self.game_target = game_target
        if game_target is not None:
            self._session_lock = game_target.session_lock
        self.config = BagFilterConfig.load()
        self.config.migrate_coordinates(load_ref_client_rect())

        self._running = False
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._preview_photo: Optional[ImageTk.PhotoImage] = None

        self._batch_count = 0
        self._scanned_count = 0
        self._kept_count = 0
        self._destroyed_count = 0
        self._empty_count = 0
        self._destroy_mode_active = False
        self._left_by_pid: dict[int, tuple] = {}    # (Target, Item) tool nhấc rồi dừng khi món còn trên chuột, theo từng game.
        self._pending_by_pid: dict[int, dict] = {}  # Lệnh Hủy chưa xác nhận của từng game.
        self._run_geometry: tuple[int, tuple[int, int, int, int]] | None = None
        self._last_hover_pt: Tuple[int, int] = (0, 0)
        self._expected_mouse_pos: Optional[Tuple[int, int]] = None
        self._last_bot_move_ts: float = 0.0

        self._build_ui()
        self._load_config_to_ui()

    @property
    def is_running(self) -> bool:
        return self._running

    def _build_ui(self) -> None:
        workspace = ui.Workspace(self)
        left, right = workspace.main, workspace.monitor

        # === LEFT 1: Lưới Túi B & Tooltip ===
        f1 = ui.fold(workspace.tools, 2, "Lưới Túi B, cửa sổ và thử thao tác")
        f1.columnconfigure(1, weight=1)

        ttk.Label(f1, text="Lưới Túi B:").grid(row=0, column=0, sticky="w", pady=2)
        self.lbl_bag_grid = ttk.Label(f1, text="Chưa chọn", foreground="#b91c1c", font=("Consolas", 9, "bold"))
        self.lbl_bag_grid.grid(row=0, column=1, sticky="w", padx=4)
        ttk.Button(f1, text="Chọn lưới Túi B", command=self._pick_bag_grid).grid(row=0, column=2, padx=2)
        ttk.Button(f1, text="Test ô #1", command=self._test_first_slot).grid(row=0, column=3, padx=2)

        row_rc = ttk.Frame(f1)
        row_rc.grid(row=1, column=0, columnspan=4, sticky="ew", pady=3)
        ttk.Label(row_rc, text="Hàng:").pack(side=tk.LEFT)
        self.var_bag_rows = tk.IntVar(value=7)
        ttk.Spinbox(row_rc, from_=1, to=20, width=3, textvariable=self.var_bag_rows).pack(side=tk.LEFT, padx=(2, 8))
        ttk.Label(row_rc, text="Cột:").pack(side=tk.LEFT)
        self.var_bag_cols = tk.IntVar(value=5)
        ttk.Spinbox(row_rc, from_=1, to=20, width=3, textvariable=self.var_bag_cols).pack(side=tk.LEFT, padx=(2, 10))

        ttk.Label(row_rc, text="Tooltip:").pack(side=tk.LEFT)
        self.var_tooltip_mode = tk.StringVar(value=TOOLTIP_KEY_TO_LABEL["right"])
        ttk.Combobox(
            row_rc,
            textvariable=self.var_tooltip_mode,
            values=[lbl for _, lbl in TOOLTIP_MODES],
            state="readonly",
            width=11,
        ).pack(side=tk.LEFT, padx=3)
        self.var_tt_w = tk.IntVar(value=360)
        self.var_tt_h = tk.IntVar(value=440)
        ttk.Spinbox(row_rc, from_=150, to=800, increment=20, width=4, textvariable=self.var_tt_w).pack(side=tk.LEFT, padx=(4, 1))
        ttk.Label(row_rc, text="×").pack(side=tk.LEFT)
        ttk.Spinbox(row_rc, from_=150, to=900, increment=20, width=4, textvariable=self.var_tt_h).pack(side=tk.LEFT, padx=(1, 4))
        ttk.Button(row_rc, text="Vùng cố định", command=self._pick_fixed_tooltip).pack(side=tk.RIGHT)

        # Dòng xử lý túi 130 ô (35 ô/trang): Sắp xếp hoặc Lăn chuột
        row_pg = ttk.Frame(f1)
        row_pg.grid(row=2, column=0, columnspan=4, sticky="ew", pady=3)
        ttk.Label(row_pg, text="Hết 35 ô:").pack(side=tk.LEFT)
        self.var_page_mode = tk.StringVar(value=PAGE_KEY_TO_LABEL["sort"])
        ttk.Combobox(
            row_pg,
            textvariable=self.var_page_mode,
            values=[lbl for _, lbl in PAGE_MODES],
            state="readonly",
            width=25,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(row_pg, text="Lăn:").pack(side=tk.LEFT, padx=(4, 1))
        self.var_scroll_notches = tk.IntVar(value=7)
        ttk.Spinbox(row_pg, from_=1, to=30, width=3, textvariable=self.var_scroll_notches).pack(side=tk.LEFT)
        ttk.Label(row_pg, text="Trang:").pack(side=tk.LEFT, padx=(4, 1))
        self.var_scroll_pages = tk.IntVar(value=4)
        ttk.Spinbox(row_pg, from_=1, to=10, width=3, textvariable=self.var_scroll_pages).pack(side=tk.LEFT)

        ttk.Label(f1, text="Sắp xếp").grid(row=3, column=0, sticky="w", pady=2)
        self.lbl_sort_btn = ttk.Label(f1, text="(Chọn nếu dùng Sắp xếp)", foreground="#475569", font=("Consolas", 9))
        self.lbl_sort_btn.grid(row=3, column=1, sticky="w", padx=4)
        ttk.Button(f1, text="Chọn nút", command=self._pick_sort_btn).grid(row=3, column=2, padx=2)
        ttk.Button(f1, text="Test lăn", command=self._test_scroll).grid(row=3, column=3, padx=2)

        # Tự động kiểm tra mở (phím B / J) & kéo Túi B + Thương Thành J về đúng vị trí cố định
        arr_row1 = ttk.Frame(f1)
        arr_row1.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(5, 2))
        self.var_auto_arrange = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            arr_row1,
            text="Tự mở và căn Túi B, Shop J khi bắt đầu",
            variable=self.var_auto_arrange,
        ).pack(side=tk.LEFT)
        ttk.Button(arr_row1, text="Test căn B & J", command=self._test_arrange_windows).pack(side=tk.RIGHT, padx=2)

        arr_row2 = ttk.Frame(f1)
        arr_row2.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(0, 2))
        ttk.Button(arr_row2, text="Lưu tiêu đề B", command=self._save_bag_title_template).pack(side=tk.LEFT, padx=(0, 3))
        self.lbl_bag_title = ttk.Label(arr_row2, text="(Chưa lưu)", foreground="#475569", font=("Consolas", 8))
        self.lbl_bag_title.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(arr_row2, text="Lưu tiêu đề J", command=self._save_shop_title_template).pack(side=tk.LEFT, padx=(0, 3))
        self.lbl_shop_title = ttk.Label(arr_row2, text="(Chưa lưu)", foreground="#475569", font=("Consolas", 8))
        self.lbl_shop_title.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(arr_row2, text="Tab Phược Hồn", command=self._pick_shop_tab_pt).pack(side=tk.RIGHT, padx=2)

        # === LEFT 2: Hủy đồ rác & Cất đồ ngon sang Túi Đế Vương ===
        f2 = ui.fold(workspace.tools, 4, "Hủy đồ và cất vào Túi Đế Vương")
        f2.columnconfigure(1, weight=1)

        ttk.Label(f2, text="Hủy bỏ").grid(row=0, column=0, sticky="w", pady=2)
        self.lbl_destroy_btn = ttk.Label(f2, text="Chưa chọn", foreground="#b91c1c", font=("Consolas", 9, "bold"))
        self.lbl_destroy_btn.grid(row=0, column=1, sticky="w", padx=4)
        ttk.Button(f2, text="Chọn điểm", command=self._pick_destroy_btn).grid(row=0, column=2, padx=2)
        self.var_destroy_order = tk.StringVar(value=DESTROY_KEY_TO_LABEL["btn_then_item"])
        ttk.Combobox(
            f2,
            textvariable=self.var_destroy_order,
            values=[lbl for _, lbl in DESTROY_ORDERS],
            state="readonly",
            width=21,
        ).grid(row=0, column=3, padx=2)

        ttk.Label(f2, text="Xác nhận").grid(row=1, column=0, sticky="w", pady=2)
        self.lbl_destroy_confirm = ttk.Label(f2, text="(Tùy chọn)", foreground="#475569", font=("Consolas", 9))
        self.lbl_destroy_confirm.grid(row=1, column=1, sticky="w", padx=4)
        ttk.Button(f2, text="Chọn điểm", command=self._pick_destroy_confirm).grid(row=1, column=2, padx=2)
        cf_right = ttk.Frame(f2)
        cf_right.grid(row=1, column=3, sticky="w", padx=2)
        ttk.Button(cf_right, text="Bỏ", width=4, command=self._clear_destroy_confirm).pack(side=tk.LEFT, padx=(0, 4))
        self.var_destroy_enter = tk.BooleanVar(value=True)
        ttk.Checkbutton(cf_right, text="Nhấn Enter", variable=self.var_destroy_enter).pack(side=tk.LEFT)

        ttk.Label(f2, text="Đế Vương").grid(row=2, column=0, sticky="w", pady=2)
        self.lbl_keep_grid = ttk.Label(f2, text="Chưa chọn", foreground="#b91c1c", font=("Consolas", 9, "bold"))
        self.lbl_keep_grid.grid(row=2, column=1, sticky="w", padx=4)
        ttk.Button(f2, text="Chọn lưới", command=self._pick_keep_grid).grid(row=2, column=2, padx=2)
        self.var_move_mode = tk.StringVar(value=MOVE_KEY_TO_LABEL["drag"])
        ttk.Combobox(
            f2,
            textvariable=self.var_move_mode,
            values=[lbl for _, lbl in MOVE_MODES],
            state="readonly",
            width=21,
        ).grid(row=2, column=3, padx=2)

        ttk.Label(f2, text="Cất vào").grid(row=4, column=0, sticky="w", pady=2)
        self.var_keep_bag = tk.StringVar(value=KEEP_BAG_LABELS[""])
        ttk.Combobox(f2, textvariable=self.var_keep_bag, values=list(KEEP_BAG_LABELS.values()), state="readonly",
                     width=33).grid(row=4, column=1, columnspan=3, sticky="w", padx=4)

        k_row = ttk.Frame(f2)
        k_row.grid(row=3, column=0, columnspan=4, sticky="ew", pady=2)
        ttk.Label(k_row, text="Hàng").pack(side=tk.LEFT)
        self.var_keep_rows = tk.IntVar(value=5)
        ttk.Spinbox(k_row, from_=1, to=20, width=4, textvariable=self.var_keep_rows).pack(side=tk.LEFT, padx=(3, 10))
        ttk.Label(k_row, text="Cột").pack(side=tk.LEFT)
        self.var_keep_cols = tk.IntVar(value=6)
        ttk.Spinbox(k_row, from_=1, to=20, width=4, textvariable=self.var_keep_cols).pack(side=tk.LEFT, padx=(3, 10))
        ttk.Label(k_row, text="Ô trống (từ 0)").pack(side=tk.LEFT)
        self.var_keep_idx = tk.IntVar(value=0)
        ttk.Spinbox(k_row, from_=0, to=400, width=5, textvariable=self.var_keep_idx).pack(side=tk.LEFT, padx=3)
        ttk.Button(k_row, text="Về 0", command=lambda: self.var_keep_idx.set(0)).pack(side=tk.LEFT, padx=4)

        # === LEFT 3: Tự động mua đợt mới (Hàng đợi nhiều món Thương Thành - treo qua đêm) ===
        f3 = ttk.LabelFrame(left, text="Hàng đợi Thương Thành", style="Section.TLabelframe", padding=6)
        f3.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        f3.columnconfigure(1, weight=1)

        top_buy = ttk.Frame(f3)
        top_buy.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 4))
        self.var_auto_buy = tk.BooleanVar(value=True)
        ttk.Checkbutton(top_buy, text="Tự mua thật", variable=self.var_auto_buy).pack(side=tk.LEFT)
        self.var_buy_toggle_j = tk.BooleanVar(value=False)
        ttk.Checkbutton(top_buy, text="Bấm J", variable=self.var_buy_toggle_j).pack(side=tk.LEFT, padx=(6, 4))
        ttk.Label(top_buy, text="SL").pack(side=tk.LEFT, padx=(4, 2))
        self.var_buy_qty = tk.IntVar(value=100)
        ttk.Spinbox(top_buy, from_=1, to=999, width=4, textvariable=self.var_buy_qty).pack(side=tk.LEFT)
        ttk.Label(top_buy, text="Giữ").pack(side=tk.LEFT, padx=(6, 2))
        self.var_target_good = tk.IntVar(value=0)
        ttk.Spinbox(top_buy, from_=0, to=99, width=3, textvariable=self.var_target_good).pack(side=tk.LEFT)
        ttk.Label(top_buy, text="Đợt").pack(side=tk.LEFT, padx=(6, 2))
        self.var_max_batches = tk.IntVar(value=0)
        ttk.Spinbox(top_buy, from_=0, to=999, width=4, textvariable=self.var_max_batches).pack(side=tk.LEFT)

        ttk.Label(top_buy, text="0 = ∞", foreground="#475569").pack(side=tk.LEFT, padx=5)

        # Danh sách nhiều món (mỗi món có 1 tọa độ Icon túi xanh riêng)
        q_frame = ttk.Frame(f3)
        q_frame.grid(row=1, column=0, columnspan=4, sticky="ew", pady=2)
        q_frame.columnconfigure(0, weight=1)
        self.lst_shop_items = tk.Listbox(q_frame, height=3, font=("Consolas", 9), exportselection=False)
        self.lst_shop_items.grid(row=0, column=0, rowspan=2, sticky="ew", padx=(0, 4))
        actions = ttk.Frame(q_frame)
        actions.grid(row=2, column=0, sticky="ew", pady=(5, 0))
        ttk.Button(actions, text="+ Thêm món (túi xanh)", command=self._add_shop_item).pack(side=tk.LEFT)
        ttk.Button(actions, text="Đặt làm món hiện tại", command=self._set_current_shop_item).pack(side=tk.LEFT, padx=5)
        ttk.Button(actions, text="Xóa món", command=self._delete_shop_item).pack(side=tk.RIGHT)

        purchase = ui.fold(workspace.tools, 0, "Tọa độ mua và thử nhập số lượng")
        purchase.columnconfigure(1, weight=1)
        tests = ttk.Frame(purchase)
        tests.grid(row=4, column=0, columnspan=4, sticky="ew", pady=6)
        ttk.Button(tests, text="Thử nhập SL • Không mua",
                   command=lambda: self._test_buy(confirm=False)).pack(side=tk.LEFT)
        ttk.Button(tests, text="Mua thật…", style="Danger.TButton",
                   command=self._confirm_real_purchase).pack(side=tk.RIGHT)
        ttk.Label(purchase, text="Ô số lượng").grid(row=2, column=0, sticky="w", pady=2)
        self.lbl_buy_qty_pt = ttk.Label(purchase, text="Chưa chọn", foreground="#b91c1c", font=("Consolas", 9, "bold"))
        self.lbl_buy_qty_pt.grid(row=2, column=1, sticky="w", padx=4)
        ttk.Button(purchase, text="Chọn điểm", command=self._pick_buy_qty).grid(row=2, column=2, padx=2)
        ttk.Button(purchase, text="Bỏ", width=4, command=self._clear_buy_qty).grid(row=2, column=3, padx=2)

        ttk.Label(purchase, text="Nút mua").grid(row=3, column=0, sticky="w", pady=2)
        self.lbl_buy_cf_pt = ttk.Label(purchase, text="Chưa chọn", foreground="#b91c1c", font=("Consolas", 9, "bold"))
        self.lbl_buy_cf_pt.grid(row=3, column=1, sticky="w", padx=4)
        ttk.Button(purchase, text="Chọn điểm", command=self._pick_buy_confirm).grid(row=3, column=2, padx=2)
        ttk.Button(purchase, text="Bỏ", width=4, command=self._clear_buy_confirm).grid(row=3, column=3, padx=2)

        # === LEFT 4: Lọc theo 12 Môn Phái ===
        f_sect = ttk.LabelFrame(left, text="Kỹ năng theo môn phái", style="Section.TLabelframe", padding=6)
        f_sect.grid(row=3, column=0, sticky="ew", pady=(0, 6))
        f_sect.columnconfigure(0, weight=1)

        sect_top = ttk.Frame(f_sect)
        sect_top.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.var_sect_enabled = tk.BooleanVar(value=False)
        ttk.Checkbutton(sect_top, text="Lọc phái đã chọn", variable=self.var_sect_enabled).pack(side=tk.LEFT)
        ttk.Label(sect_top, text="Cấp ≥").pack(side=tk.LEFT, padx=(10, 2))
        self.var_sect_min_lv = tk.IntVar(value=3)
        ttk.Spinbox(sect_top, from_=1, to=5, width=3, textvariable=self.var_sect_min_lv).pack(side=tk.LEFT)
        ttk.Button(sect_top, text="Chọn hết", width=8, command=lambda: self._set_all_sects(True)).pack(side=tk.RIGHT, padx=2)
        ttk.Button(sect_top, text="Bỏ hết", width=7, command=lambda: self._set_all_sects(False)).pack(side=tk.RIGHT, padx=2)

        sect_grid = ttk.Frame(f_sect)
        sect_grid.grid(row=1, column=0, sticky="ew")
        sect_grid.columnconfigure(1, weight=1)
        sect_grid.columnconfigure(3, weight=1)
        self.var_sects: dict[str, tk.BooleanVar] = {}
        self.var_sect_skills: dict[str, tk.StringVar] = {}
        for i, sect_name in enumerate(ALL_12_SECTS):
            var = tk.BooleanVar(value=False)
            sk_var = tk.StringVar(value="")
            self.var_sects[sect_name] = var
            self.var_sect_skills[sect_name] = sk_var
            r_idx, half = divmod(i, 2)
            col_cb = half * 2
            col_en = col_cb + 1
            ttk.Checkbutton(sect_grid, text=sect_name, variable=var).grid(
                row=r_idx, column=col_cb, sticky="w", padx=(2, 2), pady=1
            )
            ttk.Entry(sect_grid, textvariable=sk_var, width=12).grid(
                row=r_idx, column=col_en, sticky="ew", padx=(0, 8), pady=1
            )

        ttk.Label(
            f_sect, wraplength=420,
            text="Để trống để lấy mọi kỹ năng. Ví dụ nhập nhiều tên: Hữu Phong | Cương Trực.",
            foreground="#475569",
            font=("Segoe UI", 8),
        ).grid(row=2, column=0, sticky="w", pady=(3, 0))

        # === LEFT 5: Điều kiện lọc đồ ngon ===
        f4 = ttk.LabelFrame(left, text="Thuộc tính cần giữ • OPT xanh lá", style="Section.TLabelframe", padding=6)
        f4.grid(row=4, column=0, sticky="ew", pady=(0, 4))
        f4.columnconfigure(0, weight=1)

        cond_r = ttk.Frame(f4)
        cond_r.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ttk.Label(cond_r, text="Số dòng tối thiểu").pack(side=tk.LEFT)
        self.var_min_matched = tk.IntVar(value=3)
        ttk.Spinbox(cond_r, from_=1, to=10, width=4, textvariable=self.var_min_matched).pack(side=tk.LEFT, padx=(4, 12))
        self.var_ignore_diac = tk.BooleanVar(value=True)
        ttk.Checkbutton(cond_r, text="Bỏ qua dấu tiếng Việt", variable=self.var_ignore_diac).pack(side=tk.LEFT)

        add_r = ttk.Frame(f4)
        add_r.grid(row=1, column=0, sticky="ew", pady=(0, 4))
        ttk.Label(add_r, text="Dòng:").pack(side=tk.LEFT)
        self.var_new_name = tk.StringVar()
        ttk.Combobox(add_r, textvariable=self.var_new_name, values=TNGH_STAT_PRESETS, width=18).pack(side=tk.LEFT, padx=3)
        ttk.Label(add_r, text="≥").pack(side=tk.LEFT, padx=(4, 2))
        self.var_new_min = tk.StringVar()
        ttk.Entry(add_r, textvariable=self.var_new_min, width=6).pack(side=tk.LEFT, padx=2)
        self.var_new_req = tk.BooleanVar(value=False)
        ttk.Checkbutton(add_r, text="Bắt buộc", variable=self.var_new_req).pack(side=tk.LEFT, padx=4)
        ttk.Button(add_r, text="+ Thêm", command=self._add_rule).pack(side=tk.LEFT, padx=2)

        cols = ("enabled", "name", "min_val", "required")
        self.tree_rules = ttk.Treeview(f4, columns=cols, show="headings", height=5, selectmode="browse")
        self.tree_rules.heading("enabled", text="Bật")
        self.tree_rules.heading("name", text="Tên dòng thuộc tính")
        self.tree_rules.heading("min_val", text="Giá trị >=")
        self.tree_rules.heading("required", text="Bắt buộc")
        self.tree_rules.column("enabled", width=45, anchor="center")
        self.tree_rules.column("name", width=210, anchor="w")
        self.tree_rules.column("min_val", width=80, anchor="center")
        self.tree_rules.column("required", width=80, anchor="center")
        self.tree_rules.grid(row=2, column=0, sticky="ew")

        br = ttk.Frame(f4)
        br.grid(row=3, column=0, sticky="ew", pady=(4, 0))
        ttk.Button(br, text="Bật / Tắt", command=self._toggle_rule_enabled).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(br, text="Đổi Bắt buộc", command=self._toggle_rule_required).pack(side=tk.LEFT, padx=3)
        ttk.Button(br, text="Xóa dòng", command=self._delete_selected_rule).pack(side=tk.LEFT, padx=3)
        ttk.Button(br, text="Nạp 5 dòng Hoa Sơn", command=self._load_hoa_son_bag_preset).pack(side=tk.RIGHT)

        # === RIGHT 1: Điều khiển ===
        ctrl = workspace.controls
        self.btn_start = tk.Button(
            ctrl,
            text="▶ LỌC TÚI B (F7)",
            bg="#16a34a",
            fg="#ffffff",
            activebackground="#15803d",
            activeforeground="#ffffff",
            font=("Segoe UI", 10, "bold"),
            relief=tk.FLAT,
            pady=7,
            command=self.start_auto,
        )
        self.btn_start.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self.btn_stop = tk.Button(
            ctrl,
            text="■ DỪNG (F8 / ESC)",
            bg="#dc2626",
            fg="#ffffff",
            activebackground="#b91c1c",
            activeforeground="#ffffff",
            font=("Segoe UI", 10, "bold"),
            relief=tk.FLAT,
            pady=7,
            state=tk.DISABLED,
            command=self.stop_auto,
        )
        self.btn_stop.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        # Chế độ F7 sẽ chạy, luôn nhìn thấy cạnh nút bắt đầu.
        mode = ttk.Frame(ctrl)
        mode.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        mode.columnconfigure(1, weight=1)
        self.var_scan_only = tk.BooleanVar(value=False)
        chk_scan = ttk.Checkbutton(mode, text="Chỉ quét thử", variable=self.var_scan_only)
        chk_scan.grid(row=0, column=0, sticky="w")
        if SCAN_ONLY_FORCED:
            chk_scan.state(["disabled"])
        self.lbl_mode = tk.Label(mode, anchor="w", font=("Segoe UI", 9, "bold"), fg="#ffffff", padx=6)
        self.lbl_mode.grid(row=0, column=1, sticky="ew", padx=(6, 0))

        self.lbl_status = ui.Status(ctrl, text="Trạng thái: Sẵn sàng", font=("Segoe UI", 9, "bold"), foreground="#0f172a")
        self.lbl_status.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 2))
        self.lbl_stats = ttk.Label(ctrl, text="Đợt: 0 | Quét: 0 | Ngon: 0 | Hủy: 0 | Trống: 0", font=("Consolas", 9), foreground="#334155")
        self.lbl_stats.grid(row=3, column=0, columnspan=2, sticky="w")

        # === RIGHT 2: Tốc độ, chuột và cách đọc ===
        spd = ui.fold(workspace.tools, 8, "Nâng cao • Tốc độ, chuột và cách đọc")
        s1 = ttk.Frame(spd)
        s1.pack(fill=tk.X)
        ttk.Label(s1, text="Đợi tooltip(s):").pack(side=tk.LEFT)
        self.var_hover_delay = tk.DoubleVar(value=3.5)
        ttk.Spinbox(s1, from_=0.1, to=10.0, increment=0.5, width=5, textvariable=self.var_hover_delay).pack(side=tk.LEFT, padx=(2, 8))
        ttk.Label(s1, text="Đợi thao tác(s):").pack(side=tk.LEFT)
        self.var_action_delay = tk.DoubleVar(value=0.20)
        ttk.Spinbox(s1, from_=0.08, to=2.0, increment=0.04, width=5, textvariable=self.var_action_delay).pack(side=tk.LEFT, padx=(2, 8))

        s2 = ttk.Frame(spd)
        s2.pack(fill=tk.X, pady=(4, 0))
        self.var_yield_mouse = tk.BooleanVar(value=True)
        self.chk_yield = ttk.Checkbutton(s2, text="Tự nhường chuột, chạy lại sau(s):", variable=self.var_yield_mouse)
        self.chk_yield.pack(side=tk.LEFT)
        self.var_yield_sec = tk.DoubleVar(value=3.0)
        ttk.Spinbox(s2, from_=1.0, to=30.0, increment=0.5, width=4, textvariable=self.var_yield_sec).pack(side=tk.LEFT, padx=(2, 8))
        self.var_bg_mode = tk.BooleanVar(value=False)

        nm = ttk.Frame(spd)
        nm.pack(fill=tk.X, pady=(4, 0))
        self.var_no_mouse = tk.BooleanVar(value=False)
        ttk.Checkbutton(nm, text=NO_MOUSE_LABEL, variable=self.var_no_mouse,
                        command=self._toggle_no_mouse).pack(side=tk.LEFT)
        nm_tests = ttk.Frame(spd)
        nm_tests.pack(fill=tk.X, pady=(2, 0))
        ttk.Button(nm_tests, text="Rê ảo ô #1",
                   command=lambda: self._test_first_slot(no_mouse=True)).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(nm_tests, text="Thử sắp xếp ngầm", command=self._test_no_mouse_sort).pack(side=tk.LEFT, padx=3)
        ttk.Button(nm_tests, text="Thử chuyển ô", command=self._test_no_mouse_move).pack(side=tk.LEFT, padx=3)
        ttk.Button(nm_tests, text="Ghi chuột thật (5s)", command=self._record_real_mouse).pack(side=tk.LEFT, padx=3)

        s3 = ttk.Frame(spd)
        s3.pack(fill=tk.X, pady=(3, 0))
        self.var_frida_text = tk.BooleanVar(value=True)
        ttk.Checkbutton(s3, text="Đọc tooltip bằng Frida (bỏ tick = OCR)", variable=self.var_frida_text,
                        command=self._apply_reader_ui).pack(side=tk.LEFT)
        for var in (self.var_scan_only, self.var_auto_buy, self.var_move_mode):
            var.trace_add("write", lambda *_: self._show_run_mode())
        self._show_run_mode()
        self.var_frida_compare = tk.BooleanVar(value=True)
        ttk.Checkbutton(s3, text="So sánh OCR khi quét thử", variable=self.var_frida_compare).pack(side=tk.LEFT, padx=(8, 0))

        s3l = ttk.Frame(spd)
        s3l.pack(fill=tk.X, pady=(2, 0))
        self.var_frida_layout = tk.BooleanVar(value=False)
        ttk.Checkbutton(s3l, text="Tự tìm nút và ô bằng Frida (thử nghiệm)", variable=self.var_frida_layout,
                        command=self._toggle_layout).pack(side=tk.LEFT)
        ttk.Button(s3l, text="Nhận món Shop J + Đế Vương", command=self._assign_layout).pack(side=tk.LEFT, padx=(8, 0))
        s3f = ttk.Frame(spd)
        s3f.pack(fill=tk.X, pady=(2, 0))
        self.var_fast_destroy = tk.BooleanVar(value=True)
        ttk.Checkbutton(s3f, text="Hủy nhanh theo tín hiệu game (bỏ tick = tốc độ cũ)",
                        variable=self.var_fast_destroy).pack(side=tk.LEFT)
        s3g = ttk.Frame(spd)
        s3g.pack(fill=tk.X, pady=(2, 0))
        self.var_batch_filter = tk.BooleanVar(value=False)
        ttk.Checkbutton(s3g, text="Lọc loạt: đọc cả lưới từ bộ nhớ (đang thử, bỏ tick = rê từng món)",
                        variable=self.var_batch_filter).pack(side=tk.LEFT)

        # Chỉ có tác dụng khi bỏ tick Frida (đọc tooltip bằng OCR): tự mờ đi khi đọc bằng Frida.
        s3b = ttk.Frame(spd)
        s3b.pack(fill=tk.X, pady=(2, 0))
        ttk.Label(s3b, text="Khi đọc bằng OCR:", foreground="#475569").pack(side=tk.LEFT, padx=(0, 4))
        self.var_only_green = tk.BooleanVar(value=True)
        self.var_fast_skill = tk.BooleanVar(value=True)
        self.var_invert = tk.BooleanVar(value=True)
        self.var_upscale = tk.DoubleVar(value=2.0)
        self._ocr_only_widgets = [
            ttk.Checkbutton(s3b, text="Chỉ OPT xanh + kỹ năng", variable=self.var_only_green),
            ttk.Checkbutton(s3b, text="Đọc nhanh (kỹ năng trước)", variable=self.var_fast_skill),
            ttk.Checkbutton(s3b, text="Đảo màu", variable=self.var_invert),
            ttk.Label(s3b, text="Zoom:"),
            ttk.Spinbox(s3b, from_=1.0, to=4.0, increment=0.5, width=4, textvariable=self.var_upscale),
        ]
        for widget in self._ocr_only_widgets:
            widget.pack(side=tk.LEFT, padx=(0, 6))
        s4 = ttk.Frame(spd)
        s4.pack(fill=tk.X, pady=(2, 0))
        self.var_beep = tk.BooleanVar(value=True)
        ttk.Checkbutton(s4, text="Kêu bíp", variable=self.var_beep).pack(side=tk.LEFT, padx=(0, 8))
        self.var_save_ss = tk.BooleanVar(value=True)
        ttk.Checkbutton(s4, text="Lưu ảnh đồ ngon", variable=self.var_save_ss).pack(side=tk.LEFT)

        # === RIGHT 3: Ảnh xem trước ===
        prev = ttk.LabelFrame(right, text="Ảnh Tooltip gần nhất", style="Section.TLabelframe", padding=4)
        prev.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.lbl_preview = tk.Label(
            prev,
            text="Chọn lưới Túi B rồi bấm 'Test ô #1' để kiểm tra",
            bg="#0f172a",
            fg="#94a3b8",
            height=6,
            font=("Segoe UI", 9),
        )
        self.lbl_preview.pack(fill=tk.X)

        # === RIGHT 4: Kết quả OCR ===
        ocr_f = ttk.LabelFrame(right, text="Các dòng đọc được", style="Section.TLabelframe", padding=4)
        ocr_f.grid(row=3, column=0, sticky="ew", pady=(0, 6))
        self.txt_ocr = tk.Text(ocr_f, height=5, font=("Consolas", 9), state=tk.DISABLED, bg="#f8fafc")
        self.txt_ocr.tag_configure("match", background="#dcfce7", foreground="#166534", font=("Consolas", 9, "bold"))
        self.txt_ocr.tag_configure("normal", foreground="#334155")
        self.txt_ocr.pack(fill=tk.X)

        # === RIGHT 5: Log ===
        log_f = ttk.LabelFrame(right, text="Nhật ký lọc túi", style="Section.TLabelframe", padding=4)
        log_f.grid(row=4, column=0, sticky="nsew")
        log_f.rowconfigure(0, weight=1)
        log_f.columnconfigure(0, weight=1)
        self.txt_log = scrolledtext.ScrolledText(log_f, height=7, font=("Consolas", 9), state=tk.DISABLED)
        self.txt_log.grid(row=0, column=0, sticky="nsew")

        ui.finish(self, workspace)

    # ---------------- Config Sync ----------------

    def _load_config_to_ui(self) -> None:
        c = self.config
        self.var_auto_arrange.set(c.auto_arrange_windows)
        self.var_bag_rows.set(c.bag_rows)
        self.var_bag_cols.set(c.bag_cols)
        self.var_page_mode.set(PAGE_KEY_TO_LABEL.get(c.page_mode, PAGE_KEY_TO_LABEL["sort"]))
        self.var_scroll_notches.set(c.scroll_notches)
        self.var_scroll_pages.set(c.scroll_pages)
        self.var_tooltip_mode.set(TOOLTIP_KEY_TO_LABEL.get(c.tooltip_mode, TOOLTIP_KEY_TO_LABEL["right"]))
        self.var_tt_w.set(c.tooltip_width)
        self.var_tt_h.set(c.tooltip_height)
        self.var_destroy_order.set(DESTROY_KEY_TO_LABEL.get(c.destroy_order, DESTROY_KEY_TO_LABEL["btn_then_item"]))
        self.var_destroy_enter.set(c.destroy_press_enter)
        self.var_keep_rows.set(c.keep_rows)
        self.var_keep_cols.set(c.keep_cols)
        self.var_move_mode.set(MOVE_KEY_TO_LABEL.get(c.keep_move_mode, MOVE_KEY_TO_LABEL["drag"]))
        self.var_keep_idx.set(c.keep_next_index)
        self.var_auto_buy.set(c.auto_buy_enabled)
        self.var_buy_toggle_j.set(c.buy_toggle_j)
        self.var_buy_qty.set(c.buy_qty_value)
        self.var_target_good.set(c.target_good_per_item)
        self.var_max_batches.set(c.max_batches)
        self.var_yield_mouse.set(c.yield_to_user_mouse)
        self.var_yield_sec.set(c.yield_idle_sec)
        self.var_bg_mode.set(c.background_mode)
        self.var_no_mouse.set(c.no_mouse_mode)
        self._apply_no_mouse_ui()
        self.var_hover_delay.set(c.hover_delay)
        self.var_action_delay.set(c.action_delay)
        self.var_fast_destroy.set(c.fast_destroy)
        self.var_batch_filter.set(c.batch_filter)
        self.var_upscale.set(c.upscale_factor)
        self.var_invert.set(c.invert_image)
        self.var_fast_skill.set(c.fast_skill_first)
        self.var_frida_text.set(c.frida_text_mode)
        self.var_frida_layout.set(c.frida_layout_mode)
        self.var_keep_bag.set(KEEP_BAG_LABELS.get(c.keep_layout_bag, KEEP_BAG_LABELS[""]))
        self._apply_reader_ui()
        self.var_frida_compare.set(c.frida_text_compare)
        self.var_scan_only.set(c.scan_only)
        self.var_only_green.set(c.only_green_opts)
        self.var_ignore_diac.set(c.ignore_diacritics)
        self.var_min_matched.set(c.min_matched_rules)
        self.var_beep.set(c.beep_on_match)
        self.var_save_ss.set(c.save_match_screenshot)
        self.var_sect_enabled.set(c.sect_filter_enabled)
        self.var_sect_min_lv.set(c.sect_min_level)
        selected_set = set(c.selected_sects)
        for name, var in self.var_sects.items():
            var.set(name in selected_set)
            self.var_sect_skills[name].set(c.sect_skills.get(name, ""))
        self._refresh_labels()
        self._refresh_rules_tree()

    def sync_ui_to_config(self) -> None:
        c = self.config
        c.auto_arrange_windows = bool(self.var_auto_arrange.get())
        c.bag_rows = max(1, int(self.var_bag_rows.get()))
        c.bag_cols = max(1, int(self.var_bag_cols.get()))
        c.page_mode = PAGE_LABEL_TO_KEY.get(self.var_page_mode.get(), "sort")
        c.scroll_notches = max(1, int(self.var_scroll_notches.get()))
        c.scroll_pages = max(1, int(self.var_scroll_pages.get()))
        c.tooltip_mode = TOOLTIP_LABEL_TO_KEY.get(self.var_tooltip_mode.get(), "right")
        c.tooltip_width = max(120, int(self.var_tt_w.get()))
        c.tooltip_height = max(120, int(self.var_tt_h.get()))
        c.destroy_order = DESTROY_LABEL_TO_KEY.get(self.var_destroy_order.get(), "btn_then_item")
        c.destroy_press_enter = bool(self.var_destroy_enter.get())
        c.keep_rows = max(1, int(self.var_keep_rows.get()))
        c.keep_cols = max(1, int(self.var_keep_cols.get()))
        c.keep_move_mode = MOVE_LABEL_TO_KEY.get(self.var_move_mode.get(), "drag")
        c.keep_next_index = max(0, int(self.var_keep_idx.get()))
        c.auto_buy_enabled = bool(self.var_auto_buy.get())
        c.buy_toggle_j = bool(self.var_buy_toggle_j.get())
        c.buy_qty_value = max(1, int(self.var_buy_qty.get()))
        c.target_good_per_item = max(0, int(self.var_target_good.get()))
        c.max_batches = max(0, int(self.var_max_batches.get()))
        c.yield_to_user_mouse = bool(self.var_yield_mouse.get())
        c.yield_idle_sec = max(0.5, float(self.var_yield_sec.get()))
        c.background_mode = bool(self.var_bg_mode.get())
        c.no_mouse_mode = bool(self.var_no_mouse.get())
        c.hover_delay = max(0.08, float(self.var_hover_delay.get()))
        c.action_delay = max(0.08, float(self.var_action_delay.get()))
        c.fast_destroy = bool(self.var_fast_destroy.get())
        c.batch_filter = bool(self.var_batch_filter.get())
        c.upscale_factor = min(4.0, max(1.0, float(self.var_upscale.get())))
        c.invert_image = bool(self.var_invert.get())
        c.fast_skill_first = bool(self.var_fast_skill.get())
        c.frida_text_mode = bool(self.var_frida_text.get())
        c.frida_layout_mode = bool(self.var_frida_layout.get())
        c.keep_layout_bag = next((k for k, label in KEEP_BAG_LABELS.items() if label == self.var_keep_bag.get()), "")
        c.frida_text_compare = bool(self.var_frida_compare.get())
        c.scan_only = bool(self.var_scan_only.get()) or SCAN_ONLY_FORCED
        c.only_green_opts = bool(self.var_only_green.get())
        c.ignore_diacritics = bool(self.var_ignore_diac.get())
        c.min_matched_rules = max(1, int(self.var_min_matched.get()))
        c.beep_on_match = bool(self.var_beep.get())
        c.save_match_screenshot = bool(self.var_save_ss.get())
        c.sect_filter_enabled = bool(self.var_sect_enabled.get())
        c.sect_min_level = max(1, int(self.var_sect_min_lv.get()))
        c.selected_sects = [name for name, var in self.var_sects.items() if var.get()]
        c.sect_skills = {name: var.get().strip() for name, var in self.var_sect_skills.items()}
        c.save()

    def _set_all_sects(self, checked: bool) -> None:
        for var in self.var_sects.values():
            var.set(checked)
        self.sync_ui_to_config()

    def _check_sect_skill_match(self, lines: list[str]) -> Optional[Tuple[int, str, float]]:
        """
        Kiểm tra xem có dòng kỹ năng nào khớp với ÍT NHẤT 1 Môn Phái đã tick (kèm đúng kỹ năng dame chính của phái đó nếu có nhập)
        và cấp kỹ năng >= sect_min_level hay không.
        Trả về (line_idx, label, level) nếu khớp, None nếu không khớp.
        """
        c = self.config
        if not c.sect_filter_enabled or not c.selected_sects:
            return None

        for line_idx, raw_line in enumerate(lines):
            # Cấp kỹ năng là số đứng SAU dấu '+' ở cuối dòng ("[Hành Sơn]Bát Phương +2"). KHÔNG dùng max(): OCR hay đọc
            # chữ 'B' thành '8' ("8it Phuong+2") làm max() ra +8.
            # OCR cũng hay đọc số '1' thành chữ 'l' / 'I' / '|' / ']' / 'i' ("Bát Phương+l") -> coi là +1.
            line = raw_line.strip()
            m_lv = re.search(r"\+\s*(\d+|[lI|\]i!])\s*$", line)
            if m_lv:
                tok = m_lv.group(1)
                lv = float(tok) if tok.isdigit() else 1.0
            else:
                # Mất dấu '+': chỉ tin 1 chữ số ĐỨNG RIÊNG ở cuối dòng ("Bát Phương 2"), KHÔNG lấy số dính trong chữ ("8it")
                m_lv = re.search(r"(?:^|\s)(\d)\s*$", line)
                lv = float(m_lv.group(1)) if m_lv else None
            # Kỹ năng trang bị cao nhất chỉ +3 → số > 3 chắc chắn là OCR đọc sai.
            # '8' gần như luôn là '3' bị đọc nhầm (cùng nét cong); số khác > 3 thì không tin được → bỏ qua dòng.
            if lv is not None and lv > MAX_SKILL_LEVEL:
                lv = float(MAX_SKILL_LEVEL) if int(lv) == 8 else None
            if m_lv is None or lv is None or lv < c.sect_min_level:
                continue

            names = split_skill_name(line[:m_lv.start()], c.selected_sects)
            if names is None:
                continue
            sect, skill = names
            if sect not in c.selected_sects:
                continue

            raw_sk = c.sect_skills.get(sect, "").strip()
            if not raw_sk:
                # Để trống -> chấp nhận mọi kỹ năng của phái này
                return (line_idx, f"[{sect}] +{lv:g}", lv)

            skill_parts = [p.strip() for p in re.split(r"[|,]", raw_sk) if p.strip()]
            matched_skill = match_skill_name(skill, sect, skill_parts)
            if matched_skill:
                return (line_idx, f"[{sect}] {matched_skill} +{lv:g}", lv)
        return None

    @staticmethod
    def _random_opt_indices(lines: list[str]) -> set:
        """
        Vị trí 4 dòng OPT NGẪU NHIÊN trong tooltip: là 4 dòng có '+ số' (>= 2 chữ số hoặc %) nằm NGAY TRÊN dòng kỹ năng phái
        ("[Hành Sơn]Bát Phương+3"). Các dòng cố định phía trên (Lực Đạo +201, Thể Phách +205...) không bao giờ được tính.
        """
        skill_re = re.compile(r"\+\s*(\d|[lI|\]i!])\s*$")
        stat_re = re.compile(r"\+\s*\d{2,}|\d\s*%")
        skill_idx = None
        for i in range(len(lines) - 1, -1, -1):
            if skill_re.search(lines[i].strip()):
                skill_idx = i
                break
        end = skill_idx if skill_idx is not None else len(lines)
        cands = [i for i in range(end) if stat_re.search(lines[i])]
        return set(cands[-RANDOM_OPT_COUNT:])

    def _evaluate_tooltip_lines(self, lines: list[str]) -> EvaluationResult:
        """Đánh giá các dòng OCR kết hợp với bộ lọc 12 Môn Phái + kỹ năng riêng từng phái (nếu đang bật)."""
        c = self.config
        # Chỉ cho các rule dòng thuộc tính xét 4 dòng opt ngẫu nhiên (các dòng khác để trống khi đánh giá)
        opt_idx = self._random_opt_indices(lines)
        masked = [ln if i in opt_idx else "" for i, ln in enumerate(lines)]
        ev = evaluate_ocr_lines(
            masked,
            c.rules,
            c.min_matched_rules,
            ignore_diacritics=c.ignore_diacritics,
        )
        for d in ev.line_details:
            if 0 <= d.line_index < len(lines):
                d.raw_line = lines[d.line_index]
        if not (c.sect_filter_enabled and c.selected_sects):
            return ev

        sect_hit = self._check_sect_skill_match(lines)
        if sect_hit is not None:
            l_idx, label, lv = sect_hit
            # Đánh dấu dòng kỹ năng đã khớp trên khung xem trước OCR
            if 0 <= l_idx < len(ev.line_details) and ev.line_details[l_idx].matched_rule is None:
                ev.line_details[l_idx].matched_rule = StatRule(name=label, min_value=float(c.sect_min_level), required=True)
                ev.line_details[l_idx].detected_value = lv
            if ev.is_match:
                ev.summary = f"ĐẠT YÊU CẦU! {label} + khớp {ev.matched_count} OPT (cần ≥ {ev.target_count})."
            return ev

        # Đang bật lọc Môn Phái nhưng không khớp phái/kỹ năng nào -> KHÔNG đạt
        ev.is_match = False
        ev.missing_required.append(f"Kỹ năng phái >= +{c.sect_min_level}")
        ev.summary = (f"Chưa đạt: khớp {ev.matched_count} OPT (cần ≥ {ev.target_count}) - "
                      f"Chưa đúng kỹ năng phái đã tích >= +{c.sect_min_level}")
        return ev

    def _refresh_labels(self) -> None:
        c = self.config
        hwnd = self._resolve_game_hwnd()
        client = get_physical_client_rect(hwnd) if hwnd else None

        def display(target):
            return to_screen_pixels(target, client) if target is not None and client else None

        self._set_reg_lbl(self.lbl_bag_grid, display(c.bag_grid_region), required=True)
        if c.bag_grid_region is not None and not client:
            self.lbl_bag_grid.configure(text="Đã lưu · mở game để xem pixel", foreground="#475569")
        elif client and c.bag_grid_region is not None:
            try:
                self._validate_coordinate(REGION_LABELS["bag_grid_region"], display(c.bag_grid_region), client, get_monitor_rects())
            except ValueError:
                self.lbl_bag_grid.configure(text="Ngoài màn hình/client · chọn lại lưới", foreground="#b91c1c")
        bag_tpl = TEMPLATES_DIR / "bag_title.png"
        shop_tpl = TEMPLATES_DIR / "shop_title.png"
        bag_title = display(c.bag_title_target)
        shop_title = display(c.shop_title_target)
        self.lbl_bag_title.configure(
            text=f"OK {bag_title} px" if bag_title and bag_tpl.exists() else "(Chưa lưu)" if not c.bag_title_target else "(Đã lưu)",
            foreground="#15803d" if (c.bag_title_target and bag_tpl.exists()) else "#475569",
        )
        self.lbl_shop_title.configure(
            text=f"OK {shop_title} px" if shop_title and shop_tpl.exists() else "(Chưa lưu)" if not c.shop_title_target else "(Đã lưu)",
            foreground="#15803d" if (c.shop_title_target and shop_tpl.exists()) else "#475569",
        )
        for label, saved, required in (
            (self.lbl_sort_btn, c.sort_btn_point, False),
            (self.lbl_destroy_btn, c.destroy_btn_point, True),
            (self.lbl_destroy_confirm, c.destroy_confirm_point, False),
            (self.lbl_buy_qty_pt, c.buy_qty_point, False),
            (self.lbl_buy_cf_pt, c.buy_confirm_point, False),
        ):
            self._set_pt_lbl(label, display(saved), required)
            if saved is not None and client is None:
                label.configure(text="(Đã lưu)", foreground="#475569")
        self._set_reg_lbl(self.lbl_keep_grid, display(c.keep_grid_region), required=False)
        if c.keep_grid_region is not None and client is None:
            self.lbl_keep_grid.configure(text="(Đã lưu)", foreground="#475569")
        if layout_on(c):
            for label in (self.lbl_bag_grid, self.lbl_sort_btn, self.lbl_destroy_btn, self.lbl_keep_grid,
                          self.lbl_buy_qty_pt, self.lbl_buy_cf_pt):
                label.configure(text="Tự lấy từ game", foreground="#15803d")
        self._refresh_shop_items_list()

    def _refresh_shop_items_list(self) -> None:
        self.lst_shop_items.delete(0, tk.END)
        c = self.config
        if c.shop_items and c.current_shop_index >= len(c.shop_items):
            c.current_shop_index = 0
        hwnd = self._resolve_game_hwnd()
        client = get_physical_client_rect(hwnd) if hwnd else None
        for idx, item in enumerate(c.shop_items):
            prefix = "▶ " if idx == c.current_shop_index else "  "
            position = f"  {to_screen_pixels(item.point, client)} px" if client else ""
            position += f"  [nút Mua {item.slot}]" if item.slot else ""
            self.lst_shop_items.insert(tk.END, f"{prefix}{idx + 1}. {item.name}{position}")

    def _add_shop_item(self) -> None:
        def cb(pt: Tuple[float, float]) -> None:
            num = len(self.config.shop_items) + 1
            self.config.shop_items.append(ShopItemTarget(name=f"Món #{num}", point=pt))
            if len(self.config.shop_items) == 1:
                self.config.current_shop_index = 0
                self.config.buy_btn_point = pt
            self._log(f"Đã thêm Món #{num} vào hàng đợi Thương Thành tại {self._pt(pt)} px.")

        self._pick_point(cb)

    def _delete_shop_item(self) -> None:
        sel = self.lst_shop_items.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.config.shop_items):
            del self.config.shop_items[idx]
            if self.config.current_shop_index >= len(self.config.shop_items):
                self.config.current_shop_index = max(0, len(self.config.shop_items) - 1)
            self._refresh_shop_items_list()
            self.sync_ui_to_config()

    def _set_current_shop_item(self) -> None:
        sel = self.lst_shop_items.curselection()
        if not sel:
            return
        self.config.current_shop_index = int(sel[0])
        self._refresh_shop_items_list()
        self.sync_ui_to_config()

    def _get_current_buy_point(self) -> Optional[Tuple[float, float]]:
        c = self.config
        if c.shop_items and 0 <= c.current_shop_index < len(c.shop_items):
            return c.shop_items[c.current_shop_index].point
        return c.buy_btn_point

    def _current_shop_target(self) -> layout.Target:
        """Nút Mua của món hiện tại trong Shop J; món chưa gán nút thì dừng."""
        c = self.config
        item = c.shop_items[c.current_shop_index] if 0 <= c.current_shop_index < len(c.shop_items) else None
        return layout.shop_buy(item.slot if item and item.slot else 0)

    @staticmethod
    def _set_pt_lbl(lbl: ttk.Label, pt: Optional[Tuple[int, int]], required: bool) -> None:
        if pt:
            lbl.configure(text=f"X={pt[0]}, Y={pt[1]} px", foreground="#15803d")
        else:
            lbl.configure(text="Chưa chọn" if required else "(Tùy chọn)", foreground="#b91c1c" if required else "#475569")

    @staticmethod
    def _set_reg_lbl(lbl: ttk.Label, reg: Optional[Tuple[int, int, int, int]], required: bool) -> None:
        if reg:
            lbl.configure(text=f"X={reg[0]}, Y={reg[1]}, {reg[2]}×{reg[3]} px", foreground="#15803d")
        else:
            lbl.configure(text="Chưa chọn" if required else "(Chưa chọn)", foreground="#b91c1c" if required else "#475569")

    def _show_run_mode(self) -> None:
        text = run_mode_text(self.var_scan_only.get(), self.var_auto_buy.get(),
                             MOVE_LABEL_TO_KEY.get(self.var_move_mode.get(), "drag"))
        self.lbl_mode.configure(text=text, bg="#1d4ed8" if "QUÉT THỬ" in text else "#b91c1c")

    # ---------------- Pickers ----------------

    def _pick_region(self, callback) -> None:
        self.root.iconify()
        self.root.after(200, lambda: self._run_picker("region", callback))

    def _pick_point(self, callback) -> None:
        self.root.iconify()
        self.root.after(200, lambda: self._run_picker("point", callback))

    def _game_geometry(self) -> tuple[int, tuple[int, int, int, int]]:
        pinned = self._run_geometry
        hwnd = pinned[0] if pinned else self._resolve_game_hwnd()
        if self._wait_hidden and pinned and win32gui.IsWindow(hwnd) and (why := hidden_reason(hwnd)):
            self._wait_game_back(why)
        if self._cursorless is not None or self.config.no_mouse_mode:
            self._check_game_window(hwnd)
        client = get_physical_client_rect(hwnd) if hwnd else None
        if not client:
            raise ValueError("Không đọc được vùng client game. Hãy mở cửa sổ game và thử lại.")
        if pinned and client != pinned[1]:
            raise ValueError("Vị trí hoặc kích thước game đã đổi. Hãy kiểm tra lưới Túi B trước khi bắt đầu lại.")
        return hwnd, client

    def _check_coordinates(self, client, fields, *, shop_items=False) -> None:
        monitors = get_monitor_rects()
        located = layout_on(self.config)
        fields = [f for f in fields if not (located and f in LOCATED_FIELDS)]
        shop_items = shop_items and not located  # Nút Mua theo số nút trong Shop J.
        self._check_picked(client, fields, self.config.shop_items if shop_items else ())
        drawn = self.config.tooltip_fixed_client
        if "tooltip_fixed_region" in fields and drawn is not None and tuple(drawn) != tuple(client[2:]):
            raise ValueError(size_changed("Vùng Tooltip cố định", drawn, client[2:]))
        for field_name in fields:
            target = getattr(self.config, field_name)
            if target is not None:
                label = POINT_LABELS.get(field_name) or REGION_LABELS[field_name]
                self._validate_coordinate(label, to_screen_pixels(target, client), client, monitors)
        if shop_items:
            for item in self.config.shop_items:
                self._validate_coordinate(f"Món '{item.name}'", to_screen_pixels(item.point, client), client, monitors)

    def _check_picked(self, client, fields, items=()) -> None:
        """Chỗ chọn tay ở cỡ khung game khác thì phải chọn lại. Dời cửa sổ hoặc đổi DPI màn hình thì vẫn dùng được."""
        saved = [(POINT_LABELS.get(f) or REGION_LABELS[f], size) for f in fields
                 if getattr(self.config, f) is not None and (size := self.config.picked_sizes.get(f))]
        saved += [(f"Món '{item.name}'", item.picked) for item in items if item.picked]
        if saved:
            now = logical_size(self._resolve_game_hwnd(), client[2:])
            for label, size in saved:
                if max(abs(a - b) for a, b in zip(size, now)) > 1:
                    raise ValueError(size_changed(label, size, now))

    def _remember_size(self, before, client) -> None:
        """Ghi cỡ khung game cho những chỗ vừa chọn (khác với `before`)."""
        c = self.config
        size = logical_size(self._resolve_game_hwnd(), client[2:])
        for name in (*POINT_LABELS, *REGION_LABELS):
            if getattr(c, name) is not None and getattr(c, name) != before[name]:
                c.picked_sizes[name] = size
        for item in c.shop_items:
            if item.point not in before["items"]:
                item.picked = size

    def _coordinate_warning(self, message: str) -> None:
        self._log(f"⚠ {message}")
        messagebox.showwarning("Kiểm tra tọa độ Túi B", message, parent=self.root)

    def _arrange_coordinate_fields(self) -> list[str]:
        fields = ["bag_title_target", "shop_title_target"]
        if self.config.shop_title_target:
            fields.append("shop_tab_point")
        return fields

    def _buy_coordinate_fields(self) -> list[str]:
        fields = ["buy_qty_point", "buy_confirm_point"]
        if not self.config.shop_items:
            fields.append("buy_btn_point")
        return fields

    def _check_start_coordinates(self, client) -> None:
        c = self.config
        fields = ["bag_grid_region", "destroy_btn_point", "destroy_confirm_point"]
        if c.page_mode == "sort":
            fields.append("sort_btn_point")
        if c.keep_move_mode != "leave":
            fields.append("keep_grid_region")
        if c.tooltip_mode == "fixed":
            fields.append("tooltip_fixed_region")
        if c.auto_arrange_windows:
            fields.extend(self._arrange_coordinate_fields())
        if c.auto_buy_enabled:
            fields.extend(self._buy_coordinate_fields())
        self._check_coordinates(client, fields, shop_items=c.auto_buy_enabled)

    def _log_start_geometry(self, hwnd, client) -> None:
        monitors = " ".join(f"{w}x{h}@({x},{y})" for x, y, w, h in get_monitor_rects())
        scale = get_monitor_scale(hwnd)
        dpi = f"{round(96 * scale / 100)} ({scale}%)" if scale else "?"
        grid = ("lấy từ game" if layout_on(self.config) or self.config.bag_grid_region is None
                else to_screen_pixels(self.config.bag_grid_region, client))
        self._log(f"[Tọa độ px] Màn hình={monitors} | DPI màn hình game={dpi} | "
                  f"HWND={hwnd} cửa sổ={get_window_rect(hwnd)} client={client} | lưới Túi B={grid}")
        self._dpi_note = (hwnd, tooltip_scale(hwnd), client)
        self._tooltip_note = None
        self._log(f"[Túi B] {describe_game_dpi(hwnd, client)}")

    def _pt(self, pt: Tuple[float, float]) -> Tuple[int, int]:
        return to_screen_pixels(pt, self._game_geometry()[1])

    def _reg(self, reg: Tuple[float, float, float, float]) -> Tuple[int, int, int, int]:
        return to_screen_pixels(reg, self._game_geometry()[1])

    @staticmethod
    def _validate_coordinate(label, target, client, monitors) -> None:
        region = pixel_region(target)
        if not contains_region(client, region) or not visible_on_monitors(region, monitors):
            raise ValueError(
                f"{label} {target} px nằm ngoài vùng hiển thị của game. "
                "Hãy chọn lại vùng/nút trên máy này."
            )

    def _run_picker(self, mode: str, callback, *, raw_pixels: bool = False) -> None:
        try:
            before = self._game_geometry()
            res = ScreenOverlaySelector(self.root, mode=mode).run()
            if res is None:
                return
            after = self._game_geometry()
            if before != after:
                raise ValueError("Vùng client game đã đổi lúc chọn. Hãy mở lại vùng chọn khi game đã ổn định.")
            _, client = after
            self._validate_coordinate("Vùng chọn", res, client, get_monitor_rects())
            c = self.config
            saved = {name: getattr(c, name) for name in (*POINT_LABELS, *REGION_LABELS)}
            saved["items"] = [item.point for item in c.shop_items]
            if raw_pixels:
                callback(res, client)
            else:
                callback(to_client_coordinates(res, client))
            self._remember_size(saved, client)
            self._refresh_labels()
            self.sync_ui_to_config()
        except ValueError as exc:
            self._coordinate_warning(str(exc))
        finally:
            self.root.deiconify()

    def _pick_bag_grid(self) -> None:
        self._pick_region(lambda r: setattr(self.config, "bag_grid_region", r))

    def _save_bag_title_template(self) -> None:
        def cb(raw_reg, client) -> None:
            TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
            img = self.ocr.capture_region(raw_reg)
            sx, sy = self._title_template_scale(client)
            if abs(sx - 1.0) > 0.02 or abs(sy - 1.0) > 0.02:
                img = img.resize((max(12, int(round(img.width / sx))), max(10, int(round(img.height / sy)))), Image.Resampling.LANCZOS)
            img.save(TEMPLATES_DIR / "bag_title.png")
            cx, cy = raw_reg[0] + raw_reg[2] // 2, raw_reg[1] + raw_reg[3] // 2
            self.config.bag_title_target = to_client_coordinates((cx, cy), client)
            self._log(f"Đã lưu mẫu thanh tiêu đề Túi B tại {(cx, cy)} px.")

        self.root.iconify()
        self.root.after(200, lambda: self._run_picker("region", cb, raw_pixels=True))

    def _save_shop_title_template(self) -> None:
        def cb(raw_reg, client) -> None:
            TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
            img = self.ocr.capture_region(raw_reg)
            sx, sy = self._title_template_scale(client)
            if abs(sx - 1.0) > 0.02 or abs(sy - 1.0) > 0.02:
                img = img.resize((max(12, int(round(img.width / sx))), max(10, int(round(img.height / sy)))), Image.Resampling.LANCZOS)
            img.save(TEMPLATES_DIR / "shop_title.png")
            cx, cy = raw_reg[0] + raw_reg[2] // 2, raw_reg[1] + raw_reg[3] // 2
            self.config.shop_title_target = to_client_coordinates((cx, cy), client)
            self._log(f"Đã lưu mẫu thanh tiêu đề Shop J tại {(cx, cy)} px.")

        self.root.iconify()
        self.root.after(200, lambda: self._run_picker("region", cb, raw_pixels=True))

    def _pick_shop_tab_pt(self) -> None:
        def cb(pt: Tuple[float, float]) -> None:
            self.config.shop_tab_point = pt
            self._log(f"Đã lưu tab SET PHƯỢC HỒN trong Shop J tại {self._pt(pt)} px.")

        self._pick_point(cb)

    @staticmethod
    def _title_template_scale(client) -> tuple[float, float]:
        # The PNGs are still shared with the Tứ Linh tab in the legacy template size.
        _, _, ref_w, ref_h = load_ref_client_rect()
        return client[2] / ref_w, client[3] / ref_h

    def _find_template_on_game(self, tpl_path, threshold: float = 0.76) -> Optional[Tuple[int, int, float]]:
        """Tìm ảnh mẫu (thanh tiêu đề Túi B hoặc Shop J) trong cửa sổ game bằng OpenCV matchTemplate."""
        if not tpl_path.exists():
            return None
        try:
            tpl_bgr = cv2.imread(str(tpl_path))
            if tpl_bgr is None:
                return None
            _, cap_reg = self._game_geometry()
            sx, sy = self._title_template_scale(cap_reg)
            if abs(sx - 1.0) > 0.02 or abs(sy - 1.0) > 0.02:
                nw = max(12, int(round(tpl_bgr.shape[1] * sx)))
                nh = max(10, int(round(tpl_bgr.shape[0] * sy)))
                tpl_bgr = cv2.resize(tpl_bgr, (nw, nh), interpolation=cv2.INTER_AREA if sx < 1.0 else cv2.INTER_CUBIC)
            if self._cursorless is not None:
                screen_img = self._grab_region(cap_reg)
            else:
                screen_img = self.ocr.capture_region(cap_reg)
            scr_bgr = cv2.cvtColor(np.array(screen_img.convert("RGB")), cv2.COLOR_RGB2BGR)
            th, tw = tpl_bgr.shape[:2]
            if scr_bgr.shape[0] < th or scr_bgr.shape[1] < tw:
                return None
            res = cv2.matchTemplate(scr_bgr, tpl_bgr, cv2.TM_CCOEFF_NORMED)
            _min_v, max_v, _min_loc, max_loc = cv2.minMaxLoc(res)
            if max_v >= threshold:
                cx = cap_reg[0] + int(max_loc[0]) + tw // 2
                cy = cap_reg[1] + int(max_loc[1]) + th // 2
                return (cx, cy, float(max_v))
        except GameWindowError:
            raise
        except Exception:
            pass
        return None

    def _ensure_single_panel(
        self,
        label: str,
        tpl_name: str,
        target_pt: Optional[Tuple[int, int]],
        hotkey_char: str,
    ) -> None:
        if target_pt is None:
            return
        tpl_path = TEMPLATES_DIR / tpl_name
        if not tpl_path.exists():
            return

        found = self._find_template_on_game(tpl_path)
        if found is None:
            self.root.after(0, lambda lb=label, hk=hotkey_char: self._log(f"Không thấy {lb} đang mở → Tự bấm phím '{hk}'..."))
            self._do_press_vk(ord(hotkey_char.upper()))
            time.sleep(0.75)
            found = self._find_template_on_game(tpl_path)

        if found is None:
            if self._cursorless is not None:
                raise ValueError(
                    f"{LOG_PREFIX} Không thấy {label} sau khi bấm phím ngầm '{hotkey_char}': game có thể không nhận "
                    f"phím gửi bằng PostMessage. Dừng để không bấm sai chỗ; hãy tự mở {label} rồi chạy lại."
                )
            self.root.after(0, lambda lb=label: self._log(f"⚠ Không nhận diện được thanh tiêu đề {lb} trên màn hình."))
            return

        cur_x, cur_y, score = found
        tx, ty = self._pt(target_pt)
        if abs(cur_x - tx) > 12 or abs(cur_y - ty) > 12:
            self.root.after(
                0,
                lambda lb=label, cx=cur_x, cy=cur_y, x=tx, y=ty: self._log(
                    f"↔ Kéo {lb} từ ({cx},{cy}) về đúng vị trí chuẩn ({x},{y})..."
                ),
            )
            self._do_drag(cur_x, cur_y, tx, ty)
            time.sleep(0.35)
            if self._cursorless is not None:
                moved = self._find_template_on_game(tpl_path)
                if moved is None or abs(moved[0] - tx) > 12 or abs(moved[1] - ty) > 12:
                    where = f"({moved[0]},{moved[1]})" if moved else "không thấy"
                    raise ValueError(
                        f"{LOG_PREFIX} Kéo ngầm {label} chưa ăn (đang ở {where}, cần ({tx},{ty})). Dừng để không bấm "
                        f"sai chỗ; hãy tự kéo {label} về vị trí chuẩn hoặc tắt 'Tự bấm B/J & kéo'."
                    )
                self.root.after(0, lambda lb=label: self._log(f"{LOG_PREFIX} Kéo ngầm {lb} đã về đúng vị trí chuẩn."))
        else:
            self.root.after(0, lambda lb=label, sc=score: self._log(f"✔ {lb} đã nằm đúng vị trí chuẩn ({sc:.2f})."))

    def _snap_game_for_arrange(self) -> bool:
        """Căn giữa cửa sổ game nếu không toàn màn hình/phóng to. Trả True nếu bị dừng."""
        hwnd, client = self._game_geometry()
        # Fullscreen and maximized windows already occupy their monitor.
        fullscreen = any(contains_region(client, monitor) for monitor in get_monitor_rects())
        maximized = not fullscreen and win32gui.GetWindowPlacement(hwnd)[1] == win32con.SW_SHOWMAXIMIZED
        if not fullscreen and not maximized:
            ok_win, msg_win = snap_game_window(hwnd)
            if ok_win:
                self.root.after(0, lambda m=msg_win: self._log(f"🧲 {m}"))
                if self._stop_event.wait(0.20):
                    return True
        return False

    def _ensure_bag_and_shop_positioned(self, *, starting_auto: bool = False, snap: bool = True) -> None:
        c = self.config
        hwnd, client = self._game_geometry()
        if not c.auto_arrange_windows:
            if starting_auto:
                self._check_start_coordinates(client)
                self._run_geometry = (hwnd, client)
            return
        if snap and self._snap_game_for_arrange():
            return
        hwnd, client = self._game_geometry()
        if starting_auto:
            self._check_start_coordinates(client)
            self._run_geometry = (hwnd, client)
        else:
            self._check_coordinates(client, self._arrange_coordinate_fields())
        self._ensure_single_panel("Túi B", "bag_title.png", c.bag_title_target, "B")
        if self._stop_event.is_set():
            return
        self._ensure_single_panel("Thương Thành J", "shop_title.png", c.shop_title_target, "J")
        if self._stop_event.is_set():
            return
        if c.shop_tab_point and c.shop_title_target:
            stx, sty = self._pt(c.shop_tab_point)
            self._do_click(stx, sty)
            time.sleep(0.25)

    def _test_arrange_windows(self) -> None:
        self.sync_ui_to_config()
        if not (self.config.bag_title_target or self.config.shop_title_target):
            messagebox.showwarning("Chưa lưu mẫu", "Hãy bấm 'Lưu tiêu đề Túi B' và 'Lưu tiêu đề Shop J' tại vị trí chuẩn trước.")
            return
        if self.config.no_mouse_mode:
            def arrange() -> None:
                self._ensure_bag_and_shop_positioned(snap=False)
                self._log_from_thread("Đã test xong căn chỉnh Túi B & Shop J (không chiếm chuột).")

            # Căn cửa sổ trước khi mở WGC: WGC dừng nếu cửa sổ đổi vị trí sau đó.
            self._start_no_mouse_test("[Test căn B & J]", arrange, snap_first=self.config.auto_arrange_windows)
            return
        self.root.iconify()

        def worker() -> None:
            self._stop_event.clear()
            time.sleep(0.25)
            bring_window_to_front(self._resolve_game_hwnd())
            time.sleep(0.30)
            self._ensure_bag_and_shop_positioned()
            self.root.after(0, lambda: (self.root.deiconify(), self._log("Đã test xong căn chỉnh Túi B & Shop J.")))

        self._start_test_worker(worker, restore_window=True)

    def _pick_sort_btn(self) -> None:
        self._pick_point(lambda p: setattr(self.config, "sort_btn_point", p))

    def _test_scroll(self) -> None:
        self.sync_ui_to_config()
        if not placed(self.config, "bag_grid_region"):
            messagebox.showwarning("Chưa chọn lưới", "Hãy chọn Lưới Túi B trước.")
            return
        n = self.config.scroll_notches
        if self.config.no_mouse_mode or layout_on(self.config):
            label = f"[Test lăn {n} nấc]"

            def wheel() -> None:
                _, client = self._game_geometry()
                self._check_coordinates(client, ["bag_grid_region"])
                rx, ry, rw, rh = layout_grid(self, "bag")[0]
                self._do_scroll(rx + rw // 2, ry + rh // 2, -n)

            body = self._with_layout(label, wheel)
            if self.config.no_mouse_mode:
                self._start_no_mouse_test(label, body)
            else:
                self._start_test_worker(body, restore_window=False)
            return

        def scroll() -> None:
            try:
                _, client = self._game_geometry()
                self._check_coordinates(client, ["bag_grid_region"])
                rx, ry, rw, rh = to_screen_pixels(self.config.bag_grid_region, client)
                self._guard_scan_only("lăn chuột")
                scroll_at(rx + rw // 2, ry + rh // 2, -n)
            except (ValueError, ScanOnlyBlocked) as exc:
                self._coordinate_warning(str(exc))

        self._log(f"Test lăn chuột xuống {n} nấc tại lưới Túi B sau 1 giây...")
        self.root.after(1000, scroll)

    def _pick_fixed_tooltip(self) -> None:
        # Rê vào ô #1 cho bảng hiện ra, chụp khung game rồi mở cửa sổ vẽ trên ảnh đó.
        self._test_first_slot(pick_region=True)

    def _open_region_picker(self, scene, scale, client, opts) -> None:
        def save(rect) -> None:
            region = to_client(rect, scale, client)
            self.config.tooltip_fixed_region = to_client_coordinates(region, client)
            self.config.tooltip_fixed_client = tuple(client[2:])
            self.var_tooltip_mode.set(TOOLTIP_KEY_TO_LABEL["fixed"])
            self._refresh_labels()
            self.sync_ui_to_config()
            self._log(f"Đã lưu vùng tooltip cố định {region[2]}x{region[3]} trong khung game {client[2]}x{client[3]}. "
                      "Bảng của Túi B dời theo từng ô, nên chỉ dùng chế độ này khi bảng luôn hiện một chỗ.")

        found = find_tooltips(scene)
        RegionPicker(self.root, "Vẽ vùng tooltip cố định - Túi B", scene, opts, save, guess=found[0] if found else None)

    def _pick_destroy_btn(self) -> None:
        self._pick_point(lambda p: setattr(self.config, "destroy_btn_point", p))

    def _pick_destroy_confirm(self) -> None:
        self._pick_point(lambda p: setattr(self.config, "destroy_confirm_point", p))

    def _clear_destroy_confirm(self) -> None:
        self.config.destroy_confirm_point = None
        self._refresh_labels()
        self.sync_ui_to_config()

    def _pick_keep_grid(self) -> None:
        self._pick_region(lambda r: setattr(self.config, "keep_grid_region", r))

    def _pick_buy_qty(self) -> None:
        self._pick_point(lambda p: setattr(self.config, "buy_qty_point", p))

    def _clear_buy_qty(self) -> None:
        self.config.buy_qty_point = None
        self._refresh_labels()
        self.sync_ui_to_config()

    def _pick_buy_btn(self) -> None:
        self._pick_point(lambda p: setattr(self.config, "buy_btn_point", p))

    def _pick_buy_confirm(self) -> None:
        self._pick_point(lambda p: setattr(self.config, "buy_confirm_point", p))

    def _clear_buy_confirm(self) -> None:
        self.config.buy_confirm_point = None
        self._refresh_labels()
        self.sync_ui_to_config()

    # ---------------- Rules ----------------

    def _refresh_rules_tree(self) -> None:
        for item in self.tree_rules.get_children():
            self.tree_rules.delete(item)
        for idx, r in enumerate(self.config.rules):
            min_str = "" if r.min_value is None else f"{r.min_value:g}"
            self.tree_rules.insert(
                "",
                tk.END,
                iid=str(idx),
                values=("✔" if r.enabled else "✘", r.name, min_str or "(bất kỳ)", "Bắt buộc" if r.required else "Không"),
            )

    def _add_rule(self) -> None:
        name = self.var_new_name.get().strip()
        if not name:
            return
        min_raw = self.var_new_min.get().strip()
        min_val: Optional[float] = None
        if min_raw:
            try:
                min_val = float(min_raw.replace(",", "."))
            except ValueError:
                messagebox.showerror("Sai định dạng", "Giá trị tối thiểu phải là số.")
                return
        self.config.rules.append(StatRule(name=name, min_value=min_val, required=bool(self.var_new_req.get()), enabled=True))
        self.var_new_min.set("")
        self.var_new_req.set(False)
        self._refresh_rules_tree()
        self.sync_ui_to_config()

    def _sel_idx(self) -> Optional[int]:
        sel = self.tree_rules.selection()
        return int(sel[0]) if sel else None

    def _toggle_rule_enabled(self) -> None:
        idx = self._sel_idx()
        if idx is None:
            return
        self.config.rules[idx].enabled = not self.config.rules[idx].enabled
        self._refresh_rules_tree()
        self.tree_rules.selection_set(str(idx))
        self.sync_ui_to_config()

    def _toggle_rule_required(self) -> None:
        idx = self._sel_idx()
        if idx is None:
            return
        self.config.rules[idx].required = not self.config.rules[idx].required
        self._refresh_rules_tree()
        self.tree_rules.selection_set(str(idx))
        self.sync_ui_to_config()

    def _delete_selected_rule(self) -> None:
        idx = self._sel_idx()
        if idx is None:
            return
        del self.config.rules[idx]
        self._refresh_rules_tree()
        self.sync_ui_to_config()

    def _load_hoa_son_bag_preset(self) -> None:
        self.config.rules = default_hoa_son_bag_rules()
        self._refresh_rules_tree()
        self.sync_ui_to_config()
        self._log("Đã nạp bộ 5 dòng lọc đồ Hoa Sơn (LĐ, NgC, GK Thổ, Thể Phách, Hữu Phượng +3).")

    # ---------------- Tooltip Region & Actions ----------------

    def _dpi_scale(self) -> float:
        """Hệ số đưa ảnh về cỡ đã đo ngưỡng: theo cỡ giao diện hỏi từ game, chưa hỏi được thì theo DPI.

        Ghi log khi hệ số đổi hoặc game sang màn khác.
        """
        hwnd, client = self._game_geometry()
        unit = self._ui_unit(client)
        scale = interface_scale(unit) if unit else tooltip_scale(hwnd)
        note = (hwnd, scale, client)
        if note != self._dpi_note:
            self._dpi_note = note
            self._log_from_thread(f"[Túi B] {describe_game_dpi(hwnd, client)}"
                                  + (f" | giao diện game {unit:.3f} px/đơn vị, dùng ×{scale:.2f}" if unit else ""))
        return scale

    def _ui_unit(self, client) -> Optional[float]:
        """Số px cho một đơn vị giao diện game, hỏi một lần cho mỗi phiên và cỡ cửa sổ."""
        reader = self._boards
        if reader is None:
            return None
        if self._unit is None or self._unit[0] != (reader, client):
            try:
                unit = reader.snapshot().unit()
            except Exception:
                return None
            if not isinstance(unit, float):
                return None
            self._unit = (reader, client), unit
        return self._unit[1]

    def _px(self, length: float) -> int:
        """Khoảng cách đo trên màn chính (Rộng/Cao tooltip, lề) đổi sang pixel thật của màn đang chứa game."""
        return scale_length(length, self._dpi_scale())

    def _grab_tooltip(self, reg: Tuple[int, int, int, int]) -> Image.Image:
        scale = self._dpi_scale()
        image = scale_image(self._grab_region(reg), scale)
        note = (scale, tuple(reg[2:]))
        if note != self._tooltip_note:
            self._tooltip_note = note
            self._log_from_thread(f"[Túi B] Vùng tooltip {tuple(reg)} px, {describe_tooltip_image(reg[2:], scale)}.")
        return image

    def _compute_tooltip_region(self, slot_x: int, slot_y: int) -> Tuple[int, int, int, int]:
        c = self.config
        if c.tooltip_mode == "fixed" and c.tooltip_fixed_region:
            return self._reg(c.tooltip_fixed_region)

        _, (b_left, b_top, client_width, client_height) = self._game_geometry()
        b_right, b_bottom = b_left + client_width, b_top + client_height
        w = min(self._px(c.tooltip_width), client_width)
        h = min(self._px(c.tooltip_height), client_height)
        if c.tooltip_mode == "right":
            rx = slot_x + self._px(14)
        else:
            rx = slot_x - w - self._px(14)
        # Tooltip TNGH bám theo từng ô (slot_x, slot_y), kéo xuống dưới và tự đẩy lên nếu sát đáy cửa sổ game
        ry = slot_y - self._px(10)

        rx = max(b_left, min(b_right - w, rx))
        ry = max(b_top, min(b_bottom - h, ry))
        return (int(rx), int(ry), int(w), int(h))

    # ---------------- Background / Foreground Unified Input ----------------

    def _resolve_game_hwnd(self) -> Optional[int]:
        target = getattr(self, "game_target", None)
        return target.resolve_hwnd() if target is not None else find_tngh_game_hwnd()

    def _use_bg(self) -> Optional[int]:
        if not self.config.background_mode:
            return None
        return self._game_geometry()[0]

    # ---------------- Không chiếm chuột (rê ảo + click ngầm + WGC) ----------------

    @staticmethod
    def _check_game_window(hwnd) -> None:
        if not hwnd or not win32gui.IsWindow(hwnd):
            raise GameWindowError(f"Mất cửa sổ game (HWND={hwnd}). Đã dừng; hãy mở lại game rồi chạy lại.")
        if win32gui.IsIconic(hwnd):
            raise GameWindowError(
                f"Game HWND={hwnd} đang bị thu nhỏ (minimize). Chế độ Không chiếm chuột không tự mở lại cửa sổ: "
                "hãy mở lại game (không cần để ở tiền cảnh) rồi chạy lại."
            )

    def _wait_game_back(self, why) -> float:
        """Cửa sổ game đang thu nhỏ hoặc bị ẩn: tạm dừng tới khi nó hiện lại đúng chỗ cũ và chuột thật ở ngoài. Trả số giây đã chờ.

        Người gọi phải kiểm lại mọi thứ sau khi về. Bị dừng thì ném Stopped; quá HIDDEN_MAX_S, đóng hoặc đổi chỗ thì ném lỗi."""
        hwnd, client = self._run_geometry
        why = str(why).rstrip(".")
        start, steady = time.monotonic(), 0
        self._hidden_count += 1
        self._log_from_thread(f"⏸ {LOG_PREFIX} {why}. Tool tạm dừng, chờ tối đa {HIDDEN_MAX_S:.0f} s cho cửa sổ game hiện lại (không "
                              "cần đưa lên trước).")
        while steady < 3:
            if self._stop_event.wait(0.2):
                raise Stopped
            if not win32gui.IsWindow(hwnd):
                raise GameWindowError(f"Mất cửa sổ game (HWND={hwnd}): cửa sổ đã đóng. Đã dừng; hãy mở lại game rồi chạy lại.")
            now = hidden_reason(hwnd)
            moved = not now and get_physical_client_rect(hwnd) != client
            steady = 0 if now or moved else steady + 1
            waited = time.monotonic() - start
            if waited >= HIDDEN_MAX_S:
                self._wait_hidden = False  # Chỉ chờ hết giờ một lần: phần dọn dẹp khi dừng không chờ thêm.
                if self._layout is not None:
                    self._layout.on_hidden = self._layout.on_stalled = None
                what = now or ("cửa sổ game đã đổi vị trí hoặc kích thước" if moved else why)
                raise GameWindowError(f"Đã chờ {waited:.0f} s mà vẫn chưa dùng được cửa sổ game: {what}. Đã dừng.")
        waited = time.monotonic() - start
        self._log_from_thread(f"▶ {LOG_PREFIX} Cửa sổ game đã hiện lại sau {waited:.1f} s, kiểm lại rồi làm tiếp.")
        if self._wait_real_cursor_off_game():
            raise Stopped
        return time.monotonic() - start

    def _wait_game_drawing(self, why) -> float:
        """Cửa sổ game vẫn hiện mà game không vẽ khung hình nào: không gửi gì, chờ tới khi game vẽ đều lại. Trả số giây đã chờ.

        Người gọi phải kiểm lại mọi thứ sau khi về. Cửa sổ bị thu nhỏ hay ẩn trong lúc chờ thì về luôn: lần chụp sau sẽ báo ẩn. Bị dừng
        thì ném Stopped; cửa sổ đóng hoặc quá STALL_MAX_S thì ném lỗi."""
        hwnd, reader = self._run_geometry[0], self._layout
        start, steady = time.monotonic(), 0
        known = reader.TIMEOUT_MS / 1000  # Đã khựng chừng này trước khi được gọi.
        self._hidden_count += 1
        self._log_from_thread(f"⏸ {LOG_PREFIX} Game đang khựng dù cửa sổ vẫn hiện: {str(why).removesuffix(' Đã dừng.')} Tool không bấm gì, "
                              f"chờ tối đa {STALL_MAX_S:.0f} s cho game vẽ lại.")
        while steady < 3:  # Ba khung hình: game đã lấy xong các thao tác nằm chờ trong lúc khựng.
            if self._stop_event.wait(0.05):
                raise Stopped
            if not win32gui.IsWindow(hwnd):
                raise GameWindowError(f"Mất cửa sổ game (HWND={hwnd}): cửa sổ đã đóng. Đã dừng; hãy mở lại game rồi chạy lại.")
            if hidden_reason(hwnd):
                return time.monotonic() - start
            steady = steady + 1 if reader.drawing() else 0
            waited = time.monotonic() - start + known
            if waited >= STALL_MAX_S and not steady:
                self._wait_hidden = False
                reader.on_hidden = reader.on_stalled = None
                raise GameWindowError(f"Đã chờ {waited:.0f} s mà game vẫn không vẽ khung hình nào dù cửa sổ không thu nhỏ: game "
                                      "treo hoặc đang tải. Đã dừng.")
        self._log_from_thread(f"▶ {LOG_PREFIX} Game vẽ lại sau khi khựng khoảng {time.monotonic() - start + known:.1f} s. Đọc lại "
                              "trạng thái trong game rồi mới làm tiếp.")
        if self._wait_real_cursor_off_game():
            raise Stopped
        return time.monotonic() - start

    def _redrawn(self) -> bool:
        """Hỏi game một khung hình, chờ nếu game đang khựng. True nếu vừa phải chờ: thử lại được việc vừa hỏng."""
        if not self._wait_hidden or self._layout is None:
            return False
        seen = self._hidden_count
        try:
            self._layout.snapshot()
        except layout.StopProbe:
            return False
        return self._hidden_count != seen

    def _input_diagnosis(self, before: Optional[dict] = None) -> str:
        """Dữ liệu để biết vì sao một thao tác không ăn. Không ghi tên cửa sổ khác, không ghi phím chữ người dùng đang gõ."""
        parts = []
        try:
            names = {0x10: "Shift", 0x11: "Ctrl", 0x12: "Alt", 0x5B: "Windows", 0x5C: "Windows", 1: "chuột trái", 2: "chuột phải",
                     4: "chuột giữa"}
            held = [vk for vk in range(1, 0xFF) if win32api.GetAsyncKeyState(vk) < 0 and vk not in range(0xA0, 0xA6)]
            other = sum(vk not in names for vk in held)
            keys = [*dict.fromkeys(names[vk] for vk in held if vk in names), *([f"{other} phím khác"] if other else [])]
            parts.append("phím và nút thật đang giữ: " + (", ".join(keys) or "không có"))
            hwnd = self._cursorless.hwnd
            parts.append("game " + ("đang" if win32gui.GetForegroundWindow() == hwnd else "không") + " ở tiền cảnh")
            thread = win32process.GetWindowThreadProcessId(hwnd)[0]
            parts.append(f"ngôn ngữ bàn phím của game 0x{win32api.GetKeyboardLayout(thread) & 0xFFFF:04X}")
        except Exception as exc:
            parts.append(f"không hỏi được Windows ({exc})")
        try:
            stats = self._cursorless.hook.stats()
            got = describe_messages(message_delta(before, stats.get("msgs")) if before is not None else stats.get("msgs"))
            parts.append(("game nhận từ lúc bấm: " if before is not None else "game đã nhận từ đầu lần chạy: ") + (got or "không có"))
            parts.append(f"đã chặn phím thật {stats.get('realKeyHits', 0)} lần")
        except Exception:
            pass
        try:
            start, first = time.perf_counter(), self._layout.snapshot()
            self._stop_event.wait(0.25)
            last, took = self._layout.snapshot(), time.perf_counter() - start
            if first.frames is not None and took > 0:
                parts.append(f"game vẽ {(last.frames - first.frames) / took:.0f} khung hình/s")
            parts.append(f"trong game: {leftover(last) or 'chuột không cầm món, không có hộp hỏi'}")
        except (Stopped, GameWindowError):
            raise
        except Exception as exc:
            parts.append(f"không hỏi được giao diện game ({exc})")
        return "Chẩn đoán: " + "; ".join(parts) + "."

    def _message_counts(self) -> dict:
        try:
            return dict(self._cursorless.hook.stats().get("msgs") or {})
        except Exception:
            return {}

    def _save_grid_image(self, bag_reg, why: str) -> None:
        """Lưu riêng ảnh lưới Túi B để xem được nguyên nhân; chỉ chụp trong cửa sổ game."""
        try:
            image = self._grab_region(tuple(int(v) for v in bag_reg))
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            path = LOGS_DIR / f"tui_b_luoi_{datetime.datetime.now():%Y%m%d_%H%M%S}.png"
            image.save(path)
            self._log_from_thread(f"📷 Đã lưu ảnh lưới Túi B ({why}): {path.name}")
        except Exception as exc:
            self._log_from_thread(f"Không lưu được ảnh lưới Túi B: {exc}")

    def _log_from_thread(self, msg: str) -> None:
        try:
            self.root.after(0, self._log, msg)
        except (RuntimeError, tk.TclError):
            write_log("tui-b", msg)

    def _virtual_hook(self) -> VirtualHoverHook:
        if self._hook is None:
            self._hook = VirtualHoverHook(self._log_from_thread, sessions=SHARED)
        return self._hook

    @contextmanager
    def _cursorless_session(self, label: str, *, verbose: bool = False):
        """Gắn hook + mở WGC trên luồng worker hiện tại; luôn gỡ hook khi thoát."""
        problem = frida_problem() or wgc_problem()
        if problem:
            raise ValueError(f"{label} Chưa dùng được chế độ Không chiếm chuột: {problem}")
        hwnd, client = self._game_geometry()
        self._check_game_window(hwnd)
        with cursorless_session(self._virtual_hook(), hwnd, client, self._log_from_thread, label,
                                    open_wgc_window, verbose=verbose, style=self.config.no_mouse_click_style,
                                    lock=self._session_lock) as (cursorless, wgc):
            if layout_on(self.config):
                cursorless.max_reattach = 0  # Gắn lại mất vài giây: vị trí vừa kiểm đã cũ, phải dừng thay vì bấm.
            self._cursorless, self._wgc = cursorless, wgc
            try:
                yield cursorless
            finally:
                self._cursorless = None
                self._wgc = None

    def _grab_wgc(self, reg: Tuple[int, int, int, int]) -> Image.Image:
        bounds = tuple(int(v) for v in reg)
        for attempt in range(1, WGC_STALL_RETRIES + 2):
            try:
                return self._wgc.grab(bounds, self._stop_event)
            except WgcCaptureError as exc:
                if self._stop_event.is_set():
                    raise
                if self._wait_hidden and (why := hidden_reason(self._cursorless.hwnd)):
                    self._wait_game_back(why)
                    return self._grab_wgc(reg)
                self._check_game_window(self._cursorless.hwnd)
                # Game có thể khựng vài frame; lỗi khác (đổi vị trí, đóng, vùng ngoài client) thì dừng ngay.
                if attempt > WGC_STALL_RETRIES or "hết thời gian" not in str(exc):
                    if "hết thời gian" in str(exc) and self._redrawn():
                        return self._grab_wgc(reg)
                    raise GameWindowError(
                        f"Chụp WGC vùng {bounds} lỗi: {exc} Đã dừng để không đọc nhầm. Nếu game bị che hoặc thu nhỏ "
                        "thì game có thể ngừng vẽ: để game hiện một phần trên màn hình rồi chạy lại."
                    ) from exc
                if attempt == 1:
                    self._log_from_thread(f"{LOG_PREFIX} Game chưa vẽ frame mới (khựng/lag), chờ thêm rồi chụp lại.")
        raise AssertionError("unreachable")

    def _real_cursor_on_game(self) -> bool:
        """Chuột thật đang nằm trên cửa sổ game thì game cũng nhận WM_MOUSEMOVE thật của người dùng."""
        if self._cursorless is None:
            return False
        try:
            x, y = get_physical_cursor_pos()
        except Exception:
            return False
        return get_window_at_point(x, y)[0] == self._cursorless.hwnd

    def _wait_real_cursor_off_game(self) -> bool:
        """Chờ chuột thật rời cửa sổ game trước khi rê/đọc/hủy. Trả True nếu bị dừng."""
        if not self._real_cursor_on_game():
            return False
        self._log_from_thread(f"⏸ {LOG_PREFIX} Chuột thật đang nằm trên cửa sổ game: game nhận cả chuột thật nên "
                              "tool tạm không rê/đọc/hủy. Hãy đưa chuột ra ngoài cửa sổ game.")
        while self._real_cursor_on_game():
            if self._stop_event.wait(0.2):
                return True
        self._log_from_thread(f"▶ {LOG_PREFIX} Chuột thật đã rời cửa sổ game, lọc tiếp.")
        return False

    def _focus_point(self) -> Tuple[int, int]:
        last = self._cursorless.last_point if self._cursorless is not None else None
        if last is not None:
            return last
        _, (cx, cy, cw, ch) = self._game_geometry()
        return cx + cw // 2, cy + ch // 2

    def _grab_region(self, reg: Tuple[int, int, int, int]) -> Image.Image:
        hwnd, _ = self._game_geometry()
        if self._cursorless is not None:
            return self._grab_wgc(reg)
        if self.config.no_mouse_mode:
            # Không bao giờ chụp màn hình thay thế: cửa sổ khác có thể đang đè lên game.
            raise GameWindowError("Chế độ Không chiếm chuột chỉ chụp bằng WGC trong lúc chạy hoặc khi bấm nút thử.")
        if self.config.background_mode:
            img = capture_window_screen_region(hwnd, reg)
            if img is not None and img.size == reg[2:]:
                return img
        return self.ocr.capture_region(reg)

    def _input_window(self, *points: tuple[int, int]) -> int | None:
        if self._cursorless is None and self.config.no_mouse_mode:
            # Không bao giờ rơi về chuột/phím thật khi đang bật Không chiếm chuột.
            raise GameWindowError("Chế độ Không chiếm chuột chỉ thao tác trong phiên hook (lúc chạy F7 hoặc bấm nút thử).")
        hwnd, client = self._game_geometry()
        for point in points:
            region = pixel_region(point)
            if not contains_region(client, region) or not visible_on_monitors(region, get_monitor_rects()):
                raise ValueError(f"Điểm chuột {point} px nằm ngoài màn hình/client game. Hãy kiểm tra lưới và nút đã chọn.")
        return hwnd if self.config.background_mode else None

    def _record_bot_mouse(self, x: int, y: int) -> None:
        self._expected_mouse_pos = (int(x), int(y))
        self._last_bot_move_ts = time.perf_counter()

    def _user_moved_mouse(self) -> bool:
        if self._cursorless is not None or self.config.no_mouse_mode:
            return False  # Không chiếm chuột: chuột thật là của người dùng, không cần nhường.
        if not self.config.yield_to_user_mouse or self._expected_mouse_pos is None:
            return False
        if time.perf_counter() - self._last_bot_move_ts < 0.04:
            return False
        try:
            cx, cy = get_physical_cursor_pos()
            ex, ey = self._expected_mouse_pos
            return abs(cx - ex) > 18 or abs(cy - ey) > 18
        except Exception:
            return False

    def _yield_if_user_active(self) -> bool:
        """
        Nếu người dùng vừa nhích chuột làm việc -> tạm dừng NGAY để nhường chuột.
        Đợi đến khi người dùng ngừng di chuột/bấm chuột đủ yield_idle_sec giây rồi mới tự chạy tiếp.
        Trả về True nếu đã có nhường chuột (để vòng lặp soi lại ô hiện tại sạch sẽ).
        """
        if not self._user_moved_mouse():
            return False

        idle_sec = self.config.yield_idle_sec
        self._destroy_mode_active = False  # Không gửi chuột phải đè lên cửa sổ người dùng đang làm việc
        self.root.after(
            0,
            lambda s=idle_sec: self.lbl_status.configure(
                text=f"⏸ ĐANG NHƯỜNG CHUỘT... (Thả chuột {s:g}s sẽ tự lọc tiếp)",
                foreground="#d97706",
            ),
        )
        try:
            last_x, last_y = get_physical_cursor_pos()
        except Exception:
            last_x, last_y = 0, 0
        expected = self._expected_mouse_pos
        actual = (last_x, last_y)
        self.root.after(0, lambda: self._log(
            f"⏸ Nhường chuột sau khi con trỏ đổi từ {expected} sang {actual} px. "
            f"Tự chạy lại sau {idle_sec:g}s rảnh."
        ))
        last_activity = time.perf_counter()

        while not self._stop_event.is_set():
            if self._stop_event.wait(0.12):
                return True
            try:
                cx, cy = get_physical_cursor_pos()
                btn_down = (win32api.GetAsyncKeyState(0x01) < 0) or (win32api.GetAsyncKeyState(0x02) < 0)
            except Exception:
                cx, cy, btn_down = last_x, last_y, False

            if abs(cx - last_x) > 3 or abs(cy - last_y) > 3 or btn_down:
                last_x, last_y = cx, cy
                last_activity = time.perf_counter()
            elif (time.perf_counter() - last_activity) >= idle_sec:
                break

        if not self._stop_event.is_set():
            self._expected_mouse_pos = None
            # Đưa cửa sổ game lên trên cùng trở lại trước khi tiếp tục lọc (tránh click nhầm vào cửa sổ khác đè lên game)
            if not self._use_bg():
                bring_window_to_front(self._resolve_game_hwnd())
                if self._stop_event.wait(0.25):
                    return True
            self.root.after(
                0,
                lambda: self.lbl_status.configure(
                    text="ĐANG LỌC TÚI B... (Nhấn F8 hoặc ESC để dừng)", foreground="#15803d"
                ),
            )
            self.root.after(0, lambda: self._log("▶ Bạn đã thả chuột → Đã bật lại cửa sổ game & tiếp tục lọc đồ!"))
        return True

    def _sleep_with_yield(self, duration: float) -> bool:
        """Ngủ duration giây nhưng kiểm tra nhường chuột mỗi 0.05s. Trả về True nếu bị dừng hoặc đã nhường chuột."""
        end_t = time.perf_counter() + duration
        while time.perf_counter() < end_t:
            if self._stop_event.is_set():
                return True
            if self._yield_if_user_active():
                return True
            rem = end_t - time.perf_counter()
            if rem > 0 and self._stop_event.wait(min(0.05, rem)):
                return True
        return False

    def _do_move(self, x: int, y: int, *, diagnose: bool = False) -> None:
        if self._cursorless is not None:
            self._input_window((x, y))
            self._cursorless.move((x, y))
            self._last_hover_pt = (x, y)
            return
        hwnd = self._input_window((x, y))
        target = (x, y)
        if hwnd:
            delivered = background_move_screen_point(hwnd, x, y)
            if diagnose:
                self._log_test_move(target, f"PostMessage(WM_MOUSEMOVE)={int(delivered)}", get_physical_cursor_pos())
            if not delivered:
                raise ValueError(f"Không gửi được WM_MOUSEMOVE tại {target} px.")
        else:
            sent, positioned = move_to(x, y)
            actual = get_physical_cursor_pos()
            results = f"SendInput={sent}/1, SetPhysicalCursorPos={int(positioned)}"
            if diagnose:
                self._log_test_move(target, results, actual)
            if actual != target:
                raise ValueError(f"Đích chuột={target} px, con trỏ thực={actual} px ({results}). Hãy kiểm tra lại phiên điều khiển chuột.")
            self._record_bot_mouse(*actual)
        self._last_hover_pt = target

    def _log_test_move(self, target, results: str, actual) -> None:
        screens = " ".join(f"{w}x{h}@({x},{y})" for x, y, w, h in get_monitor_rects())
        self.root.after(0, self._log, f"[Test ô #1] Màn hình={screens} | đích={target} px | "
                                     f"{results} | con trỏ sau di={actual} px")

    def _apply_reader_ui(self) -> None:
        """Tùy chọn OCR (Zoom, Đảo màu, Chỉ OPT xanh, Đọc nhanh) chỉ bật được khi đọc tooltip bằng OCR."""
        state = ["disabled"] if self.var_frida_text.get() else ["!disabled"]
        for widget in getattr(self, "_ocr_only_widgets", []):
            widget.state(state)

    def _guard_scan_only(self, action: str) -> None:
        if self.config.scan_only:
            raise ScanOnlyBlocked(f"Đang ở chế độ Chỉ quét thử: đã CHẶN {action} (chỉ được rê chuột để đọc tooltip).")

    def _from_frida(self, point, name: str):
        self._located = (*self._located, (tuple(point), name))
        return point

    def _check_source(self, action: str, *points) -> None:
        """Bật tìm nút bằng Frida: chỉ bấm điểm vừa kiểm trong game, ghi log nguồn. Điểm khác thì dừng."""
        located, self._located = dict(self._located), ()
        if not layout_on(self.config):
            return
        for point in points:
            if point not in located:
                raise ValueError(f"[Vị trí] {action} tại {point} px không phải điểm Frida vừa kiểm (vị trí lưu). "
                                 "Đã dừng, không bấm.")
        self._log_from_thread(f"[Vị trí] {action} bằng vị trí Frida: "
                              + " → ".join(f"{located[p]} {p} px" for p in points) + ".")

    def _do_click(self, x: int, y: int) -> None:
        self._guard_scan_only("click")
        self._check_source("Click", (x, y))
        if self._cursorless is not None:
            seen = self._hidden_count
            self._input_window((x, y))
            if self._hidden_count != seen:  # Chỗ vừa kiểm đã cũ.
                raise GameWindowError(f"Cửa sổ game vừa ẩn hoặc khựng rồi hiện lại đúng lúc sắp bấm {(x, y)} px. Đã dừng, không bấm.")
            self._cursorless.click((x, y))
            self._last_hover_pt = (x, y)
            return
        hwnd = self._input_window((x, y))
        if hwnd:
            background_click_screen_point(hwnd, x, y)
        else:
            click_at(x, y, mode="sendinput")
            self._record_bot_mouse(x, y)

    def _do_right_click(self) -> None:
        self._guard_scan_only("click chuột phải")
        if self._cursorless is not None:
            # Như chuột thật: bấm phải tại chỗ con trỏ (giả) đang đứng sau thao tác gần nhất.
            point = self._cursorless.last_point or self._last_hover_pt
            if point == (0, 0) and placed(self.config, "bag_grid_region"):
                rx, ry, rw, rh = layout_grid(self, "bag")[0]
                point = (rx + rw // 2, ry + rh // 2)
            self._input_window(point)
            self._cursorless.right_click(point)
            return
        hwnd = self._input_window()
        if hwnd:
            lx, ly = self._last_hover_pt
            if lx == 0 and ly == 0 and placed(self.config, "bag_grid_region"):
                rx, ry, rw, rh = layout_grid(self, "bag")[0]
                lx, ly = rx + rw // 2, ry + rh // 2
            background_right_click_screen_point(hwnd, lx, ly)
        else:
            right_click()

    def _do_drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        self._guard_scan_only("kéo thả")
        self._check_source("Kéo", (x1, y1), (x2, y2))
        if self._cursorless is not None:
            self._input_window((x1, y1), (x2, y2))
            self._cursorless.drag((x1, y1), (x2, y2))
            self._last_hover_pt = (x2, y2)
            return
        hwnd = self._input_window((x1, y1), (x2, y2))
        if hwnd:
            background_drag_screen_points(hwnd, x1, y1, x2, y2)
        else:
            drag_and_drop(x1, y1, x2, y2)
            self._record_bot_mouse(x2, y2)

    def _do_press_vk(self, vk: int) -> None:
        self._guard_scan_only(f"bấm phím VK=0x{vk:02X}")
        if self._cursorless is not None:
            self._cursorless.key(vk, self._focus_point())
            return
        hwnd = self._input_window()
        if hwnd:
            background_press_vk(hwnd, vk)
        else:
            press_vk(vk)

    def _do_type_number(self, num_str: str) -> None:
        self._guard_scan_only("gõ số")
        if self._cursorless is not None:
            self._cursorless.type_number(num_str, self._focus_point())
            return
        hwnd = self._input_window()
        if hwnd:
            background_type_number(hwnd, num_str)
        else:
            select_all_and_type_number(num_str)

    def _do_clear_number(self, *, pairs: int = CLEAR_KEYS) -> None:
        self._guard_scan_only("xóa ô số")
        if self._cursorless is not None:
            self._cursorless.clear_number(self._focus_point(), pairs=pairs)
            return
        hwnd = self._input_window()
        if hwnd:
            background_clear_number(hwnd)
        else:
            clear_number_field()

    def _do_type_digits(self, num_str: str) -> None:
        self._guard_scan_only("gõ số")
        if self._cursorless is not None:
            self._cursorless.type_digits(num_str, self._focus_point())
            return
        hwnd = self._input_window()
        if hwnd:
            background_type_digits(hwnd, num_str)
        else:
            type_digits(num_str)

    def _do_type_chars(self, num_str: str) -> None:
        """Gõ lại số bằng ký tự (WM_CHAR) khi phím số không vào ô; chế độ ngầm cũ vốn đã gõ bằng WM_CHAR."""
        if self._cursorless is not None:
            self._cursorless.type_chars(num_str, self._focus_point())
            return
        hwnd = self._input_window()
        if hwnd:
            background_type_digits(hwnd, num_str)
        else:
            type_digits(num_str)

    def _do_scroll(self, x: int, y: int, notches: int) -> None:
        self._guard_scan_only("lăn chuột")
        self._input_window((x, y))
        if self._cursorless is not None:
            self._cursorless.wheel((x, y), notches)
            self._last_hover_pt = (x, y)
            return
        scroll_at(x, y, notches)
        self._record_bot_mouse(x, y)

    def _count_filled_visible_slots(
        self, region: Tuple[int, int, int, int], rows: int, cols: int
    ) -> int:
        """Đếm nhanh số ô đang có đồ trong 35 ô hiển thị chỉ bằng 1 lần chụp (~5ms, hỗ trợ chụp ngầm)."""
        try:
            rx, ry, rw, rh = region
            full_img = self._grab_region(region)
            full = np.array(full_img.convert("RGB"))
            cell_w = rw / max(1, cols)
            cell_h = rh / max(1, rows)
            half = self._px(11)
            filled = 0
            for r in range(rows):
                for c_idx in range(cols):
                    cx = int(round((c_idx + 0.5) * cell_w))
                    cy = int(round((r + 0.5) * cell_h))
                    x1, x2 = max(0, cx - half), min(full.shape[1], cx + half)
                    y1, y2 = max(0, cy - half), min(full.shape[0], cy + half)
                    patch = full[y1:y2, x1:x2]
                    if patch.size > 0 and not (float(np.std(patch)) < 13.0 and int(np.max(patch)) < 65):
                        filled += 1
            return filled
        except GameWindowError:
            raise
        except Exception:
            return rows * cols

    def _read_bag_usage(self, bag_region: Tuple[int, int, int, int]) -> Optional[Tuple[int, int]]:
        """Đọc dòng 'Dùng: X/130' ngay phía trên lưới Túi B để biết chính xác còn bao nhiêu ô trống (hỗ trợ màn hình phụ có X âm)."""
        try:
            rx, ry, rw, _rh = bag_region
            v_left, v_top, _vw, _vh = get_virtual_screen_rect()
            hx = max(v_left, int(rx - self._px(4)))
            hy = max(v_top, int(ry - self._px(32)))
            header_reg = (hx, hy, min(self._px(155), int(rw)), self._px(30))
            img = scale_image(self._grab_region(header_reg), self._dpi_scale())
            lines, _proc, _t = self.ocr.recognize_image(img, upscale=2.5, invert=True)
            joined = " ".join(lines)
            m = re.search(r"(\d+)\s*/\s*(\d+)", joined)
            if m:
                used = int(m.group(1))
                total = int(m.group(2))
                if 10 <= total <= 500 and 0 <= used <= total:
                    return used, total
        except GameWindowError:
            raise
        except Exception:
            pass
        return None

    def _is_slot_empty_fast(self, sx: int, sy: int) -> bool:
        """Kiểm tra nhanh trong 2ms xem ô túi tại (sx, sy) có trống không (hỗ trợ chụp ngầm)."""
        try:
            half = self._px(11)
            img = self._grab_region((int(sx - half), int(sy - half), 2 * half, 2 * half))
            arr = np.array(img.convert("RGB"))
            return float(np.std(arr)) < 13.0 and int(np.max(arr)) < 65
        except GameWindowError:
            raise
        except Exception:
            return False

    def _being_destroyed_cells(self, slots) -> list[int]:
        """Các ô đang là ô tạm 'Đang tiêu hủy' theo ảnh (chữ đỏ cam đè giữa ô). Chụp khi không có tooltip che lưới."""
        half = self._px(20)
        x0, y0 = int(min(x for x, _y in slots) - half), int(min(y for _x, y in slots) - half)
        x1, y1 = int(max(x for x, _y in slots) + half), int(max(y for _x, y in slots) + half)
        full = np.asarray(self._grab_region((x0, y0, x1 - x0, y1 - y0)).convert("RGB")).astype(int)
        red, green, blue = full[..., 0], full[..., 1], full[..., 2]
        bright = ((red > 150) & (green < 110) & (blue < 70) & (red - green > 90)).astype(np.float32)
        shape = TEMP_CELL_SHAPE - TEMP_CELL_SHAPE.mean()
        found = []
        for i, (x, y) in enumerate(slots):
            cx, cy = int(x) - x0, int(y) - y0
            patch = bright[max(0, cy - half):cy + half, max(0, cx - half):cx + half]
            if not patch.size or float(patch.mean()) < TEMP_CELL_RED:
                continue
            small = np.asarray(Image.fromarray(patch).resize((8, 8), Image.Resampling.BOX))
            small = small - small.mean()
            spread = float(np.sqrt((small ** 2).sum() * (shape ** 2).sum()))
            if spread > 0 and float((small * shape).sum()) / spread >= TEMP_CELL_MATCH:
                found.append(i)
        return found

    def _crop_green_opt_zone(self, raw_img: Image.Image) -> Image.Image:
        """
        Cắt GỌN cả chiều NGANG lẫn chiều DỌC đúng khung OPT xanh lá + dòng Kỹ năng ở Panel 1:
        - Cắt bỏ hoàn toàn bảng 'Thuộc tính bộ' (Panel 2) và nền túi xung quanh -> chữ cực nét (không bị RapidOCR nén mờ) và nhanh gấp 2-3 lần.
        - Xóa sạch toàn bộ chữ màu XANH DƯƠNG (dòng mặc định như Lực Đạo + 189, Thể Phách + 186 trên Áo).
        """
        try:
            arr = np.array(raw_img.convert("RGB"), dtype=np.int16)
            h, w, _ = arr.shape
            r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]

            # Nếu tooltip ở bên trái chuột thì khung 1 nằm ở nửa PHẢI; nếu ở bên phải thì khung 1 nằm ở nửa TRÁI
            if self.config.tooltip_mode == "left":
                x_start, x_end = int(w * 0.35), w
            elif self.config.tooltip_mode == "right":
                x_start, x_end = 0, int(w * 0.65)
            else:
                x_start, x_end = 0, w

            sub_r, sub_g, sub_b = r[:, x_start:x_end], g[:, x_start:x_end], b[:, x_start:x_end]
            green_mask = (sub_g >= 95) & ((sub_g - sub_r) >= 32) & ((sub_g - sub_b) >= 32)
            green_rows = np.where(green_mask.sum(axis=1) >= 4)[0]

            # Xóa sạch chữ màu XANH DƯƠNG (B > G + 10) để tuyệt đối không đọc nhầm dòng mặc định của Áo/Mũ
            blue_mask = (b - g) >= 10
            cleaned = arr.copy()
            cleaned[blue_mask] = 0
            clean_img = Image.fromarray(cleaned.astype(np.uint8), mode="RGB")

            if len(green_rows) >= 4:
                y0 = max(0, int(green_rows[0]) - 6)
                pad_bottom = max(30, int(h * 0.12))
                y1 = min(h, int(green_rows[-1]) + pad_bottom)
                # Cắt gọn chiều NGANG đúng cụm chữ xanh của Panel 1 (bỏ sạch Panel 2 & viền thừa)
                g_cols = np.where(green_mask[y0 : min(h, int(green_rows[-1]) + 2), :].sum(axis=0) >= 2)[0]
                if len(g_cols) >= 10:
                    left_edge = x_start + int(g_cols[0])
                    # Chữ xanh có thể BẮT ĐẦU TRƯỚC mốc x_start (tooltip lệch trái trên máy/độ phân giải khác) → lần tiếp sang trái
                    # theo cột chữ xanh liền mạch (khe hở <= 18px) để không cắt mất chữ đầu dòng ("Ngoại Thủ" -> "Igoai Thù")
                    if left_edge - x_start <= 6 and x_start > 0:
                        y_last = min(h, int(green_rows[-1]) + 2)
                        full_mask = (g[y0:y_last] >= 95) & ((g[y0:y_last] - r[y0:y_last]) >= 32) & ((g[y0:y_last] - b[y0:y_last]) >= 32)
                        full_cols = np.where(full_mask.sum(axis=0) >= 2)[0]
                        for col in full_cols[::-1]:
                            col = int(col)
                            if col >= left_edge:
                                continue
                            if left_edge - col > 18:
                                break
                            left_edge = col
                    cx0 = max(0, left_edge - 14)
                    # Mở rộng thêm chút về bên phải cho dòng kỹ năng dài hơn dòng opt
                    cx1 = min(w, x_start + int(g_cols[-1]) + 36)
                    if (cx1 - cx0) >= 90:
                        return clean_img.crop((cx0, y0, cx1, y1))
                return clean_img.crop((x_start, y0, x_end, y1))
            if h >= 340:
                return clean_img.crop((x_start, int(h * 0.48), x_end, h))
            return clean_img
        except Exception:
            pass
        if raw_img.height >= 340:
            return raw_img.crop((0, int(raw_img.height * 0.48), raw_img.width, raw_img.height))
        return raw_img

    @staticmethod
    def _filter_set_bonus_lines(lines: list[str]) -> list[str]:
        """Loại bỏ các dòng 'Sao 20: Ngoại Công...' của bảng Thuộc tính bộ nếu lỡ dính mép phải."""
        cleaned = []
        for line in lines:
            low = line.strip().lower()
            if low.startswith("sao ") or "thuoc tinh bo" in low or "thuộc tính bộ" in low:
                continue
            cleaned.append(line)
        return cleaned

    def _read_bag_lines(self, crop: Image.Image) -> list[str]:
        lines, _, _ = self.ocr.recognize_image(
            crop, upscale=self.config.upscale_factor, invert=self.config.invert_image
        )
        return self._filter_set_bonus_lines(lines)

    def _read_skill_line(self, skill: Image.Image, pad: int) -> tuple[str, str, str, int] | None:
        c = self.config
        crop = skill.crop((pad, 1, skill.width, skill.height - 1))
        lines = self.ocr.recognize_single_line(crop, c.upscale_factor, c.invert_image, .85)
        level = re.fullmatch(r"(.+)\+\s*([123])", lines[0]) if lines else None
        if not level:
            return None
        names = split_skill_name(level[1], c.selected_sects)
        if not names or names[0] not in ALL_12_SECTS or not names[1]:
            return None
        return lines[0], names[0], names[1], int(level[2])

    def _try_skill_first(self, skill: Image.Image, stats: Image.Image) -> tuple[list[str], str] | None:
        first = self._read_skill_line(skill, 0)
        if not first:
            return None
        line, sect, name, level = first
        if self._check_sect_skill_match([line]):
            opts = self._read_bag_lines(stats)
            combined = opts + [line]
            # A missed stat must never turn a keep into a discard.
            if (len(opts) == RANDOM_OPT_COUNT
                    and self._random_opt_indices(combined) == set(range(RANDOM_OPT_COUNT))
                    and self._evaluate_tooltip_lines(combined).is_match):
                return combined, "kỹ năng + OPT"
            return None

        # Confirm a negative with different padding before skipping full OCR.
        second = self._read_skill_line(skill, 3)
        if not second:
            return None
        other_line, other_sect, other_name, other_level = second
        if other_sect != sect or other_level != level or self._check_sect_skill_match([other_line]):
            return None
        if sect not in self.config.selected_sects or level < self.config.sect_min_level:
            return [line], SKILL_ONLY
        catalog = weapon_skill_catalog().get(sect, ())
        known = match_skill_name(name, sect, catalog)
        if known and known == match_skill_name(other_name, sect, catalog):
            return [line], SKILL_ONLY
        return None

    def _read_bag_tooltip(self, image: Image.Image) -> tuple[list[str], str]:
        c = self.config
        if c.fast_skill_first and c.sect_filter_enabled and c.selected_sects:
            regions = tooltip_regions(image, c.tooltip_mode)
            if regions:
                result = self._try_skill_first(*regions)
                if result:
                    return result
            return self._read_bag_lines(image), "dự phòng"

        if c.only_green_opts:
            crop = self._crop_green_opt_zone(image)
        elif image.height >= 340:
            crop = image.crop((0, int(image.height * .36), image.width, image.height))
        else:
            crop = image
        return self._read_bag_lines(crop), "thường"

    # ---------------- Frida text (thử nghiệm) ----------------

    def _text_hook(self) -> TooltipTextReader:
        if self._text_reader is None:
            self._text_reader = TooltipTextReader(self._log_from_thread, sessions=SHARED)
        return self._text_reader

    @contextmanager
    def _frida_text_session(self, label: str):
        """Gắn hook đọc chữ nếu đang bật; lỗi thì chỉ ghi log và dùng OCR. Luôn gỡ khi thoát."""
        self._frida_text_active = False
        self._frida_text_problem = ""
        self._frida_dumps = 0
        if self.config.frida_text_mode:
            try:
                problem = frida_problem()
                if problem:
                    raise ValueError(problem)
                self._text_hook().attach(self._game_geometry()[0])
                self._frida_text_active = True
            except Exception as exc:
                self._frida_text_problem = f"không gắn được Frida ({exc})"
                self._log_from_thread(f"{label} Frida text: không gắn được ({exc}) → dùng OCR.")
        try:
            with self._layout_session(label):
                yield
        finally:
            if self._frida_text_active:
                self._frida_text_active = False
                self._text_hook().detach(f"Xong {label}")

    # ---------------- Tự tìm khung nút và ô bằng Frida (mặc định tắt) ----------------

    @contextmanager
    def _layout_session(self, label: str, *, force: bool = False):
        """Mở bộ tìm khung trên phiên Frida đang gắn. Bật mà không mở được thì dừng, không dùng vị trí đã lưu."""
        if not (force or layout_on(self.config)):
            self._log_from_thread(f"[Vị trí] {label} Mọi click dùng vị trí đã lưu.")
            with self._board_session(label):
                yield
            return
        if not self._frida_text_active:
            raise ValueError(f"{label} Tự tìm nút bằng Frida cần 'Đọc tooltip bằng Frida' gắn được vào game"
                             f" ({self._frida_text_problem or 'đang tắt'}). Đã dừng, không dùng vị trí đã lưu.")
        with self._text_hook().layout_reader(self._game_geometry()[0]) as reader:
            self._layout = self._boards = reader
            self._board_proven = False
            try:
                yield
            finally:
                reader.on_hidden = reader.on_stalled = None  # Đang thoát: cửa sổ ẩn hay game khựng thì không chờ nữa.
                if note := self._held_note():
                    self._log_from_thread(f"⚠ {label} {note}")
                self._layout = self._boards = None

    def _on_hidden(self, why) -> float:
        return self._wait_game_back(why)

    def _on_stalled(self, why) -> float:
        return self._wait_game_drawing(why)

    def _remember_left(self, snap) -> None:
        """Đang thoát: nhớ món còn trên chuột nếu đúng là món tool vừa nhấc, để F7 sau của cùng game tự đặt về."""
        lift = self._fast.last_lift if isinstance(self._fast, FastDestroy) else None
        self._left_by_pid.pop(self._layout.pid, None)
        if lift and snap.held() == layout.cell_key(lift[0]) and snap.held_item() and not question_boxes(snap):
            self._left_by_pid[self._layout.pid] = lift[0], LiftedItem(snap.held(), snap.held_item(), lift[1])

    def _return_left(self) -> None:
        """Đầu F7: chuột còn cầm đúng món (cùng ô, cùng số ô và số túi) mà lần chạy trước của tool nhấc trong chính game này thì
        đặt về ô cũ. Món khác, có hộp hỏi hay ô bị che thì không động vào, _check_leftover() sẽ báo như thường."""
        left = self._left_by_pid.pop(self._layout.pid, None) if self._layout is not None else None
        if left and isinstance(self._fast, FastDestroy) and (done := self._fast.put_back_left(*left)):
            self._log_from_thread(f"[Túi B] Lần chạy trước dừng khi chuột còn cầm món. {done}.")

    def _held_note(self) -> str:
        """Hộp hỏi hủy còn mở hoặc món còn dính trên chuột lúc này, để người chơi xử lý. Rỗng: không có, hoặc không hỏi
        được game."""
        try:
            snap = self._layout.snapshot()
            held = snap.held()
            self._remember_left(snap)
            if DROP_BOX in question_boxes(snap):
                return (f"Trong game {leftover(snap, only_drop_box=True)}. Bấm nút Hủy trong hộp đó nếu không muốn hủy món; "
                        "bấm Xác nhận là món bị hủy.")
        except Exception:
            return ""
        return "" if held is None else (f"Chuột trong game còn dính món của {layout.held_title(held)}. "
                                        "Bấm trái vào đúng ô đó để đặt món về chỗ cũ.")

    @contextmanager
    def _board_session(self, label: str):
        """Mở bộ đọc bảng của món đang rê. Không mở được thì chỉ dùng chuỗi Lua: gặp hai món khác nhau là dừng."""
        reader = None
        if self._frida_text_active:
            try:
                reader = self._text_hook().layout_reader(self._game_geometry()[0])
                reader.__enter__()
            except Exception as exc:  # Bản game lạ: câu lỗi có SHA-256.
                reader = None
                self._log_from_thread(f"{label} Không đọc được bảng món từ game ({exc}). Có bảng so sánh với món "
                                      "đang mặc thì sẽ dừng, không đoán.")
        self._boards, self._board_proven = reader, False
        try:
            yield
        finally:
            self._boards = None
            if reader is not None:
                reader.close()

    def _read_board(self, point) -> Optional[tuple[Optional[list[str]], bool]]:
        """(4 OPT + kỹ năng hoặc None nếu món thiếu/không khớp chuỗi, có bảng so sánh không) theo bảng game đang vẽ cho đúng ô này.

        Chỉ nhận khi chữ trên bảng có trong chuỗi Lua của chính lần rê này. None = game chưa cho câu trả lời chắc chắn.
        """
        if self._boards is None:
            return None
        start, mismatch = time.perf_counter(), None
        while True:
            try:
                found = self._boards.snapshot().board_at(point)
            except (Stopped, GameWindowError):
                raise
            except Exception as exc:
                self._log_from_thread(f"[Túi B] Chưa đọc được bảng món từ game: {exc}")
                return None
            if found is not None:
                panel, comparing = found
                lines = next((read for _i, text in panel.parts if (read := bag_item_lines(text))), None)
                self._last_frida_records = self._text_hook().take().get("records") or self._last_frida_records
                if lines is None:
                    return None, comparing
                if any(bag_item_lines(record.get("out") or "") == lines for record in self._last_frida_records):
                    self._board_proven = True
                    return lines, comparing
                mismatch = None, comparing  # Bảng đúng ô nhưng chuỗi ghi được là của món khác: không nhận chuỗi.
            if time.perf_counter() - start >= so.BOARD_WAIT_S or self._stop_event.wait(so.FRIDA_POLL_S):
                return mismatch

    def _with_layout(self, label: str, body: Callable[[], None]) -> Callable[[], None]:
        """Nút thử không tự gắn Frida đọc chữ: mở phiên để tìm khung khi chế độ đang bật."""
        if not layout_on(self.config):
            return body

        def located() -> None:
            with self._frida_text_session(label):
                body()

        return located

    def _layout_wait(self, seconds: float) -> None:
        if self._stop_event.wait(seconds):
            raise ValueError("Đã dừng khi đang kiểm vị trí; chưa bấm.")

    def _layout_reader(self) -> layout.LayoutReader:
        if self._layout is None:
            raise ValueError("Đang bật tự tìm nút bằng Frida nhưng bộ tìm khung chưa mở. Không bấm.")
        return self._layout

    def _layout_start_problem(self) -> Optional[str]:
        """Thiếu gì để chạy F7 với khung Frida; None nếu đủ hoặc chế độ đang tắt."""
        c = self.config
        if not layout_on(self.config):
            return None
        if not c.frida_text_mode:
            return "Tự tìm nút bằng Frida cần bật 'Đọc tooltip bằng Frida'."
        if (c.bag_rows, c.bag_cols) != (layout.BAG_ROWS, layout.BAG_COLS):
            return f"Túi B trong game có {layout.BAG_ROWS} hàng x {layout.BAG_COLS} cột; hãy sửa lại số hàng, cột."
        if c.auto_arrange_windows:
            return "Hãy bỏ tick tự kéo Túi B và Shop J về vị trí cố định: thao tác đó vẫn dùng vị trí đã lưu."
        if c.destroy_confirm_point:
            return "Nút xác nhận Hủy chưa tìm được bằng Frida. Hãy xóa vị trí nút đó và dùng Enter."
        if c.keep_move_mode != "leave":
            if (c.keep_rows, c.keep_cols) != (layout.KEEP_ROWS, layout.KEEP_COLS):
                return f"Túi Đế Vương trong game có {layout.KEEP_ROWS} hàng x {layout.KEEP_COLS} cột."
            if c.keep_layout_bag not in layout.KEEP_BAGS:
                return "Chưa biết cất đồ vào Túi Đế Vương nào. Hãy chọn ở mục 'Cất vào'."
        if c.auto_buy_enabled and (not c.shop_items or any(item.slot is None for item in c.shop_items)):
            return "Có món Shop J chưa gán nút Mua. Bấm 'Nhận món Shop J + Đế Vương'."
        return None

    def _toggle_layout(self) -> None:
        if self._running:
            self.var_frida_layout.set(self.config.frida_layout_mode)
            messagebox.showwarning("Tự tìm nút bằng Frida", "Hãy dừng lọc Túi B trước khi đổi chế độ.", parent=self.root)
            return
        if self.var_frida_layout.get() and not messagebox.askokcancel(
            "Tự tìm nút bằng Frida",
            "Chỉ bật sau khi đã chạy ThuKhung32.bat và thấy khung vẽ đúng trên từng nút, từng ô.\n\n"
            "Khi bật, tool không dùng vị trí đã lưu nữa. Không xác minh được nút hoặc ô thì tool dừng.\n\nBật?",
            icon="warning", default="cancel", parent=self.root,
        ):
            self.var_frida_layout.set(False)
        self.sync_ui_to_config()
        self._refresh_labels()

    def _assign_layout(self) -> None:
        """Đối chiếu một lần món Shop J và Túi Đế Vương đã lưu với khung trong game, hỏi chủ rồi mới lưu. Không click."""
        if self._running:
            messagebox.showwarning("Nhận món", "Hãy dừng lọc Túi B trước.", parent=self.root)
            return
        self.sync_ui_to_config()
        c = self.config
        try:
            self._check_picked(self._game_geometry()[1], ["keep_grid_region"], c.shop_items)
        except ValueError as exc:
            self._coordinate_warning(str(exc))
            return
        if not c.frida_text_mode or not (c.shop_items or c.keep_grid_region):
            messagebox.showwarning("Nhận món", "Cần bật 'Đọc tooltip bằng Frida' và đã lưu món Shop J hoặc lưới Đế Vương.",
                                   parent=self.root)
            return
        points = [item.point for item in c.shop_items]
        self._stop_event.clear()

        def work() -> None:
            with self._frida_text_session("[Nhận món]"), self._layout_session("[Nhận món]", force=True):
                snap = self._layout_reader().snapshot()
                slots = [layout.match_shop_slot(snap, self._pt(p)) for p in points] if points else []
                bag = None
                if c.keep_grid_region:
                    bag = layout.match_keep_bag(
                        snap, compute_grid_centers(self._reg(c.keep_grid_region), c.keep_rows, c.keep_cols))
            self.root.after(0, lambda: self._confirm_layout(points, slots, bag))

        self._start_test_worker(work, restore_window=False)

    def _confirm_layout(self, points, slots, bag) -> None:
        c = self.config
        if self._running or [item.point for item in c.shop_items] != points:
            self._log("[Nhận món] Danh sách món đã đổi trong lúc dò. Hãy bấm lại.")
            return
        lines = [f"{item.name}: " + (f"nút Mua {slot} (hàng {(slot + 1) // 2}, cột {2 - slot % 2})" if slot
                                     else "KHÔNG khớp nút nào") for item, slot in zip(c.shop_items, slots)]
        if c.keep_grid_region:
            lines.append(f"Túi Đế Vương: {bag or 'KHÔNG khớp túi nào'}")
        text = "\n".join(lines)
        self._log("[Nhận món] " + text.replace("\n", "; "))
        if messagebox.askyesno("Nhận món", f"{text}\n\nĐúng thì bấm Yes để lưu.", default=messagebox.NO, parent=self.root):
            for item, slot in zip(c.shop_items, slots):
                item.slot = slot
            if c.keep_grid_region and bag:  # Không khớp thì giữ túi đã chọn ở mục 'Cất vào'.
                c.keep_layout_bag = bag
                self.var_keep_bag.set(KEEP_BAG_LABELS[c.keep_layout_bag])
            self._refresh_shop_items_list()
            self.sync_ui_to_config()

    def _frida_guard_problem(self) -> Optional[str]:
        """Lý do không được đọc/hủy tiếp: mất Frida hoặc Frida đang gắn PID khác game đang chọn."""
        reader = self._text_reader
        if not self._frida_text_active or reader is None or not reader.attached:
            return "mất kết nối Frida với game (game đóng/khởi động lại hoặc hook bị gỡ)"
        try:
            current = window_pid(self._game_geometry()[0])
        except Exception as exc:
            return f"không xác định được PID game đang chọn ({exc})"
        if reader.pid is not None and reader.pid != current:
            return f"Frida đang gắn PID {reader.pid} nhưng game đang chọn là PID {current}"
        return None

    def _frida_text_arm(self) -> None:
        if self._frida_text_active:
            self._text_hook().arm()

    def _dump_frida_text(self, slot: str, capture: dict, frida_lines, ocr_lines) -> None:
        # Đủ để tìm điểm hook chính xác hơn; giới hạn mỗi lượt chạy để file không phình to.
        if self._frida_dumps >= 60:
            return
        self._frida_dumps += 1
        try:
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            path = LOGS_DIR / f"frida_text_{datetime.date.today():%Y-%m-%d}.jsonl"
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(dump_line(slot, capture, frida_lines, ocr_lines) + "\n")
        except Exception:
            pass

    def _read_tooltip_text(self, raw_img: Image.Image, slot: str) -> tuple[list[str], str]:
        """Đọc dòng tooltip: Frida text nếu bắt được tooltip hợp lệ, không thì OCR như cũ."""
        if not self._frida_text_active:
            return self._read_bag_tooltip(raw_img)
        capture = self._text_hook().take()
        records = capture.get("records") or []
        frida_lines = parse_bag_tooltip(records)
        ocr_lines = ocr_mode = None
        if frida_lines is None or self.config.frida_text_compare:
            ocr_lines, ocr_mode = self._read_bag_tooltip(raw_img)
        self._dump_frida_text(slot, capture, frida_lines, ocr_lines)
        if frida_lines is None:
            why = describe_missing(records, opt_count=RANDOM_OPT_COUNT, need_skill=True)
            self._log_from_thread(f"{slot} Frida text: chưa nhận ra tooltip ({why}) "
                                  "→ dùng OCR.")
            return ocr_lines, ocr_mode
        if ocr_lines is None:
            return frida_lines, HOOK_SOURCE_LABEL
        comparison = describe_comparison(frida_lines, ocr_lines)
        frida_keep = self._evaluate_tooltip_lines(frida_lines).is_match
        ocr_keep = self._evaluate_tooltip_lines(ocr_lines).is_match
        if frida_keep != ocr_keep:
            # Hủy không hoàn tác được: hai nguồn bất đồng thì theo bên nói GIỮ.
            self._log_from_thread(f"⚠ {slot} Frida text và OCR kết luận khác nhau ({comparison}) → GIỮ cho an toàn. "
                                  f"OCR ({ocr_mode}): " + " ; ".join(ocr_lines))
            if frida_keep:
                return frida_lines, f"{HOOK_SOURCE_LABEL}, OCR khác → giữ"
            return ocr_lines, f"{ocr_mode}, Frida khác → giữ"
        if comparison == f"khớp {len(frida_lines)}/{len(frida_lines)} dòng":
            return frida_lines, f"{HOOK_SOURCE_LABEL}, OCR {comparison}"
        self._log_from_thread(f"{slot} Frida text vs OCR: {comparison}. OCR ({ocr_mode}): " + " ; ".join(ocr_lines))
        return frida_lines, f"{HOOK_SOURCE_LABEL}, OCR lệch chữ"

    def _test_first_slot(self, no_mouse: bool = False, *, pick_region: bool = False) -> None:
        self.sync_ui_to_config()
        if not placed(self.config, "bag_grid_region"):
            messagebox.showwarning("Chưa chọn lưới", "Hãy bấm 'Chọn lưới Túi B' trước.")
            return
        no_mouse = no_mouse or self.config.no_mouse_mode
        if no_mouse and not self._confirm_no_mouse():
            return
        fields = ["bag_grid_region"]
        if self.config.tooltip_mode == "fixed" and not pick_region:
            fields.append("tooltip_fixed_region")
        bg = self.config.background_mode or no_mouse
        label = "[Rê ảo ô #1]" if no_mouse else "[Test ô #1]"
        try:
            _, client = self._game_geometry()
            self._check_coordinates(client, fields)
        except ValueError as exc:
            self._coordinate_warning(str(exc))
            return
        wait_s = self.config.hover_delay
        if not bg:
            self.root.iconify()

        def scan() -> None:
            with self._frida_text_session(label):
                scan_slot()

        def scan_slot() -> None:
            if not bg:
                time.sleep(0.25)
                bring_window_to_front(self._resolve_game_hwnd())
                time.sleep(0.25)
            geometry = self._game_geometry()
            _, client = geometry
            self._check_coordinates(client, fields)
            grid, slots = layout_grid(self, "bag")
            sx, sy = slots[0]
            # Vẽ vùng thì chụp cả khung game (bớt 1 px như Vũ Khí vì khung WGC có thể hụt 1 px).
            tt_reg = (*client[:2], client[2] - 1, client[3] - 1) if pick_region else self._compute_tooltip_region(sx, sy)
            self._validate_coordinate("Vùng ảnh Tooltip", tt_reg, client, get_monitor_rects())
            before = np.array(self._grab_tooltip(tt_reg).convert("RGB")) if no_mouse else None
            self.root.after(0, lambda: self._log(f"{label} Rê tại {(sx, sy)} px, lưới={grid} px."))
            self._frida_text_arm()
            self._do_move(min(grid[0] + grid[2] - 1, sx + 2), sy, diagnose=True)
            time.sleep(0.03)
            self._do_move(sx, sy, diagnose=True)
            time.sleep(wait_s)
            if self._game_geometry() != geometry:
                raise ValueError("Vị trí game đã đổi trong khi test. Hãy thử lại.")
            if not bg and (actual := get_physical_cursor_pos()) != (sx, sy):
                raise ValueError(f"Con trỏ đã đổi sang {actual} px sau khi rê tới {(sx, sy)} px. Hãy giữ yên chuột khi test.")
            raw_img = self._grab_tooltip(tt_reg)
            if pick_region:
                records = self._text_hook().take().get("records") or [] if self._frida_text_active else []
                opts = (parse_bag_tooltip(records) or [])[:-1]  # Dòng cuối là kỹ năng.

                def opened() -> None:
                    if not bg:
                        self.root.deiconify()
                    self._open_region_picker(raw_img, self._dpi_scale(), client, opts)
                self.root.after(0, opened)
                return
            if before is not None:
                green, diff = BagFilterTab._tooltip_change(before, raw_img, self.config.tooltip_mode)
                verdict = ("tooltip ĐÃ hiện/đổi → game nhận rê ảo" if diff >= 3.0
                           else "tooltip KHÔNG đổi → game có thể chưa nhận rê ảo (lúc chạy sẽ không hủy ô như vậy)")
                self.root.after(0, self._log, f"{label} Vùng tooltip {tt_reg} px: chênh lệch={diff:.1f}, "
                                              f"chữ xanh={green} px → {verdict}.")
            start = time.perf_counter()
            if self._frida_text_active:
                # take() không xóa bộ ghi nên _read_tooltip_text bên dưới vẫn đọc lại được đủ.
                records = self._text_hook().take().get("records") or []
                found = tooltip_lines(records)
                self.root.after(0, self._log, f"{label} Frida text: {len(records)} chuỗi, dòng chữ: "
                                              + (" ; ".join(found) or "không có"))
            lines, mode = self._read_tooltip_text(raw_img, label)
            elapsed = time.perf_counter() - start
            ev = self._evaluate_tooltip_lines(lines)

            def done() -> None:
                if not bg:
                    self.root.deiconify()
                self._update_preview(raw_img, ev)
                self._log(f"{label[:-1]} {mode} {elapsed:.2f}s] {ev.summary}")

            self.root.after(0, done)

        if no_mouse:
            self._start_no_mouse_test(label, scan)
        else:
            self._start_test_worker(scan, restore_window=not bg)

    def _confirm_real_purchase(self) -> None:
        try:
            quantity = self.var_buy_qty.get()
        except tk.TclError:
            quantity = 0
        if not 1 <= quantity <= 999:
            messagebox.showwarning("Số lượng", "Nhập số lượng từ 1 đến 999.", parent=self.root)
            return
        if messagebox.askyesno("Xác nhận mua thật", f"Mua món hiện tại (▶) bằng tiền trong game?\nSố lượng: {quantity}",
                               default=messagebox.NO, parent=self.root):
            self._test_buy(confirm=True)

    def _test_buy_batch(self, confirm, *, target=None):
        with ExitStack() as stack:
            if self.config.frida_text_mode and not self._frida_text_active:
                stack.enter_context(self._frida_text_session("[Test SL]"))
            if target is not None:
                hwnd, pid, client = target
                if (self._game_geometry() != (hwnd, client) or window_pid(hwnd) != pid
                        or self.config.background_mode or self.config.no_mouse_mode):
                    raise ValueError("Đổi game hoặc chế độ sau khi kích hoạt. Chưa click ô SL.")
            if not self._purchase_problem():
                self._buy_recovering(lambda: self._read_bag_usage(layout_grid(self, "bag")[0]), confirm=confirm)
                return
            self._perform_buy_batch(confirm=confirm)

    def _prepare_qty_foreground(self, hwnd, pid, client):
        """Sau iconify, yêu cầu tiền cảnh một lần. Không gửi click để kích hoạt."""
        for attempt in range(21):
            if (not pid or self._game_geometry() != (hwnd, client) or window_pid(hwnd) != pid
                    or self.config.background_mode or self.config.no_mouse_mode):
                raise ValueError("Đổi game, vị trí hoặc chế độ click. Chưa click ô SL.")
            self._check_game_window(hwnd)
            current = win32gui.GetForegroundWindow()
            if attempt == 0:
                self._log_from_thread(f"[Test SL] Sau ẩn tool PID={pid} HWND={hwnd}, tiền cảnh={current}.")
            if current == hwnd:
                self._log_from_thread(f"[Test SL] Game ở tiền cảnh HWND={hwnd}, lần kiểm {attempt + 1}.")
                return
            if attempt == 0:
                try:
                    win32gui.SetForegroundWindow(hwnd)
                except Exception as exc:
                    self._log_from_thread(f"[Test SL] SetForegroundWindow({hwnd}): {exc}")
            if attempt < 20:
                self._qty_wait(0.05)
        raise ValueError(f"Game PID={pid} HWND={hwnd} chưa ở tiền cảnh (HWND={current}). "
                         "Đưa game lên trước rồi mở lại tool để thử. Chưa click ô SL.")

    def _test_buy(self, confirm: bool = True) -> None:
        self.sync_ui_to_config()
        if not self._get_current_buy_point():
            messagebox.showwarning("Chưa có món để mua", "Hãy bấm '+ Thêm món (túi xanh)' để chọn ít nhất 1 món trên Thương Thành.")
            return
        if not placed(self.config, "buy_qty_point"):
            messagebox.showwarning("Chưa chọn Ô Số lượng", "Hãy chọn 'Ô Số lượng (popup)': tool chỉ mua khi đọc lại đúng "
                                                           "số lượng.")
            return
        name = "Mua thật" if confirm else "Thử nhập SL (không mua)"
        bg = self.config.background_mode
        try:
            hwnd, client = self._game_geometry()
            self._check_coordinates(client, self._buy_coordinate_fields(), shop_items=True)
        except ValueError as exc:
            self._coordinate_warning(str(exc))
            return
        if self.config.no_mouse_mode:
            def buy() -> None:
                self._test_buy_batch(confirm)
                self._log_from_thread(f"Đã thực hiện xong {name} (không chiếm chuột).")

            self._start_no_mouse_test(f"[{name}]", buy)
            return
        if bg:
            self._log(f"{name} • Thao tác ngầm...")
        else:
            self._log(f"{name} • Đang ẩn công cụ...")
            pid = window_pid(hwnd) if not confirm else None
            self.root.iconify()

        def worker() -> None:
            if not bg:
                time.sleep(0.35)
                if not confirm:
                    self._prepare_qty_foreground(hwnd, pid, client)
            target = (hwnd, pid, client) if not bg and not confirm else None
            self._test_buy_batch(confirm, target=target)
            self.root.after(0, lambda: ((None if bg else self.root.deiconify()), self._log(f"Đã thực hiện xong {name}.")))

        self._start_test_worker(worker, restore_window=not bg)

    # ---------------- Nút thử chế độ Không chiếm chuột ----------------

    def _confirm_no_mouse(self) -> bool:
        """Kiểm tra Frida/WGC; hỏi xác nhận rủi ro nếu chế độ chưa được bật trước đó."""
        problem = frida_problem() or wgc_problem()
        if problem:
            self._log(f"{LOG_PREFIX} Chưa dùng được: {problem}")
            messagebox.showerror("Chưa dùng được chế độ Không chiếm chuột", problem, parent=self.root)
            return False
        if self.config.no_mouse_mode:
            return True
        return messagebox.askokcancel(NO_MOUSE_LABEL, NO_MOUSE_WARNING, icon="warning", default="cancel",
                                      parent=self.root)

    def _toggle_no_mouse(self) -> None:
        wanted = bool(self.var_no_mouse.get())
        if self._running:
            self.var_no_mouse.set(self.config.no_mouse_mode)
            messagebox.showwarning(NO_MOUSE_LABEL, "Hãy dừng lọc Túi B trước khi đổi chế độ.", parent=self.root)
            return
        if wanted and not self.config.no_mouse_mode and not self._confirm_no_mouse():
            self.var_no_mouse.set(False)
            self._apply_no_mouse_ui()
            return
        self._apply_no_mouse_ui()
        self.sync_ui_to_config()
        if wanted:
            self._log(f"Đã bật {NO_MOUSE_LABEL}: bỏ 'Tự nhường chuột', không cần game ở tiền cảnh. "
                      "Hãy thử lần lượt: Rê ảo ô #1 → Thử sắp xếp ngầm → Thử chuyển ô.")
        else:
            self._log(f"Đã tắt {NO_MOUSE_LABEL}; quay về cách chạy cũ.")

    def _apply_no_mouse_ui(self) -> None:
        self.chk_yield.state(["disabled"] if self.var_no_mouse.get() else ["!disabled"])

    def _start_no_mouse_test(self, label: str, body: Callable[[], None], *, snap_first: bool = False) -> None:
        """Chạy một bước thử trong phiên hook + WGC riêng; không cần game ở tiền cảnh, không ẩn tool."""
        if self._running:
            messagebox.showwarning(NO_MOUSE_LABEL, "Hãy dừng lọc Túi B trước khi bấm nút thử.", parent=self.root)
            return
        if self._session_lock.locked():
            self._log(f"⚠ {label} Đang có một phiên Không chiếm chuột khác chạy; đợi nó xong rồi bấm lại.")
            return
        self._stop_event.clear()
        self._log(f"{label} Bắt đầu (không chiếm chuột, game không cần ở tiền cảnh)...")

        def worker() -> None:
            try:
                if snap_first and self._snap_game_for_arrange():
                    return
                with self._cursorless_session(label, verbose=True):
                    body()
            except Exception as exc:
                raise ValueError(f"{label} {exc}") from exc

        self._start_test_worker(worker, restore_window=False)

    def _test_no_mouse_sort(self) -> None:
        self.sync_ui_to_config()
        c = self.config
        if not (placed(c, "bag_grid_region") and placed(c, "sort_btn_point")):
            messagebox.showwarning("Thiếu cấu hình", "Hãy chọn Lưới Túi B và Nút Sắp xếp trước.")
            return
        if not self._confirm_no_mouse():
            return
        label = "[Thử sắp xếp ngầm]"

        def sort() -> None:
            _, client = self._game_geometry()
            self._check_coordinates(client, ["bag_grid_region", "sort_btn_point"])
            bag_reg = layout_grid(self, "bag")[0]
            style = self._cursorless.style
            hook = self._virtual_hook()
            before_usage = self._read_bag_usage(bag_reg)
            before_filled = self._count_filled_visible_slots(bag_reg, c.bag_rows, c.bag_cols)
            before = np.array(self._grab_region(bag_reg).convert("RGB"), dtype=np.int16)
            hook.trace_start()
            stats_before = hook.stats()
            # Đúng MỘT cú click ngầm; sau đó chỉ đọc lại lưới, không bao giờ bấm lại.
            self._do_click(*layout_point(self, layout.SORT, c.sort_btn_point))
            changed_cells, after_filled, waited = 0, before_filled, 0.0
            deadline = time.perf_counter() + SORT_CONFIRM_SECONDS
            while True:
                if self._stop_event.wait(SORT_CONFIRM_POLL):
                    hook.trace_stop()
                    return
                waited += SORT_CONFIRM_POLL
                after = np.array(self._grab_region(bag_reg).convert("RGB"), dtype=np.int16)
                changed_cells = self._grid_changed_cells(before, after, c.bag_rows, c.bag_cols)
                if changed_cells or time.perf_counter() >= deadline:
                    break
            after_filled = self._count_filled_visible_slots(bag_reg, c.bag_rows, c.bag_cols)
            after_usage = self._read_bag_usage(bag_reg)
            stats_after = hook.stats()
            trace = hook.trace_stop()
            seen = describe_messages(message_delta(stats_before.get("msgs"), stats_after.get("msgs")))
            if style == "send":
                seen += " (SendMessage đi thẳng vào game, không qua PeekMessage nên không được đếm)"
            changed = changed_cells > 0 or after_filled != before_filled
            verdict = (f"lưới ĐÃ đổi ({changed_cells} ô đổi) → game NHẬN click ngầm" if changed else
                       f"CHƯA xác nhận: lưới chưa đổi sau {waited:.2f}s (túi có thể đã gọn sẵn hoặc game phản hồi "
                       "chậm). Tool KHÔNG bấm lại; hãy để trống vài ô xen giữa các món rồi bấm Test một lần nữa")
            self._log_from_thread(
                f"{label} Một click '{CLICK_STYLE_LABELS[style]}': ô có đồ {before_filled} → {after_filled}, Dùng: "
                f"{before_usage} → {after_usage} → {verdict}. Game nhận thông điệp: {seen or 'không thấy'}."
            )
            self._log_trace(f"{label}", f"click_ngam_{style}", trace)

        self._start_no_mouse_test(label, self._with_layout(label, sort))

    @staticmethod
    def _grid_changed_cells(before: np.ndarray, after: np.ndarray, rows: int, cols: int) -> int:
        """Số ô lưới đổi hình. Sắp xếp chỉ dời vài món (số món giữ nguyên) nên chênh lệch trung bình cả lưới rất
        nhỏ (21/12: 2.9 dù đã sắp xếp); so từng ô mới thấy."""
        if before.shape != after.shape or rows <= 0 or cols <= 0:
            return rows * cols
        h, w = before.shape[:2]
        diff = np.abs(after.astype(np.int16) - before.astype(np.int16))
        changed = 0
        for r in range(rows):
            for col in range(cols):
                cell = diff[r * h // rows:(r + 1) * h // rows, col * w // cols:(col + 1) * w // cols]
                if cell.size and float(cell.mean()) >= GRID_CELL_CHANGE:
                    changed += 1
        return changed

    def _save_trace(self, name: str, trace: dict) -> Path:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        path = LOGS_DIR / f"trace_{name}_{datetime.datetime.now():%Y%m%d_%H%M%S}.json"
        path.write_text(json.dumps(trace, ensure_ascii=False, indent=1), encoding="utf-8")
        return path

    def _log_trace(self, label: str, name: str, trace: dict) -> None:
        """Ghi tóm tắt ghi vết vào nhật ký và bản đầy đủ vào logs/ để so chuột thật với click ngầm."""
        try:
            path = self._save_trace(name, trace)
        except OSError as exc:
            path = f"(không lưu được: {exc})"
        lines = format_trace(trace)
        self._log_from_thread(f"{label} {lines[0]} → {path}")
        for line in lines[1:]:
            self._log_from_thread(f"{label}{line}")

    def _record_real_mouse(self) -> None:
        """Ghi lại game nhận gì khi người dùng bấm Sắp xếp bằng chuột THẬT, để so với click ngầm."""
        self.sync_ui_to_config()
        c = self.config
        if self._running:
            messagebox.showwarning(NO_MOUSE_LABEL, "Hãy dừng lọc Túi B trước khi ghi.", parent=self.root)
            return
        if not self._confirm_no_mouse():
            return
        label = "[Ghi chuột thật]"
        self._stop_event.clear()
        target = ""
        if c.sort_btn_point:
            try:
                target = f" Nút Sắp xếp ở {self._pt(c.sort_btn_point)} px màn hình."
            except ValueError:
                target = ""
        self._log(f"{label} Trong {REAL_MOUSE_RECORD_SECONDS:g} giây tới, hãy bấm nút Sắp xếp trong game bằng chuột "
                  f"thật đúng 1 lần (bấm vào game trước nếu cần).{target} Hook chỉ ghi, không giả gì.")

        def worker() -> None:
            hook = None
            locked = False
            try:
                hwnd, client = self._game_geometry()
                self._check_game_window(hwnd)
                if not self._session_lock.acquire(blocking=False):
                    raise ValueError("Đang có một phiên Không chiếm chuột khác chạy; hãy đợi nó xong.")
                locked = True
                hook = self._virtual_hook()
                hook.attach(hwnd)
                hook.set_target(hwnd)
                hook.trace_start()
                self._log_from_thread(f"{label} Đang ghi HWND={hwnd} client={client} px...")
                self._stop_event.wait(REAL_MOUSE_RECORD_SECONDS)
                trace = hook.trace_stop()
                self._log_trace(label, "chuot_that", trace)
                self._log_from_thread(f"{label} Xong. Hãy bấm 'Thử sắp xếp ngầm' để có ghi vết click ngầm so sánh.")
            except Exception as exc:
                self._log_from_thread(f"⚠ {label} {exc}")
            finally:
                if hook is not None:
                    hook.detach(f"Xong {label}")
                if locked:
                    self._session_lock.release()

        threading.Thread(target=worker, daemon=True).start()

    def _test_no_mouse_move(self) -> None:
        self.sync_ui_to_config()
        c = self.config
        if not (placed(c, "bag_grid_region") and placed(c, "keep_grid_region")) or c.keep_move_mode == "leave":
            messagebox.showwarning("Thiếu cấu hình", "Hãy chọn Lưới Túi B, Lưới Túi Đế Vương và kiểu cất 'Kéo' hoặc 'Click'.")
            return
        if not self._confirm_no_mouse():
            return
        if not messagebox.askokcancel(
            "Thử chuyển ô",
            "Tool sẽ chuột phải ở dòng 'Dùng' (tắt chế độ Hủy nếu còn), rồi chuyển món ở ô #1 Túi B sang ô trống "
            f"đầu tiên đang hiện của Túi Đế Vương ({MOVE_KEY_TO_LABEL.get(c.keep_move_mode, c.keep_move_mode)}), "
            "hoàn toàn bằng thao tác ngầm. Không hủy, không mua.\n\nNếu chuyển không được, tool dừng, lưu ảnh và "
            "không thử bấm thêm. Tiếp tục?",
            icon="warning", default="cancel", parent=self.root,
        ):
            return
        label = "[Thử chuyển ô]"

        def move() -> None:
            _, client = self._game_geometry()
            self._check_coordinates(client, ["bag_grid_region", "keep_grid_region"])
            _bag_reg, bag_slots = layout_grid(self, "bag")
            keep_reg, keep_slots = layout_grid(self, "keep")
            sx, sy = bag_slots[0]
            if self._is_slot_empty_fast(sx, sy):
                self._log_from_thread(f"{label} Ô #1 Túi B {(sx, sy)} px đang trống; hãy đặt một món vào ô #1 rồi thử lại.")
                return
            if self._being_destroyed_cells([(sx, sy)]):
                self._log_from_thread(f"{label} Ô #1 Túi B đang là ô tạm 'Đang tiêu hủy', không phải món; chờ vài giây rồi thử lại.")
                return
            target = next((i for i, (x, y) in enumerate(keep_slots) if self._is_slot_empty_fast(x, y)), None)
            if target is None:
                self._log_from_thread(f"{label} Trang Túi Đế Vương đang hiện không còn ô trống; không chuyển.")
                return
            kx, ky = keep_slots[target]
            self._log_from_thread(f"{label} Chuyển ô #1 {(sx, sy)} px → Đế Vương ô #{target + 1} {(kx, ky)} px.")
            self._exit_destroy_mode(force=True)
            src_empty, dst_empty = self._move_to_keep(sx, sy, kx, ky, keep_reg, no_mouse=True)
            if src_empty and not dst_empty:
                self._log_from_thread(f"{label} THÀNH CÔNG: ô #1 đã trống, Đế Vương ô #{target + 1} đã có đồ.")
                return
            self._save_move_fail_snapshot(1, target + 1, src_empty, dst_empty)
            self._log_from_thread(f"⚠ {label} CHƯA chuyển được (ô nguồn {'trống' if src_empty else 'còn đồ'}, "
                                  f"ô đích {'trống' if dst_empty else 'có đồ'}). Lúc chạy F7 trường hợp này sẽ DỪNG "
                                  f"KHẨN CẤP, không hủy.{NO_MOUSE_DIALOG_HINT}")

        self._start_no_mouse_test(label, self._with_layout(label, move))

    def _start_test_worker(self, target, *, restore_window: bool) -> None:
        def fail(message: str) -> None:
            if restore_window:
                self.root.deiconify()
            self._coordinate_warning(message)

        def run() -> None:
            try:
                enable_thread_dpi_awareness()
                target()
            except Exception as exc:
                self.root.after(0, fail, str(exc))

        threading.Thread(target=run, daemon=True).start()

    def _perform_buy_batch(self, *, confirm: bool = True) -> None:
        with ExitStack() as stack:  # Gỡ hook ô SL khi xong, khi lỗi và khi bị dừng.
            self._buy_batch_steps(stack, confirm=confirm)

    def _buy_batch_steps(self, stack: ExitStack, *, confirm: bool) -> None:
        """Mở món, nhập SL rồi bấm Mua. Chỉ bấm Mua khi đọc lại ô SL đúng TOÀN BỘ số; sai/không rõ thì dừng.

        confirm=False: chỉ nhập và đọc lại SL, KHÔNG bấm Mua (để thử an toàn, không tiêu tiền).
        """
        if NO_BUY_FORCED and confirm:
            raise ValueError("Bản thử này khóa mua thật. Chưa bấm gì. Hãy dùng 'Thử nhập SL • Không mua'.")
        if os.getenv("TNGH_QTY_DIAG") == "1" and confirm:
            raise ValueError("Chế độ chẩn đoán chỉ cho Thử nhập SL • Không mua.")
        c = self.config
        if not placed(c, "buy_qty_point"):
            raise ValueError("Chưa chọn 'Ô Số lượng (popup)': tool không kiểm được số lượng nên KHÔNG mua. "
                             "Hãy chọn Ô Số lượng rồi chạy lại.")
        qty = int(c.buy_qty_value)
        if qty < 1:
            raise ValueError(f"SL mua {qty} không hợp lệ; KHÔNG mua.")
        reader = source = None
        located = layout_on(c)  # Ô SL, nút Mua lấy từ khung trong game thay cho vị trí đã lưu.
        if located and not c.frida_text_mode:
            raise ValueError("Tự tìm nút bằng Frida cần bật 'Đọc tooltip bằng Frida'. Chưa bấm Mua.")
        if c.frida_text_mode:
            problem = self._frida_text_problem or self._frida_guard_problem()
            reader = self._text_reader
            if problem or not reader.pid:
                raise ValueError(f"[SL Frida] {problem or 'Thiếu PID'}. Chưa bấm Mua.")
            hwnd = self._game_geometry()[0]
            pid = reader.pid
            try:
                digest = supported_build(pid)
            except Exception as exc:
                why = "Windows chặn quyền kiểm tra tệp game" if denied_error(exc) else exc
                raise ValueError(f"[SL Frida PID={pid}] {why}. Chưa bấm Mua. Muốn đọc SL bằng OCR thì bỏ tick "
                                 "'Đọc tooltip bằng Frida'.") from exc
        else:
            self._log_from_thread("[SL] Nguồn đọc: OCR. Lý do: đã tắt 'Đọc tooltip bằng Frida'.")

        def guard():
            problem = self._frida_guard_problem()
            if (problem or reader is not self._text_reader or reader.pid != pid
                    or self._game_geometry()[0] != hwnd
                    or not located and self._pt(c.buy_qty_point) != (qx, qy)):
                raise ValueError(f"[SL Frida PID={pid}] {problem or 'Đổi nguồn hoặc ô SL'}. Chưa bấm Mua.")

        def check_target():
            guard()
            if self._cursorless is None and not c.background_mode:
                hit = win32gui.WindowFromPoint((qx, qy))
                foreground = win32gui.GetForegroundWindow()
                detail = f"PID={pid} HWND={hwnd}, SL=({qx},{qy}), tiền cảnh={foreground}, tại điểm={hit}"
                if foreground != hwnd:
                    raise ValueError(f"Game mất tiền cảnh ({detail}). Chưa bấm Mua.")
                if not hit or not (hit == hwnd or win32gui.IsChild(hwnd, hit) and window_pid(hit) == pid):
                    raise ValueError(f"Ô SL bị che ({detail}). Chưa bấm Mua.")
                if not confirm:
                    scale = self._dpi_scale()
                    w, h = scale_length(120, scale), scale_length(28, scale)
                    problem = foreground_region_problem(hwnd, (qx - w // 2, qy - h // 2, w, h))
                    if problem:
                        raise ValueError(f"{problem} ({detail}). Chưa bấm Mua.")
                    self._log_from_thread(f"[Test SL] {detail}")

        def frida(action, *args, **kwargs):
            """Chạy một bước của bộ đọc ô SL; mọi lỗi đều dừng, không chuyển sang OCR."""
            try:
                return action(*args, **kwargs)
            except Exception as exc:
                why = str(exc).rstrip(".")
                raise ValueError(f"[SL Frida PID={pid}] {why}. Chưa bấm Mua.") from exc

        def read_field(expected, phase, **kwargs):
            check_target()
            got = frida(source.expect, expected, self._qty_wait, **kwargs)
            guard()
            self._log_from_thread(f"[SL Frida PID={pid}] {phase}: đọc {got.values}, mẫu {got.seq}, "
                                  f"tiêu điểm={'có' if got.focus else 'không'}.")

        popup_only = os.getenv("TNGH_QTY_DIAG") == "1" and reader is not None
        if os.getenv("TNGH_POPUP_ONLY") == "1" and (not popup_only or qty != 100 or confirm):
            raise ValueError("Bản thử chỉ cho phép Frida, SL 100 và Không mua.")
        buy_pt = None if popup_only else self._get_current_buy_point()
        if c.buy_toggle_j and not popup_only:
            self._do_press_vk(ord("J"))
            time.sleep(0.65)
        if buy_pt:
            self._do_click(*(frida(lambda: layout_point(self, self._current_shop_target(), None)) if located
                             else self._pt(buy_pt)))
            time.sleep(0.35)
        if not located:
            qx, qy = self._pt(c.buy_qty_point)
        if reader is not None:
            if not located:
                check_target()
            source = frida(stack.enter_context, frida(reader.quantity_reader, hwnd, digest))
            center = frida(source.locate, self._qty_wait)
            if located:
                qx, qy = frida(layout_point, self, layout.QUANTITY, None)
            if located and not source.contains((qx, qy)):
                raise ValueError(f"[SL Frida PID={pid}] Hai cách tìm ô SL không khớp: ({qx}, {qy}) nằm ngoài ô đang đọc "
                                 f"(tâm {center} px trong vùng game). Chưa bấm Mua.")
            elif not source.contains((qx, qy)):
                raise ValueError(f"[SL Frida PID={pid}] Điểm Ô Số lượng đã chọn nằm ngoài ô thật (tâm {center} px "
                                 "trong vùng game). Hãy chọn lại 'Ô Số lượng (popup)'. Chưa bấm Mua.")
            self._log_from_thread(f"[SL Frida PID={pid}] Nguồn đọc: CDlgQshopCheckSingle/Edt_InputNum, "
                                  f"tâm {center} px trong vùng game.")
            check_target()
        self._do_click(qx, qy)
        time.sleep(0.15)
        # 1) Xóa sạch giá trị cũ (game điền sẵn 1), 2) đọc lại phải TRỐNG, 3) mới gõ SL, 4) đọc lại đúng toàn bộ SL.
        start = time.monotonic()
        self._qty_wait(0)
        if reader is not None:
            read_field(None, "trước khi xóa")
            check_target()
            self._do_clear_number()
            self._qty_wait(0.2)
            read_field("", "kiểm trống")
        elif self._cursorless is not None:
            quick_pairs = 2
            self._do_clear_number(pairs=quick_pairs)
            self._qty_wait(0.2)
            if self._qty_box_numbers(qx, qy):
                self._qty_wait(0)
                self._do_clear_number(pairs=CLEAR_KEYS - quick_pairs)
                self._qty_wait(0.2)
                self._verify_qty_empty(qx, qy)
        else:
            self._do_clear_number()
            self._qty_wait(0.2)
            self._verify_qty_empty(qx, qy)
        cleared = time.monotonic()
        self._qty_wait(0)
        if reader is not None:
            check_target()
        self._do_type_digits(str(qty))
        self._qty_wait(0.15)
        typed = time.monotonic()
        if reader is not None:
            read_field(str(qty), "sau khi nhập")
        else:
            first = self._qty_box_numbers(qx, qy, expected=qty)
            if not first:
                first = self._retype_empty_qty(qx, qy, qty)
            self._verify_buy_qty(qx, qy, qty, first=first)
        checked = time.monotonic()
        self._log_from_thread(f"[SL] Xóa và kiểm trống {(cleared-start)*1000:.0f} ms, "
                              f"gõ và chờ {(typed-cleared)*1000:.0f} ms, "
                              f"kiểm số (kể cả thử lại) {(checked-typed)*1000:.0f} ms.")
        if not confirm:
            origin = "Frida" if source is not None else "OCR"
            if located:
                spot = frida(layout_point, self, layout.CONFIRM, None)
                self._located = ()  # Chỉ ghi lại vị trí, không để dành cho cú bấm nào.
                self._log_from_thread(f"[Vị trí] Tìm thấy {layout.CONFIRM} bằng Frida, tâm {tuple(spot)} px, không bị "
                                      "che. KHÔNG bấm.")
            self._log_from_thread(f"[Test nhập SL] Nguồn {origin}: ô số lượng đọc lại đúng {qty}. KHÔNG bấm Mua; "
                                  "hãy tự đóng hộp mua trong game (nút X/Hủy).")
            return
        if c.buy_confirm_point or located:
            self._qty_wait(0)
            cfx, cfy = (frida(layout_point, self, layout.CONFIRM, None) if located
                        else self._pt(c.buy_confirm_point))
            if reader is not None:
                read_field(str(qty), "ngay trước khi bấm Mua", settle=0)
                check_target()
            self._do_click(cfx, cfy)
            time.sleep(0.45)
        if c.buy_toggle_j:
            time.sleep(0.45)
            self._do_press_vk(ord("J"))
            time.sleep(0.50)

    @staticmethod
    def _qty_reading_ok(lines: list[str], qty: int) -> tuple[bool, list[str]]:
        """Ô SL chỉ được có đúng một số và số đó phải bằng qty (không chấp nhận '1100' hay '100 1100')."""
        numbers = re.findall(r"\d+", " ".join(lines))
        return numbers == [str(int(qty))], numbers

    def _qty_box_numbers(self, qx: int, qy: int, *, expected: int | None = None,
                         allow_total: bool = True) -> list[str]:
        _, (cx, cy, cw, ch) = self._game_geometry()
        scale = self._dpi_scale()
        w, h = scale_length(120, scale), scale_length(28, scale)
        x, y = qx - w // 2, qy - h // 2
        region = (x, y, w, h)
        error = f"Ô số lượng đọc không rõ (vùng {region}, ×{scale:.2f}). Chưa bấm Mua."
        phase = "kiểm trống" if expected is None else f"đọc lại {expected}"
        def reject(reason: str) -> ValueError:
            return ValueError(f"{error} [{phase}] {reason}")

        if x < cx or y < cy or x + w > cx + cw or y + h > cy + ch:
            raise reject("Vùng ngoài client.")
        attempts = 2 if allow_total else 4
        for attempt in range(attempts):
            raw = self._grab_region(region)
            if not isinstance(raw, Image.Image) or raw.size != (w, h):
                raise reject("Thiếu ảnh hoặc sai kích thước.")
            if os.getenv("TNGH_QTY_DIAG") == "1":
                path = LOGS_DIR / f"qty_{time.time_ns()}.png"
                LOGS_DIR.mkdir(parents=True, exist_ok=True)
                raw.save(path)
                self._log_from_thread(f"[SL] {phase}, khung {attempt + 1}: {path.name}")
            image = raw.resize((120, 28), Image.Resampling.BILINEAR)
            gray = np.asarray(image.convert("L"))
            # 22/12 13:53: cả vùng có đuôi chữ "lượng" và hai nút tăng/giảm.
            # Tìm hai viền dọc sáng hơn nền ô, kiểm tra cụm nút bên phải.
            profile = np.median(gray[6:22], axis=0)
            left = max(range(28, 37), key=lambda i: (
                profile[i] - profile[i + 2] + profile[i + 60] - profile[i + 58]
            ))
            right = left + 60
            if not 16 <= profile[left] <= 60 or profile[left - 6] < 15 or not 16 <= profile[right] <= 60:
                raise reject(f"Viền ô {left}/{right}: {profile[left]}, {profile[left-6]}, {profile[right]}.")
            up = gray[3:11, right+6:right+17].max()
            down = gray[18:24, right+6:right+17].max()
            if up < 120 or down < 100:
                raise reject(f"Nút tăng/giảm: {up}/{down}.")
            field = image.crop((left+1, 2, right, 26))
            pixels = np.asarray(field.convert("L"))
            # Chỉ nền tối có chuyển sắc mới là trống. Ảnh mất dữ liệu
            # (đen phẳng), OCR không trả chữ và vệt nháy đều chưa đủ.
            if pixels.max() <= 40:
                top, bottom = np.median(pixels[4:8]), np.median(pixels[16:20])
                if 0 < top < bottom <= 24 and bottom - top >= 2:
                    self._log_from_thread(f"[SL] Vùng {region}, ×{scale:.2f}, nền ô trống.")
                    return []
                raise reject(f"Nền không rõ: {top}/{bottom}.")
            ink = np.flatnonzero(pixels.max(axis=0) > 40)
            if ink[-1] - ink[0] < 3:
                # Có thể là dấu nháy hoặc số 1. Không xóa nét khỏi ảnh.
                if attempt + 1 < attempts:
                    self._qty_wait(0.25 if not allow_total else 0.35)
                    continue
                raise reject("Nét quá hẹp.")
            lines, _, _ = self.ocr.recognize_image(field, upscale=2.5, invert=True)
            self._log_from_thread(f"[SL] Vùng {region}, ×{scale:.2f}, OCR={lines!r}.")
            value = lines[0].strip() if lines and len(lines) == 1 and isinstance(lines[0], str) else ""
            # 22/12: con trỏ nháy sau số ('100|') không ảnh hưởng Mua. Nét cuối chỉ được bỏ khi hình dạng chắc là con trỏ
            # (vạch mảnh kéo dài dưới chân chữ số); không chắc (có thể là chữ số 1, VD '1001') mới đối chiếu dòng
            # tổng Nguyên Bảo. Phần số phải đúng bằng SL đặt ('10|' khi đặt 100 vẫn dừng).
            bar = re.fullmatch(rf"({expected})([|Il1!])", value) if expected is not None else None
            if bar:
                # OCR trả chữ số '1' ở cuối: có thể là con trỏ, nhưng cũng có thể ô là '1001' và OCR bỏ sót con trỏ
                # đứng sau → không tin hình dạng nét cuối, chỉ đối chiếu dòng tổng.
                drop = self._trailing_caret_drop(pixels) if bar.group(2) != "1" else None
                if drop is not None:
                    self._log_from_thread(f"[SL] Nét '{bar.group(2)}' cuối là con trỏ (vạch mảnh dài hơn chân chữ số "
                                          f"{drop} px) → đọc là {expected}.")
                    return [str(expected)]
                if not allow_total:
                    raise reject("Nét cuối không rõ, không dùng tổng để xác nhận SL.")
                note = self._qty_total_confirms(qx, qy, expected)
                if note.startswith("OK"):
                    self._log_from_thread(f"[SL] Nét '{bar.group(2)}' cuối chưa chắc là con trỏ; {note}. "
                                          f"Tính là một lần đọc đúng {expected}.")
                    return [str(expected)]
                raise reject(f"Nét '{bar.group(2)}' cuối không chắc là con trỏ (có thể là chữ số): {lines!r}. {note}.")
            if not re.fullmatch(r"[0-9]+", value):
                raise reject(f"OCR không phải một số duy nhất: {lines!r}.")
            return [value]
        raise reject("Hết lượt đọc.")

    @staticmethod
    def _trailing_caret_drop(pixels) -> Optional[int]:
        """Nét cuối của ô SL là con trỏ nếu là vạch mảnh (≤ 3 cột) đứng riêng sau các chữ số và kéo dài XUỐNG dưới
        chân chữ số ít nhất 4 px (ảnh 22/12 17:40: chữ số cao 11 px, con trỏ 19 px). Chữ số 1 cao bằng các chữ số
        khác nên không qua được. Trả số px con trỏ dài hơn chân chữ số, None nếu không chắc."""
        ink = np.asarray(pixels) > 60
        cols = np.flatnonzero(ink.any(axis=0))
        if cols.size == 0:
            return None
        runs = np.split(cols, np.flatnonzero(np.diff(cols) > 1) + 1)
        if len(runs) < 2 or len(runs[-1]) > 3:
            return None

        def rows(run):
            r = np.flatnonzero(ink[:, run[0]:run[-1] + 1].any(axis=1))
            return r[0], r[-1]

        top, bottom = rows(runs[-1])
        spans = [rows(run) for run in runs[:-1]]
        digits_top, digits_bottom = min(t for t, _ in spans), max(b for _, b in spans)
        drop = int(bottom - digits_bottom)
        if drop >= 4 and top <= digits_bottom and bottom - top >= digits_bottom - digits_top + 4:
            return drop
        return None

    @staticmethod
    def _qty_total_unambiguous(total: int, qty: int) -> bool:
        """Tổng 'Nguyên Bảo' chỉ khớp ô đúng qty, không khớp nếu sau qty còn một chữ số bị con trỏ che (qty×10+d)."""
        return total > 0 and total % qty == 0 and all(total % (qty * 10 + d) for d in range(10))

    def _qty_total_value(self, qx: int, qy: int) -> Optional[int]:
        """Số trên dòng 'Nguyên Bảo: <tổng>' ngay dưới ô SL của hộp Mua thương thành (tổng tiền lần mua, KHÔNG phải
        số dư). None nếu không đọc ra đúng một số."""
        _, (cx, cy, cw, ch) = self._game_geometry()
        scale = self._dpi_scale()
        region = (qx + scale_length(20, scale), qy + scale_length(24, scale), scale_length(70, scale),
                  scale_length(18, scale))
        x, y, w, h = region
        if x < cx or y < cy or x + w > cx + cw or y + h > cy + ch:
            return None
        raw = self._grab_region(region)
        if not isinstance(raw, Image.Image) or raw.size != (w, h):
            return None
        lines, _, _ = self.ocr.recognize_image(raw, upscale=2.5, invert=True)
        self._log_from_thread(f"[SL] Dòng Nguyên Bảo vùng {region}: OCR={lines!r}.")
        value = lines[0].strip() if lines and len(lines) == 1 and isinstance(lines[0], str) else ""
        return int(value) if re.fullmatch(r"[0-9]{1,9}", value) else None

    def _qty_total_confirms(self, qx: int, qy: int, qty: int) -> str:
        """Đọc dòng tổng Nguyên Bảo hai khung riêng. Trả 'OK ...' khi hai lần giống nhau và chỉ khớp đúng qty."""
        first = self._qty_total_value(qx, qy)
        self._qty_wait(0.12)
        second = self._qty_total_value(qx, qy)
        if first is None or second != first:
            return f"Dòng Nguyên Bảo đọc {first!r}/{second!r}: không xác nhận được"
        if not self._qty_total_unambiguous(first, qty):
            return f"Dòng Nguyên Bảo {first} không chắc ứng với đúng {qty} món: không xác nhận được"
        return f"OK: dòng Nguyên Bảo {first} (2 lần) = {first // qty} × {qty}"

    def _qty_wait(self, seconds: float) -> None:
        if self._stop_event.wait(seconds):
            raise ValueError("Đã dừng khi đang nhập số lượng; chưa bấm Mua.")

    def _retype_empty_qty(self, qx: int, qy: int, qty: int) -> list[str]:
        """Ô vẫn trống sau khi gõ phím số (21/12 22:54: game nhận 19 WM_KEYDOWN nhưng chỉ 8 WM_CHAR của Backspace,
        ba phím số không ra ký tự). Chờ thêm phòng game lag; vẫn trống thì chọn lại ô, xóa, xác nhận trống rồi gõ
        lại bằng ký tự. Không bao giờ gõ nối khi ô đã có số; Mua chỉ được bấm sau hai lần đọc đúng."""
        prefix = LOG_PREFIX if self._cursorless is not None else "[Mua]"
        if self._stop_event.wait(0.6):
            raise ValueError(f"{prefix} Đã dừng khi đang nhập số lượng; chưa bấm Mua.")
        numbers = self._qty_box_numbers(qx, qy, expected=qty)
        if numbers:
            return numbers
        self._log_from_thread(f"{prefix} Ô số lượng vẫn trống sau khi gõ phím số {qty}: game nhận phím nhưng "
                              "không ra chữ số. Chọn lại ô, xóa rồi gõ lại bằng ký tự (WM_CHAR).")
        self._qty_wait(0)
        self._do_click(qx, qy)
        self._qty_wait(0.15)
        self._do_clear_number()
        self._qty_wait(0.2)
        self._verify_qty_empty(qx, qy)
        self._qty_wait(0)
        self._do_type_chars(str(qty))
        self._qty_wait(0.25)
        return self._qty_box_numbers(qx, qy, expected=qty)

    def _verify_qty_empty(self, qx: int, qy: int) -> None:
        """Sau khi xóa, ô SL phải trống. Còn số (xóa không được hoặc game tự điền lại) thì dừng, không gõ nối thêm."""
        numbers = self._qty_box_numbers(qx, qy)
        if numbers:
            raise ValueError(
                f"{LOG_PREFIX if self._cursorless is not None else '[Mua]'} Đã xóa ô số lượng nhưng vẫn đọc được "
                f"{numbers} (xóa không được hoặc game tự điền lại). Không gõ thêm để tránh nối số, chưa bấm Mua, đã "
                "dừng. Hãy đóng hộp mua trong game rồi bấm 'Thử nhập SL • Không mua' để thử lại."
            )

    def _purchase_problem(self) -> str:
        """Lý do phải mua theo cách cũ (không tự phục hồi); rỗng nếu đủ điều kiện."""
        c = self.config
        if not (c.no_mouse_mode is True and c.frida_text_mode is True and layout_on(c)) or self._cursorless is None:
            return "cần bật Không chiếm chuột, Đọc tooltip bằng Frida và Tự tìm nút bằng Frida"
        return "" if isinstance(self._layout, layout.LayoutReader) else "bộ tìm khung chưa mở"

    def _new_purchase(self, usage, target=None) -> Purchase:
        """target: chỉ cần khi mua; để trống thì chỉ dùng được close_leftover()."""
        hwnd, reader = self._game_geometry()[0], self._text_reader

        def open_quantity():
            if problem := self._frida_guard_problem():
                raise layout.StopProbe(problem)
            return reader.quantity_reader(hwnd, supported_build(reader.pid), max_misses=MISSES)

        def open_shop() -> None:
            self._shop_key = True
            self._do_press_vk(ord("J"))

        return Purchase(self._layout, self._cursorless, open_quantity, target or layout.shop_buy(1), self.config.buy_qty_value,
                        usage=usage, stopped=self._stop_event.wait, mouse_away=self._wait_real_cursor_off_game,
                        log=self._log_from_thread, diagnose=self._input_diagnosis,
                        open_shop=open_shop if self.config.buy_toggle_j else None, clock=time.monotonic)

    def _buy_recovering(self, usage, *, confirm: bool = True) -> Optional[tuple[int, int]]:
        """Mua một đợt bằng mua_hang: tự làm lại khi trục trặc trước lúc bấm Mua, chờ 'Dùng' tăng đúng số. 'Dùng' sau khi mua."""
        self._guard_scan_only("mua")
        if confirm and (NO_BUY_FORCED or os.getenv("TNGH_QTY_DIAG") == "1"):
            raise ValueError("Bản này khóa mua thật. Chưa bấm gì. Hãy dùng 'Thử nhập SL • Không mua'.")
        if int(self.config.buy_qty_value) < 1:
            raise ValueError(f"SL mua {self.config.buy_qty_value} không hợp lệ; KHÔNG mua.")
        self._shop_key = False
        try:
            return self._new_purchase(usage, self._current_shop_target()).buy(confirm=confirm)
        finally:
            self._last_hover_pt = self._cursorless.last_point or self._last_hover_pt
            if self._shop_key and not self._stop_event.is_set():
                self._do_press_vk(ord("J"))  # Tool đã mở Shop J thì đóng lại.
                self._stop_event.wait(0.5)

    def _buy_and_wait_for_items(self, bag_reg, prev_filled: int, timeout: float = 15.0) -> Optional[int]:
        """Mua MỘT đợt và chờ đồ về túi. Không tự mua lại: chưa thấy đồ về thì trả số ô hiện có để vòng ngoài dừng."""
        c = self.config
        self._exit_destroy_mode()
        self._perform_buy_batch()
        deadline = time.perf_counter() + timeout
        # Đợi ít nhất 0.8s trước khi bắt đầu kiểm tra
        if self._stop_event.wait(0.8):
            return None
        while time.perf_counter() < deadline:
            if self._stop_event.is_set():
                return None
            filled_after = self._count_filled_visible_slots(bag_reg, c.bag_rows, c.bag_cols)
            if filled_after > prev_filled:
                # Đợi thêm 0.4s để các ô còn lại load xong hẳn
                if self._stop_event.wait(0.4):
                    return None
                return self._count_filled_visible_slots(bag_reg, c.bag_rows, c.bag_cols)
            if self._stop_event.wait(0.5):
                return None
        self.root.after(0, lambda: self._log(
            f"⚠ Chưa thấy đồ về túi sau {timeout:g}s. KHÔNG tự mua lại vì chưa rõ lần mua vừa rồi có thành công "
            "không; hãy kiểm tra túi/KNB trong game."))
        return self._count_filled_visible_slots(bag_reg, c.bag_rows, c.bag_cols)

    def _verify_buy_qty(self, qx: int, qy: int, qty: int, *, first: list[str] | None = None) -> None:
        """Chỉ cho bấm Mua khi HAI lần đọc ô số lượng (hai khung hình riêng) đều đúng toàn bộ số."""
        for attempt in (1, 2):
            read = first if attempt == 1 and first is not None else self._qty_box_numbers(qx, qy, expected=qty)
            ok, numbers = self._qty_reading_ok([" ".join(read)], qty)
            if not ok:
                hint = ("" if numbers or attempt != 1 else " Đã gõ lại bằng ký tự mà ô vẫn trống: game không nhận số. Kiểm tra bộ "
                        "gõ/ngôn ngữ bàn phím của game (tắt Unikey/IME, chuyển về ENG) và phím Ctrl/Alt/Shift không "
                        "bị kẹt.")
                raise ValueError(
                    f"{LOG_PREFIX if self._cursorless is not None else '[Mua]'} Ô số lượng đọc lần {attempt} được "
                    f"{numbers or 'không có số'} thay vì đúng {qty}. Chưa bấm Mua, đã dừng.{hint} Hãy đóng hộp mua "
                    "trong game, kiểm tra Ô Số lượng rồi bấm 'Thử nhập SL • Không mua' để thử lại."
                )
            if attempt == 1:
                self._qty_wait(0.2)
        self._log_from_thread(f"{LOG_PREFIX if self._cursorless is not None else '[Mua]'} Ô số lượng đọc lại đúng "
                              f"{qty} (2 lần).")

    def _fast_destroy_slot(self, idx: int, sx: int, sy: int, lines: list[str], known: Optional[Known] = None) -> bool:
        """Hủy ô vừa đọc được `lines`, từng thao tác theo tín hiệu game. False: chưa hủy gì, cần đọc lại.
        known: món đọc từ bộ nhớ (lọc loạt)."""
        self._guard_scan_only("hủy món")
        problem = self._frida_guard_problem()
        if problem:
            raise Unsure(problem)
        self._input_window((sx, sy))
        try:
            return self._fast.destroy(idx, (sx, sy), lines, known)
        finally:
            self._last_hover_pt = self._cursorless.last_point or self._last_hover_pt

    def _exit_destroy_mode(self, force: bool = False) -> None:
        """
        Bấm chuột phải để tắt chế độ Hủy (con trỏ búa).
        force=True: bấm kể cả khi tool không nhớ là đang ở chế độ Hủy (VD: còn sót từ lần chạy trước).
        Khi force, chuột phải được bấm ở dòng 'Dùng: X/130' trên lưới Túi B, KHÔNG bấm đè lên trang bị
        (chuột phải lên trang bị khi không ở chế độ Hủy có thể làm nhân vật mặc đồ).
        """
        if not (self._destroy_mode_active or force):
            return
        if force and placed(self.config, "bag_grid_region"):
            rx, ry, _rw, _rh = layout_grid(self, "bag")[0]
            safe_x, safe_y = rx + self._px(40), ry - self._px(17)
            self._do_move(safe_x, safe_y)
            time.sleep(0.08)
        self._do_right_click()
        self._destroy_mode_active = False
        time.sleep(0.25 if force else 0.15)

    def _perform_destroy_slot(self, sx: int, sy: int) -> None:
        c = self.config
        assert placed(c, "destroy_btn_point")
        if c.destroy_order == "item_then_btn":
            self._do_click(*layout_cell(self, "bag", sx, sy))
            time.sleep(c.action_delay)
            self._do_click(*layout_point(self, layout.DESTROY, c.destroy_btn_point))
        else:
            if not self._destroy_mode_active:
                layout_cell(self, "bag", sx, sy)  # Ô sai thì dừng trước khi vào chế độ Hủy.
                self._do_click(*layout_point(self, layout.DESTROY, c.destroy_btn_point))
                self._destroy_mode_active = True
                time.sleep(c.action_delay)
            self._do_click(*layout_cell(self, "bag", sx, sy))

        time.sleep(max(0.11, c.action_delay))
        if c.destroy_confirm_point:
            dcx, dcy = self._pt(c.destroy_confirm_point)
            self._do_click(dcx, dcy)
            time.sleep(c.action_delay)
        elif c.destroy_press_enter:
            self._do_press_vk(win32con.VK_RETURN)
            time.sleep(max(0.08, c.action_delay))

    # ---------------- Auto Loop ----------------

    def _fast_problem(self) -> str:
        """Lý do phải hủy ở tốc độ cũ; rỗng nếu đủ điều kiện hủy theo tín hiệu game."""
        c = self.config
        if not c.fast_destroy:
            return "đã bỏ tick 'Hủy nhanh theo tín hiệu game'"
        if not (c.no_mouse_mode and c.frida_text_mode and layout_on(c)) or self._layout is None or self._cursorless is None:
            return "cần bật Không chiếm chuột, Đọc tooltip bằng Frida và Tự tìm nút bằng Frida"
        if c.destroy_order != "item_then_btn" or not c.destroy_press_enter or c.destroy_confirm_point:
            return "chỉ dùng được với cách hủy: bấm món, bấm nút Hủy, rồi Enter"
        return ""

    def _new_fast(self) -> Optional[FastDestroy]:
        problem = self._fast_problem()
        if problem:
            self._log_from_thread(f"[Tốc độ] Hủy ở tốc độ cũ (chờ cố định): {problem}.")
            return None
        self._log_from_thread("[Tốc độ] Hủy nhanh: mỗi thao tác chờ đúng tín hiệu của game (cầm đúng món, hộp hỏi hiện, "
                              "hộp hỏi đóng). Muốn tốc độ cũ thì bỏ tick 'Hủy nhanh theo tín hiệu game'.")
        def missed(what: str, before: dict) -> None:
            self._log_from_thread(f"⚠ [Tốc độ] {what}. {self._input_diagnosis(before)}")

        return FastDestroy(self._layout, self._cursorless, stopped=self._stop_event.wait,
                           mouse_away=self._wait_real_cursor_off_game, missed=missed, counts=self._message_counts,
                           clock=time.perf_counter)

    def _new_batch(self) -> Optional[Batch]:
        """Đọc bộ nhớ cho lần chạy này; None thì F7 rê từng món. Chỉ mở game bằng quyền đọc."""
        if not self.config.batch_filter:
            self._log_from_thread("[Lọc loạt] Tắt (đã bỏ tick): rê đọc từng món.")
            return None
        if not isinstance(self._fast, FastDestroy) or self.config.page_mode != "sort" or not placed(self.config, "sort_btn_point"):
            self._log_from_thread("[Lọc loạt] Không dùng: cần Hủy nhanh theo tín hiệu game và cách sang trang 'Bấm Sắp xếp dồn đồ'. "
                                  "Rê đọc từng món.")
            return None
        try:
            batch = Batch.open(self._layout.pid, self._layout.digest)
        except Exception as exc:
            self._log_from_thread(f"⚠ [Lọc loạt] Không đọc được bộ nhớ game ({exc}). Rê đọc từng món.")
            return None
        self._log_from_thread("[Lọc loạt] Đọc OPT cả lưới từ bộ nhớ (chỉ đọc), cất món đạt trước rồi hủy loạt món không đạt. Loại "
                              "món gặp lần đầu, kỹ năng chưa biết tên và mọi món đạt đều được rê để so với bảng thật.")
        return batch

    def _close_leftover_popup(self) -> None:
        """Bắt đầu F7: hộp Mua còn mở từ lần trước thì báo rõ rồi đóng, để phím và cú bấm sau đó không rơi vào nó."""
        if not self._purchase_problem():
            self._new_purchase(lambda: None).close_leftover()

    def _check_leftover(self) -> None:
        """Hộp hỏi hoặc món trên chuột còn sót từ trước: báo ngay, chưa rê gì. Hộp hỏi chặn rê chuột nên đọc sẽ hụt."""
        if self._layout is None:
            return
        found = leftover(self._layout.snapshot(), only_drop_box=not isinstance(self._fast, FastDestroy))
        if found:
            raise ValueError(f"trong game {found}. Tool chưa rê, chưa bấm gì. Nếu còn hộp hỏi thì bấm nút Hủy trong hộp đó "
                             "(trừ khi bạn đúng là muốn hủy món nó hỏi), món trên chuột thì đặt về túi, rồi chạy lại")

    def start_auto(self) -> None:
        if os.getenv("TNGH_QTY_DIAG") == "1":
            self._log("Chẩn đoán SL đã khóa F7. Chỉ dùng Thử nhập SL • Không mua.")
            return
        if self._running or (self._worker_thread and self._worker_thread.is_alive()):
            return
        self.sync_ui_to_config()
        c = self.config

        if not placed(c, "bag_grid_region"):
            messagebox.showwarning("Thiếu cấu hình", "Vui lòng chọn Lưới Túi B trước.")
            return
        if c.scan_only:
            self._start_scan_only()
            return
        self._log(f"[Chế độ] {run_mode_text(False, c.auto_buy_enabled, c.keep_move_mode)}.")
        if c.page_mode == "sort" and not placed(c, "sort_btn_point"):
            messagebox.showwarning("Thiếu cấu hình", "Đang chọn 'Bấm Sắp xếp dồn đồ' nhưng chưa chọn Nút Sắp xếp.")
            return
        if not placed(c, "destroy_btn_point"):
            messagebox.showwarning("Thiếu cấu hình", "Vui lòng chọn Nút Hủy bỏ trong Túi B trước.")
            return
        if c.keep_move_mode != "leave" and not placed(c, "keep_grid_region"):
            messagebox.showwarning("Thiếu cấu hình", "Vui lòng chọn Lưới Túi Đế Vương (hoặc đổi sang 'Giữ nguyên trong Túi B').")
            return
        if c.auto_buy_enabled and not self._get_current_buy_point():
            messagebox.showwarning("Thiếu cấu hình", "Đang bật Tự mua nhưng chưa thêm món nào vào Hàng đợi Thương Thành.")
            return
        if c.tooltip_mode == "fixed" and not c.tooltip_fixed_region:
            messagebox.showwarning("Thiếu cấu hình", "Hãy chọn Vùng Tooltip cố định trước.")
            return
        if problem := self._layout_start_problem():
            self._log(f"[Khung Frida] Không chạy: {problem}")
            messagebox.showwarning("Tự tìm nút bằng Frida", problem)
            return
        if c.no_mouse_mode and (problem := frida_problem() or wgc_problem()):
            self._log(f"{LOG_PREFIX} Không chạy: {problem}")
            messagebox.showerror("Chưa dùng được chế độ Không chiếm chuột", problem)
            return
        try:
            hwnd, client = self._game_geometry()
            self._log_start_geometry(hwnd, client)
            self._check_start_coordinates(client)
        except ValueError as exc:
            self._coordinate_warning(str(exc))
            return

        if self._on_before_start:
            self._on_before_start()

        self._running = True
        self._stop_event.clear()
        self._batch_count = 0
        self._scanned_count = 0
        self._kept_count = 0
        self._destroyed_count = 0
        self._empty_count = 0
        self._destroy_mode_active = False
        self._last_hover_pt = (0, 0)
        self._expected_mouse_pos = None
        bg = c.background_mode

        self.btn_start.configure(state=tk.DISABLED)
        self.btn_stop.configure(state=tk.NORMAL, bg="#c62f37")
        if c.no_mouse_mode:
            self.lbl_status.configure(text="ĐANG LỌC KHÔNG CHIẾM CHUỘT (rê ảo + click ngầm + WGC) | F8/ESC dừng",
                                      foreground="#15803d")
            self._log(f"=== BẮT ĐẦU AUTO TÚI B, {NO_MOUSE_LABEL} (HWND={hwnd}) ===")
        elif bg:
            self.lbl_status.configure(text=f"ĐANG LỌC NGẦM (KHÔNG chiếm chuột) | F8/ESC dừng", foreground="#15803d")
            self._log(f"=== BẮT ĐẦU AUTO LỌC NGẦM (HWND={hwnd}, KHÔNG chiếm chuột) ===")
        else:
            self.lbl_status.configure(text="ĐANG LỌC TÚI B... (Nhấn F8 hoặc ESC để dừng)", foreground="#15803d")
            self._log("=== BẮT ĐẦU AUTO MUA & LỌC TÚI B ===")
            self.root.iconify()
            bring_window_to_front(hwnd)

        self._worker_thread = threading.Thread(target=self._auto_loop, daemon=True)
        self._worker_thread.start()

    def stop_auto(self, reason: str = "Đã dừng bởi người dùng.", deiconify: bool = True) -> None:
        if not self._running:
            return
        self._stop_event.set()
        self._running = False
        if self._worker_thread is not None and self._worker_thread.is_alive() and threading.current_thread() is not self._worker_thread:
            self._worker_thread.join(timeout=0.45)
        self.btn_start.configure(state=tk.NORMAL)
        self.btn_stop.configure(state=tk.DISABLED, bg="#eee8e9")
        self.lbl_status.configure(text=f"Đã dừng: {reason}", foreground="#b91c1c")
        self._log(f"=== DỪNG: {reason} ===")
        if deiconify:
            try:
                self.root.deiconify()
            except Exception:
                pass

    # ---------------- Chỉ quét thử (Frida text vs OCR, không thao tác đồ) ----------------

    def _start_scan_only(self) -> None:
        c = self.config
        if c.tooltip_mode == "fixed" and not c.tooltip_fixed_region:
            messagebox.showwarning("Thiếu cấu hình", "Hãy chọn Vùng Tooltip cố định trước.")
            return
        if c.no_mouse_mode and (problem := frida_problem() or wgc_problem()):
            self._log(f"{LOG_PREFIX} Không chạy: {problem}")
            messagebox.showerror("Chưa dùng được chế độ Không chiếm chuột", problem)
            return
        try:
            hwnd, client = self._game_geometry()
            self._log_start_geometry(hwnd, client)
            self._check_coordinates(client, ["bag_grid_region"] + (
                ["tooltip_fixed_region"] if c.tooltip_mode == "fixed" else []))
        except ValueError as exc:
            self._coordinate_warning(str(exc))
            return
        if self._on_before_start:
            self._on_before_start()
        self._running = True
        self._stop_event.clear()
        self._scanned_count = self._kept_count = self._destroyed_count = self._empty_count = 0
        self._last_hover_pt = (0, 0)
        self._expected_mouse_pos = None
        self.btn_start.configure(state=tk.DISABLED)
        self.btn_stop.configure(state=tk.NORMAL, bg="#c62f37")
        self.lbl_status.configure(text="ĐANG QUÉT THỬ (không hủy/mua/chuyển) | F8/ESC dừng", foreground="#1d4ed8")
        mode = NO_MOUSE_LABEL if c.no_mouse_mode else "ngầm" if c.background_mode else "chuột thật"
        self._log(f"=== BẮT ĐẦU QUÉT THỬ TÚI B ({mode}, HWND={hwnd}): chỉ rê và đọc, KHÔNG hủy/mua/chuyển. "
                  f"Frida text={'bật' if c.frida_text_mode else 'tắt'}, so sánh OCR={'bật' if c.frida_text_compare else 'tắt'} ===")
        if not (c.no_mouse_mode or c.background_mode):
            self.root.iconify()
            bring_window_to_front(hwnd)
        frida_only = c.frida_text_mode and not c.frida_text_compare
        if frida_only:
            self._log("[Quét thử] Chế độ Frida độc lập: không tải và không gọi OCR; chờ theo tín hiệu tooltip của đúng ô.")
        target = self._frida_only_loop if frida_only else self._scan_only_loop
        self._worker_thread = threading.Thread(target=target, daemon=True)
        self._worker_thread.start()

    def _scan_only_loop(self) -> None:
        session = ExitStack()
        summary = {"ô có đồ": 0, "dự kiến giữ": 0, "dự kiến hủy": 0, "lệch → giữ": 0, "thiếu dữ liệu": 0,
                   "Frida bắt được": 0, "ô trống": 0}
        empty_slots: list[int] = []
        try:
            enable_thread_dpi_awareness()
            self.ocr.ensure_loaded()
            c = self.config
            label = "[Quét thử]"
            if c.no_mouse_mode:
                session.enter_context(self._cursorless_session(label))
            elif not self._use_bg() and self._stop_event.wait(0.3):
                return
            if c.frida_text_mode:
                session.enter_context(self._frida_text_session(label))
                if not self._frida_text_active:
                    self._log_from_thread(f"{label} Frida text không gắn được: chỉ có OCR (xem dòng lỗi phía trên).")
            report = LOGS_DIR / f"quet_thu_{datetime.datetime.now():%Y%m%d_%H%M%S}.jsonl"
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            self._log_from_thread(f"{label} Ghi chi tiết từng ô vào {report}")
            bag_reg, slots = layout_grid(self, "bag")
            self._check_leftover()
            empty_map = self._scan_only_empty_map(bag_reg, slots)
            if empty_map is None:
                return
            suspects = self._scan_only_suspects(bag_reg, empty_map, label)
            for i in self._being_destroyed_cells(slots):
                self._log_from_thread(f"{label} Ô #{i + 1}: ô tạm 'Đang tiêu hủy' của game, không phải món → bỏ qua.")
                empty_map[i] = True
            idx = 0
            while idx < len(slots) and not self._stop_event.is_set():
                if not c.no_mouse_mode and self._yield_if_user_active():
                    continue
                sx, sy = slots[idx]
                # Ô trống xác định từ ảnh chụp lúc CHƯA có tooltip: tooltip ô trước có thể che ô sau (ô #6 bị tooltip
                # ô #5 che, 22/12) nên không kiểm tra trống ngay trước khi rê.
                if empty_map[idx] and idx not in suspects:
                    summary["ô trống"] += 1
                    empty_slots.append(idx + 1)
                    self._empty_count += 1
                    self.root.after(0, self._update_stats_lbl)
                    idx += 1
                    continue
                if c.no_mouse_mode and self._wait_real_cursor_off_game():
                    return
                row = self._scan_one_slot(idx, sx, sy, bag_reg)
                if row is None:
                    return
                if idx in suspects and not row.get("tooltip_changed") and row["frida"] is None:
                    # Nghi bị che nhưng rê không hiện tooltip và Frida không bắt được gì: trống thật.
                    self._log_from_thread(f"{label} Ô #{idx + 1}: rê kiểm tra không hiện tooltip → trống thật.")
                    summary["ô trống"] += 1
                    empty_slots.append(idx + 1)
                    self._empty_count += 1
                    self.root.after(0, self._update_stats_lbl)
                    idx += 1
                    continue
                summary["ô có đồ"] += 1
                summary["Frida bắt được"] += row["frida"] is not None
                summary["dự kiến giữ" if row["action"] == "GIỮ" else "dự kiến hủy"] += 1
                summary["lệch → giữ"] += row["reason"].startswith("lệch")
                summary["thiếu dữ liệu"] += "thiếu" in row["reason"]
                try:
                    with open(report, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                except OSError:
                    pass
                self._scanned_count += 1
                self.root.after(0, self._update_stats_lbl)
                idx += 1
            done = ", ".join(f"{k} {v}" for k, v in summary.items())
            if empty_slots:
                done += " (" + ", ".join(f"#{n} {slot_position(n, c.bag_cols)}" for n in empty_slots) + ")"
            self.root.after(0, lambda: self.stop_auto(f"Quét thử xong: {done}. Không hủy/mua/chuyển món nào."))
        except Exception as exc:
            err = str(exc)
            self.root.after(0, lambda: self.stop_auto(f"Lỗi khi quét thử: {err}"))
        finally:
            try:
                session.close()
            except Exception as exc:
                self._log_from_thread(f"{LOG_PREFIX} Lỗi khi đóng phiên hook/WGC: {exc}")
            self._run_geometry = None

    # ---------------- Quét thử bằng Frida độc lập (không OCR) ----------------

    def _frida_only_loop(self) -> None:
        session = ExitStack()
        run_start = time.perf_counter()
        label = "[Quét thử]"
        summary = {"ô có đồ": 0, "dự kiến giữ": 0, "dự kiến hủy": 0, "không chắc → giữ": 0, "thiếu dữ liệu": 0,
                   "Frida bắt được": 0, "ô trống": 0, "thử lại": 0}
        empty_slots: list[int] = []
        waits: list[float] = []
        slot_times: list[float] = []
        try:
            enable_thread_dpi_awareness()
            c = self.config
            if c.no_mouse_mode:
                session.enter_context(self._cursorless_session(label))
            elif not self._use_bg() and self._stop_event.wait(0.3):
                return
            session.enter_context(self._frida_text_session(label))
            if not self._frida_text_active:
                self.root.after(0, lambda: self.stop_auto(
                    "Frida text không gắn được (xem dòng lỗi phía trên). Bản Frida độc lập không dùng OCR nên KHÔNG quét."))
                return
            report = LOGS_DIR / f"quet_thu_{datetime.datetime.now():%Y%m%d_%H%M%S}.jsonl"
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            self._log_from_thread(f"{label} Frida độc lập (không OCR). Ghi chi tiết từng ô vào {report}")
            bag_reg, slots = layout_grid(self, "bag")
            self._check_leftover()
            empty_map = self._scan_only_empty_map(bag_reg, slots)
            if empty_map is None:
                return
            empties = [i + 1 for i, empty in enumerate(empty_map) if empty]
            self._log_from_thread(f"{label} Ảnh chụp (không tooltip) thấy {empty_map.count(False)}/{len(slots)} ô có đồ"
                                  + (f"; ô trông như trống sẽ rê kiểm tra nhanh: {', '.join(f'#{n}' for n in empties)}"
                                     if empties else "") + ".")
            previous: Optional[list[str]] = None
            idx = 0
            while idx < len(slots) and not self._stop_event.is_set():
                if not c.no_mouse_mode and self._yield_if_user_active():
                    continue
                if c.no_mouse_mode and self._wait_real_cursor_off_game():
                    return
                sx, sy = slots[idx]
                row = self._scan_one_slot_frida(idx, sx, sy, bag_reg, suspect_empty=empty_map[idx], previous=previous)
                if row is None:
                    return
                summary["thử lại"] += row.get("retries", 0)
                if row.get("empty"):
                    summary["ô trống"] += 1
                    empty_slots.append(idx + 1)
                    self._empty_count += 1
                else:
                    summary["ô có đồ"] += 1
                    summary["Frida bắt được"] += row["frida"] is not None
                    summary["dự kiến giữ" if row["action"] == "GIỮ" else "dự kiến hủy"] += 1
                    summary["không chắc → giữ"] += row["reason"].startswith("không chắc")
                    summary["thiếu dữ liệu"] += row["reason"].startswith("thiếu")
                    if row["frida"] is not None:
                        waits.append(row["wait_ms"])
                        previous = row["frida"]
                    slot_times.append(row["slot_ms"])
                    self._scanned_count += 1
                try:
                    with open(report, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                except OSError:
                    pass
                self.root.after(0, self._update_stats_lbl)
                idx += 1
            total = time.perf_counter() - run_start
            parts = [f"{k} {v}" for k, v in summary.items()]
            if empty_slots:
                index = list(summary).index("ô trống")
                parts[index] += " (" + ", ".join(f"#{n} {slot_position(n, c.bag_cols)}" for n in empty_slots) + ")"
            done = ", ".join(parts)
            timing = (f"cả lượt {total:.1f} s" + (f", chờ Frida trung vị {statistics.median(waits):.0f} ms" if waits else "")
                      + (f", mỗi ô trung vị {statistics.median(slot_times):.0f} ms" if slot_times else ""))
            self._log_from_thread(f"{label} Thời gian: {timing} (lượt so sánh OCR 09:25:52 mất 54 s cho 35 ô).")
            self.root.after(0, lambda: self.stop_auto(
                f"Quét thử (Frida độc lập) xong: {done}; {timing}. Không hủy/mua/chuyển món nào."))
        except Exception as exc:
            err = str(exc)
            self.root.after(0, lambda: self.stop_auto(f"Lỗi khi quét thử: {err}"))
        finally:
            try:
                session.close()
            except Exception as exc:
                self._log_from_thread(f"{LOG_PREFIX} Lỗi khi đóng phiên hook/WGC: {exc}")
            self._run_geometry = None

    def _wait_frida_tooltip(self, timeout: float) -> Optional[tuple[Optional[list[str]], int, float]]:
        """Chờ tới khi chuỗi Lua cho một tooltip đủ 4 OPT + kỹ năng VÀ giữ nguyên qua FRIDA_STABLE_S.

        Thấy mô tả của hai món khác nhau thì trả ngay không có dòng nào (chờ thêm cũng không phân biệt được).
        Trả (dòng hoặc None nếu hết giờ, số chuỗi đã ghi, ms đã chờ); None nếu bị dừng.
        """
        start = time.perf_counter()
        seen, since, records = None, 0.0, []
        self._last_frida_records = []
        while True:
            records = self._text_hook().take().get("records") or []
            self._last_frida_records = records
            lines = parse_bag_tooltip(records)
            now = time.perf_counter()
            if lines is None and bag_conflict(records):
                return None, len(records), round((now - start) * 1000)
            if lines is not None and lines == seen:
                if now - since >= so.FRIDA_STABLE_S:
                    return lines, len(records), round((now - start) * 1000)
            elif lines is not None:
                seen, since = lines, now
            if now - start >= timeout:
                return (seen if seen is not None and now - since >= so.FRIDA_STABLE_S else None,
                        len(records), round((now - start) * 1000))
            if self._stop_event.wait(so.FRIDA_POLL_S):
                return None

    def _wait_bag_tooltip_closed(self, tt_reg, last_image) -> Optional[bool]:
        """Tooltip của lần rê trước đã tắt chưa: hết chữ xanh, hoặc ảnh đã khác lần rê trước. None nếu bị dừng."""
        last_arr = np.array(last_image.convert("RGB"))
        start = time.perf_counter()
        while True:
            green, diff = BagFilterTab._tooltip_change(last_arr, self._grab_tooltip(tt_reg), self.config.tooltip_mode)
            if green < 45 or diff >= 3.0:
                return True
            if time.perf_counter() - start >= so.CLOSE_TIMEOUT_S:
                return False
            if self._stop_event.wait(0.05):
                return None

    def _screen_shows_new_tooltip(self, tt_reg, before_arr) -> Optional[tuple[bool, float, Image.Image]]:
        """Màn hình có tooltip mới ở vùng của ô này (so với ảnh trước khi rê)? Trả (có/không, ms, ảnh cuối);
        None nếu bị dừng."""
        start = time.perf_counter()
        while True:
            image = self._grab_tooltip(tt_reg)
            green, diff = BagFilterTab._tooltip_change(before_arr, image, self.config.tooltip_mode)
            elapsed = time.perf_counter() - start
            if green >= 45 and diff >= 3.0:
                return True, round(elapsed * 1000), image
            if elapsed >= so.SCREEN_CONFIRM_S:
                return False, round(elapsed * 1000), image
            if self._stop_event.wait(0.04):
                return None

    def _scan_one_slot_frida(self, idx: int, sx: int, sy: int, bag_reg, *, suspect_empty: bool,
                             previous: Optional[list[str]] = None) -> Optional[dict]:
        """Rê một ô, đọc chỉ bằng Frida (không OCR), ghi quyết định DỰ KIẾN. Không bấm gì. None = bị dừng."""
        c = self.config
        slot = f"[Quét thử] Ô #{idx + 1}"
        read = self._frida_read_slot(idx, sx, sy, bag_reg, suspect_empty=suspect_empty, previous=previous)
        if read is None:
            return None
        if read.get("empty"):
            row = {"slot": idx + 1, "position": slot_position(idx + 1, c.bag_cols), "empty": True,
                   "reason": "trống thật: rê thử không hiện tooltip, Frida không có tooltip",
                   "attempts": read["attempts"], "retries": 0, "slot_ms": read["slot_ms"]}
            self._log_from_thread(f"{slot} ({row['position']}): trống thật (rê thử {read['wait_ms']} ms không có tooltip).")
            return row
        if read.get("being_destroyed"):
            self._log_from_thread(f"{slot}: ô tạm 'Đang tiêu hủy' của game, không phải món → bỏ qua.")
            return {"slot": idx + 1, "position": slot_position(idx + 1, c.bag_cols), "empty": True,
                    "reason": "ô tạm Đang tiêu hủy", "attempts": read["attempts"], "retries": read["retries"],
                    "slot_ms": read["slot_ms"]}
        row = frida_only_decision(read["lines"], confirmed=read["confirmed"], attempts=len(read["attempts"]),
                                  conflict=read.get("conflict", ""),
                                  evaluate=lambda found: self._evaluate_tooltip_lines(found))
        row.update({"slot": idx + 1, "position": slot_position(idx + 1, c.bag_cols),
                    "time": datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3], "point": [sx, sy],
                    "wait_ms": read["wait_ms"], "confirm_ms": read["confirm_ms"], "retries": read["retries"],
                    "attempts": read["attempts"], "slot_ms": read["slot_ms"], "suspect_empty": suspect_empty})
        self._log_from_thread(format_frida_row(f"{slot} ({row['position']})", row))
        return row

    def _frida_read_slot(self, idx: int, sx: int, sy: int, bag_reg, *, suspect_empty: bool = False,
                         previous: Optional[list[str]] = None) -> Optional[dict]:
        """Rê một ô và đọc tooltip chỉ bằng Frida, chờ theo tín hiệu, xác nhận trên màn hình, thử lại có giới hạn.

        Trả {lines (None nếu thiếu), confirmed, image, attempts, wait_ms, confirm_ms, retries, slot_ms, empty};
        None nếu bị dừng. Không bao giờ bấm gì.
        """
        tt_reg = self._compute_tooltip_region(sx, sy)
        self._validate_coordinate("Vùng ảnh Tooltip", tt_reg, self._game_geometry()[1], get_monitor_rects())
        neutral = (bag_reg[0] + self._px(40), bag_reg[1] - self._px(17))
        slot_start = time.perf_counter()
        attempts: list[dict] = []
        lines, confirmed, wait_ms, confirm_ms, image, conflict, on_board = None, False, 0, 0, None, "", False
        temporary, board_ms = False, 0
        fast = self._fast if isinstance(self._fast, FastDestroy) else None
        for attempt in range(1, so.MAX_ATTEMPTS + 1):
            closed = None
            # Tốc độ nhanh, lần rê đầu: bảng game đang vẽ cho đúng ô này (khớp chuỗi của chính lần rê này) đã đủ chắc,
            # nên không chụp ảnh so trước và sau. Không có bảng thì các lần thử lại làm đủ bước như tốc độ cũ.
            light = fast is not None and attempt == 1 and self._board_proven and not suspect_empty
            if attempt > 1:
                # Thử lại từ trạng thái không có tooltip: ảnh 'trước' trống nên tooltip mới chắc chắn làm màn hình đổi,
                # kể cả khi ô này giống hệt ô trước (hai món trùng chỉ số).
                self._do_move(*neutral)
                if self._stop_event.wait(so.NEUTRAL_WAIT_S):
                    return None
                # Tooltip cũ còn mở thì rê lại không làm game dựng chuỗi mới (cùng lỗi với tab Vũ Khí 23/12).
                closed = self._wait_bag_tooltip_closed(tt_reg, image)
                if closed is None:
                    return None
            before_arr = None if light else np.array(self._grab_tooltip(tt_reg).convert("RGB"))
            self._text_hook().arm()
            self._do_move(min(bag_reg[0] + bag_reg[2] - 1, sx + 2), sy)
            time.sleep(0.015)
            self._do_move(sx, sy)
            if fast is not None:
                fast.settle()  # Rê sẵn sang ô này trong lúc hộp hỏi hủy của món trước đóng; chưa đóng thì chưa đọc.
            probe = suspect_empty and attempt == 1
            waited = self._wait_frida_tooltip(so.EMPTY_PROBE_S if probe else so.FRIDA_TIMEOUT_S)
            if waited is None:
                return None
            lines, n_records, wait_ms = waited
            if not light:
                screen = self._screen_shows_new_tooltip(tt_reg, before_arr)
                if screen is None:
                    return None
                confirmed, confirm_ms, image = screen
            # Xem lại chuỗi sau khi tooltip đã hiện: bảng so sánh với món đang mặc có thể dựng xong sau lần chờ trên.
            self._last_frida_records = self._text_hook().take().get("records") or self._last_frida_records
            conflict = bag_conflict(self._last_frida_records)
            if temporary := being_destroyed(self._last_frida_records):
                break  # Ô tạm 'Đang tiêu hủy': không phải món, không cần đọc cho đủ.
            # Bảng game đang vẽ cho đúng ô này quyết định; chuỗi Lua chỉ dùng một mình khi không hỏi được game.
            board_start = time.perf_counter()
            board = self._read_board((sx, sy)) if lines is not None or conflict else None
            board_ms += round((time.perf_counter() - board_start) * 1000)
            on_board = board is not None and board[0] is not None
            if on_board:
                if board[1] and conflict:
                    self._log_from_thread(f"Ô #{idx + 1}: có bảng so sánh với món đang mặc, đọc theo bảng của món đang rê.")
                lines, conflict = board[0], ""
            elif board is not None or conflict or self._board_proven:
                lines = None
                if board is not None:
                    conflict = ("bảng của món đang rê không có đủ 4 OPT + kỹ năng hoặc không khớp chuỗi ghi được, chuỗi đủ "
                                "dòng là của món khác (thường là món đang mặc)")
            same_as_previous = lines is not None and lines == previous
            attempts.append({"attempt": attempt, "wait_ms": wait_ms, "confirm_ms": confirm_ms, "records": n_records,
                             "complete": lines is not None, "screen_changed": confirmed,
                             "same_as_previous": same_as_previous, "closed_before": closed,
                             "two_items": bool(conflict), "game_board": on_board})
            if light and not on_board:
                image = self._grab_tooltip(tt_reg)  # Lần thử lại cần ảnh này để biết tooltip cũ đã tắt.
            if probe and lines is None and not confirmed and not conflict:
                return {"lines": None, "confirmed": False, "image": image, "attempts": attempts, "empty": True,
                        "wait_ms": wait_ms, "confirm_ms": confirm_ms, "retries": 0,
                        "slot_ms": round((time.perf_counter() - slot_start) * 1000)}
            fresh = closed is True  # Đã rê ra dòng 'Dùng' (tooltip cũ tắt) trước lần rê này.
            if lines is not None and (((confirmed or on_board) and (fresh or not same_as_previous))
                                      or (fresh and not same_as_previous)):
                # Đủ và chắc: màn hình đổi và chuỗi khác ô trước; hoặc đã thử lại từ trạng thái trống (rê ra dòng
                # 'Dùng'). Chuỗi giống ô trước ở lần rê đầu có thể là chuỗi trễ của ô trước dù màn hình đã đổi.
                confirmed = True
                break
            # Thiếu chuỗi, hoặc màn hình không đổi (tooltip cùng chỗ / chuỗi có thể của ô trước): thử lại cho chắc.
        return {"lines": lines, "confirmed": bool(confirmed and lines is not None), "image": image,
                "attempts": attempts, "empty": False, "being_destroyed": temporary,
                "missing": (None if lines is not None else
                            describe_missing(self._last_frida_records, opt_count=RANDOM_OPT_COUNT, need_skill=True)),
                "conflict": conflict, "game_board": on_board,
                "wait_ms": sum(a["wait_ms"] for a in attempts), "confirm_ms": sum(a["confirm_ms"] for a in attempts),
                "board_ms": board_ms,
                "retries": max(0, len(attempts) - 1), "slot_ms": round((time.perf_counter() - slot_start) * 1000)}

    def _scan_only_empty_map(self, bag_reg, slots) -> Optional[list[bool]]:
        """Ô nào trống, đọc MỘT lần khi chưa có tooltip: rê ra dòng 'Dùng' phía trên lưới rồi chờ tooltip tắt."""
        self._do_move(bag_reg[0] + self._px(40), bag_reg[1] - self._px(17))
        if wait_no_tooltip(self, 0.4):
            return None
        try:
            # Một ảnh cả lưới (nhanh); cùng tiêu chí với _is_slot_empty_fast.
            x0, y0 = int(bag_reg[0]), int(bag_reg[1])
            full = np.array(self._grab_region((x0, y0, int(bag_reg[2]), int(bag_reg[3]))).convert("RGB"))
            half = self._px(11)
            result = []
            for sx, sy in slots:
                cx, cy = int(sx) - x0, int(sy) - y0
                patch_ = full[max(0, cy - half):cy + half, max(0, cx - half):cx + half]
                result.append(patch_.size > 0 and float(np.std(patch_)) < 13.0 and int(np.max(patch_)) < 65)
            return result
        except GameWindowError:
            raise
        except Exception:
            return [self._is_slot_empty_fast(sx, sy) for sx, sy in slots]

    def _scan_only_suspects(self, bag_reg, empty_map: list[bool], label: str) -> set[int]:
        """Ô trống trong ảnh chụp nhưng 'Dùng: X/130' cho thấy lẽ ra có đồ: rê kiểm tra thay vì coi là trống."""
        usage = self._read_bag_usage(bag_reg)
        filled = empty_map.count(False)
        empties = [i for i, empty in enumerate(empty_map) if empty]
        if usage is None:
            self._log_from_thread(f"{label} Không đọc được 'Dùng: X/130'; ô trống theo ảnh: "
                                  + (", ".join(f"#{i + 1}" for i in empties) or "không có") + ".")
            return set()
        used = int(usage[0])
        self._log_from_thread(f"{label} Túi: Dùng {used}/{usage[1]}, ảnh chụp thấy {filled}/{len(empty_map)} ô đang hiện có đồ.")
        if empties and used > filled:
            self._log_from_thread(f"⚠ {label} 'Dùng' nhiều hơn số ô thấy có đồ: sẽ rê kiểm tra các ô "
                                  + ", ".join(f"#{i + 1}" for i in empties) + " thay vì coi là trống.")
            return set(empties)
        return set()

    def _scan_one_slot(self, idx: int, sx: int, sy: int, bag_reg) -> Optional[dict]:
        """Rê một ô, đọc Frida + OCR, ghi quyết định DỰ KIẾN. Không bao giờ bấm gì. None = bị dừng."""
        c = self.config
        slot = f"[Quét thử] Ô #{idx + 1}"
        tt_reg = self._compute_tooltip_region(sx, sy)
        self._validate_coordinate("Vùng ảnh Tooltip", tt_reg, self._game_geometry()[1], get_monitor_rects())
        before_arr = np.array(self._grab_tooltip(tt_reg).convert("RGB"))
        self._frida_text_arm()
        start = time.perf_counter()
        self._do_move(min(bag_reg[0] + bag_reg[2] - 1, sx + 2), sy)
        time.sleep(0.015)
        self._do_move(sx, sy)
        if self._stop_event.wait(min(0.14, c.hover_delay)):
            return None
        raw_img = self._grab_tooltip(tt_reg)
        deadline = time.perf_counter() + max(0.0, c.hover_delay - min(0.14, c.hover_delay))
        changed = False
        while True:
            green, diff = BagFilterTab._tooltip_change(before_arr, raw_img, c.tooltip_mode)
            changed = changed or diff >= 3.0
            if (green >= 45 and diff >= 3.0) or time.perf_counter() >= deadline:
                break
            if self._stop_event.wait(0.045):
                return None
            raw_img = self._grab_tooltip(tt_reg)
        tooltip_ms = round((time.perf_counter() - start) * 1000)

        frida_lines, frida_ms, records = None, None, []
        if self._frida_text_active:
            t0 = time.perf_counter()
            capture = self._text_hook().take()
            records = capture.get("records") or []
            frida_lines = parse_bag_tooltip(records)
            frida_ms = round((time.perf_counter() - t0) * 1000, 1)
        t0 = time.perf_counter()
        ocr_lines, ocr_mode = self._read_bag_tooltip(raw_img)
        ocr_ms = round((time.perf_counter() - t0) * 1000)

        row = scan_only_decision(
            frida_lines, ocr_lines, ocr_mode, tooltip_changed=changed,
            evaluate=lambda lines: self._evaluate_tooltip_lines(lines))
        row.update({"slot": idx + 1, "position": slot_position(idx + 1, c.bag_cols), "tooltip_changed": changed,
                    "point": [sx, sy], "time": datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3],
                    "tooltip_ms": tooltip_ms, "frida_ms": frida_ms, "ocr_ms": ocr_ms,
                    "frida_attached": self._frida_text_active, "frida_records": len(records)})
        if frida_lines is None and self._frida_text_active:
            row["frida_raw_tail"] = records_for_log(records, limit=20)
        self._log_from_thread(format_scan_row(slot, row))
        return row

    def _auto_loop(self) -> None:
        session = ExitStack()
        pid = None
        try:
            enable_thread_dpi_awareness()
            self.ocr.ensure_loaded()
            c = self.config
            assert placed(c, "bag_grid_region")
            no_mouse = c.no_mouse_mode

            # Bước đầu tiên: đưa game lên trên cùng và kiểm tra Túi B & Shop J
            if no_mouse:
                # Không đưa game lên trước. Căn cửa sổ trước khi mở WGC vì WGC dừng nếu cửa sổ đổi chỗ sau đó.
                if c.auto_arrange_windows and self._snap_game_for_arrange():
                    return
                session.enter_context(self._cursorless_session("[Túi B]"))
            elif not self._use_bg():
                if self._stop_event.wait(0.18):
                    return
                bring_window_to_front(self._resolve_game_hwnd())
                if self._stop_event.wait(0.15):
                    return
            self._ensure_bag_and_shop_positioned(starting_auto=True, snap=not no_mouse)
            if self._stop_event.is_set():
                return
            if c.frida_text_mode:
                session.enter_context(self._frida_text_session("[Túi B]"))
                if not self._frida_text_active:
                    raise ValueError("Frida không gắn được vào game (xem dòng lỗi phía trên). F7 đọc tooltip bằng Frida, "
                                     "KHÔNG dùng OCR thay thế: đã dừng, chưa hủy/chuyển món nào. Chạy lại tool bằng "
                                     "quyền Admin, khởi động lại game nếu báo thiếu bộ nhớ, hoặc bỏ tick 'Đọc tooltip "
                                     "bằng Frida' để dùng OCR.")

            # Quy đổi lưới & nút theo khung game thực tế (chạy chuẩn trên MỌI màn hình / vị trí)
            bag_reg, bag_slots = layout_grid(self, "bag")
            keep_slots = layout_grid(self, "keep")[1] if placed(c, "keep_grid_region") and c.keep_move_mode != "leave" else []

            rx, ry, rw, rh = bag_reg
            bag_mid_x, bag_mid_y = rx + rw // 2, ry + rh // 2

            good_for_current = 0
            switch_to_next_item = False
            empty_batches = 0
            warned_small_bag = False
            buy_guard_sorted = False
            unconfirmed_streak = 0
            quota_met = False   # Đủ 'Giữ', đang lọc nốt đồ của lô cũ trước khi mua món kế.
            skipped: dict[int, str] = {}  # Ô phải để lại trong lượt này vì game không cho nhấc hoặc bị che -> lý do.
            vault_full = False  # Từ lúc đó Túi Đế Vương đã hết chỗ.

            pid = getattr(self._text_hook(), "pid", None) if c.frida_text_mode else None
            if isinstance(pid, int) and isinstance(self._pending_by_pid, dict):
                self._pending_destroys = self._pending_by_pid.get(pid)  # Lệnh Hủy của game khác không liên quan.
            if no_mouse and isinstance(self._layout, layout.LayoutReader) and self._run_geometry:
                self._wait_hidden, self._layout.on_hidden, self._layout.on_stalled = True, self._on_hidden, self._on_stalled
            self._fast = self._new_fast()
            batch = self._new_batch()
            if isinstance(batch, Batch):
                session.callback(batch.close)
            else:
                batch = None
            # Đủ 'Giữ' thì phần túi còn lại vẫn được đọc từng món trước khi hủy. Chỉ tốc độ cũ mới dọn không đọc như trước.
            clear_by_reading = isinstance(self._fast, FastDestroy) or c.batch_filter is True

            def log(msg: str) -> None:
                self.root.after(0, lambda m=msg: self._log(m))

            def stop_safely(msg: str) -> None:
                self._stop_event.set()
                self.root.after(0, lambda m=msg: self.stop_auto(m))

            def settle_polls(max_s: float) -> int:
                return max(1, int(round(max_s / SETTLE_POLL_S)))

            # Bộ đếm 'Dùng X/130' bằng Frida: chỉ dùng sau khi kiểm chứng đúng nguồn Túi B với OCR.
            counter = None
            if c.frida_text_mode and getattr(c, "frida_usage_counter", False) is True and self._frida_text_active is True:
                counter = BagCounter(self._text_hook(), log, self._stop_event.wait)

            def ocr_usage():
                return self._read_bag_usage(bag_reg)

            def frida_sample():
                """Số Frida MỚI của Túi B. Đã kiểm chứng mà không còn số mới (túi đóng, game không vẽ, sai PID) →
                DỪNG an toàn: không dùng số cũ, không coi thiếu là 0, không quay về OCR giữa chừng."""
                if counter is None or not counter.verified:
                    return None
                for attempt in (1, 2, 3):
                    problem, seen = self._frida_guard_problem(), self._hidden_count
                    sample = None if problem else counter.read()
                    if sample is not None or problem or not self._wait_hidden:
                        break
                    self._game_geometry()  # Cửa sổ game ẩn hay game khựng đúng lúc đang đọc số thì chờ ở đây rồi đọc lại.
                    self._redrawn()
                    if self._hidden_count == seen and attempt > 1:  # Lần đầu: game có thể vừa vẽ lại ngay trước khi hỏi.
                        break
                if sample is None and not problem and not self._stop_event.is_set() and counter.reverify_left > 0:
                    # Gián đoạn tạm thời: kiểm chứng lại nguồn từ đầu với OCR (có giới hạn), không dùng số cũ.
                    counter.reverify_left -= 1
                    why = counter.last_reason or "không có số mới"
                    log(f"Bộ đếm Frida: mất số Túi B ({why}); kiểm chứng lại nguồn với OCR "
                        f"(còn {counter.reverify_left} lần).")
                    counter.reset()
                    if counter.verify(ocr_usage):
                        sample = counter.read()
                if sample is None and not self._stop_event.is_set():
                    why = problem or counter.last_reason or counter.problem or "Túi B đóng, game thu nhỏ/không vẽ hoặc mất hook"
                    stop_safely(f"⚠ Bộ đếm Frida 'Dùng' của Túi B không còn số mới hợp lệ ({why}). Đã DỪNG an toàn: "
                                "KHÔNG hủy, KHÔNG mua. Mở lại Túi B rồi chạy lại, hoặc tắt bộ đếm "
                                "(\"frida_usage_counter\": false).")
                return sample

            def read_usage():
                """'Dùng X/T': bộ đếm Frida nếu đã kiểm chứng (thử kiểm chứng tối đa vài lần), nếu không thì OCR."""
                if counter is not None and not counter.verified and counter.tries < 3:
                    if self._frida_guard_problem() is None:
                        counter.verify(ocr_usage)
                    if self._stop_event.is_set():
                        return None
                if counter is not None and counter.verified:
                    sample = frida_sample()
                    return sample.pair() if sample is not None else None
                return ocr_usage()

            def usage_src() -> str:
                return "Frida" if counter is not None and counter.verified else "OCR"

            phantoms: set[int] = set()  # Ô mà ảnh thấy có hình nhưng bộ nhớ túi nói trống: có thứ vẽ đè lên lưới.

            def memory_empty() -> Optional[list[bool]]:
                """Ô nào trống theo bộ nhớ túi; None nếu không dùng được bộ nhớ hoặc có ô không đọc chắc."""
                if batch is None or batch.broken:
                    return None
                try:
                    cells = batch.read(self._layout.snapshot(), range(len(bag_slots)))
                except layout.StopProbe:
                    return None
                return None if any(cell.error and not cell.address for cell in cells) else [not cell.address for cell in cells]

            def covers(cells) -> str:
                """Tên thứ đang nằm trên các ô này trong game, để ghi log."""
                try:
                    snap = self._layout.snapshot()
                    names = {by for i in cells for by in [snap.cover(layout.bag_cell(i))] if by}
                except (Stopped, GameWindowError):
                    raise
                except Exception:
                    return "không hỏi được game thứ gì che"
                return "bị " + ", ".join(sorted(names)) + " che" if names else "không thấy hộp nào của game che"

            def note_phantoms(cells, why: str) -> None:
                new = sorted(set(cells) - phantoms)
                if new:
                    phantoms.update(new)
                    log(f"[Lọc loạt] Ô {', '.join(f'#{i + 1}' for i in new)}: ảnh thấy có hình nhưng bộ nhớ túi nói trống ({why}; "
                        f"{covers(new)}) → coi là ô trống.")
                    self._save_grid_image(bag_reg, "ô có hình mà không có món")

            def clean(grid: Optional[list[bool]]) -> Optional[list[bool]]:
                """Bỏ các ô ảo đã biết, chỉ khi bộ nhớ lúc này vẫn nói chúng trống."""
                if grid is None or not any(not grid[i] for i in phantoms) or (memory := memory_empty()) is None:
                    return grid
                return [empty or (i in phantoms and memory[i]) for i, empty in enumerate(grid)]

            def filled_slots() -> int:
                """Số ô có đồ theo ảnh lưới, không kể ô ảo."""
                filled = self._count_filled_visible_slots(bag_reg, c.bag_rows, c.bag_cols)
                if filled and phantoms and (memory := memory_empty()) is not None:
                    filled = max(0, filled - sum(memory[i] for i in phantoms))
                return filled

            def grid_empty_now() -> Optional[list[bool]]:
                """Ô nào trống NGAY LÚC NÀY: rê ra dòng 'Dùng' (tắt tooltip) rồi chụp lưới. None = bị dừng."""
                if c.frida_text_mode:
                    return clean(self._scan_only_empty_map(bag_reg, bag_slots))
                self._do_move(bag_reg[0] + self._px(40), bag_reg[1] - self._px(17))
                if self._stop_event.wait(0.4):
                    return None
                return [bool(self._is_slot_empty_fast(x, y)) for x, y in bag_slots]

            def wait_temp_cells_gone(label: str) -> bool:
                """Chờ mọi ô tạm 'Đang tiêu hủy' trên lưới tự mất, để không đọc, bấm hay đếm chúng như món.

                Quá giờ mà ảnh vẫn giống ô tạm: đọc bằng Frida thì đi tiếp (chữ trên bảng món phân biệt chắc chắn từng
                ô), đọc bằng OCR thì dừng. False = đã dừng."""
                self._do_move(bag_reg[0] + self._px(40), bag_reg[1] - self._px(17))
                if wait_no_tooltip(self, 0.4):
                    return False
                start = time.monotonic()
                first: list[int] = []
                while cells := self._being_destroyed_cells(bag_slots):
                    first = first or cells
                    if time.monotonic() - start >= DESTROY_SETTLE_MAX_S:
                        names = ", ".join(f"#{i + 1}" for i in cells)
                        if c.frida_text_mode:
                            log(f"[{label}] Ô {names} vẫn giống ô tạm 'Đang tiêu hủy' sau {DESTROY_SETTLE_MAX_S:.0f} s → sẽ "
                                "phân biệt bằng bảng món.")
                            return True
                        stop_safely(f"⚠ [{label}] Ô {names} vẫn là ô tạm 'Đang tiêu hủy' sau {DESTROY_SETTLE_MAX_S:.0f} s. "
                                    "Đã DỪNG an toàn: KHÔNG hủy, KHÔNG chuyển, KHÔNG mua.")
                        return False
                    if self._stop_event.wait(SETTLE_POLL_S):
                        return False
                if first:
                    log(f"[{label}] Đã chờ {time.monotonic() - start:.1f} s cho ô tạm 'Đang tiêu hủy' "
                        + ", ".join(f"#{i + 1}" for i in first) + " tự mất.")
                return not self._stop_event.is_set()

            def wait_destroyed_cleared(label: str, coords, expected_used: Optional[int] = None) -> Optional[list[int]]:
                """Chờ các ô vừa bấm Hủy trống hẳn trước khi Sắp xếp/đếm/chuyển đợt.

                Có bộ đếm Frida và biết số dự kiến: chờ số 'Dùng' giảm tới số đó (theo sự kiện, mỗi 0,1 s) rồi mới chụp
                lưới xác nhận; ảnh lưới vẫn là điều kiện cuối. Trả về số thứ tự (0-based) các ô VẪN còn đồ sau thời gian
                chờ tối đa ([] = đã trống hết); None = bị dừng.
                """
                wanted = sorted({bag_slots.index(p) for p in coords if p in bag_slots})
                if not wanted:
                    return []
                start = time.monotonic()
                if counter is not None and counter.verified and expected_used is not None:
                    while time.monotonic() - start < DESTROY_SETTLE_MAX_S:
                        sample = frida_sample()
                        if sample is None:
                            return None
                        if sample.used <= expected_used:
                            log(f"[{label}] Chờ {time.monotonic() - start:.1f} s cho 'Dùng' (Frida) giảm về "
                                f"{expected_used} (món vừa Hủy biến mất hẳn).")
                            break
                        if self._stop_event.wait(0.1):
                            return None
                for poll in range(settle_polls(DESTROY_SETTLE_MAX_S + TEMP_CELL_EXTRA_S) + 1):
                    grid = grid_empty_now()
                    if grid is None or self._stop_event.is_set():
                        return None
                    pending = [i for i in wanted if not grid[i]]
                    if not pending:
                        if poll:
                            log(f"[{label}] Chờ {time.monotonic() - start:.1f} s cho món vừa Hủy biến mất hẳn "
                                f"({poll} lần kiểm tra lưới).")
                        return []
                    waited = time.monotonic() - start
                    if waited >= DESTROY_SETTLE_MAX_S + TEMP_CELL_EXTRA_S or (
                            waited >= DESTROY_SETTLE_MAX_S and not set(pending) <= set(self._being_destroyed_cells(bag_slots))):
                        return pending
                    if self._stop_event.wait(SETTLE_POLL_S):
                        return None
                return pending

            def note_destroy(idx: Optional[int], expected_used: Optional[int]) -> None:
                """Ghi lệnh Hủy chưa xác nhận (ô đã bấm + 'Dùng' dự kiến khi mọi món đó biến mất), để F7 chạy lại ngay
                sau một lần dừng không đọc/hủy lại món đang chờ game xóa."""
                rec = pending_record()
                if rec is None:
                    rec = {"slots": [], "expected": expected_used, "page_mode": c.page_mode}
                if idx is None or c.page_mode == "scroll":
                    rec["slots"] = None  # Không biết chắc vị trí trên lưới (lăn trang): chỉ xác nhận được bằng thời gian.
                elif rec["slots"] is not None:
                    rec["slots"].append(int(idx))
                rec["expected"] = expected_used
                rec["count"] = int(rec.get("count", 0)) + 1
                rec["at"] = time.monotonic()
                self._pending_destroys = rec

            def pending_record() -> Optional[dict]:
                rec = getattr(self, "_pending_destroys", None)
                return rec if isinstance(rec, dict) and rec.get("count") else None

            def clear_pending_destroys() -> None:
                self._pending_destroys = None

            def confirm_previous_destroys() -> bool:
                """F7 trước dừng khi còn lệnh Hủy chưa xác nhận: món có thể còn hiện (game trễ ~4 s) ở ô cũ hoặc chỗ khác.

                Không coi hết giờ hay số đứng yên là xong: phải thấy đúng các ô đã bấm Hủy trống trên lưới VÀ 'Dùng'
                ≤ số dự kiến (nếu có). Quá DESTROY_SETTLE_MAX_S vẫn chưa xác nhận thì DỪNG (không đọc, không hủy lại,
                không mua). Lệnh Hủy cũ hơn PENDING_FORGET_S: game chắc chắn đã xử lý, đọc lại từng ô bình thường.
                False = đã dừng.
                """
                rec = pending_record()
                if rec is None:
                    return True
                age = time.monotonic() - float(rec.get("at", 0.0))
                count = int(rec.get("count", 0))
                if age >= PENDING_FORGET_S:
                    log(f"Lần chạy trước có {count} lệnh Hủy chưa xác nhận nhưng đã qua {age:.0f} s (game xóa trong vài "
                        "giây): món nào còn thấy là món thật, sẽ đọc lại từng ô như bình thường.")
                    clear_pending_destroys()
                    return True
                slots = sorted(set(rec.get("slots") or [])) if rec.get("slots") is not None else None
                expected = rec.get("expected")
                if slots is None:
                    stop_safely(f"⚠ Lần chạy trước vừa bấm Hủy {count} món khi đang lăn trang ({age:.0f} s trước), không "
                                "xác nhận được vị trí trên lưới. Đã DỪNG an toàn: KHÔNG đọc, KHÔNG hủy lại, KHÔNG mua. "
                                f"Chờ khoảng {PENDING_FORGET_S:.0f} s rồi chạy lại.")
                    return False
                cells = ", ".join(f"#{i + 1}" for i in slots)
                log(f"Lần chạy trước bấm Hủy {count} món chưa xác nhận biến mất ({age:.1f} s trước, ô {cells}): kiểm tra "
                    "lưới" + (f" và 'Dùng' ≤ {expected}" if expected is not None else "") + " trước khi đọc túi.")
                start = time.monotonic()
                usage = None
                while True:
                    grid = grid_empty_now()
                    if grid is None or self._stop_event.is_set():
                        return False
                    filled = [i for i in slots if not grid[i]]
                    count_ok = True
                    if not filled and expected is not None:
                        usage = read_usage()  # Kiểm chứng bộ đếm Frida nếu chưa; không được thì OCR.
                        if self._stop_event.is_set():
                            return False
                        count_ok = usage is not None and usage[0] <= expected
                    if not filled and count_ok:
                        log(f"Đã xác nhận {count} món Hủy từ lần trước biến mất sau {time.monotonic() - start:.1f} s "
                            + (f"(Dùng {usage[0]}/{usage[1]} ≤ {expected}, " if usage is not None else "(")
                            + "lưới các ô đó trống).")
                        clear_pending_destroys()
                        return True
                    if time.monotonic() - start >= DESTROY_SETTLE_MAX_S:
                        why = (f"ô {', '.join(f'#{i + 1}' for i in filled)} vẫn có đồ" if filled else
                               f"'Dùng' {usage[0] if usage else '?'} vẫn lớn hơn {expected} (món chờ xóa có thể ở ô khác)")
                        stop_safely(f"⚠ Lần chạy trước bấm Hủy {count} món chưa xác nhận: sau "
                                    f"{DESTROY_SETTLE_MAX_S:.0f} s {why}. Đã DỪNG an toàn: KHÔNG đọc, KHÔNG hủy lại, "
                                    "KHÔNG mua. Kiểm tra túi trong game rồi chạy lại.")
                        return False
                    if self._stop_event.wait(SETTLE_POLL_S):
                        return False

            def hover_spot(idx: int) -> Optional[tuple[int, int]]:
                """Điểm rê được trong ô: tâm ô, hoặc chỗ còn hở khi tâm bị thứ khác che. None: bị che kín."""
                if not isinstance(self._layout, layout.LayoutReader):
                    return bag_slots[idx]
                return self._layout.snapshot().spot(layout.bag_cell(idx))[0]

            def recheck_ghost_slots(usage) -> Optional[int]:
                """'Dùng' = 0 mà lưới thấy vài ô có đồ (VD 12:23: chuột thật/con trỏ game che ô #10).

                Chờ chuột thật rời game, chụp lại; còn ô 'có đồ' thì CHỈ dò đúng các ô đó (không rê ô trống, không
                Sắp xếp). Trả 0 khi đã xác nhận túi trống, số ô có đồ nếu 'Dùng' thật ra > 0, None khi dừng/mâu thuẫn.
                """
                total = usage[1]
                log(f"Dùng 0/{total} ({usage_src()}) nhưng lưới thấy ô có đồ → chờ chuột thật rời game, chụp lại lưới "
                    "và chỉ kiểm tra các ô đó.")
                usage2 = settled_usage(expected=0)
                if self._stop_event.is_set():
                    return None
                if usage2 is not None and usage2[0] > 0:
                    return self._count_filled_visible_slots(bag_reg, c.bag_rows, c.bag_cols)
                if no_mouse and self._wait_real_cursor_off_game():
                    return None
                memory = memory_empty()
                grid = grid_empty_now()
                if grid is None or self._stop_event.is_set():
                    return None
                ghosts = [i for i, empty in enumerate(grid) if not empty]
                if not ghosts:
                    log("Chụp lại: lưới trống, khớp Dùng 0 → túi trống.")
                    return 0
                cells = ", ".join(f"#{i + 1}" for i in ghosts)
                if not (c.frida_text_mode and self._frida_text_active is True):
                    stop_safely(f"⚠ Dùng 0/{total} nhưng chụp lại vẫn thấy đồ ở ô {cells}. Đã DỪNG an toàn: KHÔNG mua, "
                                "KHÔNG hủy. Kiểm tra túi (có cửa sổ/con trỏ che lưới?) rồi chạy lại.")
                    return None
                for i in ghosts:
                    problem = self._frida_guard_problem()
                    if problem:
                        stop_safely(f"⚠ Ô #{i + 1}: {problem}. Đã DỪNG an toàn: KHÔNG mua, KHÔNG hủy.")
                        return None
                    if memory is not None and not memory[i]:
                        self._save_grid_image(bag_reg, "bộ nhớ nói có món")
                        stop_safely(f"⚠ Dùng 0/{total} nhưng cả ảnh lưới và bộ nhớ túi đều thấy món ở ô #{i + 1}: dữ liệu mâu "
                                    "thuẫn. Đã DỪNG an toàn: KHÔNG mua, KHÔNG hủy.")
                        return None
                    spot = hover_spot(i)
                    if spot is None and memory is not None:
                        continue  # Bị che kín: rê sẽ trúng thứ che. Bộ nhớ đã nói ô trống.
                    read = self._frida_read_slot(i, *(spot or bag_slots[i]), bag_reg, suspect_empty=True)
                    if read is None:
                        return None
                    # Thứ vẽ đè có thể tự nhấp nháy: có bộ nhớ thì chỉ xét có bảng món hay không, không xét ảnh đổi.
                    if not read.get("empty") and (memory is None or read.get("lines") is not None or read.get("conflict")
                                                  or read.get("being_destroyed")):
                        self._save_grid_image(bag_reg, f"rê ô #{i + 1} thấy có gì đó")
                        stop_safely(f"⚠ Dùng 0/{total} nhưng rê ô #{i + 1} thấy tooltip/màn hình đổi: dữ liệu mâu thuẫn. "
                                    "Đã DỪNG an toàn: KHÔNG mua, KHÔNG hủy.")
                        return None
                grid = grid_empty_now()
                if grid is None or self._stop_event.is_set():
                    return None
                still = [i for i in ghosts if not grid[i]]
                usage3 = settled_usage(expected=0)
                if self._stop_event.is_set():
                    return None
                memory = memory_empty()
                if still and memory is not None and all(memory) and usage3 is not None and usage3[0] == 0:
                    note_phantoms(still, "'Dùng' là 0, rê không có bảng món, cả lưới trống trong bộ nhớ")
                    return 0
                if still or usage3 is None or usage3[0] != 0:
                    self._save_grid_image(bag_reg, "'Dùng' 0 mà lưới thấy có đồ")
                    stop_safely(f"⚠ Dùng {usage3[0] if usage3 else '?'}/{total} nhưng ảnh lưới vẫn thấy đồ ở ô "
                                + ", ".join(f"#{i + 1}" for i in still) + " dù rê không có tooltip: chưa xác minh được. "
                                "Đã DỪNG an toàn: KHÔNG mua, KHÔNG hủy.")
                    return None
                log(f"Ô {cells}: rê không có tooltip, chụp lại trống, Dùng 0 → ô ảo (không có đồ); túi trống.")
                return 0

            def pending_cells(pending: list[int]) -> str:
                return ", ".join(f"#{i + 1} ({slot_position(i + 1, c.bag_cols)})" for i in pending)

            def stop_destroy_unconfirmed(label: str, pending: list[int], sorted_retries: int = 0) -> None:
                tried = (f" (đã Sắp xếp rồi đọc lại cả lưới {sorted_retries} lượt kẹt liên tiếp mà 'Dùng' không giảm)"
                         if sorted_retries else "")
                stop_safely(f"⚠ [{label}] Sau {DESTROY_SETTLE_MAX_S:.0f} s vẫn thấy đồ ở ô đã bấm Hủy "
                            f"{pending_cells(pending)}: chưa xác nhận game đã hủy (lag/kẹt){tried}. Đã DỪNG an toàn: "
                            "KHÔNG hủy lại, KHÔNG Sắp xếp, KHÔNG mua.")

            def settled_usage(expected: Optional[int] = None):
                """'Dùng: X/130' khi đã ổn định: hai lần đọc liên tiếp giống nhau, hoặc đúng số dự kiến; có giới hạn.

                Bộ đếm Frida: số phải đứng yên ≥ COUNTER_STABLE_MS (và đúng số dự kiến nếu có), hỏi mỗi 0,1 s.
                """
                if counter is not None and not counter.verified:
                    read_usage()  # Thử kiểm chứng bộ đếm.
                if counter is not None and counter.verified:
                    start = time.monotonic()
                    last = None
                    while True:
                        sample = frida_sample()
                        if sample is None:
                            return None
                        last = sample.pair()
                        if sample.stable_ms >= COUNTER_STABLE_MS and (expected is None or sample.used == expected):
                            return last
                        if time.monotonic() - start >= STATE_SETTLE_MAX_S or self._stop_event.wait(0.1):
                            return last
                last = self._read_bag_usage(bag_reg)
                start = time.monotonic()
                for _ in range(settle_polls(STATE_SETTLE_MAX_S)):
                    if last is not None and expected is not None and last[0] == expected:
                        return last
                    if self._stop_event.wait(SETTLE_POLL_S):
                        return last
                    current = self._read_bag_usage(bag_reg)
                    if current == last and current is not None and expected is None:
                        return current
                    last = current
                    if time.monotonic() - start >= STATE_SETTLE_MAX_S:
                        break
                return last

            def count_good() -> bool:
                """Một món đạt vừa được cất. True: đủ 'Giữ' và phải chuyển món ngay, không lọc nốt túi (như tốc độ cũ, món
                cuối hàng đợi, hoặc để món trong Túi B)."""
                nonlocal good_for_current, quota_met
                if quota_met:
                    return False  # Món đạt thêm của lô cũ, không tính cho món kế tiếp.
                good_for_current += 1
                if not (c.target_good_per_item > 0 and len(c.shop_items) > 0 and good_for_current >= c.target_good_per_item):
                    return False
                if not clear_by_reading or c.keep_move_mode == "leave" or c.current_shop_index + 1 >= len(c.shop_items):
                    return True
                quota_met, good_for_current = True, 0
                advance_shop_item()
                log("⚡ Đã đủ 'Giữ' món này → lọc nốt đồ còn trong Túi B rồi mới mua món tiếp theo: vẫn đọc từng món trước khi "
                    "hủy, món đạt thêm vẫn cất.")
                return False

            def advance_shop_item() -> None:
                c.current_shop_index += 1
                c.save()
                self.root.after(0, self._refresh_shop_items_list)
                log(f"➡ CHUYỂN SANG MÓN TIẾP THEO: {c.shop_items[c.current_shop_index].name} "
                    f"({c.current_shop_index + 1}/{len(c.shop_items)})")

            def leave_good(page_label: str, idx: int) -> None:
                """Đủ 'Giữ' rồi mà Túi Đế Vương hết chỗ: món đạt thêm nằm yên trong túi, không hủy."""
                nonlocal vault_full
                vault_full = True
                log(f"⚠ [{page_label}] Ô #{idx + 1}: ĐỒ NGON nhưng Túi Đế Vương đã đầy → để yên trong Túi B, không hủy.")

            def skip(page_label: str, idx: int, why: str) -> None:
                skipped[idx] = why
                log(f"⚠ [{page_label}] Ô #{idx + 1}: {why} → để món lại, làm các món khác trước rồi thử lại sau khi Sắp xếp.")

            def blocked_by(idx: int) -> str:
                return f"ô {covers([idx])}"

            def fast_clear_remaining_bag() -> None:
                """Hủy nhanh đồ thừa của món cũ (không cần OCR) cho tới khi đủ chỗ trống mua món tiếp theo."""
                self.root.after(0, lambda: self._log("⚡ Đã đủ đồ ngon món này → Hủy nhanh đồ thừa trong Túi B để chuyển món tiếp theo..."))
                for clear_round in range(1, 6):
                    if self._stop_event.is_set():
                        return
                    usage_now = self._read_bag_usage(bag_reg)
                    if usage_now is not None and (usage_now[1] - usage_now[0]) >= c.buy_qty_value:
                        break
                    cleared_any = False
                    destroyed_here = []
                    # Chụp lưới MỘT lần trước khi Hủy: ô tạm 'Đang tiêu hủy' hiện sau đó ở ô trống không phải món.
                    if not wait_temp_cells_gone(f"Hủy nhanh {clear_round}"):
                        return
                    empty_before = grid_empty_now()
                    if empty_before is None:
                        return
                    if temps := self._being_destroyed_cells(bag_slots):
                        stop_safely("⚠ [Hủy nhanh] Ô " + ", ".join(f"#{i + 1}" for i in temps) + " giống ô tạm 'Đang tiêu "
                                    "hủy' mà không tự mất. Đã DỪNG an toàn: KHÔNG hủy tiếp.")
                        return
                    for (sx, sy), was_empty in zip(bag_slots, empty_before):
                        if self._stop_event.is_set():
                            return
                        self._yield_if_user_active()
                        if self._stop_event.is_set():
                            return
                        if was_empty or self._is_slot_empty_fast(sx, sy):
                            continue
                        self._perform_destroy_slot(sx, sy)
                        note_destroy(bag_slots.index((sx, sy)), None)
                        destroyed_here.append((sx, sy))
                        self._destroyed_count += 1
                        cleared_any = True
                    self._exit_destroy_mode()
                    self.root.after(0, self._update_stats_lbl)
                    if not cleared_any:
                        break
                    pending = wait_destroyed_cleared(f"Hủy nhanh {clear_round}", destroyed_here)
                    if pending is None:
                        return
                    if pending:
                        stop_destroy_unconfirmed(f"Hủy nhanh {clear_round}", pending)
                        return
                    clear_pending_destroys()
                    if c.page_mode == "sort" and placed(c, "sort_btn_point"):
                        self._do_click(*layout_point(self, layout.SORT, c.sort_btn_point))
                        if self._stop_event.wait(0.65):
                            return

            def page_empty_map(page_label: str, usage_hint) -> tuple[Optional[list[bool]], set]:
                """Ảnh ô trống của trang + các ô 'trống' đáng ngờ cần rê kiểm tra (chế độ Sắp xếp: sau khi Sắp xếp, món
                thật dồn liền từ ô #1, và số ô có đồ phải bằng min('Dùng', số ô lưới)). Chỉ dùng để chọn ô TRỐNG cần
                rê; ô có đồ luôn được đọc từng ô. Không giả định gì về chỗ của món đang chờ xóa (tool chỉ Sắp xếp sau
                khi chúng đã biến mất)."""
                grid = clean(self._scan_only_empty_map(bag_reg, bag_slots))
                if grid is None or c.page_mode != "sort" or not placed(c, "sort_btn_point"):
                    return grid, set()

                def odd(cells):
                    """(ô trống cần dò, thiếu?) Sắp xếp dồn đồ liền từ ô #1 nên ô #1..#min(Dùng, 35) phải có đồ.
                    Lưới thấy NHIỀU hơn 'Dùng' (VD chuột/con trỏ che ô): không dò ô trống, ô 'có đồ' vẫn được đọc
                    bình thường từng ô (không có tooltip thì kiểm tra lại rồi dừng), nên không bỏ sót món thật."""
                    last_filled = max((i for i, e in enumerate(cells) if not e), default=-1)
                    filled = cells.count(False)
                    if usage_hint is None:
                        return [i for i in range(last_filled) if cells[i]], False
                    expected = min(int(usage_hint[0]), len(cells))
                    if filled > expected:
                        return [], False
                    limit = max(expected, last_filled + 1)
                    return [i for i in range(limit) if cells[i]], filled < expected

                gaps, short = odd(grid)
                start = time.monotonic()
                fast = isinstance(self._fast, FastDestroy)
                poll_s = 0.1 if fast else SETTLE_POLL_S
                # 'Dùng' còn món mà lưới trống trơn: game chưa sắp xếp xong. Tốc độ nhanh không chờ cố định sau khi bấm
                # Sắp xếp, nên lúc đó chờ lâu hơn thay vì rê từng ô trống.
                limit = lambda: DESTROY_SETTLE_MAX_S if fast and all(grid) else STATE_SETTLE_MAX_S  # noqa: E731
                for _ in range(max(1, round(DESTROY_SETTLE_MAX_S / poll_s)) if fast else settle_polls(STATE_SETTLE_MAX_S)):
                    if not (gaps or short) or time.monotonic() - start >= limit():
                        break
                    if self._stop_event.wait(poll_s):
                        return None, set()
                    grid = clean(self._scan_only_empty_map(bag_reg, bag_slots))
                    if grid is None:
                        return None, set()
                    gaps, short = odd(grid)
                if not (gaps or short):
                    return grid, set()
                suspects = set(gaps)
                used_txt = f"{usage_hint[0]}/{usage_hint[1]}" if usage_hint is not None else "?"
                log(f"⚠ [{page_label}] Ảnh lưới chưa khớp (Dùng {used_txt}, thấy {grid.count(False)} ô có đồ"
                    + (", có ô trống xen giữa" if gaps else "") + "): sẽ rê kiểm tra các ô "
                    + ", ".join(f"#{i + 1}" for i in sorted(suspects)) + " thay vì coi là trống.")
                return grid, suspects

            def slot_vanished(idx: int) -> Optional[bool]:
                """Ô có đồ lúc chụp nhưng đọc hụt: chụp lại lưới (không tooltip) hai lần. True = ô đã trống thật."""
                for check in range(2):
                    grid = grid_empty_now()
                    if grid is None or self._stop_event.is_set():
                        return None
                    if not grid[idx]:
                        return False
                    if check == 0 and self._stop_event.wait(SETTLE_POLL_S):
                        return None
                return True

            def scan_visible_page(page_label: str, destroy_attempts=None, usage_hint=None) -> int:
                nonlocal switch_to_next_item
                nonlocal unconfirmed_streak
                items_found = 0
                idx = 0
                ocr_retry: dict = {}
                hover_retry: dict = {}
                page_empty: Optional[list[bool]] = None
                suspects: set = set()
                reread: set = set()
                missed: set = set()
                previous_lines: Optional[list[str]] = None

                def halt(slot_no: int, why: str) -> None:
                    self._stop_event.set()
                    msg = (f"⚠ [{page_label}] Ô #{slot_no} ({slot_position(slot_no, c.bag_cols)}): {why}. "
                           "Đã DỪNG an toàn: KHÔNG hủy, KHÔNG chuyển ô này.")
                    self.root.after(0, lambda: self.stop_auto(msg))

                def in_step(slot_no: int, step, *args, **kwargs):
                    """Một bước có thể đang dùng tốc độ nhanh; không chắc thì dừng an toàn. None = đã dừng."""
                    try:
                        return step(*args, **kwargs)
                    except Stopped:
                        return None
                    except (Unsure, layout.StopProbe, GameWindowError) as exc:
                        why = f"{exc}".rstrip(".")
                        if isinstance(self._fast, FastDestroy) and not self._stop_event.is_set():
                            if back := self._fast.put_back():
                                why += f". {back}"
                        self._stop_event.set()
                        if isinstance(self._fast, FastDestroy):
                            for row in self._fast.trail():
                                log(f"[Tốc độ] Trước khi dừng: {row}")
                        msg = (f"⚠ [{page_label}] Ô #{slot_no} ({slot_position(slot_no, c.bag_cols)}): {why}. Đã DỪNG an toàn: "
                               "KHÔNG bấm tiếp. Nếu trong game còn hộp hỏi thì bấm nút Hủy trong hộp đó, còn món trên chuột thì "
                               "đặt về chỗ cũ, rồi mới chạy lại.")
                        self.root.after(0, lambda: self.stop_auto(msg))
                        return None

                def confirm_by_hover(idx: int, cell, previous) -> Optional[tuple[str, Optional[list[str]], object]]:
                    """Rê ô `idx` rồi so món trong bộ nhớ với bảng thật: (lý do lệch hoặc rỗng, dòng trên bảng, ảnh bảng).
                    None = đã dừng."""
                    sx, sy = hover_spot(idx) or bag_slots[idx]
                    if self._wait_real_cursor_off_game():
                        return None
                    if problem := self._frida_guard_problem():
                        halt(idx + 1, problem)
                        return None
                    read = in_step(idx + 1, self._frida_read_slot, idx, sx, sy, bag_reg, previous=previous)
                    if read is None:
                        return None
                    lines = read["lines"] if read.get("game_board") and read.get("confirmed") else None
                    snap = self._layout.snapshot()
                    board = snap.board_at((sx, sy))
                    name = next((text for i, text in board[0].parts if i == 0), "") if board else ""
                    why = batch.compare(cell, lines, name)
                    if not why and not batch.same(snap, idx, cell):
                        why = "dữ liệu trong bộ nhớ đổi sau khi rê"
                    image = read["image"] if read["image"] is not None else self._grab_tooltip(self._compute_tooltip_region(sx, sy))
                    return why, lines, image

                def batch_page() -> Optional[int]:
                    """Cả lưới một lượt bằng bộ nhớ: đọc, lọc, rê đối chiếu, cất mọi món đạt, rồi mới hủy loạt món không đạt.

                    Trả số món đã xử lý như cách rê; None: thôi dùng bộ nhớ, CHƯA cất hay hủy gì ở lượt này."""
                    nonlocal switch_to_next_item
                    start = time.perf_counter()

                    def give_up(why: str) -> None:
                        batch.broken = why
                        log(f"⚠ [Lọc loạt] [{page_label}] {why}. Thôi dùng bộ nhớ, rê đọc từng món cho phần còn lại của lần "
                            "chạy này.")

                    empty, suspects = page_empty_map(page_label, usage_hint)
                    if empty is None:
                        return 0
                    mapped = time.perf_counter()
                    # Ảnh lưới và bộ nhớ phải cùng cho biết ô nào có món; game vừa sắp xếp thì hai bên có thể lệch một lúc.
                    for attempt in range(6):
                        if attempt:
                            if self._stop_event.wait(0.1):
                                return 0
                            empty = clean(self._scan_only_empty_map(bag_reg, bag_slots))
                            if empty is None:
                                return 0
                        temporary = set(self._being_destroyed_cells(bag_slots))
                        read_start = time.perf_counter()
                        try:
                            cells = batch.read(self._layout.snapshot(), range(len(bag_slots)))
                        except layout.StopProbe as exc:
                            return give_up(f"không đọc được bộ nhớ: {exc}")
                        read_ms = round((time.perf_counter() - read_start) * 1000)
                        odd = [i for i, cell in enumerate(cells) if i not in temporary and bool(cell.address) == empty[i]
                               and not (cell.address and i in suspects)]
                        if not odd:
                            break
                    else:
                        # Ảnh có hình mà bộ nhớ nói trống, và số món trong bộ nhớ khớp 'Dùng': có thứ vẽ đè lên lưới.
                        held = sum(bool(cell.address) for cell in cells)
                        if (all(not cells[i].address and not cells[i].error for i in odd) and usage_hint is not None
                                and held == min(usage_hint[0], len(cells))):
                            note_phantoms(odd, f"bộ nhớ thấy {held} món, khớp 'Dùng' {usage_hint[0]}")
                            odd = []
                    if odd:
                        return give_up("bộ nhớ và ảnh lưới không khớp ở ô " + ", ".join(f"#{i + 1}" for i in odd))

                    # 1. Lọc hết. Món không chắc thì để yên trong túi.
                    good, junk, doubts = {}, {}, {}

                    def sort_out(i: int) -> None:
                        ev = self._evaluate_tooltip_lines(list(cells[i].item.lines))
                        (good if ev.is_match else junk)[i] = ev

                    unnamed = []
                    for i, cell in enumerate(cells):
                        if i in temporary or not cell.address:
                            self._empty_count += 1
                        elif why := batch.doubt(cell):
                            doubts[i] = why
                        elif batch.unknown_skill(cell):
                            unnamed.append(i)
                        else:
                            sort_out(i)

                    # 2. Đối chiếu với bảng thật trước khi cất hay hủy món nào.
                    hover_start = time.perf_counter()
                    previous, images, hovered = None, {}, 0
                    new_kinds: dict = {}
                    for i in sorted([*good, *junk, *unnamed]):
                        if cells[i].item.kind not in batch.kinds:
                            new_kinds.setdefault(cells[i].item.kind, i)
                    wanted = [*new_kinds.values(), *(i for i in unnamed if i not in new_kinds.values()),
                              *(i for i in good if batch.key(cells[i]) not in batch.confirmed)]
                    while wanted:
                        i = wanted.pop(0)
                        if batch.key(cells[i]) in batch.confirmed:
                            continue
                        if i in unnamed and not batch.unknown_skill(cells[i]):
                            # Món trước đã cho biết tên kỹ năng này: lọc luôn, chỉ rê nếu đạt hoặc là loại mới.
                            cells[i] = batch.refresh(self._layout.snapshot(), i, cells[i])
                            if cells[i] is None:
                                return give_up(f"ô #{i + 1} đổi trong lúc đang đối chiếu")
                            unnamed.remove(i)
                            sort_out(i)
                            if i in junk and cells[i].item.kind in batch.kinds:
                                continue
                        if hover_spot(i) is None:  # Rê sẽ trúng thứ che chứ không trúng món.
                            skip(page_label, i, blocked_by(i))
                            good.pop(i, None)
                            junk.pop(i, None)
                            if i in unnamed:
                                unnamed.remove(i)
                            if cells[i].item.kind not in batch.kinds:  # Món khác cùng loại đứng ra đối chiếu thay.
                                wanted += [j for j in sorted([*good, *junk]) if cells[j].item.kind == cells[i].item.kind
                                           and j not in wanted][:1]
                            continue
                        found = confirm_by_hover(i, cells[i], previous)
                        if found is None or self._stop_event.is_set():
                            return 0
                        why, previous, images[i] = found
                        hovered += 1
                        if why:
                            return give_up(f"ô #{i + 1} không khớp với bảng thật ({why})")
                        log(f"[Lọc loạt] [{page_label}] Ô #{i + 1}: bộ nhớ khớp bảng thật: " + "; ".join(previous))
                        if i in unnamed:
                            # Vừa biết tên kỹ năng: đọc lại để có đủ dòng rồi lọc như món khác.
                            cells[i] = batch.refresh(self._layout.snapshot(), i, cells[i])
                            if cells[i] is None:
                                return give_up(f"ô #{i + 1} đổi trong lúc đang đối chiếu")
                            sort_out(i)
                    checked = time.perf_counter()
                    for i, why in doubts.items():
                        log(f"[Lọc loạt] [{page_label}] Ô #{i + 1}: {why} → để yên trong túi, không hủy.")
                    batch.doubted += len(doubts)
                    log(f"[Lọc loạt] [{page_label}] Đọc {len(cells)} ô từ bộ nhớ {read_ms} ms: {len(good)} món đạt, {len(junk)} "
                        f"không đạt, {len(doubts)} không chắc; đã rê đối chiếu {hovered} món.")

                    # 3. Cất mọi món đạt trước khi hủy bất kỳ món nào.
                    done = stored = 0
                    leave_now = False
                    for i, ev in sorted(good.items()):
                        if self._stop_event.is_set():
                            return done
                        if quota_met and vault_full:
                            leave_good(page_label, i)
                            continue
                        if self._wait_real_cursor_off_game():
                            return done
                        if not batch.same(self._layout.snapshot(), i, cells[i]):
                            log(f"[Lọc loạt] [{page_label}] Ô #{i + 1}: món vừa đổi, để yên trong túi.")
                            continue
                        self.root.after(0, lambda img=images.get(i), r=ev: self._update_preview(img, r))
                        log(f"Ô #{i + 1}: Giữ | bộ nhớ: " + " ; ".join(cells[i].item.lines))
                        image = images.get(i) or self._grab_tooltip(self._compute_tooltip_region(*bag_slots[i]))
                        kept = in_step(i + 1, self._handle_good_item, i, *bag_slots[i], image, ev, keep_slots,
                                       leave_if_full=quota_met,
                                       store=lambda k, i=i: self._batch_store(batch, i, bag_slots[i], cells[i], k, keep_slots[k]))
                        if self._stop_event.is_set():
                            return done
                        if kept == LEFT:
                            skip(page_label, i, self._fast.refused)
                            continue
                        if kept is False:
                            leave_good(page_label, i)
                            continue
                        done += 1
                        stored += 1
                        self._scanned_count += 1
                        self._kept_count += 1
                        leave_now = count_good() or leave_now
                    if self._stop_event.is_set():
                        return done
                    moved = time.perf_counter()
                    if leave_now:
                        switch_to_next_item = True
                        return done

                    # 4. Hủy loạt. Mỗi món đọc lại bộ nhớ của đúng ô đó ngay trước khi nhấc.
                    destroyed = 0
                    for i, ev in sorted(junk.items()):
                        item, (sx, sy) = cells[i].item, bag_slots[i]
                        if self._stop_event.is_set():
                            return done
                        for attempt in (1, 2):
                            step_start, closed_ms = time.perf_counter(), self._fast.closed_ms
                            sent = in_step(i + 1, self._fast_destroy_slot, i, sx, sy, list(item.lines), batch.known(i, cells[i]))
                            if sent is None:
                                return done
                            if sent or self._fast.refused or not batch.same(self._layout.snapshot(), i, cells[i]):
                                break
                            log(f"[{page_label}] Ô #{i + 1}: game chưa cho nhấc món, chưa hủy gì (lần {attempt}).")
                        if not sent:
                            if self._fast.refused:
                                skip(page_label, i, self._fast.refused)
                                continue
                            if batch.same(self._layout.snapshot(), i, cells[i]):
                                halt(i + 1, "2 lần game không cho nhấc món")
                                return done
                            log(f"[Lọc loạt] [{page_label}] Ô #{i + 1}: món trong ô đã đổi sau khi lọc → không hủy, lượt sau đọc lại.")
                            continue
                        done += 1
                        destroyed += 1
                        self._scanned_count += 1
                        self._destroyed_count += 1
                        destroy_attempts.append((sx, sy))
                        note_destroy(i, usage_hint[0] - len(destroy_attempts)
                                     if usage_hint is not None and c.keep_move_mode == "leave" else None)
                        rhythm = self._fast.describe() + (f", hộp trước đóng {self._fast.closed_ms} ms"
                                                          if self._fast.closed_ms is not None and closed_ms is not None else "")
                        log(f"[{page_label}] Ô #{i + 1}: Hủy ({ev.summary}) | {round((time.perf_counter() - step_start) * 1000)} ms | "
                            f"{item.name} | bộ nhớ: {' ; '.join(item.lines)} | hủy: {rhythm}")
                        self.root.after(0, self._update_stats_lbl)
                    if in_step(len(bag_slots), lambda: self._fast.settle() or True) is None:
                        return done
                    end = time.perf_counter()
                    log(f"[Lọc loạt] [{page_label}] Thời gian: chụp lưới {mapped - start:.1f} s, đọc bộ nhớ và lọc "
                        f"{hover_start - mapped:.1f} s, rê đối chiếu {hovered} món {checked - hover_start:.1f} s, cất {stored} món "
                        f"{moved - checked:.1f} s, hủy {destroyed} món {end - moved:.1f} s"
                        + (f" ({(end - moved) / destroyed:.2f} s mỗi món)" if destroyed else "") + ".")
                    return done

                if batch is not None and not batch.broken and isinstance(self._fast, FastDestroy) and destroy_attempts is not None:
                    if (handled := batch_page()) is not None:
                        return handled

                while idx < len(bag_slots):
                    if self._stop_event.is_set() or switch_to_next_item:
                        return items_found

                    if self._yield_if_user_active():
                        continue

                    sx, sy = bag_slots[idx]

                    if c.frida_text_mode:
                        # Ô trống: MỘT ảnh cả lưới chụp khi không có tooltip (tooltip ô trước từng che ô #6).
                        # Trong một trang, đồ chỉ rời ô đã xử lý (hủy/chuyển) nên bản đồ vẫn đúng cho các ô sau.
                        if page_empty is None:
                            page_empty, suspects = page_empty_map(page_label, usage_hint)
                            if page_empty is None:
                                return items_found
                        suspect = idx in suspects
                        if page_empty[idx] and not suspect:
                            self._empty_count += 1
                            self.root.after(0, self._update_stats_lbl)
                            idx += 1
                            continue
                        if no_mouse and self._wait_real_cursor_off_game():
                            return items_found
                        problem = self._frida_guard_problem()
                        if problem:
                            halt(idx + 1, problem)
                            return items_found
                        hx, hy = sx, sy
                        if isinstance(self._fast, FastDestroy):
                            spot = in_step(idx + 1, lambda: (hover_spot(idx),))
                            if spot is None:
                                return items_found
                            if spot[0] is None:
                                skip(page_label, idx, blocked_by(idx))
                                idx += 1
                                continue
                            hx, hy = spot[0]  # Tâm ô, hoặc chỗ còn hở khi tâm bị che.
                        read = in_step(idx + 1, self._frida_read_slot, idx, hx, hy, bag_reg, previous=previous_lines,
                                       suspect_empty=suspect)
                        if read is None:
                            return items_found
                        if read.get("being_destroyed"):
                            log(f"[{page_label}] Ô #{idx + 1}: ô tạm 'Đang tiêu hủy' của game, không phải món → không bấm, "
                                "chờ ô tự mất.")
                            for _ in range(settle_polls(DESTROY_SETTLE_MAX_S) + 1):
                                grid = grid_empty_now()
                                if grid is None or self._stop_event.is_set():
                                    return items_found
                                if grid[idx] or self._stop_event.wait(SETTLE_POLL_S):
                                    break
                            if self._stop_event.is_set():
                                return items_found
                            if not grid[idx]:
                                halt(idx + 1, "ô tạm 'Đang tiêu hủy' chưa tự mất")
                                return items_found
                            self._empty_count += 1
                            self.root.after(0, self._update_stats_lbl)
                            previous_lines = None
                            idx += 1
                            continue
                        if suspect and read.get("empty"):
                            log(f"[{page_label}] Ô #{idx + 1}: rê kiểm tra không có tooltip, ảnh vẫn trống → trống thật.")
                            self._empty_count += 1
                            self.root.after(0, self._update_stats_lbl)
                            idx += 1
                            continue
                        guard_problem = self._frida_guard_problem()
                        problem = frida_read_problem(read) or guard_problem
                        if problem:
                            if (read.get("lines") is None and not read.get("conflict") and not guard_problem
                                    and not suspect):
                                # Ô có đồ lúc chụp mà không có tooltip: món có thể vừa biến mất (Hủy trễ). Chỉ coi là
                                # trống khi ảnh lưới chụp lại xác nhận; còn đồ thì rê lại một lượt, vẫn hụt thì DỪNG.
                                gone = slot_vanished(idx)
                                if gone is None:
                                    return items_found
                                if gone:
                                    log(f"[{page_label}] Ô #{idx + 1}: có đồ lúc chụp lưới nhưng chụp lại đã trống "
                                        "(món vừa biến mất) → không bấm gì ô này.")
                                    self._empty_count += 1
                                    self.root.after(0, self._update_stats_lbl)
                                    previous_lines = None
                                    idx += 1
                                    continue
                                if idx not in reread:
                                    reread.add(idx)
                                    log(f"[{page_label}] Ô #{idx + 1}: chụp lại vẫn có đồ nhưng chưa đọc được tooltip → "
                                        "rê đọc lại một lượt.")
                                    previous_lines = None
                                    continue
                            log(f"[{page_label}] Ô #{idx + 1}: chi tiết các lần rê Frida: {read.get('attempts')}")
                            halt(idx + 1, problem)
                            return items_found
                        slot_start = time.perf_counter() - read["slot_ms"] / 1000
                        lines, raw_img = read["lines"], read["image"]
                        mode = (f"Frida{' + bảng game' if read.get('game_board') else ''}, chờ {read['wait_ms']} ms, "
                                f"thử lại {read['retries']}")
                        if raw_img is None:
                            mode += f", bảng {read['board_ms']} ms"
                        previous_lines = lines
                    else:
                        # Ô trống lúc đầu trang mà giờ có hình là ô tạm 'Đang tiêu hủy' của món vừa Hủy, không phải món.
                        if page_empty is None:
                            page_empty = [bool(self._is_slot_empty_fast(x, y)) for x, y in bag_slots]
                        # Kiểm tra nhanh trong 2ms: nếu ô trống thì bỏ qua ngay, không mất thời gian rê chuột + OCR
                        if page_empty[idx] or self._is_slot_empty_fast(sx, sy):
                            self._empty_count += 1
                            self.root.after(0, self._update_stats_lbl)
                            idx += 1
                            continue

                        if no_mouse and self._wait_real_cursor_off_game():
                            return items_found
                        slot_start = time.perf_counter()
                        tt_reg = self._compute_tooltip_region(sx, sy)
                        self._validate_coordinate("Vùng ảnh Tooltip", tt_reg, self._game_geometry()[1], get_monitor_rects())
                        before_arr = np.array(self._grab_tooltip(tt_reg).convert("RGB"))

                        self._do_move(min(bag_reg[0] + bag_reg[2] - 1, sx + 2), sy)
                        time.sleep(0.015)
                        self._do_move(sx, sy)

                        # Đợi thông minh: vừa thấy tooltip mới hiện đủ chữ xanh là đọc NGAY (thường chỉ 0.16-0.25s thay vì chờ cứng 0.6-1.1s!)
                        min_wait = min(0.14, c.hover_delay)
                        if self._sleep_with_yield(min_wait):
                            if self._stop_event.is_set():
                                return items_found
                            continue

                        raw_img = self._grab_tooltip(tt_reg)
                        tooltip_changed = False
                        deadline_tt = time.perf_counter() + max(0.0, c.hover_delay - min_wait)
                        while time.perf_counter() < deadline_tt:
                            green_px, diff_val = BagFilterTab._tooltip_change(before_arr, raw_img, c.tooltip_mode)
                            tooltip_changed = tooltip_changed or diff_val >= 3.0
                            if green_px >= 45 and diff_val >= 3.0:
                                break
                            if self._sleep_with_yield(0.045):
                                if self._stop_event.is_set():
                                    return items_found
                                raw_img = None
                                break
                            raw_img = self._grab_tooltip(tt_reg)

                        if raw_img is None:
                            continue
                        if no_mouse and not tooltip_changed:
                            tooltip_changed = BagFilterTab._tooltip_change(before_arr, raw_img, c.tooltip_mode)[1] >= 3.0
                        if no_mouse and not tooltip_changed:
                            # Rê ảo chưa làm tooltip đổi: ảnh có thể là tooltip cũ của ô khác → không đọc, không hủy.
                            if hover_retry.get(idx, 0) < 2:
                                hover_retry[idx] = hover_retry.get(idx, 0) + 1
                                self._do_move(bag_reg[0] + self._px(40), bag_reg[1] - self._px(17))  # Ra dòng 'Dùng' cho tooltip cũ tắt.
                                if self._stop_event.wait(0.2):
                                    return items_found
                                continue
                            unconfirmed_streak += 1
                            self.root.after(0, lambda pl=page_label, i=idx + 1, p=(sx, sy): self._log(
                                f"⚠ {LOG_PREFIX} [{pl}] Ô #{i} {p} px: rê ảo 3 lần mà tooltip không đổi → bỏ qua, KHÔNG hủy."))
                            if unconfirmed_streak >= NO_MOUSE_MAX_UNCONFIRMED:
                                raise ValueError(
                                    f"{LOG_PREFIX} {unconfirmed_streak} ô liên tiếp không hiện tooltip khi rê ảo: game có "
                                    "thể không nhận rê ảo ở Túi B. Đã dừng, không hủy ô nào trong số đó; hãy chạy "
                                    "'Rê ảo ô #1' hoặc tắt chế độ Không chiếm chuột."
                                )
                            idx += 1
                            continue
                        unconfirmed_streak = 0
                        lines, mode = self._read_bag_tooltip(raw_img)

                    # Kiểm tra lần cuối trước khi click hủy/kéo đồ xem bạn có vừa cướp chuột không
                    if self._yield_if_user_active():
                        continue
                    if no_mouse and self._real_cursor_on_game():
                        continue  # Game nhận cả chuột thật: tooltip vừa đọc có thể của ô khác → rê lại ô này.

                    total_chars = sum(len(l.strip()) for l in lines)
                    if mode != SKILL_ONLY and (len(lines) < 2 or total_chars < 12):
                        # Ô có đồ nhưng tooltip chưa hiện/OCR hụt → thử lại tối đa 2 lần (rê chuột lại + chờ lâu hơn) thay vì bỏ sót
                        if ocr_retry.get(idx, 0) < 2:
                            ocr_retry[idx] = ocr_retry.get(idx, 0) + 1
                            self._do_move(sx + self._px(25), sy + self._px(25))
                            self._sleep_with_yield(0.15)
                            continue
                        gone = slot_vanished(idx)
                        if gone is None:
                            return items_found
                        if not gone:
                            halt(idx + 1, f"ô vẫn có đồ nhưng không đọc được tooltip sau {ocr_retry[idx] + 1} lần rê")
                            return items_found
                        log(f"[{page_label}] Ô #{idx + 1}: chụp lại lưới đã trống (món vừa biến mất) → không bấm gì ô này.")
                        self._empty_count += 1
                        self.root.after(0, self._update_stats_lbl)
                        idx += 1
                        continue

                    items_found += 1
                    self._scanned_count += 1
                    ev = self._evaluate_tooltip_lines(lines)
                    if ev.is_match and raw_img is None:
                        raw_img = self._grab_tooltip(self._compute_tooltip_region(sx, sy))  # Để lưu ảnh đồ ngon.
                    self.root.after(0, lambda img=raw_img, r=ev: self._update_preview(img, r))

                    ms = round((time.perf_counter() - slot_start) * 1000)
                    extra_ocr = f" | {ms} ms ({mode}) | {'Frida' if c.frida_text_mode else 'OCR'}: " + " ; ".join(lines)
                    if ev.is_match:
                        self.root.after(0, lambda i=idx + 1, ex=extra_ocr: self._log(f"Ô #{i}: Giữ{ex}"))
                        if quota_met and vault_full:
                            kept = False
                        else:
                            # Chỉ ép chuột phải khi sẽ chuyển đồ sang Đế Vương (chế độ 'Giữ nguyên trong Túi B' không cần)
                            self._exit_destroy_mode(force=c.keep_move_mode != "leave")
                            kept = self._handle_good_item(idx, sx, sy, raw_img, ev, keep_slots, leave_if_full=quota_met)
                        if self._stop_event.is_set():
                            return items_found
                        if kept is False:
                            items_found -= 1  # Vẫn nằm trong túi: không tính là đã xử lý.
                            leave_good(page_label, idx)
                        else:
                            self._kept_count += 1
                            # Chỉ chuyển món khi 'Lấy(0=∞)' > 0 và đã đủ số lượng; đặt 0 thì lọc lấy hết mọi món ngon!
                            if count_good():
                                switch_to_next_item = True
                                return items_found
                    else:
                        fast = self._fast if isinstance(self._fast, FastDestroy) else None
                        step_start = time.perf_counter()
                        if fast is not None:
                            closed_ms, waited = fast.closed_ms, self._hidden_count
                            sent = in_step(idx + 1, self._fast_destroy_slot, idx, sx, sy, lines)
                            if sent is None:
                                return items_found
                            if not sent:
                                # Chưa hủy gì: bảng vừa đổi hoặc game bỏ qua cú bấm món. Rê đọc lại từ đầu đúng một lần.
                                items_found -= 1
                                self._scanned_count -= 1
                                if fast.refused:
                                    skip(page_label, idx, fast.refused)
                                    previous_lines = None
                                    idx += 1
                                    continue
                                if self._hidden_count != waited:
                                    log(f"[{page_label}] Ô #{idx + 1}: vừa phải chờ game, chưa hủy gì → rê đọc lại.")
                                    previous_lines = None
                                    continue
                                if idx in missed:
                                    halt(idx + 1, "2 lần bảng món đổi ngay trước khi hủy hoặc game không cho nhấc món")
                                    return items_found
                                missed.add(idx)
                                log(f"[{page_label}] Ô #{idx + 1}: chưa nhấc được đúng món vừa đọc → rê đọc lại, chưa hủy gì.")
                                previous_lines = None
                                continue
                            rhythm = fast.describe() + (f", hộp trước đóng {closed_ms} ms" if closed_ms is not None else "")
                        else:
                            self._perform_destroy_slot(sx, sy)
                            rhythm = f"tốc độ cũ {round((time.perf_counter() - step_start) * 1000)} ms"
                        extra_ocr += f" | hủy: {rhythm}"
                        if destroy_attempts is not None:
                            destroy_attempts.append((sx, sy))
                        note_destroy(idx, usage_hint[0] - len(destroy_attempts)
                                     if usage_hint is not None and destroy_attempts is not None
                                     and c.keep_move_mode == "leave" else None)
                        self._destroyed_count += 1
                        self.root.after(
                            0,
                            lambda pl=page_label, i=idx + 1, s=ev.summary, ex=extra_ocr: self._log(f"[{pl}] Ô #{i}: Hủy ({s}){ex}"),
                        )

                    self.root.after(0, self._update_stats_lbl)
                    idx += 1
                if isinstance(self._fast, FastDestroy) and in_step(len(bag_slots), lambda: self._fast.settle() or True) is None:
                    return items_found
                return items_found

            total_visible = len(bag_slots)  # 35 ô (7x5)

            def buy_and_wait_for_items(prev_filled: int) -> Optional[int]:
                nonlocal quota_met, vault_full
                quota_met = vault_full = False  # Túi đã lọc hết, món đạt từ đây là của món mới.
                if not self._purchase_problem():
                    bought = self._buy_recovering(read_usage)
                    return prev_filled + max(1, min(int(c.buy_qty_value), bought[0])) if bought else None
                return self._buy_and_wait_for_items(bag_reg, prev_filled)

            def slow_down(label: str) -> None:
                """Game bỏ qua lệnh Hủy trong lúc chạy nhanh: phần còn lại của lần chạy này về tốc độ cũ."""
                if isinstance(self._fast, FastDestroy):
                    self._fast = None
                    log(f"⚠ [Tốc độ] {label}: game chưa hủy hết các món vừa bấm → về tốc độ cũ cho phần còn lại.")

            self._return_left()
            self._check_leftover()
            self._close_leftover_popup()
            if not confirm_previous_destroys():
                return
            while not self._stop_event.is_set():
                if not wait_temp_cells_gone("Túi B"):
                    return
                # 1. Đọc số ô đang dùng 'Dùng: X/130' và đếm số ô đang hiện trên 35 ô đầu
                usage = settled_usage() if counter is not None else self._read_bag_usage(bag_reg)
                if self._stop_event.is_set():
                    return
                filled_now = filled_slots()
                if usage is not None and usage[0] == 0 and filled_now > 0:
                    filled_now = recheck_ghost_slots(usage)
                    if filled_now is None or self._stop_event.is_set():
                        return
                    usage = read_usage() if filled_now else usage
                    if self._stop_event.is_set():
                        return

                if usage is not None:
                    used_cnt, total_cap = usage
                    free_slots = total_cap - used_cnt
                    # Túi trống hoàn toàn thì luôn được mua (không thể trống hơn được nữa), kể cả khi SL mua > sức chứa túi
                    can_buy_now = free_slots >= c.buy_qty_value or used_cnt == 0
                    if used_cnt == 0 and total_cap < c.buy_qty_value and not warned_small_bag:
                        warned_small_bag = True
                        self.root.after(
                            0,
                            lambda tc=total_cap, q=c.buy_qty_value: self._log(
                                f"⚠ Túi B chỉ có {tc} ô nhưng SL mua là {q} → Nên giảm SL xuống <= {tc}!"
                            ),
                        )
                    # Nếu túi còn đồ (used > 0) nhưng 35 ô đầu chưa đầy và KHÔNG đủ chỗ trống mua 100 cái -> sắp xếp dồn lên để lọc tiếp
                    if used_cnt > 0 and not can_buy_now:
                        if filled_now == 0 and c.page_mode == "sort" and placed(c, "sort_btn_point"):
                            self.root.after(
                                0,
                                lambda u=used_cnt, tc=total_cap: self._log(
                                    f"Túi đang có {u}/{tc} (chưa đủ {c.buy_qty_value} ô trống) → Bấm Sắp xếp để dồn đồ lên lọc..."
                                ),
                            )
                            self._do_click(*layout_point(self, layout.SORT, c.sort_btn_point))
                            if self._stop_event.wait(0.65):
                                return
                            filled_now = filled_slots()
                            if no_mouse and filled_now == 0:
                                self.root.after(0, lambda: self._log(
                                    f"⚠ {LOG_PREFIX} Đã bấm Sắp xếp ngầm nhưng lưới vẫn trống: game có thể không "
                                    "nhận click ngầm vào nút Sắp xếp (tool sẽ tự dừng nếu không có tiến triển)."))
                    elif can_buy_now and filled_now == 0:
                        # Chỉ mua khi lưới Túi B đã lọc HẾT (rỗng) → không bỏ sót đồ chưa lọc. Món vừa Hủy có thể vẫn
                        # tính trong 'Dùng' vài giây: chờ 'Dùng' về 0 (có giới hạn), không mua khi còn món chưa thấy.
                        usage2 = settled_usage(expected=0)
                        if self._stop_event.is_set():
                            return
                        filled2 = filled_slots()
                        if filled2 and usage2 is not None and usage2[0] == 0:
                            filled2 = recheck_ghost_slots(usage2)
                            if filled2 is None or self._stop_event.is_set():
                                return
                        if filled2:
                            continue  # Lưới lại thấy đồ → lọc tiếp, không mua.
                        if counter is not None and counter.verified and usage2 is not None:
                            # Trước khi MUA: OCR (nếu đọc được) phải khớp bộ đếm Frida.
                            ocr_now = ocr_usage()
                            if ocr_now is not None and ocr_now != usage2:
                                if self._stop_event.wait(0.5):
                                    return
                                usage2, ocr_now = settled_usage(expected=0), ocr_usage()
                                if self._stop_event.is_set():
                                    return
                                if ocr_now is not None and ocr_now != usage2:
                                    stop_safely(f"⚠ Trước khi mua: Frida 'Dùng' {usage2} khác OCR {ocr_now}. "
                                                "Đã DỪNG an toàn: KHÔNG mua, KHÔNG hủy.")
                                    return
                        if usage2 is None or usage2[0] != 0:
                            u_txt = f"{usage2[0]}/{usage2[1]}" if usage2 is not None else "không đọc được"
                            if usage2 is not None and c.page_mode == "sort" and placed(c, "sort_btn_point") and not buy_guard_sorted:
                                buy_guard_sorted = True
                                log(f"Dùng {u_txt} nhưng lưới không thấy món nào → bấm Sắp xếp một lần rồi kiểm tra lại "
                                    "(chưa mua).")
                                self._do_click(*layout_point(self, layout.SORT, c.sort_btn_point))
                                if self._stop_event.wait(0.65):
                                    return
                                continue
                            stop_safely(f"Túi B: Dùng {u_txt} nhưng lưới không thấy món nào sau khi chờ"
                                        + (" và Sắp xếp" if buy_guard_sorted else "") + ". Chưa xác nhận túi trống: "
                                        "KHÔNG mua thêm, KHÔNG hủy. Kiểm tra túi trong game rồi chạy lại.")
                            return
                        buy_guard_sorted = False
                        used_cnt, total_cap = usage2
                        free_slots = total_cap - used_cnt
                        if not c.auto_buy_enabled:
                            self.root.after(
                                0,
                                lambda u=used_cnt, tc=total_cap: self.stop_auto(
                                    f"Túi còn {u}/{tc} ô và đang tắt Tự mua."
                                ),
                            )
                            return
                        if c.max_batches > 0 and self._batch_count >= c.max_batches:
                            self.root.after(0, lambda: self.stop_auto(f"Đã hoàn thành {c.max_batches} đợt mua & lọc!"))
                            return
                        self.root.after(
                            0,
                            lambda u=used_cnt, tc=total_cap, fr=free_slots, q=c.buy_qty_value: self._log(
                                f"Túi {u}/{tc} (trống {fr} >= {q} ô) → Chuyển sang mua {q} cái..."
                            ),
                        )
                        filled_after = buy_and_wait_for_items(filled_now)
                        if filled_after is None:
                            return
                        if filled_after <= filled_now:
                            self.root.after(
                                0,
                                lambda f=filled_after: self.stop_auto(
                                    f"Đã bấm Mua nhưng sau 15s chưa thấy đồ về ({f}/{total_visible} ô). KHÔNG mua lại; "
                                    "hãy kiểm tra túi/KNB trong game rồi chạy lại."
                                ),
                            )
                            return
                        continue
                else:
                    # Fallback nếu không đọc được dòng X/130: chỉ mua khi 35 ô đầu có <= 30 ô (đảm bảo còn >= 100 ô trống trên 130)
                    if filled_now == 0:
                        if not c.auto_buy_enabled:
                            self.root.after(0, lambda: self.stop_auto("Túi đã lọc hết và đang tắt Tự mua."))
                            return
                        if c.max_batches > 0 and self._batch_count >= c.max_batches:
                            self.root.after(0, lambda: self.stop_auto(f"Đã hoàn thành {c.max_batches} đợt mua & lọc!"))
                            return
                        self.root.after(
                            0,
                            lambda f=filled_now, q=c.buy_qty_value: self._log(
                                f"Túi còn {f} ô (đủ chỗ trống mua {q} cái) → Chuyển sang mua..."
                            ),
                        )
                        filled_after = buy_and_wait_for_items(filled_now)
                        if filled_after is None:
                            return
                        if filled_after <= filled_now:
                            self.root.after(0, lambda: self.stop_auto("Đã bấm Mua nhưng sau 15s chưa thấy đồ về. KHÔNG "
                                                                      "mua lại; hãy kiểm tra túi/KNB rồi chạy lại."))
                            return
                        continue

                # Chống lặp vô hạn: túi trống mà không mua được (VD: SL mua > số ô trống) → dừng và báo rõ lý do
                if filled_now == 0 and (usage is None or usage[0] == 0):
                    empty_batches += 1
                    if empty_batches >= 3:
                        u_txt = f"{usage[0]}/{usage[1]}" if usage is not None else "không đọc được"
                        self.root.after(
                            0,
                            lambda ut=u_txt, q=c.buy_qty_value: self.stop_auto(
                                f"Túi B trống nhưng không mua được (Dùng: {ut}, SL mua: {q}). "
                                f"Kiểm tra: SL mua <= sức chứa túi, bật 'Tự mua', vị trí nút Mua."
                            ),
                        )
                        return
                    if self._stop_event.wait(0.5):
                        return
                    continue
                empty_batches = 0
                self._batch_count += 1
                self.root.after(0, lambda b=self._batch_count, f=filled_now: self._log(f"--- Bắt đầu đợt #{b} (đã đủ {f}/{total_visible} ô) ---"))

                if c.page_mode == "sort" and placed(c, "sort_btn_point"):
                    def usage_text(value):
                        return f"{value[0]}/{value[1]}" if value is not None else "không đọc được"

                    # Sau khi dồn đồ, lưới có thể vẫn đầy dù đã lọc hết một trang.
                    before = usage
                    max_rounds = 24
                    idle_rounds = 0  # Số lượt liền không làm được món nào vì mọi món còn lại đều phải để lại.
                    stuck_sorts = 0  # Số lượt Hủy kẹt LIÊN TIẾP mà 'Dùng' không giảm (đã xử lý bằng Sắp xếp + đọc lại).

                    def sort_after_stuck(label: str, what: str) -> bool:
                        """Hủy kẹt: Sắp xếp rồi lượt sau đọc lại cả lưới bằng tooltip (không Hủy lại theo tọa độ cũ).
                        Lượt kẹt mà 'Dùng' sau Sắp xếp nhỏ hơn đầu lượt là có tiến triển: không tính vào giới hạn.
                        False = đã dừng (hết số lượt cho phép, hoặc bị dừng)."""
                        nonlocal stuck_sorts, before
                        slow_down(label)
                        if stuck_sorts >= DESTROY_STUCK_SORT_RETRIES:
                            return False
                        start = before
                        log(f"⚠ [{label}] {what} → bấm Sắp xếp rồi đọc lại cả lưới Túi B từng ô (món đạt vẫn giữ, "
                            "món không đạt mới Hủy; KHÔNG Hủy lại theo ô cũ).")
                        clear_pending_destroys()  # Món kẹt được đọc lại như món thật, không còn là 'đang chờ xóa'.
                        self._do_click(*layout_point(self, layout.SORT, c.sort_btn_point))
                        if self._stop_event.wait(0.65) or not wait_temp_cells_gone(label):
                            return False
                        before = settled_usage()
                        if self._stop_event.is_set():
                            return False
                        progressed = start is not None and before is not None and before[0] < start[0]
                        if progressed:
                            stuck_sorts = 0
                            note = "có tiến triển, không tính vào giới hạn kẹt"
                        else:
                            stuck_sorts += 1
                            note = f"KHÔNG giảm: lượt kẹt liên tiếp {stuck_sorts}/{DESTROY_STUCK_SORT_RETRIES}"
                        log(f"[{label}] Sau Sắp xếp: Dùng {usage_text(start)} → {usage_text(before)} ({usage_src()}), "
                            f"{note} → lọc tiếp.")
                        return True

                    for sort_round in range(1, max_rounds + 1):
                        if self._stop_event.is_set():
                            return
                        label = f"Đợt {self._batch_count}-Lượt {sort_round}"
                        attempts = []
                        skipped.clear()
                        round_start = time.perf_counter()
                        scanned = scan_visible_page(label, attempts, usage_hint=before)
                        scan_end = time.perf_counter()
                        if self._stop_event.is_set():
                            return
                        self._exit_destroy_mode()
                        # Bộ đếm Hủy chỉ ghi nhận lệnh; game trễ vài giây mới xóa hẳn món. Chờ (có giới hạn) tới khi
                        # mọi ô vừa Hủy trống hẳn rồi mới Sắp xếp, để món đang chờ xóa không bị Sắp xếp đổi chỗ rồi
                        # đọc lại.
                        expected = None
                        if before is not None and c.keep_move_mode == "leave":
                            expected = before[0] - len(attempts)
                        # Kiểu cất vào Đế Vương: mọi món đã đọc đều rời túi (hủy hoặc chuyển). Chỉ dùng để chờ ô tạm nằm
                        # ngoài phần lưới đang hiện, không dùng để kết luận kẹt.
                        settle_to = expected if expected is not None or before is None else before[0] - scanned
                        pending = wait_destroyed_cleared(label, attempts, settle_to)
                        if pending is None:
                            return
                        gone_at = time.perf_counter()
                        if pending:
                            if sort_after_stuck(label, f"Sau {DESTROY_SETTLE_MAX_S:.0f} s vẫn thấy đồ ở ô đã bấm Hủy "
                                                       f"{pending_cells(pending)} (game chưa hủy: lag/kẹt)"):
                                continue
                            if not self._stop_event.is_set():
                                stop_destroy_unconfirmed(label, pending, stuck_sorts)
                            return
                        if not wait_temp_cells_gone(label):
                            return
                        if counter is None or not counter.verified or expected is None:
                            clear_pending_destroys()  # Có bộ đếm: chỉ xóa ghi nhận sau khi số cũng khớp (bên dưới).
                        removed = bool(attempts)
                        nothing_to_sort = scanned == 0 and before is not None and before[0] == 0
                        if not switch_to_next_item and not nothing_to_sort:
                            self._do_click(*layout_point(self, layout.SORT, c.sort_btn_point))
                            # Tốc độ nhanh: lượt sau chờ tới khi lưới đủ số món theo 'Dùng' rồi mới đọc ô nào.
                            if self._stop_event.wait(0.15 if isinstance(self._fast, FastDestroy) else 0.65):
                                return
                        after = settled_usage(expected)
                        if self._stop_event.is_set():
                            return
                        if (expected is not None and after is not None and after[0] != expected
                                and counter is not None and counter.verified):
                            # Bộ đếm Frida chính xác: số dư = còn món chờ xóa (vị trí không biết) hoặc Hủy hụt.
                            if sort_after_stuck(label, f"Sau khi Hủy {len(attempts)} món, Dùng (Frida) là "
                                                       f"{after[0]}/{after[1]} thay vì {expected} (Hủy hụt/kẹt hoặc 'Dùng' "
                                                       "trễ)"):
                                continue
                            if self._stop_event.is_set():
                                return
                            stop_safely(f"⚠ [{label}] Sau khi Hủy {len(attempts)} món, Dùng (Frida) là {after[0]}/{after[1]} "
                                        f"thay vì {expected}: 'Dùng' chưa giảm đủ (còn món chờ xóa hoặc lệnh Hủy hụt), "
                                        f"đã Sắp xếp rồi đọc lại cả lưới {stuck_sorts} lượt kẹt liên tiếp mà 'Dùng' không "
                                        "giảm. "
                                        "Đã DỪNG an toàn: KHÔNG quét lại, KHÔNG hủy lại, KHÔNG mua.")
                            return
                        clear_pending_destroys()
                        stuck_sorts = 0  # Lượt này Hủy đã được xác nhận: đếm lại số lượt kẹt liên tiếp từ đầu.
                        kept = scanned - len(attempts)
                        summary = (f"[{label}] Dùng: {usage_text(before)} → {usage_text(after)}"
                                   f" | Quét {scanned}, lệnh Hủy {len(attempts)}, Giữ {kept}")
                        self.root.after(0, lambda msg=summary: self._log(msg))
                        now = time.perf_counter()
                        log(f"[{label}] Thời gian: đọc và hủy {scan_end - round_start:.1f} s"
                            + (f" ({(scan_end - round_start) / scanned:.2f} s mỗi món)" if scanned else "")
                            + f", chờ món vừa hủy biến mất {gone_at - scan_end:.1f} s, sắp xếp và đếm lại {now - gone_at:.1f} s, "
                            f"cả lượt {now - round_start:.1f} s.")
                        if switch_to_next_item:
                            self.root.after(0, lambda: self._log("Dừng lọc vì đã đủ đồ ngon, chuyển món."))
                            break

                        visible = filled_slots()
                        if not visible and (after is None or after[0] == 0):
                            self.root.after(0, lambda: self._log("Dừng lọc vì lưới Túi B đã trống."))
                            break
                        if before is not None and after is not None:
                            progress = after[0] < before[0] or removed
                        else:
                            progress = removed or (kept > 0 and c.keep_move_mode != "leave")
                        if progress:
                            idle_rounds = 0
                        elif skipped and idle_rounds < IDLE_ROUNDS:
                            idle_rounds += 1
                            log(f"[{label}] Chưa làm được món nào: còn {len(skipped)} món phải để lại. Chờ {IDLE_WAIT_S:.0f} s rồi "
                                f"thử lại ({idle_rounds}/{IDLE_ROUNDS}).")
                            if self._stop_event.wait(IDLE_WAIT_S):
                                return
                        else:
                            reason = (f"{label}: Túi B bị kẹt, số món không giảm hoặc không đọc được "
                                      "và không xác nhận được tiến triển. Dừng để bảo toàn đồ còn lại.")
                            doubted = batch is not None and batch.doubted > 0
                            if skipped and not scanned:
                                reason = (f"{label}: không còn món nào làm được. Đã thử lại {idle_rounds} lượt: "
                                          + "; ".join(f"ô #{i + 1}: {why}" for i, why in sorted(skipped.items())[:5])
                                          + ". Đã DỪNG, không hủy, không mua thêm.")
                            elif (doubted or vault_full) and not scanned:
                                what = " hoặc ".join(["món tool không chắc"] * doubted
                                                     + ["món đạt mà Túi Đế Vương hết chỗ"] * vault_full)
                                reason = (f"{label}: các món còn lại trên lưới đều là {what}, để yên trong túi (lý do từng món ở "
                                          "trên). Đã DỪNG, không hủy, không mua thêm.")
                            self.root.after(0, lambda msg=reason: self.stop_auto(msg))
                            return
                        before = after
                    else:
                        self.root.after(0, lambda: self.stop_auto(
                            f"Túi B vẫn còn đồ sau {max_rounds} lượt. Dừng để bảo toàn đồ còn lại."
                        ))
                        return
                elif c.page_mode == "scroll":
                    for p in range(1, c.scroll_pages + 1):
                        if self._stop_event.is_set():
                            return
                        if switch_to_next_item:
                            break
                        scan_visible_page(f"Đợt {self._batch_count}-Trang {p}/{c.scroll_pages}")
                        if self._stop_event.is_set():
                            return
                        if switch_to_next_item:
                            break
                        if p < c.scroll_pages:
                            self.root.after(0, lambda n=c.scroll_notches: self._log(f"Lăn chuột xuống {n} nấc..."))
                            self._do_scroll(bag_mid_x, bag_mid_y, -c.scroll_notches)
                            if self._stop_event.wait(0.35):
                                return
                    self.root.after(0, lambda: self._log("Lăn chuột ngược lên đầu túi..."))
                    self._do_scroll(bag_mid_x, bag_mid_y, c.scroll_notches * c.scroll_pages + 10)
                    if self._stop_event.wait(0.45):
                        return
                else:
                    scan_visible_page(f"Đợt {self._batch_count}")
                    if self._stop_event.is_set():
                        return

                # Xử lý chuyển sang món tiếp theo trong Hàng đợi Thương Thành nếu đã săn đủ món hiện tại
                if switch_to_next_item:
                    switch_to_next_item = False
                    good_for_current = 0
                    # AN TOÀN TUYỆT ĐỐI: Nếu đang để 'Giữ nguyên trong Túi B' thì TUYỆT ĐỐI KHÔNG hủy nhanh túi B!
                    if c.keep_move_mode == "leave":
                        self.root.after(
                            0,
                            lambda: self.stop_auto(
                                "🎉 Đã tìm thấy đồ ngon (đang giữ trong Túi B)! Dừng lại để bạn tự cất đồ an toàn."
                            ),
                        )
                        return
                    if c.current_shop_index + 1 >= len(c.shop_items):
                        c.current_shop_index = 0
                        c.save()
                        self.root.after(0, self._refresh_shop_items_list)
                        self.root.after(
                            0,
                            lambda n=len(c.shop_items): self.stop_auto(
                                f"🎉 ĐÃ SĂN ĐỦ TOÀN BỘ {n} MÓN TRONG HÀNG ĐỢI THƯƠNG THÀNH!"
                            ),
                        )
                        return
                    advance_shop_item()
                    fast_clear_remaining_bag()
                    if self._stop_event.is_set():
                        return
                    continue

                if quota_met:
                    continue  # Đã lọc xong lô cũ và chuyển món: đầu vòng quyết định mua, như khi chuyển món ở tốc độ cũ.
                if not c.auto_buy_enabled:
                    self.root.after(0, lambda: self.stop_auto("Đã lọc xong toàn bộ Túi B!"))
                    return
                if c.max_batches > 0 and self._batch_count >= c.max_batches:
                    self.root.after(0, lambda: self.stop_auto(f"Đã hoàn thành {c.max_batches} đợt mua & lọc!"))
                    return
        except Stopped:
            self.root.after(0, lambda: self.stop_auto("Đã dừng."))
        except Exception as exc:
            err = str(exc)
            self.root.after(0, lambda: self.stop_auto(f"Lỗi: {err}"))
        finally:
            self._wait_hidden = False
            try:
                session.close()
            except Exception as exc:
                self._log_from_thread(f"{LOG_PREFIX} Lỗi khi đóng phiên hook/WGC: {exc}")
            self._run_geometry = None
            self._fast = None
            if isinstance(pid, int) and isinstance(self._pending_by_pid, dict):
                self._pending_by_pid[pid] = getattr(self, "_pending_destroys", None)

    @staticmethod
    def _tooltip_change(before_arr, image: Image.Image, tooltip_mode: str) -> tuple[int, float]:
        """(số điểm chữ xanh, chênh lệch trung bình so với trước khi rê) của vùng tooltip."""
        arr_now = np.array(image.convert("RGB"), dtype=np.int16)
        h_tt, w_tt = arr_now.shape[:2]
        xs_tt = int(w_tt * 0.35) if tooltip_mode == "left" else 0
        xe_tt = int(w_tt * 0.65) if tooltip_mode == "right" else w_tt
        sr, sg, sb = arr_now[:, xs_tt:xe_tt, 0], arr_now[:, xs_tt:xe_tt, 1], arr_now[:, xs_tt:xe_tt, 2]
        green_px = int(((sg >= 95) & ((sg - sr) >= 32) & ((sg - sb) >= 32)).sum())
        diff_val = float(np.mean(np.abs(arr_now.astype(np.float32) - before_arr.astype(np.float32))))
        return green_px, diff_val

    def _save_move_fail_snapshot(self, src_num: int, dst_num: int, src_empty: bool, dst_empty: bool) -> None:
        """Chụp cả khung game khi chuyển đồ sang Đế Vương thất bại → lưu vào logs/ để xem lại nguyên nhân."""
        state = (
            f"ô nguồn Túi B #{src_num} {'TRỐNG' if src_empty else 'CÒN ĐỒ'}, "
            f"ô đích Đế Vương #{dst_num} {'TRỐNG' if dst_empty else 'CÓ ĐỒ'}"
        )
        try:
            hwnd = self._resolve_game_hwnd()
            if self._cursorless is not None:
                # WGC chỉ cắt được trong client game.
                l, t, w, h = self._game_geometry()[1]
                r, b = l + w, t + h
            else:
                l, t, r, b = win32gui.GetWindowRect(hwnd) if hwnd else (0, 0, 0, 0)
            if r - l < 50 or b - t < 50:
                v_left, v_top, v_w, v_h = get_virtual_screen_rect()
                l, t, r, b = v_left, v_top, v_left + v_w, v_top + v_h
            img = self._grab_region((l, t, r - l, b - t))
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            path = LOGS_DIR / f"move_fail_{datetime.datetime.now():%Y%m%d_%H%M%S}.png"
            img.save(path)
            self.root.after(0, lambda: self._log(f"📷 Chuyển đồ lỗi ({state}). Đã lưu ảnh: {path.name}"))
        except Exception as ex:
            self.root.after(0, lambda e=ex: self._log(f"Chuyển đồ lỗi ({state}). Không chụp được ảnh: {e}"))

    def _handle_good_item(
        self,
        slot_idx: int,
        sx: int,
        sy: int,
        raw_img: Image.Image,
        ev: EvaluationResult,
        keep_slots: list[Tuple[int, int]],
        *,
        leave_if_full: bool = False,
        store: Optional[Callable[[int], Optional[bool]]] = None,
    ) -> Optional[bool]:
        """Cất món đạt. LEFT: game chưa cho nhấc hoặc ô bị che, món để yên. False: Túi Đế Vương đầy và `leave_if_full`, món để yên. Mọi thất bại khác đều đặt cờ dừng.

        store(số ô Đế Vương): cất theo tín hiệu game; True đã vào đúng ô, False chưa xác nhận được, None chưa nhấc gì."""
        c = self.config
        if c.save_match_screenshot:
            try:
                MATCHES_DIR.mkdir(parents=True, exist_ok=True)
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                raw_img.save(MATCHES_DIR / f"bag_good_{ts}_slot{slot_idx + 1}.png")
            except Exception:
                pass

        if c.beep_on_match:
            try:
                for freq in (880, 1175, 1568):
                    winsound.Beep(freq, 120)
            except Exception:
                pass

        if c.keep_move_mode == "leave":
            self.root.after(0, lambda i=slot_idx + 1, s=ev.summary: self._log(f"★ Ô #{i} NGON (giữ lại): {s}"))
            return

        # Tìm ô TRỐNG thực sự trong Túi Đế Vương; nếu đầy 20 ô đang hiện -> tự động lăn chuột xuống trang tiếp theo (tối đa 5 lần lăn = 100 ô)
        chosen_keep_idx: Optional[int] = None
        if placed(c, "keep_grid_region") and keep_slots:
            if store is not None:
                # Bảng của món vừa rê có thể che lưới Đế Vương: rê ra dòng 'Dùng', chờ bảng tắt rồi mới tìm ô trống.
                rx, ry, _rw, _rh = layout_grid(self, "bag")[0]
                self._do_move(rx + self._px(40), ry - self._px(17))
                if wait_no_tooltip(self, 0.4):
                    return None
            krx, kry, krw, krh = layout_grid(self, "keep")[0]
            kmid_x, kmid_y = krx + krw // 2, kry + krh // 2

            for scroll_try in range(6):
                # Luôn tìm từ ô ĐẦU TIÊN để cất gọn gàng theo thứ tự (kiểm tra ô trống chỉ ~2ms/ô)
                for k_idx in range(len(keep_slots)):
                    tkx, tky = keep_slots[k_idx]
                    if self._is_slot_empty_fast(tkx, tky):
                        chosen_keep_idx = k_idx
                        break
                if chosen_keep_idx is not None:
                    break
                if scroll_try < 5:
                    self.root.after(0, lambda st=scroll_try + 1: self._log(f"↕ Túi Đế Vương đầy trang hiện tại → Tự lăn xuống (lần {st}/5)..."))
                    self._do_scroll(kmid_x, kmid_y, -5)
                    time.sleep(0.35)
                    c.keep_next_index = 0

        if chosen_keep_idx is None:
            if leave_if_full:
                return False
            self._stop_event.set()
            self.root.after(0, lambda: self.stop_auto("Túi Đế Vương đã ĐẦY (hết sạch ô trống cả khi lăn xuống)! Hãy dọn túi rồi chạy tiếp."))
            return

        c.keep_next_index = chosen_keep_idx
        kx, ky = keep_slots[chosen_keep_idx]
        target_slot_num = chosen_keep_idx + 1
        no_mouse = self._cursorless is not None
        fast = store(chosen_keep_idx) if store is not None and c.keep_move_mode == "click" else None
        if fast:
            src_empty, dst_empty = True, False
        elif fast is None and store is not None and isinstance(self._fast, FastDestroy) and self._fast.refused:
            return LEFT  # Game không cho nhấc hoặc ô bị che: món vẫn ở chỗ cũ, không bấm thêm.
        elif fast is None:
            if store is not None:
                self._exit_destroy_mode(force=True)
            src_empty, dst_empty = self._move_to_keep(sx, sy, kx, ky, layout_grid(self, "keep")[0], no_mouse=no_mouse)
        else:  # Đã thả khỏi chuột mà bộ nhớ chưa cho biết: xác nhận bằng ảnh như cũ, không bấm thêm.
            src_empty, dst_empty = self._keep_state(sx, sy, kx, ky, layout_grid(self, "keep")[0])

        if not (src_empty and not dst_empty):
            self._save_move_fail_snapshot(slot_idx + 1, target_slot_num, src_empty, dst_empty)

        if not src_empty or dst_empty:
            # Chưa chắc đồ đã vào Đế Vương -> DỪNG KHẨN CẤP để KHÔNG BAO GIỜ hủy nhầm đồ ngon!
            # Đặt cờ dừng ngay trên luồng này để vòng lọc không kịp rê/hủy ô kế tiếp.
            self._stop_event.set()
            hint = NO_MOUSE_DIALOG_HINT if no_mouse else ""
            self.root.after(
                0,
                lambda i=slot_idx + 1: self.stop_auto(
                    f"⚠ Ô #{i} LÀ ĐỒ NGON nhưng chưa chuyển được sang Túi Đế Vương! Đã DỪNG KHẨN CẤP để bảo vệ đồ!{hint}"
                ),
            )
            return

        c.keep_next_index += 1
        c.save()
        self.root.after(0, lambda nxt=c.keep_next_index: self.var_keep_idx.set(nxt))
        self.root.after(
            0,
            lambda i=slot_idx + 1, k=target_slot_num, s=ev.summary: self._log(
                f"★ Ô #{i} NGON → Đã cất AN TOÀN vào Túi Đế Vương ô #{k}! ({s})"
            ),
        )
        if not fast:
            time.sleep(c.action_delay)

    def _keep_state(self, sx: int, sy: int, kx: int, ky: int, keep_reg) -> Tuple[bool, bool]:
        """(ô nguồn trống, ô đích trống) theo ảnh, sau khi đưa chuột ra ngoài lưới Đế Vương để tooltip và viền không che."""
        krx, kry, _krw, krh = keep_reg
        self._do_move(krx - 25, kry + krh // 2)
        self._redrawn()  # Game đang khựng thì chưa nhận cú bấm vừa rồi: chỉ tính giờ từ lúc game vẽ lại.
        time.sleep(0.30)
        # Ô nguồn vừa trống có thể nhận ngay ô tạm 'Đang tiêu hủy' của món Hủy trước đó: món đạt vẫn đã rời ô.
        return (self._is_slot_empty_fast(sx, sy) or bool(self._being_destroyed_cells([(sx, sy)])),
                self._is_slot_empty_fast(kx, ky))

    def _batch_store(self, batch: Batch, idx: int, point, cell, keep_idx: int, keep_point) -> Optional[bool]:
        """Cất món đã đọc từ bộ nhớ vào ô Đế Vương `keep_idx` (ảnh thấy trống). None: chưa bấm gì, dùng cách cất thường."""
        bag = self.config.keep_layout_bag
        found = batch.keep_cell(self._layout.snapshot(), bag, keep_idx)
        if found is None or found.address:
            self._log_from_thread(f"[Lọc loạt] Không đọc chắc được ô #{keep_idx + 1} của Túi Đế Vương → cất theo cách thường.")
            return None
        self._input_window(point)
        try:
            done = self._fast.store(idx, point, batch.known(idx, cell), layout.keep_cell(bag, keep_idx), keep_point,
                                    lambda snap: batch.stored(snap, idx, cell, bag, keep_idx))
        finally:
            self._last_hover_pt = self._cursorless.last_point or self._last_hover_pt
        if done is not None:
            self._log_from_thread(f"[Lọc loạt] Cất ô #{idx + 1}: {self._fast.describe()}"
                                  + ("" if done else ", bộ nhớ chưa xác nhận → kiểm bằng ảnh") + ".")
        return done

    def _move_to_keep(self, sx: int, sy: int, kx: int, ky: int, keep_reg, *, no_mouse: bool) -> Tuple[bool, bool]:
        """Chuyển đồ từ ô Túi B sang ô Đế Vương; trả (ô nguồn trống, ô đích trống) sau khi kiểm tra."""
        c = self.config
        def slow_click(kind: str, x: int, y: int) -> None:
            x, y = layout_cell(self, kind, x, y)
            # Game DirectX cần nhận sự kiện DI CHUỘT trước rồi mới click, nếu không hay bỏ qua cú click
            self._do_move(x + 3, y + 3)
            time.sleep(0.06)
            self._do_move(x, y)
            time.sleep(0.10)
            self._do_click(x, y)

        def check_state() -> Tuple[bool, bool]:
            return self._keep_state(sx, sy, kx, ky, keep_reg)

        if c.keep_move_mode == "drag":
            self._do_drag(*layout_cell(self, "bag", sx, sy), *layout_cell(self, "keep", kx, ky))
        else:
            slow_click("bag", sx, sy)
            time.sleep(max(0.25, c.action_delay))
            slow_click("keep", kx, ky)
        src_empty, dst_empty = check_state()

        # Đồ đã nhấc khỏi Túi B nhưng Đế Vương chưa có → đồ đang DÍNH TRÊN CHUỘT → chỉ cần click thả lại vào ô đích
        if src_empty and dst_empty:
            self.root.after(0, lambda: self._log("⚠ Đồ đang dính trên chuột, chưa thả vào Đế Vương → Click thả lại..."))
            slow_click("keep", kx, ky)
            src_empty, dst_empty = check_state()
        elif not src_empty and no_mouse:
            # Có thể game bỏ qua thao tác ngầm, hoặc chuột phải tắt chế độ Hủy chưa ăn và cú bấm vừa rồi mở hộp
            # xác nhận Hủy cho món này. Không bấm thêm gì để không vô tình xác nhận hủy đồ ngon.
            self.root.after(0, lambda: self._log(
                f"⚠ {LOG_PREFIX} Ô nguồn vẫn còn đồ sau khi chuyển ngầm: game có thể không nhận kéo/click ngầm. "
                "Không thử lại để tránh bấm nhầm khi còn chế độ Hủy."))
        # Đồ vẫn nằm ở Túi B → nhấc + thả lại 1 lần, chậm hơn
        elif not src_empty:
            self.root.after(0, lambda: self._log("⚠ Lần 1 chưa nhấc được đồ → Chuột phải tắt chế độ Hủy rồi thử lại (chậm hơn)..."))
            self._exit_destroy_mode(force=True)
            slow_click("bag", sx, sy)
            time.sleep(0.45)
            slow_click("keep", kx, ky)
            src_empty, dst_empty = check_state()
        return src_empty, dst_empty

    # ---------------- UI Helpers ----------------

    def _update_stats_lbl(self) -> None:
        self.lbl_stats.configure(
            text=f"Đợt: {self._batch_count} | Quét: {self._scanned_count} | Ngon: {self._kept_count} | Hủy: {self._destroyed_count} | Trống: {self._empty_count}"
        )

    def _update_preview(self, raw_img: Image.Image, ev: EvaluationResult) -> None:
        if raw_img is not None:
            self._show_preview_image(raw_img)

        self.txt_ocr.configure(state=tk.NORMAL)
        self.txt_ocr.delete("1.0", tk.END)
        for d in ev.line_details:
            if d.matched_rule is not None:
                val = f" [={d.detected_value:g}]" if d.detected_value is not None else ""
                self.txt_ocr.insert(tk.END, f"✔ {d.raw_line} -> '{d.matched_rule.name}'{val}\n", "match")
            else:
                self.txt_ocr.insert(tk.END, f"• {d.raw_line}\n", "normal")
        self.txt_ocr.configure(state=tk.DISABLED)

    def _show_preview_image(self, raw_img: Image.Image) -> None:
        max_w, max_h = 390, 130
        scale = min(max_w / max(1, raw_img.width), max_h / max(1, raw_img.height), 1.5)
        disp = raw_img.resize(
            (max(1, int(raw_img.width * scale)), max(1, int(raw_img.height * scale))),
            Image.Resampling.LANCZOS,
        )
        self._preview_photo = ImageTk.PhotoImage(disp)
        self.lbl_preview.configure(image=self._preview_photo, text="", height=0)

    def _log(self, msg: str) -> None:
        write_log("tui-b", msg)
        now = datetime.datetime.now().strftime("%H:%M:%S")
        self.txt_log.configure(state=tk.NORMAL)
        self.txt_log.insert(tk.END, f"[{now}] {msg}\n")
        self.txt_log.see(tk.END)
        self.txt_log.configure(state=tk.DISABLED)
