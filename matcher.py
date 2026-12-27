from __future__ import annotations

import difflib
import json
import re
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Tuple

from bag_config import ALL_12_SECTS
from config import StatRule
from weapon_skill_catalog import weapon_skill_catalog


def strip_diacritics(text: str) -> str:
    """Bỏ dấu tiếng Việt và chuẩn hóa chữ đ/Đ."""
    text = text.replace("đ", "d").replace("Đ", "D")
    nfd = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def _normalize_game_font_typos(norm_text: str) -> str:
    """Sửa một số lỗi OCR đặc thù của font game TNGH (chữ 'ư/ự/ữ' hay bị đọc thành 'ur/yr/ru', 'c' thành 'o')."""
    replacements = {
        "luro": "luc",
        "lure": "luc",
        "luo": "luc",
        "lyrc": "luc",
        "lurc": "luc",
        "lyro": "luc",
        "lur": "luc",
        "lvc": "luc",
        "lic": "luc",
        "thurong": "thuong",
        "thureng": "thuong",
        "thueng": "thuong",
        "throng": "thuong",
        "phurong": "phuong",
        "phureng": "phuong",
        "phueng": "phuong",
        "phyrong": "phuong",
        "phugng": "phuong",
        "phong": "phuong",
        "hru": "huu",
        "hyu": "huu",
        "hiu": "huu",
        "hzu": "huu",
        "hiru": "huu",
        "huv": "huu",
        "huy": "huu",
        "hvu": "huu",
        "huo": "huu",
        "hu": "huu",
        "ngoa": "ngoai",
        "phaoh": "phach",
    }
    words = norm_text.split()
    fixed = [replacements.get(w, w) for w in words]
    return " ".join(fixed)


_DIGIT_TO_LETTER = {"8": "b", "3": "a", "0": "o", "6": "o"}


def _skill_name_key(text: str) -> str:
    # Callers separate the level first so digit corrections apply only to names.
    return "".join(
        _DIGIT_TO_LETTER.get(char, char)
        for char in strip_diacritics(text.casefold())
        if char.isalnum()
    )


def normalize_skill_name(text: str) -> str:
    key = _skill_name_key(text)
    # The client font often produces "8it Phuong" for "Bát Phương".
    return "batphuong" if key == "bitphuong" else key


def normalize_skill_sect(text: str) -> str:
    key = _skill_name_key(text)
    return "hanhson" if key == "hinhson" else key


def _edit_budget(key: str) -> int:
    return len(key) // 5


@lru_cache(maxsize=8192)
def _name_distance(observed: str, expected: str) -> int | None:
    if not observed or not expected:
        return None
    if observed == expected:
        return 0
    budget = min(_edit_budget(observed), _edit_budget(expected))
    if budget == 0 or abs(len(observed) - len(expected)) > budget:
        return None
    row = list(range(len(expected) + 1))
    for i, actual in enumerate(observed, 1):
        next_row = [i]
        for j, wanted in enumerate(expected, 1):
            next_row.append(min(row[j] + 1, next_row[-1] + 1, row[j - 1] + (actual != wanted)))
        if min(next_row) > budget:
            return None
        row = next_row
    return row[-1] if row[-1] <= budget else None


def _literal_skill_name(text: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFC", text).casefold() if char.isalnum())


def _closest_name(text: str, choices: Iterable[str], key: Callable[[str], str]) -> str | None:
    observed = key(text)
    literal = _literal_skill_name(text)
    scores = []
    seen = set()
    for choice in choices:
        spelling = _literal_skill_name(choice)
        if spelling in seen:
            continue
        seen.add(spelling)
        distance = _name_distance(observed, key(choice))
        if distance is not None:
            scores.append(((distance, literal != spelling), choice))
    if not scores:
        return None
    scores.sort()
    return scores[0][1] if len(scores) == 1 or scores[0][0] != scores[1][0] else None


def _skill_sects(extra: Iterable[str] = ()) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*ALL_12_SECTS, *weapon_skill_catalog(), *extra)))


def recognize_skill_sect(text: str, extra: Iterable[str] = ()) -> str | None:
    return _closest_name(text, _skill_sects(extra), normalize_skill_sect)


def match_skill_name(text: str, sect: str | None, choices: Iterable[str]) -> str | None:
    choices = tuple(choices)
    catalog = weapon_skill_catalog().get(sect, ())
    # A better match to a different known skill must take precedence over a filter entry.
    match = _closest_name(text, (*choices, *catalog), normalize_skill_name)
    if match is None:
        return None
    chosen = next((name for name in choices if normalize_skill_name(name) == normalize_skill_name(match)), None)
    parts = text.split(maxsplit=1)
    if chosen and len(parts) == 2 and len(parts[0]) == 1 and normalize_skill_name(parts[1]) == normalize_skill_name(chosen):
        # A leading standalone character is a separate token, not part of the name.
        return None
    return chosen


def split_skill_name(text: str, extra_sects: Iterable[str] = ()) -> tuple[str, str] | None:
    # OCR can replace the opening bracket with "(" or omit it.
    match = re.fullmatch(r"\s*[\[(]?([^\[\]()]+)[\])]\s*(.*)", text)
    if match:
        sect, skill = match.groups()
        return recognize_skill_sect(sect, extra_sects) or sect.strip(), skill.strip()

    text = unicodedata.normalize("NFC", text).lstrip().lstrip("[(").lstrip()
    ends = [i + 1 for i, char in enumerate(text) if char.isalnum()]
    candidates = []
    for sect in _skill_sects(extra_sects):
        expected = normalize_skill_sect(sect)
        size = len(expected)
        budget = _edit_budget(expected)
        for length in range(max(1, size - budget), min(len(ends) - 1, size + budget) + 1):
            end = ends[length - 1]
            distance = _name_distance(normalize_skill_sect(text[:end]), expected)
            if distance is not None:
                # Prefer a word boundary when two splits require the same edits.
                candidates.append(((distance, text[end].isalnum()), sect, end))
    candidates.sort()
    if not candidates or (len(candidates) > 1 and candidates[0][0] == candidates[1][0]):
        return None
    _, sect, end = candidates[0]
    skill = text[end:].strip()
    if skill[:1] in ("j", "J", "I", "l"):
        without_closer = skill[1:].lstrip()
        catalog = weapon_skill_catalog().get(sect, ())
        if without_closer and (
            skill[0] in "jJ" or skill[1].isspace() or skill[1].isupper()
            or (_closest_name(without_closer, catalog, normalize_skill_name)
                and not _closest_name(skill, catalog, normalize_skill_name))
        ):
            skill = without_closer
    return (sect, skill) if skill else None


def _fix_digit_in_word(norm_text: str) -> str:
    """OCR hay đọc chữ thành số khi nằm LẪN trong từ (VD: 'Bát' -> '8it/8át', 'Nhật' -> 'Nh3t'). Chỉ sửa từ có cả chữ lẫn số; số thuần giữ nguyên."""
    out = []
    for w in norm_text.split():
        if any(ch.isalpha() for ch in w) and any(ch.isdigit() for ch in w):
            w = "".join(_DIGIT_TO_LETTER.get(ch, ch) for ch in w)
        # OCR hay đọc chữ 'N' đầu từ thành 'fl' / 'rl' / 'cl' / 'nl' ("Niết" -> "fliet", "Nga" -> "rlga", "Nguyên" -> "clguyen").
        # Tiếng Việt KHÔNG có từ nào bắt đầu bằng các cặp này -> đổi lại thành 'n' là an toàn.
        if len(w) >= 3 and w[:2] in ("fl", "rl", "cl", "nl"):
            w = "n" + w[2:]
        out.append(w)
    return " ".join(out)


def normalize_text(text: str, ignore_diacritics: bool = True) -> str:
    # NFC: tên nhập/dán có thể là Unicode tổ hợp (chữ + dấu rời), chuỗi Frida của game là dựng sẵn.
    s = unicodedata.normalize("NFC", text).strip().lower()
    if ignore_diacritics:
        s = strip_diacritics(s)
    # Giữ chữ, số và khoảng trắng
    s = re.sub(r"[^\w\s]", " ", s, flags=re.UNICODE)
    s = re.sub(r"\s+", " ", s).strip()
    if ignore_diacritics:
        s = _fix_digit_in_word(s)
        s = _normalize_game_font_typos(s)
    return s


def extract_numbers(text: str) -> List[float]:
    """Trích xuất các giá trị số trên một dòng thuộc tính (hỗ trợ +500, 12.5%, 1,200)."""
    # Sửa lỗi OCR hay nhầm dấu + hoặc số
    cleaned = text.replace(",", ".")
    # Tìm số thực hoặc số nguyên (bỏ qua số nằm trong tên nếu có)
    matches = re.findall(r"[+-]?\s*\d+(?:\.\d+)?", cleaned)
    nums: List[float] = []
    for m in matches:
        try:
            nums.append(abs(float(m.replace(" ", ""))))
        except ValueError:
            continue
    return nums


def _is_subsequence(short: str, long: str) -> bool:
    it = iter(long)
    return all(ch in it for ch in short)


def _word_matches(rule_word: str, line_word: str) -> bool:
    if rule_word == line_word:
        return True
    # Xử lý trường hợp OCR bỏ sót 1 nguyên âm có dấu kép tiếng Việt (VD: 'lực' -> 'lc', 'nội' -> 'ni', 'đạo' -> 'do')
    if (
        len(line_word) >= 2
        and len(rule_word) - len(line_word) == 1
        and rule_word[0] == line_word[0]
        and rule_word[-1] == line_word[-1]
        and _is_subsequence(line_word, rule_word)
    ):
        return True
    # OCR hay cắt cụt chữ cuối có dấu (VD: 'thu' -> 'th', 'noi' -> 'no'): chấp nhận khi từ đọc được là TIỀN TỐ dài >= 2
    # của từ rule và chỉ thiếu đúng 1 ký tự (không áp dụng cho từ 1 ký tự để tránh nhầm)
    if len(line_word) >= 2 and len(rule_word) - len(line_word) == 1 and rule_word.startswith(line_word):
        return True
    # Với từ 3 ký tự (VD: 'luc' vs 'lue'/'lyc'/'lrc', 'dao' vs 'dac'/'dae', 'bat' vs 'bit', 'huu' vs 'hru'):
    # Cho phép sai đúng 1 ký tự nếu CÙNG độ dài 3 và CÙNG chữ cái đầu (tránh tuyệt đối nhầm 'noi'<->'ngoai' hay 'hoa'<->'tho')
    if len(rule_word) == 3 and len(line_word) == 3 and rule_word[0] == line_word[0]:
        same_pos = sum(1 for a, b in zip(rule_word, line_word) if a == b)
        if same_pos >= 2:
            return True
    # Từ ngắn (<= 3 ký tự) không dùng fuzzy tỷ lệ tự do để tránh nhầm 'noi' <-> 'ngoai'
    if len(rule_word) <= 3 or len(line_word) <= 3:
        return False
    # Độ dài lệch quá 2 ký tự thì bỏ qua
    if abs(len(rule_word) - len(line_word)) > 2:
        return False
    ratio = difflib.SequenceMatcher(None, rule_word, line_word).ratio()
    return ratio >= 0.80


# Chữ đứng sau trị số nhưng không thuộc tên OPT: 'Kỹ năng Võ Học + 1 cấp', 'Tốc độ cưỡi + 2 mét/giây (Chưa có hiệu quả)'.
_UNIT_TAIL_RE = re.compile(r"(?:\s*(?:điểm|cấp|lần|mét/giây))?\s*(?:\([^)]*\)\s*)?", re.IGNORECASE)


def opt_name(line: str) -> str:
    """Tên OPT hoặc kỹ năng của một dòng, bỏ '[Phái]', dấu, trị số và đơn vị. Tên có trị số ở giữa thì ghép hai phần lại."""
    text = unicodedata.normalize("NFC", line).strip()
    bracket = re.match(r"[\[(]([^\[\]()]*)[\])]\s*", text)
    if bracket:
        text = text[bracket.end():] if any(ch.isalpha() for ch in text[bracket.end():]) else bracket[1]
    number = re.search(r"\s*[+\-]|(?<!\w)\d[\d.,]*(?!\w)", text)
    if number is None:
        return text
    head = text[:number.start()].strip()
    # Trị số có thể bị tách ('27 10') hoặc đọc lẫn chữ ('1 66B'): bỏ mọi từ dính số.
    tail = re.sub(r"^[\s+\-]*(?:[^\s%]*\d[^\s%]*[\s%]*)*", "", text[number.start():])
    return head if head and _UNIT_TAIL_RE.fullmatch(tail) else f"{head} {tail}".strip()


@lru_cache(maxsize=2)
def _game_opt_names(ignore_diacritics: bool) -> frozenset[str]:
    """Tên mọi OPT của game, để cách so gần đúng không gộp hai OPT có thật ('Nội Lực ngoài...', 'Thể Lực ngoài...')."""
    data = json.loads(Path(__file__).with_name("item_addons.json").read_text(encoding="utf-8"))
    names = (opt_name(style.replace("%%", "%").replace("%d", "1")) for _group, style in data.values())
    return frozenset(filter(None, (normalize_text(name, ignore_diacritics) for name in names)))


def _name_matches_line(rule_norm: str, line_norm: str, game_names: frozenset[str] = frozenset()) -> bool:
    """Hai TÊN đã chuẩn hóa có phải một không. So trọn tên: 'Cương Trực' không phải 'Tỷ lệ nhân vật Cương Trực'."""
    if not rule_norm or not line_norm:
        return False
    # 1. Trùng nhau, kể cả viết dính liền như 'BátPhương' / 'HữuPhong'
    if rule_norm.replace(" ", "") == line_norm.replace(" ", ""):
        return True
    if rule_norm in game_names and line_norm in game_names:
        return False

    # 2. Khớp từng từ (cho phép sai lệch OCR nhẹ ở từ >= 4 ký tự)
    r_words, l_words = rule_norm.split(), line_norm.split()
    if len(r_words) != len(l_words):
        return False
    matches = [_word_matches(rw, lw) for rw, lw in zip(r_words, l_words)]
    # Với tên kỹ năng dài (>= 4 từ như 'Hữu Phượng Lai Nghi'), cho phép sai OCR tối đa 1 từ đầu (VD 'Hữu') nếu 3 từ cuối khớp
    return all(matches) or len(r_words) >= 4 and all(matches[1:])


@dataclass
class LineMatchDetail:
    line_index: int
    raw_line: str
    matched_rule: Optional[StatRule] = None
    detected_value: Optional[float] = None


@dataclass
class EvaluationResult:
    is_match: bool
    matched_count: int
    target_count: int
    missing_required: List[str] = field(default_factory=list)
    line_details: List[LineMatchDetail] = field(default_factory=list)
    summary: str = ""


def evaluate_ocr_lines(
    ocr_lines: List[str],
    rules: List[StatRule],
    min_matched_rules: int,
    ignore_diacritics: bool = True,
) -> EvaluationResult:
    """
    Kiểm tra xem danh sách dòng OCR đọc được có thỏa mãn điều kiện dừng không.
    Mỗi dòng OCR chỉ được ghép tối đa với 1 rule (hỗ trợ trường hợp yêu cầu 2 dòng trùng tên).
    """
    active_rules = [r for r in rules if r.enabled and r.name.strip()]
    if not active_rules:
        return EvaluationResult(
            is_match=False,
            matched_count=0,
            target_count=min_matched_rules,
            line_details=[LineMatchDetail(i, line) for i, line in enumerate(ocr_lines)],
            summary="Chưa có điều kiện thuộc tính nào được bật.",
        )

    # Ưu tiên ghép rule bắt buộc và rule có min_value cao hơn trước
    indexed_rules = list(enumerate(active_rules))
    indexed_rules.sort(
        key=lambda item: (
            not item[1].required,
            -(item[1].min_value if item[1].min_value is not None else -1.0),
            -len(item[1].name),
        )
    )

    line_names = [normalize_text(opt_name(line), ignore_diacritics) for line in ocr_lines]
    game_names = _game_opt_names(ignore_diacritics)
    line_numbers = [extract_numbers(line) for line in ocr_lines]

    used_line_indices: set[int] = set()
    line_to_match: dict[int, Tuple[StatRule, Optional[float]]] = {}
    matched_rule_indices: set[int] = set()

    for rule_idx, rule in indexed_rules:
        # Hỗ trợ dấu '|' để lọc kiểu HOẶC trên cùng 1 dòng (VD: 'Hữu Phong | Cuồng Phong' >= 3, Bắt buộc)
        rule_variants = [
            normalize_text(opt_name(part), ignore_diacritics)
            for part in rule.name.split("|")
            if part.strip()
        ]
        best_candidate: Optional[Tuple[int, Optional[float]]] = None

        for line_idx, line_name in enumerate(line_names):
            if line_idx in used_line_indices:
                continue
            if not any(_name_matches_line(rv, line_name, game_names) for rv in rule_variants):
                continue

            nums = line_numbers[line_idx]
            val = max(nums) if nums else None

            if rule.min_value is not None and rule.min_value > 0:
                if val is None or val < rule.min_value:
                    continue

            # Nếu có nhiều dòng cùng khớp, chọn dòng có giá trị lớn nhất (hoặc dòng đầu tiên)
            if best_candidate is None:
                best_candidate = (line_idx, val)
            else:
                prev_val = best_candidate[1] or 0.0
                cur_val = val or 0.0
                if cur_val > prev_val:
                    best_candidate = (line_idx, val)

        if best_candidate is not None:
            chosen_idx, chosen_val = best_candidate
            used_line_indices.add(chosen_idx)
            matched_rule_indices.add(rule_idx)
            line_to_match[chosen_idx] = (rule, chosen_val)

    missing_required = [
        r.name for idx, r in enumerate(active_rules) if r.required and idx not in matched_rule_indices
    ]

    matched_count = len(matched_rule_indices)
    effective_target = min(max(1, min_matched_rules), len(active_rules))
    is_match = (len(missing_required) == 0) and (matched_count >= effective_target)

    details: List[LineMatchDetail] = []
    for i, raw in enumerate(ocr_lines):
        if i in line_to_match:
            r, v = line_to_match[i]
            details.append(LineMatchDetail(i, raw, matched_rule=r, detected_value=v))
        else:
            details.append(LineMatchDetail(i, raw))

    if is_match:
        summary = f"ĐẠT YÊU CẦU! Khớp {matched_count} dòng (cần ≥ {effective_target})."
    elif missing_required:
        summary = (f"Chưa đạt: khớp {matched_count} dòng (cần ≥ {effective_target}) - "
                   f"Thiếu bắt buộc: {', '.join(missing_required)}")
    else:
        summary = f"Chưa đạt: khớp {matched_count} dòng (cần ≥ {effective_target})"

    return EvaluationResult(
        is_match=is_match,
        matched_count=matched_count,
        target_count=effective_target,
        missing_required=missing_required,
        line_details=details,
        summary=summary,
    )
