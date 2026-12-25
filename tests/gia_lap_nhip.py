"""Game giả chạy theo đồng hồ ảo, đủ độ trễ, để chạy NGUYÊN vòng F7 (_auto_loop) và đo nhịp. Không đụng cửa sổ nào.

    python tests/gia_lap_nhip.py          so tốc độ cũ, nhanh và lọc loạt với 100 món

Mọi số thời gian là ƯỚC TÍNH theo mô hình: 22 khung hình/giây, 0,5 s mới hiện bảng món, mỗi lần hỏi khung thêm 20 ms,
mỗi ảnh WGC thêm 90 ms (chỉnh cho tốc độ cũ khớp log chủ 25/12: 273 s cho 100 món), món hủy mất sau 5 s, hộp hỏi hiện và
đóng sau một khung hình. Độ trễ khác thì đặt lại trong `delays`.
"""
import contextlib
import sys
import threading
import time as real_time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

import bag_counter
import bag_cursorless
import bag_filter_tab as bft
import layout_source as layout
import quantity_source
from bag_config import BagFilterConfig
from bag_memory import Cell, Item, Unreadable
from config import StatRule
from layout_fakes import Scene
from quantity_source import QuantityReader, WindowHidden
from wgc_capture import WgcCaptureError
from test_o_tam import TEMP_ICON, TEMP_LINES
from test_bag_frida_filter import desc
from test_owner_log_2312 import LOG, SCALE
from tooltip_text import bag_item_lines

CLIENT = (*LOG.origin, *LOG.size)
KEEP = "Win_InventoryExtra1"
FRAME = 1 / 22
CELL_IMAGE = 20
PACK = 2  # Số túi của Túi B theo dữ liệu game.
NAME = "^a335eePhạn Thiên Chi Thúc-Ngoại"  # Mặc định cả túi cùng một tên: tên không đủ để phân biệt món.


def item(n, *, good=False):
    return desc([f"Lực Đạo + {500 + n if good else 100 + n}", "Sinh Lực + 8495", "Kháng Thổ+ 20%", f"Nội Lực + {4000 + n}"],
                "[Hoa Sơn]Hữu Phong+3")


class Clock:
    """Thay cho module time trong các file đang thử."""

    def __init__(self, frame=FRAME):
        self.now, self.on_frame, self.step = 1000.0, lambda: None, frame

    def perf_counter(self):
        return self.now

    monotonic = perf_counter

    def sleep(self, seconds):
        """Game vẫn chạy trong lúc tool ngủ: qua mỗi khung hình là game xử lý thông điệp và vẽ."""
        end = self.now + max(0.0, seconds)
        while (frame := (int(self.now / self.step + 1e-6) + 1) * self.step) <= end:
            self.now = frame
            self.on_frame()
        self.now = max(self.now, end)


class Stop:
    """threading.Event trên đồng hồ ảo."""

    def __init__(self, clock):
        self.clock, self.flag, self.at = clock, False, None

    def is_set(self):
        if self.at is not None and self.clock.now >= self.at:
            self.flag = True
        return self.flag

    def set(self):
        self.flag = True

    def wait(self, seconds=0):
        if not self.is_set():
            self.clock.sleep(max(seconds or 0, 0.0005))
        return self.is_set()


class Game:
    """Túi B 130 ô, chỉ thấy 35. Mỗi ô: (loại, số món, chữ, lúc mất)."""

    DELAYS = {"hint": 0.5, "held": 0.0, "box": 0.0, "close": 0.0, "life": 5.0, "sort": 0.12, "store": 0.1, "ask": 0.02, "grab": 0.09,
              "popup": 0.05}

    def __init__(self, items, delays=None, faults=(), keep_held=False, shop=False, fps=22):
        self.keep_held = keep_held  # Game thật: món rời chuột ngay lúc hộp hỏi mở. True: kiểu cũ, còn cầm tới khi hộp đóng.
        self.asked, self.asked_as, self.asked_name = None, None, None  # Ô hộp đang hỏi; hai cái sau để giả hộp sai.
        self.names = {}  # {số món: (tên trên bảng thuộc tính, tên trong hộp hỏi)}; thiếu thì là NAME.
        self.numbers = {text: n for n, text in enumerate(items)}
        self.clock, self.d = Clock(1 / fps), {**self.DELAYS, **(delays or {})}
        self.scene = Scene(LOG, SCALE, shop=shop)
        self.shop = Shop(self) if shop else None
        self.modifier = False    # Người dùng đang giữ Shift hoặc Ctrl ở game khác và hook KHÔNG chặn được.
        self.shown = True        # Cửa sổ game đang hiện.
        self.stalled = False     # Game khựng: không lấy thông điệp, không vẽ, cửa sổ vẫn hiện. Đặt bằng stall().
        self.drawn_at = 0.0
        self.frames, self.ghosts, self.moved_away = 0, set(), False
        self.skills = []
        self.memory = BagInMemory(self)
        self.bag = [("món", n, text, None) for n, text in enumerate(items)] + [None] * (130 - len(items))
        self.vault = [None] * 20
        self.faults = dict(faults)  # {(việc, lần thứ mấy): True}; việc: nhấc, hộp, enter, hủy.
        self.count = {}
        self.queue, self.events, self.dispatched = [], [], {}
        self.point, self.cell_at, self.since, self.hinted = (0, 0), None, 0.0, None
        self.box_name = "Game_DropItem"
        self.bell_clicks = 0
        self.enters, self.closing = 0, False
        self.held, self.box, self.records = None, None, []
        self.destroyed, self.restored, self.log = [], [], []
        self.used_changed, self.used = 0.0, len(items)
        self.stale = 0.0  # Bảng của món trước còn nằm lại chừng này giây sau khi chuột sang ô khác.
        self.panel_now = None
        self.clock.on_frame = self.pump
        self.on_event = lambda name: None
        frames = self.scene.snapshot()
        self.cells = {("bag", i): frames.frame(layout.bag_cell(i)) for i in range(35)}
        self.cells.update({("keep", i): frames.frame(layout.keep_cell(KEEP, i)) for i in range(20)})
        self.buttons = {n: frames.frame(t) for n, t in (("hủy", layout.DESTROY), ("xếp", layout.SORT))}

    # ---- thời gian ----

    def later(self, delay, action):
        self.events.append((self.clock.now + delay, len(self.events), action))

    def frame(self):
        """Tới khung hình kế tiếp: game lấy hết thông điệp rồi vẽ."""
        step = self.clock.step
        self.clock.sleep((int(self.clock.now / step + 1e-6) + 1) * step - self.clock.now + 1e-9)

    def stall(self, seconds):
        """Khựng từ lúc này; thông điệp gửi tới nằm chờ rồi được xử lý hết ở khung hình đầu tiên sau khi khựng."""
        self.stalled = self.clock.now + seconds

    def pump(self):
        if self.stalled and self.clock.now < self.stalled:
            return
        self.stalled = False
        self.drawn_at = self.clock.now
        self.frames += self.shown
        queue, self.queue = self.queue, []
        for message, wparam, point in queue:
            self.dispatched[f"dispatch:{message}"] = self.dispatched.get(f"dispatch:{message}", 0) + 1
            self.handle(message, wparam, point)
        for due in sorted(e for e in self.events if e[0] <= self.clock.now):
            self.events.remove(due)
            due[2]()
        for i, cell in enumerate(self.bag):
            if cell and cell[3] is not None and cell[3] <= self.clock.now:
                self.bag[i] = None
        used = sum(c is not None and c[0] != "mờ" for c in self.bag)
        if used != self.used:
            self.used, self.used_changed = used, self.clock.now
        at = None if self.box else next((k for k, f in self.cells.items() if f.contains(self.point)), None)
        if at != self.cell_at:
            old, self.cell_at, self.since, self.hinted = self.panel_now, at, self.clock.now, None
            self.panel_now = None
            if self.stale and old:  # Bảng cũ chưa tắt.
                self.panel_now = old
                self.later(self.stale, lambda o=old: setattr(self, "panel_now", None) if self.panel_now is o else None)
        content = self.content(at)
        if content and self.hinted is None and self.clock.now - self.since >= self.d["hint"]:
            self.hinted = at
            text = TEMP_LINES if content[0] == "tạm" else content[2]
            self.records.append({"out": text})
            self.panel_now = at, text
        if self.hinted is not None and not content:
            self.hinted = self.panel_now = None

    def named(self, number):
        return self.names.get(number, (NAME, NAME))

    def content(self, at):
        return None if at is None else self.bag[at[1]] if at[0] == "bag" else self.vault[at[1]]

    # ---- game nhận ----

    def post(self, _hwnd, message, wparam, lparam):
        point = (lparam & 0xFFFF, lparam >> 16 & 0xFFFF)
        self.queue.append((message, wparam, point))

    def fault(self, name):
        self.count[name] = self.count.get(name, 0) + 1
        return self.faults.get((name, self.count[name]))

    def handle(self, message, wparam, point):
        if message == bag_cursorless.WM_MOUSEMOVE:
            self.point = point
        elif message == bag_cursorless.WM_LBUTTONUP:
            self.click()
        elif message == bag_cursorless.WM_KEYDOWN and wparam == bag_cursorless.VK_RETURN:
            self.enter()
        elif self.shop and message in (bag_cursorless.WM_KEYDOWN, bag_cursorless.WM_CHAR):
            self.shop.key(message, wparam)

    def click(self):
        if self.shop and self.shop.click():
            return
        if self.box or any(self.over(d, self.point) for d in self.scene.dialogs if d["name"] == "Win_Chuong"):
            self.bell_clicks += bool(not self.box)
            return
        if self.buttons["xếp"].contains(self.point):
            self.later(self.d["sort"], self.sort)
            return
        if self.buttons["hủy"].contains(self.point):
            if self.held is not None and not self.fault("hộp"):
                self.later(self.d["box"], self.ask)
            return
        at = next((k for k, f in self.cells.items() if f.contains(self.point)), None)
        if at is None:
            return
        if self.held is None:
            cell = self.content(at)
            if at[0] == "bag" and cell and cell[0] == "tạm":
                self.restored.append(cell[1])  # Bấm vào ô tạm là khôi phục món.
                self.bag[at[1]] = ("món", cell[1], cell[2], None)
            elif at[0] == "bag" and cell and cell[0] == "món" and not self.modifier and not self.fault("nhấc"):
                self.later(self.d["held"], lambda: setattr(self, "held", at[1]))
        elif at == ("bag", self.held):
            self.held = None
        elif at[0] == "keep" and self.vault[at[1]] is None:
            source, self.held = self.held, None
            self.later(self.d["store"], lambda: self.move(source, at[1]))

    def over(self, d, point):
        """Điểm px màn hình có nằm trong hộp `d` không."""
        x, y = ((p - o) / 1.5 for p, o in zip(point, LOG.origin))
        return d["pos"][0] <= x < d["pos"][0] + d["size"][0] and d["pos"][1] <= y < d["pos"][1] + d["size"][1]

    def bell(self, first, last, part=1.0):
        """Biểu tượng của game đè lên các ô từ `first` tới `last`; part: phần chiều ngang bị che."""
        a, b = (next(c["rect"] for c in self.scene.bag["controls"] if c["name"] == layout.CELL_NAMES[i]) for i in (first, last))
        x, y = self.scene.bag["pos"]
        return self.scene.add(None, "Win_Chuong", (x + a[0], y + a[1]),
                              size=(round((b[0] + b[2] - a[0]) * part), b[1] + b[3] - a[1]), top=True)

    def move(self, source, target):
        """Máy chủ trả lời: món sang ô mới."""
        if self.bag[source] and self.bag[source][0] == "món" and self.vault[target] is None and not self.fault("cất"):
            self.vault[target], self.bag[source] = self.bag[source], None

    def ask(self):
        """Như game (0x9a7c7b tới 0x9ac5bc): hộp hỏi nhớ số ô, và cùng lúc đó món rời chuột."""
        if self.held is not None:
            self.box, self.asked = self.box_name, self.held
            if not self.keep_held:
                self.held = None

    def enter(self):
        self.enters += 1
        if not self.box or self.closing or self.fault("enter"):
            return
        self.closing = True
        slot = self.asked

        def close():
            self.closing = False
            self.box = self.held = None
            kind, n, text, _t = self.bag[slot]
            if self.fault("hủy"):
                return  # Máy chủ bỏ qua lệnh: món vẫn nằm nguyên.
            self.destroyed.append((n, text))
            gone = self.clock.now + self.d["life"]
            self.bag[slot] = ("mờ", n, text, self.clock.now + 1.0)
            free = next((i for i, c in enumerate(self.bag) if c is None), None)
            if free is not None:
                self.bag[free] = ("tạm", n, text, gone)
        self.later(self.d["close"], close)

    def sort(self):
        left = [c for c in self.bag if c is not None]
        self.bag = left + [None] * (130 - len(left))

    # ---- tool hỏi ----

    def snapshot(self, _full=False):
        self.on_event("chụp")
        if not self.shown:
            raise WindowHidden("Mất cửa sổ game đã chọn: cửa sổ HWND=1 đang thu nhỏ.")
        end = self.clock.now + layout.LayoutReader.TIMEOUT_MS / 1000
        self.frame()
        while self.stalled:
            if self.clock.now >= end:
                raise layout.GameStalled(layout.ERRORS["idle"] + ". Đã dừng.")
            self.frame()
        self.clock.sleep(self.d["ask"])
        scene = self.scene
        scene.panels.clear()
        scene.dialogs[:] = [d for d in scene.dialogs if d["kind"] != "drag" and not d["name"].startswith("Game_")]
        plain = {"layer": True, "parent": None, "controls": [], "image": True}
        if self.held is not None:
            x, y = ((p - o) / 1.5 for p, o in zip(self.point, LOG.origin))
            scene.dialogs.insert(0, {**plain, "name": "DragDrop", "id": "0x7", "kind": "drag", "hit": True,
                                     "pos": [round(x) - 16, round(y) - 16], "size": [32, 32],
                                     "held": {"dialog": "Win_Inventory", "control": layout.CELL_NAMES[self.held],
                                              "slot": self.held, "pack": PACK}})
        if self.box:
            scene.dialogs.insert(0, {**plain, "name": self.box, "id": "0x9", "kind": None, "hit": False,
                                     "pos": [0, 0], "size": [1, 1],
                                     "ask": self.asked_as or {
                                         "slot": self.asked, "pack": PACK,
                                         "text": "" if self.asked is None else f"Xác nhận tiêu hủy {self.asked_name or self.named(self.bag[self.asked][1])[1]}^ffffff "
                                                 "không?\nXác nhận\nHủy"}})
        if self.panel_now:
            (kind, i), text = self.panel_now
            scene.panel(text, (406, 222, 165, 291), layout.CELL_NAMES[i], "Win_Inventory" if kind == "bag" else KEEP)
            scene.panels[-1]["parts"][0][1] = self.named(self.numbers.get(text))[0]
        snap = scene.snapshot()
        snap.frames = self.frames
        return snap

    def screen(self):
        image = Image.new("RGB", LOG.size, (20, 20, 20))
        draw = ImageDraw.Draw(image)
        for (kind, i), f in self.cells.items():
            cell = self.content((kind, i))
            if not cell:
                continue
            x, y = f.center[0] - LOG.origin[0], f.center[1] - LOG.origin[1]
            draw.rectangle((x - 9, y - 9, x + 9, y + 9), fill=(60, 10, 10) if cell[0] == "mờ" else (200, 160, 40),
                           outline=(0, 0, 0), width=4)
            if cell[0] == "tạm":
                image.paste(TEMP_ICON, (x - CELL_IMAGE, y - CELL_IMAGE))
        for i in self.ghosts:
            x, y = self.cells["bag", i].center[0] - LOG.origin[0], self.cells["bag", i].center[1] - LOG.origin[1]
            draw.rectangle((x - 9, y - 9, x + 9, y + 9), fill=(250, 220, 90), outline=(0, 0, 0), width=3)
        if self.panel_now:
            x, y = self.point[0] - LOG.origin[0], self.point[1] - LOG.origin[1]
            draw.rectangle((x - 260, y - 10, x - 14, y + 300), fill=(0, 60, 0))
            for row in range(8):
                draw.rectangle((x - 240, y + 10 + row * 25, x - 60, y + 20 + row * 25), fill=(0, 255, 0))
        return image

    def grab(self, bounds, _stop):
        end = self.clock.now + 2.5
        self.frame()
        while self.stalled:
            if self.clock.now >= end:
                raise WgcCaptureError("WGC: hết thời gian chờ frame mới; game có thể đã ngừng cập nhật ảnh.")
            self.frame()
        self.clock.sleep(self.d["grab"])
        x, y = bounds[0] - LOG.origin[0], bounds[1] - LOG.origin[1]
        return self.screen().crop((x, y, x + bounds[2], y + bounds[3]))


class Shop:
    """Shop J và hộp Mua. Chỉ nhận thông điệp như game: ô SL chỉ nhận chữ số, cần tiêu điểm, tối đa 4 chữ."""

    def __init__(self, game):
        self.game, self.popup, self.row = game, None, None
        self.text, self.caret, self.focus = "1", 1, False
        self.orders = []          # Số lượng của từng lần game nhận bấm Mua.
        self.arrive, self.lost = 0.3, 0
        self.money, self.wrong_name, self.takes = True, False, 0
        self.shift = False        # Shift thật đang giữ: phím số ra ký tự khác nên ô bỏ qua.
        self.on = lambda what: False  # on(việc) -> True: game bỏ qua việc đó.
        self.seq = 0
        self.new = lambda n: desc([f"Lực Đạo + {100 + n % 100}", "Sinh Lực + 8495", "Kháng Thổ+ 20%", f"Nội Lực + {20000 + n}"],
                                  "[Hoa Sơn]Hữu Phong+3")
        self.label(game.scene.shop_list, [(f"Txt_Name{n}", f"^ff00ffMón {n}") for n in range(1, 11)])

    def label(self, dialog, names):
        for name, text in names:
            found = next((c for c in dialog["controls"] if c["name"] == name), None)
            if found is None:
                dialog["controls"].append(self.game.scene.control(dialog, 500 + len(dialog["controls"]), name, (1, 1, 1, 1)))
                found = dialog["controls"][-1]
            found["label"] = text

    def at(self, target):
        try:
            return self.game.scene.snapshot().frame(target).contains(self.game.point)
        except layout.StopProbe:
            return False

    def close(self):
        if self.popup:
            self.game.scene.dialogs.remove(self.popup)
        self.popup, self.focus = None, False

    def open(self, row):
        self.close()
        self.popup = self.game.scene.add("popup", "Win_QshopCheckSingle", (234, 60), top=True)
        self.label(self.popup, [("Txt_Name", f"Món {row + 1 if self.wrong_name else row}")])
        self.row, self.text, self.caret, self.focus = row, "1", 1, False

    def click(self):
        if self.popup:
            if self.at(layout.CLOSE):
                if not self.on("đóng"):
                    self.close()
            elif self.at(layout.QUANTITY):
                self.focus, self.caret = not self.on("tiêu điểm"), len(self.text)
            elif self.at(layout.CONFIRM):
                if not self.on("mua"):
                    self.buy()
            else:
                return False
            return True
        if not self.game.scene.shop["layer"]:
            return False
        for row in range(1, 11):
            if self.at(layout.shop_buy(row)):
                if not self.on("mở"):
                    self.game.later(self.game.d["popup"], lambda: self.open(row))
                return True
        return False

    def buy(self):
        self.orders.append(self.text)
        self.close()
        if not self.money:
            self.game.box = "Game_NoMoney"
            return
        count = int(self.text or 0) - self.lost
        start = sum(map(int, self.orders[:-1]))

        def come():
            free = [i for i, c in enumerate(self.game.bag) if c is None]
            for n, i in zip(range(count), free):
                self.game.numbers[self.new(start + n)] = 1000 + start + n
                self.game.bag[i] = ("món", 1000 + start + n, self.new(start + n), None)
        self.game.later(self.arrive, come)

    def key(self, message, code):
        if message == bag_cursorless.WM_KEYDOWN:
            if code == ord("J"):
                self.game.scene.shop["layer"] = self.game.scene.shop_list["layer"] = not self.game.scene.shop["layer"]
                return
            if self.popup and not self.on("phím"):
                if code == bag_cursorless.VK_DELETE and self.focus:
                    self.text = self.text[:self.caret] + self.text[self.caret + 1:]
                elif code == bag_cursorless.VK_BACK:
                    self.char("\b")
                elif 48 <= code <= 57:
                    self.char("!" if self.shift else chr(code))
        elif self.popup and not self.on("ký tự"):
            self.char(chr(code))

    def char(self, ch):
        if not self.focus:
            return
        if ch == "\b":
            self.text, self.caret = self.text[:max(0, self.caret - 1)] + self.text[self.caret:], max(0, self.caret - 1)
        elif ch.isdigit() and len(self.text) < 4:
            self.text, self.caret = self.text[:self.caret] + ch + self.text[self.caret:], self.caret + 1


class Quantity(QuantityReader):
    """Bộ đọc ô SL thật, chỉ thay agent."""

    def __init__(self, game, **options):
        super().__init__(None, 777, 1, digest="x", pos=LOG, **options)
        self.game, self.armed, self.drawn = game, None, 0

    def _open(self):
        self._api = SimpleNamespace(take=self.take_now, reset=lambda: self.armed is None, stop=lambda: None,
                                    arm=lambda spot: (setattr(self, "armed", spot), True)[1])
        self.drawn = self.game.frames

    def take_now(self):
        game, shop = self.game, self.game.shop
        if not game.shown:
            raise AssertionError("đọc khi cửa sổ ẩn")
        game.clock.sleep(0.003)
        spot = None
        if shop.popup:
            c = next(c for c in shop.popup["controls"] if c["name"] == "Edt_InputNum")
            spot = {"id": shop.popup["id"], "scale": SCALE,
                    "rect": [shop.popup["pos"][0] + c["rect"][0], shop.popup["pos"][1] + c["rect"][1], *c["rect"][2:]]}
        fresh, self.drawn = game.frames - self.drawn if spot else 0, game.frames
        blocked = "Nhiều ô hoặc ô SL thay đổi" if self.armed and spot and spot["id"] != self.armed else None
        rows = []
        if self.armed and fresh and not blocked:
            shop.seq += 1
            rows = [dict(id=self.armed, seq=shop.seq, text=shop.text, focus=shop.focus)]
        return dict(calls=9, editHits=9, popupHits=9, spotHits=9, fresh=fresh, errors=0, blocked=blocked, mismatch=None,
                    spot=spot, armed=bool(self.armed), samples=rows, active=True)


class BagInMemory:
    """Thay cho bag_memory.BagMemory: cùng cells/skill/learn, lấy thẳng từ túi của game giả."""

    def __init__(self, game):
        self.game, self.learned = game, {}
        self.reads = 0
        self.kinds, self.wrong, self.odd = {}, {}, {}  # {số món: mẫu}; {số món: chữ sai trong bộ nhớ}; {số món: đổi Item}.
        self.nameless = set()                          # Tên kỹ năng mà dữ liệu game không cho biết.
        self.on_read = lambda indexes: None

    def skill(self, number):
        name = self.game.skills[number]
        return self.learned.get(number, "" if name in self.nameless else name)

    def learn(self, number, name):
        self.learned[number] = name

    def cells(self, _dialog, indexes):
        return [self.cell(i) for i in self.begin(list(indexes))]

    def keep_cells(self, _dialog, indexes):
        return [self.cell(i, self.game.vault, 11) for i in self.begin(list(indexes))]

    def begin(self, indexes):
        self.reads += 1
        self.on_read(indexes)
        self.game.clock.sleep(0.002 + 0.0023 * len(indexes))  # Game thật 25/12: 35 ô hết 82 ms.
        return indexes

    def cell(self, i, bag=None, pack=PACK):
        found = (self.game.bag if bag is None else bag)[i]
        if found is None:
            return Cell(i, pack, 0, None, "")
        state, n, text, _gone = found
        if state == "tạm":
            return Cell(i, pack, 0x9000 + n, Item(i, 5, False), "")
        *opts, skill = bag_item_lines(self.wrong.get(n, text))
        title, _plus, level = skill.rpartition("+")
        skills = self.game.skills
        if title not in skills:
            skills.append(title)
        number = skills.index(title)
        raw = {"addons": [{"type": 1}] * 6, "skills": [[number, int(level)]], "group": 1, "flags": 7, "parts": 10,
               "part": self.wrong.get(n, text)}
        made = Item(i, self.kinds.get(n, 90271), True, tuple(reversed(opts)), (f"{self.skill(number) or '?'}+{level}",),
                    ("Sinh Lực + 7876", "Nội Lực + 3873"), layout_name(self.game.named(n)[0]), raw)
        if n in self.odd:
            made = self.odd[n](made)
        return Cell(i, pack, 0x1000 + n * 16, made, "") if made else Cell(i, pack, 0x1000 + n * 16, None, "bộ OPT sai dạng")


def layout_name(title):
    return title[7:] if title.startswith("^") else title


class TextHook:
    """Phiên Frida đọc chữ và bộ đếm 'Dùng'."""

    def __init__(self, game):
        self.game, self.attached, self.pid = game, False, 777

    def attach(self, _hwnd):
        self.attached = True

    def detach(self, _why=""):
        self.attached = False

    def arm(self, _clear=True):
        self.game.clock.sleep(0.003)
        self.game.records = []

    def take(self):
        self.game.clock.sleep(0.003)
        return {"records": list(self.game.records), "dropped": 0}

    def quantity_reader(self, _hwnd, _digest, **options):
        return Quantity(self.game, **options)

    def layout_reader(self, _hwnd):
        return Layout(self.game)

    def counter_call(self, name, *_args):
        game = self.game
        game.clock.sleep(0.003)
        if name == "counter_problem":
            return ""
        if name != "counter_read":
            return True
        now, last, out = round(game.clock.now * 1000), round(game.drawn_at * 1000), f"{game.used}/130"
        return {"now": now, "armedAt": 0, "sources": [{
            "addr": "1", "ra": "xajh.exe+0x98c55", "out": out, "n": 22, "values": {out: 22}, "last": last,
            "changed": round(game.used_changed * 1000), "recent": {out: last}}]}


class Layout(layout.LayoutReader):
    def __init__(self, game):
        super().__init__(None, 777, 1, digest="x", pos=LOG)
        self.game = game

    def _snapshot(self, _full=False):
        return self.game.snapshot()

    __enter__ = lambda self: self
    close = lambda self: None


def play(items, *, fast=True, delays=None, faults=(), stale=0.0, keep="click", setup=lambda game, tab: None, limit=1500.0,
         keep_held=False, batch=False, shop=False, fps=22, body=None):
    """Chạy một lần F7 (hoặc body(game, tab) thay cho vòng F7) tới khi tự dừng. Trả game (kết quả, log, thời gian ảo)."""
    game = Game(items, delays, {f: True for f in faults}, keep_held, shop, fps)
    game.stale = stale
    clock = game.clock
    tab = bft.BagFilterTab.__new__(bft.BagFilterTab)
    tab.config = BagFilterConfig(
        coordinate_space="client-v1", auto_arrange_windows=False, bag_grid_region=(0.1, 0.1, 0.1, 0.1),
        keep_grid_region=(0.3, 0.1, 0.1, 0.1), destroy_btn_point=(0.5, 0.5), sort_btn_point=(0.5, 0.5),
        destroy_order="item_then_btn", keep_move_mode=keep, page_mode="sort", auto_buy_enabled=False,
        frida_layout_mode=True, keep_layout_bag=KEEP, no_mouse_mode=True, action_delay=0.2, fast_destroy=fast, batch_filter=batch,
        sect_filter_enabled=True, selected_sects=["Hoa Sơn"], sect_skills={"Hoa Sơn": "Hữu Phong"}, sect_min_level=3,
        rules=[StatRule(name="Lực Đạo", min_value=400, required=True)], min_matched_rules=1, tooltip_mode="left",
        beep_on_match=False, save_match_screenshot=False)
    tab.config.save = lambda *_a: None
    tab.root = Mock()
    tab.root.after.side_effect = lambda _ms, call, *args: call(*args)
    tab.ocr, tab.game_target = Mock(), None
    for name in ("lbl_stats", "lbl_status", "lbl_preview", "txt_ocr", "var_keep_idx"):
        setattr(tab, name, Mock())
    tab._running, tab._stop_event, tab._destroy_mode_active = True, Stop(clock), False
    tab._batch_count = tab._scanned_count = tab._kept_count = tab._destroyed_count = tab._empty_count = 0
    tab._last_hover_pt, tab._expected_mouse_pos, tab._run_geometry = (0, 0), None, None
    tab._pending_by_pid, tab._pending_destroys, tab._left_by_pid = {}, None, {}
    tab._dpi_note = tab._tooltip_note = None
    tab._session_lock = threading.Lock()
    game.reason = None

    def stop_auto(reason="", deiconify=True):
        tab._stop_event.set()
        game.reason = game.reason or reason
    tab.stop_auto = stop_auto
    start = clock.now

    def log(text):
        game.log.append(f"{clock.now - start:7.2f} {text}")
        if clock.now - start > limit:
            tab._stop_event.set()
    tab._log = tab._log_from_thread = log
    hook = SimpleNamespace(attached=True, pid=777, attach=lambda _h: None, detach=lambda *_a: None,
                           point=lambda _h, p: (clock.sleep(0.002), (p, p))[1], set_key=lambda *_a: None,
                           stats=lambda: (clock.sleep(0.002), {"msgs": dict(game.dispatched)})[1])
    tab._virtual_hook = lambda: hook
    tab._text_reader = text = TextHook(game)
    tab._text_hook = lambda: text
    tab._game_geometry = lambda: (1, CLIENT)
    tab._dpi_scale = lambda: 1.0
    tab._refresh_shop_items_list = lambda: None
    tab._read_bag_usage = lambda _region: (clock.sleep(0.15), (game.used, 130))[1]
    tab._real_cursor_on_game = lambda: False
    tab._ensure_bag_and_shop_positioned = lambda **_kw: None
    game.images = []
    tab._save_grid_image = lambda _reg, why: game.images.append(why)
    tab._input_diagnosis = lambda _before=None: "Chẩn đoán: (giả)."
    tab._save_move_fail_snapshot = tab._update_preview = tab._update_stats_lbl = lambda *_a: None

    class Input(bag_cursorless.CursorlessInput):
        def __init__(self, hook_, hwnd, log_, **kw):
            super().__init__(hook_, hwnd, log_, post=game.post, sleep=clock.sleep, clock=clock.monotonic,
                             scan_code=lambda _vk: 0, message_point=lambda _h, p: p, **kw)

    wgc = SimpleNamespace(grab=game.grab, verify=lambda: None)
    def open_batch(pid, _digest):
        if pid != 777:
            raise Unreadable("sai PID")
        return bft.Batch(game.memory, lambda: setattr(game, "memory_closed", True))
    if shop:
        tab.config.shop_items = [bft.ShopItemTarget("món", (0.5, 0.5), 2)]
        tab.config.auto_buy_enabled, tab.config.buy_qty_value = True, 100
    pinned = (1, CLIENT)
    tab._run_geometry = pinned
    tab._game_geometry = lambda: (tab._wait_game_back("cửa sổ thu nhỏ") if tab._wait_hidden and not game.shown else 0, pinned)[1]
    setup(game, tab)
    with contextlib.ExitStack() as stack:
        for module, names in ((bag_cursorless, {"CursorlessInput": Input}),
                              (bag_counter, {"time": clock}),
                              (bft, {"time": clock, "open_wgc_window": lambda *_a: contextlib.nullcontext(wgc),
                                     "frida_problem": lambda: "", "wgc_problem": lambda: "", "window_pid": lambda _h: 777,
                                     "supported_build": lambda _pid: "x", "get_physical_client_rect": lambda _h: CLIENT,
                                     "hidden_reason": lambda _h: "" if game.shown else "cửa sổ HWND=1 đang thu nhỏ",
                                     "enable_thread_dpi_awareness": lambda: None,
                                     "get_monitor_rects": lambda: [(0, 0, 3000, 2000)]})):
            for name, value in names.items():
                stack.enter_context(patch.object(module, name, value))
        stack.enter_context(patch.object(bft.Batch, "open", staticmethod(open_batch)))
        def verify(*_a):
            if not game.shown:
                raise WindowHidden("Mất cửa sổ game đã chọn: cửa sổ HWND=1 đang thu nhỏ.")
        stack.enter_context(patch.object(quantity_source, "verify", verify))
        stack.enter_context(patch.object(bft.win32gui, "IsWindow", lambda _h: True))
        stack.enter_context(patch.object(bft.win32gui, "IsIconic", lambda _h: False))
        if body is None:
            tab._auto_loop()
        else:
            with tab._cursorless_session("[Thử]"), tab._frida_text_session("[Thử]"):
                tab._wait_hidden, tab._layout.on_hidden, tab._layout.on_stalled = True, tab._on_hidden, tab._on_stalled
                body(game, tab)
    game.seconds, game.tab = clock.now - start, tab
    return game


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    for speed, batch in ((False, False), (True, False), (True, True)):
        began = real_time.perf_counter()
        run = play([item(n) for n in range(100)], fast=speed, batch=batch)
        lines = [line for line in run.log if "Hủy (" in line]
        print(f"== {'lọc loạt' if batch else 'nhanh' if speed else 'cũ'}: {run.seconds:.1f} s ảo, hủy {len(run.destroyed)}, dừng: {run.reason}"
              f"  (chạy thật {real_time.perf_counter() - began:.1f} s)")
        print("\n".join([*lines[1:3], *(line for line in run.log if "Thời gian" in line or "⚠" in line)][:16]))
