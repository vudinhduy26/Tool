"""Real Tk widgets, no OCR threads, game, hotkeys, input or configuration writes."""
import threading
import time
import tkinter as tk
import unittest
from contextlib import ExitStack
from pathlib import Path
from tkinter import ttk
from unittest.mock import patch

import app
import do_may
from bag_config import BagFilterConfig
from tu_linh_tab import TuLinhConfig


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        mocks = ExitStack()
        self.addCleanup(mocks.close)
        for model in (app.AppConfig, BagFilterConfig, TuLinhConfig, app.GameTarget):
            mocks.enter_context(patch.object(model, "load", return_value=model()))
            mocks.enter_context(patch.object(model, "save", side_effect=AssertionError("unexpected write")))
        for name in ("_start_hotkey_listener", "_warmup_ocr_async", "_refresh_windows"):
            mocks.enter_context(patch.object(app.AutoTayLuyenApp, name))
        for name in ("set_default_game_target", "VietnameseOCREngine", "load_game_window_rect",
                     "is_admin", "find_window_by_title"):
            mocks.enter_context(patch.object(app, name, return_value=None))
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.tk.call("tk", "scaling", 2.0)
        self.tool = app.AutoTayLuyenApp(self.root)
        self.bag = self.tool.bag_tab
        self.notebook = self.bag.master
        self.root.update()

    def resize(self, size):
        """Đổi cỡ rồi chờ Windows báo xong: máy đang chạy nhiều test thì một lần update() chưa chắc đủ."""
        self.root.geometry(size)
        width, end, same, before = int(size.split("x")[0]), time.monotonic() + 5, 0, None
        while same < 2 and time.monotonic() < end:
            self.root.update()
            now = [(w.winfo_width(), w.winfo_height(), w.winfo_ismapped()) for w in (self.root, *descendants(self.root))]
            same, before = same + 1 if self.root.winfo_width() == width and now == before else 0, now

    def test_resize_and_scroll_all_pages(self):
        for index, owner in enumerate((self.bag, self.tool.tulinh_tab, self.tool)):
            self.notebook.select(index)
            layout = owner.workspace
            for geometry, wide in (("760x600", False), ("1366x768", True), ("560x520", False)):
                with self.subTest(index=index, geometry=geometry):
                    self.resize(geometry)
                    self.assertEqual(layout.wide, wide)
                    self.assertGreater(layout.canvas.winfo_height(), 60)
                    self.assertGreaterEqual(owner.btn_stop.winfo_width(), owner.btn_stop.winfo_reqwidth())
                    self.assertGreaterEqual(owner.btn_start.winfo_width(), owner.btn_start.winfo_reqwidth())
                    before = owner.btn_stop.winfo_rooty()
                    layout.jump(layout.monitor)
                    self.root.update()
                    self.assertEqual(before, owner.btn_stop.winfo_rooty())
                    if not wide:
                        self.assertGreater(layout.canvas.yview()[0], 0)
                    layout.jump(layout.main)
            owner.lbl_status.configure(text="Lỗi rất dài " * 150)
            self.root.update()
            self.assertIn("Xem chi tiết", owner.lbl_status.cget("text"))
            self.assertGreater(layout.canvas.winfo_height(), 40)

    def test_every_control_can_be_reached_on_a_1366x768_screen(self):
        """Màn 768 px, còn 705 px dưới thanh tiêu đề: cửa sổ mở 1180x668. Mở hết các mục rồi cuộn tới từng nút."""
        kinds = (ttk.Button, tk.Button, ttk.Checkbutton, ttk.Combobox, ttk.Spinbox, ttk.Entry)
        for index, owner in enumerate((self.bag, self.tool.tulinh_tab, self.tool)):
            self.notebook.select(index)
            space = owner.workspace
            for button in [w for w in descendants(space.body) if isinstance(w, ttk.Button)
                           and str(w.cget("text")).startswith("+    ")]:
                button.invoke()
            for size in ("1180x668", "900x668"):
                self.resize(size)
                view, body = space.canvas, space.body
                self.assertGreater(view.winfo_height(), 150)
                for fixed in (owner.btn_start, owner.btn_stop, owner.lbl_status):
                    self.assertLessEqual(fixed.winfo_rooty() + fixed.winfo_height(), self.root.winfo_rooty() + 668)
                controls = [w for w in descendants(body) if isinstance(w, kinds) and w.winfo_ismapped()]
                self.assertGreater(len(controls), 10)
                for widget in controls:
                    with self.subTest(index=index, size=size, widget=str(widget)):
                        top = widget.winfo_rooty() - body.winfo_rooty()
                        left = widget.winfo_rootx() - body.winfo_rootx()
                        view.yview_moveto(max(0, top - 5) / body.winfo_height())
                        view.xview_moveto(max(0, left + widget.winfo_width() - view.winfo_width()) / body.winfo_width())
                        view.update_idletasks()
                        x, y = widget.winfo_rootx() - view.winfo_rootx(), widget.winfo_rooty() - view.winfo_rooty()
                        self.assertGreaterEqual(y, 0)
                        if widget.winfo_width() <= view.winfo_width():  # Nút kéo hết bề ngang thì cuộn ngang mới thấy đủ.
                            self.assertGreaterEqual(x, 0)
                        self.assertLessEqual(x + widget.winfo_width(), view.winfo_width() + 1)
                        self.assertLessEqual(y + widget.winfo_height(), view.winfo_height() + 1)
                        inside = widget.master
                        self.assertLessEqual(widget.winfo_x() + widget.winfo_width(), inside.winfo_width() + 1)
                view.yview_moveto(0)
                view.xview_moveto(0)

    def test_measure_button_and_window_fit_every_screen(self):
        """Nút 'Đo máy này' và các nút đầu trang thấy đủ ở mọi bề ngang; cửa sổ đo dùng được ở 1366x768."""
        tool = self.tool
        buttons = tool.btn_measure, tool.btn_game_target, tool.btn_save_game_pos, tool.btn_snap_game
        for text in ("Đo máy này", "⚠ Đo máy này"):
            tool.btn_measure.configure(text=text)
            for size in ("1180x668", "900x668", "560x520"):
                self.resize(size)
                tool._fit_banner()
                self.root.update()
                for button in buttons:
                    with self.subTest(size=size, button=button.cget("text")):
                        self.assertGreaterEqual(button.winfo_width(), button.winfo_reqwidth())
                        self.assertGreaterEqual(button.winfo_rootx(), self.root.winfo_rootx())
                        self.assertLessEqual(button.winfo_rootx() + button.winfo_width(),
                                             self.root.winfo_rootx() + self.root.winfo_width())
        release, seen = threading.Event(), {}

        class Measure:
            def __init__(self, hwnd, pid, folder, stop, *, manual, log, progress):
                seen.update(hwnd=hwnd, pid=pid, manual=manual, stop=stop)
                self.progress = progress

            def run(self):
                rows = [{"muc": title, "ket_qua": verdict, "chi_tiet": "chi tiết dài " * 12, "cach_xu_ly": "làm thế này"}
                        for title, verdict in zip(do_may.TITLES.values(), (do_may.PASS, do_may.FAIL, do_may.CLOSED) * 9)]
                self.progress(rows[:3])
                release.wait(10)
                return {"nhan_dang": {"dpi": 96}, "ma": "abc", "giay": 3, "do_dang": "", "muc": rows}

        def pump(ready):
            end = time.monotonic() + 10
            while not ready() and time.monotonic() < end:
                self.root.after(20, self.root.quit)
                self.root.mainloop()  # Luồng đo chỉ gửi việc về được khi vòng lặp chính đang chạy.
            self.assertTrue(ready())
        with patch.object(do_may, "Measure", Measure), patch.object(do_may, "save_profile") as save, \
                patch.object(tool, "_measure_target", return_value=(5, 6)), patch.object(tool, "_log"), \
                patch.object(app, "get_client_screen_rect", return_value=None):
            tool.btn_measure.invoke()
            window = tool._measure
            pump(lambda: "chi tiết" in window.text.get("1.0", "end"))
            self.assertTrue(tool._any_tab_busy())
            with patch.object(self.bag, "_log") as log, patch.object(tool.tulinh_tab, "_log") as other:
                self.bag.start_auto()   # F7, F5 và F9 trong lúc đo: không chạy.
                tool.tulinh_tab.start_auto()
                tool.start_auto()
                self.assertIn("Đang đo máy", log.call_args.args[0] + other.call_args.args[0])
            self.assertFalse(self.bag.is_running or tool._running or tool.tulinh_tab.is_running)
            for size in ("980x640", "560x380"):
                window.win.geometry(size)
                self.root.update()
                for button in (window.btn_again, window.btn_stop, window.btn_zip, window.btn_close):
                    self.assertLessEqual(button.winfo_rooty() + button.winfo_height(),
                                         window.win.winfo_rooty() + window.win.winfo_height())
                    self.assertLessEqual(button.winfo_rootx() + button.winfo_width(),
                                         window.win.winfo_rootx() + window.win.winfo_width())
                self.assertGreater(window.text.winfo_height(), 100)
            window.btn_stop.invoke()
            self.assertTrue(seen["stop"].is_set())
            release.set()
            pump(lambda: not window.running and "Đã lưu" in window.status.cget("text"))
            save.assert_called_once()
            self.assertEqual((seen["hwnd"], seen["pid"], seen["manual"]), (5, 6, {"loi": []}))
            self.assertFalse(tool._any_tab_busy())
            with patch.object(do_may, "make_package", return_value=Path("C:/x/TNGH-GuiVe-1.zip")), \
                    patch.object(type(window), "reveal") as reveal:
                window.btn_zip.invoke()
                reveal.assert_called_once()
            window.close()
            tool.btn_measure.invoke()  # Mở lại được sau khi đóng.
            pump(lambda: not tool._measure.running)
            tool._measure.close()

    def test_run_mode_is_shown_next_to_the_start_button(self):
        bag = self.bag
        bag.var_scan_only.set(True)
        self.assertIn("CHỈ QUÉT THỬ", bag.lbl_mode.cget("text"))
        scan_colour = bag.lbl_mode.cget("bg")
        bag.var_scan_only.set(False)
        bag.var_auto_buy.set(True)
        self.assertIn("CHẠY THẬT", bag.lbl_mode.cget("text"))
        self.assertIn("MUA", bag.lbl_mode.cget("text"))
        self.assertNotEqual(bag.lbl_mode.cget("bg"), scan_colour)
        bag.var_auto_buy.set(False)
        self.assertNotIn("MUA", bag.lbl_mode.cget("text"))
        self.resize("560x520")
        self.assertTrue(bag.lbl_mode.winfo_viewable())

    def test_wheel_over_quantity_does_not_change_order(self):
        self.resize("760x600")
        qty = self.bag.var_buy_qty
        field = next(w for w in descendants(self.bag) if isinstance(w, ttk.Spinbox)
                     and str(w.cget("textvariable")) == str(qty))
        before = qty.get()
        field.event_generate("<MouseWheel>", delta=-120)
        self.root.update()
        self.assertEqual(qty.get(), before)
        self.assertGreater(self.bag.workspace.canvas.yview()[0], 0)

    def test_purchase_actions_and_cancel(self):
        buttons = {w.cget("text"): w for w in descendants(self.bag) if isinstance(w, ttk.Button)}
        buttons["+    Tọa độ mua và thử nhập số lượng"].invoke()
        self.root.update()
        with patch.object(self.bag, "_test_buy") as buy, patch("bag_filter_tab.messagebox.askyesno") as confirm:
            buttons["Thử nhập SL • Không mua"].invoke()
            buy.assert_called_once_with(confirm=False)
            confirm.assert_not_called()
            buy.reset_mock()
            confirm.return_value = False
            buttons["Mua thật…"].invoke()
            buy.assert_not_called()
            confirm.return_value = True
            buttons["Mua thật…"].invoke()
            buy.assert_called_once_with(confirm=True)
