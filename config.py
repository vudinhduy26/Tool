from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple


APP_DIR = Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"
MATCHES_DIR = APP_DIR / "matches"

# Một số thuộc tính phổ biến trong Tiếu Ngạo Giang Hồ để gợi ý nhanh
TNGH_STAT_PRESETS = [
    "Lực Đạo",
    "Ngoại Công",
    "Sát Thương Thổ",
    "Giảm Kháng Thổ",
    "Cương Trực",
    "Ngạnh Trực",
    "Hữu Phong",
    "Cuồng Phong",
    "Hữu Phong | Cuồng Phong",
    "Hữu Phượng Lai Nghi",
    "Nội Công",
    "Bạo Kích",
    "Nội Kính",
    "Gân Cốt",
    "Thể Phách",
    "Khí Hải",
    "Tinh Thông",
    "Chống Đỡ",
    "Khí Huyết",
    "Sinh Lực",
    "Ngoại Phòng",
    "Nội Phòng",
    "Hỏa Công",
    "Băng Công",
    "Độc Công",
    "Thổ Công",
    "Kháng Hỏa",
    "Kháng Băng",
    "Kháng Độc",
    "Kháng Thổ",
    "Giảm Kháng Hỏa",
    "Giảm Kháng Băng",
    "Giảm Kháng Độc",
]


def default_hoa_son_rules() -> List["StatRule"]:
    """Bộ dòng thuộc tính mặc định cho phái Hoa Sơn."""
    return [
        StatRule(name="Lực Đạo", min_value=None, required=False, enabled=True),
        StatRule(name="Ngoại Công", min_value=None, required=False, enabled=True),
        StatRule(name="Sát Thương Thổ", min_value=None, required=False, enabled=True),
        StatRule(name="Giảm Kháng Thổ", min_value=None, required=False, enabled=True),
        StatRule(name="Cương Trực", min_value=None, required=False, enabled=True),
        StatRule(name="Ngạnh Trực", min_value=None, required=False, enabled=True),
        StatRule(name="Hữu Phong", min_value=3, required=False, enabled=True),
    ]


@dataclass
class StatRule:
    name: str
    min_value: Optional[float] = None
    required: bool = False
    enabled: bool = True

    @classmethod
    def from_dict(cls, data: dict) -> "StatRule":
        min_val = data.get("min_value", None)
        if min_val == "" or min_val is None:
            min_val = None
        else:
            try:
                min_val = float(min_val)
            except (TypeError, ValueError):
                min_val = None
        return cls(
            name=str(data.get("name", "")).strip(),
            min_value=min_val,
            required=bool(data.get("required", False)),
            enabled=bool(data.get("enabled", True)),
        )


@dataclass
class AppConfig:
    click_point: Optional[Tuple[int, int]] = None
    scan_region: Optional[Tuple[int, int, int, int]] = None  # (x, y, w, h)
    target_window_title: str = ""
    use_background_capture: bool = True
    delay_after_click: float = 0.45
    delay_between_loops: float = 0.15
    max_clicks: int = 0  # 0 = không giới hạn
    min_matched_rules: int = 3
    ignore_diacritics: bool = True
    upscale_factor: float = 2.5
    invert_image: bool = False
    click_mode: str = "background"  # "background" | "sendinput_restore" | "sendinput" | "win32"
    beep_on_match: bool = True
    save_match_screenshot: bool = True
    rules: List[StatRule] = field(default_factory=default_hoa_son_rules)

    def save(self, path: Path = CONFIG_PATH) -> None:
        data = asdict(self)
        path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "AppConfig":
        if not path.exists():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return cls()

        click_pt = raw.get("click_point")
        if isinstance(click_pt, list) and len(click_pt) == 2:
            click_point = (int(click_pt[0]), int(click_pt[1]))
        else:
            click_point = None

        scan_reg = raw.get("scan_region")
        if isinstance(scan_reg, list) and len(scan_reg) == 4:
            scan_region = tuple(int(v) for v in scan_reg)
        else:
            scan_region = None

        raw_rules = raw.get("rules", [])
        rules = [StatRule.from_dict(r) for r in raw_rules if isinstance(r, dict) and r.get("name")]

        return cls(
            click_point=click_point,
            scan_region=scan_region,
            target_window_title=str(raw.get("target_window_title", "")),
            use_background_capture=bool(raw.get("use_background_capture", True)),
            delay_after_click=max(0.05, float(raw.get("delay_after_click", 0.45))),
            delay_between_loops=max(0.02, float(raw.get("delay_between_loops", 0.15))),
            max_clicks=max(0, int(raw.get("max_clicks", 0))),
            min_matched_rules=max(1, int(raw.get("min_matched_rules", 3))),
            ignore_diacritics=bool(raw.get("ignore_diacritics", True)),
            upscale_factor=min(5.0, max(1.0, float(raw.get("upscale_factor", 2.5)))),
            invert_image=bool(raw.get("invert_image", False)),
            click_mode=str(raw.get("click_mode", "background")),
            beep_on_match=bool(raw.get("beep_on_match", True)),
            save_match_screenshot=bool(raw.get("save_match_screenshot", True)),
            rules=rules,
        )
