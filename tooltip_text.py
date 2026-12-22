"""Đọc chữ tooltip bằng Frida (thử nghiệm): ghi lại chuỗi game định dạng khi tooltip hiện, thay cho OCR.

Game (engine Angelica) vẽ chữ bằng Direct3D + font FreeType riêng (FTDriver3.dll), không qua DrawText/TextOut
của Windows. Nên hook chỉ ĐỌC kết quả các hàm tạo chuỗi mà game gọi từ DLL hệ thống: họ swprintf/sprintf của
msvcr80.dll, wsprintfW và MultiByteToWideChar. Hook không sửa bộ nhớ, không đổi kết quả trả về, chỉ ghi khi tool
"mở cửa sổ ghi" quanh một lần rê ô. Không bắt được tooltip hợp lệ thì tool dùng OCR như cũ.
"""
from __future__ import annotations

import atexit
import json
import re
import threading
import unicodedata
from typing import Callable, Iterable, Optional

from virtual_hover import VirtualHoverError, load_frida, process_description, window_pid

HOOK_SOURCE_LABEL = "Frida text"
# Mỗi lần rê giữ tối đa chừng này chuỗi (đủ cho một tooltip vài lần dựng lại); vượt thì bỏ, đếm vào 'dropped'.
MAX_RECORDS = 400
MAX_CHARS = 600

AGENT_SOURCE = r"""
'use strict';
const MAX_RECORDS = %(max_records)d;
const MAX_CHARS = %(max_chars)d;
const state = { armed: false, seq: 0, records: [], dropped: 0, errors: 0, lastError: '', calls: 0 };
const hooked = [];

function modOff(p) {
  try {
    const m = Process.findModuleByAddress(p);
    return m ? m.name + '+0x' + p.sub(m.base).toString(16) : p.toString();
  } catch (e) { return String(p); }
}
function readW(p, n) { try { return p.isNull() ? null : p.readUtf16String(n); } catch (e) { return null; } }
function readA(p, n) { try { return p.isNull() ? null : p.readAnsiString(n); } catch (e) { return null; } }
// Chỉ giữ chuỗi có thể là dòng tooltip: có chữ ngoài ASCII (tiếng Việt) hoặc dấu '+', '%%', '['.
function interesting(s) { return !!s && s.length >= 2 && /[^\x00-\x7f]|[+%%\[]/.test(s); }

function push(fn, fmt, out, ra) {
  state.calls++;
  if (!interesting(out)) return;
  if (state.records.length >= MAX_RECORDS) { state.dropped++; return; }
  state.records.push({ fn: fn, fmt: fmt, out: out, ra: modOff(ra), t: Date.now() });
}
function fail(e) { state.errors++; state.lastError = String(e); }

const crt = Process.findModuleByName('msvcr80.dll');
// [tên export, vị trí buf, vị trí fmt, chữ rộng?]
const PRINTF = [
  ['_vsnwprintf', 0, 2, true], ['_snwprintf', 0, 2, true], ['_swprintf', 0, 1, true], ['_vswprintf', 0, 1, true],
  ['swprintf_s', 0, 2, true], ['vswprintf_s', 0, 2, true], ['_vsnwprintf_s', 0, 3, true], ['_snwprintf_s', 0, 3, true],
  ['swprintf', 0, 1, true], ['vswprintf', 0, 1, true],
  ['sprintf', 0, 1, false], ['vsprintf', 0, 1, false], ['_snprintf', 0, 2, false], ['_vsnprintf', 0, 2, false],
  ['sprintf_s', 0, 2, false], ['vsprintf_s', 0, 2, false], ['_vsnprintf_s', 0, 3, false],
];
if (crt !== null) {
  for (const [name, bi, fi, wide] of PRINTF) {
    const addr = crt.findExportByName(name);
    if (addr === null) continue;
    Interceptor.attach(addr, {
      onEnter(args) {
        this.on = state.armed;
        if (this.on) { this.buf = args[bi]; this.fmt = args[fi]; }
      },
      onLeave() {
        if (!this.on) return;
        try {
          const rd = wide ? readW : readA;
          push(name, rd(this.fmt, 200), rd(this.buf, MAX_CHARS), this.returnAddress);
        } catch (e) { fail(e); }
      }
    });
    hooked.push('msvcr80!' + name);
  }
}
const user32 = Process.getModuleByName('user32.dll');
Interceptor.attach(user32.getExportByName('wsprintfW'), {
  onEnter(args) { this.on = state.armed; if (this.on) { this.buf = args[0]; this.fmt = args[1]; } },
  onLeave() {
    if (!this.on) return;
    try { push('wsprintfW', readW(this.fmt, 200), readW(this.buf, MAX_CHARS), this.returnAddress); } catch (e) { fail(e); }
  }
});
hooked.push('user32!wsprintfW');
const kernel32 = Process.getModuleByName('kernel32.dll');
Interceptor.attach(kernel32.getExportByName('MultiByteToWideChar'), {
  onEnter(args) {
    this.on = state.armed;
    if (this.on) { this.cp = args[0].toInt32(); this.out = args[4]; this.cap = args[5].toInt32(); }
  },
  onLeave(retval) {
    if (!this.on) return;
    try {
      const n = retval.toInt32();
      if (this.out.isNull() || this.cap === 0 || n <= 1) return;
      push('MultiByteToWideChar', 'cp' + this.cp, this.out.readUtf16String(Math.min(n, MAX_CHARS)), this.returnAddress);
    } catch (e) { fail(e); }
  }
});
hooked.push('kernel32!MultiByteToWideChar');

rpc.exports = {
  hooked() { return hooked; },
  // Mở cửa sổ ghi mới (xóa chuỗi cũ). Gọi ngay trước khi rê vào ô.
  arm() { state.records = []; state.dropped = 0; state.armed = true; state.seq++; return state.seq; },
  // Lấy chuỗi đã ghi từ lúc arm(); vẫn ghi tiếp tới lần arm()/disarm() sau.
  take() { return { seq: state.seq, records: state.records.slice(), dropped: state.dropped }; },
  disarm() { state.armed = false; state.records = []; return true; },
  stats() { return { calls: state.calls, errors: state.errors, lastError: state.lastError, seq: state.seq }; },
};
""" % {"max_records": MAX_RECORDS, "max_chars": MAX_CHARS}


# ---------------- Phân tích chuỗi (thuần Python, có unittest) ----------------

# Mã màu Angelica: '^RRGGBB' (đôi khi '^#RRGGBB'); thêm vài thẻ định dạng hay gặp.
_COLOR_RE = re.compile(r"\^#?[0-9A-Fa-f]{6}")
_TAG_RE = re.compile(r"&[^&\r\n]{0,40}&")
_SPLIT_RE = re.compile(r"\\r\\n|\\r|\\n|[\r\n\t]+")
_SPACE_RE = re.compile(r"\s+")
RANDOM_OPT_COUNT = 4  # Như bag_filter_tab: 4 dòng OPT ngẫu nhiên nằm ngay trên dòng kỹ năng phái.
SKILL_LINE_RE = re.compile(r"^\[([^\]]+)\]\s*(.+?)\s*\+\s*([1-9])$")
STAT_LINE_RE = re.compile(r"\+\s*\d{2,}|\d\s*%")


def clean_text(text: str) -> list[str]:
    """Bỏ mã màu/thẻ, tách dòng, gom khoảng trắng. Trả các dòng không rỗng."""
    if not text:
        return []
    text = unicodedata.normalize("NFC", text)
    text = _COLOR_RE.sub("", text)
    text = _TAG_RE.sub("", text)
    out = []
    for part in _SPLIT_RE.split(text):
        line = _SPACE_RE.sub(" ", part).strip()
        if line:
            out.append(line)
    return out


def _is_text_line(line: str) -> bool:
    # Bỏ chuỗi định dạng còn sót ('%s +%d'), chuỗi không có chữ cái, và đường dẫn/tên file.
    if "%" in line and re.search(r"%[-+ #0-9.]*[sdiuxXfgcSl]", line):
        return False
    if not any(ch.isalpha() for ch in line):
        return False
    if "\\" in line or ("/" in line and "." in line):
        return False
    return True


def tooltip_lines(records: Iterable[dict]) -> list[str]:
    """Các dòng chữ theo thứ tự game tạo ra. Game có thể dựng lại tooltip nhiều lần (cả tooltip của ô trước);
    dòng trùng chỉ giữ lần CUỐI để lần dựng mới nhất nằm cuối danh sách, đúng thứ tự."""
    lines = []
    for record in records:
        lines.extend(line for line in clean_text(record.get("out") or "") if _is_text_line(line))
    last = {line: i for i, line in enumerate(lines)}
    return [line for i, line in enumerate(lines) if last[line] == i]


def bag_tooltip_lines(lines: list[str], opt_count: int = RANDOM_OPT_COUNT) -> Optional[list[str]]:
    """Cắt đúng phần bộ lọc dùng: opt_count dòng chỉ số ngay trên dòng kỹ năng phái cuối cùng, cộng dòng kỹ năng.

    Trả None nếu chưa giống tooltip đồ Túi B: phải có dòng kỹ năng '[Phái] Tên +N' và đủ dòng chỉ số phía trên
    (chỉ tính từ sau dòng kỹ năng trước đó, nếu có, để không lẫn tooltip của ô khác).
    """
    skills = [i for i, line in enumerate(lines) if SKILL_LINE_RE.match(line)]
    if not skills:
        return None
    skill_idx = skills[-1]
    start = skills[-2] + 1 if len(skills) > 1 else 0
    stats = [line for line in lines[start:skill_idx] if STAT_LINE_RE.search(line)]
    if len(stats) < opt_count:
        return None
    return stats[-opt_count:] + [lines[skill_idx]]


def _norm(line: str) -> str:
    text = unicodedata.normalize("NFD", line.casefold())
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn").replace("đ", "d")
    return re.sub(r"[^0-9a-z%+\[\]]", "", text)


def compare_lines(frida: list[str], ocr: list[str]) -> tuple[int, int, list[str]]:
    """So từng dòng Frida với dòng OCR gần giống nhất (bỏ dấu, bỏ khoảng trắng).

    Trả (số dòng khớp, số dòng Frida, mô tả các dòng khác).
    """
    pool = [_norm(line) for line in ocr]
    matched = 0
    diffs = []
    for line in frida:
        key = _norm(line)
        if key in pool:
            pool.remove(key)
            matched += 1
        else:
            diffs.append(line)
    return matched, len(frida), diffs


def describe_comparison(frida: list[str], ocr: list[str]) -> str:
    matched, total, diffs = compare_lines(frida, ocr)
    text = f"khớp {matched}/{total} dòng"
    if diffs:
        text += "; Frida khác OCR: " + " ; ".join(diffs)
    return text


# ---------------- Phiên hook trong game ----------------

class TooltipTextReader:
    """Một phiên Frida riêng (không đụng phiên rê ảo) chỉ ghi chuỗi; gắn khi chạy F7, gỡ khi dừng/thoát."""

    def __init__(self, log: Callable[[str], None], *, frida_loader=load_frida, pid_of=window_pid,
                 describe=process_description):
        self._log = log
        self._frida_loader = frida_loader
        self._pid_of = pid_of
        self._describe = describe
        self._lock = threading.RLock()
        self._session = None
        self._script = None
        self._pid: Optional[int] = None
        atexit.register(self.detach, "Tool thoát.")

    @property
    def attached(self) -> bool:
        return self._script is not None

    def _api(self):
        script = self._script
        if script is None:
            raise VirtualHoverError("Frida text chưa gắn vào game hoặc đã bị gỡ.")
        return getattr(script, "exports_sync", None) or script.exports

    def attach(self, hwnd: int) -> str:
        pid = self._pid_of(hwnd)
        with self._lock:
            if self._script is not None and self._pid == pid:
                return f"Frida text đã gắn sẵn {self._describe(pid)}."
        self.detach("Đổi cửa sổ game.")
        frida = self._frida_loader()
        session = script = None
        try:
            session = frida.attach(pid)
            script = session.create_script(AGENT_SOURCE)
            script.on("message", self._on_message)
            script.load()
            session.on("detached", lambda reason, *rest: self._on_detached(session, reason))
            api = getattr(script, "exports_sync", None) or script.exports
            hooked = list(api.hooked())
        except Exception as exc:
            for cleanup in (getattr(script, "unload", None), getattr(session, "detach", None)):
                if cleanup is not None:
                    try:
                        cleanup()
                    except Exception:
                        pass
            raise VirtualHoverError(
                f"Gắn Frida text vào {self._describe(pid)} thất bại: {type(exc).__name__}: {exc}. Dùng OCR."
            ) from exc
        with self._lock:
            self._session, self._script, self._pid = session, script, pid
        message = f"Frida text: đã gắn (chỉ đọc) vào {self._describe(pid)}, hook {', '.join(hooked)}."
        self._log(message)
        return message

    def arm(self) -> None:
        """Bắt đầu ghi cho một lần rê. Lỗi không ném ra: Frida text chỉ là nguồn phụ."""
        with self._lock:
            try:
                self._api().arm()
            except Exception:
                pass

    def take(self) -> dict:
        with self._lock:
            try:
                return dict(self._api().take())
            except Exception as exc:
                return {"records": [], "dropped": 0, "error": str(exc)}

    def detach(self, reason: str = "") -> str:
        with self._lock:
            session, script, pid = self._session, self._script, self._pid
            self._session = self._script = self._pid = None
        if script is None and session is None:
            return ""
        stats = {}
        try:
            api = getattr(script, "exports_sync", None) or script.exports
            api.disarm()
            stats = dict(api.stats())
        except Exception:
            pass
        for action in (getattr(script, "unload", None), getattr(session, "detach", None)):
            if action is not None:
                try:
                    action()
                except Exception:
                    pass
        why = f" ({reason})" if reason else ""
        message = (f"Frida text: đã gỡ hook khỏi PID={pid}{why}; {stats.get('seq', 0)} lần ghi, "
                   f"lỗi trong hook={stats.get('errors', 0)}"
                   + (f" ({stats['lastError']})" if stats.get("lastError") else "") + ".")
        try:
            self._log(message)
        except Exception:
            pass
        return message

    def _on_message(self, message, _data) -> None:
        if message.get("type") == "error":
            self._log(f"Frida text: lỗi script trong game: {message.get('description')}")

    def _on_detached(self, session, reason) -> None:
        with self._lock:
            if self._session is not session:
                return
            pid = self._pid
            self._session = self._script = self._pid = None
        self._log(f"Frida text: mất kết nối với PID={pid} ({reason}); dùng OCR.")


def dump_line(slot: str, capture: dict, frida_lines: Optional[list[str]], ocr_lines: Optional[list[str]]) -> str:
    """Một dòng JSONL để chẩn đoán: chuỗi thô (kèm hàm, format, địa chỉ gọi) + kết quả phân tích + OCR."""
    return json.dumps({"slot": slot, "dropped": capture.get("dropped", 0), "error": capture.get("error"),
                       "records": capture.get("records", []), "frida": frida_lines, "ocr": ocr_lines},
                      ensure_ascii=False)
