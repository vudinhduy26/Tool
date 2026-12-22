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
import ui_layout as ui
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
    APP_DIR, CURSORLESS_HOVER_MODES, DEFAULT_WEAPON_CHANGE_RETRIES, DEFAULT_WEAPON_CHANGE_TIMEOUT, MATCHES_DIR,
    WEAPON_CHANGE_POLL_INTERVAL, AppConfig, StatRule, TNGH_STAT_PRESETS, WeaponSkillFilter,
    default_hoa_son_rules, weapon_change_retries, weapon_change_timeout,
)
from matcher import EvaluationResult
from ocr_engine import VietnameseOCREngine
from screen_selector import ScreenOverlaySelector
from tu_linh_tab import TuLinhTab
from virtual_hover import VirtualHoverError, VirtualHoverHook, frida_problem
from frida_tooltip import FridaTabReader, describe_read, parse_latest
from weapon_scan import (
    OPT_COUNT, WeaponEvaluation, WeaponFrameUnavailable, WeaponReading, contains_region, crop_rect,
    evaluate_weapon_reading, filter_green_text, inspect_weapon_hover_frames, nearby_tooltip_candidates,
    parse_weapon_skill, read_weapon_tooltip, recognize_weapon_sect, resolve_weapon_region, same_green_ink,
    skill_filter_error, weapon_search_region, weapon_skill_rule_warning,
)
from weapon_skill_catalog import weapon_skill_catalog
from game_target import GameTarget, list_game_processes, window_pid
from dpi_scale import describe_game_dpi, describe_tooltip_image, scale_image, scale_rect, tooltip_scale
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
LABEL_TO_WEAPON_HOVER = {label: mode for mode, label in WEAPON_HOVER_LABELS.items()}
WEAPON_CAPTURE_LABELS = {"screen": "Màn hình (tiền cảnh)", "wgc": "Windows Graphics Capture (HWND)"}
LABEL_TO_WEAPON_CAPTURE = {label: mode for mode, label in WEAPON_CAPTURE_LABELS.items()}
WEAPON_MAX_RETARGETS = 10


class AutoTayLuyenApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Auto Tẩy Luyện Vũ Khí - TNGH" + (SCAN_ONLY_TITLE if SCAN_ONLY_FORCED else ""))
        width = min(1180, self.root.winfo_screenwidth() - 48)
        height = min(740, self.root.winfo_screenheight() - 100)
        self.root.geometry(f"{width}x{height}")
        self.root.minsize(560, 520)

        self.config = AppConfig.load()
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
        self._virtual_hover = VirtualHoverHook(self._log_from_thread)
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

        items = (self.btn_game_target, self.btn_save_game_pos, self.btn_snap_game, admin)
        top.columnconfigure(0, weight=1)

        def fit_banner(event=None):
            available = top.winfo_width() - 28
            needed = sum(item.winfo_reqwidth() + 8 for item in items)
            if available >= needed + brand.winfo_reqwidth():
                brand.grid(row=0, column=0, sticky="w")
            else:
                brand.grid_remove()
            columns = 4 if needed <= available else 2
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

        main = ttk.Frame(notebook, padding=8)
        notebook.add(main, text="Vũ Khí")
        notebook.select(0)

        workspace = ui.Workspace(main)
        left, right = workspace.main, workspace.monitor

        # === LEFT 1: Tọa độ & Vùng quét ===
        pos_frame = ui.fold(workspace.tools, 0, "Cửa sổ, tọa độ và thử OCR")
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

        ttk.Label(pos_frame, text="Vùng dòng thuộc tính:").grid(row=2, column=0, sticky="w", pady=3)
        self.lbl_scan_reg = ttk.Label(pos_frame, text="Chưa chọn", foreground="#b91c1c", font=("Consolas", 10, "bold"))
        self.lbl_scan_reg.grid(row=2, column=1, sticky="w", padx=6)
        ttk.Button(pos_frame, text="Chọn vùng", command=self._pick_scan_region).grid(row=2, column=2, padx=3)
        ttk.Button(pos_frame, text="Test OCR", command=self._test_ocr).grid(row=2, column=3, padx=3)
        ttk.Label(pos_frame, text="Biểu tượng vũ khí:").grid(row=3, column=0, sticky="w", pady=3)
        self.lbl_hover_pt = ttk.Label(pos_frame, text="Chưa chọn")
        self.lbl_hover_pt.grid(row=3, column=1, sticky="w", padx=6)
        ttk.Button(pos_frame, text="Chọn điểm rê", command=self._pick_weapon_hover).grid(row=3, column=2, columnspan=2)
        self.btn_test_foreground_ocr = ttk.Button(pos_frame, text="Test OCR rê ngầm (tiền cảnh)",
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

        # === LEFT 3: Cài đặt tốc độ & OCR ===
        cfg_frame = ui.fold(workspace.tools, 2, "Nâng cao • Tốc độ, chuột và OCR")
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
        ttk.Label(row_change, text="Chờ thuộc tính đổi (s):").pack(side=tk.LEFT)
        self.var_weapon_change_timeout = tk.StringVar(value=str(DEFAULT_WEAPON_CHANGE_TIMEOUT))
        ttk.Spinbox(row_change, from_=WEAPON_CHANGE_POLL_INTERVAL, to=60.0, increment=0.1, width=6,
                    textvariable=self.var_weapon_change_timeout).pack(side=tk.LEFT, padx=(4, 12))
        ttk.Label(row_change, text="Số lần bấm lại (0=tắt):").pack(side=tk.LEFT)
        self.var_weapon_change_retries = tk.StringVar(value=str(DEFAULT_WEAPON_CHANGE_RETRIES))
        ttk.Spinbox(row_change, from_=0, to=99, width=5,
                    textvariable=self.var_weapon_change_retries).pack(side=tk.LEFT, padx=4)

        row_b = ttk.Frame(cfg_frame)
        row_b.pack(fill=tk.X, pady=4)
        ttk.Label(row_b, text="Phóng to OCR:").pack(side=tk.LEFT)
        self.var_upscale = tk.DoubleVar(value=2.5)
        ttk.Spinbox(row_b, from_=1.0, to=4.0, increment=0.5, width=5, textvariable=self.var_upscale).pack(side=tk.LEFT, padx=(4, 10))

        self.var_invert = tk.BooleanVar(value=False)
        ttk.Checkbutton(row_b, text="Đảo màu ảnh", variable=self.var_invert).pack(side=tk.LEFT, padx=(0, 10))
        self.var_weapon_frida = tk.BooleanVar(value=True)
        ttk.Checkbutton(row_b, text="Đọc bằng Frida (bỏ tick = OCR)",
                        variable=self.var_weapon_frida).pack(side=tk.LEFT, padx=(0, 10))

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
        ttk.Label(row_c, text="Kiểu chụp OCR:").pack(side=tk.LEFT)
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

        self.lbl_status = ui.Status(ctrl_frame, text="Đang tải mô hình OCR...", font=("Segoe UI", 10, "bold"),
                                    foreground="#0f172a", wraplength=300)
        self.lbl_status.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 2))

        self.lbl_stats = ttk.Label(ctrl_frame, text="Số lần tẩy luyện: 0  |  Tốc độ OCR: --", font=("Consolas", 9), foreground="#334155")
        self.lbl_stats.grid(row=2, column=0, columnspan=2, sticky="w")

        # === RIGHT 2: Ảnh xem trước ===
        prev_frame = ttk.LabelFrame(right, text="Ảnh đưa vào OCR gần nhất", style="Section.TLabelframe", padding=6)
        prev_frame.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self.lbl_preview = tk.Label(
            prev_frame,
            text="Bấm 'Chọn vùng' rồi 'Test OCR' để xem trước",
            bg="#0f172a",
            fg="#94a3b8",
            height=7,
            font=("Segoe UI", 9),
        )
        self.lbl_preview.pack(fill=tk.X)
        ttk.Button(prev_frame, text="Xem ảnh OCR 100%", command=self._show_weapon_preview).pack(anchor="w")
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

        # === RIGHT 3: Kết quả OCR ===
        ocr_frame = ttk.LabelFrame(right, text="Các dòng OCR đọc được gần nhất", style="Section.TLabelframe", padding=6)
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
        self.var_weapon_change_retries.set(c.weapon_change_retries)
        self.var_upscale.set(c.upscale_factor)
        self.var_invert.set(c.invert_image)
        self.var_weapon_frida.set(c.weapon_frida)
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
        c.weapon_change_retries = weapon_change_retries(self.var_weapon_change_retries.get())
        try:
            c.upscale_factor = min(5.0, max(1.0, float(self.var_upscale.get())))
        except Exception:
            c.upscale_factor = 2.5
        c.invert_image = bool(self.var_invert.get())
        c.weapon_frida = bool(self.var_weapon_frida.get())
        c.weapon_reader_version = 1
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
            messagebox.showerror("Không lưu được kiểu chụp OCR", str(exc))
            return
        self._log(f"Đã lưu kiểu chụp OCR Vũ Khí: {label}.")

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
            self.lbl_scan_reg.configure(text="Chưa chọn", foreground="#b91c1c")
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
        self.root.iconify()
        self.root.after(200, self._do_pick_scan_region)

    def _do_pick_scan_region(self) -> None:
        reg = ScreenOverlaySelector(
            self.root, mode="region",
            prompt="Khoanh trọn 5 OPT xanh và kỹ năng xanh cuối cùng. Esc để hủy.",
        ).run()
        self.root.deiconify()
        if reg is None:
            return
        try:
            _hwnd, client = self._weapon_client(self.var_window_title.get().strip())
            resolve_weapon_region(reg, None, client)
        except ValueError as exc:
            messagebox.showwarning("Vùng OCR không hợp lệ", str(exc))
            return
        old_region = self.config.scan_region, self.config.scan_reference_client
        self.config.scan_region, self.config.scan_reference_client = reg, client
        try:
            self._sync_ui_to_config(update_scan_region=True)
        except (OSError, ValueError) as exc:
            self.config.scan_region, self.config.scan_reference_client = old_region
            self._refresh_pos_labels()
            messagebox.showerror("Không lưu được vùng OCR", str(exc))
            return
        self._log(f"Đã chọn vùng quét: X={reg[0]}, Y={reg[1]}, W={reg[2]}, H={reg[3]}")
        if self.config.weapon_hover_point is not None:
            self._test_ocr()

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
        if cfg.scan_region is None or min(cfg.scan_region[2:]) < 10:
            raise ValueError("Hãy chọn vùng chứa 5 OPT xanh và kỹ năng cuối.")
        if cfg.weapon_hover_point is None or cfg.weapon_hover_client_size is None:
            raise ValueError("Hãy chọn điểm rê trên biểu tượng vũ khí.")
        if cfg.scan_reference_client is not None and not contains_region(cfg.scan_reference_client, cfg.scan_region):
            raise ValueError("Vùng OCR nằm ngoài khung game đã lưu. Hãy chọn lại vùng.")
        if not contains_region((0, 0, *cfg.weapon_hover_client_size), (*cfg.weapon_hover_point, 1, 1)):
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
        region = resolve_weapon_region(cfg.scan_region, cfg.scan_reference_client, client)
        x, y, w, h = client
        hx, hy = cfg.weapon_hover_point
        rw, rh = cfg.weapon_hover_client_size
        hover = (x + round(hx * w / rw), y + round(hy * h / rh))
        if not contains_region(client, (*hover, 1, 1)):
            raise ValueError("Điểm rê nằm ngoài cửa sổ game. Hãy chọn lại.")
        return hwnd, client, region, hover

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
                                    f"{describe_tooltip_image(region[2:], tooltip_scale(hwnd))}.")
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
            raise error(f"Cửa sổ game đã thay đổi (client {client} → {live}). Hãy chạy lại Test OCR.")
        if require_foreground:
            problem = foreground_region_problem(hwnd, bounds)
            if problem:
                raise ValueError(f"Đã mất vùng game xác minh: {problem}.")

    @staticmethod
    def _weapon_capture_session(cfg, target):
        return open_wgc_window(target[0], target[1]) if cfg.weapon_capture_mode == "wgc" else nullcontext()

    @staticmethod
    def _weapon_click_point(cfg: AppConfig, client, hover):
        x, y = cfg.click_point
        reference = cfg.click_reference_client
        if reference is not None:
            if not contains_region(reference, (x, y, 1, 1)):
                raise ValueError("Điểm bấm nằm ngoài khung game đã lưu. Hãy chọn lại điểm bấm.")
            rx, ry, rw, rh = reference
            cx, cy, cw, ch = client
            x, y = cx + round((x - rx) * cw / rw), cy + round((y - ry) * ch / rh)
        elif cfg.scan_reference_client is not None and client != cfg.scan_reference_client:
            raise ValueError("Điểm bấm cũ chưa có khung tham chiếu. Hãy chọn lại điểm bấm Tẩy Luyện.")
        point = (x, y)
        if not contains_region(client, (*point, 1, 1)) or point == hover:
            raise ValueError("Điểm bấm ngoài vùng game hoặc trùng điểm rê. Hãy chọn lại điểm bấm.")
        return point

    def _scan_weapon(self, cfg: AppConfig, target, stop: threading.Event, previous=None, *, wgc=None):
        hwnd, client, region, hover = target
        nearby = weapon_search_region(region, client)
        # Ảnh chụp được đưa về cỡ như khi game ở màn chính; mọi ngưỡng pixel phía sau giữ nguyên.
        scale = tooltip_scale(hwnd)
        mode = cfg.effective_weapon_hover_mode
        background_hover = mode == "background"
        virtual_hover = mode == "virtual"
        quick_cursor = None
        hover_attempt = 0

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

        def recognize(processed) -> tuple[list[str], float]:
            lines, _proc, elapsed = self.ocr.recognize_image(processed, upscale=1, min_confidence=0.72)
            return lines, elapsed

        def report_poll(elapsed, attempt, issue):
            status = issue or "Đã xác nhận thuộc tính đổi, không bấm lại."
            self._post_weapon_run(stop, self._log, f"Lần #{self._click_count}: "
                                  f"Đã chờ {elapsed:.2f}/{cfg.weapon_change_timeout:.2f}s, "
                                  f"đọc lại {attempt} lần. {status}")

        if cfg.weapon_frida:
            return self._read_weapon_frida(cfg, hwnd, region, hover_weapon, capture, stop, previous, scale)

        selection = scale_rect((region[0] - nearby[0], region[1] - nearby[1], *region[2:]), scale)
        baseline = capture(nearby) if wgc is not None and background_hover and previous is None and not stop.is_set() else None
        reading = read_weapon_tooltip(
            hover_weapon, lambda: capture(region), stop.wait, recognize,
            upscale=cfg.upscale_factor, invert=cfg.invert_image, previous=previous,
            capture_neighbor=(lambda: capture(nearby)) if nearby != region else None, selection=selection,
            hover_context=quick_hover_context if mode == "quick_restore" else None,
            baseline=baseline, cfg=cfg, change_timeout=cfg.weapon_change_timeout, report_poll=report_poll,
        )
        if reading is not None and reading.tooltip_missing and background_hover:
            reading = replace(
                reading, issue=f"{reading.issue} Rê ngầm chưa làm hiện đủ tooltip. "
                "Kiểm tra điểm rê trên biểu tượng vũ khí và vùng OCR.",
            )
        if reading is not None and not reading.issue and wgc is not None and background_hover:
            self.root.after(0, self._log, f"WGC xác nhận 5 OPT và kỹ năng sau lần rê ngầm {hover_attempt}.")
        if reading is not None and reading.detected is not None:
            x, y, w, h = scale_rect(reading.detected, 1 / scale)
            result = reading.issue or "đã xác nhận đủ 5 OPT và kỹ năng"
            self.root.after(0, self._log, f"Dò quanh vùng {region}: {(nearby[0] + x, nearby[1] + y, w, h)} · {result}.")
        return reading if reading is None or reading.scale == scale else replace(reading, scale=scale)

    def _weapon_frida_reader(self) -> FridaTabReader:
        if self._frida_weapon is None:
            samples = (lambda: LOGS_DIR / f"frida_mau_{datetime.date.today():%Y-%m-%d}.jsonl") if SCAN_ONLY_FORCED else None
            self._frida_weapon = FridaTabReader("Vũ Khí", self._log_from_thread, samples_path=samples)
        return self._frida_weapon

    def _read_weapon_frida(self, cfg: AppConfig, hwnd: int, region, hover_weapon, capture, stop: threading.Event,
                           previous, scale: float) -> Optional[WeaponReading]:
        """Đọc 5 OPT + kỹ năng của vũ khí bằng Frida. Không OCR. Lỗi/không chắc → reading.issue để luồng gọi DỪNG."""
        blank = Image.new("RGB", (max(1, region[2]), max(1, region[3])), (15, 23, 42))
        reader = self._weapon_frida_reader()
        try:
            reader.ensure(hwnd)
        except Exception as exc:
            return WeaponReading(blank, blank, [], None, issue=(
                f"Frida không gắn được vào game: {exc}. Không dùng OCR thay thế; đã dừng, không bấm tẩy. "
                "Bỏ tick 'Đọc bằng Frida' để dùng OCR."), scale=scale)

        def shows_tooltip():
            try:
                image = capture(region)
            except WeaponFrameUnavailable:
                return False, None
            _ink, bands, _clipped = filter_green_text(image)
            return bands > 0, image

        read = reader.read(
            hwnd, hover_weapon, wait=stop.wait,
            parse=lambda records: parse_latest(records, opt_count=OPT_COUNT, need_skill=True),
            shows_tooltip=shows_tooltip, previous_key=(previous.text_key or None) if previous is not None else None,
            deadline_s=cfg.weapon_change_timeout if previous is not None else 0.0)
        if read is None:
            return None
        self.root.after(0, self._log, describe_read("Vũ Khí", read))
        image = read.image if read.image is not None else blank
        if read.problem or read.item is None:
            return WeaponReading(image, image, [], None, read.wait_ms / 1000,
                                 issue=f"[Frida] {read.problem}. Đã dừng, không bấm tẩy tiếp.", scale=scale)
        skill = parse_weapon_skill(read.item.skill or "")
        issue = "" if skill else f"[Frida] không tách được tên/cấp kỹ năng «{read.item.skill}». Đã dừng."
        return WeaponReading(image, image, list(read.item.opts), skill, read.wait_ms / 1000, issue, scale=scale,
                             text_key=read.item.key)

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
            self._log("Bản QUÉT THỬ: không bấm tẩy thử (chỉ đọc). Dùng 'Test OCR'/'Test rê ảo' để đọc bằng Frida.")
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
            reference = self.config.click_reference_client or self.config.scan_reference_client
            if not contains_region(client, (x, y, 1, 1)) or (reference is not None and client != reference):
                raise ValueError("Hãy chọn lại điểm bấm Tẩy Luyện cho khung game hiện tại.")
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

    def _test_background_weapon_hover(self, cfg, target, stop, wgc, *, foreground=False):
        hwnd, client, region, hover = target
        whole = wgc.geometry.client
        ox, oy, _, _ = whole
        hx, hy = hover
        scale = tooltip_scale(hwnd)
        selection = scale_rect((region[0] - ox, region[1] - oy, *region[2:]), scale)

        def grab_whole() -> Image.Image:
            return scale_image(wgc.grab(whole, stop), scale)
        logical, pixels, mapped, dpi, child = weapon_hover_geometry(hwnd, hover)
        log = self._log
        label = "[Test OCR tiền cảnh]" if foreground else "[Test OCR]"
        send_guard = {"before_send": stop.check} if foreground else {}
        self.root.after(0, log, f"{label} WGC client={whole}, điểm màn hình={hover}, "
                        f"client pixel={pixels}, ScreenToClient={mapped}, client theo DPI={logical}, "
                        f"DPI HWND={dpi}, đích tại biểu tượng HWND={child}.")
        direction = -1 if hx - client[0] >= 54 else 1
        path = [(hx + direction * step, hy) for step in (54, 40, 28, 17, 8, 0)]
        if not all(contains_region(client, (*point, 1, 1)) for point in path):
            raise ValueError("Không đủ khoảng trống quanh điểm rê để chạy phép thử.")

        root_path = [hwnd] * len(path)
        attempts = [(root_path, False, True), (root_path, False, False)]
        if pixels != logical:
            attempts.append((root_path, True, False))
        if child != hwnd:
            child_logical, child_pixels, _, child_dpi, _ = weapon_hover_geometry(child, hover)
            self.root.after(0, log, f"{label} HWND con={child}, DPI={child_dpi}, "
                            f"client theo DPI={child_logical}, client pixel={child_pixels}.")
            child_path = [weapon_hover_geometry(hwnd, point)[-1] for point in path]
            if all(receiver in (hwnd, child) for receiver in child_path):
                attempts.append((child_path, False, False))
                if child_pixels != child_logical or pixels != logical:
                    attempts.append((child_path, True, False))
            else:
                self.root.after(0, log, f"{label} Đường rê qua HWND con khác; bỏ qua phép thử cửa sổ con.")
        else:
            self.root.after(0, log, f"{label} Không có cửa sổ con nhận rê tại biểu tượng.")

        def recognize(processed):
            lines, _, elapsed = self.ocr.recognize_image(processed, upscale=1, min_confidence=0.72)
            return lines, elapsed

        best = None
        for index, (receivers, physical, queued) in enumerate(attempts, 1):
            if stop.is_set():
                return None
            coords = "pixel" if physical else "theo DPI"
            method = "PostMessage WM_MOUSEMOVE" if queued else "SendMessageTimeout WM_MOUSEMOVE + WM_MOUSEHOVER"
            self.root.after(0, log, f"{label} Rê ngầm {index}: {method}, client {coords}, "
                            f"đích cuối HWND={receivers[-1]}, đường màn hình={path}.")
            if foreground:
                before = grab_whole()
                stop.check()
                _, before_bands, _ = filter_green_text(crop_rect(before, selection))
                before_boxes = nearby_tooltip_candidates(before)
                self.root.after(0, log, f"{label} Rê ngầm {index}: ảnh WGC trước khi gửi có "
                                f"{before_bands}/6 dải xanh trong vùng OCR, cụm trong client {before_boxes}.")
            sent = []
            for step, (point, receiver) in enumerate(zip(path, receivers)):
                wgc.verify()
                self._check_weapon_view(hwnd, client, (*point, 1, 1), require_foreground=False)
                if stop.is_set():
                    return None
                try:
                    sent.append(send_weapon_hover(
                        hwnd, *point, queued=queued, use_child=receivers is not root_path,
                        notify_hover=not queued and step == len(path) - 1,
                        physical_pixels=physical, expected_receiver=receiver, **send_guard,
                    ))
                except ValueError as exc:
                    if foreground:
                        raise ValueError(f"Rê ngầm {index}, bước {step + 1}/{len(path)}, "
                                         f"đã gửi trọn {len(sent)} bước: {exc}") from exc
                    raise
                if step == 0:
                    if stop.wait(0.45):
                        return None
                    baseline = grab_whole()
                elif step < len(path) - 1 and stop.wait(0.07):
                    return None
            self.root.after(0, log, f"{label} Rê ngầm {index}: đã gửi (HWND, client) {sent}; giữ 1,35 giây.")
            if stop.wait(1.35):
                return None
            first = grab_whole()
            if stop.wait(0.22):
                return None
            scene = grab_whole()
            if foreground and stop.is_set():
                return None
            reading, bands, boxes, new_boxes = inspect_weapon_hover_frames(
                baseline, first, scene, selection, recognize, upscale=cfg.upscale_factor, invert=cfg.invert_image,
            )
            if stop.is_set():
                return None
            reading = replace(reading, scale=scale)
            screen_boxes = [(ox + x, oy + y, w, h) for x, y, w, h in (scale_rect(box, 1 / scale) for box in boxes)]
            fresh_boxes = [(ox + x, oy + y, w, h) for x, y, w, h in (scale_rect(box, 1 / scale) for box in new_boxes)]
            result = reading.issue or "đọc đủ 5 OPT và kỹ năng"
            self.root.after(0, log, f"{label} Rê ngầm {index}: {bands}/6 dải xanh trong vùng OCR, "
                            f"cụm trên toàn client {screen_boxes}, cụm mới ổn định {fresh_boxes}. {result}")
            if not reading.issue:
                return reading
            if best is None or not reading.tooltip_missing or best.tooltip_missing:
                best = reading
        return best

    def _test_ocr(self, *, foreground_hover=False, virtual_hover=False) -> None:
        if self._running or self._weapon_testing:
            return
        label = "[Test OCR tiền cảnh]" if foreground_hover else "[Test rê ảo]" if virtual_hover else "[Test OCR]"
        watch = None
        target = None
        hidden_windows = []
        try:
            cfg = self._weapon_config_snapshot()
            if foreground_hover:
                if self.bag_tab.is_running or self.tulinh_tab.is_running:
                    raise ValueError("Hãy dừng tab đang chạy trước khi thử rê ngầm ở tiền cảnh.")
                cfg = replace(cfg, weapon_capture_mode="wgc", weapon_hover_mode="background")
            elif virtual_hover:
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
                messagebox.showwarning("Chưa thể quét OCR", str(exc))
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
        self._set_status("Đang chờ game để quét thử OCR...", "#0369a1")

        def finish(reading=None, error="", region=None) -> None:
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
                    self._log(f"{label} {error or 'Đã dừng quét thử OCR.'}")
                self._set_status("Đã dừng quét thử OCR", "#b91c1c")
                return
            summary = "Chưa có kết quả OCR."
            if reading is not None:
                ev = self._evaluate_weapon(cfg, reading)
                self._update_weapon_preview(reading, ev)
                if warning:
                    self.lbl_weapon_skill_filter.configure(text=f"{ev.skill_summary}\n{warning}")
                error = ev.issue
                summary = ev.summary
                verdict = ("" if error else "DỰ KIẾN DỪNG (đạt) | " if getattr(ev, "is_match", False)
                           else "DỰ KIẾN tẩy tiếp (chưa đạt) | ")
                source = "Frida" if cfg.weapon_frida else "OCR"
                skill = getattr(reading, "skill", None)
                parts = list(getattr(reading, "lines", None) or [])
                if skill is not None and hasattr(skill, "level"):
                    parts.append(f"{skill.sect} {skill.name} +{skill.level}")
                elapsed = getattr(reading, "elapsed", 0.0) or 0.0
                self._log(f"{label} [{source} {elapsed:.2f}s] {verdict}{error or ev.summary} | vùng {region}"
                          + (f" | {' ; '.join(map(str, parts))}" if parts else ""))
            else:
                self._log(f"{label if foreground_hover or virtual_hover else '[Lỗi OCR]'} {error}")
            self._set_status(error or summary, "#b91c1c" if error else "#15803d")

        def done(*result) -> None:
            # Gỡ hook trước khi trả nút Test để lượt sau không bị lượt này gỡ nhầm.
            if virtual_hover:
                self._virtual_hover.detach("Xong Test rê ảo.")
            self.root.after(0, finish, *result)

        def worker() -> None:
            try:
                if virtual_hover and not self._attach_virtual_hover(hwnd, label):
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
                    # Frida: Test OCR đọc bằng Frida như lúc chạy thật; riêng nút chẩn đoán rê ngầm tiền cảnh vẫn soi ảnh/OCR.
                    if (wgc is not None and cfg.effective_weapon_hover_mode == "background"
                            and (foreground_hover or not cfg.weapon_frida)):
                        reading = self._test_background_weapon_hover(cfg, scan_target, stop, wgc,
                                                                     foreground=foreground_hover)
                    else:
                        reading = self._scan_weapon(cfg, scan_target, stop, wgc=wgc)
                    if reading is not None and not stop.is_set():
                        self._check_weapon_view(scan_target[0], scan_target[1], scan_target[2],
                                                require_foreground=wgc is None)
                        if wgc is not None:
                            wgc.verify()
                if watch is not None:
                    watch.check()
                done(reading, "", scan_target[2])
            except Exception as exc:
                done(None, str(exc))

        if watch is None:
            self._start_weapon_worker(cfg, hwnd, self._weapon_test_stop, worker)
            return
        try:
            self._log(f"{label} Bắt đầu HWND={hwnd}, vùng OCR={target[2]}, điểm rê={target[3]}, "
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
            self._log("Bản QUÉT THỬ: không chạy tẩy luyện (chỉ đọc). Bấm 'Test OCR' hoặc 'Test rê ảo' để đọc "
                      "vũ khí bằng Frida và xem kết luận dự kiến.")
            return
        if self._running or self._weapon_testing or (self._worker_thread and self._worker_thread.is_alive()):
            return
        try:
            cfg = self._weapon_config_snapshot()
        except (OSError, ValueError) as exc:
            messagebox.showwarning("Chưa thể đọc cấu hình Vũ Khí", str(exc))
            return

        if not cfg.click_point:
            messagebox.showwarning("Thiếu cấu hình", "Vui lòng chọn tọa độ nút Tẩy Luyện trước.")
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
            reason = (f"Có {required_count} OPT bắt buộc, ngưỡng {cfg.min_matched_rules}, nhưng Vũ Khí chỉ có "
                      f"{OPT_COUNT} OPT. Hãy chỉnh điều kiện trước khi chạy F9; vẫn có thể dùng Test OCR.")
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
            # Chụp lại cả vùng quanh rồi cắt trên ảnh đã chuẩn hóa, đúng như lúc OCR, để không lệch pixel khi đổi DPI.
            bounds = weapon_search_region(region, client)

        # Quick restore may dismiss the tooltip as soon as OCR releases the cursor.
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
        accepted_ink, _, _ = filter_green_text(reading.raw)
        if bands != OPT_COUNT + 1 or clipped or not same_green_ink(accepted_ink, ink, tolerance=0.01):
            raise ValueError("WGC: tooltip đã mất hoặc thay đổi trước khi bấm tẩy. Hãy chạy lại Test OCR.")
        wgc.verify()

    def _auto_loop(self, cfg: AppConfig, target, stop: threading.Event, *, wgc=None) -> None:
        try:
            hwnd, client, region, hover = target
            point = self._weapon_click_point(cfg, client, hover)
            previous = None
            retries = 0
            while not stop.is_set():
                reading = self._scan_weapon(cfg, target, stop, previous, wgc=wgc)
                if reading is None or stop.is_set():
                    return
                self._check_weapon_view(hwnd, client, region, require_foreground=wgc is None)
                if wgc is not None:
                    wgc.verify()
                retry = reading.unchanged and retries < cfg.weapon_change_retries
                if not retry:
                    ev = self._evaluate_weapon(cfg, reading)
                    self._post_weapon_run(stop, self._on_iteration_ui, reading, ev, self._click_count)
                    if ev.issue:
                        reason = ev.issue
                        if reading.unchanged:
                            reason = (f"Chưa xác nhận được thuộc tính đã đổi sau {retries} lần bấm lại "
                                      f"(giới hạn {cfg.weapon_change_retries}). Có thể hết nguyên liệu, "
                                      "có hộp thoại che hoặc game lag nặng.")
                        elif previous is not None and reading.issue:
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
                if previous is not None and not retry and stop.wait(cfg.delay_between_loops):
                    return
                if wgc is None:
                    self._check_weapon_view(hwnd, client, region)
                else:
                    # OCR and the loop delay may outlast the tooltip. Compare a fresh
                    # frame at the exact location that was accepted by OCR.
                    self._confirm_weapon_wgc(cfg, target, reading, wgc, stop)
                if stop.is_set():
                    return
                self._check_weapon_view(hwnd, client, (*point, 1, 1),
                                        require_foreground=wgc is None or cfg.click_mode != "background")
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
                if cfg.click_mode == "background":
                    message = weapon_background_click(hwnd, *point)
                    if not message:
                        raise ValueError("Không gửi được thao tác tẩy luyện vào game.")
                    self._post_weapon_run(stop, self._log, f"Lần #{self._click_count + 1}: {message}")
                else:
                    click_at(*point, mode=cfg.click_mode, hwnd=hwnd)
                self._click_count += 1
                if retry:
                    retries += 1
                    self._post_weapon_run(stop, self._log, f"Lần #{self._click_count}: Đã bấm lại "
                                          f"{retries}/{cfg.weapon_change_retries} sau khi hết thời gian chờ.")
                else:
                    retries = 0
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
        self.lbl_stats.configure(text=f"Số lần tẩy luyện: {count}  |  Tốc độ OCR: {reading.elapsed:.2f}s")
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
        top.title("Ảnh gốc vùng quét" if original else "Ảnh OCR ở kích thước thật")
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
            legend = "Vàng: vùng đã chọn" + ("  ·  Xanh: vùng ứng viên để OCR" if reading.detected is not None else "")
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
        self.lbl_stats.configure(text=f"Số lần tẩy luyện: {self._click_count}  |  Tốc độ OCR: {elapsed:.2f}s")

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
                self.root.after(0, lambda: self._set_status("Trạng thái: Sẵn sàng (OCR tiếng Việt đã sẵn sàng)", "#15803d"))
                self.root.after(0, lambda: self._log("Đã tải xong bộ nhận diện chữ tiếng Việt (RapidOCR)."))
            except Exception as exc:
                self.root.after(0, lambda: self._set_status(f"Lỗi tải OCR: {exc}", "#b91c1c"))
                self.root.after(0, lambda: self._log(f"Lỗi tải OCR: {exc}"))

        threading.Thread(target=load, daemon=True).start()

    def _start_hotkey_listener(self) -> None:
        def on_press(key: keyboard.Key | keyboard.KeyCode | None) -> None:
            if SCAN_ONLY_FORCED and key in (keyboard.Key.f5, keyboard.Key.f9):
                # Bản quét thử: chỉ Túi B (F7, luôn chỉ quét); Tứ Linh và tẩy luyện bị tắt để không thao tác đồ.
                self.root.after(0, self._log, "Bản QUÉT THỬ: F5/F9 không chạy tẩy/rèn. Túi B: F7 quét thử; Vũ Khí và "
                                              "Tứ Linh: bấm 'Test OCR' (đọc bằng Frida, không bấm gì).")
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
        return bool(self._running or self._weapon_testing or self.bag_tab.is_running or self.tulinh_tab.is_running)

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
