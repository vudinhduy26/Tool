"""Kiểm tra sandbox: tool có dùng được với game đang mở (nhất là trong Sandboxie) hay không. CHỈ ĐỌC.

    KiemTraSandbox.bat, hoặc  TNGH-Tool.exe --kiem-tra-sandbox [PID]     (bản nguồn: python exe/launch.py --kiem-tra-sandbox)

Không click, không gõ phím, không gửi thông điệp nào vào cửa sổ game, không đổi thiết lập Sandboxie. Frida chỉ gắn rồi gỡ
ngay, không nạp script nào. Ảnh WGC chỉ để xem có chụp được không rồi bỏ, không lưu.

Kết quả là đúng một file KetQua-Sandbox-<giờ>.txt cạnh tool. File đó để gửi đi nên không có tiêu đề cửa sổ, tên nhân vật, tên
hộp tự đặt, tên tài khoản Windows, tên máy hay đường dẫn; lời báo lỗi của Windows và Frida đi qua clean().
"""
from __future__ import annotations

import ctypes
import datetime
import getpass
import hashlib
import os
import re
import sys
import threading
import time
from pathlib import Path

import win32api
import win32gui
import win32process
import win32security

from config import APP_DIR
from dpi_scale import measure_game_dpi
from frida_session import LOW_END, free_space_mb, low_space_warning
from game_target import GAME_EXE, all_windows, list_game_processes, process_path, running_pids, window_pid
from quantity_source import BUILDS, CLASS
from sandboxie import UNKNOWN, box_of, split_class, tool_is_boxed

FLAG = "--kiem-tra-sandbox"
DEFAULT_BOX = "DefaultBox"  # Tên hộp có sẵn của Sandboxie, không phải tên người dùng đặt.
STEP_S = 20.0               # Lâu nhất cho một lần gắn Frida hoặc chụp WGC.
LEVELS = ((0x4000, "Hệ thống"), (0x3000, "Cao (Admin)"), (0x2000, "Trung bình"), (0x1000, "Thấp"), (0, "Không tin cậy"))


def pid_argument(argv) -> int | None:
    """PID sau cờ, nếu có: chỉ kiểm tra đúng tiến trình đó."""
    rest = argv[argv.index(FLAG) + 1:]
    return int(rest[0]) if rest and rest[0].isdigit() else None


def clean(text, secrets=()) -> str:
    """Bỏ đường dẫn và mọi chữ riêng tư khỏi lời báo lỗi trước khi ghi vào file gửi đi."""
    text = " ".join(str(text).split())
    text = re.sub(r"""(?i)(?:[a-z]:[\\/]|\\\\|\\device\\).*?(?=['"]|$)""", "<đường dẫn>", text)
    for secret in sorted({s for s in secrets if s and len(s) > 1}, key=len, reverse=True):
        text = re.sub(rf"(?i)(?<!\w){re.escape(secret)}(?!\w)", "<đã che>", text)
    return text


def title_parts(title: str) -> list[str]:
    """Cả tiêu đề và từng phần của nó: tên nhân vật nằm ở một trong các phần đó."""
    plain = title.replace("[#]", " ").strip()
    return [title, plain, *(part.strip() for part in plain.split(" - "))]


def limited(work, seconds: float):
    """Chạy `work` ở luồng riêng; Windows hoặc Frida treo thì báo quá giờ thay vì đứng mãi."""
    box = {}

    def run():
        try:
            box["value"] = work()
        except BaseException as exc:
            box["error"] = exc
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():
        raise TimeoutError(f"quá {seconds:.0f} giây không xong")
    if "error" in box:
        raise box["error"]
    return box["value"]


class Tools:
    """Mọi thứ chạm vào Windows và game, để test thay được bằng bản giả."""
    running = staticmethod(running_pids)
    windows = staticmethod(all_windows)
    pid_of = staticmethod(window_pid)
    path_of = staticmethod(process_path)
    boxed = staticmethod(tool_is_boxed)

    @staticmethod
    def listed() -> set[int]:
        return {g.pid for g in list_game_processes()}

    @staticmethod
    def admin() -> bool:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())

    @staticmethod
    def level(pid: int) -> int:
        """Mức quyền (integrity) của tiến trình. Windows chỉ cho gửi thông điệp tới cửa sổ có mức bằng hoặc thấp hơn."""
        process = win32api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        try:
            token = win32security.OpenProcessToken(process, win32security.TOKEN_QUERY)
            try:
                sid = win32security.GetTokenInformation(token, win32security.TokenIntegrityLevel)[0]
                return sid.GetSubAuthority(sid.GetSubAuthorityCount() - 1)
            finally:
                token.Close()
        finally:
            process.Close()

    @staticmethod
    def modules(pid: int) -> set[str]:
        """Tên các DLL đã nạp (không kèm đường dẫn): SbieDll.dll cho biết chắc là trong hộp."""
        process = win32api.OpenProcess(0x410, False, pid)  # QUERY_INFORMATION | VM_READ
        try:
            return {Path(win32process.GetModuleFileNameEx(process, m)).name.lower()
                    for m in win32process.EnumProcessModulesEx(process, 3)}  # LIST_MODULES_ALL
        finally:
            process.Close()

    @staticmethod
    def digest(path: str) -> str:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    @staticmethod
    def low_space(pid: int) -> tuple[str, str]:
        space = free_space_mb(pid, LOW_END)
        return (f"{space[1]:.0f} MB, khoảng liền lớn nhất {space[0]:.0f} MB" if space else "không đo được", low_space_warning(pid))

    @staticmethod
    def attach(pid: int) -> None:
        import frida
        frida.attach(pid).detach()

    @staticmethod
    def client(hwnd: int):
        dpi = measure_game_dpi(hwnd)
        return win32gui.GetClientRect(hwnd)[2:], bool(win32gui.IsIconic(hwnd)), dpi.monitor_dpi if dpi else None

    @staticmethod
    def capture(hwnd: int):
        """Ảnh client của cửa sổ, chỉ trong bộ nhớ."""
        from wgc_capture import WgcCaptureError, open_wgc_window
        with open_wgc_window(hwnd) as capture:
            for attempt in range(3):
                try:
                    return capture._grab_once(capture.geometry.client, threading.Event())  # grab() ghi thêm file log.
                except WgcCaptureError:
                    if attempt == 2:
                        raise


class Check:
    def __init__(self, path: Path, *, tools=Tools, step=STEP_S, progress=lambda text: None):
        self.path, self.tools, self.step, self.progress = path, tools, step, progress
        self.lines: list[str] = []
        self.boxes: list[str] = []
        self.secrets = {getpass.getuser(), os.environ.get("COMPUTERNAME", ""), Path.home().name}

    def note(self, text: str = "") -> None:
        """Ghi file sau mỗi dòng: có sự cố giữa chừng thì vẫn còn phần đã kiểm."""
        self.lines.append(text)
        self.path.write_text("\r\n".join(self.lines) + "\r\n", encoding="utf-8-sig", newline="")

    def box_name(self, box: str) -> str:
        if not box or box == DEFAULT_BOX:
            return box
        if box == UNKNOWN:
            return "không rõ tên"
        if box not in self.boxes:
            self.boxes.append(box)
        return f"hộp số {self.boxes.index(box) + 1} (tên tự đặt, đã che)"

    def attempt(self, label: str, work, *, limit=False):
        """Ghi 'label: kết quả' hoặc 'label: KHÔNG, lý do'. Trả về (được không, giá trị)."""
        try:
            value = limited(work, self.step) if limit else work()
        except Exception as exc:
            self.note(f"  {label}: KHÔNG ĐƯỢC. {type(exc).__name__}: {clean(exc, self.secrets)}")
            return False, None
        return True, value

    def run(self, only: int | None = None) -> None:
        tools, version = self.tools, sys.getwindowsversion()
        started = time.monotonic()
        self.note("KIỂM TRA SANDBOX (chỉ đọc). File này không có tên nhân vật, tên tài khoản Windows hay đường dẫn.")
        self.note(f"Lúc {datetime.datetime.now():%d/%m/%Y %H:%M:%S}. "
                  f"Windows {11 if version.build >= 22000 else version.major} build {version.build}.")
        self.note(f"Tool chạy quyền Admin: {'có' if tools.admin() else 'KHÔNG'}. "
                  f"Tool nằm trong hộp Sandboxie: {'CÓ, hãy mở tool bên ngoài hộp' if tools.boxed() else 'không'}.")
        found: dict[int, list] = {pid: [] for pid in ([only] if only else tools.running())}
        for hwnd, title, name, visible in tools.windows():
            pid = tools.pid_of(hwnd)
            if pid in found or pid and not only and split_class(name)[1] == CLASS:
                found.setdefault(pid, []).append((hwnd, title, name, visible))
                self.secrets.update(title_parts(title))
                self.secrets.add(split_class(name)[0] if split_class(name)[0] != DEFAULT_BOX else "")
        self.note(f"Số tiến trình game tìm thấy: {len(found)}.")
        if not found:
            self.note(f"KHÔNG THẤY {GAME_EXE}. Hãy mở game trong Sandboxie, vào hẳn nhân vật rồi chạy lại file này.")
        listed = tools.listed()
        for number, (pid, windows) in enumerate(sorted(found.items()), 1):
            self.progress(f"Đang kiểm tra game {number}/{len(found)}…")
            self.process(pid, windows, pid in listed)
        self.note()
        self.note(f"XONG sau {time.monotonic() - started:.0f} giây.")

    def process(self, pid: int, windows: list, listed: bool) -> None:
        tools = self.tools
        box = max((box_of(name, title) for _h, title, name, _v in windows), default="")
        self.note()
        self.note(f"=== PID {pid} ===")
        self.note(f"  Hộp Sandboxie: {self.box_name(box) or 'không thấy dấu hiệu ở cửa sổ'}")
        self.note(f"  Có trong danh sách chọn game của tool: {'có' if listed else 'KHÔNG'}")
        exe = tools.path_of(pid)
        self.note(f"  Mở được tiến trình: {'có' if exe else 'KHÔNG'}")
        if exe:
            name = Path(exe).name.lower()
            inside = any(part.lower() == "sandbox" for part in Path(exe).parts)
            self.note(f"  Đúng tên {GAME_EXE}: {'có' if name == GAME_EXE else 'KHÔNG'}. "
                      f"File exe là bản chép trong thư mục Sandbox: {'có' if inside else 'không'}.")
            ok, digest = self.attempt("Đọc SHA-256", lambda: tools.digest(exe))
            if ok:
                build = BUILDS.get(digest, {})
                self.note(f"  SHA-256: {'KHỚP bản ' + build['label'] if build else 'KHÔNG khớp bản nào tool biết'} ({digest})")
        ok, level = self.attempt("Đọc mức quyền", lambda: (tools.level(pid), tools.level(os.getpid())))
        if ok:
            names = [next(text for low, text in LEVELS if value >= low) for value in level]
            self.note(f"  Mức quyền: game {names[0]}, tool {names[1]}. Windows cho tool gửi thao tác vào cửa sổ: "
                      f"{'có' if level[1] >= level[0] else 'KHÔNG'} (suy từ mức quyền, không gửi thử).")
        ok, modules = self.attempt("Xem DLL đã nạp", lambda: tools.modules(pid))
        if ok:
            self.note(f"  Sandboxie đã nạp SbieDll.dll vào game: {'có' if 'sbiedll.dll' in modules else 'không'}")
        self.frida(pid, bool(exe))
        self.note(f"  Số cửa sổ: {len(windows)}")
        for hwnd, title, name, visible in windows:
            self.window(hwnd, title, name, visible)

    def frida(self, pid: int, opened: bool) -> None:
        if not opened:  # Frida sẽ tự hỏi quyền Admin cho tiến trình phụ của nó: không để hiện thêm hộp thoại lạ.
            self.note("  Gắn Frida: BỎ QUA vì Windows chưa cho mở tiến trình.")
            return
        ok, space = self.attempt("Đo bộ nhớ thấp", lambda: self.tools.low_space(pid))
        if ok:
            self.note(f"  Bộ nhớ thấp của game còn trống: {space[0]}")
            if space[1]:
                self.note("  Gắn Frida: BỎ QUA để khỏi làm game lỗi vì sắp hết bộ nhớ thấp. Khởi động lại game rồi chạy lại.")
                return
        started = time.monotonic()
        if self.attempt("Gắn Frida", lambda: self.tools.attach(pid), limit=True)[0]:
            self.note(f"  Gắn Frida: ĐƯỢC, đã gỡ ngay ({time.monotonic() - started:.1f} giây)")

    def window(self, hwnd: int, title: str, name: str, visible: bool) -> None:
        box, base = split_class(name)
        shown = f"Sandbox:<{self.box_name(box)}>:{base}" if box else base
        signs = [text for text, there in (("có chữ LouLx Game", "LouLx Game" in title), ("có dấu [#]", "[#]" in title)) if there]
        self.note(f"  - Cửa sổ {hwnd}: lớp {clean(shown, self.secrets)!r}, {'đang hiện' if visible else 'ẩn'}, tiêu đề "
                  f"{'trống' if not title else 'đã che' + (' (' + ', '.join(signs) + ')' if signs else '')}")
        if base != CLASS:
            return
        ok, state = self.attempt("  Cỡ cửa sổ", lambda: self.tools.client(hwnd))
        if ok:
            self.note(f"    Khung game {state[0][0]}x{state[0][1]}, DPI {state[2] or 'không đo được'}"
                      f"{', đang THU NHỎ' if state[1] else ''}")
        if not visible or ok and state[1]:
            self.note("    Chụp WGC: BỎ QUA vì cửa sổ đang ẩn hoặc thu nhỏ. Mở cửa sổ game lên rồi chạy lại.")
            return
        ok, image = self.attempt("  Chụp WGC", lambda: self.tools.capture(hwnd), limit=True)
        if ok:
            low, high = image.convert("L").getextrema()
            self.note(f"    Chụp WGC: {'ĐƯỢC' if high - low > 8 else 'CÓ ẢNH NHƯNG TRỐNG MỘT MÀU'}, {image.width}x{image.height}")


def result_path() -> Path:
    return APP_DIR / f"KetQua-Sandbox-{datetime.datetime.now():%Y%m%d-%H%M%S}.txt"


def run(only: int | None = None) -> int:
    """Cửa sổ nhỏ báo đang chạy, xong thì mở thư mục và chọn sẵn file kết quả."""
    import subprocess
    import tkinter as tk

    path = result_path()
    root = tk.Tk()
    root.title("Kiểm tra sandbox")
    root.resizable(False, False)
    status = tk.StringVar(value="Đang kiểm tra, thường chưa tới một phút.\nKhông cần làm gì, đừng tắt game.")
    tk.Label(root, textvariable=status, justify="left", wraplength=460, font=("Segoe UI", 11), padx=20, pady=16).pack()
    state = {}

    def work() -> None:
        try:
            Check(path, progress=lambda text: state.update(text=text)).run(only)
            state["done"] = f"Xong. Hãy gửi file này về:\n{path.name}\n\nFile không có tên nhân vật hay tên máy của bạn."
        except Exception as exc:
            state["done"] = f"Không kiểm tra được: {type(exc).__name__}: {clean(exc)}\nHãy chụp cửa sổ này gửi về."

    def show_file() -> None:
        subprocess.Popen(f'explorer /select,"{path}"')

    def poll() -> None:
        if "done" not in state:
            if "text" in state:
                status.set(f"{state['text']}\nKhông cần làm gì, đừng tắt game.")
            root.after(200, poll)
            return
        status.set(state["done"])
        row = tk.Frame(root)
        row.pack(pady=(0, 14))
        tk.Button(row, text="Mở thư mục chứa file", command=show_file).pack(side="left", padx=6)
        tk.Button(row, text="Đóng", command=root.destroy).pack(side="left", padx=6)
        if path.exists():
            show_file()

    threading.Thread(target=work, daemon=True).start()
    root.after(200, poll)
    root.mainloop()
    return 0
