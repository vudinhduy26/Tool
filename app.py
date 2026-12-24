from __future__ import annotations

import datetime
import faulthandler
import math
import sys
import threading
import time
import tkinter as tk
import traceback
from contextlib import contextmanager, nullcontext
from copy import deepcopy
from dataclasses import replace
import do_may
import ui_layout as ui
from do_may_ui import MeasureWindow
from tkinter import messagebox, scrolledtext, ttk
from typing import Optional
import win32api
import win32con
import win32gui
import winsound

from PIL import Image, ImageTk
from pynput import keyboard

from bag_filter_tab import BagFilterTab
from app_logger import LOGS_DIR, write_log
from bag_config import ALL_12_SECTS, SCAN_ONLY_FORCED
from scan_only import SCAN_ONLY_TITLE
from config import (
    APP_DIR, CONFIG_PATH, CURSORLESS_HOVER_MODES, DEFAULT_WEAPON_CHANGE_TIMEOUT, MATCHES_DIR,
    WEAPON_CHANGE_POLL_INTERVAL, WEAPON_HOVER_MODES, AppConfig, StatRule, TNGH_STAT_PRESETS, WeaponSkillFilter,
    default_hoa_son_rules, weapon_change_timeout,
)
from matcher import EvaluationResult
from ocr_engine import VietnameseOCREngine
from region_picker import RegionPicker, to_client
from screen_selector import ScreenOverlaySelector
from tu_linh_tab import TuLinhTab
from virtual_hover import VirtualHoverError, VirtualHoverHook, frida_problem
from frida_session import SHARED
from quantity_source import StopProbe
from cursor_guard import OFF_GAME, OWNED, STILL, RealCursorGuard, cursor_state
from bag_cursorless import wgc_problem
from frida_tooltip import FridaTabReader, describe_missing, describe_read, parse_latest
from weapon_scan import (
    OPT_COUNT, WeaponEvaluation, WeaponFrameUnavailable, WeaponReading, contains_region, crop_rect,
    StaticGreen, evaluate_weapon_reading, filter_green_text,
    parse_weapon_skill, recognize_weapon_sect, resolve_weapon_region, same_green_ink, size_changed,
    skill_filter_error, weapon_search_region, weapon_skill_rule_warning,
)
from weapon_skill_catalog import weapon_skill_catalog
from game_target import GameTarget, list_game_processes, window_pid
from dpi_scale import describe_game_dpi, describe_tooltip_image, interface_scale, scale_image, scale_rect, tooltip_scale
from wgc_capture import WindowGeometryChanged, open_wgc_window
from win_input import (
    ForegroundHoverWatch,
    auto_detect_tngh_game_hwnd,
    set_default_game_target,
    weapon_background_click,
    send_weapon_hover,
    bring_window_to_front,
    center_game_on_current_monitor,
    click_at,
    enable_dpi_awareness,
    enable_thread_dpi_awareness,
    find_tngh_game_hwnd,
    find_window_by_title,
    foreground_region_problem,
    get_window_at_point,
    get_client_screen_rect,
    get_window_rect,
    is_admin,
    is_foreground_region_unobstructed,
    is_tngh_game_window,
    is_valid_window,
    list_visible_windows,
    load_game_window_rect,
    move_to,
    relaunch_as_admin,
    save_game_window_rect,
    set_window_visible_without_activation,
    snap_game_window,
    temporary_cursor_position,
    weapon_hover_geometry,
)


CLICK_MODE_LABELS = [
    ("background", "Click ngầm (KHÔNG chiếm chuột)"),
    ("sendinput_restore", "Click nhanh + trả lại chuột"),
    ("sendinput", "Click trực tiếp (SendInput)"),
    ("win32", "Click dự phòng (Win32)"),
]
LABEL_TO_CLICK_MODE = {label: key for key, label in CLICK_MODE_LABELS}
CLICK_MODE_TO_LABEL = {key: label for key, label in CLICK_MODE_LABELS}
WEAPON_HOVER_LABELS = {"background": "Rê ngầm", "foreground": "Rê chuột thật",
                       "quick_restore": "Rê nhanh rồi trả chuột", "virtual": "Rê ảo (hook, thử nghiệm)"}
VIRTUAL_HOVER_WARNING = (
    "Rê ảo gắn Frida vào tiến trình game (xajh.exe) và sửa kết quả GetCursorPos, GetActiveWindow, GetFocus "
    "để game thấy chuột ở biểu tượng vũ khí.\n\n"
    "RỦI RO: thư mục game có kèm phần mềm chống hack Perfect Protector (bin\\pp). Gắn hook vào game có thể "
    "bị phát hiện, làm game thoát hoặc khóa tài khoản. Chỉ dùng trên game/server bạn tự quản lý.\n\n"
    "Tool không né hay che giấu gì; nếu bị chặn sẽ báo lỗi và giữ kiểu rê cũ. "
    "Hook chỉ gắn khi chạy F9 hoặc Test rê ảo, và được gỡ khi xong, khi dừng hoặc khi đóng tool.\n\n"
    "Bật Rê ảo?"
)
FIRST_HOVER_CHOICE = (
    "Máy này chưa chọn Kiểu rê cho tab Vũ Khí.\n\n"
    "NÊN DÙNG Rê ảo + Windows Graphics Capture: chuột thật không tranh vị trí với tool, game không cần ở tiền cảnh. "
    "Bấm No thì dùng Rê ngầm: khi chạy phải để chuột thật NGOÀI cửa sổ game.\n\n"
)
# Chuột thật được phép ở đâu lúc đọc, theo kiểu rê (rê nhanh tự canh chuột riêng).
WEAPON_CURSOR_RULES = {"background": OFF_GAME, "virtual": STILL, "foreground": OWNED}
# Tooltip vũ khí có 5 OPT + kỹ năng xanh; 1-2 dải xanh lẻ trong vùng quét (tên, thông báo) không phải tooltip.
MIN_TOOLTIP_BANDS = 3
LABEL_TO_WEAPON_HOVER = {label: mode for mode, label in WEAPON_HOVER_LABELS.items()}
WEAPON_CAPTURE_LABELS = {"screen": "Màn hình (tiền cảnh)", "wgc": "Windows Graphics Capture (HWND)"}
LABEL_TO_WEAPON_CAPTURE = {label: mode for mode, label in WEAPON_CAPTURE_LABELS.items()}
WEAPON_MAX_RETARGETS = 10


class AutoTayLuyenApp:
    _reminded_unit = None  # Cỡ giao diện đã so với lần đo máy.

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Auto Tẩy Luyện Vũ Khí - TNGH" + (SCAN_ONLY_TITLE if SCAN_ONLY_FORCED else ""))
        width = min(1180, self.root.winfo_screenwidth() - 48)
        height = min(740, self.root.winfo_screenheight() - 100)
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(560, 520)

        self.config = AppConfig.load()
        if self.config.weapon_capture_mode == "wgc" and not CONFIG_PATH.exists() and wgc_problem():
            self.config.weapon_capture_mode = "screen"  # Máy mới nhưng không chụp được bằng WGC.
        self.ocr = VietnameseOCREngine()

        self._running = False
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._hotkey_listener: Optional[keyboard.Listener] = None
        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._weapon_reading: WeaponReading | None = None
        self._weapon_previews: set[tk.Toplevel] = set()
        self._hidden_weapon_previews: dict[tk.Toplevel, str] = {}
        self._weapon_root_state: str | None = None
        self._weapon_testing = False
        self._weapon_test_stop = threading.Event()
        self._click_count = 0
        self._target_hwnd: Optional[int] = None
        self._window_map: dict[str, int] = {}
        self._virtual_hover = VirtualHoverHook(self._log_from_thread, sessions=SHARED)
        self._frida_weapon: Optional[FridaTabReader] = None
        self._hover_mode_before_virtual = "background"
        # Game cả 3 tab điều khiển (chọn PID ở nút 🎮 trên cùng; trống = tự dò như cũ).
        self.game_target = GameTarget.load(auto_detect=auto_detect_tngh_game_hwnd)
        set_default_game_target(self.game_target)

        self._build_styles()
        self._build_ui()
        self._load_config_to_ui()
        self._start_hotkey_listener()
        if SCAN_ONLY_FORCED:
            # Bản quét thử: Túi B đọc bằng Frida; OCR chỉ tải khi thật sự cần (bật 'So sánh với OCR' hoặc nút thử).
            self._log("Bản QUÉT THỬ: không tải OCR lúc khởi động.")
        else:
            self._warmup_ocr_async()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_styles(self) -> None:
        ui.theme(self.root)

    def _build_ui(self) -> None:
        # Top banner
        top = tk.Frame(self.root, bg="#1e293b", padx=12, pady=8)
        top.pack(fill=tk.X)

        brand = tk.Label(
            top,
            text="TNGH   /   Tẩy luyện",
            bg="#1e293b",
            fg="#f8fafc",
            font=("Segoe UI", 12, "bold"),
        )

        admin_ok = is_admin()
        if admin_ok:
            admin = tk.Label(
                top,
                text="✓ Admin",
                bg="#166534",
                fg="#ffffff",
                font=("Segoe UI", 9, "bold"),
                padx=8,
                pady=3,
            )
        else:
            admin = tk.Button(
                top,
                text="Chạy lại với quyền Admin",
                bg="#d97706",
                fg="#ffffff",
                activebackground="#b45309",
                activeforeground="#ffffff",
                font=("Segoe UI", 9, "bold"),
                relief=tk.FLAT,
                padx=8,
                pady=3,
                command=self._on_relaunch_admin,
            )

        saved_rect = load_game_window_rect()
        save_txt = f"✔ Đã lưu ({saved_rect[0]},{saved_rect[1]})" if saved_rect else "📌 Lưu vị trí game"
        self.btn_snap_game = tk.Button(
            top,
            text="Căn giữa",
            bg="#0284c7",
            fg="#ffffff",
            activebackground="#0369a1",
            activeforeground="#ffffff",
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            padx=8,
            pady=3,
            command=self._on_snap_game_window,
        )

        self.btn_game_target = tk.Button(
            top,
            bg="#1262ad",
            fg="#ffffff",
            activebackground="#6d28d9",
            activeforeground="#ffffff",
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            padx=8,
            pady=3,
            command=self._open_game_chooser,
        )

        self.btn_save_game_pos = tk.Button(
            top,
            text=save_txt,
            bg="#15803d" if saved_rect else "#334155",
            fg="#ffffff",
            activebackground="#166534",
            activeforeground="#ffffff",
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            padx=8,
            pady=3,
            command=self._on_save_game_window,
        )

        self.btn_measure = tk.Button(
            top,
            text="Đo máy này",
            bg="#0f766e",
            fg="#ffffff",
            activebackground="#115e59",
            activeforeground="#ffffff",
            font=("Segoe UI", 9, "bold"),
            relief=tk.FLAT,
            padx=8,
            pady=3,
            command=self._open_measure,
        )
        self._measure: Optional[MeasureWindow] = None

        # Xếp 3 cột thì hai nút dài nhất (Lưu vị trí game, Chạy lại với quyền Admin) chung một cột.
        items = (self.btn_measure, self.btn_save_game_pos, self.btn_game_target, self.btn_snap_game, admin)
        top.columnconfigure(0, weight=1)

        def fit_banner(event=None):
            available = top.winfo_width() - 28
            needed = sum(item.winfo_reqwidth() + 8 for item in items)
            if available >= needed + brand.winfo_reqwidth():
                brand.grid(row=0, column=0, sticky="w")
            else:
                brand.grid_remove()
            columns = next((n for n in (len(items), 3) if available >= sum(
                max(item.winfo_reqwidth() + 6 for item in items[i::n]) for i in range(n))), 2)
            for i, item in enumerate(items):
                item.grid(row=i // columns, column=i % columns + 1, padx=3, pady=1, sticky="ew")

        top.bind("<Configure>", fit_banner)
        self._fit_banner = fit_banner
        self._refresh_game_target_button()

        # Notebook 3 chế độ: (1) Mua & Lọc Túi B, (2) Tẩy Luyện Tứ Linh, (3) Tẩy Luyện Vũ Khí
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        self.bag_tab = BagFilterTab(
            notebook, self.root, self.ocr, on_before_start=lambda: self._stop_other_tabs("bag"),
            game_target=self.game_target,
        )
        notebook.add(self.bag_tab, text="Mua & lọc Túi B")

        self.tulinh_tab = TuLinhTab(
            notebook, self.root, self.ocr, on_before_start=lambda: self._stop_other_tabs("tulinh"),
            game_target=self.game_target,
        )
        notebook.add(self.tulinh_tab, text="Tứ Linh")
        self.bag_tab.may_start = lambda: self._may_start(self.bag_tab._log)
        self.tulinh_tab.may_start = lambda: self._may_start(self.tulinh_tab._log, remind=False)

        main = ttk.Frame(notebook, padding=8)
        notebook.add(main, text="Vũ Khí")
        notebook.select(0)

        workspace = ui.Workspace(main)
        left, right = workspace.main, workspace.monitor

        # === LEFT 1: Tọa độ & Vùng quét ===
        pos_frame = ui.fold(workspace.tools, 0, "Cửa sổ, tọa độ và thử đọc (Frida)")
        pos_frame.columnconfigure(1, weight=1)

        ttk.Label(pos_frame, text="Cửa sổ game:").grid(row=0, column=0, sticky="w", pady=3)
        self.var_window_title = tk.StringVar()
        self.combo_window = ttk.Combobox(pos_frame, textvariable=self.var_window_title, width=28)
        self.combo_window.grid(row=0, column=1, columnspan=2, sticky="ew", padx=6, pady=3)
        self.combo_window.bind("<<ComboboxSelected>>", self._on_window_selected)
        ttk.Button(pos_frame, text="Làm mới", command=self._refresh_windows).grid(row=0, column=3, padx=3)

        ttk.Label(pos_frame, text="Nút Tẩy Luyện:").grid(row=1, column=0, sticky="w", pady=3)
        self.lbl_click_pt = ttk.Label(pos_frame, text="Chưa chọn", foreground="#b91c1c", font=("Consolas", 10, "bold"))
        self.lbl_click_pt.grid(row=1, column=1, sticky="w", padx=6)
        ttk.Button(pos_frame, text="Chọn điểm", command=self._pick_click_point).grid(row=1, column=2, padx=3)
        ttk.Button(pos_frame, text="Test Click", command=self._test_click).grid(row=1, column=3, padx=3)

        ttk.Label(pos_frame, text="Vùng OPT dự phòng:").grid(row=2, column=0, sticky="w", pady=3)
        self.lbl_scan_reg = ttk.Label(pos_frame, text="Chưa chọn", foreground="#b91c1c", font=("Consolas", 10, "bold"))
        self.lbl_scan_reg.grid(row=2, column=1, sticky="w", padx=6)
        ttk.Button(pos_frame, text="Vẽ vùng", command=self._pick_scan_region).grid(row=2, column=2, padx=3)
        ttk.Button(pos_frame, text="Test đọc", command=self._test_ocr).grid(row=2, column=3, padx=3)
        ttk.Label(pos_frame, text="Biểu tượng vũ khí:").grid(row=3, column=0, sticky="w", pady=3)
        self.lbl_hover_pt = ttk.Label(pos_frame, text="Chưa chọn")
        self.lbl_hover_pt.grid(row=3, column=1, sticky="w", padx=6)
        ttk.Button(pos_frame, text="Chọn điểm rê", command=self._pick_weapon_hover).grid(row=3, column=2, columnspan=2)
        self.btn_test_foreground_ocr = ttk.Button(pos_frame, text="Test đọc rê ngầm (tiền cảnh)",
                                                  command=lambda: self._test_ocr(foreground_hover=True))
        self.btn_test_foreground_ocr.grid(row=4, column=0, columnspan=4, sticky="e", padx=3, pady=(3, 0))
        self.btn_test_virtual_hover = ttk.Button(pos_frame, text="Test rê ảo (hook, không bấm tẩy)",
                                                 command=lambda: self._test_ocr(virtual_hover=True))
        self.btn_test_virtual_hover.grid(row=5, column=0, columnspan=4, sticky="e", padx=3, pady=(3, 0))

        # === LEFT 2: Điều kiện dừng ===
        rules_frame = ttk.LabelFrame(left, text="Điều kiện dừng", style="Section.TLabelframe", padding=8)
        rules_frame.grid(row=1, column=0, sticky="nsew", pady=(0, 8))
        rules_frame.columnconfigure(0, weight=1)
        rules_frame.rowconfigure(3, weight=1)
        self._build_weapon_skill_filter(rules_frame)

        cond_row = ttk.Frame(rules_frame)
        cond_row.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ttk.Checkbutton(cond_row, text="Lọc OPT (tối thiểu)", variable=self.var_weapon_use_opts).pack(side=tk.LEFT)
        self.var_min_matched = tk.IntVar(value=2)
        ttk.Spinbox(cond_row, from_=1, to=10, width=5, textvariable=self.var_min_matched).pack(side=tk.LEFT, padx=(6, 16))
        self.var_ignore_diacritics = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            cond_row,
            text="Bỏ qua dấu tiếng Việt",
            variable=self.var_ignore_diacritics,
        ).pack(side=tk.LEFT)

        add_row = ttk.Frame(rules_frame)
        add_row.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(add_row, text="Dòng").pack(side=tk.LEFT)
        self.var_new_name = tk.StringVar()
        opt_presets = [name for name in TNGH_STAT_PRESETS
                       if name not in {"Hữu Phong", "Cuồng Phong", "Hữu Phong | Cuồng Phong", "Hữu Phượng Lai Nghi"}]
        self.combo_name = ttk.Combobox(add_row, textvariable=self.var_new_name, values=opt_presets, width=18)
        self.combo_name.pack(side=tk.LEFT, padx=(4, 8))

        ttk.Label(add_row, text="≥").pack(side=tk.LEFT)
        self.var_new_min = tk.StringVar()
        ttk.Entry(add_row, textvariable=self.var_new_min, width=8).pack(side=tk.LEFT, padx=(4, 8))

        self.var_new_req = tk.BooleanVar(value=False)
        ttk.Checkbutton(add_row, text="Bắt buộc", variable=self.var_new_req).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(add_row, text="+ Thêm", command=self._add_rule).pack(side=tk.LEFT)

        # Treeview of rules
        tree_wrap = ttk.Frame(rules_frame)
        tree_wrap.grid(row=3, column=0, sticky="nsew")
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)

        cols = ("enabled", "name", "min_val", "required")
        self.tree_rules = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=4, selectmode="browse")
        self.tree_rules.heading("enabled", text="Bật")
        self.tree_rules.heading("name", text="Tên dòng thuộc tính")
        self.tree_rules.heading("min_val", text="Giá trị >=")
        self.tree_rules.heading("required", text="Bắt buộc")

        self.tree_rules.column("enabled", width=55, anchor="center")
        self.tree_rules.column("name", width=220, anchor="w")
        self.tree_rules.column("min_val", width=95, anchor="center")
        self.tree_rules.column("required", width=85, anchor="center")
        self.tree_rules.grid(row=0, column=0, sticky="nsew")

        sb_rules = ttk.Scrollbar(tree_wrap, orient=tk.VERTICAL, command=self.tree_rules.yview)
        sb_rules.grid(row=0, column=1, sticky="ns")
        self.tree_rules.configure(yscrollcommand=sb_rules.set)

        btn_rules = ttk.Frame(rules_frame)
        btn_rules.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(btn_rules, text="Bật / tắt", command=self._toggle_rule_enabled).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(btn_rules, text="Đổi Bắt buộc", command=self._toggle_rule_required).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_rules, text="Xóa dòng", command=self._delete_selected_rule).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_rules, text="Xóa tất cả", command=self._clear_rules).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_rules, text="OPT Hoa Sơn", command=self._load_hoa_son_preset).pack(side=tk.RIGHT)

        # === LEFT 3: Cài đặt tốc độ & chuột ===
        cfg_frame = ui.fold(workspace.tools, 2, "Nâng cao • Tốc độ và chuột")
        row_a = ttk.Frame(cfg_frame)
        row_a.pack(fill=tk.X, pady=2)
        ttk.Label(row_a, text="Đợi sau click (s):").pack(side=tk.LEFT)
        self.var_delay_click = tk.DoubleVar(value=0.45)
        ttk.Spinbox(row_a, from_=0.1, to=5.0, increment=0.05, width=6, textvariable=self.var_delay_click).pack(side=tk.LEFT, padx=(4, 12))

        ttk.Label(row_a, text="Nghỉ vòng (s):").pack(side=tk.LEFT)
        self.var_delay_loop = tk.DoubleVar(value=0.15)
        ttk.Spinbox(row_a, from_=0.05, to=5.0, increment=0.05, width=6, textvariable=self.var_delay_loop).pack(side=tk.LEFT, padx=(4, 12))

        ttk.Label(row_a, text="Tối đa lần bấm (0=∞):").pack(side=tk.LEFT)
        self.var_max_clicks = tk.IntVar(value=0)
        ttk.Spinbox(row_a, from_=0, to=99999, increment=10, width=7, textvariable=self.var_max_clicks).pack(side=tk.LEFT, padx=4)

        row_change = ttk.Frame(cfg_frame)
        row_change.pack(fill=tk.X, pady=2)
        ttk.Label(row_change, text="Chờ kết quả mới sau khi bấm (s):").pack(side=tk.LEFT)
        self.var_weapon_change_timeout = tk.StringVar(value=str(DEFAULT_WEAPON_CHANGE_TIMEOUT))
        ttk.Spinbox(row_change, from_=WEAPON_CHANGE_POLL_INTERVAL, to=60.0, increment=0.1, width=6,
                    textvariable=self.var_weapon_change_timeout).pack(side=tk.LEFT, padx=(4, 12))
        ttk.Label(row_change, text="Vẫn ra kết quả cũ thì dừng, không bấm lại.", foreground="#475569").pack(side=tk.LEFT)

        row_b = ttk.Frame(cfg_frame)
        row_b.pack(fill=tk.X, pady=4)
        ttk.Label(row_b, text="Đọc OPT và kỹ năng bằng Frida (chuỗi của game), không dùng OCR.",
                  foreground="#475569").pack(side=tk.LEFT)

        row_modes = ttk.Frame(cfg_frame)
        row_modes.pack(fill=tk.X, pady=2)
        ttk.Label(row_modes, text="Kiểu click:").pack(side=tk.LEFT)
        self.var_click_mode = tk.StringVar(value=CLICK_MODE_TO_LABEL["background"])
        ttk.Combobox(
            row_modes,
            textvariable=self.var_click_mode,
            values=[lbl for _, lbl in CLICK_MODE_LABELS],
            state="readonly",
            width=26,
        ).pack(side=tk.LEFT, padx=4)
        ttk.Label(row_modes, text="Kiểu rê:").pack(side=tk.LEFT, padx=(5, 0))
        self.var_weapon_hover_mode = tk.StringVar(value=WEAPON_HOVER_LABELS["background"])
        hover_mode = ttk.Combobox(row_modes, textvariable=self.var_weapon_hover_mode,
                                  values=tuple(WEAPON_HOVER_LABELS.values()), state="readonly", width=24)
        hover_mode.pack(side=tk.LEFT, padx=4)
        hover_mode.bind("<<ComboboxSelected>>", self._save_weapon_hover_mode)

        row_c = ttk.Frame(cfg_frame)
        row_c.pack(fill=tk.X, pady=2)
        ttk.Label(row_c, text="Chụp ảnh xác nhận:").pack(side=tk.LEFT)
        self.var_weapon_capture_mode = tk.StringVar(value=WEAPON_CAPTURE_LABELS["screen"])
        capture_mode = ttk.Combobox(row_c, textvariable=self.var_weapon_capture_mode,
                                    values=tuple(WEAPON_CAPTURE_LABELS.values()), state="readonly", width=31)
        capture_mode.pack(side=tk.LEFT, padx=4)
        capture_mode.bind("<<ComboboxSelected>>", self._save_weapon_capture_mode)

        row_d = ttk.Frame(cfg_frame)
        row_d.pack(fill=tk.X, pady=2)
        self.var_beep = tk.BooleanVar(value=True)
        ttk.Checkbutton(row_d, text="Kêu bíp khi ra dòng ngon", variable=self.var_beep).pack(side=tk.LEFT, padx=(0, 14))
        self.var_save_ss = tk.BooleanVar(value=True)
        ttk.Checkbutton(row_d, text="Lưu ảnh vào thư mục matches/ khi trúng", variable=self.var_save_ss).pack(side=tk.LEFT)

        # === RIGHT 1: Điều khiển ===
        ctrl_frame = workspace.controls
        self.btn_start = tk.Button(
            ctrl_frame,
            text="▶ BẮT ĐẦU (F9)",
            bg="#16a34a",
            fg="#ffffff",
            activebackground="#15803d",
            activeforeground="#ffffff",
            font=("Segoe UI", 11, "bold"),
            relief=tk.FLAT,
            pady=8,
            command=self.start_auto,
        )
        self.btn_start.grid(row=0, column=0, sticky="ew", padx=(0, 4))

        self.btn_stop = tk.Button(
            ctrl_frame,
            text="■ DỪNG (F10 / ESC)",
            bg="#dc2626",
            fg="#ffffff",
            activebackground="#b91c1c",
            activeforeground="#ffffff",
            font=("Segoe UI", 11, "bold"),
            relief=tk.FLAT,
            pady=8,
            state=tk.DISABLED,
            command=self.stop_auto,
        )
        self.btn_stop.grid(row=0, column=1, sticky="ew", padx=(4, 0))

        self.lbl_status = ui.Status(ctrl_frame, text="Sẵn sàng (đọc bằng Frida)", font=("Segoe UI", 10, "bold"),
                                    foreground="#0f172a", wraplength=300)
        self.lbl_status.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 2))

        self.lbl_stats = ttk.Label(ctrl_frame, text="Số lần tẩy luyện: 0  |  Thời gian đọc (Frida): --", font=("Consolas", 9), foreground="#334155")
        self.lbl_stats.grid(row=2, column=0, columnspan=2, sticky="w")

        # === RIGHT 2: Ảnh xem trước ===
        prev_frame = ttk.LabelFrame(right, text="Ảnh tooltip gần nhất (xác nhận trên màn hình)", style="Section.TLabelframe", padding=6)
        prev_frame.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.lbl_preview = tk.Label(
            prev_frame,
            text="Bấm 'Chọn vùng' rồi 'Test đọc' để xem trước",
            bg="#0f172a",
            fg="#94a3b8",
            height=7,
            font=("Segoe UI", 9),
        )
        self.lbl_preview.pack(fill=tk.X)
        ttk.Button(prev_frame, text="Xem ảnh 100%", command=self._show_weapon_preview).pack(anchor="w")
        ttk.Button(prev_frame, text="Xem ảnh gốc và khung quét",
                   command=lambda: self._show_weapon_preview(original=True)).pack(anchor="w")
        self.lbl_weapon_skill = ttk.Label(prev_frame, text="Kỹ năng: chưa đọc")
        self.lbl_weapon_skill.pack(fill=tk.X)
        self.lbl_weapon_skill_filter = ttk.Label(prev_frame, text="Lọc kỹ năng: chưa kiểm tra", wraplength=300)
        self.lbl_weapon_skill_filter.pack(fill=tk.X)
        prev_frame.bind("<Configure>", lambda event: (
            self.lbl_weapon_skill.configure(wraplength=max(1, event.width - 20)),
            self.lbl_weapon_skill_filter.configure(wraplength=max(1, event.width - 20)),
        ))

        # === RIGHT 3: Kết quả đọc ===
        ocr_frame = ttk.LabelFrame(right, text="Các dòng đọc được gần nhất (Frida)", style="Section.TLabelframe", padding=6)
        ocr_frame.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.txt_ocr = tk.Text(ocr_frame, height=6, font=("Consolas", 10), state=tk.DISABLED, bg="#f8fafc")
        self.txt_ocr.tag_configure("match", background="#dcfce7", foreground="#166534", font=("Consolas", 10, "bold"))
        self.txt_ocr.tag_configure("normal", foreground="#334155")
        self.txt_ocr.pack(fill=tk.X)

        # === RIGHT 4: Log ===
        log_frame = ttk.LabelFrame(right, text="Nhật ký hoạt động", style="Section.TLabelframe", padding=6)
        log_frame.grid(row=3, column=0, sticky="nsew")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.txt_log = scrolledtext.ScrolledText(log_frame, height=8, font=("Consolas", 9), state=tk.DISABLED)
        self.txt_log.grid(row=0, column=0, sticky="nsew")

        ui.finish(self, workspace)

    def _build_weapon_skill_filter(self, parent: ttk.LabelFrame) -> None:
        frame = ttk.LabelFrame(parent, text="Lọc kỹ năng môn phái", padding=5)
        frame.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        frame.columnconfigure(1, weight=1)
        self.var_weapon_use_opts = tk.BooleanVar(value=True)
        self.var_skill_enabled = tk.BooleanVar(value=False)
        self.var_skill_sect = tk.StringVar()
        self.var_skill_name = tk.StringVar()
        self.var_skill_level = tk.StringVar(value="1")
        ttk.Checkbutton(frame, text="Bật lọc kỹ năng", variable=self.var_skill_enabled).grid(row=0, column=0, sticky="w")
        schools = dict.fromkeys((*ALL_12_SECTS, *weapon_skill_catalog()))
        sect = ttk.Combobox(frame, textvariable=self.var_skill_sect, values=("", *schools), width=13)
        sect.grid(row=0, column=1, sticky="ew", padx=4)
        sect.bind("<<ComboboxSelected>>", lambda _event: self._refresh_skill_choices())
        ttk.Label(frame, text="Phái (trống = bất kỳ)").grid(row=0, column=2, sticky="w")
        ttk.Label(frame, text="Tên kỹ năng").grid(row=1, column=0, sticky="w", pady=3)
        self.combo_skill = ttk.Combobox(frame, textvariable=self.var_skill_name, width=17,
                                        postcommand=self._refresh_skill_choices)
        self.combo_skill.grid(row=1, column=1, sticky="ew", padx=4)
        level = ttk.Frame(frame)
        level.grid(row=1, column=2, sticky="w")
        ttk.Label(level, text="Cấp ≥").pack(side=tk.LEFT)
        ttk.Spinbox(level, from_=1, to=99, width=4, textvariable=self.var_skill_level).pack(side=tk.LEFT, padx=3)
        ttk.Button(frame, text="Chuyển OPT đã chọn…", command=self._move_rule_to_weapon_skill).grid(row=2, column=0, sticky="w")
        ttk.Button(frame, text="Lưu bộ lọc", command=self._save_weapon_skill_filter).grid(row=2, column=2, sticky="e")

    def _refresh_skill_choices(self) -> None:
        sect = self.var_skill_sect.get().strip()
        catalog = weapon_skill_catalog()
        if catalog:
            school = recognize_weapon_sect(sect) or sect
            choices = catalog.get(school, ()) if school else dict.fromkeys(name for names in catalog.values() for name in names)
        else:
            configured = self.bag_tab.config.sect_skills
            sources = [configured.get(sect, "")] if sect else configured.values()
            choices = dict.fromkeys(name.strip() for entry in sources for name in entry.split("|") if name.strip())
        self.combo_skill.configure(values=tuple(choices))

    # ---------------- Config & Rules ----------------

    def _load_config_to_ui(self) -> None:
        c = self.config
        self._refresh_windows()
        if c.target_window_title:
            self.var_window_title.set(c.target_window_title)
            self._target_hwnd = self._window_map.get(c.target_window_title) or find_window_by_title(c.target_window_title)
        self._refresh_pos_labels()
        self.var_min_matched.set(c.min_matched_rules)
        self.var_ignore_diacritics.set(c.ignore_diacritics)
        self.var_delay_click.set(c.delay_after_click)
        self.var_delay_loop.set(c.delay_between_loops)
        self.var_max_clicks.set(c.max_clicks)
        self.var_weapon_change_timeout.set(c.weapon_change_timeout)
        self.var_click_mode.set(CLICK_MODE_TO_LABEL.get(c.click_mode, CLICK_MODE_TO_LABEL["background"]))
        self.var_weapon_hover_mode.set(WEAPON_HOVER_LABELS[c.effective_weapon_hover_mode])
        self.var_weapon_capture_mode.set(WEAPON_CAPTURE_LABELS[c.weapon_capture_mode])
        self.var_beep.set(c.beep_on_match)
        self.var_save_ss.set(c.save_match_screenshot)
        self.var_weapon_use_opts.set(c.weapon_use_opts)
        self.var_skill_enabled.set(c.weapon_skill_filter.enabled)
        self.var_skill_sect.set(c.weapon_skill_filter.sect)
        self.var_skill_name.set(c.weapon_skill_filter.name)
        self.var_skill_level.set(str(c.weapon_skill_filter.min_level))
        self._refresh_skill_choices()
        self._refresh_rules_tree()

    def _sync_ui_to_config(self, *, save: bool = True, update_scan_region: bool = False) -> None:
        c = self.config
        c.target_window_title = self.var_window_title.get().strip()
        try:
            c.min_matched_rules = max(1, int(self.var_min_matched.get()))
        except Exception:
            c.min_matched_rules = 1
        c.ignore_diacritics = bool(self.var_ignore_diacritics.get())
        try:
            c.delay_after_click = max(0.05, float(self.var_delay_click.get()))
        except Exception:
            c.delay_after_click = 0.45
        try:
            c.delay_between_loops = max(0.02, float(self.var_delay_loop.get()))
        except Exception:
            c.delay_between_loops = 0.15
        try:
            c.max_clicks = max(0, int(self.var_max_clicks.get()))
        except Exception:
            c.max_clicks = 0
        c.weapon_change_timeout = weapon_change_timeout(self.var_weapon_change_timeout.get())
        c.click_mode = LABEL_TO_CLICK_MODE.get(self.var_click_mode.get(), "background")
        c.beep_on_match = bool(self.var_beep.get())
        c.save_match_screenshot = bool(self.var_save_ss.get())
        try:
            level = int(self.var_skill_level.get())
        except ValueError:
            level = 0
        c.weapon_skill_filter = WeaponSkillFilter(
            self.var_skill_enabled.get(), self.var_skill_sect.get().strip(), self.var_skill_name.get().strip(), level,
        )
        c.weapon_use_opts = self.var_weapon_use_opts.get()
        if save:
            self._save_weapon_config(update_scan_region=update_scan_region)

    def _save_weapon_config(self, *, update_scan_region: bool = False) -> None:
        self.config.save(update_scan_region=update_scan_region)
        self._refresh_pos_labels()

    def _save_weapon_hover_mode(self, _event=None) -> None:
        label = self.var_weapon_hover_mode.get()
        mode = LABEL_TO_WEAPON_HOVER.get(label)
        current = self.config.effective_weapon_hover_mode
        if mode == "virtual" and current != "virtual":
            problem = frida_problem()
            if problem or not messagebox.askokcancel("Rê ảo (thử nghiệm)", VIRTUAL_HOVER_WARNING,
                                                     icon="warning", default="cancel"):
                self.var_weapon_hover_mode.set(WEAPON_HOVER_LABELS[current])
                if problem:
                    self._log(f"Không bật Rê ảo: {problem} Giữ kiểu rê {WEAPON_HOVER_LABELS[current]}.")
                    messagebox.showerror("Chưa dùng được Rê ảo", problem)
                return
            self._hover_mode_before_virtual = current
        elif mode != "virtual" and current == "virtual":
            self._virtual_hover.detach("Tắt chế độ Rê ảo.")
        try:
            backup = self.config.save_weapon_hover_mode(mode)
        except (OSError, ValueError, KeyError) as exc:
            self.var_weapon_hover_mode.set(WEAPON_HOVER_LABELS[self.config.effective_weapon_hover_mode])
            messagebox.showerror("Không lưu được kiểu rê", str(exc))
            return
        suffix = f" Bản sao cấu hình: {backup}" if backup else ""
        self._log(f"Đã lưu kiểu rê Vũ Khí: {label}.{suffix}")

    def _offer_first_hover_mode(self) -> None:
        """Máy chưa từng chọn kiểu rê: đề nghị Rê ảo + WGC một lần. Vẫn phải xác nhận rủi ro gắn Frida mới bật."""
        if self.config.weapon_hover_mode in WEAPON_HOVER_MODES or frida_problem():
            return
        wanted = messagebox.askyesno("Chọn Kiểu rê cho máy này", FIRST_HOVER_CHOICE + VIRTUAL_HOVER_WARNING,
                                     icon="warning", default="no")
        mode = "virtual" if wanted else "background"
        try:
            self.config.save_weapon_hover_mode(mode)
            if wanted and self.config.weapon_capture_mode != "wgc" and not wgc_problem():
                self.config.save_weapon_capture_mode("wgc")
        except (OSError, ValueError) as exc:
            self._log(f"Không lưu được kiểu rê: {exc}")
            return
        self.var_weapon_hover_mode.set(WEAPON_HOVER_LABELS[mode])
        self.var_weapon_capture_mode.set(WEAPON_CAPTURE_LABELS[self.config.weapon_capture_mode])
        self._log(f"Kiểu rê Vũ Khí: {WEAPON_HOVER_LABELS[mode]}; chụp ảnh xác nhận: "
                  f"{WEAPON_CAPTURE_LABELS[self.config.weapon_capture_mode]}.")

    def _weapon_config_snapshot(self) -> AppConfig:
        self._sync_ui_to_config(save=False)
        self.config.refresh_scan_region()
        self._refresh_pos_labels()
        return deepcopy(self.config)

    def _save_weapon_capture_mode(self, _event=None) -> None:
        label = self.var_weapon_capture_mode.get()
        try:
            self.config.save_weapon_capture_mode(LABEL_TO_WEAPON_CAPTURE[label])
        except (OSError, ValueError, KeyError) as exc:
            self.var_weapon_capture_mode.set(WEAPON_CAPTURE_LABELS[self.config.weapon_capture_mode])
            messagebox.showerror("Không lưu được kiểu chụp ảnh", str(exc))
            return
        self._log(f"Đã lưu kiểu chụp ảnh xác nhận Vũ Khí: {label}.")

    def _save_weapon_skill_filter(self) -> None:
        self._sync_ui_to_config(save=False)
        error = skill_filter_error(self.config.weapon_skill_filter)
        if error:
            messagebox.showwarning("Bộ lọc kỹ năng", error)
            return
        self._save_weapon_config()
        self._log("Đã lưu bộ lọc kỹ năng và chế độ lọc OPT.")

    def _move_rule_to_weapon_skill(self) -> None:
        idx = self._get_selected_rule_idx()
        if idx is None:
            messagebox.showwarning("Chưa chọn OPT", "Chọn dòng kỹ năng trong bảng OPT trước.")
            return
        rule = self.config.rules[idx]
        caption = (f"Dùng «{rule.name}» làm tên lọc kỹ năng và tắt dòng OPT đã chọn? "
                   "Dòng OPT được giữ trong bảng để bật lại.")
        if self.var_skill_name.get().strip() and self.var_skill_name.get().strip() != rule.name:
            caption += " Thao tác sẽ thay tên kỹ năng đã nhập."
        if not messagebox.askyesno("Chuyển OPT sang lọc kỹ năng", caption):
            return
        self.var_skill_name.set(rule.name)
        threshold = rule.min_value
        level = max(1, math.ceil(threshold)) if threshold is not None and math.isfinite(threshold) else 1
        self.var_skill_level.set(str(level))
        self.var_skill_enabled.set(True)
        rule.enabled = False
        duplicates = [other for other in self.config.rules
                      if other.enabled and other.name.casefold() == rule.name.casefold()]
        if duplicates and messagebox.askyesno("OPT trùng tên", f"Tắt thêm {len(duplicates)} dòng OPT trùng tên?"):
            for duplicate in duplicates:
                duplicate.enabled = False
        self._refresh_rules_tree()
        self.tree_rules.selection_set(str(idx))
        self._save_weapon_skill_filter()

    def _refresh_windows(self) -> None:
        wins = list_visible_windows()
        self._window_map = {}
        titles = []
        for hwnd, title in wins:
            label = f"{title}  [ID:{hwnd}]"
            self._window_map[label] = hwnd
            titles.append(label)
        self.combo_window.configure(values=titles)

    def _on_window_selected(self, _event: tk.Event) -> None:
        label = self.var_window_title.get().strip()
        self._target_hwnd = self._window_map.get(label)
        if not self._target_hwnd:
            clean_title = label.split("  [ID:")[0].strip()
            self._target_hwnd = find_window_by_title(clean_title)
        self._sync_ui_to_config()
        if self._target_hwnd:
            self._log(f"Đã gắn cửa sổ game: '{label}' (HWND={self._target_hwnd})")

    def _resolve_target_hwnd(self) -> Optional[int]:
        if self.game_target.selected:
            return self.game_target.resolve_hwnd()
        if is_valid_window(self._target_hwnd):
            return self._target_hwnd
        label = self.var_window_title.get().strip()
        if label in self._window_map and is_valid_window(self._window_map[label]):
            self._target_hwnd = self._window_map[label]
            return self._target_hwnd
        if label:
            clean_title = label.split("  [ID:")[0].strip()
            found = find_window_by_title(clean_title)
            if found:
                self._target_hwnd = found
                return found
        if self.config.click_point:
            hwnd, _t = get_window_at_point(*self.config.click_point)
            if hwnd:
                self._target_hwnd = hwnd
                return hwnd
        return None

    def _refresh_pos_labels(self) -> None:
        if self.config.click_point:
            x, y = self.config.click_point
            self.lbl_click_pt.configure(text=f"X={x}, Y={y}", foreground="#15803d")
        else:
            self.lbl_click_pt.configure(text="Chưa chọn", foreground="#b91c1c")

        if self.config.scan_region:
            x, y, w, h = self.config.scan_region
            self.lbl_scan_reg.configure(text=f"X={x}, Y={y}, W={w}, H={h}", foreground="#15803d")
        else:
            self.lbl_scan_reg.configure(text="Chưa vẽ (không bắt buộc)", foreground="#64748b")
        self.lbl_hover_pt.configure(text="Đã chọn" if self.config.weapon_hover_point else "Chưa chọn")

    def _refresh_rules_tree(self) -> None:
        for item in self.tree_rules.get_children():
            self.tree_rules.delete(item)
        for idx, r in enumerate(self.config.rules):
            min_str = "" if r.min_value is None else f"{r.min_value:g}"
            self.tree_rules.insert(
                "",
                tk.END,
                iid=str(idx),
                values=(
                    "✔" if r.enabled else "✘",
                    r.name,
                    min_str if min_str else "(bất kỳ)",
                    "Bắt buộc" if r.required else "Không",
                ),
            )

    def _add_rule(self) -> None:
        name = self.var_new_name.get().strip()
        if not name:
            messagebox.showwarning("Thiếu thông tin", "Vui lòng nhập hoặc chọn tên dòng thuộc tính.")
            return
        min_raw = self.var_new_min.get().strip()
        min_val: Optional[float] = None
        if min_raw:
            try:
                min_val = float(min_raw.replace(",", "."))
            except ValueError:
                messagebox.showerror("Sai định dạng", "Giá trị tối thiểu phải là số (VD: 500 hoặc 12.5).")
                return
        self.config.rules.append(
            StatRule(
                name=name,
                min_value=min_val,
                required=bool(self.var_new_req.get()),
                enabled=True,
            )
        )
        self.var_new_min.set("")
        self.var_new_req.set(False)
        self._refresh_rules_tree()
        self._sync_ui_to_config()

    def _get_selected_rule_idx(self) -> Optional[int]:
        sel = self.tree_rules.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except ValueError:
            return None

    def _toggle_rule_enabled(self) -> None:
        idx = self._get_selected_rule_idx()
        if idx is None:
            return
        self.config.rules[idx].enabled = not self.config.rules[idx].enabled
        self._refresh_rules_tree()
        self.tree_rules.selection_set(str(idx))
        self._sync_ui_to_config()

    def _toggle_rule_required(self) -> None:
        idx = self._get_selected_rule_idx()
        if idx is None:
            return
        self.config.rules[idx].required = not self.config.rules[idx].required
        self._refresh_rules_tree()
        self.tree_rules.selection_set(str(idx))
        self._sync_ui_to_config()

    def _delete_selected_rule(self) -> None:
        idx = self._get_selected_rule_idx()
        if idx is None:
            return
        del self.config.rules[idx]
        self._refresh_rules_tree()
        self._sync_ui_to_config()

    def _clear_rules(self) -> None:
        if not self.config.rules:
            return
        if messagebox.askyesno("Xác nhận", "Xóa toàn bộ danh sách dòng yêu cầu?"):
            self.config.rules.clear()
            self._refresh_rules_tree()
            self._sync_ui_to_config()

    def _load_hoa_son_preset(self) -> None:
        if self.config.rules and not messagebox.askyesno("Nạp OPT Hoa Sơn", "Thay danh sách OPT hiện tại bằng preset Hoa Sơn?"):
            return
        self.config.rules = default_hoa_son_rules()
        self._refresh_rules_tree()
        self._sync_ui_to_config()
        self._log(f"Đã nạp preset Hoa Sơn ({len(self.config.rules)} OPT).")

    # ---------------- Screen Selection & Testing ----------------

    def _pick_click_point(self) -> None:
        if self._running or self._weapon_testing:
            return
        self.root.iconify()
        self.root.after(200, self._do_pick_click_point)

    def _do_pick_click_point(self) -> None:
        pt = ScreenOverlaySelector(self.root, mode="point").run()
        # Lấy cửa sổ game ngay dưới điểm vừa chọn trước khi hiện lại tool
        detected_hwnd, detected_title = (None, "")
        if pt is not None:
            detected_hwnd, detected_title = get_window_at_point(pt[0], pt[1])
        self.root.deiconify()
        if pt is not None:
            client = get_client_screen_rect(detected_hwnd) if detected_hwnd else None
            if client is None or not contains_region(client, (*pt, 1, 1)):
                messagebox.showwarning("Điểm bấm không hợp lệ", "Hãy chọn nút Tẩy Luyện trong cửa sổ game.")
                return
            self.config.click_point = pt
            self.config.click_reference_client = client
            if detected_hwnd and detected_title:
                self._target_hwnd = detected_hwnd
                self._refresh_windows()
                self.var_window_title.set(f"{detected_title}  [ID:{detected_hwnd}]")
            self._refresh_pos_labels()
            self._sync_ui_to_config()
            self._log(f"Đã chọn nút Tẩy Luyện tại: X={pt[0]}, Y={pt[1]} (Cửa sổ: '{detected_title}' [ID:{detected_hwnd}])")

    def _pick_scan_region(self) -> None:
        if self._running or self._weapon_testing:
            return
        # Rê vào vũ khí cho bảng hiện ra, chụp khung game rồi mở cửa sổ vẽ trên ảnh đó.
        self._test_ocr(pick_region=True)

    def _open_region_picker(self, reading: WeaponReading, client) -> None:
        if reading.scene is None:
            messagebox.showwarning("Chưa vẽ được vùng OPT", reading.issue or "Không chụp được khung game.")
            return
        RegionPicker(self.root, "Vẽ vùng OPT - Vũ Khí", reading.scene, reading.lines or reading.opts_seen,
                     lambda rect: self._save_scan_region(to_client(rect, reading.scale, client), client),
                     guess=reading.selection, problem=reading.issue)

    def _save_scan_region(self, reg, client) -> None:
        old_region = self.config.scan_region, self.config.scan_reference_client
        self.config.scan_region, self.config.scan_reference_client = reg, client
        try:
            self._sync_ui_to_config(update_scan_region=True)
        except (OSError, ValueError) as exc:
            self.config.scan_region, self.config.scan_reference_client = old_region
            self._refresh_pos_labels()
            messagebox.showerror("Không lưu được vùng quét", str(exc))
            return
        self._refresh_pos_labels()
        self._log(f"Đã lưu vùng OPT dự phòng {reg[2]}x{reg[3]} tại ({reg[0] - client[0]}, {reg[1] - client[1]}) trong khung "
                  f"game {client[2]}x{client[3]}. Đổi cỡ cửa sổ game thì phải vẽ lại.")

    def _pick_weapon_hover(self) -> None:
        if self._running or self._weapon_testing:
            return
        self.root.iconify()
        self.root.after(200, self._do_pick_weapon_hover)

    def _do_pick_weapon_hover(self) -> None:
        point = ScreenOverlaySelector(
            self.root, mode="point",
            prompt="Chọn biểu tượng vũ khí để tự rê chuột hiện tooltip. Esc để hủy.",
        ).run()
        self.root.deiconify()
        if point is None:
            return
        try:
            _hwnd, client = self._weapon_client(self.var_window_title.get().strip())
            if not contains_region(client, (*point, 1, 1)):
                raise ValueError("Điểm rê phải nằm trong cửa sổ game đã chọn.")
        except ValueError as exc:
            messagebox.showwarning("Điểm rê không hợp lệ", str(exc))
            return
        self.config.weapon_hover_point = (point[0] - client[0], point[1] - client[1])
        self.config.weapon_hover_client_size = client[2:]
        self._refresh_pos_labels()
        self._sync_ui_to_config()
        if self.config.scan_region is not None:
            self._test_ocr()

    def _selected_game_hwnd(self) -> int:
        hwnd = self.game_target.resolve_hwnd()
        if not is_tngh_game_window(hwnd):
            raise ValueError(f"Không thấy game đã chọn ({self.game_target.describe()}). "
                             "Hãy mở lại game hoặc chọn lại ở nút 🎮 trên cùng.")
        return hwnd

    def _weapon_hwnd(self, label: str) -> int:
        if self.game_target.selected:
            return self._selected_game_hwnd()
        hwnd = self._window_map.get(label)
        if not is_valid_window(hwnd):
            if label:
                title = label.split("  [ID:")[0].strip().casefold()
                candidates = [h for h, name in list_visible_windows()
                              if name.casefold().startswith(title) and is_tngh_game_window(h)]
                hwnd = candidates[0] if len(candidates) == 1 else None
            else:
                hwnd = find_tngh_game_hwnd()
        if not is_tngh_game_window(hwnd):
            raise ValueError("Không xác minh được cửa sổ game. Hãy làm mới và chọn đúng cửa sổ.")
        return hwnd

    def _weapon_client(self, label: str) -> tuple[int, tuple[int, int, int, int]]:
        hwnd = self._weapon_hwnd(label)
        client = get_client_screen_rect(hwnd)
        if client is None:
            raise ValueError("Không đo được vùng hiển thị game. Hãy mở lại cửa sổ game.")
        return hwnd, client

    def _weapon_configured_hwnd(self, cfg: AppConfig) -> int:
        # Chưa chọn điểm rê vẫn đi tiếp: bảng Đúc lại Thần Khí cho biết ô vũ khí; không có thì _weapon_scan_target báo.
        if (cfg.weapon_hover_point is not None and cfg.weapon_hover_client_size is not None and not contains_region(
                (0, 0, *cfg.weapon_hover_client_size), (*cfg.weapon_hover_point, 1, 1))):
            raise ValueError("Điểm rê nằm ngoài khung game đã lưu. Hãy chọn lại điểm rê.")
        if cfg.weapon_capture_mode == "wgc":
            if self.game_target.selected:
                return self._selected_game_hwnd()
            hwnd = self._window_map.get(cfg.target_window_title)
            if is_tngh_game_window(hwnd):
                return hwnd
            raise ValueError("WGC: hãy làm mới danh sách và chọn đúng cửa sổ game đang mở.")
        return self._weapon_hwnd(cfg.target_window_title)

    def _weapon_scan_target(self, cfg: AppConfig, hwnd: int):
        if not is_tngh_game_window(hwnd):
            raise ValueError(f"Mất cửa sổ game HWND={hwnd}.")
        client = get_client_screen_rect(hwnd)
        if client is None:
            raise ValueError("Game đang thu nhỏ hoặc chưa có khung client hợp lệ.")
        region = (client if self._weapon_region_problem(cfg, client)
                  else resolve_weapon_region(cfg.scan_region, cfg.scan_reference_client, client))
        found = self._weapon_game_points(cfg, hwnd, client)
        self._weapon_game_click = found and found[0]
        if found:
            return hwnd, client, region, found[1]
        if cfg.weapon_hover_point is None or cfg.weapon_hover_client_size is None:
            raise ValueError("Hãy chọn điểm rê trên biểu tượng vũ khí.")
        if tuple(cfg.weapon_hover_client_size) != tuple(client[2:]):
            raise ValueError(size_changed("Điểm rê vũ khí", cfg.weapon_hover_client_size, client[2:]))
        hover = (client[0] + cfg.weapon_hover_point[0], client[1] + cfg.weapon_hover_point[1])
        if not contains_region(client, (*hover, 1, 1)):
            raise ValueError("Điểm rê nằm ngoài cửa sổ game. Hãy chọn lại.")
        return hwnd, client, region, hover

    def _weapon_game_points(self, cfg: AppConfig, hwnd: int, client):
        """(nút Đúc lại, ô vũ khí) theo game khi bảng Thần Khí đang mở; None = dùng điểm chọn tay như cũ.

        Bảng đang mở mà nút bị che, sai bố cục, hoặc khác nút người dùng đã chọn ở đúng cỡ cửa sổ này thì dừng.
        """
        reader = self._weapon_frida_reader()
        try:
            reader.ensure(hwnd)
        except Exception:
            return None  # Không gắn được Frida: lúc đọc món sẽ báo lý do.
        try:
            frames = reader.artifact_points(hwnd, time.sleep)
        except StopProbe as exc:
            raise ValueError(f"Bảng Đúc lại Thần Khí: {exc}") from exc
        if frames is None:
            return self._weapon_measured_points(cfg, hwnd, client)
        click, item = frames
        saved = cfg.click_reference_client
        if cfg.click_point and saved is not None and tuple(saved[2:]) == tuple(client[2:]):
            point = (cfg.click_point[0] - saved[0] + client[0], cfg.click_point[1] - saved[1] + client[1])
            if not click.contains(point):
                raise ValueError("Bảng Đúc lại Thần Khí đang mở nhưng nút đã chọn không phải nút Đúc lại của bảng này. "
                                 "Hãy đóng bảng đó, hoặc chọn lại nút")
        return click.center, item.center

    def _weapon_measured_points(self, cfg: AppConfig, hwnd: int, client):
        """(nút, ô vũ khí) của bảng phải chọn tay, khi điểm đã chọn không còn đúng cỡ cửa sổ này.

        Lần đo máy chỉ cho TÊN nút và ô; vị trí vẫn hỏi game ngay lúc này, đứng yên và không bị che. None: chọn tay như cũ.
        """
        reference, size = cfg.click_reference_client, tuple(client[2:])
        if (not cfg.click_point or cfg.weapon_hover_point is None  # Chưa từng chọn: không tự chọn thay.
                or reference is not None and tuple(reference[2:]) == size
                and tuple(cfg.weapon_hover_client_size or ()) == size):
            return None
        names = do_may.params(hwnd).weapon
        if names is None:
            return None
        try:
            frames = self._weapon_frida_reader().named_points(hwnd, names, time.sleep)
        except StopProbe as exc:
            raise ValueError(f"Bảng đã đo ở máy này: {exc}") from exc
        return frames and (frames[0].center, frames[1].center)

    def _weapon_scale(self, hwnd: int) -> float:
        """Hệ số đưa ảnh bảng OPT về cỡ đã đo ngưỡng: theo cỡ giao diện hỏi từ game, không hỏi được thì theo DPI."""
        reader = getattr(self, "_frida_weapon", None)
        unit = reader.ui_unit(hwnd) if reader is not None else None
        if isinstance(unit, float) and self._reminded_unit != unit:
            self._reminded_unit = unit
            if text := do_may.scale_reminder(hwnd, unit):
                self.root.after(0, self._show_reminder, self._log, text)
        return interface_scale(unit) if isinstance(unit, float) else tooltip_scale(hwnd)

    @staticmethod
    def _weapon_region_problem(cfg: AppConfig, client) -> str:
        """Vì sao không dùng được vùng OPT vẽ tay; rỗng = dùng được. Vùng này chỉ là dự phòng."""
        if cfg.scan_region is None:
            return "Chưa vẽ vùng OPT."
        try:
            resolve_weapon_region(cfg.scan_region, cfg.scan_reference_client, client)
        except ValueError as exc:
            return str(exc)
        return ""

    def _hide_weapon_ui(self) -> None:
        self._weapon_root_state = self.root.state()
        self._hidden_weapon_previews = {top: top.state() for top in self._weapon_previews
                                        if top.state() in ("normal", "zoomed")}
        for top in self._hidden_weapon_previews:
            top.withdraw()
        self.root.withdraw()

    def _restore_weapon_ui(self) -> None:
        if self._weapon_root_state is None:
            return
        state, previews = self._weapon_root_state, self._hidden_weapon_previews
        self._weapon_root_state, self._hidden_weapon_previews = None, {}
        self.root.deiconify()
        if state == "zoomed":
            self.root.state("zoomed")
        for top, preview_state in previews.items():
            if top.winfo_exists():
                top.state(preview_state)

    def _wait_for_weapon_game(self, cfg: AppConfig, hwnd: int, stop: threading.Event):
        wgc = cfg.weapon_capture_mode == "wgc"
        deadline = time.monotonic() + 2.5
        while not stop.is_set():
            if not is_tngh_game_window(hwnd):
                raise ValueError(f"Mất cửa sổ game HWND={hwnd} trước khi quét.")
            try:
                target = self._weapon_scan_target(cfg, hwnd)
            except ValueError as exc:
                problem = str(exc)
            else:
                _hwnd, _client, region, hover = target
                if wgc:
                    problem = ("" if cfg.effective_weapon_hover_mode in CURSORLESS_HOVER_MODES
                               else foreground_region_problem(hwnd, (*hover, 1, 1)))
                else:
                    problem = foreground_region_problem(hwnd, region) or foreground_region_problem(hwnd, (*hover, 1, 1))
                if not problem:
                    source = "WGC" if wgc else "màn hình"
                    self.root.after(0, self._log, f"Đã xác minh game HWND={hwnd}, quét {source} vùng {region}, điểm rê {hover}.")
                    self.root.after(0, self._log, f"{describe_game_dpi(hwnd, _client)} | "
                                    f"{describe_tooltip_image(region[2:], self._weapon_scale(hwnd))}.")
                    return target
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                expectation = ("cửa sổ game" if wgc and cfg.effective_weapon_hover_mode in CURSORLESS_HOVER_MODES
                               else "game ở tiền cảnh")
                raise ValueError(f"Quá thời gian chờ {expectation}: {problem}.")
            stop.wait(min(0.08, remaining))
        return None

    def _start_weapon_worker(self, cfg: AppConfig, hwnd: int, stop: threading.Event, worker) -> threading.Thread:
        thread = threading.Thread(target=worker, daemon=True)
        screen_capture = cfg.weapon_capture_mode == "screen"
        if screen_capture:
            self._hide_weapon_ui()

        def launch() -> None:
            if screen_capture and not stop.is_set():
                # Yêu cầu tiền cảnh một lần. Worker tự kiểm tra kết quả Windows.
                bring_window_to_front(hwnd)
            thread.start()

        self.root.after_idle(launch)
        return thread

    @staticmethod
    def _check_weapon_view(hwnd, client, bounds, *, require_foreground=True) -> None:
        live = get_client_screen_rect(hwnd) if is_tngh_game_window(hwnd) else None
        if live != client:
            error = WindowGeometryChanged if live is not None else ValueError
            raise error(f"Cửa sổ game đã thay đổi (client {client} → {live}). Hãy chạy lại Test đọc.")
        if require_foreground:
            problem = foreground_region_problem(hwnd, bounds)
            if problem:
                raise ValueError(f"Đã mất vùng game xác minh: {problem}.")

    @staticmethod
    def _weapon_capture_session(cfg, target):
        return open_wgc_window(target[0], target[1]) if cfg.weapon_capture_mode == "wgc" else nullcontext()

    @staticmethod
    def _weapon_click_point(cfg: AppConfig, client, hover):
        if not cfg.click_point:
            raise ValueError("Hãy chọn tọa độ nút Tẩy Luyện, hoặc mở bảng Đúc lại Thần Khí.")
        x, y = cfg.click_point
        reference = cfg.click_reference_client
        if reference is not None:
            if not contains_region(reference, (x, y, 1, 1)):
                raise ValueError("Điểm bấm nằm ngoài khung game đã lưu. Hãy chọn lại điểm bấm.")
            if tuple(reference[2:]) != tuple(client[2:]):
                raise ValueError(size_changed("Nút Tẩy Luyện", reference[2:], client[2:]))
            x, y = x - reference[0] + client[0], y - reference[1] + client[1]
        elif cfg.scan_reference_client is not None and client != cfg.scan_reference_client:
            raise ValueError("Điểm bấm cũ chưa có khung tham chiếu. Hãy chọn lại điểm bấm Tẩy Luyện.")
        point = (x, y)
        if not contains_region(client, (*point, 1, 1)) or point == hover:
            raise ValueError("Điểm bấm ngoài vùng game hoặc trùng điểm rê. Hãy chọn lại điểm bấm.")
        return point

    def _scan_weapon(self, cfg: AppConfig, target, stop: threading.Event, previous=None, *, wgc=None,
                     keep_scene=False):
        hwnd, client, region, hover = target
        # Ảnh chụp được đưa về cỡ như khi game ở màn chính; mọi ngưỡng pixel phía sau giữ nguyên.
        scale = self._weapon_scale(hwnd)
        mode = cfg.effective_weapon_hover_mode
        background_hover = mode == "background"
        virtual_hover = mode == "virtual"
        quick_cursor = None
        hover_attempt = 0
        neutral_count = 0

        @contextmanager
        def quick_hover_context():
            nonlocal quick_cursor
            with temporary_cursor_position() as cursor:
                quick_cursor = cursor
                try:
                    yield
                finally:
                    quick_cursor = None

        def move_hover(point, *, centered=False) -> None:
            if wgc is None:
                self._check_weapon_view(hwnd, client, region)
                self._check_weapon_view(hwnd, client, (*point, 1, 1))
            else:
                wgc.verify()
                self._check_weapon_view(hwnd, client, (*point, 1, 1),
                                        require_foreground=mode not in CURSORLESS_HOVER_MODES)
            if virtual_hover:
                message = self._virtual_hover.hover(hwnd, point)
                if centered:
                    self.root.after(0, self._log, f"Lần rê {hover_attempt}: {message}")
            elif background_hover:
                method_index = (hover_attempt - 1) % 3
                receiver, client_point = send_weapon_hover(
                    hwnd, *point, queued=method_index == 0, use_child=method_index == 2,
                    notify_hover=method_index == 2 and centered,
                )
                if centered and wgc is not None:
                    method = ("PostMessage WM_MOUSEMOVE", "SendMessageTimeout WM_MOUSEMOVE",
                              "SendMessageTimeout WM_MOUSEMOVE + WM_MOUSEHOVER")[method_index]
                    self.root.after(0, self._log, f"Rê ngầm lần {hover_attempt}: {method} thành công "
                                    f"tới HWND={receiver}, client={client_point}. Đang kiểm tra tooltip bằng WGC.")
            elif quick_cursor is not None:
                quick_cursor[0](*point)
            else:
                move_to(*point)

        def hover_weapon() -> None:
            nonlocal hover_attempt
            hover_attempt += 1
            # Nhích nhẹ rồi về tâm như Tứ Linh để game nhận lại hover ở mỗi lần thử.
            x, y = hover
            delta = 1 if background_hover or virtual_hover else 3
            nudge = (x + delta, y) if contains_region(client, (x + delta, y, 1, 1)) else (x - delta, y)
            move_hover(nudge)
            if not stop.wait(0.04):
                move_hover(hover, centered=True)

        def capture(bounds) -> Image.Image:
            if quick_cursor is not None:
                quick_cursor[1]()
            if wgc is not None:
                raw = wgc.grab(bounds, stop)
            else:
                self._check_weapon_view(hwnd, client, bounds)
                try:
                    raw = self.ocr.capture_region(bounds)
                except Exception as exc:
                    raise WeaponFrameUnavailable(f"Chụp màn hình vùng {bounds} lỗi: {exc}") from exc
                self._check_weapon_view(hwnd, client, bounds)
            if quick_cursor is not None:
                quick_cursor[1]()
            if raw.size != bounds[2:]:
                raise WeaponFrameUnavailable(f"Ảnh màn hình {raw.size} không đủ vùng yêu cầu {bounds[2:]}.")
            return scale_image(raw, scale)

        def neutral() -> None:
            # Chỗ trống để tooltip vũ khí tắt trước lần rê (game chỉ dựng lại tooltip khi chuột vào lại biểu tượng).
            # Mỗi lần gọi đổi một chỗ: góc trên trái có thể có giao diện tự hiện tooltip khác.
            nonlocal neutral_count
            x, y, w, h = client
            points = [point for point in ((x + 8, y + 8), (x + w // 2, y + 8), (x + 8, y + h // 2))
                      if region == client or not contains_region(region, (*point, 1, 1))] or [(x + 8, y + 8)]
            point = points[neutral_count % len(points)]
            neutral_count += 1
            move_hover(point)

        rule = WEAPON_CURSOR_RULES.get(mode)
        guard = RealCursorGuard(hwnd, rule, target=hover, log=self._log_from_thread) if rule else None

        with quick_hover_context() if mode == "quick_restore" else nullcontext():
            reading = self._read_weapon_frida(cfg, hwnd, region, hover_weapon, capture, stop, previous, scale,
                                              neutral=neutral, guard=guard, client=client,
                                              whole_client=lambda: wgc is not None or not foreground_region_problem(hwnd, client))
            if keep_scene and reading is not None:
                # Ảnh cả khung game lúc bảng còn hiện, kể cả khi đọc lỗi, để người dùng vẽ vùng trên đó.
                bounds = (client[0], client[1], client[2] - 1, client[3] - 1)
                selection = None
                if reading.search is not None and reading.detected is not None:
                    x, y, w, h = reading.detected
                    selection = (x + round((reading.search[0] - bounds[0]) * scale),
                                 y + round((reading.search[1] - bounds[1]) * scale), w, h)
                reading = replace(reading, scene=capture(bounds), selection=selection)
            return reading

    def _weapon_frida_reader(self) -> FridaTabReader:
        if self._frida_weapon is None:
            samples = (lambda: LOGS_DIR / f"frida_mau_{datetime.date.today():%Y-%m-%d}.jsonl") if SCAN_ONLY_FORCED else None
            self._frida_weapon = FridaTabReader("Vũ Khí", self._log_from_thread, samples_path=samples)
        return self._frida_weapon

    def _read_weapon_frida(self, cfg: AppConfig, hwnd: int, region, hover_weapon, capture, stop: threading.Event,
                           previous, scale: float, *, neutral=None, guard=None,
                           client=None, whole_client=lambda: False) -> Optional[WeaponReading]:
        """Đọc mọi OPT + kỹ năng của vũ khí bằng Frida. Không OCR. Lỗi/không chắc → reading.issue để luồng gọi DỪNG."""
        blank = Image.new("RGB", (max(1, region[2]), max(1, region[3])), (15, 23, 42))
        reader = self._weapon_frida_reader()
        try:
            reader.ensure(hwnd)
        except Exception as exc:
            return WeaponReading(blank, blank, [], None, issue=(
                f"Frida không gắn được vào game: {exc}. Đã dừng, không bấm tẩy. Chạy tool bằng quyền Admin; "
                "nếu báo thiếu bộ nhớ thì khởi động lại game."), scale=scale)

        # Tự tìm tooltip trong cả cửa sổ game; vùng quét chọn lệch (máy khác 23/12: chỉ trúng mép) không còn làm sai
        # việc xác nhận hiện/tắt. Màn hình bị cửa sổ khác che một phần thì chỉ nhìn được vùng quét như cũ.
        static = getattr(self, "_weapon_static_green", None)
        if static is None:
            static = self._weapon_static_green = StaticGreen()
        # Bớt 1 px: cửa sổ phóng to có client dài hơn khung ảnh WGC đúng 1 px.
        search = (client[0], client[1], client[2] - 1, client[3] - 1) if client is not None else None
        region_problem = self._weapon_region_problem(cfg, client) if client is not None else ""
        last = {}

        def panel_image(panel):
            """Ảnh đúng khung bảng thuộc tính do game cho biết; phải thấy chữ OPT xanh trong đó."""
            last.clear()
            x, y, w, h = panel.crop(search[:2], search[2:])
            if min(w, h) < 20:
                return False, None
            bounds = (search[0] + x, search[1] + y, w, h)
            try:
                image = capture(bounds)
            except WeaponFrameUnavailable:
                return False, None
            last["found"], last["bounds"] = (0, 0, *image.size), bounds
            return filter_green_text(image)[1] >= MIN_TOOLTIP_BANDS, image

        def shows_tooltip():
            last.clear()
            if search is not None and whole_client():
                try:
                    scene = capture(search)
                except WeaponFrameUnavailable:
                    return False, None
                last["scene"] = scene
                found = static.new_tooltip(scene)
                if found is not None:
                    last["found"], last["bounds"] = found, search
                    return True, crop_rect(scene, found)
            if region_problem:
                return False, last.get("scene")
            try:
                image = capture(region)
            except WeaponFrameUnavailable:
                return False, None
            _ink, bands, _clipped = filter_green_text(image)
            # Đã nhìn cả cửa sổ mà không thấy khối OPT: chỉ tin vùng quét nếu nó có đủ 5 dòng.
            return bands >= (OPT_COUNT if "scene" in last else MIN_TOOLTIP_BANDS), image

        def not_closed() -> None:
            if "scene" in last:
                static.learn(last["scene"])

        read = reader.read(
            hwnd, hover_weapon, wait=stop.wait,
            parse=lambda records: parse_latest(records, opt_count=OPT_COUNT, need_skill=True),
            shows_tooltip=shows_tooltip, previous_key=(previous.text_key or None) if previous is not None else None,
            neutral=neutral, guard=guard, not_closed=not_closed if search is not None else None,
            missing=lambda records: describe_missing(records, opt_count=OPT_COUNT, need_skill=True),
            deadline_s=cfg.weapon_change_timeout if previous is not None else 0.0,
            panel_image=panel_image if search is not None else None)
        if read is None:
            return None
        self.root.after(0, self._log, describe_read("Vũ Khí", read))
        image = read.image if read.image is not None else blank
        if read.problem or read.item is None:
            hint = f" Vùng dự phòng không dùng được: {region_problem}" if region_problem and read.item is not None else ""
            return WeaponReading(image, image, [], None, read.wait_ms / 1000,
                                 issue=f"[Frida] {read.problem}. Đã dừng, không bấm tẩy tiếp.{hint}", scale=scale,
                                 opts_seen=read.item.opts if read.item else ())
        if read.panel is not None:
            self.root.after(0, self._log, f"Bảng thuộc tính theo game: {last['bounds']} px, đang rê {read.panel.control} "
                            f"trong {read.panel.dialog}.")
        elif "found" in last:
            self.root.after(0, self._log, f"Bảng thuộc tính tự tìm trên ảnh: {last['found']}.")
        skill = parse_weapon_skill(read.item.skill or "")
        issue = "" if skill else f"[Frida] không tách được tên/cấp kỹ năng «{read.item.skill}». Đã dừng."
        return WeaponReading(image, image, list(read.item.opts), skill, read.wait_ms / 1000, issue, scale=scale,
                             text_key=read.item.key, detected=last.get("found"),
                             search=last.get("bounds"))

    def _log_from_thread(self, msg: str) -> None:
        try:
            self.root.after(0, self._log, msg)
        except (RuntimeError, tk.TclError):
            write_log("tay-vu-khi", msg)

    def _attach_virtual_hover(self, hwnd: int, label: str) -> bool:
        """Gắn hook trên luồng worker; thất bại thì báo rõ và trả về kiểu rê cũ."""
        try:
            self._virtual_hover.attach(hwnd)
            return True
        except (VirtualHoverError, OSError) as exc:
            self.root.after(0, self._virtual_hover_failed, f"{label} {exc}")
            return False

    def _virtual_hover_failed(self, error: str) -> None:
        self._log(error)
        if self.config.effective_weapon_hover_mode == "virtual":
            previous = self._hover_mode_before_virtual
            try:
                self.config.save_weapon_hover_mode(previous)
            except (OSError, ValueError) as exc:
                self._log(f"Không lưu lại được kiểu rê cũ: {exc}")
            self.var_weapon_hover_mode.set(WEAPON_HOVER_LABELS[self.config.effective_weapon_hover_mode])
            self._log(f"Đã trả kiểu rê về: {WEAPON_HOVER_LABELS[self.config.effective_weapon_hover_mode]}.")
        self._set_status("Gắn Rê ảo thất bại, giữ kiểu rê cũ.", "#b91c1c")
        self._restore_weapon_ui()
        messagebox.showerror("Rê ảo thất bại", error)

    def _test_click(self) -> None:
        if SCAN_ONLY_FORCED:
            self._log("Bản QUÉT THỬ: không bấm tẩy thử (chỉ đọc). Dùng 'Test đọc'/'Test rê ảo' để đọc bằng Frida.")
            return
        if self._running or self._weapon_testing:
            return
        if not self.config.click_point:
            messagebox.showwarning("Chưa chọn điểm", "Hãy bấm 'Chọn điểm' để chọn nút Tẩy Luyện trước.")
            return
        self._sync_ui_to_config(save=False)
        x, y = self.config.click_point
        try:
            hwnd, client = self._weapon_client(self.config.target_window_title)
            x, y = self._weapon_click_point(self.config, client, None)
        except ValueError as exc:
            messagebox.showwarning("Điểm bấm không hợp lệ", str(exc))
            return
        if self.config.click_mode == "background":
            message = weapon_background_click(hwnd, x, y)
            if not message:
                self._log("Test click ngầm thất bại.")
            else:
                self._log(f"[Test Click] {message}")
        else:
            mode = self.config.click_mode

            def test_foreground_click() -> None:
                if (not is_tngh_game_window(hwnd) or get_client_screen_rect(hwnd) != client
                        or not is_foreground_region_unobstructed(hwnd, (x, y, 1, 1))):
                    self._log("Hủy Test Click: nút Tẩy Luyện không còn hiển thị trong cửa sổ game xác minh.")
                    return
                click_at(x, y, mode=mode, hwnd=hwnd)

            self._log(f"Test click ({mode}) tại ({x}, {y}) sau 1 giây...")
            self.root.after(1000, test_foreground_click)

    def _test_ocr(self, *, foreground_hover=False, virtual_hover=False, pick_region=False) -> None:
        if self._running or self._weapon_testing:
            return
        label = "[Test đọc tiền cảnh]" if foreground_hover else "[Test rê ảo]" if virtual_hover \
            else "[Vẽ vùng OPT]" if pick_region else "[Test đọc]"
        watch = None
        target = None
        hidden_windows = []
        try:
            if not foreground_hover and not virtual_hover:
                self._offer_first_hover_mode()
            cfg = self._weapon_config_snapshot()
            # Kiểu rê đã lưu là Rê ảo thì 'Test đọc' cũng phải gắn hook như F9.
            use_hook = virtual_hover or (not foreground_hover and cfg.effective_weapon_hover_mode == "virtual")
            if foreground_hover:
                if self.bag_tab.is_running or self.tulinh_tab.is_running:
                    raise ValueError("Hãy dừng tab đang chạy trước khi thử rê ngầm ở tiền cảnh.")
                cfg = replace(cfg, weapon_capture_mode="wgc", weapon_hover_mode="background")
            elif use_hook:
                problem = frida_problem()
                if problem:
                    raise ValueError(problem)
                if self.bag_tab.is_running or self.tulinh_tab.is_running:
                    raise ValueError("Hãy dừng tab đang chạy trước khi thử rê ảo.")
                cfg = replace(cfg, weapon_hover_mode="virtual")
            hwnd = self._weapon_configured_hwnd(cfg)
            if foreground_hover:
                target = self._weapon_scan_target(cfg, hwnd)
                watch = ForegroundHoverWatch(hwnd, target[3], self._weapon_test_stop)
        except (OSError, ValueError) as exc:
            if foreground_hover:
                self._log(f"{label} Dừng trước khi gửi. {exc}")
                self._set_status(str(exc), "#b91c1c")
            else:
                if virtual_hover:
                    self._log(f"{label} Chưa chạy: {exc}")
                messagebox.showwarning("Chưa thể đọc", str(exc))
            return
        self._weapon_testing = True
        self._weapon_test_stop.clear()
        if foreground_hover:
            self.btn_test_foreground_ocr.state(["disabled"])
        if virtual_hover:
            self.btn_test_virtual_hover.state(["disabled"])
        self._weapon_reading = None
        warning = weapon_skill_rule_warning(cfg)
        if warning:
            self._log(f"{label} {warning}")
            self.lbl_weapon_skill_filter.configure(text=warning, foreground="#b45309")
        self._set_status("Đang chờ game để đọc thử...", "#0369a1")

        def finish(reading=None, error="", region=None, client=None) -> None:
            try:
                if watch is None:
                    self._restore_weapon_ui()
                else:
                    for window in reversed(hidden_windows):
                        if is_valid_window(window):
                            try:
                                set_window_visible_without_activation(window, True)
                            except win32gui.error as exc:
                                self._log(f"{label} Không khôi phục được cửa sổ HWND={window}: {exc}")
                    restored = watch.restore()
                    if restored:
                        self._log(f"{label} {restored}")
            finally:
                if foreground_hover:
                    self.btn_test_foreground_ocr.state(["!disabled"])
                if virtual_hover:
                    self.btn_test_virtual_hover.state(["!disabled"])
                self._weapon_testing = False
            if self._weapon_test_stop.is_set():
                if foreground_hover:
                    self._log(f"{label} {error or 'Đã dừng đọc thử.'}")
                self._set_status("Đã dừng đọc thử", "#b91c1c")
                return
            summary = "Chưa có kết quả đọc."
            if reading is not None:
                ev = self._evaluate_weapon(cfg, reading)
                self._update_weapon_preview(reading, ev)
                if warning:
                    self.lbl_weapon_skill_filter.configure(text=f"{ev.skill_summary}\n{warning}")
                error = ev.issue
                summary = ev.summary
                verdict = ("" if error else "DỰ KIẾN DỪNG (đạt) | " if getattr(ev, "is_match", False)
                           else "DỰ KIẾN tẩy tiếp (chưa đạt) | ")
                source = "Frida"
                skill = getattr(reading, "skill", None)
                parts = list(getattr(reading, "lines", None) or [])
                if skill is not None and hasattr(skill, "level"):
                    parts.append(f"{skill.sect} {skill.name} +{skill.level}")
                elapsed = getattr(reading, "elapsed", 0.0) or 0.0
                self._log(f"{label} [{source} {elapsed:.2f}s] {verdict}{error or ev.summary} | vùng {region}"
                          + (f" | {' ; '.join(map(str, parts))}" if parts else ""))
            else:
                self._log(f"{label if foreground_hover or virtual_hover else '[Lỗi đọc]'} {error}")
            self._set_status(error or summary, "#b91c1c" if error else "#15803d")
            if pick_region:
                if reading is not None:
                    self._open_region_picker(reading, client)
                else:
                    messagebox.showwarning("Chưa vẽ được vùng OPT", error)

        def done(*result) -> None:
            # Gỡ hook trước khi trả nút Test để lượt sau không bị lượt này gỡ nhầm.
            if use_hook:
                self._virtual_hover.detach("Xong Test rê ảo.")
            self.root.after(0, finish, *result)

        def worker() -> None:
            try:
                if use_hook and not self._attach_virtual_hover(hwnd, label):
                    done(None, "Gắn Rê ảo thất bại; không rê, không chụp.")
                    return
                stop = watch if watch is not None else self._weapon_test_stop
                if watch is not None:
                    if not watch.wait_until_ready():
                        done()
                        return
                    self.root.after(0, self._log, f"{label} Game HWND={hwnd} giữ tiền cảnh ổn định "
                                    f"0,25 giây (qua HWND=0: {watch.saw_null_foreground}).")
                scan_target = target or self._wait_for_weapon_game(cfg, hwnd, stop)
                if scan_target is None or (watch is not None and stop.is_set()):
                    done()
                    return
                with self._weapon_capture_session(cfg, scan_target) as wgc:
                    if foreground_hover and wgc is None:
                        raise ValueError("Test rê ngầm tiền cảnh cần Windows Graphics Capture (WGC).")
                    # Mọi nút thử đọc bằng Frida như lúc chạy thật.
                    reading = self._scan_weapon(cfg, scan_target, stop, wgc=wgc, **({"keep_scene": True} if pick_region else {}))
                    if reading is not None and not stop.is_set():
                        self._check_weapon_view(scan_target[0], scan_target[1], scan_target[2],
                                                require_foreground=wgc is None)
                        if wgc is not None:
                            wgc.verify()
                if watch is not None:
                    watch.check()
                done(reading, "", scan_target[2], scan_target[1])
            except Exception as exc:
                done(None, str(exc))

        if watch is None:
            self._start_weapon_worker(cfg, hwnd, self._weapon_test_stop, worker)
            return
        try:
            self._log(f"{label} Bắt đầu HWND={hwnd}, vùng quét={target[2]}, điểm rê={target[3]}, "
                      f"Admin={is_admin()}.")
            windows = tuple(
                win32gui.GetAncestor(top.winfo_id(), win32con.GA_ROOT)
                for top in (*self._weapon_previews, self.root)
                if top.state() in ("normal", "zoomed")
            )
            focus = watch.request(windows)
            for window in windows:
                set_window_visible_without_activation(window, False)
                hidden_windows.append(window)
            self._log(f"{label} {focus}")
            self._log(f"{label} Đã ẩn {len(hidden_windows)} cửa sổ của tool. Chờ tiền cảnh tối đa 2,5 giây.")
            threading.Thread(target=worker, daemon=True).start()
        except (OSError, RuntimeError, ValueError, tk.TclError, win32gui.error) as exc:
            finish(error=f"Dừng trước khi gửi. {exc}")

    @staticmethod
    def _evaluate_weapon(cfg: AppConfig, reading: WeaponReading) -> WeaponEvaluation:
        return evaluate_weapon_reading(cfg, reading)

    # ---------------- Auto Loop ----------------

    def _stop_other_tabs(self, except_tab: str) -> None:
        """Tự động dừng sạch các tab khác đang chạy trước khi bắt đầu tab mới (chống tranh chuột)."""
        if except_tab != "bag" and self.bag_tab.is_running:
            self.bag_tab.stop_auto("Tự dừng do chuyển sang chạy tab khác.", deiconify=False)
        if except_tab != "tulinh" and self.tulinh_tab.is_running:
            self.tulinh_tab.stop_auto("Tự dừng do chuyển sang chạy tab khác.", deiconify=False)
        if except_tab != "weapon" and self._running:
            self.stop_auto("Tự dừng do chuyển sang chạy tab khác.")

    def start_auto(self) -> None:
        if SCAN_ONLY_FORCED:
            self._log("Bản QUÉT THỬ: không chạy tẩy luyện (chỉ đọc). Bấm 'Test đọc' hoặc 'Test rê ảo' để đọc "
                      "vũ khí bằng Frida và xem kết luận dự kiến.")
            return
        if self._running or self._weapon_testing or (self._worker_thread and self._worker_thread.is_alive()):
            return
        if not self._may_start(self._log):
            return
        self._offer_first_hover_mode()
        try:
            cfg = self._weapon_config_snapshot()
        except (OSError, ValueError) as exc:
            messagebox.showwarning("Chưa thể đọc cấu hình Vũ Khí", str(exc))
            return

        error = skill_filter_error(cfg.weapon_skill_filter)
        if error:
            messagebox.showwarning("Bộ lọc kỹ năng", error)
            return
        active_rules = [r for r in cfg.rules if cfg.weapon_use_opts and r.enabled and r.name.strip()]
        if cfg.weapon_use_opts and not active_rules:
            messagebox.showwarning("Thiếu OPT", "Bật ít nhất một dòng OPT hoặc bỏ chọn Lọc OPT để chỉ lọc kỹ năng.")
            return
        if not cfg.weapon_use_opts and not cfg.weapon_skill_filter.enabled:
            messagebox.showwarning("Thiếu điều kiện", "Bật lọc kỹ năng hoặc lọc OPT trước khi chạy F9.")
            return
        required_count = sum(r.required for r in active_rules)
        if required_count > OPT_COUNT or min(cfg.min_matched_rules, len(active_rules)) > OPT_COUNT:
            reason = (f"Có {required_count} OPT bắt buộc, ngưỡng {cfg.min_matched_rules}, nhưng Vũ Khí chỉ chắc có "
                      f"{OPT_COUNT} OPT. Hãy chỉnh điều kiện trước khi chạy F9; vẫn có thể dùng Test đọc.")
            self._log(f"Không chạy Vũ Khí: {reason}")
            messagebox.showwarning("Điều kiện vượt số OPT", reason)
            return
        warning = weapon_skill_rule_warning(cfg)
        if warning:
            self._log(f"[F9] {warning}")
            self.lbl_weapon_skill_filter.configure(text=warning, foreground="#b45309")
        try:
            hwnd = self._weapon_configured_hwnd(cfg)
        except ValueError as exc:
            messagebox.showwarning("Chưa thể chạy Vũ Khí", str(exc))
            return

        self._stop_other_tabs("weapon")

        self._running = True
        self._stop_event = threading.Event()
        self._click_count = 0
        self._weapon_reading = None
        self.btn_start.configure(state=tk.DISABLED)
        self.btn_stop.configure(state=tk.NORMAL, bg="#c62f37")
        self._set_status("Đang chờ game để quét Vũ Khí… (F10 hoặc ESC để dừng)", "#15803d")
        self._log("=== BẮT ĐẦU AUTO TẨY LUYỆN ===")
        stop = self._stop_event

        def worker() -> None:
            virtual = cfg.effective_weapon_hover_mode == "virtual"
            try:
                if virtual and not self._attach_virtual_hover(hwnd, "[F9]"):
                    self._post_weapon_run(stop, self.stop_auto, "Gắn Rê ảo thất bại, đã trả về kiểu rê cũ.")
                    return
                moves = 0
                target = self._wait_for_weapon_game(cfg, hwnd, stop)
                while target is not None:
                    try:
                        with self._weapon_capture_session(cfg, target) as wgc:
                            self._auto_loop(cfg, target, stop, wgc=wgc)
                        break
                    except WindowGeometryChanged as exc:
                        # Chưa bấm gì với tọa độ cũ: đo lại khung game (kể cả khi sang màn hình khác DPI) rồi đọc lại.
                        moves += 1
                        if moves > WEAPON_MAX_RETARGETS:
                            raise ValueError(f"{exc} Game đổi vị trí quá {WEAPON_MAX_RETARGETS} lần trong một lượt chạy.") from exc
                        self._post_weapon_run(stop, self._log, f"Cửa sổ game đã đổi vị trí/màn hình ({exc}). "
                                              "Chờ game đứng yên rồi đo lại vùng quét, điểm rê, điểm bấm.")
                        if not self._wait_weapon_window_settled(hwnd, stop):
                            return
                        target = self._wait_for_weapon_game(cfg, hwnd, stop)
            except Exception as exc:
                self._post_weapon_run(stop, self.stop_auto, f"Lỗi: {exc}")
            finally:
                if virtual:
                    self._virtual_hover.detach("Kết thúc lượt chạy F9.")

        self._worker_thread = self._start_weapon_worker(cfg, hwnd, stop, worker)

    def stop_auto(self, reason: str = "Đã dừng bởi người dùng.") -> None:
        if not self._running:
            return
        self._stop_event.set()
        self._running = False
        self.btn_start.configure(state=tk.NORMAL)
        self.btn_stop.configure(state=tk.DISABLED, bg="#eee8e9")
        self._set_status(f"Đã dừng: {reason}", "#b91c1c")
        self._log(f"=== DỪNG: {reason} ===")
        self._virtual_hover.detach("Dừng tool.")
        self._restore_weapon_ui()

    def _post_weapon_run(self, stop: threading.Event, callback, *args) -> None:
        def update() -> None:
            if self._stop_event is stop and self._running and not stop.is_set():
                callback(*args)
        self.root.after(0, update)

    def _confirm_weapon_wgc(self, cfg, target, reading, wgc, stop) -> None:
        hwnd, client, region, hover = target
        bounds = region
        if reading.detected is not None:
            # Chụp lại cả vùng quanh rồi cắt trên ảnh đã chuẩn hóa, đúng như lúc đọc, để không lệch pixel khi đổi DPI.
            bounds = reading.search or weapon_search_region(region, client)

        # Quick restore may dismiss the tooltip as soon as the read releases the cursor.
        if cfg.effective_weapon_hover_mode == "quick_restore":
            wgc.verify()
            self._check_weapon_view(hwnd, client, (*hover, 1, 1))
            with temporary_cursor_position() as (set_position, verify_position):
                set_position(*hover)
                if stop.wait(0.45):
                    return
                verify_position()
                raw = wgc.grab(bounds, stop)
                verify_position()
        else:
            raw = wgc.grab(bounds, stop)

        raw = scale_image(raw, reading.scale)
        if reading.detected is not None:
            raw = crop_rect(raw, reading.detected)
        ink, bands, clipped = filter_green_text(raw)
        accepted_ink, accepted_bands, _ = filter_green_text(reading.raw)
        # Khối tự tìm chỉ gồm các dòng OPT liền nhau: phải còn y nguyên như lúc đọc.
        complete = bands == accepted_bands if reading.search else (
            bands == max(OPT_COUNT, len(reading.lines)) + 1 and not clipped)
        if not complete or not same_green_ink(accepted_ink, ink, tolerance=0.01):
            raise ValueError("WGC: tooltip đã mất hoặc thay đổi trước khi bấm tẩy. Hãy chạy lại Test đọc.")
        wgc.verify()

    def _auto_loop(self, cfg: AppConfig, target, stop: threading.Event, *, wgc=None) -> None:
        try:
            hwnd, client, region, hover = target
            game_click = getattr(self, "_weapon_game_click", None)
            point = game_click or self._weapon_click_point(cfg, client, hover)
            if game_click:
                self._post_weapon_run(stop, self._log, f"Nút tẩy theo game: {point} px, ô vũ khí {hover} px.")
            previous = None
            while not stop.is_set():
                reading = self._scan_weapon(cfg, target, stop, previous, wgc=wgc)
                if reading is None or stop.is_set():
                    return
                self._check_weapon_view(hwnd, client, region, require_foreground=wgc is None)
                if wgc is not None:
                    wgc.verify()
                # Frida: kết quả cũ/thiếu/không chắc đều thành issue → dừng, không bao giờ bấm lại khi chưa đổi.
                ev = self._evaluate_weapon(cfg, reading)
                self._post_weapon_run(stop, self._on_iteration_ui, reading, ev, self._click_count)
                if ev.issue:
                    reason = ev.issue
                    if previous is not None and reading.issue:
                        reason = (f"{ev.issue} Dừng vì chưa đọc chắc thuộc tính sau khi chờ. "
                                  "Có thể hết nguyên liệu, có hộp thoại che hoặc game lag nặng.")
                    self._post_weapon_run(stop, self.stop_auto, reason)
                    return
                if ev.is_match:
                    self._on_match_found(reading.raw, ev, cfg, stop)
                    return
                if cfg.max_clicks > 0 and self._click_count >= cfg.max_clicks:
                    self._post_weapon_run(stop, self.stop_auto, f"Đã đạt giới hạn {cfg.max_clicks} lần bấm.")
                    return
                if previous is not None and stop.wait(cfg.delay_between_loops):
                    return
                if wgc is None:
                    self._check_weapon_view(hwnd, client, region)
                else:
                    # The read and the loop delay may outlast the tooltip. Compare a fresh
                    # frame at the exact location that was accepted by the read.
                    self._confirm_weapon_wgc(cfg, target, reading, wgc, stop)
                if stop.is_set():
                    return
                self._check_weapon_view(hwnd, client, (*point, 1, 1),
                                        require_foreground=wgc is None or cfg.click_mode != "background")
                # Hỏi lại game ngay trước khi bấm: bảng đóng, nút dời hoặc bị che thì không bấm.
                if game_click and self._weapon_game_points(cfg, hwnd, client) != (point, hover):
                    raise ValueError("Bảng Đúc lại Thần Khí (hoặc bảng đã đo) đã đóng hoặc đổi chỗ. Không bấm.")
                if stop.is_set():
                    return
                if cfg.effective_weapon_hover_mode == "virtual":
                    # Chuột thật ở nút Tẩy Luyện khi bấm: game thấy chuột giả ở đó, hoặc chuột thật nếu click thật.
                    if cfg.click_mode == "background":
                        _client, fake = self._virtual_hover.point(hwnd, point)
                        self._post_weapon_run(stop, self._log, f"Rê ảo: chuyển chuột giả sang nút Tẩy Luyện, "
                                              f"GetCursorPos trả={fake}.")
                    else:
                        self._virtual_hover.release()
                reader = getattr(self, "_frida_weapon", None)
                if reader is not None:
                    reader.mark(cursor_state(hwnd))  # Từ đây mọi chuỗi ghi được đều có sau lần bấm này.
                if cfg.click_mode == "background":
                    message = weapon_background_click(hwnd, *point)
                    if not message:
                        raise ValueError("Không gửi được thao tác tẩy luyện vào game.")
                    self._post_weapon_run(stop, self._log, f"Lần #{self._click_count + 1}: {message}")
                else:
                    click_at(*point, mode=cfg.click_mode, hwnd=hwnd)
                self._click_count += 1
                previous = reading
                if stop.wait(cfg.delay_after_click):
                    return
        except WindowGeometryChanged:
            if stop.is_set():
                return
            raise
        except Exception as exc:
            self._post_weapon_run(stop, self.stop_auto, f"Lỗi: {exc}")

    @staticmethod
    def _wait_weapon_window_settled(hwnd: int, stop: threading.Event) -> bool:
        """Chờ khung client đứng yên 0,6 giây (người dùng thả chuột sau khi kéo cửa sổ)."""
        deadline = time.monotonic() + 20.0
        last, since = None, time.monotonic()
        while not stop.is_set():
            if not is_tngh_game_window(hwnd):
                raise ValueError(f"Mất cửa sổ game HWND={hwnd} sau khi đổi vị trí.")
            live = get_client_screen_rect(hwnd)
            now = time.monotonic()
            if live != last:
                last, since = live, now
            elif live is not None and now - since >= 0.6:
                return True
            if now >= deadline:
                raise ValueError("Cửa sổ game chưa đứng yên sau 20 giây. Đã dừng.")
            stop.wait(0.1)
        return False

    def _on_iteration_ui(self, reading: WeaponReading, ev: WeaponEvaluation, count: int) -> None:
        if not self._running or self._stop_event.is_set():
            return
        self._update_weapon_preview(reading, ev)
        warning = weapon_skill_rule_warning(self.config)
        if warning:
            self.lbl_weapon_skill_filter.configure(text=f"{ev.skill_summary}\n{warning}")
        self.lbl_stats.configure(text=f"Số lần tẩy luyện: {count}  |  Thời gian đọc (Frida): {reading.elapsed:.2f}s")
        self._log(f"Lần #{count}: {ev.issue or ev.summary}")

    def _on_match_found(self, raw_img: Image.Image, ev: WeaponEvaluation, cfg: AppConfig,
                        stop: threading.Event) -> None:
        saved_msg = ""
        if cfg.save_match_screenshot:
            try:
                MATCHES_DIR.mkdir(parents=True, exist_ok=True)
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                out_path = MATCHES_DIR / f"match_{ts}_lan{self._click_count}.png"
                raw_img.save(out_path)
                saved_msg = f" (Đã lưu ảnh: {out_path.name})"
            except Exception:
                pass

        if cfg.beep_on_match:
            try:
                for freq in (880, 1175, 1568):
                    winsound.Beep(freq, 150)
            except Exception:
                pass

        def finish_ui() -> None:
            if self._stop_event.is_set():
                return
            self._stop_event.set()
            self._running = False
            self.btn_start.configure(state=tk.NORMAL)
            self.btn_stop.configure(state=tk.DISABLED, bg="#eee8e9")
            self._set_status(f"🎉 ĐÃ RA DÒNG NHƯ YÊU CẦU! ({ev.summary})", "#15803d")
            self._log(f"🎉 TRÚNG Ở LẦN #{self._click_count}: {ev.summary}{saved_msg}")
            self._restore_weapon_ui()

        self._post_weapon_run(stop, finish_ui)

    # ---------------- UI Helpers ----------------

    def _update_weapon_preview(self, reading: WeaponReading, ev: WeaponEvaluation) -> None:
        self._weapon_reading = reading
        self._update_scan_display(reading.processed, ev.opts, reading.elapsed)
        skill = reading.skill
        text = f"Kỹ năng: {skill.sect} · {skill.name} +{skill.level}" if skill else "Kỹ năng: chưa đọc chắc"
        self.lbl_weapon_skill.configure(text=text)
        self.lbl_weapon_skill_filter.configure(text=ev.skill_summary, foreground="#b91c1c" if ev.issue else "#334155")

    def _show_weapon_preview(self, *, original: bool = False) -> None:
        if self._weapon_reading is None or self._running or self._weapon_testing:
            return
        reading = self._weapon_reading
        top = tk.Toplevel(self.root)
        self._weapon_previews.add(top)
        top.bind("<Destroy>", lambda event: self._weapon_previews.discard(top) if event.widget is top else None)
        top.title("Ảnh gốc vùng quét" if original else "Ảnh tooltip ở kích thước thật")
        img = (reading.scene or reading.raw) if original else reading.processed
        canvas = tk.Canvas(top, width=min(img.width, 900), height=min(img.height, 650),
                           scrollregion=(0, 0, img.width, img.height), highlightthickness=0)
        canvas.photo = ImageTk.PhotoImage(img, master=top)
        canvas.create_image(0, 0, anchor="nw", image=canvas.photo)
        if original:
            selection = reading.selection or (0, 0, img.width, img.height)
            x, y, w, h = selection
            canvas.create_rectangle(x, y, x + w - 1, y + h - 1, outline="#facc15", width=2)
            if reading.detected is not None:
                x, y, w, h = reading.detected
                canvas.create_rectangle(x, y, x + w - 1, y + h - 1, outline="#22c55e", width=2)
            legend = "Vàng: vùng đã chọn" + ("  ·  Xanh: vùng ứng viên" if reading.detected is not None else "")
            ttk.Label(top, text=legend).grid(row=2, column=0, sticky="w", padx=6, pady=3)
        xbar = ttk.Scrollbar(top, orient=tk.HORIZONTAL, command=canvas.xview)
        ybar = ttk.Scrollbar(top, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(xscrollcommand=xbar.set, yscrollcommand=ybar.set)
        top.rowconfigure(0, weight=1)
        top.columnconfigure(0, weight=1)
        canvas.grid(row=0, column=0, sticky="nsew")
        xbar.grid(row=1, column=0, sticky="ew")
        ybar.grid(row=0, column=1, sticky="ns")

    def _update_scan_display(self, raw_img: Image.Image, ev: EvaluationResult, elapsed: float) -> None:
        # Resize preview giữ tỉ lệ vừa khung
        max_w, max_h = 410, 140
        scale = min(max_w / max(1, raw_img.width), max_h / max(1, raw_img.height), 2.0)
        disp = raw_img.resize(
            (max(1, int(raw_img.width * scale)), max(1, int(raw_img.height * scale))),
            Image.Resampling.LANCZOS,
        )
        self._preview_photo = ImageTk.PhotoImage(disp)
        self.lbl_preview.configure(image=self._preview_photo, text="", height=0)

        self.txt_ocr.configure(state=tk.NORMAL)
        self.txt_ocr.delete("1.0", tk.END)
        if not ev.line_details:
            self.txt_ocr.insert(tk.END, "(Không đọc được dòng chữ nào trong vùng chọn)\n", "normal")
        else:
            for d in ev.line_details:
                if d.matched_rule is not None:
                    val_info = f" [giá trị={d.detected_value:g}]" if d.detected_value is not None else ""
                    self.txt_ocr.insert(
                        tk.END,
                        f"✔ {d.raw_line}  --> Khớp '{d.matched_rule.name}'{val_info}\n",
                        "match",
                    )
                else:
                    self.txt_ocr.insert(tk.END, f"• {d.raw_line}\n", "normal")
        self.txt_ocr.configure(state=tk.DISABLED)
        self.lbl_stats.configure(text=f"Số lần tẩy luyện: {self._click_count}  |  Thời gian đọc: {elapsed:.2f}s")

    def _set_status(self, text: str, color: str = "#0f172a") -> None:
        self.lbl_status.configure(text=text, foreground=color)

    def _log(self, msg: str) -> None:
        write_log("tay-vu-khi", msg)
        now = datetime.datetime.now().strftime("%H:%M:%S")
        self.txt_log.configure(state=tk.NORMAL)
        self.txt_log.insert(tk.END, f"[{now}] {msg}\n")
        self.txt_log.see(tk.END)
        self.txt_log.configure(state=tk.DISABLED)

    def _warmup_ocr_async(self) -> None:
        def load() -> None:
            try:
                self.ocr.ensure_loaded()
                self.root.after(0, lambda: self._log("Đã tải bộ đọc chữ cho Túi B (dòng 'Dùng' và ô số lượng khi mua). "
                                                     "Vũ Khí và Tứ Linh đọc bằng Frida."))
            except Exception as exc:
                self.root.after(0, lambda err=str(exc): self._log(f"Lỗi tải bộ đọc chữ của Túi B: {err}"))

        threading.Thread(target=load, daemon=True).start()

    def _start_hotkey_listener(self) -> None:
        def on_press(key: keyboard.Key | keyboard.KeyCode | None) -> None:
            if SCAN_ONLY_FORCED and key in (keyboard.Key.f5, keyboard.Key.f9):
                # Bản quét thử: chỉ Túi B (F7, luôn chỉ quét); Tứ Linh và tẩy luyện bị tắt để không thao tác đồ.
                self.root.after(0, self._log, "Bản QUÉT THỬ: F5/F9 không chạy tẩy/rèn. Túi B: F7 quét thử; Vũ Khí và "
                                              "Tứ Linh: bấm 'Test đọc' (đọc bằng Frida, không bấm gì).")
            elif key == keyboard.Key.f5:
                self.root.after(0, self.tulinh_tab.start_auto)
            elif key == keyboard.Key.f6:
                if self.tulinh_tab.is_running:
                    self.root.after(0, lambda: self.tulinh_tab.stop_auto("Đã dừng bằng phím tắt (F6)."))
            elif key == keyboard.Key.f7:
                self.root.after(0, self.bag_tab.start_auto)
            elif key == keyboard.Key.f8:
                if self.bag_tab.is_running:
                    self.root.after(0, lambda: self.bag_tab.stop_auto("Đã dừng bằng phím tắt (F8)."))
            elif key == keyboard.Key.f9:
                self.root.after(0, self.start_auto)
            elif key == keyboard.Key.f10:
                if self._weapon_testing:
                    self._weapon_test_stop.set()
                if self._running:
                    self._stop_event.set()
                    self.root.after(0, lambda: self.stop_auto("Đã dừng bằng phím tắt (F10)."))
            elif key == keyboard.Key.esc:
                if self._measuring:
                    self._measure.stop.set()
                if self._weapon_testing:
                    self._weapon_test_stop.set()
                if self._running:
                    self._stop_event.set()
                    self.root.after(0, lambda: self.stop_auto("Đã dừng bằng phím tắt (ESC)."))
                if self.bag_tab.is_running:
                    self.root.after(0, lambda: self.bag_tab.stop_auto("Đã dừng bằng phím tắt (ESC)."))
                if self.tulinh_tab.is_running:
                    self.root.after(0, lambda: self.tulinh_tab.stop_auto("Đã dừng bằng phím tắt (ESC)."))

        self._hotkey_listener = keyboard.Listener(on_press=on_press)
        self._hotkey_listener.daemon = True
        self._hotkey_listener.start()

    # ---------------- Chọn game (PID) khi mở nhiều cửa sổ xajh.exe ----------------

    def _any_tab_busy(self) -> bool:
        return bool(self._running or self._weapon_testing or self.bag_tab.is_running or self.tulinh_tab.is_running
                    or self._measuring)

    # ---------------- Đo máy này ----------------

    @property
    def _measuring(self) -> bool:
        window = getattr(self, "_measure", None)
        return window is not None and window.running

    def _open_measure(self) -> None:
        """Đo thông số riêng của máy (do_may.py): chỉ đọc và rê ảo, không click, không gõ phím."""
        if self._any_tab_busy():
            messagebox.showwarning("Đang chạy", "Hãy dừng mọi tab đang chạy hoặc thử trước khi đo máy.")
            return
        if self._measure is not None and self._measure.win.winfo_exists():
            self._measure.win.lift()
        else:
            self._measure = MeasureWindow(self.root, self._measure_target, self._manual_points, self._log,
                                          lambda: self.btn_measure.configure(text="Đo máy này", bg="#0f766e"))
        self._measure.start()

    def _measure_target(self) -> tuple[int, int]:
        hwnd = self.game_target.resolve_hwnd()
        if not is_tngh_game_window(hwnd):
            raise ValueError(f"Không thấy cửa sổ game ({self.game_target.describe()}). Hãy mở game rồi bấm Đo lại.")
        return hwnd, window_pid(hwnd)

    def _manual_points(self, hwnd: int) -> dict:
        """Điểm chọn tay còn dùng được ở cỡ cửa sổ này, theo px client, để lần đo hỏi game xem trúng nút nào."""
        client, c, out = get_client_screen_rect(hwnd), self.config, {"loi": self.bag_tab.manual_problems()}
        if client is None:
            return out
        reference = c.click_reference_client
        if c.click_point and reference is not None and tuple(reference[2:]) == tuple(client[2:]):
            out["nut"] = c.click_point[0] - reference[0], c.click_point[1] - reference[1]
        if c.weapon_hover_point and tuple(c.weapon_hover_client_size or ()) == tuple(client[2:]):
            out["o"] = tuple(c.weapon_hover_point)
        return out

    def _may_start(self, log, *, remind: bool = True) -> bool:
        """Đang đo máy thì không cho chạy. Ngoài ra luôn cho chạy; chưa đo hoặc cấu hình đã đổi thì chỉ nhắc."""
        if self._measuring:
            log("Đang đo máy: chờ xong hoặc bấm ESC để dừng đo rồi mới chạy.")
            return False
        if remind:
            threading.Thread(target=self._remind_measure, args=(log,), daemon=True).start()
        return True

    def _remind_measure(self, log) -> None:
        try:
            enable_thread_dpi_awareness()
            hwnd = self.game_target.resolve_hwnd()
            if hwnd and (text := do_may.reminder(hwnd)):
                self.root.after(0, self._show_reminder, log, text)
        except Exception:
            pass  # Chỉ là lời nhắc: không được ảnh hưởng lượt chạy.

    def _show_reminder(self, log, text: str) -> None:
        log(f"[Đo máy] {text}")
        self.btn_measure.configure(text="⚠ Đo máy này", bg="#b45309")
        self._fit_banner()

    def _refresh_game_target_button(self) -> None:
        target = self.game_target
        if not target.selected:
            text = "PID • Tự dò"
        else:
            game = target.find()
            text = f"PID {game.pid}" if game else f"Không thấy PID {target.pid or '?'}"
        self.btn_game_target.configure(text=text, bg="#1262ad" if text != "PID • Tự dò" else "#475569")
        self._fit_banner()

    def _apply_game_target(self, game) -> None:
        """Chọn game cho cả 3 tab (None = tự dò như cũ)."""
        if self._any_tab_busy():
            messagebox.showwarning("Đang chạy", "Hãy dừng mọi tab đang chạy/thử trước khi đổi game.")
            return
        self.game_target.select(game)
        self._refresh_game_target_button()
        if game is None:
            msg = "Đã bỏ chọn game: các tab tự dò cửa sổ xajh.exe đầu tiên như trước."
        else:
            msg = (f"Đã chọn game PID {game.pid} (HWND {game.hwnd}, '{game.title}', {game.exe}) cho cả 3 tab: "
                   "hook, cửa sổ, chụp WGC và click ngầm đều dùng đúng game này.")
            # Tab Vũ Khí cũng trỏ đúng cửa sổ của game vừa chọn.
            self._refresh_windows()
            label = f"{game.title}  [ID:{game.hwnd}]"
            self._window_map[label] = game.hwnd
            self.var_window_title.set(label)
            self._target_hwnd = game.hwnd
            self._sync_ui_to_config()
        for log in (self._log, self.bag_tab._log, self.tulinh_tab._log):
            log(msg)

    def _open_game_chooser(self) -> None:
        win = tk.Toplevel(self.root)
        win.title("Chọn game (PID xajh.exe)")
        win.transient(self.root)
        win.geometry("860x440")
        win.minsize(650, 350)
        tk.Label(win, wraplength=615, justify="left", text=f"Đang dùng: {self.game_target.describe()}", anchor="w",
                 font=("Segoe UI", 9, "bold")).pack(fill=tk.X, padx=8, pady=(8, 2))
        tree = ttk.Treeview(win, columns=("pid", "title", "size", "exe"), show="headings", height=7)
        for col, text, width in (("pid", "PID", 70), ("title", "Tiêu đề cửa sổ", 260), ("size", "Khung", 90),
                                 ("exe", "Đường dẫn", 420)):
            tree.heading(col, text=text)
            tree.column(col, width=width, anchor="w")
        tree.pack(fill=tk.BOTH, expand=True, padx=8, pady=4)
        games: dict[str, object] = {}

        def refresh() -> None:
            tree.delete(*tree.get_children())
            games.clear()
            for game in list_game_processes():
                iid = str(game.pid)
                games[iid] = game
                tree.insert("", tk.END, iid=iid, values=(game.pid, game.title, f"{game.size[0]}×{game.size[1]}", game.exe))
                if game.pid == self.game_target.pid:
                    tree.selection_set(iid)
            if not games:
                tree.insert("", tk.END, values=("", "Không thấy game xajh.exe nào đang mở", "", ""))

        def use_selected() -> None:
            sel = [iid for iid in tree.selection() if iid in games]
            if not sel:
                messagebox.showwarning("Chưa chọn", "Hãy chọn một dòng game trong danh sách.", parent=win)
                return
            self._apply_game_target(games[sel[0]])
            win.destroy()

        def use_typed_pid() -> None:
            raw = var_pid.get().strip()
            game = next((g for g in list_game_processes() if str(g.pid) == raw), None)
            if game is None:
                messagebox.showwarning("Không thấy PID", f"Không có game xajh.exe nào đang mở với PID '{raw}'.", parent=win)
                return
            self._apply_game_target(game)
            win.destroy()

        def pick_under_mouse() -> None:
            lbl_hint.configure(text="Trong 3 giây, đưa chuột thật lên cửa sổ game muốn chọn...")

            def grab() -> None:
                hwnd, _title = get_window_at_point(*win32api.GetCursorPos())
                pid = window_pid(hwnd) if hwnd else 0
                game = next((g for g in list_game_processes() if g.pid == pid), None)
                if game is None:
                    lbl_hint.configure(text=f"Cửa sổ dưới chuột (HWND {hwnd}, PID {pid}) không phải game xajh.exe.")
                    return
                var_pid.set(str(game.pid))
                refresh()
                tree.selection_set(str(game.pid))
                lbl_hint.configure(text=f"Đã lấy PID {game.pid} từ cửa sổ dưới chuột. Bấm 'Dùng game đã chọn'.")

            win.after(3000, grab)

        row = tk.Frame(win)
        row.pack(fill=tk.X, padx=8, pady=4)
        ttk.Button(row, text="Làm mới", command=refresh).pack(side=tk.LEFT)
        ttk.Button(row, text="Lấy dưới chuột (3 giây)", command=pick_under_mouse).pack(side=tk.LEFT, padx=4)
        tk.Label(row, text="PID:").pack(side=tk.LEFT, padx=(12, 2))
        var_pid = tk.StringVar(value=str(self.game_target.pid or ""))
        ttk.Entry(row, textvariable=var_pid, width=8).pack(side=tk.LEFT)
        ttk.Button(row, text="Dùng PID này", command=use_typed_pid).pack(side=tk.LEFT, padx=4)
        row = ttk.Frame(win)
        row.pack(fill=tk.X, padx=8, pady=4)
        ttk.Button(row, text="Tự dò (bỏ chọn)", command=lambda: (self._apply_game_target(None), win.destroy())).pack(side=tk.RIGHT)
        ttk.Button(row, text="Dùng game đã chọn", command=use_selected).pack(side=tk.RIGHT, padx=4)
        lbl_hint = tk.Label(win, wraplength=615, justify="left", text="Chọn game rồi bấm 'Dùng game đã chọn'. Game mở lại (PID mới) cùng đường dẫn exe "
                                      "sẽ được nhận lại nếu chỉ có một game như vậy.", anchor="w", fg="#475569")
        lbl_hint.pack(fill=tk.X, padx=8, pady=(0, 8))
        refresh()

    def _on_save_game_window(self) -> None:
        hwnd = find_tngh_game_hwnd()
        if not hwnd:
            messagebox.showwarning("Chưa mở game", "Không tìm thấy cửa sổ game TNGH (LouLx Game) đang chạy.")
            return
        rect = get_window_rect(hwnd)
        if not rect:
            messagebox.showwarning("Không đọc được vị trí", "Hãy đảm bảo cửa sổ game không đang bị thu nhỏ xuống thanh Taskbar.")
            return
        save_game_window_rect(rect)
        x, y, w, h = rect
        self.btn_save_game_pos.configure(text=f"✔ Đã lưu ({x},{y})", bg="#15803d")
        self._fit_banner()
        msg = f"Đã lưu vị trí chuẩn cửa sổ game: X={x}, Y={y}, {w}×{h} (dùng chung cho cả Mua Shop & Tẩy Tứ Linh)."
        self._log(msg)
        self.bag_tab._log(msg)
        self.tulinh_tab._log(msg)
        messagebox.showinfo("Đã lưu vị trí cửa sổ game", msg)

    def _on_snap_game_window(self) -> None:
        ok, msg = center_game_on_current_monitor()
        if ok:
            bring_window_to_front(find_tngh_game_hwnd())
            self._log(msg)
            self.bag_tab._log(msg)
            self.tulinh_tab._log(msg)
        else:
            messagebox.showwarning("Căn giữa cửa sổ game", msg)

    def _on_relaunch_admin(self) -> None:
        self._sync_ui_to_config()
        for tab in (self.bag_tab, self.tulinh_tab):
            try:
                tab.sync_ui_to_config()
            except Exception:
                pass
        if relaunch_as_admin():
            self._on_close()
        else:
            messagebox.showerror("Không thể nâng quyền", "Bạn đã hủy hoặc hệ thống từ chối cấp quyền Admin.")

    def _on_close(self) -> None:
        self._stop_event.set()
        self._weapon_test_stop.set()
        if self._measuring:
            self._measure.stop.set()
            self._measure.thread.join(3)  # Cho luồng đo gỡ hook khỏi game.
        self._running = False
        for tab in (self.bag_tab, self.tulinh_tab):
            try:
                tab.stop_auto("Đóng ứng dụng.")
                tab.sync_ui_to_config()
            except Exception:
                pass
        try:
            self._sync_ui_to_config()
        except Exception:
            pass
        if self._hotkey_listener is not None:
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
        try:
            self._virtual_hover.detach("Đóng tool.")
        except Exception:
            pass
        self.root.destroy()


def _setup_crash_logging() -> None:
    """Ghi toàn bộ lỗi (kể cả lỗi native DLL/ONNX) ra file crash.log để dễ bắt bệnh trên mọi máy."""
    log_path = APP_DIR / "crash.log"
    try:
        fh = open(log_path, "a", encoding="utf-8")
        fh.write(f"\n=== START {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        fh.flush()
        faulthandler.enable(file=fh, all_threads=True)
    except Exception:
        fh = None

    def _log_exc(prefix: str, exc_type, exc_value, exc_tb) -> None:
        txt = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {prefix}\n{txt}\n")
        except Exception:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = lambda t, v, tb: _log_exc("UNHANDLED EXCEPTION:", t, v, tb)
    threading.excepthook = lambda args: _log_exc(
        f"THREAD EXCEPTION ({args.thread.name if args.thread else 'unknown'}):",
        args.exc_type,
        args.exc_value,
        args.exc_traceback,
    )


def main() -> None:
    _setup_crash_logging()
    enable_dpi_awareness()
    root = tk.Tk()
    AutoTayLuyenApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
