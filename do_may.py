"""Đo máy này: đo một lần các thông số riêng của máy rồi lưu thong_so_may.json cạnh tool.

Chỉ đọc và rê ảo: module này không gọi hàm bấm hay gõ nào, không dời chuột thật. Không ghi tên nhân vật, chat hay chữ
trong bảng; ảnh chỉ cắt đúng lưới, đúng bảng đã xác minh.

Vị trí nút và ô lúc chạy luôn hỏi thẳng game. File đo chỉ cho ba thứ, và chỉ khi cấu hình máy còn đúng như lúc đo:
độ lệch ảnh chụp (wgc_capture), thời gian game mở bảng món (Túi B), và TÊN nút, ô ở bảng Vũ Khí phải chọn tay (app). Mọi
bước kiểm trước khi bấm vẫn giữ nguyên.
"""
from __future__ import annotations

import datetime
import functools
import hashlib
import json
import re
import sys
import threading
import time
import winreg
import zipfile
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

import numpy as np

import layout_source as layout
from config import APP_DIR, _write_config_data
from cursor_guard import STILL, RealCursorGuard
from dpi_scale import measure_game_dpi, percent
from frida_session import LOW_END, SHARED, attach_hint, free_space_mb, low_space_warning
from quantity_source import StopProbe, executable, geometry
from virtual_hover import VirtualHoverHook, load_frida, window_pid

PROFILE_PATH = APP_DIR / "thong_so_may.json"
VERSION, KEEP = 1, 8       # Nhớ vài cấu hình gần nhất (đổi màn, đổi cỡ cửa sổ rồi quay lại thì khỏi đo lại).
PASS, FAIL, CLOSED = "ĐẠT", "KHÔNG ĐẠT", "CHƯA MỞ BẢNG"
LIMIT_S, HOVER_S = 50.0, 2.5
MAX_HOVERS, ATTEMPTS = 3, 3
SMALL, MAX_OFFSET = 2, 4   # Phép đo sai tới 1 px nên dưới 2 px không bù. Quá 4 px thì không coi là độ lệch ảnh.
WEAPON_DIALOG = "Win_EquipServ_"
KNOWN_EQUIP = ("Win_EquipServ_Main", "Win_EquipServ_ArtifactRebuild")
SEND_LOGS = "Bấm 'Tạo file gửi về' rồi gửi file zip."

TITLES = {
    "windows": "Phiên bản Windows", "man_hinh": "Màn hình", "dpi": "DPI", "khung_game": "Cỡ khung game", "ban_game": "Bản game",
    "bo_nho": "Bộ nhớ thấp của game", "chup_anh": "Chụp ảnh WGC", "ket_noi": "Hỏi vị trí từ game", "ty_le": "Tỷ lệ giao diện",
    "tui_b": "Túi B (35 ô, Sắp xếp, Hủy)", "tui_dv1": "Túi Đế Vương 1 (20 ô)", "tui_dv2": "Túi Đế Vương 2 (20 ô)",
    "shop_j": "Shop J (10 nút Mua)", "hop_mua": "Hộp Mua (số lượng, xác nhận)", "duc_lai": "Bảng Đúc lại Thần Khí",
    "bang_khac": "Bảng nâng cấp khác", "do_lech": "Độ lệch ảnh so với game", "bang_mon": "Bảng thuộc tính món",
    "diem_tay": "Điểm chọn tay",
}
BAG_1, BAG_2 = layout.KEEP_BAGS
BOXES = {
    "tui_b": ("bag", None, [*map(layout.bag_cell, range(35)), layout.SORT, layout.DESTROY], "Mở Túi B rồi đo lại."),
    "tui_dv1": ("keep", BAG_1, [layout.keep_cell(BAG_1, i) for i in range(20)], "Mở Túi Đế Vương thứ nhất rồi đo lại."),
    "tui_dv2": ("keep", BAG_2, [layout.keep_cell(BAG_2, i) for i in range(20)], "Mở Túi Đế Vương thứ hai rồi đo lại."),
    "shop_j": ("shop_list", None, [layout.shop_buy(n) for n in range(1, 11)], "Mở Shop J rồi đo lại, nếu cần tự mua."),
    "hop_mua": ("popup", None, [layout.CONFIRM, layout.QUANTITY],
                "Không bắt buộc. Muốn đo thì tự bấm Mua một món cho hộp hiện ra, đừng xác nhận, rồi đo lại."),
    "duc_lai": ("artifact", None, [layout.ARTIFACT_CONFIRM, layout.ARTIFACT_ITEM, layout.ARTIFACT_MATERIAL],
                "Mở Nâng cấp trang bị > Thần Khí > Đúc lại, đặt vũ khí vào ô rồi đo lại."),
}


class Changed(Exception):
    """Cửa sổ game đổi chỗ, đổi cỡ hoặc đổi màn giữa chừng."""


class Stopped(Exception):
    """Người dùng bấm dừng hoặc hết giờ."""


# ---------------- Cấu hình máy và file thông số ----------------

@functools.lru_cache(maxsize=4)
def _digest(path: str, _mtime: int, _size: int) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def game_digest(pid: int) -> str:
    path = executable(pid)
    if path.name.lower() != "xajh.exe":
        raise StopProbe(f"PID {pid} không chạy xajh.exe.")
    info = path.stat()
    return _digest(str(path), info.st_mtime_ns, info.st_size)


@functools.lru_cache(maxsize=1)
def machine_id() -> str:
    """Mã ngắn để biết file là của máy nào; không suy ngược ra được gì về máy."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            raw = winreg.QueryValueEx(key, "MachineGuid")[0]
    except OSError:
        raw = "khong-ro"
    return hashlib.sha256(f"tngh-tool:{raw}".encode()).hexdigest()[:12]


def identity(hwnd: int, unit: float | None = None) -> dict:
    """Những gì mà đổi đi thì số đo cũ hết giá trị. unit: px cho một đơn vị giao diện, None khi chưa hỏi được game."""
    pos, dpi = geometry(hwnd), measure_game_dpi(hwnd)
    if dpi is None:
        raise StopProbe("Không đo được DPI màn hình chứa game.")
    factor = 1 if pos.awareness == 2 else pos.monitor_dpi / pos.window_dpi
    return {"windows": sys.getwindowsversion().build, "man_hinh": list(dpi.monitor[2:]), "dpi": pos.monitor_dpi,
            "dpi_cua_so": pos.window_dpi, "nhan_dpi": pos.awareness, "khung_game": list(pos.size),
            "ty_le": None if unit is None else round(unit / factor, 3), "ban_game": game_digest(window_pid(hwnd))}


def code_of(who: dict) -> str:
    return hashlib.sha256(json.dumps(who, sort_keys=True).encode()).hexdigest()[:10]


def differences(saved: dict, now: dict) -> list[str]:
    """Tên các mục khác nhau. Cỡ khung lệch 1 px là do Windows làm tròn; tỷ lệ chưa biết thì chưa so."""
    names = {"windows": "bản Windows", "man_hinh": "màn hình", "dpi": "DPI", "dpi_cua_so": "DPI cửa sổ",
             "nhan_dpi": "kiểu DPI", "khung_game": "cỡ khung game", "ty_le": "tỷ lệ giao diện", "ban_game": "bản game"}

    def same(key):
        a, b = saved.get(key), now.get(key)
        if key == "khung_game":
            return bool(a) and bool(b) and max(abs(x - y) for x, y in zip(a, b)) <= 1
        if key == "ty_le":
            return a is None or b is None or abs(a - b) <= 0.004
        return a == b
    return [title for key, title in names.items() if not same(key)]


def load_profiles(path: Path | None = None) -> list[dict]:
    """Các lần đo của chính máy này, mới nhất trước. File hỏng, bản khác hoặc chép từ máy khác thì coi như chưa đo."""
    try:
        raw = json.loads((path or PROFILE_PATH).read_text(encoding="utf-8"))
        if raw["phien_ban"] != VERSION or raw["may"] != machine_id():
            return []
        return [p for p in raw["cau_hinh"] if isinstance(p, dict) and isinstance(p.get("nhan_dang"), dict)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def save_profile(result: dict, path: Path | None = None) -> None:
    path = path or PROFILE_PATH
    others = [p for p in load_profiles(path) if differences(p["nhan_dang"], result["nhan_dang"])]
    _write_config_data(path, {"phien_ban": VERSION, "may": machine_id(), "cau_hinh": [result, *others][:KEEP]})


def find_profile(now: dict, path: Path | None = None) -> dict | None:
    return next((p for p in load_profiles(path) if not differences(p["nhan_dang"], now)), None)


class Params(NamedTuple):
    """Phần của file đo mà tool được dùng lúc chạy. Mặc định: như chưa đo."""
    offset: tuple[int, int] = (0, 0)
    panel_s: float = 0.0
    weapon: tuple[str, str, str] | None = None  # (hộp, nút, ô vũ khí) theo tên trong game.


def params(hwnd: int) -> Params:
    """Thông số đã đo cho đúng cấu hình đang chạy; không khớp hay hỏng gì thì như chưa đo. Không bao giờ ném lỗi."""
    try:
        if not PROFILE_PATH.exists() or (found := find_profile(identity(hwnd))) is None:
            return Params()
        shift = found.get("do_lech_bu") or (0, 0)
        shift = tuple(shift) if len(shift) == 2 and all(type(v) is int and abs(v) <= MAX_OFFSET for v in shift) else (0, 0)
        ms = found.get("bang_ms")
        weapon = found.get("vu_khi")
        weapon = tuple(weapon) if (isinstance(weapon, list) and len(weapon) == 3 and all(isinstance(v, str) for v in weapon)
                                   and weapon[0].startswith(WEAPON_DIALOG) and weapon[1].startswith("Btn_")) else None
        return Params(shift, min(2.0, ms * 1.5 / 1000) if isinstance(ms, int) and ms > 0 else 0.0, weapon)
    except Exception:
        return Params()


def reminder(hwnd: int, unit: float | None = None) -> str:
    """Câu nhắc đo máy, hoặc rỗng khi số đo còn đúng. Chỉ để nhắc: không bao giờ là lý do để dừng."""
    profiles = load_profiles()
    if not profiles:
        return "Máy này chưa đo thông số. Bấm 'Đo máy này' khi rảnh (khoảng một phút); lượt này vẫn chạy bình thường."
    try:
        now = identity(hwnd, unit)
    except Exception:
        return ""
    gaps = min((differences(p["nhan_dang"], now) for p in profiles), key=len)
    return (f"Cấu hình đã khác lần đo máy ({', '.join(gaps)}) nên tool không dùng số đo cũ. Bấm 'Đo máy này' để đo lại; "
            "lượt này vẫn chạy bình thường.") if gaps else ""


def scale_reminder(hwnd: int, unit: float) -> str:
    """Như reminder() nhưng chỉ khi người chơi đã chỉnh tỷ lệ giao diện: tool chỉ biết điều đó sau khi hỏi được game."""
    try:
        now = identity(hwnd, unit)
        known = [differences(p["nhan_dang"], now) for p in load_profiles()]
    except Exception:
        return ""
    if ["tỷ lệ giao diện"] in known and [] not in known:
        return "Tỷ lệ giao diện đã khác lần đo máy. Bấm 'Đo máy này' để đo lại; lượt này vẫn chạy bình thường."
    return ""


# ---------------- Độ lệch ảnh ----------------

def _balance(profile, reach):
    """(tâm đối xứng, độ rõ) của một chu kỳ vạch lưới, tính vòng tròn: ô game nào cũng đối xứng qua mép khung của nó.

    Độ rõ là tỷ số giữa tâm sai tốt nhất (cách hơn 1 px) và tâm tìm được; gần 1 là không phân biệt nổi.
    """
    # Làm mờ khoảng 1 px: hai vạch của viền ô khác độ đậm và rơi vào nửa pixel khi giao diện không nguyên lần.
    n, s = len(profile), sum(np.roll(profile, k) * weight for k, weight in ((-2, 1), (-1, 3), (0, 4), (1, 3), (2, 1))) / 12
    s = s - s.min()
    if s.mean() <= 1e-6:
        return 0.0, 1.0
    index, gaps = np.arange(n), {}
    for twice in range(-2 * (reach + 2), 2 * (reach + 2) + 1):
        gaps[twice / 2] = float(np.abs(s[index] - s[(twice + 2 * (n // 2) - index) % n]).mean() / s.mean())
    center = min(gaps, key=lambda c: (gaps[c], abs(c)))
    rival = min(gap for c, gap in gaps.items() if abs(c - center) > 1)
    return center, rival / max(gaps[center], 1e-6)


def grid_offset(image, grids, origin) -> tuple[float, float] | None:
    """(dx, dy) px mà các vạch lưới trong ảnh lệch so với khung ô game báo; None khi không đủ chắc.

    grids: danh sách lưới, mỗi lưới là các Frame. Hai nửa của mỗi lưới phải cho cùng một kết quả.
    """
    x, y, w, h = layout.bounds([f for grid in grids for f in grid])  # Chỉ tính quanh các lưới cho nhanh.
    left, top = max(0, x - origin[0] - 60), max(0, y - origin[1] - 60)
    gray = np.asarray(image.crop((left, top, min(image.width, x - origin[0] + w + 60), min(image.height, y - origin[1] + h + 60)))
                      .convert("L"), np.float32)
    origin, answer = (origin[0] + left, origin[1] + top), []
    for axis in (0, 1):
        steps = gray if axis == 0 else gray.T  # Luôn tìm vạch dọc: trục y thì xoay ảnh.
        steps = np.abs(np.diff(steps, axis=1, prepend=steps[:, :1]))
        halves = []
        # Game bỏ phần lẻ từng mép nên ô này có thể rộng hơn ô kia 1 đơn vị: lấy chu kỳ trung bình cho mọi lưới.
        n = round(np.mean([f.width if axis == 0 else f.height for grid in grids for f in grid]))
        for grid in grids:
            for part in (grid[::2], grid[1::2]):
                strips = []
                for f in part:
                    edge = round((f.left if axis == 0 else f.top) - origin[axis]) - n // 2
                    side = round((f.top if axis == 0 else f.left) - origin[1 - axis])
                    strip = steps[max(0, side + n // 6):side + n - n // 6, max(0, edge):edge + n]
                    if strip.shape[1] == n and strip.shape[0]:
                        strips.append(np.median(strip, axis=0))
                if strips:
                    halves.append(np.median(strips, axis=0))
        if not halves or n < 16:
            return None
        center, clear = _balance(np.mean(halves, axis=0), MAX_OFFSET)
        votes = [abs(_balance(h, MAX_OFFSET)[0] - center) for h in halves]
        # Thử trên ảnh thật của chủ 23/12: vạch dọc rõ 2 tới 6, vạch ngang của Túi B có lúc chỉ 1,2.
        agreed = sum(v <= 1 for v in votes) * 3 >= len(votes) * 2 if clear >= 1.2 else clear >= 1.1 and max(votes) <= 0.5
        if not agreed or abs(center) > MAX_OFFSET:
            return None
        answer.append(center)
    return tuple(answer)


# ---------------- Một lượt đo ----------------

class Tools:
    """Mọi thứ chạm vào máy và game, để test thay được bằng bản giả."""
    geometry = staticmethod(geometry)
    identity = staticmethod(identity)
    digest = staticmethod(game_digest)
    space = staticmethod(lambda pid: free_space_mb(pid, LOW_END))
    space_warning = staticmethod(low_space_warning)
    guard = staticmethod(lambda hwnd: RealCursorGuard(hwnd, STILL))

    @staticmethod
    def windows() -> int:
        return sys.getwindowsversion().build

    @staticmethod
    def monitor(hwnd):
        return measure_game_dpi(hwnd)

    @staticmethod
    def monitors() -> list:
        from win_input import get_monitor_rects
        return get_monitor_rects()

    @staticmethod
    def capture(hwnd):
        from wgc_capture import open_wgc_window
        return open_wgc_window(hwnd, offset=(0, 0))  # Đo ảnh thô, không bù số đo cũ.

    @staticmethod
    @contextmanager
    def game(hwnd, pid, digest, pos, log):
        """(bộ hỏi vị trí, rê ảo) trên phiên Frida dùng chung. Thoát là gỡ hết hook."""
        session, broken = SHARED.acquire(load_frida(), pid, log), []
        hook = VirtualHoverHook(log, sessions=SHARED)
        try:
            with layout.LayoutReader(session, pid, hwnd, digest, pos, unload_failed=lambda: broken.append(1)) as reader:
                yield reader, hook
        finally:
            hook.detach("Đo máy xong.")
            SHARED.release(session, clean=not broken)


class Measure:
    """manual: điểm chọn tay của tab Vũ Khí theo px client ('nut', 'o'; None = chưa chọn hoặc chọn ở cỡ khác) và 'loi':
    các câu báo điểm chọn tay của Túi B phải chọn lại."""

    def __init__(self, hwnd, pid, folder: Path, stop: threading.Event, *, manual=None, log=lambda text: None,
                 progress=lambda items: None, tools=Tools, limit=LIMIT_S):
        self.hwnd, self.pid, self.folder, self.stop, self.tools = hwnd, pid, folder, stop, tools
        self.manual, self.log, self._progress = manual or {}, log, progress
        self.end = time.monotonic() + limit
        self.items: dict[str, dict] = {}

    # -- khung chung --
    def _reset(self):
        self.items, self.shots, self.grids = {}, {}, []
        self.data = {"do_lech": None, "do_lech_bu": [0, 0], "bang_ms": None, "vu_khi": None, "hop": []}

    def put(self, key, verdict, text, fix=""):
        self.items[key] = {"muc": TITLES[key], "ket_qua": verdict, "chi_tiet": text, "cach_xu_ly": fix}
        self._progress(self.rows())

    def rows(self):
        return [self.items[k] for k in TITLES if k in self.items]

    def wait(self, seconds):
        if self.stop.wait(seconds):
            raise Stopped("Đã dừng theo yêu cầu.")
        if time.monotonic() > self.end:
            raise Stopped("Hết giờ đo.")

    def _step(self, key, action, fix):
        """Chạy một mục. Cửa sổ đổi thì đo lại từ đầu; lỗi khác chỉ làm hỏng mục này."""
        self.wait(0)
        try:
            action()
        except (Changed, Stopped):
            raise
        except Exception as exc:
            self._same()
            text = (str(exc) or type(exc).__name__).replace(" Không bấm.", "")
            self.put(key, FAIL, text, self._fix(text) or fix)

    @staticmethod
    def _fix(text):
        return next((fix for word, fix in (
            (" che.", "Kéo hộp đang che ra chỗ khác rồi đo lại."),
            ("ngoài vùng game", "Kéo bảng vào hẳn trong cửa sổ game rồi đo lại."),
            ("đứng yên", "Để yên bảng, đừng kéo, rồi đo lại."),
            ("không khớp vị trí", "Đóng bảng đó, mở lại rồi đo lại."),
            ("độ phân giải", "Chuyển game sang chế độ cửa sổ rồi đo lại.")) if word in text), "")

    def _same(self):
        try:
            now = self.tools.geometry(self.hwnd)
        except Exception as exc:
            raise Changed("Cửa sổ game đã đóng, bị ẩn hoặc thu nhỏ.") from exc
        if now != self.pos:
            raise Changed("Cửa sổ game đổi chỗ, đổi cỡ hoặc đổi màn trong lúc đo.")

    def run(self) -> dict:
        """Kết quả đo, đã ghi ketqua.txt và ảnh. result['nhan_dang'] = None: không dùng được, đừng lưu."""
        start, ending, moved, who = time.monotonic(), "", "", None
        self._reset()
        try:
            for attempt in range(1, ATTEMPTS + 1):
                self._reset()
                try:
                    who = self._once()
                    break
                except Changed as exc:
                    self.log(f"[Đo máy] Lần {attempt}: {exc}")
                    ending = moved = str(exc)
                    if attempt < ATTEMPTS:
                        self._settle()
        except Stopped as exc:
            ending = str(exc)
        if who is None:
            if moved:
                self.put("khung_game", FAIL, moved, "Mở game lên, để yên cửa sổ, đừng đổi cỡ, rồi đo lại.")
            for key in TITLES:
                if key not in self.items:
                    self.put(key, FAIL, "Chưa kịp đo.", "Đo lại.")
        result = {"ma": who and code_of(who), "nhan_dang": who, "luc": f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}",
                  "giay": round(time.monotonic() - start), "do_dang": "" if who else ending, "muc": self.rows(), **self.data}
        self._write(result)
        return result

    def _settle(self):
        last = None
        while True:
            try:
                now = self.tools.geometry(self.hwnd)
            except Exception:
                now = None
            if now is not None and now == last:
                return
            last = now
            self.wait(0.6)

    def _write(self, result):
        self.folder.mkdir(parents=True, exist_ok=True)
        lines = [f"Đo máy lúc {result['luc']}, {result['giay']} giây, mã cấu hình {result['ma'] or 'không có'}."]
        if result["do_dang"]:
            lines.append(f"LẦN ĐO NÀY CHƯA XONG nên không dùng: {result['do_dang']}")
        for row in result["muc"]:
            lines.append(f"{row['muc']}: {row['ket_qua']}. {row['chi_tiet']}"
                         + (f" → {row['cach_xu_ly']}" if row["cach_xu_ly"] else ""))
        (self.folder / "ketqua.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (self.folder / "ketqua.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
        for name, image in self.shots.items():
            image.save(self.folder / f"{name}.png")

    # -- các mục --
    def _once(self) -> dict:
        try:
            self.pos = self.tools.geometry(self.hwnd)
            if min(self.pos.size) <= 0:
                raise StopProbe("Cửa sổ game đang thu nhỏ.")
        except Exception as exc:
            raise Changed(str(exc)) from exc
        self.unit = self.image = None
        digest = self._machine()
        if digest in layout.BUILDS:
            try:
                with self.tools.game(self.hwnd, self.pid, digest, self.pos, self.log) as (reader, hook):
                    self.reader, self.hook = reader, hook
                    self._game()
            except (Changed, Stopped):
                raise
            except Exception as exc:
                self._same()
                self.log(f"[Đo máy] {type(exc).__name__}: {exc}")
                self.put("ket_noi", FAIL, str(exc), attach_hint(exc).strip()
                         or "Chạy tool bằng quyền Admin, tắt bản tool khác đang mở, rồi đo lại.")
        else:
            self.put("ket_noi", FAIL, "Bản game này chưa được đối chiếu nên tool không hỏi vị trí.", SEND_LOGS)
        if "chup_anh" not in self.items:
            self._step("chup_anh", self._capture_only, SEND_LOGS)
        for key in TITLES:
            if key not in self.items:
                self.put(key, FAIL, "Chưa đo được vì chưa hỏi được game.", "Xử lý mục 'Hỏi vị trí từ game' trước.")
        try:
            who = self.tools.identity(self.hwnd, self.unit)
        except Exception as exc:
            self._same()
            raise Stopped(f"Không lấy được cấu hình máy: {exc}") from exc
        self._same()  # Sau khi lấy cấu hình: mọi số ở trên và cấu hình là của cùng một cửa sổ đứng yên.
        return who

    def _machine(self) -> str:
        build = self.tools.windows()
        name = f"Windows {11 if build >= 22000 else 10}, build {build}."
        old = build < 19041
        self.put("windows", FAIL if old else PASS, name, "Cập nhật Windows lên bản 2004 trở lên." if old else "")
        dpi = self.tools.monitor(self.hwnd)
        if dpi is None:
            self.put("man_hinh", FAIL, "Không đo được màn hình chứa game.", SEND_LOGS)
            self.put("dpi", FAIL, "Không đo được DPI.", SEND_LOGS)
        else:
            all_screens = [list(m) for m in self.tools.monitors()]
            self.data["man_hinh_tat_ca"] = all_screens
            (w, h), aware = dpi.monitor[2:], dpi.awareness == 2
            self.put("man_hinh", PASS, f"Game ở màn {w}x{h}; máy có {len(all_screens)} màn: "
                     + ", ".join(f"{m[2]}x{m[3]}" for m in all_screens) + ".")
            self.put("dpi", PASS, f"Màn chứa game {percent(dpi.monitor_dpi)}, màn chính {percent(dpi.primary_dpi)}, "
                     f"cửa sổ game {percent(dpi.window_dpi)}" + (", game tự theo DPI." if aware else "."))
        self.put("khung_game", PASS, "{}x{} px.".format(*self.pos.size))
        digest = ""
        try:
            digest = self.tools.digest(self.pid)
            known = layout.BUILDS.get(digest)
            self.put("ban_game", PASS if known else FAIL, (f"{known['label']}, " if known else "Bản chưa đối chiếu, ")
                     + f"SHA-256 {digest}.", "" if known else SEND_LOGS)
        except Exception as exc:
            self.put("ban_game", FAIL, f"Không đọc được tệp game: {exc}", "Chạy tool bằng quyền Admin rồi đo lại.")
        space, warning = self.tools.space(self.pid), self.tools.space_warning(self.pid)
        if space is None:
            self.put("bo_nho", FAIL, "Windows không cho hỏi vùng nhớ của game.", "Chạy tool bằng quyền Admin rồi đo lại.")
        else:
            self.data["bo_nho_mb"] = {"khoang_lon_nhat": space[0], "tong": space[1]}
            self.put("bo_nho", FAIL if warning else PASS, f"Còn trống {space[1]:.0f} MB, khoảng liền lớn nhất {space[0]:.0f} MB.",
                     "Khởi động lại game khi tiện." if warning else "")
        return digest

    def _capture_only(self):
        with self.tools.capture(self.hwnd) as window:
            self._shoot(window)

    def _shoot(self, window):
        x, y, w, h = window.geometry.client
        self.image = window.grab((x, y, w, h), self.stop)
        self.data["wgc"] = {k: list(v) if v else None for k, v in (
            ("khung", window._content), ("be_mat", window._surface), ("bo_dem", window._pool_size),
            ("dwm", window.geometry.dwm), ("cua_so", window.geometry.window), ("client", window.geometry.client))}
        frame, surface = window._content, window._surface
        self.put("chup_anh", PASS, "Khung {}x{}, bề mặt {}x{}".format(*frame, *surface)
                 + (" (bề mặt lớn hơn, tool cắt theo khung)." if frame != surface else "."))
        return self.image

    def _game(self):
        self.reader.snapshot()
        self.put("ket_noi", PASS, "Game trả lời, đúng bản đã đối chiếu.")
        full = self.reader.snapshot(True)
        self._interface(full)
        for key in BOXES:
            self._step(key, functools.partial(self._box, key, full), SEND_LOGS)
        self._step("bang_khac", lambda: self._other_tables(full), SEND_LOGS)
        self._step("diem_tay", lambda: self._manual(full), "Chọn lại điểm ở tab Vũ Khí.")
        try:
            with self.tools.capture(self.hwnd) as window:
                self._shoot(window)
                self._step("do_lech", lambda: self._offset(window), "Đóng bớt bảng đang đè lên túi rồi đo lại.")
                self._pictures(full)
                self._step("bang_mon", lambda: self._hover(window), "Đưa chuột thật ra ngoài cửa sổ game rồi đo lại.")
        except (Changed, Stopped):
            raise
        except Exception as exc:
            self._same()
            for key in ("chup_anh", "do_lech", "bang_mon"):
                if key not in self.items:
                    self.put(key, FAIL, str(exc) if key == "chup_anh" else "Chưa đo được vì chưa chụp được ảnh.",
                             SEND_LOGS if key == "chup_anh" else "Xử lý mục 'Chụp ảnh WGC' trước.")

    def _rect(self, frame):
        """Khung theo px trong client."""
        return [round(frame.left - self.pos.origin[0], 1), round(frame.top - self.pos.origin[1], 1),
                round(frame.width, 1), round(frame.height, 1)]

    def _interface(self, snap):
        """Tỷ lệ giao diện, và khung mọi hộp đang hiện. Chỉ tên hộp, tên control theo mã game; không có chữ nào."""
        for d in snap.dialogs:
            if not d["layer"]:
                continue
            row = {"ten": d["name"], "khung": self._rect(snap.dialog_frame(d))}
            if d["kind"] in layout.LAYOUT or str(d["name"]).startswith(WEAPON_DIALOG):
                row["o"] = {}
                for c in d.get("controls", ()):
                    if c["shown"] and c["name"]:
                        x, y, w, h = c["rect"]
                        row["o"][c["name"]] = self._rect(snap._screen(d["pos"][0] + x, d["pos"][1] + y, w, h))
            self.data["hop"].append(row)
        self.unit = snap.unit()
        if self.unit is None:
            self.put("ty_le", CLOSED, "Cần ít nhất một bảng đang mở để biết.", "Mở Túi B rồi đo lại.")
            return
        scale = self.unit / snap.factor
        low, high = layout.expected_scale(self.pos.size[0] / snap.factor, self.pos.size[1] / snap.factor)
        ok = low - 0.01 <= scale <= high + 0.01
        self.put("ty_le", PASS if ok else FAIL, f"{scale:.3f}, mỗi đơn vị {self.unit:.3f} px" + (
            "." if ok else f"; cỡ khung này lẽ ra từ {low:.3f} tới {high:.3f}."),
            "" if ok else "Đổi cỡ cửa sổ game một lần cho giao diện vẽ lại, rồi đo lại.")

    def _box(self, key, full):
        kind, bag, targets, how = BOXES[key]
        if not full.shown(kind, bag):
            self.put(key, CLOSED, "Bảng chưa mở.", how)
            return
        frames = self.reader.frames(targets, self.wait, cover=True, timeout=0.8)
        if key.startswith("tui"):
            cells = [f for t, f in zip(targets, frames) if t.control.startswith("Item_")]
            layout.check_grid(cells, len(cells) // 5, 5)
            self.grids.append((layout.cell_key(targets[0])[0], targets, cells))
        x, y, w, h = layout.bounds(frames)
        self.put(key, PASS, f"Đủ {len(frames)} vị trí, không bị che, trong vùng "
                 f"({x - self.pos.origin[0]}, {y - self.pos.origin[1]}) cỡ {w}x{h} px.")

    def _other_tables(self, full):
        names = [d["name"] for d in full.dialogs if d["layer"] and str(d["name"]).startswith(WEAPON_DIALOG)
                 and d["name"] not in KNOWN_EQUIP]
        if names:
            self.put("bang_khac", PASS, "Đã ghi tên, nút và ô của: " + ", ".join(names) + ".", SEND_LOGS)
        else:
            self.put("bang_khac", CLOSED, "Không có bảng nâng cấp nào khác ngoài Đúc lại Thần Khí.",
                     "Chỉ cần khi bạn tẩy vũ khí ở bảng khác: mở bảng đó, đặt vũ khí vào ô rồi đo lại.")

    def _manual(self, full):
        problems = list(self.manual.get("loi") or ())
        button, item = self.manual.get("nut"), self.manual.get("o")
        verdict, text, fix = PASS, "Vũ Khí: tool lấy nút Đúc lại và ô vũ khí thẳng từ game, không cần chọn tay.", ""
        table = [d["name"] for d in full.dialogs if d["layer"] and str(d["name"]).startswith(WEAPON_DIALOG)
                 and d["name"] != "Win_EquipServ_Main"]
        if self.items["duc_lai"]["ket_qua"] != PASS:
            if not table:
                verdict, text = CLOSED, "Vũ Khí: chưa mở bảng nào để kiểm."
                fix = "Mở bảng Đúc lại Thần Khí có vũ khí trong ô rồi đo lại; khi đó không cần chọn tay."
            elif not button or not item:
                verdict, text = FAIL, "Vũ Khí: chưa chọn nút và ô vũ khí ở cỡ cửa sổ này."
                fix = "Ở tab Vũ Khí bấm 'Chọn điểm' và 'Chọn điểm rê', rồi đo lại."
            else:
                (d1, c1), (d2, c2) = (full.at((p[0] + self.pos.origin[0], p[1] + self.pos.origin[1])) for p in (button, item))
                if (c1 and c2 and d1 is d2 and d1["name"] in table and c1["name"].startswith("Btn_")
                        and "Img_" in c2["name"]):
                    names = [d1["name"], c1["name"], c2["name"]]
                    self.reader.named_frames([names[:2], names[::2]], self.wait, timeout=0.8)
                    self.data["vu_khi"] = names
                    text = f"Vũ Khí: điểm đã chọn đúng nút {names[1]} và ô {names[2]} của {names[0]}; tool nhớ theo tên."
                else:
                    seen = [f"{c['name'] if c else 'nền'} của {d['name']}" if d else "chỗ trống" for d, c in ((d1, c1), (d2, c2))]
                    verdict, text = FAIL, f"Vũ Khí: điểm nút đang trúng {seen[0]}, điểm rê đang trúng {seen[1]}."
                    fix = "Chọn lại đúng nút và đúng ô vũ khí ở tab Vũ Khí, rồi đo lại."
        if problems:
            verdict, text, fix = FAIL, " ".join([*problems, text]), "Chọn lại các chỗ vừa nêu ở cỡ cửa sổ hiện tại."
        self.put("diem_tay", verdict, text, fix)

    def _offset(self, window):
        if not self.grids:
            self.put("do_lech", CLOSED, "Cần Túi B hoặc Túi Đế Vương để so ảnh với vị trí game.", "Mở Túi B rồi đo lại.")
            return
        grids, found = [cells for _name, _targets, cells in self.grids], []
        for turn in range(2):  # Hai ảnh khác nhau phải ra cùng một số.
            image = self.image if turn == 0 else window.grab(window.geometry.client, self.stop)
            found.append(grid_offset(image, grids, self.pos.origin))
            self.wait(0.2)
        if None in found or max(abs(a - b) for a, b in zip(*found)) > 0.5:
            self.put("do_lech", FAIL, "Ảnh lưới chưa đủ rõ để đo chắc nên tool không bù gì.",
                     "Đóng bảng thuộc tính, hộp thoại đang đè lên túi, đưa chuột ra ngoài game rồi đo lại.")
            return
        self.data["do_lech"] = list(found[0])
        shift = [round(v) if abs(v) >= SMALL else 0 for v in found[0]]
        if shift == [0, 0]:
            self.put("do_lech", PASS, "Ngang {:g}, dọc {:g} px: ảnh khớp vị trí game.".format(*found[0]))
        else:
            self.data["do_lech_bu"] = shift
            self.put("do_lech", PASS, "Ngang {:g}, dọc {:g} px: tool tự bù khi chụp.".format(*found[0]))

    def _pictures(self, snap):
        """Ảnh chỉ cắt đúng lưới túi, bảng Đúc lại và bảng nâng cấp lạ, và chỉ khi không hộp nào khác đè lên."""
        wanted = {name: layout.bounds(cells) for name, _targets, cells in self.grids}
        for d in snap.dialogs:
            if d["layer"] and str(d["name"]).startswith(WEAPON_DIALOG) and d["name"] != "Win_EquipServ_Main":
                wanted[d["name"]] = tuple(map(round, snap.dialog_frame(d)))
        for name, (x, y, w, h) in wanted.items():
            above = snap.dialogs[:next(i for i, d in enumerate(snap.dialogs) if d["name"] == name and d["layer"])]
            frames = [snap.dialog_frame(d) for d in above if d["layer"]]
            if not any(f.left < x + w and x < f.left + f.width and f.top < y + h and y < f.top + f.height for f in frames):
                self.shots[name] = self._cut(x, y, w, h)

    def _cut(self, x, y, w, h, image=None):
        left, top = x - self.pos.origin[0], y - self.pos.origin[1]
        image = image or self.image
        return image.crop((max(0, left), max(0, top), min(image.width, left + w), min(image.height, top + h)))

    def _filled(self, frame):
        x, y, w, h = (round(v) for v in frame)
        core = np.asarray(self._cut(x + w // 4, y + h // 4, w // 2, h // 2).convert("RGB"))
        return core.size > 0 and (float(core.std()) >= 13 or int(core.max()) >= 65)

    def _hover(self, window):
        snap = self.reader.snapshot()
        spots = []
        if self.items["duc_lai"]["ket_qua"] == PASS and self._filled(frame := snap.frame(layout.ARTIFACT_ITEM)):
            spots.append(("Win_EquipServ_ArtifactRebuild", "Img_Equip", frame.center))
        for _name, targets, cells in self.grids:
            spots += [(*layout.cell_key(t), f.center) for t, f in zip(targets, cells) if self._filled(f)][:2]
        if not spots:
            self.put("bang_mon", CLOSED, "Không thấy món nào để rê thử.",
                     "Mở Túi B có ít nhất một món, hoặc bảng Đúc lại có vũ khí trong ô, rồi đo lại.")
            return
        guard = self.tools.guard(self.hwnd)
        if problem := guard.wait_clear(lambda s: self.wait(s)):
            raise StopProbe(problem[:1].upper() + problem[1:] + ".")
        self.hook.attach(self.hwnd)
        rest = self.pos.origin[0] + self.pos.size[0] // 2, self.pos.origin[1] + 3
        times, body = [], None
        try:
            for dialog, control, point in spots[:MAX_HOVERS]:
                self.hook.hover(self.hwnd, rest)
                if self._until(lambda s: not s.panels(), 1.5) is None:
                    continue
                start = time.monotonic()
                self.hook.hover(self.hwnd, point)
                snap = self._until(lambda s: any((p.dialog, p.control) == (dialog, control) and not p.compare
                                                 for p in s.panels()), HOVER_S)
                if snap is None:
                    continue
                times.append(round((time.monotonic() - start) * 1000))
                panel = next(p for p in snap.panels() if not p.compare)
                self.data["bang_thuoc_tinh"] = {"khung": self._rect(panel.frame), "than": panel.body and self._rect(panel.body)}
                if body is None and panel.body:  # Phần thân bảng: chỉ có các dòng thuộc tính.
                    self.wait(0.15)
                    fresh = window.grab(window.geometry.client, self.stop)
                    body = self._cut(*map(round, panel.body), fresh)
                    if min(body.size) > 0:
                        self.shots["bang_thuoc_tinh"] = body
        finally:
            self.hook.release()
        if not times:
            self._same()
            self.put("bang_mon", FAIL, f"Đã rê ảo {len(spots[:MAX_HOVERS])} món nhưng game không mở bảng.",
                     "Đưa chuột thật ra ngoài cửa sổ game, đóng hộp thoại đang che, rồi đo lại.")
            return
        self.data["bang_ms"] = max(times)
        x, y, w, h = self.data["bang_thuoc_tinh"]["khung"]
        self.put("bang_mon", PASS, f"Bảng {w:.0f}x{h:.0f} px, game mở sau {max(times)} ms ({len(times)} lần thử).")

    def _until(self, ready, seconds):
        end = time.monotonic() + seconds
        while True:
            snap = self.reader.snapshot()
            if ready(snap):
                return snap
            if time.monotonic() >= end:
                return None
            self.wait(0.04)


# ---------------- File gửi về ----------------

TEXT_FILES = {".log", ".txt", ".jsonl", ".json"}
NEVER_SEND = {"config.json", "bag_config.json", "tu_linh_config.json", "game_target.json", "window_layout.json"}
_TITLE = re.compile(r"LouLx Game[^'\"\[\](),;|\r\n]*")


def clean_text(text: str, names=()) -> str:
    """Bỏ tiêu đề cửa sổ (có tên nhân vật), tên nhân vật đứng riêng và tên tài khoản Windows trong đường dẫn."""
    text = _TITLE.sub("LouLx Game", text)
    for name in names:
        for form in {name, json.dumps(name)[1:-1]}:
            text = re.sub(rf"(?<!\w){re.escape(form)}(?!\w)", "<nhân vật>", text)
    return re.sub(r"(?i)([a-z]:(?:\\{1,2}|/)users(?:\\{1,2}|/))[^\\/\"'\r\n]+", r"\1<tài khoản>", text)


def character_names(text: str) -> set[str]:
    """Tên nhân vật là phần cuối tiêu đề 'LouLx Game - VN - <máy chủ> - <tên>'."""
    found = set()
    for title in _TITLE.findall(text):
        parts = [p.strip() for p in title.split(" - ")]
        if len(parts) >= 4 and len(parts[-1]) >= 2:
            name = parts[-1]
            found.add(json.loads(f'"{name}"') if "\\u" in name else name)
    return found


def make_package(target: Path | None = None, root: Path | None = None) -> Path:
    """Zip gồm kết quả đo và logs dạng chữ. Không kèm cấu hình bộ lọc, ảnh khác hay thư mục matches."""
    root = root or APP_DIR
    target = target or root / f"TNGH-GuiVe-{datetime.datetime.now():%Y%m%d_%H%M%S}.zip"
    logs = root / "logs"
    runs = sorted(p for p in (logs / "DoMay").glob("*") if p.is_dir())
    files = [p for p in (root / PROFILE_PATH.name, root / "crash.log") if p.is_file()]
    files += [p for p in sorted(logs.rglob("*")) if p.is_file() and p.suffix.lower() in TEXT_FILES
              and p.name.lower() not in NEVER_SEND]
    texts = {p: p.read_text(encoding="utf-8", errors="replace") for p in files}
    names = set().union(*map(character_names, texts.values())) if texts else set()
    partial = target.with_name(target.name + ".tmp")
    try:
        with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED) as z:
            for path, text in texts.items():
                z.writestr(path.relative_to(root).as_posix(), clean_text(text, sorted(names, key=len, reverse=True)))
            for path in sorted(runs[-1].glob("*.png")) if runs else ():
                z.write(path, path.relative_to(root).as_posix())
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)
    return target
