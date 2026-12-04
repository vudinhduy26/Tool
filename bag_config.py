from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from config import APP_DIR, StatRule


BAG_CONFIG_PATH = APP_DIR / "bag_config.json"
TEMPLATES_DIR = APP_DIR / "templates"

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


@dataclass
class ShopItemTarget:
    name: str
    point: Tuple[int, int]

    @classmethod
    def from_dict(cls, data: dict) -> Optional["ShopItemTarget"]:
        pt = data.get("point")
        if isinstance(pt, list) and len(pt) == 2:
            return cls(name=str(data.get("name", "Món đồ")).strip() or "Món đồ", point=(int(pt[0]), int(pt[1])))
        return None


@dataclass
class BagFilterConfig:
    # Tự động kiểm tra mở (phím B / J) & kéo Túi B + Thương Thành J về vị trí cố định khi bắt đầu
    auto_arrange_windows: bool = True
    bag_title_target: Optional[Tuple[int, int]] = None   # Tâm thanh tiêu đề 'Túi' tại vị trí chuẩn
    shop_title_target: Optional[Tuple[int, int]] = None  # Tâm thanh tiêu đề '商城' tại vị trí chuẩn
    shop_tab_point: Optional[Tuple[int, int]] = None     # (Tùy chọn) Tọa độ tab SET PHƯỢC HỒN sau khi mở J

    # Lưới Túi B (vùng chứa các ô vật phẩm cần quét - mặc định 7 hàng x 5 cột = 35 ô)
    bag_grid_region: Optional[Tuple[int, int, int, int]] = None  # (x, y, w, h)
    bag_rows: int = 7
    bag_cols: int = 5

    # Xử lý túi nhiều hơn 35 ô (130 ô): Sắp xếp dồn đồ lên đầu hoặc Lăn chuột
    page_mode: str = "sort"  # "sort" | "scroll" | "none"
    sort_btn_point: Optional[Tuple[int, int]] = None
    scroll_notches: int = 7
    scroll_pages: int = 4

    # Tooltip OCR (mặc định 240x460 chỉ lấy đúng khung 1 của vật phẩm, tránh dính khung Thuộc tính bộ bên cạnh)
    tooltip_mode: str = "right"  # "left" | "right" | "fixed"
    tooltip_width: int = 240
    tooltip_height: int = 460
    tooltip_fixed_region: Optional[Tuple[int, int, int, int]] = None

    # Hủy đồ rác
    destroy_btn_point: Optional[Tuple[int, int]] = None
    destroy_order: str = "btn_then_item"  # "btn_then_item" | "item_then_btn"
    destroy_confirm_point: Optional[Tuple[int, int]] = None
    destroy_press_enter: bool = True

    # Cất đồ ngon sang Túi Đế Vương (mặc định 4 hàng x 5 cột = 20 ô hiển thị)
    keep_grid_region: Optional[Tuple[int, int, int, int]] = None  # (x, y, w, h)
    keep_rows: int = 4
    keep_cols: int = 5
    keep_move_mode: str = "drag"  # "drag" | "click" | "leave"
    keep_next_index: int = 0

    # Tự động mua đợt mới trên Thương Thành (hỗ trợ hàng đợi nhiều món để treo qua đêm)
    auto_buy_enabled: bool = True
    buy_toggle_j: bool = False
    buy_qty_point: Optional[Tuple[int, int]] = None
    buy_qty_value: int = 100
    buy_btn_point: Optional[Tuple[int, int]] = None
    buy_confirm_point: Optional[Tuple[int, int]] = None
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
    target_window_title: str = ""

    # Tốc độ & OCR (tối ưu tốc độ cao: ~0.22s/OCR + bỏ qua ô trống tức thì)
    hover_delay: float = 0.35
    action_delay: float = 0.12
    upscale_factor: float = 1.8
    invert_image: bool = True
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

        def _pt(key: str) -> Optional[Tuple[int, int]]:
            v = raw.get(key)
            if isinstance(v, list) and len(v) == 2:
                return (int(v[0]), int(v[1]))
            return None

        def _reg(key: str) -> Optional[Tuple[int, int, int, int]]:
            v = raw.get(key)
            if isinstance(v, list) and len(v) == 4:
                return tuple(int(x) for x in v)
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
            target_window_title=str(raw.get("target_window_title", "")),
            hover_delay=max(0.08, float(raw.get("hover_delay", 0.35))),
            action_delay=max(0.08, float(raw.get("action_delay", 0.25))),
            upscale_factor=min(4.0, max(1.0, float(raw.get("upscale_factor", 2.0)))),
            invert_image=bool(raw.get("invert_image", True)),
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
