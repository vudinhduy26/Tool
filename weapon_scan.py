from __future__ import annotations

import re
from dataclasses import dataclass

from PIL import Image, ImageChops
from config import AppConfig, WeaponSkillFilter
from matcher import (
    EvaluationResult, evaluate_ocr_lines, match_skill_name, normalize_skill_name,
    recognize_skill_sect, split_skill_name,
)
from weapon_skill_catalog import weapon_skill_catalog


Rect = tuple[int, int, int, int]
OPT_COUNT = 5
UNCLEAR_OPT = "Không đọc rõ tên hoặc giá trị của một dòng OPT. Mở ảnh gốc để kiểm tra."
OPT_LINE = re.compile(r"([^\[\]]+?)([+\-])\s*(\d+(?:\s+\d+)*(?:[.,]\d+)?)\s*(%?)")


class WeaponFrameUnavailable(ValueError):
    pass


def contains_region(outer: Rect, inner: Rect) -> bool:
    x, y, w, h = outer
    ix, iy, iw, ih = inner
    return iw > 0 and ih > 0 and x <= ix and y <= iy and ix + iw <= x + w and iy + ih <= y + h


def resolve_weapon_region(region: Rect, reference: Rect | None, client: Rect) -> Rect:
    if reference is not None:
        if not contains_region(reference, region):
            raise ValueError("Vùng đã lưu nằm ngoài khung game cũ. Hãy chọn lại.")
        rx, ry, rw, rh = reference
        cx, cy, cw, ch = client
        x, y, w, h = region
        left = cx + round((x - rx) * cw / rw)
        top = cy + round((y - ry) * ch / rh)
        right = cx + round((x + w - rx) * cw / rw)
        bottom = cy + round((y + h - ry) * ch / rh)
        region = (left, top, right - left, bottom - top)
    if min(region[2:]) < 10 or not contains_region(client, region):
        raise ValueError("Vùng OCR phải nằm trọn trong phần hiển thị game. Hãy chọn lại.")
    return region


def weapon_search_region(region: Rect, client: Rect) -> Rect:
    x, y, w, h = region
    cx, cy, cw, ch = client
    pad_x = min(w // 2, cw // 9)
    pad_y = min(max(h // 4, pad_x), ch // 7)
    left, top = max(cx, x - pad_x), max(cy, y - pad_y)
    right, bottom = min(cx + cw, x + w + pad_x), min(cy + ch, y + h + pad_y)
    return left, top, right - left, bottom - top


def crop_rect(image: Image.Image, region: Rect) -> Image.Image:
    x, y, w, h = region
    return image.crop((x, y, x + w, y + h))


def green_ink(raw: Image.Image) -> Image.Image:
    red, green, blue = raw.convert("RGB").split()
    dominance = ImageChops.darker(ImageChops.subtract(green, red), ImageChops.subtract(green, blue))
    mask = dominance.point(lambda value: 255 if value >= 42 else 0)
    return ImageChops.multiply(green, mask)


def filter_green_text(raw: Image.Image) -> tuple[Image.Image, int, bool]:
    ink = green_ink(raw)
    mask = ink.point(lambda value: 255 if value else 0)
    bounds = mask.getbbox()
    if bounds is None:
        return ink, 0, False

    # Bỏ các chấm xanh lẻ và gộp phần dấu tiếng Việt với thân chữ bên dưới.
    projection = mask.resize((1, mask.height), Image.Resampling.BOX)
    bands: list[tuple[int, int]] = []
    for row, density in enumerate(projection.getdata()):
        if density * mask.width < 3 * 255:
            continue
        if bands and row - bands[-1][1] <= 3:
            bands[-1] = (bands[-1][0], row)
        else:
            bands.append((row, row))
    count = sum(last - first >= 3 for first, last in bands)
    left, top, right, bottom = bounds
    clipped = left == 0 or top == 0 or right == raw.width or bottom == raw.height
    return ink, count, clipped


@dataclass(frozen=True)
class WeaponSkill:
    sect: str
    name: str
    level: int


@dataclass(frozen=True)
class WeaponReading:
    raw: Image.Image
    processed: Image.Image
    lines: list[str]
    skill: WeaponSkill | None
    elapsed: float = 0.0
    issue: str = ""
    scene: Image.Image | None = None
    selection: Rect | None = None
    detected: Rect | None = None
    tooltip_missing: bool = False
    unchanged: bool = False
    # Hệ số chuẩn hóa DPI đã áp cho raw/scene; detected và selection tính theo ảnh đã chuẩn hóa.
    scale: float = 1.0
    # Đọc bằng Frida: khóa nội dung (OPT + kỹ năng) để nhận ra kết quả cũ sau khi bấm; rỗng = OCR.
    text_key: str = ""


@dataclass(frozen=True)
class WeaponEvaluation:
    opts: EvaluationResult
    skill_summary: str
    summary: str
    is_match: bool
    issue: str = ""


def skill_filter_error(rule: WeaponSkillFilter) -> str:
    if rule.enabled and (rule.min_level < 1 or not any(ch.isalpha() for ch in rule.name)):
        return "Nhập tên kỹ năng và cấp tối thiểu là số nguyên từ 1 trở lên."
    return ""


def weapon_skill_rule_warning(cfg: AppConfig) -> str:
    rule = cfg.weapon_skill_filter
    if not cfg.weapon_use_opts or not rule.enabled:
        return ""
    names = {normalize_skill_name(name) for name in rule.name.split("|") if name.strip()}
    overlap = [opt.name for opt in cfg.rules if opt.enabled and opt.required and any(
        normalize_skill_name(name) in names for name in opt.name.split("|")
    )]
    if not overlap:
        return ""
    return f"{', '.join(dict.fromkeys(overlap))} cũng là OPT bắt buộc. Kỹ năng cuối không tính vào 5 OPT; kiểm tra bảng OPT."


def recognize_weapon_sect(text: str) -> str | None:
    return recognize_skill_sect(text)


def recognize_weapon_skill(text: str, sect: str | None) -> str | None:
    return match_skill_name(text, sect, weapon_skill_catalog().get(sect, ()))


def normalize_opt(line: str) -> str:
    match = OPT_LINE.fullmatch(line.strip())
    if not match:
        return line
    name, sign, number, percent = match.groups()
    return name + sign + "".join(number.split()) + percent


def could_match_opts(cfg: AppConfig, lines: list[str]) -> bool:
    # Each mask records occupied rows. Try all assignments (at most 32 masks)
    # so overlapping aliases cannot make a greedy match discard a possible hit.
    rules = [r for r in cfg.rules if r.enabled and r.name.strip()]
    if not rules:
        return True
    masks = {0}
    for rule in rules:
        candidates = [1 << i for i, line in enumerate(lines)
                      if not is_complete_opt(line) or evaluate_ocr_lines(
                          [line], [rule], 1, cfg.ignore_diacritics).is_match]
        assigned = {mask | bit for mask in masks for bit in candidates if not mask & bit}
        masks = assigned if rule.required else masks | assigned
        if not masks:
            return False
    target = min(max(1, cfg.min_matched_rules), len(rules))
    return any(mask.bit_count() >= target for mask in masks)


def evaluate_weapon_reading(cfg: AppConfig, reading: WeaponReading) -> WeaponEvaluation:
    lines = [normalize_opt(line) for line in reading.lines[:OPT_COUNT]]
    unclear = reading.issue == UNCLEAR_OPT and len(lines) == OPT_COUNT and reading.skill is not None
    opts = evaluate_ocr_lines(lines, cfg.rules if cfg.weapon_use_opts and not reading.issue else [],
                              cfg.min_matched_rules, ignore_diacritics=cfg.ignore_diacritics)
    rule = cfg.weapon_skill_filter
    skill = reading.skill
    issue = skill_filter_error(rule) if unclear else reading.issue or skill_filter_error(rule)
    skill_summary = "Lọc kỹ năng: tắt"
    skill_matches = False
    if rule.enabled:
        if issue or skill is None:
            issue = issue or "Không đọc được tên hoặc cấp kỹ năng. Mở ảnh gốc để kiểm tra dòng kỹ năng cuối."
            skill_summary = f"Lọc kỹ năng: cần xác nhận ({issue})"
        else:
            names = [name.strip() for name in rule.name.split("|") if name.strip()]
            sect = recognize_weapon_sect(skill.sect)
            wanted_sect = recognize_weapon_sect(rule.sect) or rule.sect.strip()
            observed_sect = recognize_skill_sect(skill.sect, (wanted_sect,) if wanted_sect else ())
            if not match_skill_name(skill.name, sect, names):
                skill_summary = f"Lọc kỹ năng: đọc {skill.name} +{skill.level}, cần {rule.name}"
            elif skill.level < rule.min_level:
                skill_summary = f"Lọc kỹ năng: {skill.name} +{skill.level} chưa đạt +{rule.min_level}"
            elif wanted_sect and observed_sect != wanted_sect:
                if sect is None:
                    issue = (f"Đọc được {skill.name} +{skill.level} nhưng tên môn phái «{skill.sect}» chưa rõ. "
                             "Mở ảnh gốc để kiểm tra trước khi chạy lại.")
                    skill_summary = "Lọc kỹ năng: chưa đọc rõ môn phái cần kiểm tra"
                else:
                    skill_summary = f"Lọc kỹ năng: đọc phái {sect}, cần {rule.sect}"
            else:
                skill_matches = True
                skill_summary = f"Lọc kỹ năng: đạt {skill.name} +{skill.level}"
    if unclear:
        if not issue and rule.enabled and not skill_matches and (
                skill.level < rule.min_level or (sect and wanted_sect and observed_sect != wanted_sect)
                or recognize_weapon_skill(skill.name, sect)):
            reason = "sai kỹ năng, phái hoặc cấp"
        elif not skill_filter_error(rule) and cfg.weapon_use_opts and not could_match_opts(cfg, lines):
            reason = "không thể đủ OPT yêu cầu"
        else:
            return WeaponEvaluation(opts, skill_summary, UNCLEAR_OPT, False, UNCLEAR_OPT)
        return WeaponEvaluation(opts, skill_summary, f"Bỏ qua OPT mờ vì {reason} | {skill_summary}", False)
    summaries = ([opts.summary] if cfg.weapon_use_opts else []) + ([skill_summary] if rule.enabled else [])
    is_match = ((cfg.weapon_use_opts or rule.enabled) and (opts.is_match or not cfg.weapon_use_opts)
                and (skill_matches or not rule.enabled) and not issue)
    return WeaponEvaluation(opts, skill_summary, " | ".join(summaries) or "Chưa bật điều kiện dừng", is_match, issue)


def same_green_ink(first: Image.Image, second: Image.Image, tolerance: float) -> bool:
    first_mask = first.point(lambda v: 255 if v else 0)
    last_mask = second.point(lambda v: 255 if v else 0)
    if first_mask.size != last_mask.size:
        first_mask, last_mask = (image.crop(image.getbbox()) if image.getbbox() else image
                                 for image in (first_mask, last_mask))
        size = max(first_mask.width, last_mask.width), max(first_mask.height, last_mask.height)
        first_mask, last_mask = (image.crop((0, 0, *size)) for image in (first_mask, last_mask))
    difference = ImageChops.difference(first_mask, last_mask).histogram()[255]
    ink_pixels = last_mask.histogram()[255]
    return difference <= max(3, round(tolerance * ink_pixels))


def is_complete_opt(line: str) -> bool:
    match = OPT_LINE.fullmatch(line.strip())
    return match is not None and any(char.isalpha() for char in match.group(1))


def parse_weapon_skill(line: str) -> WeaponSkill | None:
    match = re.fullmatch(r"(.+?)\s*\+\s*(\d+)\s*", line)
    if match is None:
        return None
    text, level = match.groups()
    names = split_skill_name(text)
    if names is None:
        return None
    sect, name = (part.strip() for part in names)
    if not any(char.isalpha() for char in sect) or not any(char.isalpha() for char in name) or int(level) < 1:
        return None
    school = recognize_weapon_sect(sect)
    return WeaponSkill(school or sect, recognize_weapon_skill(name, school) or name, int(level))


