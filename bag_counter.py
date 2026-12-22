"""Bộ đếm 'Dùng X/130' của Túi B đọc bằng Frida (chỉ đọc), thay cho OCR khi đã kiểm chứng đúng nguồn.

Giao diện túi của game ghép số ô bằng _vswprintf(buf, L"%d/%d", ...) mỗi khung hình khi cửa sổ đang vẽ. Bản dò ngày
22/12 thấy "13/130" (Túi B) ở một chỗ gọi, "0/100" (Túi Đế Vương) ở chỗ gọi khác. Agent (tooltip_text.AGENT_SOURCE)
ghi hai số theo từng chỗ gọi; module này:

- KIỂM CHỨNG nguồn trước khi tin: đúng MỘT chỗ gọi chỉ vẽ đúng một giá trị trong lúc dò và giá trị đó bằng 'Dùng X/T'
  đọc bằng OCR cùng lúc. Không khớp, nhiều nguồn trùng, hoặc không đọc được OCR → không dùng Frida (vẫn OCR như cũ).
- Chỉ trả số MỚI: game phải vẽ lại trong FRESH_MS gần nhất (túi đóng, game thu nhỏ, sai PID → không có số mới → None,
  KHÔNG bao giờ trả số cũ hay coi thiếu là 0) và tổng phải đúng sức chứa đã kiểm chứng.
- Cho biết số đã đứng yên bao lâu (stable_ms) để chờ ổn định theo sự kiện thay vì chờ cố định.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Callable, Optional

COUNTER_TTL_MS = 4000      # Hook tự gỡ nếu tool không hỏi số trong chừng này (lúc đang rê từng ô thì không hook).
DISCOVER_S = 1.0           # Thời gian ghi mọi nguồn '%d/%d' để tìm nguồn Túi B.
MIN_DISCOVER_HITS = 3      # Nguồn phải được vẽ lại ít nhất chừng này lần trong lúc dò (cửa sổ đang mở, số đang sống).
FRESH_MS = 1500            # Số phải được game vẽ trong chừng này gần nhất mới được dùng.
FIRST_SAMPLE_S = 2.0       # Sau khi gắn lại hook, chờ tối đa chừng này cho lần vẽ đầu.
POLL_S = 0.05
MAX_VERIFY_TRIES = 3
AMBIGUOUS_MS = 150         # Hai giá trị cùng sức chứa đều vừa được vẽ trong chừng này → hai ô chứa lẫn nhau, chưa dùng.
MAX_REVERIFY = 2           # Mất số giữa chừng: kiểm chứng lại với OCR tối đa chừng này lần mỗi lượt F7.

_PAIR_RE = re.compile(r"^(\d{1,6})/(\d{1,6})$")


def parse_pair(text) -> Optional[tuple[int, int]]:
    m = _PAIR_RE.match(str(text or "").strip())
    if not m:
        return None
    used, total = int(m.group(1)), int(m.group(2))
    if total <= 0 or used < 0 or used > total:
        return None
    return used, total


def pick_source(sources, ocr: Optional[tuple[int, int]], *, min_hits: int = MIN_DISCOVER_HITS):
    """Chọn nguồn Túi B trong kết quả dò. Trả (nguồn, '') hoặc (None, lý do)."""
    if ocr is None:
        return None, "chưa đọc được 'Dùng X/T' bằng OCR để đối chiếu"
    want = f"{int(ocr[0])}/{int(ocr[1])}"
    same_total = f"/{int(ocr[1])}"
    seen = []
    matches = []
    for src in sources or []:
        if not isinstance(src, dict):
            continue
        values = src.get("values") or {}
        seen.append(f"{src.get('ra')}={'|'.join(sorted(values)) or src.get('out')}")
        # Chỉ xét số cùng sức chứa: một chỗ gọi dùng chung có thể vẽ cả ô chứa khác (sức chứa khác), bị lọc khi theo dõi.
        mine = {v for v in values if str(v).endswith(same_total)}
        if int(src.get("n") or 0) < min_hits or mine != {want} or parse_pair(want) is None:
            continue
        matches.append(src)
    if len(matches) == 1:
        return matches[0], ""
    if not matches:
        return None, (f"không có nguồn '%d/%d' nào chỉ vẽ đúng {want} như OCR"
                      + (f" (thấy: {', '.join(seen[:8])})" if seen else " (không thấy nguồn nào: túi đóng?)"))
    return None, f"nhiều nguồn cùng vẽ {want}: " + ", ".join(str(s.get("ra")) for s in matches)


@dataclass
class CounterSample:
    used: int
    total: int
    age_ms: int       # Game vẽ số này cách đây bao lâu.
    stable_ms: int    # Số đứng yên bao lâu (tính từ lúc đổi gần nhất hoặc từ lúc gắn hook).
    source: str

    def pair(self) -> tuple[int, int]:
        return self.used, self.total


class BagCounter:
    """Bộ đếm Túi B qua phiên Frida text của F7. Mọi lỗi → None (không dùng Frida), không ném."""

    def __init__(self, reader, log: Callable[[str], None], wait: Callable[[float], bool]):
        self._reader = reader
        self._log = log
        self._wait = wait  # wait(s) -> True nếu bị dừng (Event.wait của F7).
        self.addr: Optional[str] = None
        self.source = ""
        self.total: Optional[int] = None
        self.tries = 0
        self.problem = ""
        self.last_reason = ""
        self.reverify_left = MAX_REVERIFY
        self._warned = set()

    @property
    def verified(self) -> bool:
        return self.addr is not None

    def _call(self, name: str, *args):
        try:
            result = self._reader.counter_call(name, *args)
        except Exception as exc:
            return {"error": str(exc)}
        return result

    def verify(self, read_ocr: Callable[[], Optional[tuple[int, int]]]) -> bool:
        """Dò mọi nguồn '%d/%d' trong DISCOVER_S, chọn nguồn khớp 'Dùng' OCR (đọc trước VÀ sau lúc dò)."""
        if self.verified or self.tries >= MAX_VERIFY_TRIES:
            return self.verified
        self.tries += 1
        problem = self._call("counter_problem")
        if not isinstance(problem, str):
            self.problem = f"agent không hỗ trợ bộ đếm ({problem})"
            self.tries = MAX_VERIFY_TRIES
            self._log(f"Bộ đếm Frida: {self.problem}; dùng OCR.")
            return False
        if problem:
            self.problem = problem
            self.tries = MAX_VERIFY_TRIES
            self._log(f"Bộ đếm Frida: {problem}; dùng OCR.")
            return False
        before = read_ocr()
        if self._call("counter_discover", COUNTER_TTL_MS) is not True:
            self.problem = "không gắn được hook dò"
            self._log(f"Bộ đếm Frida: {self.problem}; dùng OCR.")
            return False
        if self._wait(DISCOVER_S):
            return False
        snap = self._call("counter_read", COUNTER_TTL_MS)
        after = read_ocr()
        sources = snap.get("sources") if isinstance(snap, dict) else None
        if before != after:
            src, why = None, f"'Dùng' OCR đổi trong lúc dò ({_txt(before)} → {_txt(after)})"
        else:
            src, why = pick_source(sources, after)
        if src is None:
            self.problem = why
            self._call("counter_stop")
            self._log(f"Bộ đếm Frida: chưa kiểm chứng được nguồn Túi B ({why}), lần {self.tries}/{MAX_VERIFY_TRIES}; "
                      "dùng OCR.")
            return False
        if self._call("counter_watch", str(src["addr"]), COUNTER_TTL_MS, int(after[1])) is not True:
            self.problem = "không gắn được hook theo dõi"
            self._log(f"Bộ đếm Frida: {self.problem}; dùng OCR.")
            return False
        self.addr, self.source, self.total = str(src["addr"]), str(src.get("ra")), int(after[1])
        others = ", ".join(f"{s.get('ra')}={s.get('out')}" for s in sources if s is not src and isinstance(s, dict))
        self._log(f"Bộ đếm Frida: đã kiểm chứng nguồn Túi B {self.source} = {src.get('out')} khớp OCR "
                  f"'Dùng {_txt(after)}' ({src.get('n')} lần vẽ/{DISCOVER_S:.0f} s)"
                  + (f"; nguồn khác (không dùng): {others}" if others else "") + ".")
        return True

    def read(self) -> Optional[CounterSample]:
        """Số mới nhất của nguồn đã kiểm chứng, hoặc None nếu trong FIRST_SAMPLE_S không có số MỚI hợp lệ (không bao
        giờ trả số cũ, không coi thiếu là 0). Lý do lần hỏng cuối ở last_reason."""
        if not self.verified:
            return None
        deadline = time.monotonic() + FIRST_SAMPLE_S
        while True:
            snap = self._call("counter_read", COUNTER_TTL_MS)
            sample, reason = self._sample(snap)
            if sample is not None:
                self.last_reason = ""
                return sample
            self.last_reason = reason
            if reason == "lỗi agent" or time.monotonic() >= deadline or self._wait(POLL_S):
                return None

    def reset(self) -> None:
        """Bỏ nguồn đã kiểm chứng để kiểm chứng lại từ đầu (dò + đối chiếu OCR)."""
        self._call("counter_stop")
        self.addr = None
        self.source = ""
        self.total = None
        self.tries = 0

    def _warn_once(self, key: str, message: str) -> None:
        if key not in self._warned:
            self._warned.add(key)
            self._log(message)

    def _sample(self, snap) -> tuple[Optional[CounterSample], str]:
        if not isinstance(snap, dict) or snap.get("error"):
            return None, "lỗi agent"
        now, armed = int(snap.get("now", 0)), int(snap.get("armedAt", 0))
        for src in snap.get("sources") or []:
            if not isinstance(src, dict) or str(src.get("addr")) != self.addr:
                continue
            pair = parse_pair(src.get("out"))
            last = int(src.get("last", 0))
            if pair is None or last < armed or now - last > FRESH_MS:
                return None, "game không vẽ số mới"
            if pair[1] != self.total:
                self._warn_once(f"cap:{src.get('out')}", f"⚠ Bộ đếm Frida: nguồn {self.source} vẽ {src.get('out')} "
                                f"(sức chứa khác {self.total}); không dùng số này.")
                return None, f"nguồn vẽ {src.get('out')} (sức chứa khác {self.total})"
            recent = src.get("recent") if isinstance(src.get("recent"), dict) else {}
            live = sorted(v for v, t in recent.items()
                          if now - int(t) <= AMBIGUOUS_MS and (parse_pair(v) or (0, None))[1] == self.total)
            if len(live) > 1:
                self._warn_once(f"amb:{'|'.join(live)}", f"⚠ Bộ đếm Frida: nguồn {self.source} đang vẽ cùng lúc "
                                f"{', '.join(live)} (có thể hai ô chứa); chờ, chưa dùng.")
                return None, f"nguồn đang vẽ cùng lúc {', '.join(live)}"
            stable = now - max(int(src.get("changed", 0)), armed)
            return CounterSample(pair[0], pair[1], now - last, stable, self.source), ""
        return None, "game không vẽ số mới"

    def stop(self) -> None:
        if self.verified:
            self._call("counter_stop")


def _txt(pair) -> str:
    return f"{pair[0]}/{pair[1]}" if pair else "không đọc được"
