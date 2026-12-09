from __future__ import annotations

import datetime
import faulthandler
import sys
import threading
import time
import tkinter as tk
import traceback
from tkinter import messagebox, scrolledtext, ttk
from typing import Optional
import winsound

from PIL import Image, ImageTk
from pynput import keyboard

from bag_filter_tab import BagFilterTab
from app_logger import write_log
from config import APP_DIR, AppConfig, MATCHES_DIR, StatRule, TNGH_STAT_PRESETS, default_hoa_son_rules
from matcher import EvaluationResult, evaluate_ocr_lines
from ocr_engine import VietnameseOCREngine
from screen_selector import ScreenOverlaySelector
from tu_linh_tab import TuLinhTab
from win_input import (
    bring_window_to_front,
    center_game_on_current_monitor,
    click_at,
    enable_dpi_awareness,
    find_tngh_game_hwnd,
    find_window_by_title,
    get_window_at_point,
    get_window_rect,
    is_admin,
    is_valid_window,
    list_visible_windows,
    load_game_window_rect,
    relaunch_as_admin,
    save_game_window_rect,
    snap_game_window,
)


CLICK_MODE_LABELS = [
    ("background", "Click ngầm (KHÔNG chiếm chuột)"),
    ("sendinput_restore", "Click nhanh + trả lại chuột"),
    ("sendinput", "Click trực tiếp (SendInput)"),
    ("win32", "Click dự phòng (Win32)"),
]
LABEL_TO_CLICK_MODE = {label: key for key, label in CLICK_MODE_LABELS}
CLICK_MODE_TO_LABEL = {key: label for key, label in CLICK_MODE_LABELS}


class AutoTayLuyenApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Auto Tẩy Luyện Vũ Khí - TNGH")
        self.root.geometry("1120x740")
        self.root.minsize(560, 520)

        self.config = AppConfig.load()
        self.ocr = VietnameseOCREngine()

        self._running = False
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._hotkey_listener: Optional[keyboard.Listener] = None
        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._click_count = 0
        self._target_hwnd: Optional[int] = None
        self._window_map: dict[str, int] = {}

        self._build_styles()
        self._build_ui()
        self._load_config_to_ui()
        self._start_hotkey_listener()
        self._warmup_ocr_async()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("vista")
        except Exception:
            pass
        style.configure("Header.TLabel", font=("Segoe UI", 13, "bold"))
        style.configure("Section.TLabelframe.Label", font=("Segoe UI", 10, "bold"))
        style.configure("BigStart.TButton", font=("Segoe UI", 11, "bold"), padding=8)
        style.configure("BigStop.TButton", font=("Segoe UI", 11, "bold"), padding=8)

    def _build_ui(self) -> None:
        # Top banner
        top = tk.Frame(self.root, bg="#1e293b", padx=12, pady=8)
        top.pack(fill=tk.X)

        tk.Label(
            top,
            text="AUTO TẨY LUYỆN VŨ KHÍ - TIẾU NGẠO GIANG HỒ",
            bg="#1e293b",
            fg="#f8fafc",
            font=("Segoe UI", 12, "bold"),
        ).pack(side=tk.LEFT)

        admin_ok = is_admin()
        if admin_ok:
            tk.Label(
                top,
                text="✔ Đang chạy quyền Admin",
                bg="#166534",
                fg="#ffffff",
                font=("Segoe UI", 9, "bold"),
                padx=8,
                pady=3,
            ).pack(side=tk.RIGHT)
        else:
            tk.Button(
                top,
                text="⚠ Chạy lại quyền Admin (khuyên dùng nếu game không nhận click)",
                bg="#d97706",
                fg="#ffffff",
                activebackground="#b45309",
                activeforeground="#ffffff",
                font=("Segoe UI", 9, "bold"),
                relief=tk.FLAT,
                padx=8,
                pady=3,
                command=self._on_relaunch_admin,
            ).pack(side=tk.RIGHT)

        saved_rect = load_game_window_rect()
        save_txt = f"✔ Vị trí game ({saved_rect[0]},{saved_rect[1]})" if saved_rect else "📌 Lưu vị trí game"
        self.btn_snap_game = tk.Button(
            top,
            text="🧲 Căn giữa game",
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
        self.btn_snap_game.pack(side=tk.RIGHT, padx=(0, 6))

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
        self.btn_save_game_pos.pack(side=tk.RIGHT, padx=(0, 6))

        # Notebook 3 chế độ: (1) Mua & Lọc Túi B, (2) Tẩy Luyện Tứ Linh, (3) Tẩy Luyện Vũ Khí
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)

        self.bag_tab = BagFilterTab(
            notebook, self.root, self.ocr, on_before_start=lambda: self._stop_other_tabs("bag")
        )
        notebook.add(self.bag_tab, text="  Mua Thương Thành & Lọc Túi B  ")

        self.tulinh_tab = TuLinhTab(
            notebook, self.root, self.ocr, on_before_start=lambda: self._stop_other_tabs("tulinh")
        )
        notebook.add(self.tulinh_tab, text="  Tẩy Luyện Tứ Linh  ")

        main = ttk.Frame(notebook, padding=8)
        notebook.add(main, text="  Tẩy Luyện Vũ Khí  ")
        notebook.select(0)

        main.columnconfigure(0, weight=5)
        main.columnconfigure(1, weight=4)
        main.rowconfigure(0, weight=1)

        left = ttk.Frame(main)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)

        right = ttk.Frame(main)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(3, weight=1)

        # === LEFT 1: Tọa độ & Vùng quét ===
        pos_frame = ttk.LabelFrame(left, text="1. Cửa sổ game, Tọa độ nút & Vùng quét", style="Section.TLabelframe", padding=8)
        pos_frame.grid(row=0, column=0, sticky="ew", pady=(0, 8))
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

        # === LEFT 2: Điều kiện dừng ===
        rules_frame = ttk.LabelFrame(left, text="2. Điều kiện dừng (Các dòng thuộc tính mong muốn)", style="Section.TLabelframe", padding=8)
        rules_frame.grid(row=1, column=0, sticky="nsew", pady=(0, 8))
        rules_frame.columnconfigure(0, weight=1)
        rules_frame.rowconfigure(2, weight=1)

        cond_row = ttk.Frame(rules_frame)
        cond_row.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(cond_row, text="Số dòng tối thiểu cần đạt:").pack(side=tk.LEFT)
        self.var_min_matched = tk.IntVar(value=2)
        ttk.Spinbox(cond_row, from_=1, to=10, width=5, textvariable=self.var_min_matched).pack(side=tk.LEFT, padx=(6, 16))
        self.var_ignore_diacritics = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            cond_row,
            text="Bỏ qua dấu tiếng Việt (chống lỗi OCR, khuyên dùng)",
            variable=self.var_ignore_diacritics,
        ).pack(side=tk.LEFT)

        add_row = ttk.Frame(rules_frame)
        add_row.grid(row=1, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(add_row, text="Tên dòng:").pack(side=tk.LEFT)
        self.var_new_name = tk.StringVar()
        self.combo_name = ttk.Combobox(add_row, textvariable=self.var_new_name, values=TNGH_STAT_PRESETS, width=18)
        self.combo_name.pack(side=tk.LEFT, padx=(4, 8))

        ttk.Label(add_row, text="Giá trị >=:").pack(side=tk.LEFT)
        self.var_new_min = tk.StringVar()
        ttk.Entry(add_row, textvariable=self.var_new_min, width=8).pack(side=tk.LEFT, padx=(4, 8))

        self.var_new_req = tk.BooleanVar(value=False)
        ttk.Checkbutton(add_row, text="Bắt buộc", variable=self.var_new_req).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(add_row, text="+ Thêm", command=self._add_rule).pack(side=tk.LEFT)

        # Treeview of rules
        tree_wrap = ttk.Frame(rules_frame)
        tree_wrap.grid(row=2, column=0, sticky="nsew")
        tree_wrap.columnconfigure(0, weight=1)
        tree_wrap.rowconfigure(0, weight=1)

        cols = ("enabled", "name", "min_val", "required")
        self.tree_rules = ttk.Treeview(tree_wrap, columns=cols, show="headings", height=7, selectmode="browse")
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
        btn_rules.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(btn_rules, text="Bật / Tắt dòng", command=self._toggle_rule_enabled).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(btn_rules, text="Đổi Bắt buộc", command=self._toggle_rule_required).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_rules, text="Xóa dòng chọn", command=self._delete_selected_rule).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_rules, text="Xóa tất cả", command=self._clear_rules).pack(side=tk.LEFT, padx=4)
        ttk.Button(btn_rules, text="Nạp bộ Hoa Sơn", command=self._load_hoa_son_preset).pack(side=tk.RIGHT)

        ttk.Label(
            rules_frame,
            text="Mẹo: Để trống 'Giá trị >=' nếu chỉ cần có tên dòng. Muốn 2 dòng trùng tên (VD: 2 dòng Ngoại Công) thì thêm 2 lần.",
            foreground="#475569",
            font=("Segoe UI", 8),
        ).grid(row=4, column=0, sticky="w", pady=(4, 0))

        # === LEFT 3: Cài đặt tốc độ & OCR ===
        cfg_frame = ttk.LabelFrame(left, text="3. Tốc độ & Cài đặt OCR", style="Section.TLabelframe", padding=8)
        cfg_frame.grid(row=2, column=0, sticky="ew")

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

        row_b = ttk.Frame(cfg_frame)
        row_b.pack(fill=tk.X, pady=4)
        ttk.Label(row_b, text="Phóng to OCR:").pack(side=tk.LEFT)
        self.var_upscale = tk.DoubleVar(value=2.5)
        ttk.Spinbox(row_b, from_=1.0, to=4.0, increment=0.5, width=5, textvariable=self.var_upscale).pack(side=tk.LEFT, padx=(4, 10))

        self.var_invert = tk.BooleanVar(value=False)
        ttk.Checkbutton(row_b, text="Đảo màu ảnh", variable=self.var_invert).pack(side=tk.LEFT, padx=(0, 10))

        ttk.Label(row_b, text="Kiểu click:").pack(side=tk.LEFT)
        self.var_click_mode = tk.StringVar(value=CLICK_MODE_TO_LABEL["background"])
        ttk.Combobox(
            row_b,
            textvariable=self.var_click_mode,
            values=[lbl for _, lbl in CLICK_MODE_LABELS],
            state="readonly",
            width=26,
        ).pack(side=tk.LEFT, padx=4)

        row_c = ttk.Frame(cfg_frame)
        row_c.pack(fill=tk.X, pady=2)
        self.var_bg_capture = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            row_c,
            text="Chụp ngầm cửa sổ game (không cần để game trên cùng, đừng thu nhỏ)",
            variable=self.var_bg_capture,
        ).pack(side=tk.LEFT)

        row_d = ttk.Frame(cfg_frame)
        row_d.pack(fill=tk.X, pady=2)
        self.var_beep = tk.BooleanVar(value=True)
        ttk.Checkbutton(row_d, text="Kêu bíp khi ra dòng ngon", variable=self.var_beep).pack(side=tk.LEFT, padx=(0, 14))
        self.var_save_ss = tk.BooleanVar(value=True)
        ttk.Checkbutton(row_d, text="Lưu ảnh vào thư mục matches/ khi trúng", variable=self.var_save_ss).pack(side=tk.LEFT)

        # === RIGHT 1: Điều khiển ===
        ctrl_frame = ttk.LabelFrame(right, text="Điều khiển (Phím tắt toàn cục: F9 Bắt đầu / F10 hoặc ESC Dừng)", style="Section.TLabelframe", padding=8)
        ctrl_frame.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ctrl_frame.columnconfigure(0, weight=1)
        ctrl_frame.columnconfigure(1, weight=1)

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

        self.lbl_status = ttk.Label(ctrl_frame, text="Trạng thái: Sẵn sàng (Đang tải mô hình OCR...)", font=("Segoe UI", 10, "bold"), foreground="#0f172a")
        self.lbl_status.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 2))

        self.lbl_stats = ttk.Label(ctrl_frame, text="Số lần tẩy luyện: 0  |  Tốc độ OCR: --", font=("Consolas", 9), foreground="#334155")
        self.lbl_stats.grid(row=2, column=0, columnspan=2, sticky="w")

        # === RIGHT 2: Ảnh xem trước ===
        prev_frame = ttk.LabelFrame(right, text="Ảnh vùng quét gần nhất", style="Section.TLabelframe", padding=6)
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
        self.var_upscale.set(c.upscale_factor)
        self.var_invert.set(c.invert_image)
        self.var_click_mode.set(CLICK_MODE_TO_LABEL.get(c.click_mode, CLICK_MODE_TO_LABEL["background"]))
        self.var_bg_capture.set(c.use_background_capture)
        self.var_beep.set(c.beep_on_match)
        self.var_save_ss.set(c.save_match_screenshot)
        self._refresh_rules_tree()

    def _sync_ui_to_config(self) -> None:
        c = self.config
        c.target_window_title = self.var_window_title.get().strip()
        c.use_background_capture = bool(self.var_bg_capture.get())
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
        try:
            c.upscale_factor = min(5.0, max(1.0, float(self.var_upscale.get())))
        except Exception:
            c.upscale_factor = 2.5
        c.invert_image = bool(self.var_invert.get())
        c.click_mode = LABEL_TO_CLICK_MODE.get(self.var_click_mode.get(), "background")
        c.beep_on_match = bool(self.var_beep.get())
        c.save_match_screenshot = bool(self.var_save_ss.get())
        c.save()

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
        self.config.rules = default_hoa_son_rules()
        self._refresh_rules_tree()
        self._sync_ui_to_config()
        self._log("Đã nạp bộ thuộc tính mặc định phái Hoa Sơn (7 dòng).")

    # ---------------- Screen Selection & Testing ----------------

    def _pick_click_point(self) -> None:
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
            self.config.click_point = pt
            if detected_hwnd and detected_title:
                self._target_hwnd = detected_hwnd
                self._refresh_windows()
                self.var_window_title.set(f"{detected_title}  [ID:{detected_hwnd}]")
            self._refresh_pos_labels()
            self._sync_ui_to_config()
            self._log(f"Đã chọn nút Tẩy Luyện tại: X={pt[0]}, Y={pt[1]} (Cửa sổ: '{detected_title}' [ID:{detected_hwnd}])")

    def _pick_scan_region(self) -> None:
        self.root.iconify()
        self.root.after(200, self._do_pick_scan_region)

    def _do_pick_scan_region(self) -> None:
        reg = ScreenOverlaySelector(self.root, mode="region").run()
        detected_hwnd, detected_title = (None, "")
        if reg is not None and not self._target_hwnd:
            detected_hwnd, detected_title = get_window_at_point(reg[0] + reg[2] // 2, reg[1] + reg[3] // 2)
        self.root.deiconify()
        if reg is not None:
            self.config.scan_region = reg
            if detected_hwnd and detected_title and not self.var_window_title.get().strip():
                self._target_hwnd = detected_hwnd
                self._refresh_windows()
                self.var_window_title.set(f"{detected_title}  [ID:{detected_hwnd}]")
            self._refresh_pos_labels()
            self._sync_ui_to_config()
            self._log(f"Đã chọn vùng quét: X={reg[0]}, Y={reg[1]}, W={reg[2]}, H={reg[3]}")
            self._test_ocr()

    def _test_click(self) -> None:
        if not self.config.click_point:
            messagebox.showwarning("Chưa chọn điểm", "Hãy bấm 'Chọn điểm' để chọn nút Tẩy Luyện trước.")
            return
        self._sync_ui_to_config()
        x, y = self.config.click_point
        hwnd = self._resolve_target_hwnd()
        if self.config.click_mode == "background":
            self._log(f"Test click ngầm (KHÔNG di chuyển chuột) vào HWND={hwnd} tại ({x}, {y})...")
            click_at(x, y, mode="background", hwnd=hwnd)
        else:
            self._log(f"Test click ({self.config.click_mode}) tại ({x}, {y}) sau 1 giây...")
            self.root.after(1000, lambda: click_at(x, y, mode=self.config.click_mode, hwnd=hwnd))

    def _test_ocr(self) -> None:
        if not self.config.scan_region:
            messagebox.showwarning("Chưa chọn vùng", "Hãy bấm 'Chọn vùng' để khoanh vùng thuộc tính trước.")
            return
        self._sync_ui_to_config()
        hwnd = self._resolve_target_hwnd()
        self._set_status("Đang quét thử OCR...", "#0369a1")

        def worker() -> None:
            try:
                lines, raw_img, _proc, elapsed = self.ocr.scan_region(
                    self.config.scan_region,
                    upscale=self.config.upscale_factor,
                    invert=self.config.invert_image,
                    hwnd=hwnd,
                    use_background_capture=self.config.use_background_capture,
                )
                ev = evaluate_ocr_lines(
                    lines,
                    self.config.rules,
                    self.config.min_matched_rules,
                    ignore_diacritics=self.config.ignore_diacritics,
                )
                self.root.after(0, lambda: self._update_scan_display(raw_img, ev, elapsed))
                self.root.after(0, lambda: self._log(f"[Test OCR {elapsed:.2f}s] {ev.summary}"))
                self.root.after(0, lambda: self._set_status("Trạng thái: Sẵn sàng", "#0f172a"))
            except Exception as exc:
                self.root.after(0, lambda: self._log(f"[Lỗi OCR] {exc}"))
                self.root.after(0, lambda: self._set_status(f"Lỗi OCR: {exc}", "#b91c1c"))

        threading.Thread(target=worker, daemon=True).start()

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
        if self._running:
            return
        self._sync_ui_to_config()

        if not self.config.click_point:
            messagebox.showwarning("Thiếu cấu hình", "Vui lòng chọn tọa độ nút Tẩy Luyện trước.")
            return
        if not self.config.scan_region:
            messagebox.showwarning("Thiếu cấu hình", "Vui lòng chọn vùng quét dòng thuộc tính trước.")
            return
        if not any(r.enabled for r in self.config.rules):
            messagebox.showwarning("Thiếu điều kiện", "Vui lòng thêm và bật ít nhất 1 dòng thuộc tính yêu cầu.")
            return

        self._stop_other_tabs("weapon")

        self._running = True
        self._stop_event.clear()
        self._click_count = 0
        self.btn_start.configure(state=tk.DISABLED)
        self.btn_stop.configure(state=tk.NORMAL)
        self._set_status("ĐANG CHẠY TẨY LUYỆN... (F10 hoặc ESC để dừng)", "#15803d")
        self._log("=== BẮT ĐẦU AUTO TẨY LUYỆN ===")

        self._worker_thread = threading.Thread(target=self._auto_loop, daemon=True)
        self._worker_thread.start()

    def stop_auto(self, reason: str = "Đã dừng bởi người dùng.") -> None:
        if not self._running:
            return
        self._stop_event.set()
        self._running = False
        if self._worker_thread is not None and self._worker_thread.is_alive() and threading.current_thread() is not self._worker_thread:
            self._worker_thread.join(timeout=0.45)
        self.btn_start.configure(state=tk.NORMAL)
        self.btn_stop.configure(state=tk.DISABLED)
        self._set_status(f"Đã dừng: {reason}", "#b91c1c")
        self._log(f"=== DỪNG: {reason} ===")

    def _auto_loop(self) -> None:
        try:
            self.ocr.ensure_loaded()
            cfg = self.config
            assert cfg.click_point is not None and cfg.scan_region is not None

            # Bước an toàn: kiểm tra dòng hiện tại trước khi bấm lần đầu để tránh xóa nhầm dòng ngon sẵn có
            hwnd = self._resolve_target_hwnd()
            lines, raw_img, _proc, elapsed = self.ocr.scan_region(
                cfg.scan_region,
                upscale=cfg.upscale_factor,
                invert=cfg.invert_image,
                hwnd=hwnd,
                use_background_capture=cfg.use_background_capture,
            )
            ev = evaluate_ocr_lines(
                lines, cfg.rules, cfg.min_matched_rules, ignore_diacritics=cfg.ignore_diacritics
            )
            self.root.after(0, lambda: self._update_scan_display(raw_img, ev, elapsed))

            if ev.is_match:
                self._on_match_found(raw_img, ev)
                return

            while not self._stop_event.is_set():
                if cfg.max_clicks > 0 and self._click_count >= cfg.max_clicks:
                    self.root.after(0, lambda: self.stop_auto(f"Đã đạt giới hạn {cfg.max_clicks} lần bấm."))
                    return

                # 1. Click nút Tẩy Luyện
                hwnd = self._resolve_target_hwnd()
                click_at(cfg.click_point[0], cfg.click_point[1], mode=cfg.click_mode, hwnd=hwnd)
                self._click_count += 1
                count_now = self._click_count

                # 2. Đợi game cập nhật thuộc tính mới
                if self._stop_event.wait(cfg.delay_after_click):
                    return

                # 3. Chụp & đọc OCR
                lines, raw_img, _proc, elapsed = self.ocr.scan_region(
                    cfg.scan_region,
                    upscale=cfg.upscale_factor,
                    invert=cfg.invert_image,
                    hwnd=hwnd,
                    use_background_capture=cfg.use_background_capture,
                )
                ev = evaluate_ocr_lines(
                    lines, cfg.rules, cfg.min_matched_rules, ignore_diacritics=cfg.ignore_diacritics
                )

                self.root.after(0, lambda img=raw_img, res=ev, t=elapsed, n=count_now: self._on_iteration_ui(img, res, t, n))

                if ev.is_match:
                    self._on_match_found(raw_img, ev)
                    return

                if self._stop_event.wait(cfg.delay_between_loops):
                    return
        except Exception as exc:
            err = str(exc)
            self.root.after(0, lambda: self.stop_auto(f"Lỗi: {err}"))

    def _on_iteration_ui(self, raw_img: Image.Image, ev: EvaluationResult, elapsed: float, count: int) -> None:
        self._update_scan_display(raw_img, ev, elapsed)
        self.lbl_stats.configure(text=f"Số lần tẩy luyện: {count}  |  Tốc độ OCR: {elapsed:.2f}s")
        self._log(f"Lần #{count}: {ev.summary}")

    def _on_match_found(self, raw_img: Image.Image, ev: EvaluationResult) -> None:
        saved_msg = ""
        if self.config.save_match_screenshot:
            try:
                MATCHES_DIR.mkdir(parents=True, exist_ok=True)
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                out_path = MATCHES_DIR / f"match_{ts}_lan{self._click_count}.png"
                raw_img.save(out_path)
                saved_msg = f" (Đã lưu ảnh: {out_path.name})"
            except Exception:
                pass

        if self.config.beep_on_match:
            try:
                for freq in (880, 1175, 1568):
                    winsound.Beep(freq, 150)
            except Exception:
                pass

        def finish_ui() -> None:
            self._stop_event.set()
            self._running = False
            self.btn_start.configure(state=tk.NORMAL)
            self.btn_stop.configure(state=tk.DISABLED)
            self._set_status(f"🎉 ĐÃ RA DÒNG NHƯ YÊU CẦU! ({ev.summary})", "#15803d")
            self._log(f"🎉 TRÚNG Ở LẦN #{self._click_count}: {ev.summary}{saved_msg}")

        self.root.after(0, finish_ui)

    # ---------------- UI Helpers ----------------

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
            if key == keyboard.Key.f5:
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
                if self._running:
                    self.root.after(0, lambda: self.stop_auto("Đã dừng bằng phím tắt (F10)."))
            elif key == keyboard.Key.esc:
                if self._running:
                    self.root.after(0, lambda: self.stop_auto("Đã dừng bằng phím tắt (ESC)."))
                if self.bag_tab.is_running:
                    self.root.after(0, lambda: self.bag_tab.stop_auto("Đã dừng bằng phím tắt (ESC)."))
                if self.tulinh_tab.is_running:
                    self.root.after(0, lambda: self.tulinh_tab.stop_auto("Đã dừng bằng phím tắt (ESC)."))

        self._hotkey_listener = keyboard.Listener(on_press=on_press)
        self._hotkey_listener.daemon = True
        self._hotkey_listener.start()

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
        self.btn_save_game_pos.configure(text=f"✔ Vị trí game ({x},{y})", bg="#15803d")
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
