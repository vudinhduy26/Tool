from __future__ import annotations

import re
from contextlib import nullcontext
from dataclasses import dataclass, replace
from statistics import median
from time import monotonic

import cv2
import numpy as np
from PIL import Image, ImageChops, ImageOps
from config import AppConfig, DEFAULT_WEAPON_CHANGE_TIMEOUT, WEAPON_CHANGE_POLL_INTERVAL, WeaponSkillFilter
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


def dark_green_lines(raw: Image.Image) -> list[Rect]:
    mask = (np.asarray(green_ink(raw)) > 0).astype(np.uint8)
    brightness = np.asarray(raw.convert("RGB")).max(axis=2)
    # Connect letters across word gaps while keeping different text rows separate.
    gap = max(8, min(25, round(raw.width * 0.035)))
    joined = cv2.dilate(mask, np.ones((1, gap), dtype=np.uint8))
    labels = cv2.connectedComponentsWithStats(joined)[2]
    lines = []
    for x, y, w, h, _area in labels[1:]:
        if h < 5 or h > max(24, raw.height // 16) or w < max(30, h * 3):
            continue
        row_mask = mask[y:y + h, x:x + w]
        dark = brightness[y:y + h, x:x + w][row_mask == 0]
        if not dark.size or np.mean(dark < 95) < 0.72:
            continue
        ys, xs = np.where(row_mask)
        if xs.size < 24:
            continue
        lines.append((int(x + xs.min()), int(y + ys.min()),
                      int(np.ptp(xs) + 1), int(np.ptp(ys) + 1)))
    return sorted(lines, key=lambda row: row[1])


def nearby_tooltip_candidates(raw: Image.Image) -> list[Rect]:
    lines = dark_green_lines(raw)
    boxes = set()
    for seed in lines:
        aligned = [line for line in lines if line[1] >= seed[1] and abs(line[0] - seed[0]) <= max(4, seed[3] // 2)]
        if len(aligned) < OPT_COUNT + 1 or aligned[0] != seed:
            continue
        opts = aligned[:OPT_COUNT]
        gaps = [b[1] - a[1] for a, b in zip(opts, opts[1:])]
        pitch = median(gaps)
        height = median(line[3] for line in opts)
        if not (1.15 * height <= pitch <= 2.5 * height and all(0.72 * pitch <= gap <= 1.35 * pitch for gap in gaps)):
            continue
        if any(abs(line[0] - seed[0]) <= max(4, seed[3] // 2) and 0.72 * pitch <= seed[1] - line[1] <= 1.35 * pitch
               for line in lines):
            continue
        for skill in aligned[OPT_COUNT:]:
            if not 0.72 * pitch <= skill[1] - opts[-1][1] <= 5.5 * pitch:
                continue
            group = [*opts, skill]
            pad = max(3, round(height * 0.32))
            left = min(x for x, _, _, _ in group) - pad
            top = min(y for _, y, _, _ in group) - pad
            right = max(x + w for x, _, w, _ in group) + pad
            bottom = max(y + h for _, y, _, h in group) + pad
            region = left, top, right - left, bottom - top
            if contains_region((0, 0, raw.width, raw.height), region):
                _ink, bands, clipped = filter_green_text(crop_rect(raw, region))
                if bands == OPT_COUNT + 1 and not clipped:
                    boxes.add(region)
    return sorted(boxes)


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


def decode_tooltip(first, raw, recognize, *, upscale, invert) -> WeaponReading:
    ink, bands, clipped = filter_green_text(raw)
    processed = prepare_weapon_image(ink, upscale, invert)
    if not bands:
        return WeaponReading(raw, processed, [], None, tooltip_missing=True,
                             issue="Không thấy bảng thuộc tính vũ khí trong vùng quét. Xem ảnh gốc để kiểm tra điểm rê.")
    if bands != OPT_COUNT + 1 or clipped:
        issue = (f"Chưa có cụm tooltip đầy đủ trong vùng chọn ({bands}/6 dải xanh). "
                 "Xem ảnh gốc để kiểm tra điểm rê và vùng có bị cắt chữ.")
        return WeaponReading(raw, processed, [], None, issue=issue, tooltip_missing=True)
    if not same_green_ink(green_ink(first), ink, tolerance=0.04):
        return WeaponReading(raw, processed, [], None, issue="Tooltip chưa ổn định. Giữ cửa sổ game đứng yên rồi Test OCR.")
    lines, elapsed = recognize(processed)
    skill = parse_weapon_skill(lines[-1]) if len(lines) == OPT_COUNT + 1 else None
    opts = [normalize_opt(line) for line in lines[:-1]] if skill else lines
    if not lines:
        issue = "Không đọc được chữ trong ảnh quét. Mở ảnh gốc để kiểm tra bảng thuộc tính vũ khí."
    elif skill is None:
        issue = "Không đọc đủ 5 OPT và dòng kỹ năng cuối hoặc thiếu tên/cấp kỹ năng. Mở ảnh gốc để kiểm tra."
    elif not all(is_complete_opt(line) for line in opts):
        issue = "Không đọc rõ tên hoặc giá trị của một dòng OPT. Mở ảnh gốc để kiểm tra."
    else:
        issue = ""
    return WeaponReading(raw, processed, opts, skill, elapsed, issue)


def _has_new_tooltip_ink(before: Image.Image, after: Image.Image) -> bool:
    old_mask = green_ink(before).point(lambda value: 255 if value else 0)
    new_mask = green_ink(after).point(lambda value: 255 if value else 0)
    added = ImageChops.subtract(new_mask, old_mask).histogram()[255]
    return added * 2 >= new_mask.histogram()[255]


def inspect_weapon_hover_frames(baseline, first, scene, selection, recognize, *, upscale, invert):
    """Inspect the Test OCR selection and stable changes across the WGC client."""
    first_boxes = set(nearby_tooltip_candidates(first))
    scene_boxes = nearby_tooltip_candidates(scene)
    new_boxes = [box for box in scene_boxes if box in first_boxes
                 and _has_new_tooltip_ink(crop_rect(baseline, box), crop_rect(scene, box))]
    selected = crop_rect(scene, selection)
    before = crop_rect(baseline, selection)
    _, bands, clipped = filter_green_text(selected)
    if len(new_boxes) == 1:
        candidate = new_boxes[0]
        reading = decode_tooltip(crop_rect(first, candidate), crop_rect(scene, candidate), recognize,
                                 upscale=upscale, invert=invert)
        reading = replace(reading, detected=candidate)
    elif len(new_boxes) > 1:
        reading = WeaponReading(selected, selected, [], None,
                                issue="WGC thấy nhiều cụm xanh mới; chưa xác định được tooltip vũ khí.")
    elif bands == OPT_COUNT + 1 and not clipped and _has_new_tooltip_ink(before, selected):
        reading = decode_tooltip(crop_rect(first, selection), selected, recognize, upscale=upscale, invert=invert)
    else:
        ink, _, _ = filter_green_text(selected)
        processed = prepare_weapon_image(ink, upscale, invert)
        reading = WeaponReading(selected, processed, [], None, tooltip_missing=True,
                                issue="WGC chưa thấy tooltip vũ khí mới và ổn định sau khi rê ngầm.")
    return replace(reading, scene=scene, selection=selection), bands, scene_boxes, new_boxes


def read_weapon_tooltip(hover, capture, wait, recognize, *, upscale, invert, previous=None,
                        capture_neighbor=None, selection: Rect | None = None, hover_context=None,
                        baseline: Image.Image | None = None, change_timeout=DEFAULT_WEAPON_CHANGE_TIMEOUT,
                        report_poll=None, cfg: AppConfig | None = None):
    """Read a stable tooltip, polling for a new result after a refine click."""
    prior_ink = green_ink(previous.raw) if previous is not None else None

    def read_pair(grab, *, hover_first: bool):
        with hover_context() if hover_context else nullcontext():
            if hover_first or hover_context is not None:
                if wait(0):
                    return None
                hover()
                if wait(0.45):
                    return None
            first = grab()
            if wait(0.18):
                return None
            second = grab()
            return None if wait(0) else (first, second)

    def scan_once(*, hover_first):
        frames = read_pair(capture, hover_first=hover_first)
        if frames is None:
            return None
        reading = decode_tooltip(*frames, recognize, upscale=upscale, invert=invert)
        if wait(0):
            return None
        if reading.issue and capture_neighbor is not None:
            try:
                nearby = read_pair(capture_neighbor, hover_first=False)
            except WeaponFrameUnavailable as exc:
                return replace(reading, issue=f"{reading.issue} Không kiểm tra được vùng quanh: {exc}")
            if nearby is None:
                return None
            first, scene = nearby
            boxes = nearby_tooltip_candidates(scene)
            reading = replace(reading, scene=scene, selection=selection)
            if len(boxes) > 1:
                reading = replace(reading, tooltip_missing=False,
                                  issue="Có nhiều cụm giống tooltip quanh vùng chọn. Chỉ giữ một tooltip rồi Test OCR.")
            elif len(boxes) == 1 and nearby_tooltip_candidates(first) == boxes:
                candidate = boxes[0]
                if selection is not None:
                    x, y, w, h = candidate
                    sx, sy, sw, sh = selection
                    if (min(x + w, sx + sw) - max(x, sx) < min(w, sw) / 4
                            or min(y + h, sy + sh) - max(y, sy) < min(h, sh) / 4):
                        return replace(reading, tooltip_missing=False,
                                       issue="Cụm xanh tìm thấy nằm quá xa vùng đã chọn. Kiểm tra ảnh gốc và điểm rê.")
                recovered = decode_tooltip(crop_rect(first, candidate), crop_rect(scene, candidate), recognize,
                                           upscale=upscale, invert=invert)
                reading = replace(recovered, scene=scene, selection=selection, detected=candidate)
            elif not boxes and not dark_green_lines(scene):
                reading = replace(reading, tooltip_missing=True, issue="Chưa thấy tooltip trong ảnh gốc quanh vùng quét. "
                                  "Kiểm tra điểm rê trên biểu tượng vũ khí.")
            elif boxes:
                reading = replace(reading, tooltip_missing=False,
                                  issue="Cụm tooltip gần vùng chọn chưa đứng yên. Giữ vị trí game rồi Test OCR.")
        if wait(0):
            return None
        return reading

    started = monotonic()
    attempt = 0
    reading = None
    unclear_attempts = 0
    capture_error = None
    while not wait(0):
        attempt += 1
        poll_started = monotonic()
        try:
            result = scan_once(hover_first=reading is None or not reading.unchanged)
        except WeaponFrameUnavailable as exc:
            capture_error = exc
            if previous is not None:
                reading = None
            result = None
        else:
            if result is None:
                return None
            reading = result
            usable = not reading.issue or reading.issue == UNCLEAR_OPT
            if usable and baseline is not None:
                bounds = reading.detected or selection
                before = crop_rect(baseline, bounds) if bounds is not None else baseline
                if not _has_new_tooltip_ink(before, reading.raw):
                    return replace(reading, issue="WGC đọc được thuộc tính nhưng chưa xác nhận tooltip xuất hiện sau khi rê. "
                                   "Đóng tooltip đang hiện rồi chạy lại Test OCR.")
            if usable and prior_ink is not None:
                same_ink = same_green_ink(prior_ink, green_ink(reading.raw), tolerance=0.01)
                same_text = (reading.lines, reading.skill) == (previous.lines, previous.skill)
                if same_ink and same_text and not reading.issue:
                    reading = replace(reading, issue="Thuộc tính vẫn giống kết quả trước khi bấm.", unchanged=True)
                elif same_ink or same_text:
                    reading = replace(reading, issue="Ảnh và OCR chưa cùng xác nhận thuộc tính đã đổi sau khi bấm.")

        if reading is not None and reading.issue == UNCLEAR_OPT and cfg is not None:
            if not evaluate_weapon_reading(cfg, reading).issue or unclear_attempts >= 3:
                break
            unclear_attempts += 1
            if report_poll is not None:
                report_poll(monotonic() - started, attempt, f"OPT mờ, đọc lại {unclear_attempts}/3")
            if wait(0.3):
                return None
            continue

        if previous is None:
            if (result is not None and not result.issue) or attempt >= 3:
                break
            continue

        now = monotonic()
        elapsed = now - started
        issue = reading.issue if reading is not None else str(capture_error)
        if report_poll is not None:
            report_poll(elapsed, attempt, issue)
        if (reading is not None and not issue) or elapsed >= change_timeout:
            break
        # Complete the final stable reading before a retry can reach the click gate.
        next_poll = max(0.0, WEAPON_CHANGE_POLL_INTERVAL - (now - poll_started))
        if wait(min(next_poll, change_timeout - elapsed)):
            return None

    if wait(0):
        return None
    if reading is not None:
        return reading
    assert capture_error is not None
    raise capture_error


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


def prepare_weapon_image(ink: Image.Image, upscale: float, invert: bool) -> Image.Image:
    ink = ImageOps.autocontrast(ink)
    if invert:
        ink = ImageOps.invert(ink)
    size = (round(ink.width * upscale), round(ink.height * upscale))
    return ink.resize(size, Image.Resampling.BILINEAR).convert("RGB")
