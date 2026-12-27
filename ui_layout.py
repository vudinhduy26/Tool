"""Shared Tk layout. Only measure widgets here, never scale game coordinates."""
import tkinter as tk
from tkinter import ttk
from tkinter import font, messagebox


def theme(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=("Segoe UI", 9), foreground="#203550", background="#ffffff",
                    bordercolor="#d4dfea", lightcolor="#ffffff", darkcolor="#d4dfea")
    style.configure("TButton", width=-1, padding=(8, 4), background="#edf3f9")
    style.map("TButton", background=[("active", "#dce9ff")])
    style.configure("TNotebook", background="#eef3f8", tabmargins=0)
    style.map("TNotebook.Tab", expand=[("selected", "0 0 0 0")])
    style.configure("TNotebook.Tab", padding=(12, 6), font=("Segoe UI", 10, "bold"))
    style.map("TNotebook.Tab", background=[("selected", "#145693"), ("!selected", "#edf3f9")],
              foreground=[("selected", "white")])
    style.configure("Section.TLabelframe.Label", foreground="#115891", font=("Segoe UI", 10, "bold"))
    style.configure("Fold.TButton", anchor="w", padding=(10, 7), background="#e6eff9",
                    foreground="#154977", font=("Segoe UI", 9, "bold"))
    style.configure("Danger.TButton", foreground="#ad241a", background="#ffede9")
    style.configure("Treeview", rowheight=font.Font(root, font=("Segoe UI", 9)).metrics("linespace") + 6)
    style.configure("Treeview.Heading", background="#edf3f9")
    style.map("Treeview", background=[("selected", "#18598c")], foreground=[("selected", "white")])
    root.configure(bg="#eef3f8")


def fold(parent, row, title):
    panel = ttk.Frame(parent, padding=6)

    def toggle():
        if panel.winfo_manager():
            panel.grid_remove()
            button.configure(text="+    " + title)
        else:
            panel.grid(row=row + 1, column=0, sticky="ew")
            button.configure(text="−    " + title)
            # Opening a wide form can move it below the main settings.
            button.focus_set()

    button = ttk.Button(parent, text="+    " + title, style="Fold.TButton", command=toggle)
    button.grid(row=row, column=0, sticky="ew", pady=(0, 4))
    return panel


class Workspace:
    def __init__(self, page):
        page.columnconfigure(0, weight=1)
        page.rowconfigure(1, weight=1)
        self.controls = ttk.Frame(page)
        self.controls.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.controls.columnconfigure((0, 1), weight=1, uniform="action")
        canvas = self.canvas = tk.Canvas(page, highlightthickness=0, bg="white",
                                        width=1, height=1)
        canvas.grid(row=1, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(page, command=canvas.yview)
        vertical.grid(row=1, column=1, sticky="ns")
        self.horizontal = ttk.Scrollbar(page, orient="horizontal", command=canvas.xview)
        canvas.configure(yscrollcommand=vertical.set, xscrollcommand=self.horizontal.set)
        body = self.body = ttk.Frame(canvas)
        self.window = canvas.create_window(0, 0, anchor="nw", window=body)
        self.main = ttk.Frame(body)
        self.tools = ttk.Frame(body)
        self.monitor = ttk.Frame(body)
        for panel in (self.main, self.tools, self.monitor):
            panel.columnconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)
        self.main.grid(row=0, column=0, sticky="new")
        self.tools.grid(row=1, column=0, sticky="new")
        self.monitor.grid(row=2, column=0, sticky="new")
        body.columnconfigure(0, weight=1)
        self.wide = False
        self.shortcuts = ttk.Frame(self.controls)
        self.shortcuts.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        for title, section in (("Thiết lập", self.main), ("Hiệu chỉnh & thử", self.tools),
                               ("Kết quả & nhật ký", self.monitor)):
            ttk.Button(self.shortcuts, text=title, command=lambda s=section: self.jump(s)).pack(
                side="left", expand=True, fill="x", padx=1)
        for widget in (canvas, body, self.main, self.tools, self.monitor):
            widget.bind("<Configure>", self.resize)
        page.winfo_toplevel().bind("<MouseWheel>", self.wheel, add="+")
        page.winfo_toplevel().bind("<FocusIn>", self.reveal, add="+")

    def jump(self, section):
        self.canvas.xview_moveto(0)
        self.canvas.yview_moveto(section.winfo_y() / self.body.winfo_height())

    def resize(self, event):
        width = self.canvas.winfo_width()
        primary = self.main.winfo_reqwidth()
        secondary = max(self.tools.winfo_reqwidth(), self.monitor.winfo_reqwidth())
        wide = width >= primary + secondary + 16
        if wide != self.wide:
            self.wide = wide
            self.body.columnconfigure(1, weight=int(wide))
            if wide:
                self.shortcuts.grid_remove()
            else:
                self.shortcuts.grid()
            self.main.grid_configure(rowspan=2 if wide else 1,
                                     padx=(0, 16 if wide else 0))
            self.tools.grid_configure(column=int(wide), row=int(not wide))
            self.monitor.grid_configure(column=int(wide), row=1 if wide else 2)
            focused = self.canvas.focus_get()
            if focused and str(focused).startswith(str(self.tools) + "."):
                self.canvas.after_idle(self.reveal_widget, focused)
        required = max(primary, secondary)
        if required > width:
            self.horizontal.grid(row=2, column=0, sticky="ew")
        else:
            self.horizontal.grid_remove()
            self.canvas.xview_moveto(0)
        self.canvas.itemconfigure(self.window, width=max(width, required))
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def wheel(self, event):
        if not str(event.widget).startswith(str(self.body) + "."):
            return
        if isinstance(event.widget, (tk.Text, tk.Listbox, ttk.Treeview)) and event.widget.yview() != (0., 1.):
            return
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def protect_inputs(self, parent):
        # Mouse wheel over a field must scroll the page without changing a purchase.
        for child in parent.winfo_children():
            if isinstance(child, (ttk.Spinbox, ttk.Combobox)):
                child.bind("<MouseWheel>", self.wheel)
            self.protect_inputs(child)

    def reveal(self, event):
        self.reveal_widget(event.widget)

    def reveal_widget(self, widget):
        if not str(widget).startswith(str(self.body) + "."):
            return
        for axis in ("x", "y"):
            size = "width" if axis == "x" else "height"
            start = getattr(widget, "winfo_root" + axis)() - getattr(self.body, "winfo_root" + axis)()
            end = start + getattr(widget, "winfo_" + size)()
            total = getattr(self.body, "winfo_" + size)()
            view = getattr(self.canvas, axis + "view")
            lo, hi = view()
            if start < lo * total:
                view("moveto", max(0, start - 12) / total)
            elif end > hi * total:
                view("moveto", (end + 12) / total - (hi - lo))


class Status(ttk.Label):
    """Keep controls accessible even when an exception contains a long traceback."""

    def __init__(self, parent, **options):
        super().__init__(parent, **options)
        self.full_text = options["text"]
        self.bind("<Button-1>", self.details)
        self.bind("<Return>", self.details)

    def details(self, event):
        if str(self.cget("takefocus")) == "1":
            messagebox.showinfo("Trạng thái", self.full_text, parent=self)

    def configure(self, cnf=None, **options):
        if "text" in options:
            self.full_text = options["text"]
        if "text" in options or "wraplength" in options:
            width = int(options.get("wraplength", self.cget("wraplength")) or 300)
            face = font.Font(self, font=self.cget("font"))
            summary = " ".join(self.full_text.split())
            long = face.measure(summary) > 1.8 * width
            if long:
                summary = summary[:180]
                suffix = "…  [Xem chi tiết]"
                low, high = 0, len(summary)
                while low < high:
                    mid = (low + high + 1) // 2
                    if face.measure(summary[:mid] + suffix) <= 1.7 * width:
                        low = mid
                    else:
                        high = mid - 1
                summary = summary[:low] + suffix
            options.update(text=summary, cursor="hand2" if long else "", takefocus=int(long))
        return super().configure(cnf, **options)

    config = configure


def finish(owner, workspace):
    controls = workspace.controls
    owner.btn_start.configure(bg="#05755c", pady=5, font=("Segoe UI", 10, "bold"))
    owner.btn_stop.configure(pady=5, disabledforeground="#726b70", font=("Segoe UI", 10, "bold"))
    owner.btn_stop.configure(bg="#eee8e9")

    def wrap_status(event):
        for label in (owner.lbl_status, owner.lbl_stats):
            label.configure(wraplength=max(1, event.width - 16))

    controls.bind("<Configure>", wrap_status)
    workspace.protect_inputs(workspace.body)
    owner.txt_log.configure(width=1, relief="flat", bg="#f4f7fb", padx=6, pady=4)
    owner.txt_ocr.configure(width=1, relief="flat", padx=6, pady=4)
    owner.lbl_preview.configure(height=4, bg="#203550")
    owner.workspace = workspace
