"""Real Tk widgets, no OCR threads, game, hotkeys, input or configuration writes."""
import tkinter as tk
import unittest
from contextlib import ExitStack
from tkinter import ttk
from unittest.mock import patch

import app
from bag_config import BagFilterConfig
from game_target import GameProcess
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

    def test_game_chooser_shows_box_and_reasons_without_hiding_buttons(self):
        games = [GameProcess(n, "xajh.exe", n * 10, "LouLx Game", (1581, 900), box) for n, box in ((1, ""), (2, "Hop_1"))]
        why = {n: f"PID {n} (hộp Sandboxie Hop_{n}): Windows không cho tool mở tiến trình này. Hãy đóng tool rồi mở lại bằng quyền "
                  "Admin." for n in (3, 4)}
        with patch.object(app, "list_game_processes", return_value=games), patch.object(app, "game_problems", return_value=why):
            self.tool._open_game_chooser()
            win = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
            win.geometry("650x440")
            self.root.update()
            tree = next(w for w in descendants(win) if isinstance(w, ttk.Treeview))
            self.assertEqual([tree.set(row, "box") for row in tree.get_children()], ["", "Hop_1"])
            self.assertTrue(any("quyền Admin" in str(w.cget("text")) for w in descendants(win) if isinstance(w, tk.Label)))
            for button in (w for w in descendants(win) if isinstance(w, ttk.Button)):
                self.assertLessEqual(button.winfo_rooty() + button.winfo_height(), win.winfo_rooty() + win.winfo_height(),
                                     button.cget("text"))
                self.assertGreater(button.winfo_height(), 10, button.cget("text"))
            self.assertGreater(tree.winfo_height(), 60)
            win.destroy()

    def test_resize_and_scroll_all_pages(self):
        for index, owner in enumerate((self.bag, self.tool.tulinh_tab, self.tool)):
            self.notebook.select(index)
            layout = owner.workspace
            for geometry, wide in (("760x600", False), ("1366x768", True), ("560x520", False)):
                with self.subTest(index=index, geometry=geometry):
                    self.root.geometry(geometry)
                    self.root.update()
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
                self.root.geometry(size)
                self.root.update()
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
        self.root.geometry("560x520")
        self.root.update()
        self.assertTrue(bag.lbl_mode.winfo_viewable())

    def test_wheel_over_quantity_does_not_change_order(self):
        self.root.geometry("760x600")
        self.root.update()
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
