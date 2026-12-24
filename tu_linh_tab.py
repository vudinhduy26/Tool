from __future__ import annotations

from bag_config import SCAN_ONLY_FORCED

import copy
import datetime
import json
import threading
import time
import tkinter as tk
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
import ui_layout as ui
from tkinter import messagebox, scrolledtext, ttk
from typing import Callable, Dict, List, Optional, Tuple
import winsound

import cv2
import mss
import numpy as np
import win32api
import win32gui
from PIL import Image, ImageTk

from bag_config import BAG_CONFIG_PATH, CLIENT_COORDINATES, TEMPLATES_DIR, to_screen_pixels
from bag_cursorless import LOG_PREFIX, NO_MOUSE_LABEL, SESSION_LOCK, cursorless_session, wgc_problem
from app_logger import LOGS_DIR, write_log
from region_picker import RegionPicker, to_client
from weapon_scan import filter_green_text, find_tooltips, size_changed
from frida_session import SHARED
from cursor_guard import OWNED, STILL, RealCursorGuard, cursor_state
from frida_tooltip import FridaTabReader, describe_read, parse_latest
from config import APP_DIR, MATCHES_DIR, StatRule, TNGH_STAT_PRESETS
from matcher import EvaluationResult, evaluate_ocr_lines, normalize_text
from ocr_engine import VietnameseOCREngine
from screen_selector import ScreenOverlaySelector
from virtual_hover import VirtualHoverHook, frida_problem
from dpi_scale import describe_game_dpi, describe_tooltip_image, scale_image, tooltip_scale
from wgc_capture import WgcCaptureError, open_wgc_window
from win_input import (
    bring_window_to_front,
    click_at,
    drag_and_drop,
    enable_thread_dpi_awareness,
    find_tngh_game_hwnd,
    get_game_scale_factors,
    get_physical_client_rect,
    get_physical_cursor_pos,
    get_virtual_screen_rect,
    get_window_at_point,
    list_visible_windows,
    move_to,
    press_vk,
    resolve_game_point,
    resolve_game_region,
    right_click,
    snap_game_window,
    to_ref_point,
    to_ref_region,
)


TU_LINH_CONFIG_PATH = APP_DIR / "tu_linh_config.json"

TU_LINH_ITEMS = [
    ("thanh_long", "Thanh Long Giới Chỉ"),
    ("bach_ho", "Bạch Hổ Giới Chỉ"),
    ("huyen_vu", "Huyền Vũ Hộ Phù"),
    ("chu_tuoc", "Chu Tước Hộ Phù"),
]
TU_LINH_KEY_TO_NAME = {k: name for k, name in TU_LINH_ITEMS}

NO_MOUSE_WARNING = (
    "Chế độ Không chiếm chuột gắn Frida vào tiến trình game (xajh.exe), sửa kết quả GetCursorPos, "
    "GetActiveWindow, GetFocus để game thấy chuột ở ô Tứ Linh đang rê, rồi click Rèn lại / click phải chọn món / "
    "kéo bảng / bấm phím bằng PostMessage và chụp bằng WGC. Chuột, bàn phím thật và cửa sổ đang dùng không bị "
    "đụng tới.\n\n"
    "RỦI RO: thư mục game có kèm phần mềm chống hack Perfect Protector. Gắn hook có thể bị phát hiện, "
    "làm game thoát hoặc khóa tài khoản. Chỉ dùng trên game/server bạn tự quản lý.\n\n"
    "Hook chỉ gắn khi chạy F5 hoặc bấm nút Test, và được gỡ khi xong, khi dừng hoặc khi đóng tool. "
    "Hãy thử Test đọc → Test mở Đúc lại → Test Click trước khi chạy cả vòng.\n\nBật chế độ này?"
)
# Rèn lại bấy nhiêu lần liền mà OPT đọc được không đổi thì coi như game không nhận click ngầm và dừng.
NO_MOUSE_MAX_SAME_READS = 3
# Chênh lệch trung bình tối thiểu của vùng tooltip trước/sau khi rê ảo để coi là tooltip đã hiện.
TOOLTIP_CHANGE_MIN = 3.0
# Frida: sau khi bấm Rèn lại, chờ tối đa chừng này để thấy OPT mới (khác lần trước) rồi mới báo lỗi kết quả cũ.
FRIDA_CHANGE_TIMEOUT_S = 3.0


def default_rules_for_item(item_key: str) -> List[StatRule]:
    """Bộ thuộc tính gợi ý ban đầu cho từng món Tứ Linh (có thể tự chỉnh riêng từng món)."""
    if item_key == "thanh_long":
        return [
            StatRule(name="Ngoại Công", min_value=None, required=False, enabled=True),
            StatRule(name="Lực Đạo", min_value=None, required=False, enabled=True),
            StatRule(name="Bạo Kích", min_value=None, required=False, enabled=True),
            StatRule(name="Sát Thương Thổ", min_value=None, required=False, enabled=True),
            StatRule(name="Giảm Kháng Thổ", min_value=None, required=False, enabled=True),
        ]
    if item_key == "bach_ho":
        return [
            StatRule(name="Ngoại Công", min_value=None, required=False, enabled=True),
            StatRule(name="Lực Đạo", min_value=None, required=False, enabled=True),
            StatRule(name="Thể Phách", min_value=None, required=False, enabled=True),
            StatRule(name="Sát Thương Thổ", min_value=None, required=False, enabled=True),
            StatRule(name="Giảm Kháng Thổ", min_value=None, required=False, enabled=True),
        ]
    # Huyền Vũ Hộ Phù & Chu Tước Hộ Phù
    return [
        StatRule(name="Sinh Lực", min_value=None, required=False, enabled=True),
        StatRule(name="Thể Phách", min_value=None, required=False, enabled=True),
        StatRule(name="Kháng Hỏa", min_value=None, required=False, enabled=True),
        StatRule(name="Kháng Độc", min_value=None, required=False, enabled=True),
        StatRule(name="Kháng Thổ", min_value=None, required=False, enabled=True),
    ]


@dataclass
class TuLinhItemProfile:
    min_matched_rules: int = 3
    rules: List[StatRule] = field(default_factory=list)
    enabled: bool = True
    slot_point: Optional[Tuple[int, int]] = None  # Tọa độ ô trang bị Tứ Linh để tự bấm chuyển sang món tiếp theo

    @classmethod
    def from_dict(cls, data: dict, item_key: str) -> "TuLinhItemProfile":
        raw_rules = data.get("rules", []) if isinstance(data, dict) else []
        rules = [StatRule.from_dict(r) for r in raw_rules if isinstance(r, dict) and r.get("name")]
        if not rules:
            rules = default_rules_for_item(item_key)
        min_m = max(1, int(data.get("min_matched_rules", 3))) if isinstance(data, dict) else 3
        en = bool(data.get("enabled", True)) if isinstance(data, dict) else True
        raw_pt = data.get("slot_point") if isinstance(data, dict) else None
        slot_pt = (int(raw_pt[0]), int(raw_pt[1])) if isinstance(raw_pt, list) and len(raw_pt) == 2 else None
        return cls(min_matched_rules=min_m, rules=rules, enabled=en, slot_point=slot_pt)


def default_tu_linh_profiles() -> Dict[str, TuLinhItemProfile]:
    return {
        key: TuLinhItemProfile(min_matched_rules=3, rules=default_rules_for_item(key))
        for key, _ in TU_LINH_ITEMS
    }


@dataclass
class TuLinhConfig:
    click_point: Optional[Tuple[int, int]] = None  # Nút Rèn lại
    confirm_point: Optional[Tuple[int, int]] = None
    scan_region: Optional[Tuple[int, int, int, int]] = None
    scan_region_client: Optional[Tuple[int, int]] = None  # Kích thước khung game lúc vẽ vùng.
    active_item: str = "thanh_long"
    auto_next_item: bool = True  # Tẩy xong món này tự click chọn món Tứ Linh tiếp theo để tẩy nối tiếp
    # Tự mở giao diện Đúc lại Truyền Kỳ: Túi B -> Cấp T.Bị -> Truyền Kỳ -> Đúc lại Truyền Kỳ
    auto_open_forge: bool = True
    cap_tb_point: Optional[Tuple[int, int]] = None
    truyen_ky_point: Optional[Tuple[int, int]] = None
    duc_lai_point: Optional[Tuple[int, int]] = None
    forge_title_target: Optional[Tuple[int, int]] = None
    # Sau khi bấm Rèn lại tự trỏ chuột lại vào ô trang bị Tứ Linh để hiện tooltip và đọc opt xanh
    hover_after_click: bool = True  # Không còn dùng: Frida luôn rê vào ô món (giữ để đọc cấu hình cũ).
    hover_wait: float = 0.60  # Không còn dùng: Frida chờ theo chuỗi của game (giữ để đọc cấu hình cũ).
    select_item_right_click: bool = True
    green_only_ocr: bool = True  # Không còn dùng (OCR đã bỏ); giữ để đọc cấu hình cũ.
    delay_after_click: float = 0.45
    delay_between_loops: float = 0.15
    max_clicks: int = 0
    ignore_diacritics: bool = True
    upscale_factor: float = 2.5  # Không còn dùng (OCR đã bỏ); giữ để đọc cấu hình cũ.
    invert_image: bool = True  # Không còn dùng (OCR đã bỏ); giữ để đọc cấu hình cũ.
    yield_to_user_mouse: bool = True
    yield_idle_sec: float = 3.0
    beep_on_match: bool = True
    save_match_screenshot: bool = True
    # Không chiếm chuột: rê ảo bằng hook + click/phím ngầm + chụp WGC (thử nghiệm, mặc định tắt)
    no_mouse_mode: bool = False
    profiles: Dict[str, TuLinhItemProfile] = field(default_factory=default_tu_linh_profiles)

    def current_profile(self) -> TuLinhItemProfile:
        if self.active_item not in self.profiles:
            self.profiles[self.active_item] = TuLinhItemProfile(
                min_matched_rules=3, rules=default_rules_for_item(self.active_item)
            )
        return self.profiles[self.active_item]

    def save(self, path: Path = TU_LINH_CONFIG_PATH) -> None:
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path = TU_LINH_CONFIG_PATH) -> "TuLinhConfig":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return cls()

        def _pt(key: str) -> Optional[Tuple[int, int]]:
            v = raw.get(key)
            return (int(v[0]), int(v[1])) if isinstance(v, list) and len(v) == 2 else None

        def _reg(key: str) -> Optional[Tuple[int, int, int, int]]:
            v = raw.get(key)
            return tuple(int(x) for x in v) if isinstance(v, list) and len(v) == 4 else None

        profiles: Dict[str, TuLinhItemProfile] = {}
        raw_profiles = raw.get("profiles")
        if isinstance(raw_profiles, dict):
            for key, _ in TU_LINH_ITEMS:
                profiles[key] = TuLinhItemProfile.from_dict(raw_profiles.get(key, {}), key)
        else:
            # Tương thích ngược từ cấu hình cũ 1 bộ rule -> nạp vào Thanh Long, các món còn lại dùng mặc định
            profiles = default_tu_linh_profiles()
            old_rules = raw.get("rules", [])
            if isinstance(old_rules, list) and old_rules:
                parsed = [StatRule.from_dict(r) for r in old_rules if isinstance(r, dict) and r.get("name")]
                if parsed:
                    profiles["thanh_long"] = TuLinhItemProfile(
                        min_matched_rules=max(1, int(raw.get("min_matched_rules", 3))),
                        rules=parsed,
                    )

        active = str(raw.get("active_item", "thanh_long"))
        if active not in TU_LINH_KEY_TO_NAME:
            active = "thanh_long"

        return cls(
            click_point=_pt("click_point"),
            confirm_point=_pt("confirm_point"),
            scan_region=_reg("scan_region"),
            scan_region_client=_pt("scan_region_client"),
            active_item=active,
            auto_next_item=bool(raw.get("auto_next_item", True)),
            auto_open_forge=bool(raw.get("auto_open_forge", True)),
            cap_tb_point=_pt("cap_tb_point"),
            truyen_ky_point=_pt("truyen_ky_point"),
            duc_lai_point=_pt("duc_lai_point"),
            forge_title_target=_pt("forge_title_target"),
            hover_after_click=bool(raw.get("hover_after_click", True)),
            hover_wait=max(0.08, float(raw.get("hover_wait", 0.60))),
            select_item_right_click=bool(raw.get("select_item_right_click", True)),
            green_only_ocr=bool(raw.get("green_only_ocr", True)),
            delay_after_click=max(0.05, float(raw.get("delay_after_click", 0.45))),
            delay_between_loops=max(0.02, float(raw.get("delay_between_loops", 0.15))),
            max_clicks=max(0, int(raw.get("max_clicks", 0))),
            ignore_diacritics=bool(raw.get("ignore_diacritics", True)),
            upscale_factor=min(5.0, max(1.0, float(raw.get("upscale_factor", 2.5)))),
            invert_image=bool(raw.get("invert_image", True)),
            yield_to_user_mouse=bool(raw.get("yield_to_user_mouse", True)),
            yield_idle_sec=max(0.5, float(raw.get("yield_idle_sec", 3.0))),
            beep_on_match=bool(raw.get("beep_on_match", True)),
            save_match_screenshot=bool(raw.get("save_match_screenshot", True)),
            no_mouse_mode=bool(raw.get("no_mouse_mode", False)),
            profiles=profiles,
        )


class TuLinhTab(ttk.Frame):
    """Tab Auto Tẩy Luyện Tứ Linh với 4 bộ opt tách biệt (Thanh Long, Bạch Hổ, Huyền Vũ, Chu Tước)."""

    _hook: Optional[VirtualHoverHook] = None
    _cursorless = None
    _wgc = None
    _dpi_note = None
    _frida: Optional[FridaTabReader] = None
    _last_frida_key: Optional[str] = None
    _last_read = None  # FridaItemRead gần nhất, chỉ dùng khi mở cửa sổ vẽ vùng.
    _game_client: Optional[Tuple[int, int, int, int]] = None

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
        # Game tab này điều khiển (PID/HWND); None = game mặc định của tool.
        self.game_target = game_target
        self.ocr = ocr
        self._on_before_start = on_before_start
        self.config = TuLinhConfig.load()

        self._running = False
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._preview_photo: Optional[ImageTk.PhotoImage] = None
        self._click_count = 0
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

        # === LEFT 1: Chọn món Tứ Linh (4 hồ sơ opt tách biệt + tự chạy nối tiếp cả 4 món) ===
        f_item = ttk.LabelFrame(
            left,
            text="Chọn món • Mỗi món có bộ OPT riêng",
            style="Section.TLabelframe",
            padding=8,
        )
        f_item.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        f_item.columnconfigure(2, weight=1)

        self.var_active_item = tk.StringVar(value=self.config.active_item)
        self.var_item_enabled: Dict[str, tk.BooleanVar] = {}
        self.lbl_item_slot: Dict[str, ttk.Label] = {}

        for idx, (key, label) in enumerate(TU_LINH_ITEMS):
            en_var = tk.BooleanVar(value=True)
            self.var_item_enabled[key] = en_var
            ttk.Checkbutton(f_item, variable=en_var, command=self.sync_ui_to_config).grid(row=idx, column=0, padx=(0, 2), pady=2)
            ttk.Radiobutton(
                f_item,
                text=label,
                value=key,
                variable=self.var_active_item,
                command=self._on_switch_item,
                width=20,
            ).grid(row=idx, column=1, sticky="w", padx=2, pady=2)
            lbl_pt = ttk.Label(f_item, text="(Chưa chọn ô)", foreground="#475569", font=("Consolas", 8))
            lbl_pt.grid(row=idx, column=2, sticky="w", padx=4)
            self.lbl_item_slot[key] = lbl_pt
            ttk.Button(f_item, text="Chọn ô món", width=11, command=lambda k=key: self._pick_item_slot(k)).grid(
                row=idx, column=3, padx=2, pady=1
            )

        sync_row = ttk.Frame(f_item)
        sync_row.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        self.var_auto_next = tk.BooleanVar(value=True)
        ttk.Checkbutton(sync_row, text="Tự chuyển món", variable=self.var_auto_next).pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(
            sync_row,
            text="Huyền Vũ → Chu Tước",
            command=lambda: self._copy_profile("huyen_vu", "chu_tuoc"),
        ).pack(side=tk.RIGHT, padx=2)
        ttk.Button(
            sync_row,
            text="Chu Tước → Huyền Vũ",
            command=lambda: self._copy_profile("chu_tuoc", "huyen_vu"),
        ).pack(side=tk.RIGHT, padx=2)

        # === LEFT 2: Tự mở Đúc lại Truyền Kỳ, Nút Rèn lại & Vùng quét OPT xanh ===
        f1 = ui.fold(workspace.tools, 0, "Đúc lại, tọa độ và thử đọc (Frida)")
        f1.columnconfigure(1, weight=1)

        open_r1 = ttk.Frame(f1)
        open_r1.grid(row=0, column=0, columnspan=4, sticky="ew", pady=(0, 3))
        self.var_auto_open_forge = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            open_r1,
            text="Tự kiểm tra Túi B → Cấp T.Bị → Truyền Kỳ → Đúc lại khi bắt đầu",
            variable=self.var_auto_open_forge,
        ).pack(side=tk.LEFT)
        ttk.Button(open_r1, text="Test mở Đúc lại", command=self._test_open_forge).pack(side=tk.RIGHT, padx=2)

        open_r2 = ttk.Frame(f1)
        open_r2.grid(row=1, column=0, columnspan=4, sticky="ew", pady=(0, 6))
        self.btn_cap_tb = ttk.Button(open_r2, text="Cấp T.Bị", command=self._pick_cap_tb_pt)
        self.btn_cap_tb.pack(side=tk.LEFT, padx=(0, 3))
        self.btn_truyen_ky = ttk.Button(open_r2, text="Truyền Kỳ", command=self._pick_truyen_ky_pt)
        self.btn_truyen_ky.pack(side=tk.LEFT, padx=(0, 3))
        self.btn_duc_lai = ttk.Button(open_r2, text="Đúc lại TK", command=self._pick_duc_lai_pt)
        self.btn_duc_lai.pack(side=tk.LEFT, padx=(0, 3))
        self.btn_bag_tpl = ttk.Button(open_r2, text="Tiêu đề B", command=self._save_bag_title_tpl)
        self.btn_bag_tpl.pack(side=tk.LEFT, padx=(0, 3))
        self.btn_forge_tpl = ttk.Button(open_r2, text="Tiêu đề N.Cấp", command=self._save_forge_title_tpl)
        self.btn_forge_tpl.pack(side=tk.LEFT, padx=(0, 3))

        ttk.Label(f1, text="Nút Rèn lại:").grid(row=2, column=0, sticky="w", pady=2)
        self.lbl_click_pt = ttk.Label(f1, text="Chưa chọn", foreground="#b91c1c", font=("Consolas", 9, "bold"))
        self.lbl_click_pt.grid(row=2, column=1, sticky="w", padx=6)
        ttk.Button(f1, text="Chọn điểm", command=self._pick_click_pt).grid(row=2, column=2, padx=2)
        ttk.Button(f1, text="Test Click", command=self._test_click).grid(row=2, column=3, padx=2)

        ttk.Label(f1, text="Nút Xác nhận (nếu có):").grid(row=3, column=0, sticky="w", pady=2)
        self.lbl_confirm_pt = ttk.Label(f1, text="(Tùy chọn)", foreground="#475569", font=("Consolas", 9))
        self.lbl_confirm_pt.grid(row=3, column=1, sticky="w", padx=6)
        ttk.Button(f1, text="Chọn điểm", command=self._pick_confirm_pt).grid(row=3, column=2, padx=2)
        ttk.Button(f1, text="Bỏ", width=6, command=self._clear_confirm_pt).grid(row=3, column=3, padx=2)

        ttk.Label(f1, text="Vùng OPT dự phòng:").grid(row=4, column=0, sticky="w", pady=2)
        self.lbl_scan_reg = ttk.Label(f1, text="(Tự động cạnh ô món)", foreground="#475569", font=("Consolas", 9))
        self.lbl_scan_reg.grid(row=4, column=1, sticky="w", padx=6)
        ttk.Button(f1, text="Vẽ vùng", command=self._pick_scan_reg).grid(row=4, column=2, padx=2)
        ttk.Button(f1, text="Test đọc", command=self._test_ocr).grid(row=4, column=3, padx=2)

        opt_r = ttk.Frame(f1)
        opt_r.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        ttk.Label(opt_r, text="Đọc OPT bằng Frida: sau mỗi lần Rèn lại tool rê vào ô món để game dựng lại tooltip.",
                  foreground="#475569", font=("Segoe UI", 8)).pack(side=tk.LEFT)

        opt_r2 = ttk.Frame(f1)
        opt_r2.grid(row=6, column=0, columnspan=4, sticky="ew", pady=(2, 0))
        self.var_select_rclick = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            opt_r2,
            text="Chọn/đổi món vào ô Đúc bằng Click phải (mặc định)",
            variable=self.var_select_rclick,
        ).pack(side=tk.LEFT, padx=(0, 8))

        # === LEFT 3: Điều kiện dừng riêng cho món đang chọn ===
        self.f2 = ttk.LabelFrame(left, text="OPT • Thanh Long Giới Chỉ", style="Section.TLabelframe", padding=8)
        self.f2.grid(row=2, column=0, sticky="ew", pady=(0, 8))
        self.f2.columnconfigure(0, weight=1)

        cond_r = ttk.Frame(self.f2)
        cond_r.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Label(cond_r, text="Số dòng tối thiểu").pack(side=tk.LEFT)
        self.var_min_matched = tk.IntVar(value=3)
        ttk.Spinbox(cond_r, from_=1, to=10, width=4, textvariable=self.var_min_matched).pack(side=tk.LEFT, padx=(4, 12))
        self.var_ignore_diac = tk.BooleanVar(value=True)
        ttk.Checkbutton(cond_r, text="Bỏ qua dấu tiếng Việt", variable=self.var_ignore_diac).pack(side=tk.LEFT)

        add_r = ttk.Frame(self.f2)
        add_r.grid(row=1, column=0, sticky="ew", pady=(0, 6))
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
        self.tree_rules = ttk.Treeview(self.f2, columns=cols, show="headings", height=6, selectmode="browse")
        self.tree_rules.heading("enabled", text="Bật")
        self.tree_rules.heading("name", text="Tên dòng thuộc tính")
        self.tree_rules.heading("min_val", text="Giá trị >=")
        self.tree_rules.heading("required", text="Bắt buộc")
        self.tree_rules.column("enabled", width=45, anchor="center")
        self.tree_rules.column("name", width=220, anchor="w")
        self.tree_rules.column("min_val", width=80, anchor="center")
        self.tree_rules.column("required", width=80, anchor="center")
        self.tree_rules.grid(row=2, column=0, sticky="ew")

        br = ttk.Frame(self.f2)
        br.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(br, text="Bật / Tắt", command=self._toggle_rule_enabled).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(br, text="Đổi Bắt buộc", command=self._toggle_rule_required).pack(side=tk.LEFT, padx=3)
        ttk.Button(br, text="Xóa dòng", command=self._delete_selected_rule).pack(side=tk.LEFT, padx=3)
        ttk.Button(br, text="Reset mặc định món này", command=self._load_default_preset).pack(side=tk.RIGHT)

        # === RIGHT 1: Điều khiển ===
        ctrl = workspace.controls
        self.btn_start = tk.Button(
            ctrl,
            text="▶ TẨY TỨ LINH (F5)",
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
            text="■ DỪNG (F6 / ESC)",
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

        self.lbl_status = ui.Status(ctrl, text="Trạng thái: Sẵn sàng", font=("Segoe UI", 9, "bold"), foreground="#0f172a")
        self.lbl_status.grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 2))
        self.lbl_stats = ttk.Label(ctrl, text="Đang chọn: Thanh Long Giới Chỉ  |  Lần tẩy: 0", font=("Consolas", 9), foreground="#334155")
        self.lbl_stats.grid(row=2, column=0, columnspan=2, sticky="w")

        # === RIGHT 2: Tốc độ & chuột ===
        spd = ui.fold(workspace.tools, 8, "Nâng cao • Tốc độ và chuột")
        s1 = ttk.Frame(spd)
        s1.pack(fill=tk.X)
        ttk.Label(s1, text="Đợi sau click(s):").pack(side=tk.LEFT)
        self.var_delay_click = tk.DoubleVar(value=0.45)
        ttk.Spinbox(s1, from_=0.1, to=5.0, increment=0.05, width=5, textvariable=self.var_delay_click).pack(side=tk.LEFT, padx=(2, 8))
        ttk.Label(s1, text="Tối đa(0=∞):").pack(side=tk.LEFT)
        self.var_max_clicks = tk.IntVar(value=0)
        ttk.Spinbox(s1, from_=0, to=99999, increment=10, width=6, textvariable=self.var_max_clicks).pack(side=tk.LEFT, padx=(2, 8))

        s2 = ttk.Frame(spd)
        s2.pack(fill=tk.X, pady=(4, 0))
        self.var_yield_mouse = tk.BooleanVar(value=True)
        self.chk_yield = ttk.Checkbutton(s2, text="Tự nhường chuột, chạy lại sau(s):", variable=self.var_yield_mouse)
        self.chk_yield.pack(side=tk.LEFT)
        self.var_yield_sec = tk.DoubleVar(value=3.0)
        ttk.Spinbox(s2, from_=1.0, to=30.0, increment=0.5, width=4, textvariable=self.var_yield_sec).pack(side=tk.LEFT, padx=2)

        s3 = ttk.Frame(spd)
        s3.pack(fill=tk.X, pady=(3, 0))
        self.var_beep = tk.BooleanVar(value=True)
        ttk.Checkbutton(s3, text="Kêu bíp", variable=self.var_beep).pack(side=tk.LEFT, padx=(0, 8))
        self.var_save_ss = tk.BooleanVar(value=True)
        ttk.Checkbutton(s3, text="Lưu ảnh khi trúng", variable=self.var_save_ss).pack(side=tk.LEFT)

        s4 = ttk.Frame(spd)
        s4.pack(fill=tk.X, pady=(3, 0))
        self.var_no_mouse = tk.BooleanVar(value=False)
        ttk.Checkbutton(s4, text=NO_MOUSE_LABEL, variable=self.var_no_mouse,
                        command=self._toggle_no_mouse).pack(side=tk.LEFT)
        ttk.Label(spd, text="Bật thì các nút Test đọc / Test Click / Test mở Đúc lại cũng chạy không chiếm chuột.",
                  foreground="#475569", font=("Segoe UI", 8)).pack(fill=tk.X)

        # === RIGHT 3: Preview ===
        prev = ttk.LabelFrame(right, text="Ảnh vùng Tứ Linh gần nhất", style="Section.TLabelframe", padding=4)
        prev.grid(row=2, column=0, sticky="ew", pady=(0, 6))
        self.lbl_preview = tk.Label(
            prev,
            text="Chọn ô món rồi bấm 'Test đọc' (đọc bằng Frida)",
            bg="#0f172a",
            fg="#94a3b8",
            height=6,
            font=("Segoe UI", 9),
        )
        self.lbl_preview.pack(fill=tk.X)

        # === RIGHT 4: Dòng đọc được ===
        ocr_f = ttk.LabelFrame(right, text="Các dòng đọc được (Frida)", style="Section.TLabelframe", padding=4)
        ocr_f.grid(row=3, column=0, sticky="ew", pady=(0, 6))
        self.txt_ocr = tk.Text(ocr_f, height=5, font=("Consolas", 9), state=tk.DISABLED, bg="#f8fafc")
        self.txt_ocr.tag_configure("match", background="#dcfce7", foreground="#166534", font=("Consolas", 9, "bold"))
        self.txt_ocr.tag_configure("normal", foreground="#334155")
        self.txt_ocr.pack(fill=tk.X)

        # === RIGHT 5: Log ===
        log_f = ttk.LabelFrame(right, text="Nhật ký Tứ Linh", style="Section.TLabelframe", padding=4)
        log_f.grid(row=4, column=0, sticky="nsew")
        log_f.rowconfigure(0, weight=1)
        log_f.columnconfigure(0, weight=1)
        self.txt_log = scrolledtext.ScrolledText(log_f, height=7, font=("Consolas", 9), state=tk.DISABLED)
        self.txt_log.grid(row=0, column=0, sticky="nsew")

        ui.finish(self, workspace)

    # ---------------- Profile Switching & Config ----------------

    def _active_item_name(self) -> str:
        return TU_LINH_KEY_TO_NAME.get(self.config.active_item, "Tứ Linh")

    def _on_switch_item(self) -> None:
        # Lưu lại min_matched_rules của món cũ trước khi đổi sang món mới
        old_prof = self.config.current_profile()
        try:
            old_prof.min_matched_rules = max(1, int(self.var_min_matched.get()))
        except Exception:
            pass

        self.config.active_item = self.var_active_item.get()
        new_prof = self.config.current_profile()
        self.var_min_matched.set(new_prof.min_matched_rules)
        self._refresh_profile_header()
        self._refresh_rules_tree()
        self.config.save()
        self._log(f"Đã chuyển sang cấu hình: {self._active_item_name()} ({len(new_prof.rules)} dòng, cần >= {new_prof.min_matched_rules}).")

    def _copy_profile(self, src_key: str, dst_key: str) -> None:
        self.sync_ui_to_config()
        src = self.config.profiles[src_key]
        self.config.profiles[dst_key] = copy.deepcopy(src)
        self.config.save()
        if self.config.active_item == dst_key:
            self.var_min_matched.set(src.min_matched_rules)
            self._refresh_rules_tree()
        self._log(f"Đã chép toàn bộ bộ OPT từ '{TU_LINH_KEY_TO_NAME[src_key]}' sang '{TU_LINH_KEY_TO_NAME[dst_key]}'.")

    def _refresh_profile_header(self) -> None:
        name = self._active_item_name()
        self.f2.configure(text=f"OPT • {name}  ( | nghĩa là HOẶC )")
        self.lbl_stats.configure(text=f"Đang chọn: {name}  |  Lần tẩy: {self._click_count}")

    def _load_config_to_ui(self) -> None:
        c = self.config
        self.var_active_item.set(c.active_item)
        self.var_auto_next.set(c.auto_next_item)
        self.var_auto_open_forge.set(c.auto_open_forge)
        self.var_select_rclick.set(c.select_item_right_click)
        for key, _ in TU_LINH_ITEMS:
            prof_k = c.profiles.get(key)
            if prof_k:
                self.var_item_enabled[key].set(prof_k.enabled)
        prof = c.current_profile()
        self.var_min_matched.set(prof.min_matched_rules)
        self.var_ignore_diac.set(c.ignore_diacritics)
        self.var_delay_click.set(c.delay_after_click)
        self.var_max_clicks.set(c.max_clicks)
        self.var_yield_mouse.set(c.yield_to_user_mouse)
        self.var_yield_sec.set(c.yield_idle_sec)
        self.var_beep.set(c.beep_on_match)
        self.var_save_ss.set(c.save_match_screenshot)
        self.var_no_mouse.set(c.no_mouse_mode)
        self._apply_no_mouse_ui()
        self._refresh_profile_header()
        self._refresh_labels()
        self._refresh_rules_tree()

    def sync_ui_to_config(self) -> None:
        c = self.config
        c.active_item = self.var_active_item.get()
        c.auto_next_item = bool(self.var_auto_next.get())
        c.auto_open_forge = bool(self.var_auto_open_forge.get())
        c.select_item_right_click = bool(self.var_select_rclick.get())
        for key, _ in TU_LINH_ITEMS:
            if key in c.profiles and key in self.var_item_enabled:
                c.profiles[key].enabled = bool(self.var_item_enabled[key].get())
        prof = c.current_profile()
        prof.min_matched_rules = max(1, int(self.var_min_matched.get()))
        c.ignore_diacritics = bool(self.var_ignore_diac.get())
        c.delay_after_click = max(0.05, float(self.var_delay_click.get()))
        c.max_clicks = max(0, int(self.var_max_clicks.get()))
        c.yield_to_user_mouse = bool(self.var_yield_mouse.get())
        c.yield_idle_sec = max(0.5, float(self.var_yield_sec.get()))
        c.beep_on_match = bool(self.var_beep.get())
        c.save_match_screenshot = bool(self.var_save_ss.get())
        c.no_mouse_mode = bool(self.var_no_mouse.get())
        c.save()

    def _refresh_labels(self) -> None:
        c = self.config
        for key, _ in TU_LINH_ITEMS:
            pt = c.profiles[key].slot_point if key in c.profiles else None
            self.lbl_item_slot[key].configure(
                text=f"X={pt[0]}, Y={pt[1]}" if pt else "(Chưa chọn ô)",
                foreground="#15803d" if pt else "#475569",
            )
        self.btn_cap_tb.configure(text="✔ Cấp T.Bị" if c.cap_tb_point else "Cấp T.Bị")
        self.btn_truyen_ky.configure(text="✔ Truyền Kỳ" if c.truyen_ky_point else "Truyền Kỳ")
        self.btn_duc_lai.configure(text="✔ Đúc lại TK" if c.duc_lai_point else "Đúc lại TK")
        bag_tpl_ok = (TEMPLATES_DIR / "bag_title.png").exists()
        forge_tpl_ok = (TEMPLATES_DIR / "forge_title.png").exists()
        self.btn_bag_tpl.configure(text="✔ Tiêu đề B" if bag_tpl_ok else "Tiêu đề B")
        self.btn_forge_tpl.configure(text="✔ Tiêu đề N.Cấp" if forge_tpl_ok else "Tiêu đề N.Cấp")

        self.lbl_click_pt.configure(
            text=f"X={c.click_point[0]}, Y={c.click_point[1]}" if c.click_point else "Chưa chọn",
            foreground="#15803d" if c.click_point else "#b91c1c",
        )
        self.lbl_confirm_pt.configure(
            text=f"X={c.confirm_point[0]}, Y={c.confirm_point[1]}" if c.confirm_point else "(Tùy chọn)",
            foreground="#15803d" if c.confirm_point else "#475569",
        )
        self.lbl_scan_reg.configure(
            text=f"X={c.scan_region[0]}, Y={c.scan_region[1]}, {c.scan_region[2]}×{c.scan_region[3]}"
            if c.scan_region
            else "(Tự động cạnh ô món)",
            foreground="#15803d" if c.scan_region else "#0369a1",
        )

    def _refresh_rules_tree(self) -> None:
        for item in self.tree_rules.get_children():
            self.tree_rules.delete(item)
        prof = self.config.current_profile()
        for idx, r in enumerate(prof.rules):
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
        prof = self.config.current_profile()
        prof.rules.append(StatRule(name=name, min_value=min_val, required=bool(self.var_new_req.get()), enabled=True))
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
        prof = self.config.current_profile()
        prof.rules[idx].enabled = not prof.rules[idx].enabled
        self._refresh_rules_tree()
        self.tree_rules.selection_set(str(idx))
        self.sync_ui_to_config()

    def _toggle_rule_required(self) -> None:
        idx = self._sel_idx()
        if idx is None:
            return
        prof = self.config.current_profile()
        prof.rules[idx].required = not prof.rules[idx].required
        self._refresh_rules_tree()
        self.tree_rules.selection_set(str(idx))
        self.sync_ui_to_config()

    def _delete_selected_rule(self) -> None:
        idx = self._sel_idx()
        if idx is None:
            return
        prof = self.config.current_profile()
        del prof.rules[idx]
        self._refresh_rules_tree()
        self.sync_ui_to_config()

    def _load_default_preset(self) -> None:
        key = self.config.active_item
        self.config.profiles[key] = TuLinhItemProfile(min_matched_rules=3, rules=default_rules_for_item(key))
        self.var_min_matched.set(3)
        self._refresh_rules_tree()
        self.sync_ui_to_config()
        self._log(f"Đã khôi phục bộ OPT mặc định cho {self._active_item_name()}.")

    # ---------------- Pickers & Test ----------------

    def _pt(self, pt: Tuple[int, int]) -> Tuple[int, int]:
        return resolve_game_point(pt, self._find_game_hwnd())

    def _reg(self, reg: Tuple[int, int, int, int]) -> Tuple[int, int, int, int]:
        return resolve_game_region(reg, self._find_game_hwnd())

    def _pick(self, mode: str, cb, convert_to_ref: bool = True) -> None:
        self.root.iconify()
        self.root.after(200, lambda: self._run_picker(mode, cb, convert_to_ref=convert_to_ref))

    def _run_picker(self, mode: str, cb, convert_to_ref: bool = True) -> None:
        res = ScreenOverlaySelector(self.root, mode=mode).run()
        self.root.deiconify()
        if res is not None:
            if convert_to_ref:
                hwnd = self._find_game_hwnd()
                res = to_ref_point(res, hwnd) if mode == "point" else to_ref_region(res, hwnd)
            cb(res)
            self._refresh_labels()
            self.sync_ui_to_config()

    def _pick_item_slot(self, item_key: str) -> None:
        def cb(pt: Tuple[int, int]) -> None:
            self.config.profiles[item_key].slot_point = pt
            self._log(f"Đã chọn tọa độ ô '{TU_LINH_KEY_TO_NAME[item_key]}': X={pt[0]}, Y={pt[1]}")

        self._pick("point", cb)

    def _pick_cap_tb_pt(self) -> None:
        self._pick("point", lambda p: (setattr(self.config, "cap_tb_point", p), self._log(f"Đã lưu nút Cấp T.Bị: X={p[0]}, Y={p[1]}")))

    def _pick_truyen_ky_pt(self) -> None:
        self._pick("point", lambda p: (setattr(self.config, "truyen_ky_point", p), self._log(f"Đã lưu tab Truyền Kỳ: X={p[0]}, Y={p[1]}")))

    def _pick_duc_lai_pt(self) -> None:
        self._pick("point", lambda p: (setattr(self.config, "duc_lai_point", p), self._log(f"Đã lưu nút Đúc lại Truyền Kỳ: X={p[0]}, Y={p[1]}")))

    def _save_title_tpl(self, filename: str, label: str, target_attr: Optional[str] = None) -> None:
        def cb(r: Tuple[int, int, int, int]) -> None:
            left, top, w, h = r
            TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
            with mss.mss() as sct:
                shot = sct.grab({"left": int(left), "top": int(top), "width": int(w), "height": int(h)})
                img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
            sx, sy = get_game_scale_factors(self._find_game_hwnd())
            if abs(sx - 1.0) > 0.02 or abs(sy - 1.0) > 0.02:
                img = img.resize((max(12, int(round(img.width / sx))), max(10, int(round(img.height / sy)))), Image.Resampling.LANCZOS)
            out_path = TEMPLATES_DIR / filename
            img.save(out_path)
            cx, cy = int(left + w // 2), int(top + h // 2)
            ref_pt = to_ref_point((cx, cy), self._find_game_hwnd())
            if target_attr:
                setattr(self.config, target_attr, ref_pt)
            self._log(f"Đã lưu ảnh mẫu '{label}' ({w}×{h}) tương đối khung game {ref_pt} vào {out_path.name}.")

        self._pick("region", cb, convert_to_ref=False)

    def _save_bag_title_tpl(self) -> None:
        self._save_title_tpl("bag_title.png", "Tiêu đề Túi B")

    def _save_forge_title_tpl(self) -> None:
        self._save_title_tpl("forge_title.png", "Tiêu đề Nâng cấp trang bị", target_attr="forge_title_target")

    def _pick_click_pt(self) -> None:
        self._pick("point", lambda p: setattr(self.config, "click_point", p))

    def _pick_confirm_pt(self) -> None:
        self._pick("point", lambda p: setattr(self.config, "confirm_point", p))

    def _clear_confirm_pt(self) -> None:
        self.config.confirm_point = None
        self._refresh_labels()
        self.sync_ui_to_config()

    def _pick_scan_reg(self) -> None:
        # Rê vào ô món cho bảng hiện ra, chụp khung game rồi mở cửa sổ vẽ trên ảnh đó.
        if self.config.current_profile().slot_point is None:
            messagebox.showwarning("Chưa chọn ô món", "Hãy bấm 'Chọn ô món' trước để tool rê cho bảng thuộc tính hiện ra.")
            return
        self._test_ocr(pick_region=True)

    def _open_region_picker(self, scene, scale, client, guess, opts, problem) -> None:
        def save(rect) -> None:
            region = to_client(rect, scale, client)
            self.config.scan_region = to_ref_region(region, self._find_game_hwnd())
            self.config.scan_region_client = tuple(client[2:])
            self._refresh_labels()
            self.sync_ui_to_config()
            self._log(f"Đã lưu vùng OPT dự phòng {region[2]}x{region[3]} trong khung game {client[2]}x{client[3]}. "
                      "Đổi cỡ cửa sổ game thì phải vẽ lại.")

        RegionPicker(self.root, "Vẽ vùng OPT - Tứ Linh", scene, opts, save, guess=guess, problem=problem)

    def _capture_for_region(self, prof):
        """(ảnh cả khung game lúc bảng hiện, scale, client, khung đoán, OPT, lý do lỗi). Chạy trên luồng worker."""
        client = self._game_client or get_physical_client_rect(self._find_game_hwnd())
        if not client:
            raise ValueError("Không đọc được vùng client game. Hãy mở cửa sổ game và thử lại.")
        self._last_read = None
        problem = ""
        try:
            self._scan_item_tooltip(prof)
        except ValueError as exc:
            problem = str(exc)
        read = self._last_read
        if self._stop_event.is_set():
            return None
        bounds = (client[0], client[1], client[2] - 1, client[3] - 1)
        scale = self._tooltip_scale(bounds)
        scene = scale_image(self._capture(bounds), scale)
        guess = None
        if read is not None and read.panel is not None:
            guess = tuple(round(v * scale) for v in read.panel.crop(client[:2], client[2:]))
        elif found := find_tooltips(scene):
            guess = found[0]
        return scene, scale, client, guess, list(read.item.opts) if read is not None and read.item else [], problem

    def _find_game_hwnd(self) -> Optional[int]:
        target = getattr(self, "game_target", None)
        return target.resolve_hwnd() if target is not None else find_tngh_game_hwnd()

    def _find_template_on_screen(
        self, template_path: Path, threshold: float = 0.76
    ) -> Optional[Tuple[int, int, float]]:
        """Tìm ảnh mẫu trên màn hình bằng OpenCV. Trả về (center_x, center_y, score) hoặc None."""
        if not template_path.exists():
            return None
        screen = None
        if self._cursorless is not None:
            # Không chiếm chuột: chỉ tìm trong client game chụp bằng WGC (cửa sổ khác có thể đang đè lên game).
            cx, cy, cw, ch = self._game_client
            screen = (cx, cy, np.ascontiguousarray(np.asarray(self._grab_wgc((cx, cy, cw, ch)).convert("RGB"))[:, :, ::-1]))
        try:
            tpl_bgr = cv2.imread(str(template_path), cv2.IMREAD_COLOR)
            if tpl_bgr is None or tpl_bgr.size == 0:
                return None
            sx, sy = get_game_scale_factors(self._find_game_hwnd())
            if abs(sx - 1.0) > 0.02 or abs(sy - 1.0) > 0.02:
                nw = max(12, int(round(tpl_bgr.shape[1] * sx)))
                nh = max(10, int(round(tpl_bgr.shape[0] * sy)))
                tpl_bgr = cv2.resize(tpl_bgr, (nw, nh), interpolation=cv2.INTER_AREA if sx < 1.0 else cv2.INTER_CUBIC)
            th, tw = tpl_bgr.shape[:2]
            if screen is not None:
                v_left, v_top, scr_bgr = screen
            else:
                v_left, v_top, v_width, v_height = get_virtual_screen_rect()
                with mss.mss() as sct:
                    shot = sct.grab({"left": v_left, "top": v_top, "width": v_width, "height": v_height})
                    scr_bgr = np.asarray(shot)[:, :, :3]
            if scr_bgr.shape[0] < th or scr_bgr.shape[1] < tw:
                return None
            res = cv2.matchTemplate(scr_bgr, tpl_bgr, cv2.TM_CCOEFF_NORMED)
            _min_v, max_val, _min_l, max_loc = cv2.minMaxLoc(res)
            if float(max_val) < threshold:
                return None
            cx = int(v_left + max_loc[0] + tw // 2)
            cy = int(v_top + max_loc[1] + th // 2)
            return cx, cy, float(max_val)
        except Exception:
            return None

    def _snap_game(self) -> bool:
        """Cố định cửa sổ game về vị trí chuẩn (nếu đã lưu ở thanh trên cùng). Trả True nếu bị dừng."""
        ok_win, msg_win = snap_game_window(self._find_game_hwnd())
        if ok_win:
            self._log_from_thread(f"🧲 {msg_win}")
            return self._stop_event.wait(0.20)
        return False

    def _bag_title_target(self) -> Optional[Tuple[int, int]]:
        """Vị trí chuẩn (pixel màn hình) của tiêu đề Túi B đã lưu ở Tab 1, nếu có."""
        try:
            raw = json.loads(BAG_CONFIG_PATH.read_text(encoding="utf-8"))
            tgt = raw.get("bag_title_target")
            if not (isinstance(tgt, list) and len(tgt) == 2):
                return None
            if raw.get("coordinate_space") == CLIENT_COORDINATES:
                # Tab 1 lưu theo tỷ lệ client game (0..1), không phải tọa độ chuẩn.
                client = get_physical_client_rect(self._find_game_hwnd())
                return to_screen_pixels((float(tgt[0]), float(tgt[1])), client) if client else None
            return self._pt((int(tgt[0]), int(tgt[1])))
        except (OSError, ValueError, TypeError, AttributeError):
            return None

    def _ensure_forge_open(self, snap: bool = True) -> bool:
        """
        1. Cố định cửa sổ game về đúng vị trí & kích thước chuẩn (nếu đã lưu ở thanh trên cùng).
        2. Kiểm tra Túi B -> bấm Cấp T.Bị -> căn bảng Nâng cấp trang bị về vị trí chuẩn -> Truyền Kỳ -> Đúc lại Truyền Kỳ.
        Không chiếm chuột: gọi với snap=False sau khi đã căn cửa sổ (WGC dừng nếu cửa sổ đổi chỗ sau khi mở).
        """
        c = self.config
        if not c.auto_open_forge:
            return True

        # 0. Cố định cửa sổ game về đúng vị trí chuẩn (dùng chung với Tab 1)
        if snap and self._snap_game():
            return False

        forge_tpl = TEMPLATES_DIR / "forge_title.png"
        bag_tpl = TEMPLATES_DIR / "bag_title.png"

        def align_forge_window() -> bool:
            if not (forge_tpl.exists() and c.forge_title_target):
                return True
            found = self._find_template_on_screen(forge_tpl, threshold=0.76)
            if found is None:
                return True
            fx, fy, _sc = found
            tx, ty = self._pt(c.forge_title_target)
            if abs(fx - tx) > 5 or abs(fy - ty) > 5:
                self._log_from_thread(f"↔ Kéo bảng Nâng cấp TB ({fx},{fy}) về vị trí chuẩn ({tx},{ty})...")
                self._drag(fx, fy, tx, ty)
                if self._stop_event.wait(0.30):
                    return False
            return True

        # 1. Nếu bảng Nâng cấp trang bị đã mở sẵn -> căn đúng vị trí rồi bỏ qua bước mở Cấp T.Bị
        if forge_tpl.exists():
            found_forge = self._find_template_on_screen(forge_tpl, threshold=0.76)
            if found_forge is not None:
                self._log_from_thread(f"✔ Đã thấy bảng Nâng cấp trang bị (khớp {found_forge[2]:.2f}).")
                return align_forge_window()

        # 2. Kiểm tra Túi B có đang bật không; nếu tắt thì tự bấm phím B
        if bag_tpl.exists():
            found_bag = self._find_template_on_screen(bag_tpl, threshold=0.76)
            if found_bag is None:
                self._log_from_thread("Chưa thấy Túi B → tự bấm phím B mở Túi...")
                self._press(ord("B"))
                if self._stop_event.wait(0.60):
                    return False
                found_bag = self._find_template_on_screen(bag_tpl, threshold=0.74)
            # Nếu Tab 1 có lưu vị trí chuẩn của Túi B mà Túi đang bị lệch -> kéo về đúng vị trí để bấm Cấp T.Bị chuẩn
            bag_target = self._bag_title_target() if found_bag is not None else None
            if bag_target is not None:
                tx, ty = bag_target
                fx, fy = found_bag[0], found_bag[1]
                if abs(fx - tx) > 4 or abs(fy - ty) > 4:
                    self._log_from_thread(f"Kéo Túi B ({fx},{fy}) về vị trí chuẩn ({tx},{ty})...")
                    self._drag(fx, fy, tx, ty)
                    if self._stop_event.wait(0.30):
                        return False
            elif found_bag is None and self._cursorless is not None:
                raise ValueError(f"{LOG_PREFIX} Đã bấm phím B ngầm nhưng vẫn chưa thấy Túi B: game có thể không nhận "
                                 "phím ngầm. Đã dừng, chưa click gì thêm. Hãy mở sẵn Túi B rồi chạy lại.")

        # 3. Bấm Cấp T.Bị -> căn bảng Nâng cấp TB -> Truyền Kỳ -> Đúc lại Truyền Kỳ
        if c.cap_tb_point:
            self._log_from_thread("➡ Bấm nút 'Cấp T.Bị' trên Túi B...")
            self._click(*self._pt(c.cap_tb_point))
            if self._stop_event.wait(0.55):
                return False
            if not align_forge_window():
                return False

        if c.truyen_ky_point:
            self._log_from_thread("➡ Bấm tab 'Truyền Kỳ'...")
            self._click(*self._pt(c.truyen_ky_point))
            if self._stop_event.wait(0.35):
                return False

        if c.duc_lai_point:
            self._log_from_thread("➡ Bấm 'Đúc lại Truyền Kỳ'...")
            self._click(*self._pt(c.duc_lai_point))
            if self._stop_event.wait(0.35):
                return False

        if self._cursorless is not None and c.cap_tb_point and forge_tpl.exists():
            if self._find_template_on_screen(forge_tpl, threshold=0.76) is None:
                raise ValueError(f"{LOG_PREFIX} Đã click ngầm Cấp T.Bị → Truyền Kỳ → Đúc lại nhưng chưa thấy bảng Nâng "
                                 "cấp trang bị: game có thể không nhận click ngầm. Đã dừng trước khi bấm Rèn lại.")
        return True

    def _test_open_forge(self) -> None:
        if SCAN_ONLY_FORCED:
            self._log("Bản QUÉT THỬ: không tự mở lò rèn (sẽ phải bấm). Hãy tự mở bảng Đúc lại rồi bấm 'Test đọc'.")
            return
        self.sync_ui_to_config()
        if not self.config.cap_tb_point and not self.config.truyen_ky_point and not self.config.duc_lai_point:
            messagebox.showwarning(
                "Chưa lưu tọa độ",
                "Hãy chọn ít nhất 3 điểm: 'Cấp T.Bị', 'Truyền Kỳ', 'Đúc lại TK' trước khi bấm Test.",
            )
            return
        if self.config.no_mouse_mode:
            def open_forge() -> None:
                if self._ensure_forge_open(snap=False):
                    self._log_from_thread("[Test mở Đúc lại ngầm] Đã gửi xong chuỗi click; hãy xem bảng Đúc lại trong game.")

            # Căn cửa sổ trước khi mở WGC: WGC dừng nếu cửa sổ đổi vị trí sau đó.
            self._start_no_mouse_test("[Test mở Đúc lại ngầm]", open_forge, snap_first=self.config.auto_open_forge)
            return
        self.root.iconify()

        def worker() -> None:
            self._stop_event.clear()
            time.sleep(0.25)
            bring_window_to_front(self._find_game_hwnd())
            time.sleep(0.25)
            self._ensure_forge_open()
            self.root.after(0, lambda: (self.root.deiconify(), self._log("Đã test xong chuỗi mở Đúc lại Truyền Kỳ.")))

        threading.Thread(target=worker, daemon=True).start()

    @staticmethod
    def _count_text_bands(row_counts: np.ndarray) -> int:
        """Đếm số dòng chữ rời nhau theo chiều dọc (để phân biệt chữ OPT với icon tròn)."""
        in_band = False
        bands = 0
        for v in row_counts:
            if v >= 3:
                if not in_band:
                    bands += 1
                    in_band = True
            else:
                in_band = False
        return bands

    @classmethod
    def _crop_green_opt_panel1(cls, raw_img: Image.Image) -> Tuple[Image.Image, bool]:
        """
        Lọc RIÊNG vùng dòng OPT xanh lá ở bảng trái (Panel 1) của tooltip Tứ Linh:
        - Xóa pixel xanh dương (Thể Phách + 142, Căn Cốt + 142, Toàn bộ điểm tư chất + 71)
        - Tách các cụm xanh lá theo khoảng trống ngang >= 26px, chọn cụm bên trái nhất có dạng nhiều dòng chữ
          (loại bỏ icon nhẫn xanh và loại bỏ bảng 'Thuộc tính bộ' bên phải).
        Trả về (cropped_img, found_tooltip_green).
        """
        arr = np.array(raw_img.convert("RGB"))
        if arr.ndim != 3 or arr.shape[0] < 16 or arr.shape[1] < 24:
            return raw_img, False
        r = arr[:, :, 0].astype(np.int16)
        g = arr[:, :, 1].astype(np.int16)
        b = arr[:, :, 2].astype(np.int16)

        # Xóa chữ xanh dương / tím cố định để chỉ còn OPT xanh lá (dùng xác nhận tooltip trên màn hình)
        blue_mask = (b - g) >= 10
        clean = arr.copy()
        clean[blue_mask] = 0

        # Tìm chữ xanh lá sáng (OPT tẩy luyện)
        green_mask = (g >= 88) & ((g - r) >= 28) & ((g - b) >= 28)
        col_counts = green_mask.sum(axis=0)
        xs = np.where(col_counts >= 2)[0]
        if xs.size == 0:
            return Image.fromarray(clean), False

        # Tách thành các cụm ngang cách nhau bởi khoảng trống >= 26px
        clusters: List[Tuple[int, int]] = []
        c_start = int(xs[0])
        zero_run = 0
        last_non_zero = c_start
        for x in range(c_start, int(xs[-1]) + 1):
            if col_counts[x] >= 2:
                if zero_run >= 26:
                    clusters.append((c_start, last_non_zero + 1))
                    c_start = x
                zero_run = 0
                last_non_zero = x
            else:
                zero_run += 1
        clusters.append((c_start, last_non_zero + 1))

        chosen: Optional[Tuple[int, int, int, int]] = None
        h, w = clean.shape[:2]
        for cx1, cx2 in clusters:
            if (cx2 - cx1) < 42:
                continue
            sub_g = green_mask[:, cx1:cx2]
            rc = sub_g.sum(axis=1)
            ys = np.where(rc >= 3)[0]
            if ys.size == 0:
                continue
            # Tách theo chiều dọc (khoảng trống >= 28px) để lấy riêng khối 5 dòng OPT xanh, bỏ icon nhẫn & ngọc khảm
            v_clusters: List[Tuple[int, int, int]] = []
            vs = int(ys[0])
            last_y = vs
            z_run = 0
            for y in range(vs, int(ys[-1]) + 1):
                if rc[y] >= 3:
                    if z_run >= 28:
                        v_clusters.append((vs, last_y + 1, cls._count_text_bands(rc[vs : last_y + 1])))
                        vs = y
                    z_run = 0
                    last_y = y
                else:
                    z_run += 1
            v_clusters.append((vs, last_y + 1, cls._count_text_bands(rc[vs : last_y + 1])))
            # Chọn khối dọc có nhiều dòng chữ nhất (>= 2 dòng)
            best_v = max(v_clusters, key=lambda t: (t[2], t[1] - t[0]))
            if best_v[2] >= 2:
                chosen = (cx1, best_v[0], cx2, best_v[1])
                break

        if chosen is None:
            return Image.fromarray(clean), False

        cx1, cy1, cx2, cy2 = chosen
        y1 = max(0, cy1 - 8)
        y2 = min(h, cy2 + 8)
        x1 = max(0, cx1 - 8)
        x2 = min(w, cx2 + 8)
        return Image.fromarray(clean[y1:y2, x1:x2]), True

    @staticmethod
    def _filter_set_bonus_lines(lines: List[str]) -> List[str]:
        """Lọc dự phòng các dòng tiêu đề/set bonus nếu lọt vào vùng quét."""
        out: List[str] = []
        for ln in lines:
            norm = normalize_text(ln, ignore_diacritics=True)
            if any(
                k in norm
                for k in (
                    "thuoc tinh bo",
                    "thuoc tinh trang phuc",
                    "bo truyen ky",
                    "2 gioi chi",
                    "2 ho phu",
                    "trang bi 4",
                )
            ):
                continue
            out.append(ln)
        return out

    def _scan_region_problem(self, hwnd) -> str:
        """Vùng OPT vẽ tay khi khung game cỡ khác: không tự đoán. Vùng lưu từ bản cũ chưa có kích thước thì dùng như cũ."""
        size, client = self.config.scan_region_client, get_physical_client_rect(hwnd) if hwnd else None
        if self.config.scan_region is None or size is None or not client or tuple(size) == tuple(client[2:]):
            return ""
        return size_changed("Vùng OPT Tứ Linh", size, client[2:])

    def _resolve_scan_region(self, slot_point: Optional[Tuple[int, int]]) -> Optional[Tuple[int, int, int, int]]:
        if self.config.scan_region is not None:
            return self._reg(self.config.scan_region)
        if slot_point is None:
            return None
        v_left, v_top, v_width, v_height = get_virtual_screen_rect()
        hx, hy = self._pt(slot_point)
        sx, sy = get_game_scale_factors(self._find_game_hwnd())
        rx = max(v_left, int(round(hx + 24 * sx)))
        ry = max(v_top, int(round(hy - 220 * sy)))
        rw = min(int(round(400 * sx)), v_left + v_width - rx)
        rh = min(int(round(460 * sy)), v_top + v_height - ry)
        return (int(rx), int(ry), max(60, int(rw)), max(60, int(rh)))

    def _scan_item_tooltip(
        self,
        prof: TuLinhItemProfile,
        do_hover: bool = True,
        previous_key: Optional[str] = None,
    ) -> Tuple[List[str], Image.Image, float]:
        """Rê vào ô món Tứ Linh và đọc OPT xanh bằng Frida (không OCR). Không chắc thì ValueError để dừng."""
        return self._scan_item_frida(prof, previous_key=previous_key)

    def _frida_reader(self) -> FridaTabReader:
        if self._frida is None:
            samples = (lambda: LOGS_DIR / f"frida_mau_{datetime.date.today():%Y-%m-%d}.jsonl") if SCAN_ONLY_FORCED else None
            self._frida = FridaTabReader("Tứ Linh", self._log_from_thread, samples_path=samples)
        return self._frida

    def _scan_item_frida(self, prof: TuLinhItemProfile, *,
                         previous_key: Optional[str]) -> Tuple[List[str], Image.Image, float]:
        """Rê vào ô món và đọc OPT xanh bằng Frida. Không OCR. Thiếu/cũ/sai PID/mất hook → ValueError (dừng)."""
        if prof.slot_point is None:
            raise ValueError(f"[Frida Tứ Linh] Chưa chọn ô món '{self._active_item_name()}': Frida cần rê vào ô món để "
                             "game dựng lại tooltip. Bấm 'Chọn ô món'. Đã dừng, không bấm Rèn lại.")
        reg = self._resolve_scan_region(prof.slot_point)
        hwnd = self._find_game_hwnd()
        region_problem = self._scan_region_problem(hwnd)
        if not hwnd:
            raise ValueError("[Frida Tứ Linh] Không thấy cửa sổ game đang chọn. Đã dừng.")
        reader = self._frida_reader()
        try:
            reader.ensure(hwnd)
        except Exception as exc:
            raise ValueError(f"[Frida Tứ Linh] Frida không gắn được vào game: {exc}. Đã dừng, không bấm Rèn lại. "
                             "Chạy tool bằng quyền Admin; nếu báo thiếu bộ nhớ thì khởi động lại game.") from exc
        if self._cursorless is not None and self._wait_real_cursor_off_game():
            return [], Image.new("RGB", (60, 40), (15, 23, 42)), 0.0
        hx, hy = self._pt(prof.slot_point)

        def hover() -> None:
            self._move(hx + 3, hy)
            time.sleep(0.04)
            self._move(hx, hy)

        def neutral() -> None:
            rest = self._rest_point()
            if rest is not None:
                self._move(*rest)

        client = self._game_client or get_physical_client_rect(hwnd)

        def panel_image(panel):
            x, y, w, h = panel.crop(client[:2], client[2:])
            if min(w, h) < 20:
                return False, None
            bounds = (client[0] + x, client[1] + y, w, h)
            image = scale_image(self._capture(bounds), self._tooltip_scale(bounds))
            return filter_green_text(image)[1] > 0, image

        def shows_tooltip():
            if region_problem:
                return False, None
            if reg is None:
                return True, Image.new("RGB", (60, 40), (15, 23, 42))
            image = scale_image(self._capture(reg), self._tooltip_scale(reg))
            crop, found_green = self._crop_green_opt_panel1(image)
            return found_green, crop

        # Rê ảo: chuột thật ở ngoài game (đã chờ ở trên) hoặc đứng yên. Chuột thật: người dùng chưa kéo khỏi ô món.
        guard = RealCursorGuard(hwnd, STILL if self._cursorless is not None else OWNED, target=(hx, hy),
                                log=self._log_from_thread)
        t0 = time.perf_counter()
        read = reader.read(hwnd, hover, wait=self._stop_event.wait,
                           parse=lambda records: parse_latest(records, need_skill=False),
                           shows_tooltip=shows_tooltip, previous_key=previous_key, neutral=neutral, guard=guard,
                           min_opts=1,  # Món Tứ Linh có thể chỉ có một OPT xanh.
                           deadline_s=FRIDA_CHANGE_TIMEOUT_S if previous_key is not None else 0.0,
                           panel_image=panel_image if client else None)
        if read is None:
            return [], Image.new("RGB", (60, 40), (15, 23, 42)), 0.0
        self._last_read = read
        self._log_from_thread(describe_read(f"Tứ Linh {self._active_item_name()}", read))
        if read.problem or read.item is None:
            raise ValueError(f"[Frida Tứ Linh] {self._active_item_name()}: {read.problem}. "
                             "Đã dừng an toàn, không bấm Rèn lại."
                             + (f" Vùng dự phòng không dùng được: {region_problem}" if region_problem else ""))
        image = read.image if read.image is not None else Image.new("RGB", (60, 40), (15, 23, 42))
        self._last_frida_key = read.item.key
        return self._filter_set_bonus_lines(list(read.item.lines)), image, time.perf_counter() - t0

    def _tooltip_scale(self, reg: Tuple[int, int, int, int]) -> float:
        """Hệ số đưa ảnh tooltip về cỡ màn chính; ghi log DPI khi game sang màn khác hoặc vùng quét đổi."""
        hwnd = self._find_game_hwnd()
        scale = tooltip_scale(hwnd)
        note = (hwnd, scale, tuple(reg[2:]))
        if note != self._dpi_note:
            self._dpi_note = note
            self._log_from_thread(f"[Tứ Linh] {describe_game_dpi(hwnd, get_physical_client_rect(hwnd))} | "
                                  f"vùng quét {tuple(reg)} px, {describe_tooltip_image(reg[2:], scale)}.")
        return scale

    @staticmethod
    def _tooltip_diff(before: np.ndarray, image: Image.Image) -> float:
        now = np.array(image.convert("RGB"), dtype=np.int16)
        if now.shape != before.shape:
            return 255.0
        return float(np.mean(np.abs(now - before)))

    def _test_click(self) -> None:
        if SCAN_ONLY_FORCED:
            self._log("Bản QUÉT THỬ: không bấm Rèn lại thử (chỉ đọc). Dùng 'Test đọc' để đọc bằng Frida.")
            return
        self.sync_ui_to_config()
        if not self.config.click_point:
            messagebox.showwarning("Chưa chọn điểm", "Hãy chọn Nút Rèn lại trước.")
            return
        x, y = self.config.click_point
        if self.config.no_mouse_mode:
            def click() -> None:
                rx, ry = self._pt((x, y))
                self._click(rx, ry)
                self._log_from_thread(f"[Test Click ngầm] Đã gửi click nút Rèn lại tại ({rx}, {ry}) px. "
                                      "Hãy xem trong game OPT có đổi (đã rèn lại) không.")

            self._start_no_mouse_test("[Test Click ngầm]", click)
            return
        self.root.iconify()

        def worker() -> None:
            time.sleep(0.25)
            bring_window_to_front(self._find_game_hwnd())
            time.sleep(0.2)
            rx, ry = self._pt((x, y))
            click_at(rx, ry, mode="sendinput")
            self.root.after(0, lambda: (self.root.deiconify(), self._log(f"Đã test click nút Rèn lại tại ({rx}, {ry}).")))

        threading.Thread(target=worker, daemon=True).start()

    def _test_ocr(self, pick_region: bool = False) -> None:
        self.sync_ui_to_config()
        prof = self.config.current_profile()
        if not self.config.scan_region and prof.slot_point is None:
            messagebox.showwarning(
                "Chưa chọn vùng hoặc ô món",
                "Hãy chọn 'Chọn ô món' cho món đang chọn hoặc chọn 'Vùng quét Tooltip' trước.",
            )
            return
        no_mouse = self.config.no_mouse_mode

        def pick() -> None:
            shot = error = None
            try:
                shot = self._capture_for_region(prof)
            except Exception as exc:
                error = str(exc)

            def opened() -> None:
                if not no_mouse:
                    self.root.deiconify()
                if shot is not None:
                    self._open_region_picker(*shot)
                elif error:
                    self._log(f"[Vẽ vùng OPT] {error}")
                    messagebox.showwarning("Chưa vẽ được vùng OPT", error)
            self.root.after(0, opened)

        def scan() -> None:
            if pick_region:
                return pick()
            try:
                lines, shown_img, elapsed = self._scan_item_tooltip(prof, do_hover=True)
            except ValueError as exc:
                def failed(err=str(exc)) -> None:
                    if not no_mouse:
                        self.root.deiconify()
                    self._log(f"[Test đọc {self._active_item_name()}] {err}")
                self.root.after(0, failed)
                return
            ev = evaluate_ocr_lines(
                lines, prof.rules, prof.min_matched_rules, ignore_diacritics=self.config.ignore_diacritics
            )
            tag = "Test đọc rê ảo" if no_mouse else "Test đọc"

            def done() -> None:
                if not no_mouse:
                    self.root.deiconify()
                self._update_preview(shown_img, ev, elapsed)
                verdict = "DỰ KIẾN DỪNG (đạt)" if ev.is_match else "DỰ KIẾN Rèn tiếp (chưa đạt)"
                source = "Frida"
                self._log(f"[{tag} {self._active_item_name()} {source} {elapsed:.2f}s] {verdict}: {ev.summary} | "
                          + " ; ".join(lines))

            self.root.after(0, done)

        if no_mouse:
            self._start_no_mouse_test("[Test đọc rê ảo]", scan)
            return
        self.root.iconify()

        def worker() -> None:
            self._stop_event.clear()
            time.sleep(0.25)
            bring_window_to_front(self._find_game_hwnd())
            time.sleep(0.25)
            scan()

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- Không chiếm chuột (rê ảo + click ngầm + WGC) ----------------

    @staticmethod
    def _check_game_window(hwnd) -> None:
        if not hwnd or not win32gui.IsWindow(hwnd):
            raise ValueError(f"Mất cửa sổ game (HWND={hwnd}). Đã dừng; hãy mở lại game rồi chạy lại.")
        if win32gui.IsIconic(hwnd):
            raise ValueError(
                f"Game HWND={hwnd} đang bị thu nhỏ (minimize). Chế độ Không chiếm chuột không tự mở lại cửa sổ: "
                "hãy mở lại game (không cần để ở tiền cảnh) rồi chạy lại."
            )

    def _log_from_thread(self, msg: str) -> None:
        try:
            self.root.after(0, self._log, msg)
        except (RuntimeError, tk.TclError):
            write_log("tu-linh", msg)

    def _virtual_hook(self) -> VirtualHoverHook:
        if self._hook is None:
            self._hook = VirtualHoverHook(self._log_from_thread, sessions=SHARED)
        return self._hook

    @contextmanager
    def _cursorless_session(self, label: str, *, verbose: bool = False):
        """Gắn hook + mở WGC trên luồng worker hiện tại (dùng chung khóa với Túi B); luôn gỡ hook khi thoát."""
        problem = frida_problem() or wgc_problem()
        if problem:
            raise ValueError(f"{label} Chưa dùng được chế độ Không chiếm chuột: {problem}")
        hwnd = self._find_game_hwnd()
        self._check_game_window(hwnd)
        client = get_physical_client_rect(hwnd)
        if not client:
            raise ValueError("Không đọc được vùng client game. Hãy mở cửa sổ game và thử lại.")
        # Chỉ phiên ĐÃ lấy được khóa mới được đặt/xóa trạng thái. Trước đây finally bọc cả bước xin khóa nên lần bấm
        # Test thứ hai (bị từ chối vì đang có phiên) xóa luôn WGC của phiên đang chạy (log 22/12 11:10:14).
        with cursorless_session(self._virtual_hook(), hwnd, client, self._log_from_thread, label,
                                open_wgc_window, verbose=verbose) as (cursorless, wgc):
            self._cursorless, self._wgc, self._game_client = cursorless, wgc, client
            try:
                yield cursorless
            finally:
                self._cursorless = None
                self._wgc = None
                self._game_client = None

    def _grab_wgc(self, reg: Tuple[int, int, int, int]) -> Image.Image:
        bounds = tuple(int(v) for v in reg)
        for attempt in (1, 2):
            try:
                return self._wgc.grab(bounds, self._stop_event)
            except WgcCaptureError as exc:
                if self._stop_event.is_set():
                    raise
                self._check_game_window(self._cursorless.hwnd)
                # Game có thể chậm một frame; lỗi khác (đổi vị trí, đóng, vùng ngoài client) thì dừng ngay.
                if attempt == 2 or "hết thời gian" not in str(exc):
                    raise ValueError(f"Chụp WGC vùng {bounds} lỗi: {exc} Đã dừng để không đọc nhầm.") from exc
        raise AssertionError("unreachable")

    def _capture(self, reg: Tuple[int, int, int, int]) -> Image.Image:
        if self._cursorless is not None:
            # WGC chỉ cắt được trong client game: vùng tự tính cạnh ô món có thể lòi ra ngoài.
            cx, cy, cw, ch = self._game_client
            x1, y1 = max(reg[0], cx), max(reg[1], cy)
            x2, y2 = min(reg[0] + reg[2], cx + cw), min(reg[1] + reg[3], cy + ch)
            if x2 - x1 < 20 or y2 - y1 < 20:
                raise ValueError(f"Vùng quét tooltip {tuple(reg)} px nằm ngoài client game {self._game_client}. "
                                 "Hãy chọn lại 'Vùng quét Tooltip' hoặc ô món.")
            return self._grab_wgc((x1, y1, x2 - x1, y2 - y1))
        if self.config.no_mouse_mode:
            # Không bao giờ chụp màn hình thay thế: cửa sổ khác có thể đang đè lên game.
            raise ValueError("Chế độ Không chiếm chuột chỉ chụp bằng WGC trong lúc chạy hoặc khi bấm nút Test.")
        return self.ocr.capture_region(reg)

    def _bot_mouse_at(self, x: int, y: int) -> None:
        self._expected_mouse_pos = (int(x), int(y))
        self._last_bot_move_ts = time.perf_counter()

    def _move(self, x: int, y: int) -> None:
        if self._cursorless is not None:
            self._cursorless.move((x, y))
            return
        move_to(x, y)
        self._bot_mouse_at(x, y)

    def _click(self, x: int, y: int) -> None:
        if self._cursorless is not None:
            self._cursorless.click((x, y))
            return
        click_at(x, y, mode="sendinput")
        self._bot_mouse_at(x, y)

    def _right_click(self, x: int, y: int) -> None:
        if self._cursorless is not None:
            self._cursorless.right_click((x, y))
            return
        move_to(x, y)
        time.sleep(0.04)
        right_click()
        self._bot_mouse_at(x, y)

    def _drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        if self._cursorless is not None:
            self._cursorless.drag((x1, y1), (x2, y2), steps=12, hold=0.06)
            return
        drag_and_drop(x1, y1, x2, y2, steps=12, hold_sec=0.06)
        self._bot_mouse_at(x2, y2)

    def _press(self, vk: int) -> None:
        if self._cursorless is not None:
            self._cursorless.key(vk, self._focus_point())
            return
        press_vk(vk)

    def _focus_point(self) -> Tuple[int, int]:
        last = self._cursorless.last_point if self._cursorless is not None else None
        if last is not None:
            return last
        cx, cy, cw, ch = self._game_client
        return cx + cw // 2, cy + ch // 2

    def _rest_point(self) -> Optional[Tuple[int, int]]:
        """Chỗ để chuột ảo đứng khi chụp ảnh nền: nút Rèn lại, nơi chuột thật vẫn đứng giữa hai lần tẩy."""
        return self._pt(self.config.click_point) if self.config.click_point else None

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
        """Chờ chuột thật rời cửa sổ game trước khi rê/đọc/bấm Rèn lại. Trả True nếu bị dừng."""
        if not self._real_cursor_on_game():
            return False
        self._log_from_thread(f"⏸ {LOG_PREFIX} Chuột thật đang nằm trên cửa sổ game: game nhận cả chuột thật nên "
                              "tool tạm không rê/đọc/bấm Rèn lại. Hãy đưa chuột ra ngoài cửa sổ game.")
        while self._real_cursor_on_game():
            if self._stop_event.wait(0.2):
                return True
        self._log_from_thread(f"▶ {LOG_PREFIX} Chuột thật đã rời cửa sổ game, tẩy tiếp.")
        return False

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
            messagebox.showwarning(NO_MOUSE_LABEL, "Hãy dừng tẩy Tứ Linh trước khi đổi chế độ.", parent=self.root)
            return
        if wanted and not self.config.no_mouse_mode and not self._confirm_no_mouse():
            self.var_no_mouse.set(False)
            self._apply_no_mouse_ui()
            return
        self._apply_no_mouse_ui()
        self.sync_ui_to_config()
        if wanted:
            self._log(f"Đã bật {NO_MOUSE_LABEL}: bỏ 'Tự nhường chuột', không cần game ở tiền cảnh. "
                      "Hãy thử lần lượt: Test đọc → Test mở Đúc lại → Test Click.")
        else:
            self._log(f"Đã tắt {NO_MOUSE_LABEL}; quay về cách chạy cũ.")

    def _apply_no_mouse_ui(self) -> None:
        self.chk_yield.state(["disabled"] if self.var_no_mouse.get() else ["!disabled"])

    def _start_no_mouse_test(self, label: str, body: Callable[[], None], *, snap_first: bool = False) -> None:
        """Chạy một bước thử trong phiên hook + WGC riêng; không cần game ở tiền cảnh, không ẩn tool."""
        if self._running:
            messagebox.showwarning(NO_MOUSE_LABEL, "Hãy dừng tẩy Tứ Linh trước khi bấm nút Test.", parent=self.root)
            return
        if SESSION_LOCK.locked():
            # Đang có phiên Test/chạy khác: từ chối ngay, không xóa cờ dừng hay trạng thái của phiên đó.
            self._log(f"⚠ {label} Đang có một phiên Không chiếm chuột khác chạy; đợi nó xong rồi bấm lại.")
            return
        if not self._confirm_no_mouse():
            return
        self._stop_event.clear()
        self._log(f"{label} Bắt đầu (không chiếm chuột, game không cần ở tiền cảnh)...")

        def worker() -> None:
            try:
                enable_thread_dpi_awareness()
                if snap_first and self._snap_game():
                    return
                with self._cursorless_session(label, verbose=True):
                    body()
            except Exception as exc:
                self._log_from_thread(f"⚠ {label} {exc}")

        threading.Thread(target=worker, daemon=True).start()

    # ---------------- Auto-Yield & Auto Loop ----------------

    def _yield_if_user_active(self) -> bool:
        if self._cursorless is not None or self.config.no_mouse_mode:
            return False  # Không chiếm chuột: chuột thật là của người dùng, không cần nhường.
        if not self.config.yield_to_user_mouse or self._expected_mouse_pos is None:
            return False
        if time.perf_counter() - self._last_bot_move_ts < 0.04:
            return False
        try:
            cx, cy = win32api.GetCursorPos()
            ex, ey = self._expected_mouse_pos
            if abs(cx - ex) <= 18 and abs(cy - ey) <= 18:
                return False
        except Exception:
            return False

        idle_sec = self.config.yield_idle_sec
        self.root.after(0, lambda s=idle_sec: self.lbl_status.configure(text=f"⏸ ĐANG NHƯỜNG CHUỘT... ({s:g}s rảnh chạy tiếp)", foreground="#d97706"))
        last_x, last_y = cx, cy
        last_act = time.perf_counter()
        while not self._stop_event.is_set():
            if self._stop_event.wait(0.12):
                return True
            try:
                nx, ny = win32api.GetCursorPos()
                down = (win32api.GetAsyncKeyState(0x01) < 0) or (win32api.GetAsyncKeyState(0x02) < 0)
            except Exception:
                nx, ny, down = last_x, last_y, False
            if abs(nx - last_x) > 3 or abs(ny - last_y) > 3 or down:
                last_x, last_y = nx, ny
                last_act = time.perf_counter()
            elif time.perf_counter() - last_act >= idle_sec:
                break
        if not self._stop_event.is_set():
            self._expected_mouse_pos = None
            bring_window_to_front(self._find_game_hwnd())
            if self._stop_event.wait(0.25):
                return True
            self.root.after(0, lambda nm=self._active_item_name(): self.lbl_status.configure(text=f"ĐANG TẨY {nm.upper()}... (F6/ESC dừng)", foreground="#15803d"))
        return True

    @staticmethod
    def may_start() -> bool:
        """App thay bằng hàm của mình: đang đo máy thì False."""
        return True

    def start_auto(self) -> None:
        if SCAN_ONLY_FORCED:
            self._log("Bản QUÉT THỬ: không chạy Rèn lại (chỉ đọc). Chọn món rồi bấm 'Test đọc' để đọc bằng Frida "
                      "và xem kết luận dự kiến.")
            return
        if self._running or not self.may_start():
            return
        self.sync_ui_to_config()
        c = self.config
        prof = c.current_profile()
        if not c.click_point:
            messagebox.showwarning("Thiếu cấu hình", "Vui lòng chọn Nút Rèn lại trước.")
            return
        if not c.scan_region and prof.slot_point is None:
            messagebox.showwarning(
                "Thiếu cấu hình",
                "Vui lòng chọn 'Chọn ô món' cho món Tứ Linh (hoặc chọn Vùng quét Tooltip) trước.",
            )
            return
        if not any(r.enabled for r in prof.rules):
            messagebox.showwarning("Thiếu điều kiện", f"Vui lòng bật ít nhất 1 dòng OPT cho {self._active_item_name()}.")
            return
        if c.no_mouse_mode and (problem := frida_problem() or wgc_problem()):
            self._log(f"{LOG_PREFIX} Không chạy: {problem}")
            messagebox.showerror("Chưa dùng được chế độ Không chiếm chuột", problem)
            return
        if not self._find_game_hwnd():
            target = getattr(self, "game_target", None)
            where = target.describe() if target is not None else "xajh.exe"
            messagebox.showwarning("Không thấy game", f"Không thấy cửa sổ game ({where}). Hãy mở game hoặc chọn lại "
                                                      "ở nút 🎮 trên cùng.")
            return

        if self._on_before_start:
            self._on_before_start()

        self._running = True
        self._stop_event.clear()
        self._click_count = 0
        self._expected_mouse_pos = None
        self.btn_start.configure(state=tk.DISABLED)
        self.btn_stop.configure(state=tk.NORMAL, bg="#c62f37")
        item_name = self._active_item_name()
        self.lbl_status.configure(text=f"ĐANG TẨY {item_name.upper()}... (F6/ESC dừng)", foreground="#15803d")
        if c.no_mouse_mode:
            self._log(f"=== BẮT ĐẦU TẨY LUYỆN: {item_name}, {NO_MOUSE_LABEL} ===")
        else:
            self._log(f"=== BẮT ĐẦU TẨY LUYỆN: {item_name} ===")
            self.root.iconify()
            bring_window_to_front(self._find_game_hwnd())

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

    def _select_item_slot(self, pt: Tuple[int, int]) -> None:
        """Click trái (hoặc phải nếu bật) vào ô trang bị Tứ Linh để đưa vào ô Đúc lại."""
        rx, ry = self._pt(pt)
        if self.config.select_item_right_click:
            self._right_click(rx, ry)
        else:
            self._click(rx, ry)

    def _auto_loop(self) -> None:
        session = ExitStack()
        try:
            enable_thread_dpi_awareness()
            c = self.config
            assert c.click_point is not None
            no_mouse = c.no_mouse_mode

            if no_mouse:
                # Không đưa game lên trước. Căn cửa sổ trước khi mở WGC vì WGC dừng nếu cửa sổ đổi chỗ sau đó.
                if c.auto_open_forge and self._snap_game():
                    return
                session.enter_context(self._cursorless_session("[Tứ Linh]"))
            else:
                if self._stop_event.wait(0.22):
                    return
                bring_window_to_front(self._find_game_hwnd())
                if self._stop_event.wait(0.18):
                    return

            # Bước 0: Kiểm tra Túi B -> Cấp T.Bị -> Truyền Kỳ -> Đúc lại Truyền Kỳ
            if not self._ensure_forge_open(snap=not no_mouse):
                return

            # Xây dựng danh sách các món cần tẩy (bắt đầu từ món đang chọn)
            all_keys = [k for k, _ in TU_LINH_ITEMS]
            start_idx = all_keys.index(c.active_item) if c.active_item in all_keys else 0
            if c.auto_next_item:
                queue_keys = [k for k in all_keys[start_idx:] if c.profiles[k].enabled]
                if not queue_keys:
                    queue_keys = [c.active_item]
            else:
                queue_keys = [c.active_item]

            for q_pos, item_key in enumerate(queue_keys):
                if self._stop_event.is_set():
                    return

                c.active_item = item_key
                prof = c.current_profile()
                item_name = self._active_item_name()

                def ui_switch(k=item_key, nm=item_name, p=prof) -> None:
                    self.var_active_item.set(k)
                    self.var_min_matched.set(p.min_matched_rules)
                    self._refresh_profile_header()
                    self._refresh_rules_tree()
                    self.lbl_status.configure(text=f"ĐANG TẨY {nm.upper()}... (F6/ESC dừng)", foreground="#15803d")

                self.root.after(0, ui_switch)

                # Chọn món Tứ Linh đưa vào ô Đúc lại Truyền Kỳ
                if prof.slot_point is not None:
                    self.root.after(0, lambda nm=item_name: self._log(f"➡ Chọn món đưa vào Đúc lại: {nm}..."))
                    self._select_item_slot(prof.slot_point)
                    if self._stop_event.wait(0.35):
                        return
                elif q_pos > 0:
                    self.root.after(
                        0,
                        lambda nm=item_name: self.stop_auto(
                            f"Đã xong món trước nhưng '{nm}' chưa chọn tọa độ ô món nên không thể tự chuyển!"
                        ),
                    )
                    return

                # Kiểm tra OPT xanh hiện tại của món này trước khi bấm Rèn lại lần đầu
                self._last_frida_key = None
                lines, shown_img, elapsed = self._scan_item_tooltip(prof, do_hover=True)
                if self._stop_event.is_set():
                    return
                ev = evaluate_ocr_lines(lines, prof.rules, prof.min_matched_rules, ignore_diacritics=c.ignore_diacritics)
                self.root.after(0, lambda img=shown_img, r=ev, t=elapsed: self._update_preview(img, r, t))
                matched_this_item = ev.is_match
                last_read = self._reading_key(lines)
                same_reads = 0

                while not matched_this_item and not self._stop_event.is_set():
                    if self._yield_if_user_active():
                        continue
                    if c.max_clicks > 0 and self._click_count >= c.max_clicks:
                        self.root.after(0, lambda: self.stop_auto(f"Đã đạt giới hạn {c.max_clicks} lần bấm."))
                        return

                    # 1. Bấm nút Rèn lại
                    if no_mouse and self._wait_real_cursor_off_game():
                        return
                    self._frida_reader().mark(cursor_state(self._find_game_hwnd()))  # Từ đây mọi chuỗi ghi được đều có sau lần bấm này.
                    self._click(*self._pt(c.click_point))

                    if c.confirm_point:
                        if self._stop_event.wait(0.18):
                            return
                        self._click(*self._pt(c.confirm_point))

                    self._click_count += 1
                    cnt = self._click_count
                    if self._stop_event.wait(c.delay_after_click):
                        return

                    # 2. Trỏ chuột lại vào ô trang bị Tứ Linh để hiện tooltip & check OPT xanh
                    #    (Frida: phải là kết quả MỚI, khác lần đọc trước khi bấm; còn giống thì dừng, không bấm tiếp)
                    lines, shown_img, elapsed = self._scan_item_tooltip(prof, do_hover=True,
                                                                        previous_key=self._last_frida_key)
                    if self._stop_event.is_set():
                        return
                    ev = evaluate_ocr_lines(lines, prof.rules, prof.min_matched_rules, ignore_diacritics=c.ignore_diacritics)
                    self.root.after(
                        0,
                        lambda img=shown_img, r=ev, t=elapsed, n=cnt, nm=item_name: (
                            self._update_preview(img, r, t),
                            self._log(f"[{nm}] Lần #{n}: {r.summary}"),
                        ),
                    )

                    if ev.is_match:
                        matched_this_item = True
                        break

                    if no_mouse:
                        key = self._reading_key(lines)
                        same_reads = same_reads + 1 if key == last_read else 0
                        last_read = key
                        if same_reads >= NO_MOUSE_MAX_SAME_READS:
                            raise ValueError(
                                f"{LOG_PREFIX} Đã click ngầm Rèn lại {same_reads} lần liền mà OPT đọc được không đổi: "
                                "game có thể không nhận click ngầm (hoặc đang hiện hộp xác nhận/hết nguyên liệu). "
                                "Đã dừng; hãy xem trong game rồi bấm 'Test Click'."
                            )

                    if self._stop_event.wait(c.delay_between_loops):
                        return

                if matched_this_item:
                    has_more = (q_pos + 1) < len(queue_keys)
                    self._record_item_match(item_key, item_name, shown_img, ev, stop_after=not has_more)
                    if not has_more:
                        return
                    if self._stop_event.wait(0.5):
                        return
        except Exception as exc:
            err = str(exc)
            self.root.after(0, lambda: self.stop_auto(f"Lỗi: {err}"))
        finally:
            try:
                session.close()
            except Exception as exc:
                self._log_from_thread(f"{LOG_PREFIX} Lỗi khi đóng phiên hook/WGC: {exc}")

    @staticmethod
    def _reading_key(lines: List[str]) -> str:
        return "\n".join(normalize_text(ln, ignore_diacritics=True) for ln in lines)

    def _record_item_match(
        self,
        item_key: str,
        item_name: str,
        raw_img: Image.Image,
        ev: EvaluationResult,
        stop_after: bool = True,
    ) -> None:
        if self.config.save_match_screenshot:
            try:
                MATCHES_DIR.mkdir(parents=True, exist_ok=True)
                ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
                raw_img.save(MATCHES_DIR / f"tulinh_{item_key}_{ts}_lan{self._click_count}.png")
            except Exception:
                pass
        if self.config.beep_on_match:
            try:
                for freq in (880, 1175, 1568):
                    winsound.Beep(freq, 150)
            except Exception:
                pass

        if stop_after:
            def done() -> None:
                self._stop_event.set()
                self._running = False
                self.btn_start.configure(state=tk.NORMAL)
                self.btn_stop.configure(state=tk.DISABLED, bg="#eee8e9")
                self.lbl_status.configure(text=f"🎉 HOÀN THÀNH TỨ LINH! ({item_name}: {ev.summary})", foreground="#15803d")
                self._log(f"🎉 TRÚNG {item_name} Ở LẦN #{self._click_count}: {ev.summary} → ĐÃ XONG TẤT CẢ CÁC MÓN!")
                self.root.deiconify()

            self.root.after(0, done)
        else:
            self.root.after(
                0,
                lambda nm=item_name, n=self._click_count, s=ev.summary: self._log(
                    f"🎉 XONG {nm} ở lần #{n} ({s}) → Tự chuyển sang món Tứ Linh tiếp theo!"
                ),
            )

    # ---------------- UI Helpers ----------------

    def _update_preview(self, raw_img: Image.Image, ev: EvaluationResult, elapsed: float) -> None:
        max_w, max_h = 390, 130
        scale = min(max_w / max(1, raw_img.width), max_h / max(1, raw_img.height), 2.0)
        disp = raw_img.resize(
            (max(1, int(raw_img.width * scale)), max(1, int(raw_img.height * scale))),
            Image.Resampling.LANCZOS,
        )
        self._preview_photo = ImageTk.PhotoImage(disp)
        self.lbl_preview.configure(image=self._preview_photo, text="", height=0)

        self.txt_ocr.configure(state=tk.NORMAL)
        self.txt_ocr.delete("1.0", tk.END)
        for d in ev.line_details:
            if d.matched_rule is not None:
                val = f" [={d.detected_value:g}]" if d.detected_value is not None else ""
                self.txt_ocr.insert(tk.END, f"✔ {d.raw_line} -> '{d.matched_rule.name}'{val}\n", "match")
            else:
                self.txt_ocr.insert(tk.END, f"• {d.raw_line}\n", "normal")
        self.txt_ocr.configure(state=tk.DISABLED)
        self.lbl_stats.configure(text=f"Đang chọn: {self._active_item_name()}  |  Lần tẩy: {self._click_count}  |  Đọc (Frida): {elapsed:.2f}s")

    def _log(self, msg: str) -> None:
        write_log("tu-linh", msg)
        now = datetime.datetime.now().strftime("%H:%M:%S")
        self.txt_log.configure(state=tk.NORMAL)
        self.txt_log.insert(tk.END, f"[{now}] {msg}\n")
        self.txt_log.see(tk.END)
        self.txt_log.configure(state=tk.DISABLED)
