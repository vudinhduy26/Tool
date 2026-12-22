from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple


# Bản EXE (PyInstaller) ghi cấu hình, log và ảnh cạnh file .exe thay vì thư mục _internal.
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
CONFIG_PATH = APP_DIR / "config.json"
MATCHES_DIR = APP_DIR / "matches"
SCAN_REGION_KEYS = ("scan_region", "scan_reference_client")
WEAPON_HOVER_MODES = ("background", "foreground", "quick_restore", "virtual")
# Kiểu rê không chiếm chuột thật nên không cần game ở tiền cảnh khi chụp bằng WGC.
CURSORLESS_HOVER_MODES = ("background", "virtual")
WEAPON_CAPTURE_MODES = ("screen", "wgc")
WEAPON_CHANGE_POLL_INTERVAL = 0.3
DEFAULT_WEAPON_CHANGE_TIMEOUT = 3.0
DEFAULT_WEAPON_CHANGE_RETRIES = 2


def weapon_change_timeout(value) -> float:
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_WEAPON_CHANGE_TIMEOUT
    return max(WEAPON_CHANGE_POLL_INTERVAL, seconds) if math.isfinite(seconds) else DEFAULT_WEAPON_CHANGE_TIMEOUT


def weapon_change_retries(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError, OverflowError):
        return DEFAULT_WEAPON_CHANGE_RETRIES


@contextmanager
def _config_write_lock(path: Path):
    if os.name != "nt":
        yield
        return

    import win32event

    digest = hashlib.sha256(os.path.normcase(str(path.resolve())).encode("utf-8")).hexdigest()
    lock = win32event.CreateMutex(None, False, rf"Local\AutoTayLuyenConfig-{digest}")
    try:
        result = win32event.WaitForSingleObject(lock, 5000)
        if result not in (win32event.WAIT_OBJECT_0, win32event.WAIT_ABANDONED):
            raise TimeoutError("Không thể khóa config.json để lưu.")
        try:
            yield
        finally:
            win32event.ReleaseMutex(lock)
    finally:
        lock.Close()


def _read_config_data(path: Path) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("config.json phải chứa một đối tượng JSON.")
    return raw


def _write_config_data(path: Path, data: dict) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".config-", suffix=".tmp", delete=False) as fp:
            temporary = Path(fp.name)
            json.dump(data, fp, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _scan_region_pair(raw: dict):
    region, reference = (raw.get(key) for key in SCAN_REGION_KEYS)
    try:
        region = tuple(int(value) for value in region) if isinstance(region, list) and len(region) == 4 else None
    except (ValueError, TypeError, OverflowError):
        region = None
    if not isinstance(reference, list) or len(reference) != 4 or not all(type(v) is int for v in reference):
        reference = None
    return region, tuple(reference) if reference is not None else None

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
    """Bộ OPT Vũ Khí mặc định cho phái Hoa Sơn."""
    return [
        StatRule(name="Lực Đạo", min_value=None, required=False, enabled=True),
        StatRule(name="Ngoại Công", min_value=None, required=False, enabled=True),
        StatRule(name="Sát Thương Thổ", min_value=None, required=False, enabled=True),
        StatRule(name="Giảm Kháng Thổ", min_value=None, required=False, enabled=True),
        StatRule(name="Cương Trực", min_value=None, required=False, enabled=True),
        StatRule(name="Ngạnh Trực", min_value=None, required=False, enabled=True),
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
class WeaponSkillFilter:
    enabled: bool = False
    sect: str = ""
    name: str = ""
    min_level: int = 1

    @classmethod
    def from_dict(cls, data: object) -> "WeaponSkillFilter":
        if not isinstance(data, dict):
            return cls()
        level = data.get("min_level", 1)
        return cls(
            enabled=data.get("enabled") is True,
            sect=str(data.get("sect") or "").strip(),
            name=str(data.get("name") or "").strip(),
            min_level=level if type(level) is int else 0,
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
    scan_reference_client: Optional[Tuple[int, int, int, int]] = None
    click_reference_client: Optional[Tuple[int, int, int, int]] = None
    weapon_hover_point: Optional[Tuple[int, int]] = None  # offset from client origin
    weapon_hover_client_size: Optional[Tuple[int, int]] = None
    weapon_skill_filter: WeaponSkillFilter = field(default_factory=WeaponSkillFilter)
    weapon_use_opts: bool = True
    weapon_hover_mode: Optional[str] = None
    weapon_capture_mode: str = "screen"
    weapon_change_timeout: float = DEFAULT_WEAPON_CHANGE_TIMEOUT
    weapon_change_retries: int = DEFAULT_WEAPON_CHANGE_RETRIES
    # Đọc tooltip vũ khí bằng hook Frida chỉ đọc (mặc định); không có OCR dự phòng. Tắt = OCR như bản cũ.
    weapon_frida: bool = True
    # 1: lựa chọn Frida/OCR do người dùng lưu. Cấu hình cũ (không có số này) được chuyển sang Frida.
    weapon_reader_version: int = 1

    @property
    def effective_weapon_hover_mode(self) -> str:
        if self.weapon_hover_mode in WEAPON_HOVER_MODES:
            return self.weapon_hover_mode
        return "background"

    def save_weapon_hover_mode(self, mode: str, path: Path = CONFIG_PATH) -> Optional[Path]:
        if mode not in WEAPON_HOVER_MODES:
            raise ValueError("Kiểu rê chuột không hợp lệ.")
        backup = None
        with _config_write_lock(path):
            try:
                original = path.read_bytes()
            except FileNotFoundError:
                data = asdict(self)
            else:
                data = json.loads(original.decode("utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("config.json phải chứa một đối tượng JSON.")
                if data.get("weapon_hover_mode") == mode:
                    self.weapon_hover_mode = mode
                    return None
                folder = Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "AutoTayLuyen" / "Backups"
                folder.mkdir(parents=True, exist_ok=True)
                timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                backup = folder / f"config-before-weapon-hover-{timestamp}.json.bak"
                with backup.open("xb") as saved:
                    saved.write(original)
            data["weapon_hover_mode"] = mode
            _write_config_data(path, data)
            self.weapon_hover_mode = mode
        return backup

    def refresh_scan_region(self, path: Path = CONFIG_PATH) -> None:
        try:
            raw = _read_config_data(path)
        except FileNotFoundError:
            return
        self.scan_region, self.scan_reference_client = _scan_region_pair(raw)

    def save_weapon_capture_mode(self, mode: str, path: Path = CONFIG_PATH) -> None:
        if mode not in WEAPON_CAPTURE_MODES:
            raise ValueError("Kiểu chụp Vũ Khí không hợp lệ.")
        with _config_write_lock(path):
            try:
                data = _read_config_data(path)
            except FileNotFoundError:
                data = asdict(self)
            data["weapon_capture_mode"] = mode
            _write_config_data(path, data)
            self.weapon_capture_mode = mode

    def save(self, path: Path = CONFIG_PATH, *, update_scan_region: bool = False) -> None:
        with _config_write_lock(path):
            try:
                saved = _read_config_data(path)
            except FileNotFoundError:
                saved = None
            data = asdict(self)
            if saved is not None:
                data.pop("weapon_hover_mode")
                data.pop("weapon_capture_mode")
                if not update_scan_region:
                    # Only an explicit region selection may replace the saved pair.
                    for key in SCAN_REGION_KEYS:
                        data.pop(key)
                data = {**saved, **data}

            _write_config_data(path, data)
            if saved is not None and not update_scan_region:
                self.scan_region, self.scan_reference_client = _scan_region_pair(saved)

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "AppConfig":
        if not path.exists():
            return cls()
        try:
            raw = _read_config_data(path)
        except Exception:
            return cls()

        click_pt = raw.get("click_point")
        if isinstance(click_pt, list) and len(click_pt) == 2:
            click_point = (int(click_pt[0]), int(click_pt[1]))
        else:
            click_point = None

        scan_region, reference = _scan_region_pair(raw)
        click_reference = raw.get("click_reference_client")
        if not isinstance(click_reference, list) or len(click_reference) != 4 or not all(type(v) is int for v in click_reference):
            click_reference = None
        hover = raw.get("weapon_hover_point")
        hover_size = raw.get("weapon_hover_client_size")
        if not all(isinstance(pair, list) and len(pair) == 2 and all(type(v) is int for v in pair)
                   for pair in (hover, hover_size)) or min(hover_size) <= 0:
            hover = hover_size = None

        raw_rules = raw.get("rules", [])
        rules = [StatRule.from_dict(r) for r in raw_rules if isinstance(r, dict) and r.get("name")]
        hover_mode = raw.get("weapon_hover_mode")
        capture_mode = raw.get("weapon_capture_mode")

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
            scan_reference_client=reference,
            click_reference_client=tuple(click_reference) if click_reference is not None else None,
            weapon_hover_point=tuple(hover) if hover is not None else None,
            weapon_hover_client_size=tuple(hover_size) if hover_size is not None else None,
            weapon_skill_filter=WeaponSkillFilter.from_dict(raw.get("weapon_skill_filter")),
            weapon_use_opts=raw.get("weapon_use_opts") is not False,
            weapon_hover_mode=hover_mode if hover_mode in WEAPON_HOVER_MODES else None,
            weapon_capture_mode=capture_mode if capture_mode in WEAPON_CAPTURE_MODES else "screen",
            weapon_change_timeout=weapon_change_timeout(raw.get("weapon_change_timeout")),
            weapon_change_retries=weapon_change_retries(raw.get("weapon_change_retries")),
            weapon_frida=(bool(raw.get("weapon_frida", True)) if raw.get("weapon_reader_version") == 1 else True),
        )
