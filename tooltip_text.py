"""Đọc chữ tooltip bằng Frida (thử nghiệm): ghi lại chuỗi Lua game tạo khi tooltip hiện, thay cho OCR.

Game (engine Angelica) vẽ chữ bằng Direct3D + font FreeType riêng (FTDriver3.dll), không qua DrawText/TextOut
của Windows. Mô tả món đồ được dựng bằng script Lua 5.1 (UTF-8): 4 dòng OPT ghép bằng toán tử '..', chỉ số
định dạng bằng string.format. Bản dò trên game thật (22/12) cho thấy họ sprintf của msvcr80 chỉ thấy dòng kỹ
năng và từng con số, không thấy dòng OPT; MultiByteToWideChar chỉ thấy tên file GBK. Nên hook đặt ở luaS_newlstr
(hàm Lua tạo mọi chuỗi, kể cả kết quả '..' và string.format), tìm theo chữ ký byte ở luaV_concat.

Hook chỉ ĐỌC (không sửa bộ nhớ, không đổi kết quả), chỉ gắn trong lúc tool rê một ô (arm → take) và tự gỡ sau
ARM_TTL_MS. Không bắt được tooltip hợp lệ thì tool dùng OCR như cũ.
"""
from __future__ import annotations

import atexit
import json
import re
import threading
import unicodedata
from typing import Callable, Iterable, Optional

from frida_session import OwnSession, attach_hint
from layout_source import LayoutReader
from quantity_source import QuantityReader
from virtual_hover import VirtualHoverError, load_frida, process_description, window_pid

HOOK_SOURCE_LABEL = "Frida text"
# Giữ chừng này chuỗi MỚI NHẤT mỗi lần rê (vòng tròn: tooltip dựng sau cùng không bị mất); cũ hơn bị bỏ.
MAX_RECORDS = 400
MAX_CHARS = 4000
# Hook Lua tự gỡ nếu tool không lấy kết quả trong thời gian này (tool treo/dừng giữa chừng).
ARM_TTL_MS = 10000

AGENT_SOURCE = r"""
'use strict';
const MAX_RECORDS = %(max_records)d;
const MAX_CHARS = %(max_chars)d;
const ARM_TTL_MS = %(arm_ttl_ms)d;
const state = { armed: false, seq: 0, records: [], dropped: 0, errors: 0, lastError: '', calls: 0, timer: null };
const hooked = [];
const main = Process.enumerateModules()[0];

function modOff(p) {
  try {
    const m = Process.findModuleByAddress(p);
    return m ? m.name + '+0x' + p.sub(m.base).toString(16) : p.toString();
  } catch (e) { return String(p); }
}
// Chỉ giữ chuỗi có thể là dòng tooltip: có chữ ngoài ASCII (tiếng Việt) hoặc dấu '+', '%%', '['.
function interesting(s) { return !!s && s.length >= 2 && /[^\x00-\x7f]|[+%%\[]/.test(s); }
function fail(e) { state.errors++; state.lastError = String(e); }

// luaV_concat: 'call luaS_newlstr; add esp,0xc; mov [ebx],eax; mov dword [ebx+8],LUA_TSTRING'. Duy nhất trong exe.
const CONCAT_SITE = 'e8 ?? ?? ?? ?? 83 c4 0c 89 03 c7 43 08 04 00 00 00';
// Đầu luaS_newlstr có bước băm Lua 5.1: 'step = (l >> 5) + 1' = 'shr ecx,5; add ecx,1'.
const HASH_STEP = [0xc1, 0xe9, 0x05, 0x83, 0xc1, 0x01];

function findNewlstr() {
  const sites = [];
  for (const r of main.enumerateRanges('r-x')) {
    for (const m of Memory.scanSync(r.base, r.size, CONCAT_SITE)) sites.push(m.address);
  }
  if (sites.length !== 1) return { error: 'tìm thấy ' + sites.length + ' chỗ gọi luaS_newlstr trong luaV_concat (cần đúng 1)' };
  const target = sites[0].add(5).add(sites[0].add(1).readS32());
  const head = new Uint8Array(target.readByteArray(0x30));
  for (let i = 0; i + HASH_STEP.length <= head.length; i++) {
    if (HASH_STEP.every((b, j) => head[i + j] === b)) return { addr: target, site: sites[0] };
  }
  return { error: 'hàm tại ' + modOff(target) + ' không giống luaS_newlstr' };
}

const newlstr = findNewlstr();
let listener = null;
if (newlstr.addr) hooked.push('luaS_newlstr@' + modOff(newlstr.addr));

function onEnter(args) {
  if (!state.armed) return;
  state.calls++;
  const len = args[2].toInt32();
  if (len < 4 || len > MAX_CHARS) return;
  let s;
  try { s = args[1].readUtf8String(len); } catch (e) { return; }  // Chuỗi GBK (tên file...) không phải UTF-8: bỏ.
  if (!interesting(s)) return;
  if (state.records.length >= MAX_RECORDS) { state.records.shift(); state.dropped++; }
  state.records.push({ fn: 'luaS_newlstr', fmt: null, out: s, ra: modOff(this.returnAddress), t: Date.now() });
}

// ---------------- Bộ đếm 'Dùng X/130' ----------------
// Giao diện túi (mã C++) ghép số ô bằng _vswprintf(buf, L"%%d/%%d", va_list) của msvcr80 MỖI KHUNG HÌNH khi cửa sổ
// đang vẽ (bản dò 22/12: "13/130" tại xajh.exe+0x98c55, Túi Đế Vương "0/100" tại chỗ gọi khác). Hai số đọc thẳng từ
// va_list ngay lúc vào hàm: không cần onLeave, không sửa gì. Chỉ gắn khi tool hỏi và tự gỡ sau ttl không hỏi.
// Nguồn (chỗ gọi) phải được Python đối chiếu với 'Dùng' OCR trước khi tin.
const CRT = Process.findModuleByName('msvcr80.dll');
let VSWP = null;
try { if (CRT) VSWP = CRT.getExportByName('_vswprintf'); } catch (e) {}
const MAX_SOURCES = 64;
// Chỗ gọi của Túi B là hàm ghép chuỗi DÙNG CHUNG: cùng địa chỉ trả về còn ghép '%%d', '%%I64d', '^%%02X%%02X%%02X'
// (màu, VD ^FFFFFF = 255,255,255)... (bản dò 08:09). Nên LUÔN lọc định dạng '%%d/%%d', và khi theo dõi lọc cả sức chứa.
const RECENT_MAX = 8;
const ctr = { listener: null, ra: null, total: null, timer: null, armedAt: 0, fmtOk: new Map(), src: {}, nsrc: 0,
              calls: 0, errors: 0, lastError: '' };

function pairFmt(p) {
  const k = p.toString();
  let ok = ctr.fmtOk.get(k);
  if (ok === undefined) {
    try { ok = p.readUtf16String(6) === '%%d/%%d'; } catch (e) { ok = false; }
    if (ctr.fmtOk.size < 4096) ctr.fmtOk.set(k, ok);
  }
  return ok;
}
function ctrOnEnter(args) {
  ctr.calls++;
  const ra = this.returnAddress;
  if (ctr.ra !== null && !ra.equals(ctr.ra)) return;
  if (!pairFmt(args[1])) return;
  let a, b;
  try { const va = args[2]; a = va.readS32(); b = va.add(4).readS32(); } catch (e) { ctr.errors++; ctr.lastError = String(e); return; }
  if (ctr.total !== null && b !== ctr.total) return;  // Cùng chỗ gọi, '%%d/%%d' của ô chứa khác (sức chứa khác).
  const now = Date.now();
  const key = ra.toString();
  const out = a + '/' + b;
  let s = ctr.src[key];
  if (!s) {
    if (ctr.nsrc >= MAX_SOURCES) return;
    ctr.nsrc++;
    s = ctr.src[key] = { ra: modOff(ra), addr: key, out: out, n: 0, first: now, last: now, changed: now, changes: 0,
                         values: {} };
  }
  s.n++; s.last = now;
  if (s.out !== out) { s.out = out; s.changed = now; s.changes++; }
  if (ctr.ra !== null) {  // Theo dõi: lần vẽ gần nhất của từng giá trị, để Python thấy nếu hai số cùng được vẽ.
    if (!s.recent) s.recent = {};
    if (s.recent[out] === undefined && Object.keys(s.recent).length >= RECENT_MAX) s.recent = {};
    s.recent[out] = now;
  }
  if (ctr.ra === null && (s.values[out] !== undefined || Object.keys(s.values).length < 16)) s.values[out] = (s.values[out] || 0) + 1;
}
function ctrUnhook() {
  if (ctr.timer !== null) { clearTimeout(ctr.timer); ctr.timer = null; }
  if (ctr.listener !== null) { ctr.listener.detach(); ctr.listener = null; }
}
// Gắn (nếu chưa) và gia hạn ttl. Gắn mới thì xóa số cũ: chỉ trả số game vẽ SAU lúc gắn.
function ctrArm(ttl) {
  if (VSWP === null) return false;
  if (ctr.listener === null) {
    ctr.src = {}; ctr.nsrc = 0; ctr.armedAt = Date.now();
    ctr.listener = Interceptor.attach(VSWP, { onEnter: ctrOnEnter });
  }
  if (ctr.timer !== null) clearTimeout(ctr.timer);
  ctr.timer = setTimeout(ctrUnhook, Math.max(500, ttl | 0));
  return true;
}
function ctrSnapshot() {
  return { now: Date.now(), armedAt: ctr.armedAt, hooked: ctr.listener !== null, calls: ctr.calls, errors: ctr.errors,
           lastError: ctr.lastError, sources: Object.keys(ctr.src).map(k => ctr.src[k]) };
}

function unhook() {
  state.armed = false;
  if (state.timer !== null) { clearTimeout(state.timer); state.timer = null; }
  if (listener !== null) { listener.detach(); listener = null; }
}

rpc.exports = {
  hooked() { return hooked; },
  problem() { return newlstr.error || ''; },
  // Mở cửa sổ ghi mới (xóa chuỗi cũ) và gắn hook Lua. Gọi ngay trước khi rê vào ô.
  // clear=false: chỉ gia hạn hook, GIỮ chuỗi đã ghi (tooltip dựng muộn sau lần chờ trước vẫn còn).
  arm(clear) {
    if (!newlstr.addr) return 0;
    if (clear !== false) { state.records = []; state.dropped = 0; }
    state.seq++;
    try {
      if (listener === null) listener = Interceptor.attach(newlstr.addr, { onEnter: onEnter });
    } catch (e) { fail(e); return 0; }
    state.armed = true;
    if (state.timer !== null) clearTimeout(state.timer);
    state.timer = setTimeout(unhook, ARM_TTL_MS);
    return state.seq;
  },
  // Lấy chuỗi đã ghi từ lúc arm(); vẫn ghi tiếp tới lần arm()/disarm() hoặc hết ARM_TTL_MS.
  take() { return { seq: state.seq, records: state.records.slice(), dropped: state.dropped }; },
  disarm() { unhook(); ctrUnhook(); state.records = []; return true; },
  // ----- Bộ đếm '%%d/%%d' -----
  counterProblem() { return VSWP === null ? 'không thấy msvcr80!_vswprintf' : ''; },
  // Ghi MỌI chỗ gọi '%%d/%%d' (để tìm và kiểm chứng nguồn Túi B). Xóa số cũ.
  counterDiscover(ttl) { ctrUnhook(); ctr.ra = null; ctr.total = null; try { return ctrArm(ttl); } catch (e) { ctr.lastError = String(e); return false; } },
  // Chỉ ghi đúng một chỗ gọi đã kiểm chứng (so địa chỉ trả về), đúng định dạng '%%d/%%d' và đúng sức chứa. Xóa số cũ.
  counterWatch(addr, ttl, total) { ctrUnhook(); ctr.ra = ptr(addr); ctr.total = total ? (total | 0) : null; try { return ctrArm(ttl); } catch (e) { ctr.lastError = String(e); return false; } },
  // Gia hạn (gắn lại nếu đã tự gỡ) và trả số mới nhất của từng nguồn, kèm giờ trong game (ms).
  counterRead(ttl) { try { ctrArm(ttl); } catch (e) { ctr.lastError = String(e); } return ctrSnapshot(); },
  counterStop() { ctrUnhook(); return true; },
  stats() { return { calls: state.calls, errors: state.errors + ctr.errors, lastError: state.lastError || ctr.lastError,
                     seq: state.seq, counterCalls: ctr.calls }; },
};
""" % {"max_records": MAX_RECORDS, "max_chars": MAX_CHARS, "arm_ttl_ms": ARM_TTL_MS}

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


# Dòng chỉ gồm 'Tên chỉ số + số' (không phải câu mô tả có số bên trong) và bảng thuộc tính bộ trang phục.
_PLAIN_STAT_RE = re.compile(r"^[^\d+:%\[\]]{2,40}\+\s*\d+\s*[%％]?$")
_SET_TABLE_RE = re.compile(r"^(thuộc tính trang phục|trang bị\s*\d+\s*món\s*:)", re.IGNORECASE)


def distinct_items(records: Iterable[dict], key: Callable[[str], Optional[tuple]]) -> list[tuple]:
    """Khóa của các món KHÁC NHAU mà game đã dựng mô tả trong các chuỗi này, theo thứ tự dựng.

    key(chuỗi): khóa của món nếu chuỗi là một mô tả, None nếu không phải. Bản dựng dở và mảnh nằm trọn trong một mô
    tả khác thì không tính là món riêng; dựng lại cùng một món cũng chỉ tính một lần.
    """
    found: dict[str, tuple] = {}
    for record in records:
        raw = record.get("out") or ""
        if "+" not in raw:
            continue
        text = "\n".join(clean_text(raw))
        if text in found:
            continue
        value = key(raw)
        if value is not None:
            found[text] = value
    whole = [value for text, value in found.items() if not any(text != other and text in other for other in found)]
    return list(dict.fromkeys(whole))


def bag_item_lines(raw: str) -> Optional[list[str]]:
    """4 OPT + kỹ năng khi MỘT chuỗi là mô tả đủ dòng của một món Túi B."""
    return bag_tooltip_lines([line for line in clean_text(raw) if _is_text_line(line)])


def _bag_item_key(raw: str) -> Optional[tuple]:
    lines = [line for line in clean_text(raw) if _is_text_line(line)]
    if any(_SET_TABLE_RE.match(line) for line in lines):
        return None
    found = bag_tooltip_lines(lines)
    if found:
        return tuple(found)
    # Món thiếu OPT hoặc không có kỹ năng vẫn là một món: nếu bỏ qua nó thì chuỗi đủ dòng duy nhất còn lại có thể là
    # của món đang mặc.
    stats = [line for line in lines if _PLAIN_STAT_RE.match(line)]
    return tuple(stats) if len(stats) >= 2 else None


def bag_conflict(records: list[dict]) -> str:
    """Khác rỗng khi một lần rê có mô tả của HAI món khác nhau: không biết chắc chuỗi nào của ô đang rê.

    Game dựng bảng của món đang rê trước rồi mới dựng bảng so sánh với món đang mặc, nên chuỗi mới nhất là của món
    ĐANG MẶC. Chuỗi trễ của ô trước cũng rơi vào đây; rê lại từ chỗ trống sẽ hết.
    """
    items = distinct_items(records, _bag_item_key)
    if len(items) < 2:
        if any(bag_item_lines(record.get("out") or "") for record in records):
            return ""
        # Không chuỗi nào đủ một mình, phải ghép mảnh: hai dòng kỹ năng khác nhau là mảnh của hai món.
        items = [(line,) for line in tooltip_lines(records) if SKILL_LINE_RE.match(line)]
        if len(items) < 2:
            return ""
    return conflict_text(items)


def conflict_text(items: Iterable[Iterable[str]]) -> str:
    return ("game dựng mô tả của hai món khác nhau trong một lần rê (thường là bảng so sánh với món đang mặc), không "
            "chắc bảng nào là của món đang rê: " + " || ".join(" ; ".join(item) for item in items))


def parse_bag_tooltip(records: list[dict]) -> Optional[list[str]]:
    """Dòng OPT + kỹ năng của món DUY NHẤT game dựng trong lần rê; None nếu thiếu dòng hoặc có hai món khác nhau.

    Ưu tiên một chuỗi duy nhất chứa đủ tooltip (Lua ghép cả mô tả bằng '..'); không có thì ghép các mảnh của mọi
    chuỗi theo thứ tự (dòng tạo riêng lẻ).
    """
    if bag_conflict(records):
        return None
    for record in reversed(records):
        found = bag_item_lines(record.get("out") or "")
        if found:
            return found
    return bag_tooltip_lines(tooltip_lines(records))


# ---------------- Ghi log an toàn: chỉ dòng của tooltip, không bao giờ ghi chữ chat ----------------

_OPT_ONLY_RE = re.compile(r"^[^\W\d_][^\d:+\[\]]{0,30}\+\s*\d+(?:[.,]\d+)?\s*[%％]?$")
_COLOR_CODE_RE = re.compile(r"\^#?[0-9A-Fa-f]{6}")


def _is_tooltip_line(line: str) -> bool:
    """Dòng chỉ gồm 'Tên + số' hoặc '[Phái có thật]Tên+cấp'. Dòng chat có tên người, dấu ':' hoặc lời nói nên không khớp."""
    if _OPT_ONLY_RE.match(line):
        return True
    skill = SKILL_LINE_RE.match(line)
    if skill is None or ":" in line:
        return False
    from matcher import recognize_skill_sect
    return recognize_skill_sect(skill.group(1)) is not None


def _mask(line: str) -> str:
    """Giữ hình dạng của dòng (dấu câu, số chữ số) nhưng bỏ nội dung."""
    return "".join("x" if ch.isalpha() else "0" if ch.isdigit() else ch for ch in line[:60])


def tooltip_log_lines(text: str) -> Optional[list[str]]:
    """Các dòng được phép ghi log của một chuỗi; None nếu chuỗi không giống tooltip món (chat, giao diện, thông báo).

    Dòng lạ nằm trong mô tả món chỉ ghi hình dạng ('xxx: 00%'), để biết định dạng game đổi mà không lộ nội dung.
    """
    lines = clean_text(text)
    # Dòng đơn không có mã màu có thể là người chơi tự gõ 'Lực Đạo + 200' trong khung chat.
    if len(lines) < 2 and not _COLOR_CODE_RE.search(text or ""):
        return None
    allowed = [_is_tooltip_line(line) for line in lines]
    if not any(allowed):
        return None
    return [line if ok else _mask(line) for line, ok in zip(lines, allowed)]


def records_for_log(records: Iterable[dict], limit: int = 40) -> dict:
    """Bản ghi chẩn đoán của một lần đọc: vài chuỗi tooltip cuối, còn chuỗi khác chỉ đếm theo chỗ gọi trong game."""
    tooltip, others = [], {}
    for record in records:
        lines = tooltip_log_lines(record.get("out") or "")
        if lines is None:
            source = record.get("ra") or "?"
            others[source] = others.get(source, 0) + 1
        else:
            colors = _COLOR_CODE_RE.findall(record.get("out") or "")
            tooltip.append({"lines": lines, "colors": colors, "ra": record.get("ra"), "t": record.get("t")})
    return {"tooltip": tooltip[-limit:], "other_count": sum(others.values()), "other_sources": others}


_DESTROY_MARKERS = ("tieuhuy", "hoiphuc", "khoiphucdaocu")


def destroy_marker_lines(records: Iterable[dict]) -> list[str]:
    """Dòng chữ (đã bỏ mã màu) nhắc tới 'tiêu hủy' / 'hồi phục' trong các chuỗi của một lần rê, để chẩn đoán món
    đang ở trạng thái 'Đang tiêu hủy' của game."""
    found = []
    for record in records:
        for line in clean_text(record.get("out") or ""):
            if any(marker in _norm(line) for marker in _DESTROY_MARKERS) and line not in found:
                found.append(line)
    return found


def being_destroyed(records: Iterable[dict]) -> bool:
    """Món đang rê có phải ô tạm 'Đang tiêu hủy' (game giữ vài giây sau khi Hủy) không.

    Log 22/12 20:15:40: chỉ tooltip của ô tạm có dòng 'Nhấn phím trái ~ nhấn khôi phục đạo cụ'. Chữ 'Đang tiêu hủy' một
    mình là chữ chung của game, có cả khi rê món thường (hơn 1100 lần trong cùng log) nên không dùng để kết luận."""
    return any("khoiphucdaocu" in _norm(line) for line in destroy_marker_lines(records))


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
                 describe=process_description, sessions=None):
        self._log = log
        self._frida_loader = frida_loader
        self._sessions = sessions or OwnSession()
        self._watcher = None
        self._dirty = False  # Có script phụ gỡ lỗi: phải đóng phiên để hết hook.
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

    @property
    def pid(self) -> Optional[int]:
        return self._pid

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
        session = script = watcher = None
        self._dirty = False
        try:
            session = self._sessions.acquire(frida, pid, self._log)
            script = session.create_script(AGENT_SOURCE)
            script.on("message", self._on_message)
            script.load()
            watcher = lambda reason, *_rest: self._on_detached(session, reason)  # noqa: E731
            self._sessions.watch(session, watcher)
            api = getattr(script, "exports_sync", None) or script.exports
            hooked = list(api.hooked())
            problem = api.problem()
            if problem:
                raise RuntimeError(f"không tìm thấy hàm Lua để hook ({problem}); game có thể đã cập nhật")
        except Exception as exc:
            self._close_session(session, script, watcher)
            raise VirtualHoverError(
                f"Gắn Frida text vào {self._describe(pid)} thất bại: {type(exc).__name__}: {exc}."
                f"{attach_hint(exc)} Dùng OCR."
            ) from exc
        with self._lock:
            self._session, self._script, self._pid, self._watcher = session, script, pid, watcher
        message = f"Frida text: đã gắn (chỉ đọc) vào {self._describe(pid)}, hook {', '.join(hooked)}."
        self._log(message)
        return message

    def arm(self, clear: bool = True) -> None:
        """Bắt đầu ghi cho một lần rê (clear=False: giữ chuỗi đã ghi, chỉ gia hạn hook). Lỗi không ném ra."""
        with self._lock:
            try:
                self._api().arm(bool(clear))
            except Exception:
                pass

    def take(self) -> dict:
        with self._lock:
            try:
                return dict(self._api().take())
            except Exception as exc:
                return {"records": [], "dropped": 0, "error": str(exc)}

    def quantity_reader(self, hwnd: int, digest: str, **options) -> QuantityReader:
        """Bộ đọc ô SL dùng chung phiên Frida của PID này (không nạp thêm Frida vào game). Dùng với `with`."""
        with self._lock:
            if self._session is None:
                raise VirtualHoverError("Frida chưa gắn vào game hoặc đã bị gỡ.")
            return QuantityReader(self._session, self._pid, hwnd, digest, unload_failed=self._mark_dirty, **options)

    def layout_reader(self, hwnd: int) -> LayoutReader:
        """Bộ tìm khung nút và ô dùng chung phiên Frida của PID này. Dùng với `with`."""
        with self._lock:
            if self._session is None:
                raise VirtualHoverError("Frida chưa gắn vào game hoặc đã bị gỡ.")
            return LayoutReader(self._session, self._pid, hwnd, unload_failed=self._mark_dirty)

    def _mark_dirty(self) -> None:
        self._dirty = True

    def _close_session(self, session, script, watcher) -> None:
        clean = script is None
        try:
            if script is not None:
                script.unload()
                clean = True
        except Exception:
            pass
        try:
            if session is not None:
                self._sessions.release(session, watcher, clean=clean and not self._dirty)
        except Exception:
            pass

    def counter_call(self, name: str, *args):
        """Gọi hàm bộ đếm trong agent (counter_discover/watch/read/stop/problem). Lỗi → {'error': ...}, không ném."""
        with self._lock:
            try:
                return getattr(self._api(), name)(*args)
            except Exception as exc:
                return {"error": f"{type(exc).__name__}: {exc}"}

    def detach(self, reason: str = "") -> str:
        with self._lock:
            session, script, pid, watcher = self._session, self._script, self._pid, self._watcher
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
        self._close_session(session, script, watcher)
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
    # Chỉ chuỗi tooltip; chat và chuỗi giao diện khác chỉ được đếm.
    return json.dumps({"slot": slot, "dropped": capture.get("dropped", 0), "error": capture.get("error"),
                       "records": records_for_log(capture.get("records") or []), "frida": frida_lines, "ocr": ocr_lines},
                      ensure_ascii=False)
