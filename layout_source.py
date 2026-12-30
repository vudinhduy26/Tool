"""Khung nút Mua, lưới Túi B, nút Hủy, Sắp xếp... lấy thẳng từ giao diện game qua Frida, chỉ đọc.

Không click, không gõ phím, không ghi bộ nhớ game. Chữ được đọc: bảng thuộc tính món game đang vẽ, và số
nguyên liệu trên bảng Đúc lại Thần Khí.
Bản dò, Túi B, Vũ Khí và Tứ Linh dùng chung.
Mỗi LayoutReader thuộc một PID và một cửa sổ; module không giữ trạng thái nào.
Không xác minh được thì ném StopProbe; không bao giờ trả vị trí đoán hay vị trí đã lưu.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import re
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple

import tai_may
from quantity_source import StopProbe, WindowHidden, geometry, identify, verify

BAG_ROWS, BAG_COLS = 7, 5
KEEP_ROWS, KEEP_COLS = 4, 5
KEEP_BAGS = ("Win_InventoryExtra1", "Win_InventoryExtra2")

# Địa chỉ tra bằng RTTI trong đúng tệp exe. Bản khác chưa được đối chiếu nên dừng trước khi gắn Frida.
BUILDS = {
    "c6d8bec44f69ba75c29b8a53a48724395227b19e7f6e907759c2f4d74cff43c7": {
        "label": "TNGH_FREE",
        "render": 0xaa1cc0,  # AUIManager::Render, ô 0x24 của vtable AUIManager
        "bytes": "515355568bf18b4e0c57e8d1e40a008ad884db74",
        # Hàm vẽ bảng thuộc tính món (ecx = hộp Win_HintBoard hoặc Win_HintCompare). CECGameUIMan chỉ gọi hàm này
        # (0x482893, 0x4828a7) trong khung hình có bảng: cờ +0x3d8 do ô đang được rê bật lên mỗi khung hình.
        # Hộp này luôn có trong danh sách hộp với cờ hiện = 1 và Render rỗng, nên có tên trong danh sách KHÔNG có
        # nghĩa là đang hiện. Gợi ý chữ ngắn đi đường khác (AUIManager::RenderHint) và không bao giờ tới đây.
        "panel": 0x5b1170,
        "panel_bytes": "80b9da03000000c681d8030000007405e9bbc9530032c0c3",
        # Hàm gửi yêu cầu của các bảng nâng cấp Thần Khí lên máy chủ (gói 0xce). Nút Đúc lại (0x69eed0) chỉ tới đây sau khi
        # game đã nhận cú bấm và thấy đủ nguyên liệu, tiền. Tool chỉ đếm số lần game tự gọi, không gọi hàm này.
        "roll": 0x8c92d0,
        "roll_bytes": "51807c24080b538a5c2410558b6c24187408",
        "classes": {
            "game": [0xe69b9c, ".?AVCECGameUIMan@@"],    # chứa Túi B, Shop J, hộp Mua
            "top": [0xe739cc, ".?AVCECUIManager@@"],     # vẽ sau cùng nên nằm trên
            "base": [0xed97cc, ".?AVAUIManager@@"],
            "bag": [0xe9a774, ".?AVCDlgInventory@@"],
            "keep": [0xe9a9ac, ".?AVCDlgInventoryExtra@@"],
            "popup": [0xe8752c, ".?AVCDlgQshopCheckSingle@@"],
            "shop": [0xe86fac, ".?AVCDlgQShop@@"],
            "shop_list": [0xe86c7c, ".?AVCDlgQshopSubItem@@"],
            "hint": [0xe6a51c, ".?AVCDlgCursorHint@@"],  # Bảng thuộc tính món và bảng so sánh.
            # Hộp 'DragDrop': hình món dính trên chuột. +0x28c là ô vừa nhấc (hàm xử lý bấm 0x9a46d0 của game so ô thả
            # với nó: trùng thì đặt món về chỗ cũ), thả xong thì xóa về 0 và ẩn hộp (0x9a3ed0).
            "drag": [0xe8b51c, ".?AVCDlgDragDrop@@"],
        },
    },
}


# Hộp chưa tra được lớp RTTI nên nhận bằng tên, rồi vẫn phải đúng kích thước, đúng hộp chứa và đúng chỗ control.
NAMED = {"Win_EquipServ_Main": "forge", "Win_EquipServ_ArtifactRebuild": "artifact",
         "Win_EquipServ_LegendRebuild": "legend"}


class Spec(NamedTuple):
    offset: int | None                       # Chỗ lớp hộp thoại lưu con trỏ control; None: chỉ tìm theo tên.
    rect: tuple[float, float, float, float]  # x, y, w, h trong XML của interfaces.pck


def _cells(offset, xs, top, rows):
    return {f"Item_{i:02d}": Spec(offset + 4 * i, (xs[i % 5], top + 40 * (i // 5), 40, 40)) for i in range(rows * 5)}


# Chiều cao Túi Đế Vương do CDlgInventoryExtra tính (RVA 0x65d010): đáy hàng ô cuối (56 + 4 x 40) cộng lề 15, mỗi phần
# nhân tỷ lệ rồi bỏ phần lẻ riêng. Khớp ba số đo thật: 179 ở 0,78125, 211 ở 0,918 (máy 1366x768) và 231 ở 1.
KEEP_PARTS = (56 + 40 * KEEP_ROWS, 15)

# loại hộp -> (tên hộp được nhận, kích thước gốc, control cần tìm)
LAYOUT = {
    "bag": (("Win_Inventory",), (280, 490), {
        **_cells(0x2d0, (57, 97, 137, 177, 216), 93, BAG_ROWS),
        "Btn_Arrange": Spec(0x370, (234, 379, 20, 20)),
        "Btn_Destroy": Spec(None, (234, 402, 20, 20)),
        # Nút 'Cấp T.Bị'. Game (0xa588d0) BẬT/TẮT bảng Nâng cấp trang bị: bấm lúc bảng đang mở là đóng nó.
        "Btn_EquipCompose": Spec(0x37c, (54, 379, 40, 40)),
    }),
    # XML ghi cao 225, nhưng game đặt lại chiều cao theo số hàng ô (KEEP_PARTS).
    "keep": (KEEP_BAGS, (240, sum(KEEP_PARTS)), _cells(0x290, (13, 53, 93, 133, 173), 56, KEEP_ROWS)),
    "popup": (("Win_QshopCheckSingle",), (350, 200), {"Btn_Buy": Spec(0x2a4, (130, 155, 100, 30)),
                                                          "Edt_InputNum": Spec(0x294, (95, 97, 56, 24)),
                                                          "Btn_Close": Spec(0x2a8, (318, 8, 20, 20))}),
    "shop": (("Win_QShop",), (836, 576), {}),
    "shop_list": (("Win_QshopSubItem",), (500, 354), {
        f"Btn_Buy{i + 1}": Spec(None, ((215, 465)[i % 2], 45 + 71 * (i // 2), 28, 18)) for i in range(10)}),
    # Khớp log dò của chủ 23/12 21:59 (1600x900, tỷ lệ 0,78125).
    # Thẻ lớn 'Truyền Kỳ' và thẻ con thứ hai dưới nó. Game xếp lại chiều dọc các thẻ (0xa8bf50), xem MOVING.
    "forge": (("Win_EquipServ_Main",), (490, 500), {
        "Btn_Sort3": Spec(0x2f0, (12, 207, 106, 34)), "Btn_SubSort2": Spec(0x304, (12, 371, 106, 30))}),
    "artifact": (("Win_EquipServ_ArtifactRebuild",), (364, 352), {
        "Btn_Confirm": Spec(None, (187, 203, 97, 32)), "Img_Equip": Spec(None, (204, 116, 64, 64)),
        "Img_Item": Spec(None, (218, 40, 36, 36))}),
    # Chỗ lớp CDlgEquipServLegend lưu control: 0xa9ca00.
    "legend": (("Win_EquipServ_LegendRebuild",), (364, 352), {
        "Btn_Confirm": Spec(0x294, (187, 203, 97, 32)), "Img_Equip": Spec(0x290, (204, 116, 64, 64)),
        "Img_Item": Spec(0x2a0, (218, 40, 36, 36))}),
}
MOVING = {"forge": (139, 500)}  # Loại hộp có control bị game dời theo chiều dọc -> khoảng y (đơn vị gốc) được phép nằm.
TITLES = {"bag": "Túi B", "keep": "Túi Đế Vương", "popup": "hộp Mua", "shop": "Shop J", "shop_list": "danh sách món Shop J",
          "forge": "Nâng cấp trang bị", "artifact": "bảng Đúc lại Thần Khí",
          "legend": "bảng Đúc lại Truyền Kỳ"}
CELL_NAMES = [f"Item_{i:02d}" for i in range(BAG_ROWS * BAG_COLS)]
# Hộp con của Shop J lấy cỡ từ control chứa nó, không lấy cỡ trong XML riêng (500x354).
SHOP_HOST = ("Sub_Item", (333, 34, 501, 354))
# Hộp con -> (hộp chứa, control chứa nó, khung gốc của control đó).
HOSTS = {"shop_list": ("shop", *SHOP_HOST), "artifact": ("forge", "Sub_Content", (118, 139, 364, 352)),
         "legend": ("forge", "Sub_Content", (118, 139, 364, 352))}
# Game bỏ phần lẻ khi nhân tỷ lệ nên số nguyên lệch dưới 1 đơn vị; 0.01 là sai số float.
ROUNDING = 1.01
# Tỷ lệ nhỏ nhất tính tới khi suy ngược cỡ gốc: 0,5 là vùng vẽ 512x384.
MIN_SCALE = 0.5
# Bản sao ẩn của ô đang kéo, nằm trên lưới nhưng không phải vật cản.
DRAG_COPY = "Item_X"

SOURCE = r"""
'use strict';
const main = Process.enumerateModules()[0];
const builds = __BUILDS__, members = __MEMBERS__, named = __NAMED__;
let profile = null, listener = null, idle = null, pending = null, lower = null;
let panelProbe = null, panels = [], panelError = null;
let calls = 0, frames = 0, drawnAt = 0;
let rollProbe = null, rollId = 0, rolls = 0;
const kinds = new Map();
function detach() {
  if (idle) clearTimeout(idle);
  idle = null;
  if (listener) listener.detach();
  listener = null;
  if (panelProbe) panelProbe.detach();
  panelProbe = null;
}
function finish(value) {
  const p = pending;
  pending = null;
  lower = null;
  panels = [];
  if (p) { clearTimeout(p.timer); p.resolve(value); }
}
const ints = (p, offs) => offs.map(o => p.add(o).readS32());
const kindOf = p => kinds.get(p.readPointer().sub(main.base).toString()) || null;
function text(p) {
  try { return p.isNull() ? '' : p.readUtf8String(); } catch (_) { return '?'; }  // Tên không phải UTF-8.
}
// Danh sách nối: nút cách `next` tới nút sau, `value` tới đối tượng.
function walk(head, next, value, limit) {
  const out = [];
  for (let n = head; !n.isNull(); n = n.add(next).readPointer()) {
    if (out.length >= limit) throw Error('Danh sách giao diện quá dài');
    const v = n.add(value).readPointer();
    if (!v.isNull()) out.push(v);
  }
  return out;
}
function describe(dlg, manager) {
  if (dlg.add(0x94).readU8() !== 1) return null;
  const host = dlg.add(0x38).readPointer();
  const parent = host.isNull() ? null : host.add(0x10).readPointer();
  const layers = (parent || dlg).add(0x80).readU32() & manager.add(0x1c).readU32();
  const name = text(dlg.add(0x4c).readPointer()), kind = kindOf(dlg) || named[name] || null;
  return {
    // Cờ của hộp bảng thuộc tính, để bản dò đối chiếu lúc không rê, đang rê và sau khi thả.
    ...(kind === 'hint' ? {hint: [...[0x94, 0x3b6, 0x3d8, 0x3d9, 0x3da].map(o => dlg.add(o).readU8()),
                                  dlg.add(0x39c).readS32()]} : {}),
    ...(kind === 'drag' ? {held: source(dlg)} : {}),
    ...(name === 'Game_DropItem' ? {ask: question(dlg)} : {}),
    id: dlg.toString(), ptr: dlg, kind, name,
    hit: dlg.add(0x10).readU8() !== 0, layer: layers !== 0, image: !dlg.add(0x1c4).readPointer().isNull(),
    owner: dlg.add(0x34).readPointer().equals(manager),
    parent: parent && parent.toString(), host: host.isNull() ? null : ints(host, [0x84, 0x88]),
    scale: manager.add(0x2fc).readFloat() * dlg.add(0x98).readFloat(),
    pos: ints(dlg, [0x9c, 0xa0]), size: ints(dlg, [0xa4, 0xa8]), base: ints(dlg, [0xac, 0xb0])
  };
}
// Ô mà món đang dính trên chuột được nhấc lên; null: game chưa ghi ô nào.
function source(dlg) {
  try {
    const c = dlg.add(0x28c).readPointer();
    return c.isNull() ? null : {dialog: text(c.add(0x10).readPointer().add(0x4c).readPointer()),
                                control: text(c.add(0x18).readPointer()),
                                slot: c.add(0x12c).readS32(), pack: dlg.add(0x288).readS32()};
  } catch (e) { return {error: e.message}; }
}
// Hộp hỏi hủy nhớ sẵn món nó hỏi: lúc thả món lên nút Hủy (0x9a7c7b) game ghi số ô vào +0x168, số túi vào +0x16c, rồi
// cũng trong lời gọi đó (0x9ac5bc) xóa món khỏi chuột. Nút Xác nhận (0x879f39) hủy đúng hai số này.
function question(dlg) {
  try {
    const texts = walk(dlg.add(0x24c).readPointer(), 8, 4, 50).map(c => {
      try { return wide(c.add(0xb8).readPointer()); } catch (_) { return ''; }
    });
    return {slot: dlg.add(0x168).readS32(), pack: dlg.add(0x16c).readS32(), text: texts.filter(t => t).join('\n')};
  } catch (e) { return {error: e.message}; }
}
// Số nguyên liệu 'đang có/cần' của bảng Đúc lại Thần Khí. Game (0xa9bda0) đếm túi rồi ghi '%d/%d' vào chữ của chính
// control hình nguyên liệu (AUIObject::SetText, +0xb8); số cần còn nằm riêng ở +0x138 nên dùng để đối chiếu.
// Txt_Item2 KHÔNG phải số này: đó là Hồi Tố Lệnh của dòng 'Yêu cầu Quay lại'.
function material(c) {
  try { return {text: wide(c.add(0xb8).readPointer()), item: c.add(0x12c).readS32(), need: c.add(0x138).readS32()}; }
  catch (e) { return {error: e.message}; }
}
// Tên món trong hộp Mua và trong danh sách Shop J, để biết hộp đang mở là của đúng món vừa bấm.
const LABELS = {popup: /^Txt_Name$/, shop_list: /^Txt_Name\d+$/};
function label(d, c) {
  if (!LABELS[d.kind] || !LABELS[d.kind].test(text(c.add(0x18).readPointer()))) return {};
  try { return {label: wide(c.add(0xb8).readPointer())}; } catch (_) { return {label: ''}; }
}
LABELS.forge = /^Btn_(Sub)?Sort\d$/;  // Chữ trên các thẻ: cùng một nút mang tên khác nhau theo thẻ lớn đang mở.
// Từ trên xuống dưới, đúng thứ tự game thử chuột: đuôi danh sách control nằm trên.
function controls(d) {
  const counted = c => (d.kind === 'artifact' || d.kind === 'legend') && text(c.add(0x18).readPointer()) === 'Img_Item';
  const out = walk(d.ptr.add(0x24c).readPointer(), 8, 4, 2000).map(c => ({
    ...label(d, c),
    ...(counted(c) ? {material: material(c)} : {}),
    id: c.toString(), name: text(c.add(0x18).readPointer()), mine: c.add(0x10).readPointer().equals(d.ptr),
    shown: c.add(0x78).readU8() !== 0, through: c.add(0x7b).readU8() !== 0,
    rect: ints(c, [0x84, 0x88, 0x8c, 0x90]), base: [0x94, 0x98, 0x9c, 0xa0].map(o => c.add(o).readFloat())
  }));
  return out.reverse();
}
// Chuỗi của game: UTF-16, số ký tự nằm ngay trước con trỏ 8 byte.
function wide(p) {
  if (p.isNull()) return '';
  const n = p.sub(8).readS32();
  if (n < 0 || n > 16000) throw Error('Độ dài chữ bảng thuộc tính lạ: ' + n);
  return n ? p.readUtf16String(n) : '';
}
// Đầu hàm vẽ bảng thuộc tính. Chữ của món nằm ở mảng 30 chuỗi +0x390 (số phần tử +0x39c) mà game vừa đổ ra các control:
// 0 tên, 3-5 thông tin cạnh hình, 11 Txt_EquipStrengthen, 13 mô tả, 14 ghi chú...
function onPanel(dlg) {
  if (!pending || !lower || kindOf(dlg) !== 'hint') return;
  if (dlg.add(0x3da).readU8() === 0 || dlg.add(0x94).readU8() !== 1) return;  // Chưa dựng được chữ: game không vẽ.
  const manager = dlg.add(0x34).readPointer(), count = dlg.add(0x39c).readS32();
  if (kindOf(manager) !== 'game') throw Error('Bảng thuộc tính thuộc giao diện lạ');
  if (count !== 30) throw Error('Số phần của bảng thuộc tính lạ: ' + count);
  const list = dlg.add(0x390).readPointer(), parts = [];
  for (let i = 0; i < count; i++) {
    const part = wide(list.add(4 * i).readPointer());
    if (part) parts.push([i, part]);
  }
  const control = manager.add(0x2c4).readPointer();
  const owner = control.isNull() ? null : control.add(0x10).readPointer();
  const body = dlg.add(0x2d8).readPointer();
  panels.push({
    board: text(dlg.add(0x4c).readPointer()), rect: [...ints(dlg, [0x9c, 0xa0]), ...ints(dlg, [0xa4, 0xa8])], parts,
    body: body.isNull() || body.add(0x78).readU8() === 0 ? null : ints(body, [0x84, 0x88, 0x8c, 0x90]),
    control: owner && text(control.add(0x18).readPointer()), dialog: owner && text(owner.add(0x4c).readPointer())
  });
}
const hits = (a, b) => a.pos[0] < b.pos[0] + b.size[0] && b.pos[0] < a.pos[0] + a.size[0] &&
                       a.pos[1] < b.pos[1] + b.size[1] && b.pos[1] < a.pos[1] + a.size[1];
function gather(manager) {
  const list = [0x90, 0xb0].flatMap(o => walk(manager.add(o).readPointer(), 0, 8, 1000));
  return {
    viewport: ints(manager, [0x304, 0x308, 0x30c, 0x310]),
    dialogs: list.map(d => describe(d, manager)).filter(d => d !== null)
  };
}
function onRender(manager) {
  calls++;
  drawnAt = Date.now();
  const kind = kindOf(manager);
  if (kind === 'game') frames++;
  if (!pending) return;
  if (kind === 'game') { lower = gather(manager); panels = []; panelError = null; return; }
  if (kind !== 'top' || !lower) return;
  const upper = gather(manager);
  const dialogs = [...upper.dialogs, ...lower.dialogs];
  const targets = dialogs.filter(d => d.kind && members[d.kind]);
  for (const d of dialogs) {
    const target = targets.includes(d);
    if (target || pending.full || targets.some(t => hits(t, d))) d.controls = controls(d);
    if (target) d.members = Object.fromEntries(Object.entries(members[d.kind]).map(
      ([name, off]) => [name, d.ptr.add(off).readPointer().toString()]));
  }
  for (const d of dialogs) delete d.ptr;
  finish({viewport: lower.viewport, dialogs, calls, frames, panels, panel_error: panelError});
}
rpc.exports = {
  info() { return {pid: Process.id, path: main.path}; },
  start(digest) {
    const p = builds[digest];
    if (!p) throw Error('Unknown build');
    const render = main.base.add(p.render);
    const bytes = p.bytes.match(/../g).map(h => parseInt(h, 16));
    if (Process.arch !== 'ia32' || !bytes.every((b, i) => render.add(i).readU8() === b)
        || !main.base.add(p.classes.base[0] + 0x24).readPointer().equals(render)
        || !p.panel_bytes.match(/../g).every((h, i) => main.base.add(p.panel + i).readU8() === parseInt(h, 16)))
      throw Error('Sai bản Render');
    for (const [kind, [rva, rtti]] of Object.entries(p.classes)) {
      // vtable[-1] -> Complete Object Locator -> TypeDescriptor -> tên lớp.
      const type = main.base.add(rva - 4).readPointer().add(12).readPointer();
      if (type.add(8).readUtf8String(rtti.length) !== rtti) throw Error('Sai lớp ' + kind);
      kinds.set('0x' + rva.toString(16), kind);
    }
    profile = p;
  },
  // Chụp trong lúc game vẽ một khung hình: mọi hộp cùng thời điểm, không đọc giữa lúc game đang sửa danh sách.
  // full (chỉ bản dò dùng): kèm tên và khung control của mọi hộp đang hiện, không kèm chữ.
  snapshot(timeout, full) {
    if (!profile || pending) throw Error('Bản chụp trước chưa xong');
    if (idle) clearTimeout(idle);
    idle = setTimeout(detach, 5000);  // Không ai hỏi nữa thì tự gỡ hook.
    return new Promise(resolve => {
      const before = calls;
      // Game vẽ được vài lần rồi mới khựng cũng là 'idle': 'nogame' chỉ khi lúc hết giờ game vẫn đang vẽ.
      const quiet = () => calls === before || Date.now() - drawnAt >= timeout / 2;
      pending = {resolve, full: !!full, timer: setTimeout(() => finish({error: quiet() ? 'idle' : 'nogame'}), timeout)};
      // Truyền hàm thay cho {onEnter}: Frida chỉ dò tại điểm này, không đụng địa chỉ trả về trên ngăn xếp.
      if (!panelProbe) panelProbe = Interceptor.attach(main.base.add(profile.panel), function () {
        try { onPanel(this.context.ecx); } catch (e) { panelError = e.message; }  // Không làm hỏng việc tìm nút.
      });
      if (!listener) listener = Interceptor.attach(main.base.add(profile.render), { onEnter() {
        try { onRender(this.context.ecx); } catch (e) { finish({error: 'read', detail: e.message}); }
      }});
    });
  },
  // [số thứ tự lần gắn, số yêu cầu tẩy game đã gửi từ lần gắn đó]. Chỉ so được hai lần hỏi cùng lần gắn.
  rolls() {
    if (!profile) throw Error('Chưa đối chiếu bản game');
    if (!rollProbe) {
      const at = main.base.add(profile.roll);
      if (!profile.roll_bytes.match(/../g).every((h, i) => at.add(i).readU8() === parseInt(h, 16)))
        throw Error('Sai hàm gửi yêu cầu tẩy');
      rolls = 0;
      rollProbe = Interceptor.attach(at, function () { rolls++; });
      rollId++;
    }
    return [rollId, rolls];
  },
  hooked() { return listener !== null || rollProbe !== null; },
  stop() {
    finish({error: 'stopped'});
    detach();
    if (rollProbe) rollProbe.detach();
    rollProbe = null;
  }
};
""".replace("__BUILDS__", json.dumps(BUILDS, ensure_ascii=False)).replace("__NAMED__", json.dumps(NAMED)).replace("__MEMBERS__", json.dumps(
    {kind: {name: spec.offset for name, spec in controls.items() if spec.offset is not None}
     for kind, (_names, _size, controls) in LAYOUT.items()}))

ERRORS = {
    "idle": "Game không vẽ khung hình nào (thu nhỏ, treo hoặc đang tải)",
    "nogame": "Game đang vẽ nhưng chưa thấy giao diện trong màn chơi",
    "read": "Không đọc được danh sách hộp thoại",
    "stopped": "Bộ dò khung đã bị gỡ",
}


class GameStalled(StopProbe):
    """Game không vẽ khung hình nào trong TIMEOUT_MS dù cửa sổ vẫn hiện: thường chỉ khựng rồi chạy tiếp."""


CONTROL_NAMES = {
    "artifact": {"Btn_Confirm": "nút Đúc lại", "Img_Equip": "ô vũ khí", "Img_Item": "ô nguyên liệu"},
    "legend": {"Btn_Confirm": "nút Rèn lại", "Img_Equip": "ô đặt món", "Img_Item": "ô nguyên liệu"},
    "forge": {"Btn_Sort3": "thẻ Truyền Kỳ", "Btn_SubSort2": "thẻ Đúc lại Truyền Kỳ"},
    "bag": {"Btn_EquipCompose": "nút Cấp T.Bị"},
}


class Target(NamedTuple):
    """Một nút hoặc ô cần bấm. name rỗng: cả hộp."""
    kind: str
    control: str
    bag: str | None = None  # Tên đúng của Túi Đế Vương đã chọn; bắt buộc khi kind == "keep".

    def __str__(self):
        title = TITLES[self.kind] + (f" {self.bag}" if self.bag else "")
        if self.control.startswith("Item_"):
            return f"ô #{int(self.control[5:]) + 1} {title}"
        if name := CONTROL_NAMES.get(self.kind, {}).get(self.control):
            return f"{name} của {title}"
        return f"{'ô SL' if self.control == 'Edt_InputNum' else 'nút'} {self.control} của {title}"


# Hộp mà điểm bấm được phép dời khỏi tâm khi tâm bị một thứ khác che (VD biểu tượng quả chuông của game).
FREE_KINDS = ("bag", "keep", "popup", "shop_list")


def bag_cell(index):
    return Target("bag", CELL_NAMES[index])


def keep_cell(bag, index):
    if bag not in KEEP_BAGS or not 0 <= index < KEEP_ROWS * KEEP_COLS:
        raise StopProbe("Chưa chọn đúng Túi Đế Vương.")
    return Target("keep", CELL_NAMES[index], bag)


def cell_key(target):
    """Ô túi theo cách Snapshot.held() gọi tên."""
    return target.bag or LAYOUT[target.kind][0][0], target.control


def held_title(held):
    dialog, control = held
    kind = "Túi B" if dialog in LAYOUT["bag"][0] else f"Túi Đế Vương {dialog}" if dialog in KEEP_BAGS else dialog
    return f"ô #{CELL_NAMES.index(control) + 1} {kind}" if control in CELL_NAMES else f"{control or 'ô không rõ'} {kind}".strip()


def shop_buy(slot):
    if not 1 <= slot <= 10:
        raise StopProbe("Món Shop J chưa được gán nút Mua 1..10.")
    return Target("shop_list", f"Btn_Buy{slot}")


SORT = Target("bag", "Btn_Arrange")
DESTROY = Target("bag", "Btn_Destroy")
CONFIRM = Target("popup", "Btn_Buy")
QUANTITY = Target("popup", "Edt_InputNum")
CLOSE = Target("popup", "Btn_Close")
ARTIFACT_CONFIRM = Target("artifact", "Btn_Confirm")
ARTIFACT_ITEM = Target("artifact", "Img_Equip")
ARTIFACT_MATERIAL = Target("artifact", "Img_Item")
LEGEND_CONFIRM = Target("legend", "Btn_Confirm")
LEGEND_ITEM = Target("legend", "Img_Equip")
LEGEND_MATERIAL = Target("legend", "Img_Item")
FORGE_LEGEND = Target("forge", "Btn_Sort3")
FORGE_LEGEND_REBUILD = Target("forge", "Btn_SubSort2")
BAG_FORGE = Target("bag", "Btn_EquipCompose")


class Frame(NamedTuple):
    """Khung theo pixel màn hình thật."""
    left: float
    top: float
    width: float
    height: float

    @property
    def center(self):
        return round(self.left + self.width / 2), round(self.top + self.height / 2)

    def contains(self, point):
        return self.left <= point[0] < self.left + self.width and self.top <= point[1] < self.top + self.height


HINT_BOARD, COMPARE_BOARD = "Win_HintBoard", "Win_HintCompare"


class Panel(NamedTuple):
    """Một bảng thuộc tính game vẽ trong khung hình vừa rồi."""
    frame: Frame
    parts: tuple         # ((số thứ tự, chữ còn mã màu), ...) đúng thứ tự trong hộp của game, bỏ phần rỗng.
    control: str | None  # Control đang được rê và hộp chứa nó, theo chính game.
    dialog: str | None
    compare: bool = False      # Bảng của món đang MẶC, game vẽ cạnh bảng món đang rê để so sánh.
    body: Frame | None = None  # Phần chữ thuộc tính (Txt_EquipStrengthen) trong bảng.

    def crop(self, origin, size):
        """Khung nguyên pixel trong client (x, y, w, h), đã cắt phần nằm ngoài cửa sổ."""
        left, top = max(0, round(self.frame.left - origin[0])), max(0, round(self.frame.top - origin[1]))
        right = min(size[0], round(self.frame.left - origin[0] + self.frame.width))
        bottom = min(size[1], round(self.frame.top - origin[1] + self.frame.height))
        return left, top, right - left, bottom - top


DROP_BOX = "Game_DropItem"  # Hộp hỏi 'Xác nhận tiêu hủy <tên món> không?'.


def _item(data):
    slot, pack = (data or {}).get("slot"), (data or {}).get("pack")
    return (slot, pack) if isinstance(slot, int) and isinstance(pack, int) and slot >= 0 and pack >= 0 else None


def _near(values, expected, tolerance):
    return all(abs(a - b) <= tolerance for a, b in zip(values, expected, strict=True))


def _floors(size, value):
    """size có phải phần nguyên của value không; 0.01 là sai số float32 của tỷ lệ."""
    return value - 1 - 0.01 < size <= value + 0.01


def _box_size(size, base, parts, scale):
    """Một chiều của hộp có đúng là tổng `parts` (cỡ thật ở tỷ lệ 1) sau phép làm tròn của game không.

    Game có đúng hai phép tính (đọc trong xajh.exe):
      đổi tỷ lệ (0xe8f9d0): hiện = int(gốc x tỷ lệ + 0,1), gốc giữ nguyên;
      đặt cỡ (0xe977a0):    hiện = tổng int(phần x tỷ lệ), gốc = int(hiện / tỷ lệ + 0,5).
    Phép sau làm gốc hụt dưới 1 / tỷ lệ đơn vị cho mỗi phần, rồi số hụt đó được giữ khi cửa sổ đổi cỡ: Túi Đế Vương cao
    231 thành 229 ở 0,78125 và 230 ở 0,918. Hụt tính theo tỷ lệ lúc đặt, không biết được nên lấy MIN_SCALE.
    """
    if _floors(size, base * scale + 0.1):
        return 0 <= sum(parts) - base < len(parts) / MIN_SCALE + 0.5
    low, high = (sum(int(p * scale + error) for p in parts) for error in (-0.001, 0.001))
    return low <= size <= high and base == int(size / scale + 0.5)


def _inside(rect, x, y):
    return rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]


def _control_base(c, known, scale):
    """Cỡ gốc của ô con: đúng XML, hoặc game vừa đặt cỡ rồi suy ngược bằng khung / tỷ lệ (0xebe25d, không làm tròn)."""
    return _near(c["base"], known, 0.6) or scale > 0 and all(
        abs(b - k) <= 0.6 or abs(b - v / scale) <= 0.01 and abs(v - k * scale) <= ROUNDING
        for b, k, v in zip(c["base"], known, c["rect"], strict=True))


def _in_place(c, spec, scale):
    """Control nằm đúng chỗ và đúng cỡ đã đối chiếu, tính từ góc hộp."""
    return _control_base(c, spec.rect, scale) and _near(c["rect"], [v * scale for v in spec.rect], ROUNDING)


def _in_column(c, spec, scale, span):
    """Như _in_place cho control bị game dời theo chiều dọc: chiều ngang và cỡ phải đúng, chiều dọc nằm trong `span`."""
    x, _y, w, h = spec.rect
    left, top, width, height = c["rect"]
    return (scale > 0 and _near((left, width, height), [v * scale for v in (x, w, h)], ROUNDING)
            and span[0] * scale - ROUNDING <= top and top + height <= span[1] * scale + ROUNDING)


SPOT_EDGE = 0.08  # Phần của cạnh nút hoặc ô.
FREE_SPOTS = sorted(((x / 20, y / 20) for x in range(4, 17, 2) for y in range(4, 17, 2) if (x, y) != (10, 10)),
                    key=lambda p: ((p[0] - .5) ** 2 + (p[1] - .5) ** 2, p))


class Snapshot:
    """Các hộp đang hiện trong một khung hình, thứ tự từ trên xuống dưới."""

    def __init__(self, data, pos):
        self.dialogs, self.pos = data["dialogs"], pos
        self.frames = data.get("frames")  # Số khung hình game đã vẽ từ lúc gắn, để đo nhịp vẽ.
        self._panels, self._panel_error = data.get("panels") or [], data.get("panel_error")
        self.viewport = left, top, right, bottom = data["viewport"]
        # Game không khai báo DPI: tọa độ trong game x DPI màn hình / DPI cửa sổ = pixel thật.
        self.factor = 1 if pos.awareness == 2 else pos.monitor_dpi / pos.window_dpi
        size = [(right - left) * self.factor, (bottom - top) * self.factor]
        if min(size) <= 0 or min(left, top) < 0 or not _near(size, pos.size, 2 * self.factor + 1):
            raise StopProbe(f"Vùng vẽ của game {size[0]:.0f}x{size[1]:.0f} khác vùng cửa sổ {pos.size[0]}x{pos.size[1]}. "
                            "Không quy đổi được tọa độ (thường gặp khi full màn hình đổi độ phân giải).")

    def shown(self, kind, bag=None):
        return [d for d in self.dialogs if d["kind"] == kind and d["layer"] and bag in (None, d["name"])]

    def dialog(self, kind, bag=None):
        """Đúng một hộp loại này đang hiện, đúng tên và đúng bố cục đã đối chiếu."""
        title = TITLES[kind] + (f" {bag}" if bag else "")
        found = self.shown(kind, bag)
        if not found:
            raise StopProbe(f"{title} không mở hoặc không hiện.")
        if len(found) > 1:
            raise StopProbe(f"Thấy {len(found)} hộp {title}, không biết hộp nào đúng.")
        d, (names, base, controls) = found[0], LAYOUT[kind]
        if d["name"] not in names or not d["owner"]:
            raise StopProbe(f"{title} có tên lạ {d['name']!r}.")
        if kind in HOSTS:
            sized = self._fills_host(kind, d)
        else:
            parts = [(base[0],), KEEP_PARTS if kind == "keep" else (base[1],)]
            sized = d["scale"] > 0 and all(map(_box_size, d["size"], d["base"], parts, [d["scale"]] * 2))
        if not sized or not 0.25 <= d["scale"] <= 4:
            raise StopProbe(f"{title} không đúng kích thước đã biết: gốc {d['base']}, đang hiện {d['size']}, "
                            f"tỷ lệ {d['scale']:.4f}.")
        if kind == "keep":  # Chiều cao đổi theo lúc game đặt cỡ, nên cả 20 ô phải đúng chỗ mới nhận là đúng túi.
            for name, spec in controls.items():
                found = [c for c in d["controls"] if c["name"] == name]
                if len(found) != 1 or not _in_place(found[0], spec, d["scale"]):
                    seen = [(c["base"], c["rect"]) for c in found]
                    raise StopProbe(f"{title}: {name} không đúng bố cục đã biết, thấy {seen}.")
        return d

    def unit(self):
        """Số px màn hình cho một đơn vị giao diện game; None khi không có hộp nào đã biết đang mở."""
        found = [d["scale"] for d in self.dialogs if d["kind"] in LAYOUT and d["layer"]]
        found = found or [d["scale"] for d in self.dialogs if d["layer"] and str(d["name"]).startswith("Win_EquipServ")]
        return found[0] * self.factor if found and 0.25 <= found[0] <= 4 else None

    def held(self):
        """(tên hộp, tên control) của ô mà món đang dính trên chuột được nhấc lên. None: chuột không cầm món.

        Đang cầm mà không rõ ô nào thì trả ("", "").
        """
        drag = self.shown("drag")
        if not drag:
            return None
        found = [d.get("held") or {} for d in drag]
        return (found[0].get("dialog") or "", found[0].get("control") or "") if len(found) == 1 else ("", "")

    def held_item(self):
        """(số ô, số túi) của món đang dính trên chuột, theo dữ liệu game; None nếu không cầm hoặc không đọc được."""
        drag = self.shown("drag")
        return _item(drag[0].get("held")) if len(drag) == 1 else None

    def label(self, kind, control):
        """Chữ của một dòng tên món; rỗng nếu hộp không hiện hoặc không đọc được."""
        found = [c for d in self.shown(kind) for c in d["controls"] if c["name"] == control and c["shown"]]
        return (found[0].get("label") or "").strip() if len(found) == 1 else ""

    def asked_item(self):
        """((số ô, số túi), chữ trong hộp) mà hộp hỏi hủy đang hiện hỏi về. Phần không đọc được là None và ""."""
        found = [d.get("ask") or {} for d in self.dialogs if d["layer"] and d["name"] == DROP_BOX]
        return (_item(found[0]), found[0].get("text") or "") if len(found) == 1 else (None, "")

    def _fills_host(self, kind, d):
        """Hộp con phải nằm khít control chứa nó trong hộp chính đang mở (Shop J, Nâng cấp trang bị).

        Game làm tròn cỡ control rồi suy ngược cỡ gốc (277 / 0,78125 = 354,56 -> 355), nên cỡ gốc của hộp con đổi
        theo tỷ lệ: so đúng phép tính đó thay vì so với XML.
        """
        parent, name, base = HOSTS[kind]
        shop = self.dialog(parent)
        hosts = [c for c in shop["controls"] if c["name"] == name and c["shown"]]
        if (d["parent"] != shop["id"] or len(hosts) != 1 or not _control_base(hosts[0], base, shop["scale"])
                or d["host"] != hosts[0]["rect"][:2]
                or d["pos"] != [a + b for a, b in zip(shop["pos"], d["host"])]):
            raise StopProbe(f"{TITLES[kind]} không khớp vị trí {TITLES[parent]} đang mở.")
        size, scale, known, host = d["size"], d["scale"], base[2:], hosts[0]["rect"][2:]
        if scale <= 0:
            return False
        if size == host and d["base"] == [int(v / scale + 0.5) for v in size]:  # Vừa đặt theo control chứa nó.
            return _near(size, [v * scale for v in known], ROUNDING)
        # Cửa sổ đã đổi tỷ lệ sau lúc đặt: gốc giữ nguyên, cỡ tính lại từ gốc nên lệch control đúng phần gốc đã lệch.
        return all(_floors(v, b * scale + 0.1) and abs(b - k) <= 1 / MIN_SCALE and abs(v - h) <= abs(b - k) * scale + 1
                   for v, b, k, h in zip(size, d["base"], known, host, strict=True))

    def control(self, target):
        if target.kind == "keep" and target.bag not in KEEP_BAGS:
            raise StopProbe("Chưa chọn đúng Túi Đế Vương.")
        d = self.dialog(target.kind, target.bag)
        spec = LAYOUT[target.kind][2][target.control]
        found = [c for c in d["controls"] if c["name"] == target.control]
        if len(found) != 1:
            raise StopProbe(f"Thấy {len(found)} control tên {target.control} trong {TITLES[target.kind]}, cần đúng 1.")
        c = found[0]
        if not c["mine"] or spec.offset is not None and d["members"][target.control] != c["id"]:
            raise StopProbe(f"{target} không phải control mà hộp đang dùng.")
        if not c["shown"]:
            raise StopProbe(f"{target} đang ẩn.")
        span = MOVING.get(target.kind)
        if not (_in_column(c, spec, d["scale"], span) if span else _in_place(c, spec, d["scale"])):
            raise StopProbe(f"{target} không đúng bố cục đã biết: gốc {c['base']}, đang hiện {c['rect']}.")
        return d, c

    def _screen(self, x, y, w, h):
        k, (ox, oy) = self.factor, self.pos.origin
        return Frame((self.viewport[0] + x) * k + ox, (self.viewport[1] + y) * k + oy, w * k, h * k)

    def panels(self):
        """Các bảng thuộc tính game vừa vẽ, theo px màn hình; rỗng nếu lúc này không có bảng nào hiện.

        Khi so sánh với đồ đang mặc, game vẽ thêm một bảng riêng: phần tử đó có compare=True.
        """
        if self._panel_error:
            raise StopProbe(f"Không đọc được bảng thuộc tính: {self._panel_error}.")
        found = []
        for p in self._panels:
            frame = self._screen(*p["rect"])
            ox, oy = self.pos.origin
            if (min(frame.width, frame.height) < 8 or frame.left >= ox + self.pos.size[0]
                    or frame.top >= oy + self.pos.size[1] or frame.left + frame.width <= ox
                    or frame.top + frame.height <= oy):
                raise StopProbe(f"Khung bảng thuộc tính không hợp lệ: {p['rect']}.")
            if p["board"] not in (HINT_BOARD, COMPARE_BOARD):
                raise StopProbe(f"Bảng thuộc tính có tên lạ {p['board']!r}.")
            x, y = p["rect"][:2]
            body = self._screen(x + p["body"][0], y + p["body"][1], *p["body"][2:]) if p["body"] else None
            found.append(Panel(frame, tuple((i, t) for i, t in p["parts"]), p["control"], p["dialog"],
                               p["board"] == COMPARE_BOARD, body))
        if sum(not p.compare for p in found) > 1:
            raise StopProbe("Game vẽ hai bảng thuộc tính cùng lúc, không biết bảng nào là món đang rê.")
        return found

    def control_frame(self, d, c):
        """Khung px màn hình của một control; không nằm trọn trong cửa sổ thì dừng."""
        x, y, w, h = c["rect"]
        frame = self._screen(d["pos"][0] + x, d["pos"][1] + y, w, h)
        (ox, oy), (width, height) = self.pos.origin, self.pos.size
        if not (ox <= frame.left and oy <= frame.top and frame.left + frame.width <= ox + width + 1
                and frame.top + frame.height <= oy + height + 1):
            raise StopProbe(f"{c['name']} nằm ngoài vùng game đang hiện.")
        return frame

    def board_at(self, point):
        """Bảng chính game đang vẽ cho đúng ô túi chứa `point` (px màn hình), kèm có bảng so sánh không.

        None: chưa vẽ bảng nào, hoặc bảng là của control khác.
        """
        panels = self.panels()
        main = next((p for p in panels if not p.compare), None)
        for d in self.dialogs if main is not None else ():
            if d["kind"] in ("bag", "keep") and d["layer"] and d["name"] == main.dialog:
                for c in d["controls"]:
                    if c["name"] == main.control and c["shown"] and self.control_frame(d, c).contains(point):
                        return main, len(panels) > 1
        return None

    def dialog_frame(self, d):
        return self._screen(*d["pos"], *d["size"])

    def frame(self, target):
        d, c = self.control(target)
        try:
            return self.control_frame(d, c)
        except StopProbe:
            raise StopProbe(f"{target} nằm ngoài vùng game đang hiện.") from None

    def cover(self, target):
        """Tên thứ sẽ nhận cú click vào tâm control này thay cho nó, hoặc None. Tooltip không nằm trong danh sách hộp."""
        return self._cover_at(target, *self.control(target), .5, .5)

    def spot(self, target):
        """(điểm bấm được px, None), hoặc (None, tên thứ che). Tâm bị che thì lấy chỗ gần tâm nhất còn hở của nút hoặc ô."""
        d, c = self.control(target)
        frame = self.frame(target)
        by = self._cover_at(target, d, c, .5, .5)
        if by is None:
            return frame.center, None
        for fx, fy in FREE_SPOTS if target.kind in FREE_KINDS else ():
            # Bốn điểm quanh nó cũng phải hở, để không bấm sát mép vật che.
            if all(self._cover_at(target, d, c, fx + dx, fy + dy) is None
                   for dx, dy in ((0, 0), (-SPOT_EDGE, 0), (SPOT_EDGE, 0), (0, -SPOT_EDGE), (0, SPOT_EDGE))):
                return (round(frame.left + frame.width * fx), round(frame.top + frame.height * fy)), None
        return None, by

    def cover_at(self, target, point):
        """Như cover() cho một điểm px màn hình nằm trong control."""
        d, c = self.control(target)
        frame = self.frame(target)
        return self._cover_at(target, d, c, (point[0] - frame.left) / frame.width, (point[1] - frame.top) / frame.height)

    def _cover_at(self, target, d, c, fx, fy):
        x = d["pos"][0] + c["rect"][0] + c["rect"][2] * fx
        y = d["pos"][1] + c["rect"][1] + c["rect"][3] * fy
        for other in self.dialogs:
            if other is d:
                break
            # Shop J là khung chứa của danh sách món, không phải vật che.
            if (other["id"] == d["parent"] or not other["hit"] or not other["layer"]
                    or not _inside([*other["pos"], *other["size"]], x, y)):
                continue
            # Nền trong suốt từng điểm ảnh không kiểm được từ đây nên coi là che.
            if other["image"] or any(self._takes(other, k, x, y) for k in other.get("controls", ())):
                return f"hộp {other['name'] or other['id']}"
        if not d["hit"]:
            return f"{TITLES[target.kind]} đang khóa chuột"
        for other in d["controls"]:
            if other is c:
                break
            if other["name"] != DRAG_COPY and self._takes(d, other, x, y):
                return f"control {other['name'] or other['id']}"
        return "chế độ cho chuột đi xuyên qua" if c["through"] else None

    @staticmethod
    def _takes(d, c, x, y):
        return c["shown"] and not c["through"] and _inside(c["rect"], x - d["pos"][0], y - d["pos"][1])


def supported_layout(pid):
    """SHA-256 của game đang chạy, chỉ khi bản đó đã đối chiếu bố cục."""
    digest = identify(pid)
    if digest not in BUILDS:
        raise StopProbe(f"PID {pid} chạy bản game chưa đối chiếu khung giao diện, SHA-256 {digest}")
    return digest


SCRIPTS = itertools.count(1)  # Số thứ tự mỗi lần nạp agent, để không so bộ đếm của hai phiên khác nhau.


class LayoutReader:
    """Tìm khung trong MỘT cửa sổ của MỘT PID, dùng phiên Frida có sẵn. Thoát `with` là gỡ hook và script."""
    TIMEOUT_MS = 1000
    INTERVAL_S = 0.03
    MOVED_PX = 3  # Lệch quá chừng này so với lúc quét thì tọa độ cũ không còn đáng tin.

    def __init__(self, session, pid, hwnd, digest=None, pos=None, *, record=lambda data: None,
                 trace=lambda row: None, unload_failed=lambda: None):
        self._unload_failed = unload_failed
        self._session, self.pid, self.hwnd = session, pid, hwnd
        self._digest, self._pos, self._record, self._trace = digest, pos, record, trace
        self._script = self._api = None
        self.on_hidden = None  # on_hidden(lỗi) -> số giây đã chờ cửa sổ game hiện lại, hoặc ném lỗi. None: ẩn là dừng.
        self.on_stalled = None  # Như on_hidden, cho lúc cửa sổ vẫn hiện mà game ngừng vẽ. None: ngừng vẽ là dừng.
        self.paused = 0.0      # Tổng số giây đã chờ như vậy. Đổi là đã có lúc phải chờ: mọi điều biết từ trước đó đã cũ.
        self._grids = {}  # (loại, tên túi) -> khung các ô lúc bắt đầu, chỉ để biết điểm đã quét là ô số mấy.

    @property
    def digest(self):
        return self._digest

    def __enter__(self):
        try:
            self._open()
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, *_exc):
        self.close()

    def _open(self):
        self._digest = self._digest or supported_layout(self.pid)
        self._pos = self._pos or geometry(self.hwnd)
        verify(self.pid, self.hwnd, self._pos)
        self._trace({"step": "create_script"})
        self._script = self._session.create_script(SOURCE)
        self._serial = next(SCRIPTS)
        self._script.on("message", lambda message, _data: self._trace({"script_message": message}))
        self._trace({"step": "load"})
        self._script.load()
        self._api = self._script.exports_sync
        self._trace({"step": "rpc info"})
        info = self._api.info()
        path = Path(info["path"])
        if info["pid"] != self.pid or path.name.lower() != "xajh.exe":
            raise StopProbe("Frida trả về tiến trình khác game đã chọn. Không dò.")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != self._digest or actual not in BUILDS:
            raise StopProbe(f"SHA-256 của tiến trình khác bản đã chọn: {actual}. Không dò.")
        self._trace({"step": "rpc start"})
        try:
            self._api.start(actual)
        except Exception as exc:
            if "Sai bản Render" in str(exc) or "Sai lớp" in str(exc):
                raise StopProbe("Tệp đúng SHA-256 nhưng chữ ký trong bộ nhớ khác. Không dò.") from exc
            raise

    def close(self):
        script, api = self._script, self._api
        self._script = self._api = None
        for name, action in (("rpc stop", getattr(api, "stop", None)), ("unload", getattr(script, "unload", None))):
            try:
                if action is not None:
                    action()
            except Exception as exc:
                # Đóng phiên sau đó vẫn gỡ hook; game đã đóng thì hook mất theo tiến trình.
                self._trace({"cleanup_error": f"{type(exc).__name__}: {exc}", "at": name})
                if name == "unload":
                    self._unload_failed()

    def snapshot(self, full=False):
        """Các hộp trong một khung hình. Cửa sổ game tạm ẩn hoặc game khựng thì chờ (nếu có on_hidden, on_stalled) rồi chụp
        lại từ đầu, nên bản trả về luôn là trạng thái sau khi chờ."""
        while True:
            try:
                return self._snapshot(full)
            except WindowHidden as exc:
                if self.on_hidden is None:
                    raise
                self.paused += self.on_hidden(exc)
            except GameStalled as exc:
                if self.on_stalled is None:
                    raise
                self.paused += self.TIMEOUT_MS / 1000 + self.on_stalled(exc)

    def drawing(self) -> bool:
        """Game đang vẽ giao diện không, hỏi một lần và không chờ thêm."""
        try:
            self._snapshot(False)
        except (GameStalled, WindowHidden):
            return False
        return True

    @contextmanager
    def no_waiting(self):
        """Trong khối này, cửa sổ ẩn hay game khựng là ném lỗi ngay (VD đang giữ nút chuột, đang dọn dẹp)."""
        waiting, self.on_hidden, self.on_stalled = (self.on_hidden, self.on_stalled), None, None
        try:
            yield
        finally:
            self.on_hidden, self.on_stalled = waiting

    def _snapshot(self, full):
        if self._api is None:
            raise StopProbe("Bộ dò khung chưa mở hoặc đã đóng.")
        verify(self.pid, self.hwnd, self._pos)
        self._trace({"step": "rpc snapshot"})
        before = tai_may.sample(self.pid)
        data = self._api.snapshot(self.TIMEOUT_MS, True) if full else self._api.snapshot(self.TIMEOUT_MS)
        self._record(data)
        verify(self.pid, self.hwnd, self._pos)  # Trước lỗi của bản chụp: thu nhỏ làm game ngừng vẽ.
        if error := data.get("error"):
            why = ERRORS.get(error, error)
            if error == "idle":
                load = tai_may.describe(before, tai_may.sample(self.pid))
                raise GameStalled(why + (f"; {load}" if load else "") + ". Đã dừng.")
            raise StopProbe(why + ". Đã dừng.")
        return Snapshot(data, self._pos)

    def rolls(self):
        """(lần gắn, số yêu cầu tẩy game đã gửi lên máy chủ), chỉ so được khi cùng lần gắn. Không đếm được thì StopProbe."""
        if self._api is None:
            raise StopProbe("Bộ dò khung chưa mở hoặc đã đóng.")
        try:
            attached, sent = self._api.rolls()
        except Exception as exc:
            raise StopProbe(f"không đếm được yêu cầu tẩy game gửi: {exc}") from exc
        return self._serial, attached, sent

    def panels(self):
        """Bảng thuộc tính đang hiện lúc này. Đo lại cửa sổ mỗi lần: đổi cỡ hay dời cửa sổ thì khung mới vẫn đúng."""
        self._pos = geometry(self.hwnd)
        return self.snapshot().panels()

    def unit(self):
        self._pos = geometry(self.hwnd)
        return self.snapshot().unit()

    def artifact_open(self):
        """Bảng Đúc lại Thần Khí có đang mở không. Đo lại cửa sổ mỗi lần hỏi."""
        self._pos = geometry(self.hwnd)
        return bool(self.snapshot().shown("artifact"))

    def fresh(self):
        """Một bản chụp với vị trí cửa sổ vừa đo lại."""
        self._pos = geometry(self.hwnd)
        return self.snapshot()

    def frames(self, targets, wait, *, cover=False, timeout=2.0):
        """Khung của các target, giống hệt nhau qua hai bản chụp liên tiếp. Hết giờ thì dừng kèm lý do cuối."""
        def look(snap):
            current = [snap.frame(t) for t in targets]
            covers = [(t, by) for t in targets if cover and (by := snap.cover(t))]
            if covers:
                raise StopProbe(f"{covers[0][0]} đang bị {covers[0][1]} che.")
            return current
        return self._steady(look, wait, timeout)

    def _steady(self, look, wait, timeout):
        """look(bản chụp) giống hệt nhau qua hai bản chụp liên tiếp."""
        previous, reason = None, "Vị trí chưa đứng yên."
        for _ in range(max(2, round(timeout / self.INTERVAL_S))):
            snap = self.snapshot()
            try:
                current = look(snap)
            except StopProbe as exc:
                previous, reason = None, str(exc)
            else:
                if current == previous:
                    return current
                previous, reason = current, "Vị trí chưa đứng yên."
            wait(self.INTERVAL_S)
        raise StopProbe(f"{reason} Không bấm.")

    def point(self, target, wait, *, expected=None, timeout=2.0):
        """Điểm bấm ngay lúc này, không bị che: tâm nút, hoặc chỗ còn hở khi tâm bị che. expected: tâm đã dùng trước đó, lệch
        là dừng."""
        def look(snap):
            spot, by = snap.spot(target)
            if spot is None:
                raise StopProbe(f"{target} đang bị {by} che.")
            return snap.frame(target), spot
        frame, spot = self._steady(look, wait, timeout)
        if expected is not None and not _near(frame.center, expected, self.MOVED_PX):
            raise StopProbe(f"{target} đã dời từ {tuple(expected)} sang {frame.center} px. Không bấm.")
        return spot

    def cells(self, kind, wait, bag=None, timeout=2.0):
        """Mọi ô của lưới, theo thứ tự trái sang phải rồi trên xuống dưới."""
        rows, cols = (BAG_ROWS, BAG_COLS) if kind == "bag" else (KEEP_ROWS, KEEP_COLS)
        targets = [bag_cell(i) if kind == "bag" else keep_cell(bag, i) for i in range(rows * cols)]
        frames = self.frames(targets, wait, timeout=timeout)
        check_grid(frames, rows, cols)
        # Lưới đã dùng để quét thì không được thay: túi dời đúng một ô sẽ làm điểm cũ trỏ sang món khác.
        known = self._grids.setdefault((kind, bag), frames)
        if not all(_near(a.center, b.center, self.MOVED_PX) for a, b in zip(known, frames, strict=True)):
            raise StopProbe(f"{TITLES[kind]} đã dời từ {known[0].center} sang {frames[0].center} px. Đã dừng.")
        return frames

    def cell_point(self, kind, point, wait, bag=None):
        """Kiểm lại ngay trước khi bấm: `point` vẫn là tâm của đúng ô đã quét, trong đúng hộp đang mở."""
        if (kind, bag) not in self._grids:
            raise StopProbe(f"Chưa xác minh lưới {TITLES[kind]}. Không bấm.")
        index = nearest_cell(self._grids[kind, bag], point)
        return self.point(bag_cell(index) if kind == "bag" else keep_cell(bag, index), wait, expected=point)


def check_grid(frames, rows, cols):
    """Hàng thẳng hàng, cột thẳng cột, đúng thứ tự và không chồng nhau."""
    ok = len(frames) == rows * cols
    for i, f in enumerate(frames if ok else ()):
        row, col = divmod(i, cols)
        first, head = frames[row * cols], frames[col]
        ok = ok and abs(f.top - first.top) < 1 and abs(f.left - head.left) < 1
        ok = ok and (not col or f.left >= frames[i - 1].left + f.width * 0.9)
        ok = ok and (not row or f.top >= frames[i - cols].top + f.height * 0.9)
    if not ok:
        raise StopProbe(f"Lưới không khớp {rows} hàng x {cols} cột. Đã dừng.")


def bounds(frames):
    """Vùng nguyên pixel bao trọn các khung: (x, y, w, h)."""
    left, top = round(min(f.left for f in frames)), round(min(f.top for f in frames))
    return (left, top, round(max(f.left + f.width for f in frames)) - left,
            round(max(f.top + f.height for f in frames)) - top)


def nearest_cell(frames, point, tolerance=LayoutReader.MOVED_PX):
    """Số thứ tự ô có tâm đúng tại `point`; không có thì dừng, không chọn ô gần nhất."""
    found = [i for i, f in enumerate(frames) if _near(f.center, point, tolerance)]
    if len(found) != 1:
        raise StopProbe(f"Điểm {tuple(point)} px không phải tâm ô nào của lưới đã xác minh. Không bấm.")
    return found[0]


def expected_scale(width, height):
    """Khoảng tỷ lệ giao diện hợp lệ theo mã game (0x47f3c0): vừa khung 1024x768, trên 1 thì người chơi tự chỉnh."""
    fit = min(width / 1024, height / 768)
    return (fit, fit) if fit <= 1 else (1.0, fit)


def corner_gaps(snap, kind):
    """Khoảng cách tới góc chuẩn tính bằng đơn vị giao diện: Shop J từ góc trên trái, Túi B từ góc dưới phải."""
    d = snap.dialog(kind)
    (x, y), (w, h) = d["pos"], d["size"]
    left, top, right, bottom = snap.viewport
    gap = (x, y) if kind == "shop" else (right - left - x - w, bottom - top - y - h)
    return tuple(v / d["scale"] for v in gap)


# Cách bày của chủ (bo-cuc-game-chuan.png): cả hai hộp sát góc.
REFERENCE_TOLERANCE = 15


def reference_problem(snap, kind):
    gaps = corner_gaps(snap, kind)
    if _near(gaps, (0, 0), REFERENCE_TOLERANCE):
        return None
    corner = "trên trái" if kind == "shop" else "dưới phải"
    return f"{TITLES[kind]} cách góc {corner} {gaps[0]:.0f}, {gaps[1]:.0f} đơn vị giao diện, khác cách bày chuẩn"


def artifact_material(snap, target=ARTIFACT_MATERIAL):
    """(đang có, cần) của nguyên liệu Đúc lại, đọc từ chính chuỗi game đang vẽ. Không chắc thì dừng."""
    _d, c = snap.control(target)
    data = c.get("material") or {}
    match = re.fullmatch(r"([0-9]{1,9})/([0-9]{1,6})", data.get("text") or "")
    if not match or not (data.get("item") or 0) > 0 or int(match[2]) != data.get("need") or int(match[2]) <= 0:
        raise StopProbe(f"Số nguyên liệu trong game không hợp lệ: {data}.")
    return int(match[1]), int(match[2])


def match_saved(snap, targets, point):
    """Control có khung chứa điểm đã lưu; None nếu không có đúng một."""
    found = [t for t in targets if snap.frame(t).contains(point)]
    return found[0] if len(found) == 1 else None


def match_shop_slot(snap, point):
    """Số nút Mua 1..10 của Shop J chứa điểm đã lưu, hoặc None."""
    target = match_saved(snap, [shop_buy(n) for n in range(1, 11)], point)
    return int(target.control.removeprefix("Btn_Buy")) if target else None


def match_keep_bag(snap, centers):
    """Tên Túi Đế Vương mà mọi tâm ô đã lưu đều nằm đúng trong ô cùng số, hoặc None."""
    if len(centers) != KEEP_ROWS * KEEP_COLS:
        return None
    found = [bag for bag in KEEP_BAGS if snap.shown("keep", bag)
             and all(snap.frame(keep_cell(bag, i)).contains(p) for i, p in enumerate(centers))]
    return found[0] if len(found) == 1 else None
