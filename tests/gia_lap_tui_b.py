"""Chạy phần Túi B của thu_that.run() với app thật trên một game giả nhận thông điệp chuột/phím. Không đụng cửa sổ nào.

    python tests/gia_lap_tui_b.py <thư mục tạm> <tình huống>...      mỗi tình huống in ra một dòng JSON
Mua, đọc, hủy, chuyển là mã thật của F7 và CursorlessInput thật; chỉ PostMessage, WGC, phiên Frida là giả.
"""
import contextlib
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import win32gui
from PIL import Image, ImageDraw

import app as app_module
import app_logger
import bag_cursorless
import bag_filter_tab
import game_target
import layout_source as layout
import thu_that
import thu_tui_b
from bag_config import BagFilterConfig, ShopItemTarget
from config import AppConfig, StatRule
from layout_fakes import Scene
from test_bag_frida_filter import desc
from test_owner_log_2312 import LOG, SCALE
from tooltip_text import bag_item_lines

CLIENT = (*LOG.origin, *LOG.size)
TITLE = "LouLx Game - VN - Kiếm Ảnh Tình Xưa - 66B  [ID:1050758]"
OTHER_TITLE = "LouLx Game - VN - Kiếm Ảnh Tình Xưa - Nhên"
KEEP = "Win_InventoryExtra1"
REAL_SLEEP = time.sleep


def item(n, *, good=False):
    return desc([f"Lực Đạo + {500 if good else 100 + n}", "Sinh Lực + 8495", "Kháng Thổ+ 20%", "Nội Lực + 4102"],
                "[Hoa Sơn]Hữu Phong+3")


GOOD, SHORT = item(0, good=True), "^1EFF00Sinh Lực + 518\rNội Lực + 254"  # SHORT: món thiếu OPT, không có kỹ năng.
OLD = {0: ("cũ A", item(1)), 1: ("cũ B", GOOD), 2: ("cũ C", SHORT), 7: ("cũ D", item(2))}  # Có món cũ giống hệt món mới.


class Game:
    def __init__(self, case):
        self.case, self.title, self.guard = case, TITLE, None
        self.scene = Scene(LOG, SCALE)
        self.bag = {} if case == "túi trống" else dict(OLD)
        if case == "ít ô trống":
            self.bag = {i: (f"cũ {i}", item(i)) for i in range(31)}
        self.vault = {0: ("đồ cất", item(9))}
        if case == "Đế Vương đầy":
            self.vault = {i: (f"đồ cất {i}", item(i)) for i in range(20)}
        self.new = [item(1), GOOD, item(3), item(4), GOOD]
        if case == "món mới thiếu dòng":
            self.new[3] = SHORT
        self.point, self.held, self.qty, self.popup, self.box = (0, 0), None, "1", None, None
        self.bought, self.enters, self.drawn = 0, 0, (None, None)
        self.destroyed, self.records, self.sent = [], [], []
        self.stuck = case == "chuột dính sẵn"  # Chuột cầm món ngoài lúc tool nhấc.
        if case.startswith("tiếp tục"):
            self.bag = {4: OLD[0], 5: OLD[2], 9: ("mới 0", item(11)), **{10 + n: (f"mới {n}", text) for n, text in enumerate(
                [GOOD, item(13), item(14), item(15)], 1)}}
            if case == "tiếp tục thiếu món":
                del self.bag[12]
            if case == "tiếp tục trùng món cũ":
                self.bag[4] = ("cũ A", item(11))
            if case == "tiếp tục hai món":
                self.bag = {i: v for i, v in self.bag.items() if v[0] not in ("mới 0", "mới 1", "mới 2")}

    # ---- game vẽ gì ----

    def cell(self):
        snap = self.scene.snapshot()
        for kind, bag, items in (("bag", None, self.bag), ("keep", KEEP, self.vault)):
            d = snap.dialog(kind, bag)
            for i, name in enumerate(layout.CELL_NAMES[:35 if kind == "bag" else 20]):
                control = next(c for c in d["controls"] if c["name"] == name)
                if snap.control_frame(d, control).contains(self.point):
                    return kind, i, name, d["name"], items
        return None

    def hover(self):
        at = self.cell()
        return at if at and at[1] in at[4] else None

    def snapshot(self):
        self.scene.panels.clear()
        self.scene.dialogs[:] = [d for d in self.scene.dialogs if d["kind"] != "drag"]
        if self.held is not None or self.stuck:  # Hình món đi theo chuột, nằm trên mọi hộp.
            x, y = ((p - o) / 1.5 for p, o in zip(self.point, LOG.origin))
            cell = 6 if self.case == "cầm món khác" else self.held or 0
            self.scene.dialogs.insert(0, {
                "name": "DragDrop", "id": "0x7", "kind": "drag", "layer": True, "hit": True, "image": True, "parent": None,
                "pos": [round(x) - 16, round(y) - 16], "size": [32, 32], "controls": [],
                "held": {"dialog": "Win_Inventory", "control": layout.CELL_NAMES[cell],
                         "slot": cell, "pack": 2}})
        if at := self.hover():
            name, text = at[4][at[1]]
            self.scene.panel(text, (406, 222, 165, 291), at[2], at[3])
            self.scene.panels[-1]["parts"][0][1] = name
        return self.scene.snapshot()

    def screen(self):
        image = Image.new("RGB", LOG.size, (20, 20, 20))
        draw, snap = ImageDraw.Draw(image), self.scene.snapshot()
        for kind, bag, items in (("bag", None, self.bag), ("keep", KEEP, self.vault)):
            for i in items:
                f = snap.frame(layout.bag_cell(i) if kind == "bag" else layout.keep_cell(bag, i))
                x, y = f.center[0] - LOG.origin[0], f.center[1] - LOG.origin[1]
                draw.rectangle((x - 9, y - 9, x + 9, y + 9), fill=(200, 160, 40), outline=(0, 0, 0), width=4)
        if self.hover():  # Bảng của món vẽ sang trái, đè cả lên Túi Đế Vương như trong game.
            x, y = self.point[0] - LOG.origin[0], self.point[1] - LOG.origin[1]
            draw.rectangle((x - 260, y - 10, x - 14, y + 300), fill=(0, 60, 0))
            for row in range(8):
                draw.rectangle((x - 240, y + 10 + row * 25, x - 60, y + 20 + row * 25), fill=(0, 255, 0))
        return image

    def grab(self, bounds, _stop):
        x, y = bounds[0] - LOG.origin[0], bounds[1] - LOG.origin[1]
        state = (tuple(self.bag), tuple(self.vault), self.point)
        if state != self.drawn[0]:
            self.drawn = state, self.screen()
        return self.drawn[1].crop((x, y, x + bounds[2], y + bounds[3]))

    def usage(self):
        return len(self.bag) + (3 if self.case == "đồ ở trang dưới" else 0), 130

    # ---- game nhận gì ----

    def post(self, _hwnd, message, wparam, lparam):
        point = (lparam & 0xFFFF, lparam >> 16 & 0xFFFF)
        if message == bag_cursorless.WM_MOUSEMOVE:
            self.point = point
            if at := self.hover():
                self.records = [{"out": at[4][at[1]][1]}]
        elif message == bag_cursorless.WM_LBUTTONUP:
            self.sent.append("click")
            self.click()
        elif message == bag_cursorless.WM_KEYDOWN:
            self.key(wparam)
        elif message in (bag_cursorless.WM_RBUTTONDOWN, bag_cursorless.WM_MOUSEWHEEL, bag_cursorless.WM_CHAR):
            self.sent.append("cấm")

    def on(self, target):
        try:
            return self.scene.snapshot().frame(target).contains(self.point)
        except Exception:
            return False

    def click(self):
        if self.popup and self.on(layout.CONFIRM):
            return self.buy()
        if self.popup and self.on(layout.QUANTITY):
            return None
        if self.on(layout.shop_buy(2)):
            self.popup = self.scene.add("popup", "Win_QshopCheckSingle", (234, 60), top=True)
            return None
        if self.on(layout.DESTROY) and self.held is not None:
            if self.case != "không hiện hộp hủy":
                self.box = "Game_BindDrop" if self.case == "hộp hủy lạ" else "Game_DropItem"
                self.asked, self.held = self.held, None  # Như game: hộp hỏi mở là món rời chuột.
                self.scene.dialogs[0:0] = [{"name": self.box, "id": "0x9", "kind": None, "layer": True, "hit": False,
                                            "image": False, "pos": [0, 0], "size": [1, 1], "parent": None}]
            return None
        at = self.cell()
        if at and at[0] == "bag" and self.held is None and at[1] in self.bag:
            if self.case != "không nhấc được":
                self.held = at[1]
            if self.case == "phím dừng khi cầm":
                self.guard.stop("phím F12")
        elif at and at[0] == "keep" and self.held is not None and at[1] not in self.vault:
            if self.case == "không thả được":
                return None
            if self.case != "không chuyển được":
                self.vault[at[1]] = self.bag.pop(self.held)
            self.held = None
        return None

    def buy(self):
        self.bought += 1
        self.scene.dialogs.remove(self.popup)
        self.popup = None
        if self.case == "hết tiền":
            self.scene.dialogs[0:0] = [{"name": "Game_NoMoney", "id": "0x8", "kind": None, "layer": True, "hit": False,
                                        "image": False, "pos": [0, 0], "size": [1, 1], "parent": None}]
            return
        count = 4 if self.case == "về thiếu một món" else int(self.qty)
        new = [(f"mới {n}", text) for n, text in enumerate(self.new[:count])]
        if self.case == "món mới chen lên đầu":
            self.bag = dict(enumerate([*new, *(self.bag[i] for i in sorted(self.bag))]))
        else:
            free = [i for i in range(35) if i not in self.bag]
            self.bag.update(zip(free, new))
        if self.case == "đổi nhân vật":
            self.title = OTHER_TITLE
        if self.case == "phím dừng":
            self.guard.stop("phím F12")

    def key(self, vk):
        if vk in (bag_cursorless.VK_BACK, bag_cursorless.VK_DELETE):
            self.qty = ""
        elif vk == bag_cursorless.VK_RETURN:
            self.enters += 1
            if self.box:
                self.scene.dialogs[:] = [d for d in self.scene.dialogs if d["name"] != self.box]
                self.box = None
                self.destroyed.append(self.bag.pop(self.asked)[0])
                if self.case == "món cũ biến mất" and 7 in self.bag:
                    del self.bag[7]
        else:
            self.qty += chr(vk)


class Quantity:
    def __init__(self, game):
        self.game = game

    __enter__ = lambda self: self
    __exit__ = lambda self, *_a: None
    contains = lambda self, _point: True
    locate = lambda self, _wait: (0, 0)

    def expect(self, value, _wait, **_kw):
        got = "50" if self.game.case == "gõ sai số" and value == "5" else self.game.qty
        if value is not None and got != value:
            raise ValueError(f"Ô SL là {got!r}, cần {value!r}")
        return SimpleNamespace(values=[got], seq=1, focus=True)


class Layout(layout.LayoutReader):
    """Bộ tìm khung thật, chỉ thay chỗ hỏi agent."""

    def __init__(self, game):
        super().__init__(None, 777, 1, digest="x", pos=LOG)
        self.game = game

    snapshot = lambda self, _full=False: self.game.snapshot()
    __enter__ = lambda self: self
    close = lambda self: None


class TextHook:
    pid, attached = 777, False

    def __init__(self, game):
        self.game, self.attaches = game, 0

    def attach(self, _hwnd):
        self.attached, self.attaches = True, self.attaches + 1

    def detach(self, _why=""):
        self.attached = False

    def arm(self):
        self.game.records = []

    take = lambda self: {"records": list(self.game.records), "dropped": 0}
    layout_reader = lambda self, _hwnd: Layout(self.game)
    quantity_reader = lambda self, _hwnd, _digest: Quantity(self.game)


def main(case, folder):
    folder.mkdir()
    game = Game(case)
    source = folder / "tool_chinh"
    source.mkdir()
    point = (0.5, 0.5)
    BagFilterConfig(
        coordinate_space="client-v1", auto_arrange_windows=False, bag_grid_region=(0.1, 0.1, 0.1, 0.1),
        keep_grid_region=(0.3, 0.1, 0.1, 0.1), destroy_btn_point=point, sort_btn_point=point, buy_qty_point=point,
        destroy_order="item_then_btn", keep_move_mode="leave" if case == "không chuyển món" else "click",
        frida_layout_mode=True, keep_layout_bag=KEEP, no_mouse_mode=True, action_delay=0.08, current_shop_index=1,
        shop_items=[ShopItemTarget("Áo một", point, 1), ShopItemTarget("Áo hai", point, 2)], buy_qty_value=100,
        sect_filter_enabled=True, selected_sects=["Hoa Sơn"], sect_skills={"Hoa Sơn": "Hữu Phong"}, sect_min_level=3,
        rules=[StatRule(name="Lực Đạo", min_value=400, required=True)], min_matched_rules=1, tooltip_mode="left",
    ).save(source / "bag_config.json")
    original = (source / "bag_config.json").read_bytes()

    app_logger.LOGS_DIR = folder / "logs"
    time.sleep = lambda seconds: REAL_SLEEP(min(seconds, 0.003))
    win32gui.GetWindowText = lambda hwnd, real=win32gui.GetWindowText: game.title if hwnd == 1 else real(hwnd)
    win32gui.IsWindow = lambda hwnd: hwnd == 1
    win32gui.IsIconic = lambda _hwnd: False
    game_target.window_pid = bag_filter_tab.window_pid = lambda _hwnd: 777
    game_target.GameTarget.resolve_hwnd = lambda self: 1 if self.pid == 777 else None
    app_module.is_tngh_game_window = lambda hwnd: hwnd == 1

    class Input(bag_cursorless.CursorlessInput):
        def __init__(self, hook, hwnd, log, **kw):
            super().__init__(hook, hwnd, log, post=game.post, send=Mock(side_effect=AssertionError("SendMessage")),
                             sleep=lambda _s: None, scan_code=lambda _vk: 0, message_point=lambda _h, p: p, **kw)

    bag_cursorless.CursorlessInput = Input
    tab, text = bag_filter_tab.BagFilterTab, TextHook(game)
    hook = Mock(attached=True, point=lambda _h, p: (p, p))
    tab._virtual_hook = lambda self: hook
    tab._text_hook = lambda self: setattr(self, "_text_reader", text) or text
    tab._game_geometry = lambda self: (1, CLIENT)
    tab._dpi_scale = lambda self: 1.0
    tab._read_bag_usage = lambda self, _region: game.usage()
    tab._real_cursor_on_game = lambda self: case == "chuột trên game"
    wgc = SimpleNamespace(grab=game.grab, verify=lambda: None)
    for name, value in {"open_wgc_window": lambda *_a: contextlib.nullcontext(wgc), "frida_problem": lambda: "",
                        "wgc_problem": lambda: "", "supported_build": lambda _pid: "x",
                        "get_monitor_rects": lambda: [(0, 0, 3000, 2000)]}.items():
        assert hasattr(bag_filter_tab, name), name
        setattr(bag_filter_tab, name, value)
    app_module.VietnameseOCREngine = lambda *_a, **_kw: Mock()
    thu_that.PAUSE_S = 0.0
    for name, value in {"BOARD_S": 0.3, "SETTLE_S": 0.0, "CURSOR_S": 0.1, "BUY_S": 1.0, "GONE_S": 0.6, "BOX_S": 0.2}.items():
        assert hasattr(thu_tui_b, name), name
        setattr(thu_tui_b, name, value)
    thu_that.listen_for_stop = lambda guard: setattr(game, "guard", guard) or (lambda: None)

    before = dict(game.bag)
    args = ["--thu", "tui-b", "--pid", "777", "--nhan-vat", "66B", "--cau-hinh", str(source)]
    if case.startswith("tiếp tục"):
        old_run = folder / "luot_truoc"
        old_run.mkdir()
        rows = [{"step": "đọc", "slot": n + 1, "lines": bag_item_lines(text)}
                for n, text in enumerate([item(11), GOOD, item(13), item(14), item(15)])]
        if case == "tiếp tục hai món":
            rows += [{"step": "đã xử lý", "slot": n, "end": "đã hủy"} for n in (1, 2, 3)]
        (old_run / "mon.jsonl").write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows), encoding="utf-8")
        args += ["--tiep-tuc", str(old_run)]
    start = time.perf_counter()
    code = thu_that.run(app_module, thu_that.parse_args(args + ([] if case == "xem trước" else ["--bam-that"])))
    out = next((folder / "logs" / "ThuThat").iterdir())
    names = lambda items: {str(i): v[0] for i, v in sorted(items.items())}
    print("JSON" + json.dumps({
        "case": case, "code": code, "seconds": time.perf_counter() - start, "sent": game.sent, "bought": game.bought,
        "enters": game.enters, "destroyed": game.destroyed, "before": names(before), "after": names(game.bag),
        "vault": names(game.vault), "attaches": text.attaches, "qty": game.qty,
        "result": (out / "ketqua.txt").read_text(encoding="utf-8"), "log": (out / "nhatky.txt").read_text(encoding="utf-8"),
        "files": sorted(p.name for p in out.iterdir()),
        "untouched": (source / "bag_config.json").read_bytes() == original and len(list(source.iterdir())) == 1}))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    real_wait = threading.Event.wait  # Rút ngắn các lần chờ hình đứng yên; hẹn giờ dài giữ nguyên.
    threading.Event.wait = lambda self, timeout=None: real_wait(self, 0.02 if timeout and 0.02 < timeout <= 0.5 else timeout)
    patched = [app_module, app_module.AutoTayLuyenApp, AppConfig, BagFilterConfig, bag_filter_tab, bag_filter_tab.BagFilterTab,
               bag_cursorless, game_target, game_target.GameTarget, thu_that, thu_tui_b, win32gui, app_logger, time]
    clean = [dict(vars(owner)) for owner in patched]
    for number, name in enumerate(sys.argv[2:]):
        main(name, Path(sys.argv[1]) / str(number))
        for owner, before_run in zip(patched, clean):  # restore
            for key in set(vars(owner)) - set(before_run):
                delattr(owner, key)
            for key, value in before_run.items():
                if vars(owner)[key] is not value:
                    setattr(owner, key, value)
