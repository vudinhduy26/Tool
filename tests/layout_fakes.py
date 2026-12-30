"""Game giả cho bộ tìm khung: dựng danh sách hộp thoại đúng như agent trả về. Không gắn vào tiến trình nào."""
import copy
from unittest.mock import Mock

import layout_source as layout
from quantity_source import Geometry

BUILD = next(iter(layout.BUILDS))
# (tên, Geometry, tỷ lệ giao diện, tỷ lệ pixel/tọa độ game)
WINDOWS = {
    "cửa sổ 1581x900": (Geometry((1581, 900), 144, 96, (120, 40), 0), 0.78125),
    "full 1920x1200 150%": (Geometry((1920, 1200), 144, 96, (0, 0), 0), 1.0),
    "full 1920x1080 màn hình phụ": (Geometry((1920, 1080), 96, 96, (-1920, 0), 0), 1.0),
    "full 1920x1080 phóng 1,4": (Geometry((1920, 1080), 96, 96, (-1920, 0), 0), 1.4),
    "màn hình phụ 125%": (Geometry((1500, 850), 120, 96, (-1800, 100), 0), 0.8854),
    "game tự nhận DPI": (Geometry((1581, 900), 144, 96, (0, 0), 2), 900 / 768),
}

# Rộng 240; cao = đáy hàng ô cuối 176 + 40, cộng lề 15. Viết số ở đây để không chép lại mã đang thử.
KEEP_SIZE = (240, (216, 15))


def rescaled(base, scale):
    """Cỡ hộp sau khi cửa sổ đổi tỷ lệ, đúng mã game 0xe8f9d0 (cộng 0,1 rồi bỏ phần lẻ)."""
    return [int(v * scale + 0.1 + 1e-6) for v in base]


def assigned(real, scale):
    """(cỡ hiện, cỡ gốc) sau khi game đặt cỡ, đúng mã game 0xe977a0: bỏ phần lẻ rồi suy ngược cỡ gốc.

    Một chiều có thể là nhiều phần, mỗi phần bỏ phần lẻ riêng (chiều cao Túi Đế Vương, 0xa5d010).
    """
    size = [sum(int(p * scale + 1e-6) for p in (v if isinstance(v, tuple) else (v,))) for v in real]
    return size, [int(v / scale + 0.5) for v in size]


def logical(pos):
    k = 1 if pos.awareness == 2 else pos.monitor_dpi / pos.window_dpi
    return round(pos.size[0] / k), round(pos.size[1] / k)


class Scene:
    """Các hộp từ trên xuống dưới; dialogs[...] sửa được để tạo tình huống sai."""

    def __init__(self, pos=None, scale=None, *, popup=False, keep=True, shop=True):
        default = WINDOWS["cửa sổ 1581x900"]
        self.pos, self.scale = pos or default[0], scale or default[1]
        self.width, self.height = logical(self.pos)
        self.count = 0
        self.panels = []
        self.dialogs = []
        s = self.scale
        # Túi B sát góc dưới phải, hai Túi Đế Vương sát bên trái, Shop J góc trên trái.
        bag_w, bag_h = rescaled((280, 490), s)
        bag_x, bag_y = self.width - bag_w, self.height - bag_h
        if popup:
            self.popup = self.add("popup", "Win_QshopCheckSingle", (round(300 * s), round(200 * s)))
        self.bag = self.add("bag", "Win_Inventory", (bag_x, bag_y))
        if keep:
            # Như log 23/12 14:26: bên trái Túi B, Extra1 sát đáy, Extra2 ngay trên.
            x, y, h = bag_x - round(240 * s), self.height, assigned(KEEP_SIZE, s)[0][1]
            self.keep2 = self.add("keep", "Win_InventoryExtra2", (x, y - 2 * h))
            self.keep1 = self.add("keep", "Win_InventoryExtra1", (x, y - h))
            for d in (self.keep1, self.keep2):  # Chiều cao game đặt theo số hàng ô, chiều rộng lấy từ XML.
                (_w, d["size"][1]), (_b, d["base"][1]) = assigned(KEEP_SIZE, s)
        if shop:
            self.shop_list = self.add("shop_list", "Win_QshopSubItem", (round(333 * s), round(34 * s)))
            self.shop = self.add("shop", "Win_QShop", (0, 0))
            host = self.control(self.shop, 0, *layout.SHOP_HOST)
            self.shop["controls"].append(host)
            size = host["rect"][2:]
            self.shop_list.update(parent=self.shop["id"], host=host["rect"][:2], pos=host["rect"][:2], size=size,
                                  base=[int(v / s + 0.5) for v in size])
        self.hud = self.add(None, "Win_Hud", (0, 0), size=(self.width, self.height), image=False)

    def add(self, kind, name, at, size=None, image=True, top=False):
        self.count += 1
        s = self.scale
        base = list(layout.LAYOUT[kind][1]) if kind else list(size)
        specs = layout.LAYOUT[kind][2] if kind else {}
        dialog = {
            "id": hex(0x5000000 + self.count * 0x10000), "kind": kind, "name": name, "hit": True, "layer": True,
            "image": image, "owner": True, "parent": None, "host": None, "scale": s, "pos": list(at),
            "size": rescaled(base, s) if kind else list(size), "base": base,
        }
        dialog["controls"] = [self.control(dialog, i, n, spec.rect) for i, (n, spec) in enumerate(specs.items())]
        if any(spec.offset is not None for spec in specs.values()):
            dialog["members"] = {n: dialog["controls"][i]["id"] for i, (n, spec) in enumerate(specs.items())
                                 if spec.offset is not None}
        elif kind:
            dialog["members"] = {}
        if kind in ("artifact", "legend"):
            self.material(dialog, 229173, 10)
        for control in dialog["controls"] if kind == "forge" else ():
            control["label"] = ""
        self.dialogs.insert(0, dialog) if top else self.dialogs.append(dialog)
        return dialog

    def control(self, dialog, index, name, rect):
        return {"id": hex(int(dialog["id"], 16) + 0x1000 + index * 0x100), "name": name, "mine": True, "shown": True,
                "through": False, "rect": [int(v * self.scale) for v in rect], "base": list(rect)}

    @staticmethod
    def material(dialog, have, need):
        """Chữ 'đang có/cần' game ghi vào control nguyên liệu của bảng Đúc lại."""
        item = next(c for c in dialog["controls"] if c["name"] == "Img_Item")
        item["material"] = {"text": f"{have}/{need}", "item": 41234, "need": need}
        return item

    def move(self, dialog, dx, dy):
        dialog["pos"] = [dialog["pos"][0] + dx, dialog["pos"][1] + dy]

    def panel(self, text, rect, control="Img_Equip", dialog="Win_EquipServ_LegendRebuild", compare=False):
        """Bảng thuộc tính game vừa vẽ, khung theo tọa độ trong game."""
        self.panels.append({"board": layout.COMPARE_BOARD if compare else layout.HINT_BOARD, "rect": list(rect),
                            "parts": [[0, "Tên món"], [11, text]], "body": [4, 134, rect[2] - 5, 60],
                            "control": control, "dialog": dialog})

    def data(self):
        return copy.deepcopy({"viewport": [0, 0, self.width, self.height], "dialogs": self.dialogs, "calls": 1,
                              "panels": self.panels, "panel_error": None})

    def snapshot(self):
        return layout.Snapshot(self.data(), self.pos)

    def center(self, dialog, name):
        """Tâm px màn hình tính độc lập với mã đang thử."""
        k = 1 if self.pos.awareness == 2 else self.pos.monitor_dpi / self.pos.window_dpi
        x, y, w, h = next(c["rect"] for c in dialog["controls"] if c["name"] == name)
        return (round((dialog["pos"][0] + x + w / 2) * k + self.pos.origin[0]),
                round((dialog["pos"][1] + y + h / 2) * k + self.pos.origin[1]))


class FakeLayoutGame:
    """Phiên Frida và agent giả. steps: {số thứ tự lần chụp: hàm(scene) hoặc ngoại lệ hoặc dict trả thẳng}."""

    def __init__(self, scene, pid, path):
        self.scene, self.pid, self.path = scene, pid, path
        self.steps, self.shots, self.live, self.stopped, self.scripts = {}, 0, set(), 0, 0
        self.start, self.sent = Mock(), 0

    def create_script(self, _source):
        self.scripts += 1
        name = self.scripts
        return Mock(exports_sync=self, load=lambda: self.live.add(name), unload=lambda: self.live.discard(name))

    def info(self):
        return {"pid": self.pid, "path": str(self.path)}

    def stop(self):
        self.stopped += 1

    def rolls(self):
        return [1, self.sent]

    def snapshot(self, _timeout, _full=False):
        self.shots += 1
        step = self.steps.get(self.shots)
        if isinstance(step, BaseException):
            raise step
        if isinstance(step, dict):
            return step
        if step:
            step(self.scene)
        return self.scene.data()
