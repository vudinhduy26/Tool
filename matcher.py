from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from config import StatRule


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
    s = text.strip().lower()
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


def _name_matches_line(rule_norm: str, line_norm: str, lenient_first_word: bool = False) -> bool:
    if not rule_norm or not line_norm:
        return False
    # 1. Khớp trực tiếp chuỗi con (có dấu cách hoặc dính liền nhau như 'BátPhương' / 'HữuPhong')
    if rule_norm in line_norm:
        return True
    if len(rule_norm) >= 5 and rule_norm.replace(" ", "") in line_norm.replace(" ", ""):
        return True

    # 2. Khớp theo từng từ liên tiếp (cho phép sai lệch OCR nhẹ ở từ >= 4 ký tự)
    r_words = rule_norm.split()
    l_words = line_norm.split()
    if not r_words or len(l_words) < len(r_words):
        return False

    for start in range(len(l_words) - len(r_words) + 1):
        window = l_words[start : start + len(r_words)]
        matches = [_word_matches(rw, lw) for rw, lw in zip(r_words, window)]
        if all(matches):
            return True
        # Với tên kỹ năng dài (>= 4 từ như 'Hữu Phượng Lai Nghi'), cho phép sai OCR tối đa 1 từ đầu (VD 'Hữu') nếu 3 từ cuối khớp
        if len(r_words) >= 4 and sum(matches) >= len(r_words) - 1 and matches[-1] and matches[-2]:
            return True
        # Tên 3 từ (VD 'Phượng Niết Bàn'): OCR hay dính dấu ']' vào từ đầu ("CöjPhurong") -> cho phép sai ĐÚNG từ đầu nếu 2 từ cuối khớp
        # CHỈ dùng cho tên kỹ năng phái (lenient_first_word=True); dòng opt thì không, vì 'hge Kháng Độc' sẽ bị nhận nhầm là 'Giảm Kháng Độc'
        if lenient_first_word and len(r_words) == 3 and matches[1] and matches[2]:
            return True
    return False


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

    norm_lines = [normalize_text(line, ignore_diacritics) for line in ocr_lines]
    line_numbers = [extract_numbers(line) for line in ocr_lines]

    used_line_indices: set[int] = set()
    line_to_match: dict[int, Tuple[StatRule, Optional[float]]] = {}
    matched_rule_indices: set[int] = set()

    for rule_idx, rule in indexed_rules:
        # Hỗ trợ dấu '|' để lọc kiểu HOẶC trên cùng 1 dòng (VD: 'Hữu Phong | Cuồng Phong' >= 3, Bắt buộc)
        rule_variants = [
            normalize_text(part, ignore_diacritics)
            for part in rule.name.split("|")
            if part.strip()
        ]
        best_candidate: Optional[Tuple[int, Optional[float]]] = None

        for line_idx, line_norm in enumerate(norm_lines):
            if line_idx in used_line_indices:
                continue
            if not any(_name_matches_line(rv, line_norm) for rv in rule_variants):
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
        summary = f"ĐẠT YÊU CẦU! Khớp {matched_count}/{effective_target} dòng."
    elif missing_required:
        summary = f"Chưa đạt ({matched_count}/{effective_target} dòng) - Thiếu bắt buộc: {', '.join(missing_required)}"
    else:
        summary = f"Chưa đạt ({matched_count}/{effective_target} dòng)"

    return EvaluationResult(
        is_match=is_match,
        matched_count=matched_count,
        target_count=effective_target,
        missing_required=missing_required,
        line_details=details,
        summary=summary,
    )
