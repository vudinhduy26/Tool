from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from config import APP_DIR, StatRule


BAG_CONFIG_PATH = APP_DIR / "bag_config.json"
TEMPLATES_DIR = APP_DIR / "templates"
CLIENT_COORDINATES = "client_fraction_v1"
# Bản chạy thử (ChayThu_Frida.bat đặt TNGH_SCAN_ONLY=1): Túi B luôn chỉ quét, không tắt được trong giao diện.
SCAN_ONLY_FORCED = os.environ.get("TNGH_SCAN_ONLY") == "1"
# Bản thử F7 đặt TNGH_NO_BUY=1: không bao giờ bấm nút Mua thật, kể cả khi bật Tự mua trong giao diện.
NO_BUY_FORCED = os.environ.get("TNGH_NO_BUY") == "1"

POINT_LABELS = {
    "bag_title_target": "Tiêu đề Túi B",
    "shop_title_target": "Tiêu đề Shop J",
    "shop_tab_point": "Tab SET PHƯỢC HỒN",
    "sort_btn_point": "Nút Sắp xếp",
    "destroy_btn_point": "Nút Hủy",
    "destroy_confirm_point": "Nút Xác nhận hủy",
    "buy_qty_point": "Ô Số lượng",
    "buy_btn_point": "Nút Mua",
    "buy_confirm_point": "Nút Xác nhận mua",
}
REGION_LABELS = {
    "bag_grid_region": "Lưới Túi B",
    "keep_grid_region": "Lưới Túi Đế Vương",
    "tooltip_fixed_region": "Vùng Tooltip cố định",
}


# Khi tự tìm nút bằng Frida, các chỗ này lấy từ giao diện game nên không cần chọn tay và không kiểm vị trí đã lưu.
LOCATED_FIELDS = {"bag_grid_region", "sort_btn_point", "destroy_btn_point", "keep_grid_region", "buy_qty_point",
                  "buy_confirm_point"}


def placed(config, field_name: str) -> bool:
    """Tool biết chỗ này ở đâu: đã chọn tay, hoặc sẽ lấy từ game."""
    return (getattr(config, field_name) is not None
            or getattr(config, "frida_layout_mode", False) is True and field_name in LOCATED_FIELDS)


def to_client_coordinates(target, client):
    """Store physical selections as fractions of the measured client rectangle."""
    x, y, width, height = client
    dx, dy, *size = target
    offset = ((dx - x) / width, (dy - y) / height)
    return (*offset, size[0] / width, size[1] / height) if size else offset


def to_screen_pixels(target, client):
    """Convert both edges so adjacent regions round to the same physical pixel."""
    x, y, width, height = client
    dx, dy, *size = target
    left, top = round(x + dx * width), round(y + dy * height)
    if not size:
        return left, top
    return left, top, round(x + (dx + size[0]) * width) - left, round(y + (dy + size[1]) * height) - top


def pixel_region(target):
    return (*target, 1, 1) if len(target) == 2 else target


def contains_region(bounds, region):
    x, y, width, height = bounds
    left, top, w, h = region
    return x <= left < left + w <= x + width and y <= top < top + h <= y + height


def visible_on_monitors(region, monitors):
    """Allow adjacent monitors and reject gaps inside the virtual desktop bounds."""
    left, top, width, height = region
    right, bottom = left + width, top + height
    if width <= 0 or height <= 0:
        return False
    bands = sorted({top, bottom, *(edge for _, y, _, h in monitors
                                   for edge in (y, y + h) if top < edge < bottom)})
    for upper, lower in zip(bands, bands[1:]):
        end = left
        for x, y, w, h in sorted(monitors):
            if y <= upper and lower <= y + h and x <= end:
                end = max(end, x + w)
        if end < right:
            return False
    return True

ALL_12_SECTS = [
    "Hoa Sơn",
    "Thiếu Lâm",
    "Hành Sơn",
    "Võ Đang",
    "Nga My",
    "Hằng Sơn",
    "Nhật Nguyệt",
    "Ngũ Độc",
    "Tiêu Dao",
    "Đường Môn",
    "Độc Cô",
    "Cái Bang",
]


def default_sect_skills() -> dict[str, str]:
    """Kỹ năng dame chính mặc định cho từng môn phái (cách nhau bằng '|', để trống = lấy mọi kỹ năng của phái đó)."""
    d = {s: "" for s in ALL_12_SECTS}
    d["Hoa Sơn"] = "Hữu Phong"
    d["Thiếu Lâm"] = "Cuồng Phong"
    d["Hành Sơn"] = "Bát Phương"
    return d


def default_hoa_son_bag_rules() -> List[StatRule]:
    """Bộ 5 dòng lọc đồ Hoa Sơn: Lực Đạo, Ngoại Công, Giảm Kháng Thổ, Thể Phách, Hữu Phong | Cuồng Phong +3."""
    return [
        StatRule(name="Lực Đạo", min_value=None, required=False, enabled=True),
        StatRule(name="Ngoại Công", min_value=None, required=False, enabled=True),
        StatRule(name="Giảm Kháng Thổ", min_value=None, required=False, enabled=True),
        StatRule(name="Thể Phách", min_value=None, required=False, enabled=True),
        StatRule(name="Hữu Phong | Cuồng Phong", min_value=3, required=False, enabled=True),
    ]


def _size(value) -> Optional[Tuple[int, int]]:
    return (int(value[0]), int(value[1])) if isinstance(value, list) and len(value) == 2 else None


@dataclass
class ShopItemTarget:
    name: str
    point: Tuple[float, float]
    slot: Optional[int] = None  # Nút Mua 1..10 của Shop J, chỉ dùng khi tự tìm khung bằng Frida
    picked: Optional[Tuple[int, int]] = None  # Như BagFilterConfig.picked_sizes.

    @classmethod
    def from_dict(cls, data: dict) -> Optional["ShopItemTarget"]:
        pt = data.get("point")
        if isinstance(pt, list) and len(pt) == 2:
            slot = data.get("slot")
            return cls(name=str(data.get("name", "Món đồ")).strip() or "Món đồ", point=(float(pt[0]), float(pt[1])),
                       slot=slot if type(slot) is int and 1 <= slot <= 10 else None, picked=_size(data.get("picked")))
        return None


@dataclass
class BagFilterConfig:
    coordinate_space: str = CLIENT_COORDINATES
    # Tự động kiểm tra mở (phím B / J) & kéo Túi B + Thương Thành J về vị trí cố định khi bắt đầu
    auto_arrange_windows: bool = True
    bag_title_target: Optional[Tuple[float, float]] = None   # Tâm thanh tiêu đề 'Túi' tại vị trí chuẩn
    shop_title_target: Optional[Tuple[float, float]] = None  # Tâm thanh tiêu đề '商城' tại vị trí chuẩn
    shop_tab_point: Optional[Tuple[float, float]] = None     # (Tùy chọn) Tọa độ tab SET PHƯỢC HỒN sau khi mở J

    # Lưới Túi B (vùng chứa các ô vật phẩm cần quét - mặc định 7 hàng x 5 cột = 35 ô)
    bag_grid_region: Optional[Tuple[float, float, float, float]] = None  # (x, y, w, h)
    bag_rows: int = 7
    bag_cols: int = 5

    # Xử lý túi nhiều hơn 35 ô (130 ô): Sắp xếp dồn đồ lên đầu hoặc Lăn chuột
    page_mode: str = "sort"  # "sort" | "scroll" | "none"
    sort_btn_point: Optional[Tuple[float, float]] = None
    scroll_notches: int = 7
    scroll_pages: int = 4

    # Tooltip OCR (mặc định 240x460 chỉ lấy đúng khung 1 của vật phẩm, tránh dính khung Thuộc tính bộ bên cạnh)
    tooltip_mode: str = "right"  # "left" | "right" | "fixed"
    tooltip_width: int = 240
    tooltip_height: int = 460
    tooltip_fixed_region: Optional[Tuple[float, float, float, float]] = None
    tooltip_fixed_client: Optional[Tuple[int, int]] = None  # Kích thước khung game lúc vẽ vùng cố định.

    # Hủy đồ rác
    destroy_btn_point: Optional[Tuple[float, float]] = None
    destroy_order: str = "btn_then_item"  # "btn_then_item" | "item_then_btn"
    destroy_confirm_point: Optional[Tuple[float, float]] = None
    destroy_press_enter: bool = True

    # Cất đồ ngon sang Túi Đế Vương (mặc định 4 hàng x 5 cột = 20 ô hiển thị)
    keep_grid_region: Optional[Tuple[float, float, float, float]] = None  # (x, y, w, h)
    keep_rows: int = 4
    keep_cols: int = 5
    keep_move_mode: str = "drag"  # "drag" | "click" | "leave"
    keep_next_index: int = 0

    # Tự động mua đợt mới trên Thương Thành (hỗ trợ hàng đợi nhiều món để treo qua đêm)
    auto_buy_enabled: bool = True
    buy_toggle_j: bool = False
    buy_qty_point: Optional[Tuple[float, float]] = None
    buy_qty_value: int = 100
    buy_btn_point: Optional[Tuple[float, float]] = None
    buy_confirm_point: Optional[Tuple[float, float]] = None
    shop_items: List[ShopItemTarget] = field(default_factory=list)
    target_good_per_item: int = 0  # 0 = lấy tất cả đồ ngon không dừng/chuyển sớm; >=1 = đủ N món ngon thì chuyển món tiếp theo
    current_shop_index: int = 0
    buy_wait_sec: float = 1.5
    max_batches: int = 0  # 0 = không giới hạn

    # Tự nhường chuột khi người dùng di chuyển chuột làm việc (rất tiện cho 2 màn hình)
    yield_to_user_mouse: bool = True
    yield_idle_sec: float = 3.0

    # Chế độ chạy ngầm (mặc định tắt vì TNGH cần chuột thật để hiện tooltip)
    background_mode: bool = False
    # Không chiếm chuột: rê ảo bằng hook + click/phím ngầm + chụp WGC (thử nghiệm, mặc định tắt)
    no_mouse_mode: bool = False
    # Cách gửi click ngầm đã ăn trong game ('activate', 'send', 'plain'); 'Test click ngầm Sắp xếp' tự dò và lưu.
    no_mouse_click_style: str = "plain"
    # 2: cách click đã được người dùng chọn/xác nhận. Không có (cấu hình cũ) thì dùng 'plain', cách đã chạy trong game
    # 21/12; 'activate' trong cấu hình cũ chỉ là mặc định tự lưu chưa từng xác nhận.
    no_mouse_click_style_version: int = 2
    target_window_title: str = ""

    # Tốc độ & OCR (tối ưu tốc độ cao: ~0.22s/OCR + bỏ qua ô trống tức thì)
    hover_delay: float = 0.35
    action_delay: float = 0.12
    # Hủy theo tín hiệu game (fast_destroy.py). Tắt = tốc độ cũ, chờ cố định theo action_delay.
    fast_destroy: bool = True
    # Lọc loạt (loc_loat.py, đang thử nên mặc định tắt): đọc OPT cả lưới từ bộ nhớ rồi mới cất và hủy. Cần fast_destroy.
    batch_filter: bool = False
    upscale_factor: float = 1.8
    invert_image: bool = True
    fast_skill_first: bool = True
    # Đọc tooltip Túi B bằng hook Frida chỉ đọc (mặc định). F7 KHÔNG dùng OCR thay thế: Frida lỗi/không chắc thì dừng.
    # Tắt = đọc bằng OCR như bản cũ (chủ tự chọn).
    frida_text_mode: bool = True
    # Đọc 'Dùng X/130' của Túi B bằng bộ đếm Frida (chỉ đọc, kiểm chứng với OCR trước khi tin). Tắt = chỉ OCR.
    frida_usage_counter: bool = True
    # Thử nghiệm, mặc định tắt: lấy vị trí nút Mua, ô Túi B, nút Hủy, Sắp xếp từ giao diện game thay cho vị trí đã lưu.
    # Khi bật, không xác minh được là dừng, KHÔNG quay về vị trí đã lưu.
    frida_layout_mode: bool = False
    # Cỡ khung game (theo game, không phụ thuộc DPI) lúc chọn từng chỗ. Cấu hình cũ không có thì không kiểm được.
    picked_sizes: dict = field(default_factory=dict)
    keep_layout_bag: str = ""  # Túi Đế Vương để cất đồ: Win_InventoryExtra1 hoặc Win_InventoryExtra2
    # 1: lựa chọn Frida/OCR do người dùng lưu. Cấu hình cũ (không có số này) được chuyển sang Frida.
    tooltip_reader_version: int = 1
    # Chỉ dùng khi Chỉ quét thử: chạy thêm OCR để so với Frida và ghi log (chậm như OCR).
    frida_text_compare: bool = True
    # Chỉ quét thử: rê từng ô, đọc Frida + OCR, ghi quyết định DỰ KIẾN; không hủy, không chuyển, không mua.
    scan_only: bool = False
    only_green_opts: bool = True  # Chỉ đọc dòng OPT xanh lá ngẫu nhiên + dòng Kỹ năng (bỏ qua dòng mặc định màu trắng/xanh dương)
    ignore_diacritics: bool = True
    min_matched_rules: int = 3
    beep_on_match: bool = True
    save_match_screenshot: bool = True

    # Lọc theo 12 Môn Phái + kỹ năng dame chính riêng cho từng phái
    sect_filter_enabled: bool = False
    selected_sects: List[str] = field(default_factory=lambda: ["Hoa Sơn", "Hành Sơn", "Thiếu Lâm"])
    sect_skills: dict[str, str] = field(default_factory=default_sect_skills)
    sect_min_level: int = 3

    rules: List[StatRule] = field(default_factory=default_hoa_son_bag_rules)

    def migrate_coordinates(self, reference_client: Tuple[int, int, int, int]) -> None:
        if self.coordinate_space == CLIENT_COORDINATES:
            return
        # The previous format stored coordinates in window_layout.json's reference client.
        for field_name in (*POINT_LABELS, *REGION_LABELS):
            target = getattr(self, field_name)
            if target is not None:
                setattr(self, field_name, to_client_coordinates(target, reference_client))
        for item in self.shop_items:
            item.point = to_client_coordinates(item.point, reference_client)
        self.coordinate_space = CLIENT_COORDINATES

    def save(self, path: Path = BAG_CONFIG_PATH) -> None:
        path.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: Path = BAG_CONFIG_PATH) -> "BagFilterConfig":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return cls()

        def _pt(key: str) -> Optional[Tuple[float, float]]:
            v = raw.get(key)
            if isinstance(v, list) and len(v) == 2:
                return (float(v[0]), float(v[1]))
            return None

        def _reg(key: str) -> Optional[Tuple[float, float, float, float]]:
            v = raw.get(key)
            if isinstance(v, list) and len(v) == 4:
                return tuple(float(x) for x in v)
            return None

        raw_rules = raw.get("rules", [])
        rules = [StatRule.from_dict(r) for r in raw_rules if isinstance(r, dict) and r.get("name")]
        if not rules:
            rules = default_hoa_son_bag_rules()

        raw_shop = raw.get("shop_items", [])
        shop_items: List[ShopItemTarget] = []
        if isinstance(raw_shop, list):
            for item in raw_shop:
                if isinstance(item, dict):
                    parsed = ShopItemTarget.from_dict(item)
                    if parsed:
                        shop_items.append(parsed)
        buy_btn_pt = _pt("buy_btn_point")
        if not shop_items and buy_btn_pt is not None:
            shop_items.append(ShopItemTarget(name="Món #1", point=buy_btn_pt))

        merged_sect_skills = default_sect_skills()
        raw_ss = raw.get("sect_skills")
        if isinstance(raw_ss, dict):
            for s in ALL_12_SECTS:
                if s in raw_ss:
                    merged_sect_skills[s] = str(raw_ss[s]).strip()

        return cls(
            coordinate_space=str(raw.get("coordinate_space", "")),
            auto_arrange_windows=bool(raw.get("auto_arrange_windows", True)),
            bag_title_target=_pt("bag_title_target"),
            shop_title_target=_pt("shop_title_target"),
            shop_tab_point=_pt("shop_tab_point"),
            bag_grid_region=_reg("bag_grid_region"),
            bag_rows=max(1, int(raw.get("bag_rows", 7))),
            bag_cols=max(1, int(raw.get("bag_cols", 5))),
            page_mode=str(raw.get("page_mode", "sort")),
            sort_btn_point=_pt("sort_btn_point"),
            scroll_notches=max(1, int(raw.get("scroll_notches", 7))),
            scroll_pages=max(1, int(raw.get("scroll_pages", 4))),
            tooltip_mode=str(raw.get("tooltip_mode", "right")),
            tooltip_width=max(120, int(raw.get("tooltip_width", 240))),
            tooltip_height=max(120, int(raw.get("tooltip_height", 460))),
            tooltip_fixed_region=_reg("tooltip_fixed_region"),
            tooltip_fixed_client=(tuple(int(v) for v in drawn) if isinstance(drawn := raw.get("tooltip_fixed_client"), list)
                                  and len(drawn) == 2 else None),
            destroy_btn_point=_pt("destroy_btn_point"),
            destroy_order=str(raw.get("destroy_order", "btn_then_item")),
            destroy_confirm_point=_pt("destroy_confirm_point"),
            destroy_press_enter=bool(raw.get("destroy_press_enter", True)),
            keep_grid_region=_reg("keep_grid_region"),
            keep_rows=max(1, int(raw.get("keep_rows", 4))),
            keep_cols=max(1, int(raw.get("keep_cols", 5))),
            keep_move_mode=str(raw.get("keep_move_mode", "drag")),
            keep_next_index=max(0, int(raw.get("keep_next_index", 0))),
            auto_buy_enabled=bool(raw.get("auto_buy_enabled", True)),
            buy_toggle_j=bool(raw.get("buy_toggle_j", False)),
            buy_qty_point=_pt("buy_qty_point"),
            buy_qty_value=max(1, int(raw.get("buy_qty_value", 100))),
            buy_btn_point=buy_btn_pt,
            buy_confirm_point=_pt("buy_confirm_point"),
            shop_items=shop_items,
            target_good_per_item=max(0, int(raw.get("target_good_per_item", 0))),
            current_shop_index=max(0, int(raw.get("current_shop_index", 0))),
            buy_wait_sec=max(0.2, float(raw.get("buy_wait_sec", 1.5))),
            max_batches=max(0, int(raw.get("max_batches", 0))),
            yield_to_user_mouse=bool(raw.get("yield_to_user_mouse", True)),
            yield_idle_sec=max(0.5, float(raw.get("yield_idle_sec", 3.0))),
            background_mode=bool(raw.get("background_mode", False)),
            no_mouse_mode=bool(raw.get("no_mouse_mode", False)),
            no_mouse_click_style=(str(raw.get("no_mouse_click_style"))
                                  if raw.get("no_mouse_click_style") in ("activate", "send", "plain")
                                  and raw.get("no_mouse_click_style_version") == 2 else "plain"),
            target_window_title=str(raw.get("target_window_title", "")),
            hover_delay=max(0.08, float(raw.get("hover_delay", 0.35))),
            action_delay=max(0.08, float(raw.get("action_delay", 0.25))),
            fast_destroy=bool(raw.get("fast_destroy", True)),
            batch_filter=bool(raw.get("batch_filter", False)),
            upscale_factor=min(4.0, max(1.0, float(raw.get("upscale_factor", 2.0)))),
            invert_image=bool(raw.get("invert_image", True)),
            fast_skill_first=bool(raw.get("fast_skill_first", True)),
            frida_text_mode=(bool(raw.get("frida_text_mode", True)) if raw.get("tooltip_reader_version") == 1
                             else True),
            frida_layout_mode=raw.get("frida_layout_mode") is True,
            picked_sizes={k: size for k, v in (raw.get("picked_sizes") or {}).items() if (size := _size(v))},
            keep_layout_bag=str(raw.get("keep_layout_bag", "")),
            frida_text_compare=bool(raw.get("frida_text_compare", True)),
            frida_usage_counter=bool(raw.get("frida_usage_counter", True)),
            scan_only=bool(raw.get("scan_only", False)) or SCAN_ONLY_FORCED,
            only_green_opts=bool(raw.get("only_green_opts", True)),
            ignore_diacritics=bool(raw.get("ignore_diacritics", True)),
            min_matched_rules=max(1, int(raw.get("min_matched_rules", 3))),
            beep_on_match=bool(raw.get("beep_on_match", True)),
            save_match_screenshot=bool(raw.get("save_match_screenshot", True)),
            sect_filter_enabled=bool(raw.get("sect_filter_enabled", False)),
            selected_sects=[str(s) for s in raw.get("selected_sects", ["Hoa Sơn", "Hành Sơn", "Thiếu Lâm"]) if str(s) in ALL_12_SECTS],
            sect_skills=merged_sect_skills,
            sect_min_level=max(1, int(raw.get("sect_min_level", 3))),
            rules=rules,
        )


def compute_grid_centers(region: Tuple[int, int, int, int], rows: int, cols: int) -> List[Tuple[int, int]]:
    """Tính tọa độ tâm của từng ô trong lưới (rows x cols) từ trái sang phải, trên xuống dưới."""
    x, y, w, h = region
    cell_w = w / max(1, cols)
    cell_h = h / max(1, rows)
    centers: List[Tuple[int, int]] = []
    for r in range(rows):
        for c in range(cols):
            cx = int(round(x + (c + 0.5) * cell_w))
            cy = int(round(y + (r + 0.5) * cell_h))
            centers.append((cx, cy))
    return centers
