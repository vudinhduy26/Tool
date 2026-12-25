"""Cửa sổ 'Đo máy này': chạy đo ở luồng riêng, hiện kết quả từng mục, tạo file gửi về."""
from __future__ import annotations

import datetime
import os
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

import do_may
from app_logger import LOGS_DIR
from win_input import enable_thread_dpi_awareness

HARD_S = 75  # Frida hoặc Windows treo: báo cho người dùng thay vì chờ mãi.
COLORS = {do_may.PASS: "#15803d", do_may.FAIL: "#b91c1c", do_may.CLOSED: "#92400e"}
INTRO = ("Trước khi đo, mở sẵn: Túi B, hai Túi Đế Vương, Shop J và bảng Đúc lại Thần Khí có vũ khí trong ô. Đưa chuột thật "
         "ra ngoài cửa sổ game. Tool gắn Frida để hỏi vị trí và rê ảo vài món, KHÔNG click, KHÔNG gõ phím, xong trong "
         "khoảng một phút.")


class MeasureWindow:
    """find: trả (hwnd, pid) của game đang chọn; manual: điểm chọn tay hiện có, xem do_may.Measure."""

    def __init__(self, root, find, manual, log, on_done):
        self.root, self._find, self._manual, self._log, self._on_done = root, find, manual, log, on_done
        self.stop = threading.Event()
        self.thread: threading.Thread | None = None
        self._run, self._timer = 0, None
        win = self.win = tk.Toplevel(root)
        win.title("Đo máy này")
        win.transient(root)
        width, height = min(980, win.winfo_screenwidth() - 60), min(640, win.winfo_screenheight() - 120)
        win.geometry(f"{width}x{height}")
        win.minsize(560, 380)
        win.columnconfigure(0, weight=1)
        win.rowconfigure(2, weight=1)
        self.intro = tk.Label(win, text=INTRO, justify="left", anchor="w")
        self.intro.grid(row=0, column=0, sticky="ew", padx=10, pady=(8, 2))
        self.status = tk.Label(win, text="", justify="left", anchor="w", font=("Segoe UI", 10, "bold"))
        self.status.grid(row=1, column=0, sticky="ew", padx=10, pady=2)
        box = tk.Frame(win)
        box.grid(row=2, column=0, sticky="nsew", padx=10, pady=4)
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        self.text = tk.Text(box, wrap="word", state="disabled", relief="flat", bg="#f4f7fb", padx=8, pady=6, width=1, height=1,
                            font=("Segoe UI", 9))
        bar = ttk.Scrollbar(box, command=self.text.yview)
        self.text.configure(yscrollcommand=bar.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        bar.grid(row=0, column=1, sticky="ns")
        for verdict, color in COLORS.items():
            self.text.tag_configure(verdict, foreground=color, font=("Segoe UI", 9, "bold"))
        self.text.tag_configure("fix", foreground="#115891", lmargin1=20, lmargin2=20)
        row = ttk.Frame(win)
        row.grid(row=3, column=0, sticky="ew", padx=10, pady=(2, 8))
        self.btn_again = ttk.Button(row, text="Đo lại", command=self.start)
        self.btn_stop = ttk.Button(row, text="Dừng (ESC)", command=self.stop.set)
        self.btn_zip = ttk.Button(row, text="Tạo file gửi về", command=self.package)
        self.btn_close = ttk.Button(row, text="Đóng", command=self.close)
        for button in (self.btn_again, self.btn_stop, self.btn_zip, self.btn_close):
            button.pack(side="left", padx=3)
        win.bind("<Configure>", self._wrap)
        win.bind("<Escape>", lambda _e: self.stop.set())
        win.protocol("WM_DELETE_WINDOW", self.close)

    def _wrap(self, event):
        if event.widget is self.win:
            for label in (self.intro, self.status):
                label.configure(wraplength=max(200, event.width - 24))

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self) -> None:
        if self.running:
            return
        try:
            hwnd, pid = self._find()
        except ValueError as exc:
            self._say(str(exc), "#b91c1c")
            return
        self.stop = threading.Event()
        self.btn_stop.configure(command=self.stop.set)
        self._run += 1
        self._buttons(True)
        self.show([])
        self._say("Đang đo… Đừng dùng chuột trong game, đừng đổi cỡ cửa sổ game.", "#1d4ed8")
        folder = LOGS_DIR / "DoMay" / f"{datetime.datetime.now():%Y%m%d_%H%M%S}"
        run, manual = self._run, self._manual(hwnd)
        self.thread = threading.Thread(target=self._work, args=(run, hwnd, pid, folder, self.stop, manual), daemon=True)
        self.thread.start()
        self._timer = self.root.after(1000, self._watch, run, time.monotonic())

    def _post(self, run, callback, *args) -> None:
        def update():
            if run == self._run and self.win.winfo_exists():
                callback(*args)
        try:
            self.root.after(0, update)
        except (RuntimeError, tk.TclError):
            pass  # Tool đã đóng.

    def _work(self, run, hwnd, pid, folder, stop, manual) -> None:
        log = lambda text: self._post(run, self._log, text)  # noqa: E731
        try:
            enable_thread_dpi_awareness()
            result = do_may.Measure(hwnd, pid, folder, stop, manual=manual, log=log,
                                    progress=lambda rows: self._post(run, self.show, rows)).run()
            if result["nhan_dang"]:
                do_may.save_profile(result)
            self._post(run, self._done, result, folder)
        except Exception as exc:
            self._post(run, self._failed, f"Đo máy lỗi: {type(exc).__name__}: {exc}")

    def _watch(self, run, started) -> None:
        if run != self._run or not self.running or not self.win.winfo_exists():
            return
        if time.monotonic() - started > HARD_S:
            self.stop.set()
            self._failed("Đo quá lâu nên đã yêu cầu dừng. Hãy khởi động lại tool và game rồi đo lại.")
            return
        self._timer = self.root.after(1000, self._watch, run, started)

    def _done(self, result, folder) -> None:
        rows = result["muc"]
        self.show(rows)
        count = {v: sum(r["ket_qua"] == v for r in rows) for v in COLORS}
        summary = f"{count[do_may.PASS]} ĐẠT, {count[do_may.FAIL]} KHÔNG ĐẠT, {count[do_may.CLOSED]} CHƯA MỞ BẢNG"
        if result["nhan_dang"]:
            self._say(f"Xong sau {result['giay']} giây: {summary}. Đã lưu cho cấu hình {result['ma']}.",
                      "#b91c1c" if count[do_may.FAIL] else "#15803d")
        else:
            self._say(f"Chưa đo xong nên không lưu: {result['do_dang']}", "#b91c1c")
        self._log(f"[Đo máy] {summary}. Kết quả: {folder}")
        for r in rows:
            if r["ket_qua"] == do_may.FAIL:
                self._log(f"[Đo máy] {r['muc']}: {r['chi_tiet']} {r['cach_xu_ly']}")
        self._buttons(False)
        self._on_done()

    def _failed(self, text) -> None:
        self._say(text, "#b91c1c")
        self._log(f"[Đo máy] {text}")
        self._buttons(False)

    def _say(self, text, color) -> None:
        self.status.configure(text=text, fg=color)

    def _buttons(self, busy) -> None:
        try:  # Đang đo thì không bấm được nút nào khác của tool (phím F5, F7, F9 do app chặn).
            self.win.grab_set() if busy else self.win.grab_release()
        except tk.TclError:
            pass  # Cửa sổ chưa hiện xong.
        for button in (self.btn_again, self.btn_zip):
            button.configure(state="disabled" if busy else "normal")
        self.btn_stop.configure(state="normal" if busy else "disabled")

    def show(self, rows) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        for r in rows:
            self.text.insert("end", f"{r['ket_qua']}", r["ket_qua"])
            self.text.insert("end", f"   {r['muc']}: {r['chi_tiet']}\n")
            if r["cach_xu_ly"]:
                self.text.insert("end", f"→ {r['cach_xu_ly']}\n", "fix")
        self.text.see("end" if self.running else "1.0")
        self.text.configure(state="disabled")

    def package(self) -> None:
        try:
            path = do_may.make_package()
        except OSError as exc:
            messagebox.showerror("Không tạo được file", str(exc), parent=self.win)
            return
        self._log(f"[Đo máy] Đã tạo {path.name}: kết quả đo và logs, không có cấu hình bộ lọc.")
        self._say(f"Đã tạo {path}. Gửi file này về.", "#15803d")
        self.reveal(path)

    @staticmethod
    def reveal(path) -> None:
        os.startfile(path.parent)

    def close(self) -> None:
        self.stop.set()
        self._run += 1  # Lượt đang chạy không còn được đụng cửa sổ này.
        if self._timer is not None:
            self.root.after_cancel(self._timer)
        self.win.destroy()
