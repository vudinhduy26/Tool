"""Dò bảng thuộc tính của món đang rê, chỉ đọc: không click, không gõ phím, không ghi giao diện của game.

Chuột thật ở NGOÀI cửa sổ game: bản dò tự rê bằng Rê ảo (giả vị trí chuột mà game đọc) vào ô đặt món, ô trang bị và ô
Túi B, vị trí lấy từ giao diện game. Chuột thật ở TRONG cửa sổ game: bản dò trả game về chuột thật và chỉ quan sát.
Cửa sổ đen in từng bước đã bắt được hay chưa và tự dừng khi đủ.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

from PIL import ImageDraw

import layout_source as layout
from cursor_guard import cursor_state
from frida_link import FridaLink
from frida_tooltip import board_items, colored_lines, is_green, parse_item
from probe_layout import capture, choose, denied_error, failure
from quantity_source import StopProbe, geometry, verify
from tooltip_text import TooltipTextReader, tooltip_log_lines
from virtual_hover import VirtualHoverError, VirtualHoverHook
from win_input import enable_thread_dpi_awareness, get_physical_client_rect

LOG_DIR = Path(__file__).resolve().parent / "logs" / "DoBang32"
DURATION_S = 600
INTERVAL_S = 0.1
HOVER_S = 2.0      # Chờ bảng hiện tối đa chừng này cho mỗi ô (máy khác 23/12: tới 1,8 s).
CLOSE_S = 1.0      # Sau khi thả, chờ bảng tắt.
RETRY_S = 6.0      # Ô đặt món đang trống thì thử lại sau chừng này, để chủ kịp đặt món vào.
MAX_PICTURES = 20
BAG_TRIES, BAG_WANTED, SLOTS_WANTED = 8, 2, 3
LEGEND = "Win_EquipServ_LegendRebuild"
BAGS = ("Win_Inventory", *layout.KEEP_BAGS)
STEPS = {
    "weapon": "Vũ khí trong ô đặt món (mở bảng Tẩy Luyện, đặt vũ khí vào ô)",
    "tu_linh": "Món Tứ Linh (mở Nâng cấp trang bị > Truyền Kỳ > Đúc lại, đặt món vào ô)",
    "bag": "Món có dòng OPT trong Túi B hoặc Túi Đế Vương (mở túi)",
    "resize": "Đổi cỡ cửa sổ game khi một trong các bảng trên còn mở",
    "real": "Đối chiếu chuột thật: tự rê vào một món đã được Rê ảo đọc, giữ yên 3 giây",
}
INTRO = """Tối đa {minutes} phút, thứ tự nào cũng được:
""" + "\n".join(f"  {n}. {text}" for n, text in enumerate(STEPS.values(), 1)) + """
Để chuột thật NGOÀI cửa sổ game (ví dụ trên cửa sổ đen này): bản dò tự rê bằng Rê ảo, tức là GIẢ VỊ TRÍ CHUỘT cho game.
Đưa chuột thật vào game thì bản dò ngừng rê ngay và chỉ quan sát. Bản dò KHÔNG click, KHÔNG gõ phím.
Đủ dữ liệu thì tự dừng; muốn dừng sớm bấm Ctrl+C."""


class SharedLink:
    """Cho Rê ảo và bộ đọc chuỗi dùng chung phiên Frida của bản dò. Chỉ FridaLink được đóng phiên."""

    def __init__(self, session):
        self._session = session

    def acquire(self, _frida, _pid, _log):
        return self._session

    def watch(self, _session, _handler):
        pass

    def release(self, _session, _handler=None, *, clean=True):
        pass


def parse(records):
    return next((item for r in reversed(records) if (item := parse_item(r.get("out") or "")) is not None), None)


def panel_row(panel, origin, size):
    """Dòng log của một bảng. Chữ lạ chỉ ghi hình dạng, không ghi nội dung."""
    items = board_items(panel, parse)
    best = max(items.values(), key=lambda item: len(item.lines), default=None)
    body = panel.body and layout.Panel(panel.body, (), None, None).crop(origin, size)
    return {"frame": panel.crop(origin, size), "body": body, "control": panel.control, "dialog": panel.dialog,
            "compare": panel.compare, "opts": list(best.opts) if best else [], "skill": best.skill if best else None,
            "found_in": sorted(items),
            "parts": [{"part": i, "chars": len(text), "lines": tooltip_log_lines(text),
                       "green": sum(1 for color, _line in colored_lines(text) if color and is_green(color))}
                      for i, text in panel.parts]}


def dialogs_row(snap):
    """Tên, khung và cờ của mọi hộp trong danh sách cùng control của chúng. Không có chữ nào trong hộp."""
    keep = ("id", "kind", "name", "hit", "layer", "parent", "host", "scale", "pos", "size", "base", "hint")
    return [{k: d[k] for k in keep if k in d}
            | {"controls": [[c["name"], c["shown"], c["rect"], c["base"]] for c in d.get("controls", ())]}
            for d in snap.dialogs]


def board_state(snap):
    """Cờ [hiện, bộ, vẽ, so sánh, đủ chữ, số phần], chỗ và cỡ của hộp bảng, kèm việc khung hình đó có vẽ bảng không."""
    boards = {d["name"]: {"flags": d.get("hint"), "pos": d["pos"], "size": d["size"]}
              for d in snap.dialogs if d["kind"] == "hint"}
    return {"boards": boards, "drawn": len(snap.panels())}


def find_targets(snap):
    """[(nhóm, hộp, control, khung)] các ô có thể có món, theo khung game đang hiện. Ô nằm ngoài cửa sổ thì bỏ."""
    out = []
    for d in snap.dialogs:
        name = d["name"] or ""
        if not d["layer"] or not name.startswith(("Win_EquipServ_", "Win_Inventory")):
            continue
        for c in d.get("controls", ()):
            control = c["name"] or ""
            group = ("place" if control == "Img_Equip" else "slot" if re.fullmatch(r"Img_Equip\d+", control) else
                     "bag" if name in BAGS and re.fullmatch(r"Item_\d\d", control) else None)
            if group is None or not c["shown"]:
                continue
            try:
                out.append((group, name, control, snap.control_frame(d, c)))
            except StopProbe:
                continue
    order = {"place": 0, "bag": 1, "slot": 2}
    return sorted(out, key=lambda t: (order[t[0]], t[1], int(re.sub(r"\D", "", t[2]) or 0)))


def step_of(row, legend_open):
    """Bước mà bảng này hoàn thành, hoặc None. Phải đọc ra dòng OPT thì mới tính là bắt được."""
    dialog, control = row["dialog"] or "", row["control"] or ""
    if row["compare"] or not row["opts"]:
        return None
    if dialog in BAGS:
        return "bag"
    if dialog == LEGEND or legend_open and dialog == "Win_EquipServ_Main":
        return "tu_linh"  # Ô đặt món hoặc hàng ô trang bị phía trên, khi đang mở Truyền Kỳ > Đúc lại.
    return "weapon" if dialog.startswith("Win_EquipServ_") and control == "Img_Equip" and row["skill"] else None


def draw(image, rows, target=None):
    image = image.convert("RGB")
    pen = ImageDraw.Draw(image)
    for r in rows:
        for box, color in ((r["frame"], "#facc15" if r["compare"] else "#ff00ff"), (r["body"], "#22d3ee")):
            if box:
                x, y, w, h = box
                pen.rectangle((x, y, x + w - 1, y + h - 1), outline=color, width=2)
    if target:
        x, y = target
        pen.line((x - 7, y, x + 7, y), fill="#ffffff", width=2)
        pen.line((x, y - 7, x, y + 7), fill="#ffffff", width=2)
    return image


class Probe:
    """Một lượt dò. hook=None: chỉ quan sát chuột thật."""

    def __init__(self, session, pid, hwnd, digest, record, picture, *, hook=None, lua=None, seconds=DURATION_S,
                 wait=time.sleep, clock=time.monotonic, say=print, grab=capture, cursor=cursor_state):
        self.session, self.pid, self.hwnd, self.digest = session, pid, hwnd, digest
        self.record, self.picture, self.hook, self.lua = record, picture, hook, lua
        self.wait, self.clock, self.say, self.grab, self._cursor = wait, clock, say, grab, cursor
        self.end = clock() + seconds
        self.done, self.sizes, self.dialogs = {}, set(), set()
        self.tried = {}      # (cỡ, hộp, control) -> lúc được thử lại; inf = không thử lại.
        self.seen = {}       # (cỡ, hộp, control) -> {"ảo": dòng OPT, "thật": dòng OPT}
        self.problems, self.pictures, self.mismatch = set(), 0, 0
        self._last_real = self._last_layout = self._paused = None
        self._legend = False

    @property
    def finished(self):
        return all(step in self.done for step in self.steps)

    @property
    def steps(self):
        return [s for s in STEPS if self.hook is not None or s != "real"]

    def checklist(self):
        return [f"  [{'X' if s in self.done else ' '}] {STEPS[s]}" + (f": {self.done[s]}" if s in self.done else "")
                for s in self.steps]

    def show(self):
        left = sum(s not in self.done for s in self.steps)
        self.say("\n".join([f"--- Còn {left} bước ---" if left else "--- ĐỦ DỮ LIỆU ---", *self.checklist()]))

    def tick(self, step, text):
        if step in self.steps and step not in self.done:
            self.done[step] = text
            self.show()

    def run(self):
        self.show()
        while not self.finished and self.clock() < self.end:
            pos = geometry(self.hwnd)  # Đổi cỡ hay dời cửa sổ thì đo lại rồi dò tiếp.
            try:
                with layout.LayoutReader(self.session, self.pid, self.hwnd, self.digest, pos) as reader:
                    while not self.finished and self.clock() < self.end:
                        self._once(reader, pos)
                        self.wait(INTERVAL_S)
            except StopProbe as exc:
                if str(exc) not in self.problems:
                    self.problems.add(str(exc))
                    self.record({"problem": str(exc)})
                    self.say(f"  (dò lại: {exc})")
                self._release()
                verify(self.pid, self.hwnd, geometry(self.hwnd))  # Mất cửa sổ hoặc đổi game thì dừng hẳn.
                self.wait(0.5)

    def _release(self):
        if self.hook is not None:
            self.hook.release()

    def _once(self, reader, pos):
        snap = reader.snapshot()
        self._legend = any(d["name"] == LEGEND and d["layer"] for d in snap.dialogs)
        key = (pos.size, tuple((d["id"], d["layer"], *(() if d["kind"] == "hint" else (*d["pos"], *d["size"])))
                               for d in snap.dialogs))
        if key != self._last_layout:
            self._last_layout = key
            full = reader.snapshot(full=True)
            self.dialogs |= {d["name"] for d in full.dialogs if d["name"]}
            self.record({"dialogs": dialogs_row(full), "viewport": full.viewport, "size": pos.size, "origin": pos.origin,
                         "dpi": [pos.monitor_dpi, pos.window_dpi]})
        inside = self.hook is None or self._cursor(self.hwnd)[1]
        if self.hook is not None and inside != self._paused:
            self._paused = inside
            self.say("Chuột thật đang ở trong game: chỉ quan sát, không tự rê." if inside
                     else "Chuột thật ở ngoài game: bản dò tự rê bằng Rê ảo. Đừng bấm chuột trong game lúc này.")
        if inside:
            self._release()
            self._watch_real(reader, snap, pos)
            return
        target = self._next_target(reader.snapshot(full=True), pos)
        if target is not None:
            self._hover(reader, pos, *target)

    def _next_target(self, snap, pos):
        now, size = self.clock(), pos.size
        found = {}
        for (at, dialog, _control), rows in self.seen.items():
            if at == size and "ảo" in rows:
                found[dialog] = found.get(dialog, 0) + 1
        if len(self.sizes - {size}) and any(at == size for at, *_ in self.seen):
            return None  # Cỡ cửa sổ thứ hai chỉ cần một bảng.
        for group, dialog, control, frame in find_targets(snap):
            if now < self.tried.get((size, dialog, control), 0):
                continue
            tried = sum(at == size and d == dialog for at, d, _c in self.tried)
            if group == "bag" and (found.get(dialog, 0) >= BAG_WANTED or tried >= BAG_TRIES) or (
                    group == "slot" and found.get(dialog, 0) >= SLOTS_WANTED):
                continue
            return group, dialog, control, frame
        return None

    def _hover(self, reader, pos, group, dialog, control, frame):
        """Trước khi rê -> rê vào và đọc trong lúc vẫn rê -> thả ra. Bảng chỉ tính khi game đang vẽ và đúng ô này."""
        key, name = (pos.size, dialog, control), f"{control} trong {dialog}"
        self.tried[key] = self.clock() + RETRY_S if group == "place" else float("inf")
        rest = (pos.origin[0] + pos.size[0] // 2, pos.origin[1] + 3)
        states, rows, lua = {}, None, None
        try:
            self.hook.hover(self.hwnd, rest)
            states["trước"] = self._until(reader, lambda s: not s.panels(), CLOSE_S)
            if self.lua is not None:
                self.lua.arm(clear=True)
            start = self.clock()
            self.hook.hover(self.hwnd, frame.center)
            ours = lambda s: any((p.dialog, p.control) == (dialog, control) for p in s.panels())  # noqa: E731
            snap = states["đang rê"] = self._until(reader, ours, HOVER_S)
            if snap is not None and ours(snap):
                waited = round((self.clock() - start) * 1000)
                panels = snap.panels()
                rows = [panel_row(p, pos.origin, pos.size) for p in panels]
                lua = self._lua_match(panels)
                path = self._picture(rows, pos, frame.center)
                again = [panel_row(p, pos.origin, pos.size) for p in reader.snapshot().panels()]
                self.record({"hover": "ảo", "target": [dialog, control], "point": frame.center, "ms": waited,
                             "panel": rows, "stable": again == rows, "lua": lua, "size": pos.size, "picture": path})
            self.hook.hover(self.hwnd, rest)
            states["sau khi thả"] = self._until(reader, lambda s: not s.panels(), CLOSE_S)
        except VirtualHoverError as exc:
            raise StopProbe(f"Rê ảo lỗi: {exc}") from exc
        finally:
            self._release()
        self.record({"states": {k: board_state(s) if s else None for k, s in states.items()}, "target": [dialog, control]})
        if rows is None:
            if group == "place":
                self.say(f"– {name}: không có bảng (ô trống?). Đặt món vào, bản dò sẽ tự thử lại.")
            return
        main = self._accept(rows, pos, "ảo", name)
        if main:
            self.tried[key] = float("inf")
            self.mismatch += bool(lua and not lua["match"])

    def _until(self, reader, ready, seconds):
        """Bản chụp đầu tiên thỏa điều kiện, hoặc bản chụp cuối khi hết giờ. Chuột thật vào game thì ngừng rê ngay."""
        end = self.clock() + seconds
        while True:
            if self._cursor(self.hwnd)[1]:
                raise StopProbe("Chuột thật vừa vào cửa sổ game nên ngừng tự rê")
            snap = reader.snapshot()
            if ready(snap) or self.clock() >= end:
                return snap
            self.wait(0.05)

    def _lua_match(self, panels):
        """Chuỗi Lua của lần rê này có khớp bảng chính không, và chuỗi mới nhất có phải của bảng so sánh không."""
        if self.lua is None:
            return None
        records = self.lua.take().get("records") or []
        boards = {p.compare: list(board_items(p, parse).values()) for p in panels}
        found = [item for r in records if (item := parse([r])) is not None]
        return {"records": len(records), "items": len(found), "match": any(i in boards.get(False, ()) for i in found),
                "last_is_worn": bool(found) and found[-1] in boards.get(True, ())}

    def _picture(self, rows, pos, target=None):
        if self.pictures >= MAX_PICTURES:
            return None
        image, _note = self.grab(self.hwnd, get_physical_client_rect(self.hwnd))
        self.pictures += 1
        path = self.picture(self.pictures)
        draw(image, rows, target and (target[0] - pos.origin[0], target[1] - pos.origin[1])).save(path)
        return path.name

    def _watch_real(self, reader, snap, pos):
        rows = [panel_row(p, pos.origin, pos.size) for p in snap.panels()]
        texts = [(r["dialog"], r["control"], r["opts"], r["frame"][2:]) for r in rows]
        if not rows or texts == self._last_real:
            self._last_real = texts if rows else None
            return
        self._last_real = texts
        self.record({"hover": "thật", "panel": rows, "state": board_state(snap), "size": pos.size,
                     "picture": self._picture(rows, pos)})
        main = next((r for r in rows if not r["compare"]), None)
        if main:
            self._accept(rows, pos, "thật", f"{main['control'] or 'không rõ ô'} trong {main['dialog'] or 'không rõ hộp'}")

    def _accept(self, rows, pos, how, name):
        main = next((r for r in rows if not r["compare"]), None)
        if main is None:
            return None
        x, y, w, h = main["frame"]
        self.say(f"✔ [{'Rê ảo' if how == 'ảo' else 'chuột thật'}] {name}: bảng ({x}, {y}) cỡ {w}x{h} px, "
                 f"{len(main['opts'])} dòng OPT" + (f", kỹ năng {main['skill']}" if main["skill"] else "")
                 + (", kèm bảng so sánh" if len(rows) > 1 else "") + ".")
        step = step_of(main, self._legend)
        if step is None:
            return None
        key = (pos.size, main["dialog"], main["control"])
        self.seen.setdefault(key, {})[how] = (main["opts"], main["skill"], (w, h))
        self.sizes.add(pos.size)
        self.tick(step, f"{len(main['opts'])} dòng OPT ở {name}")
        if len(self.sizes) > 1:
            self.tick("resize", ", ".join(f"{a}x{b}" for a, b in sorted(self.sizes)))
        both = self.seen[key]
        if len(both) == 2:
            self.tick("real", f"{name}: " + ("chữ và cỡ bảng giống hệt Rê ảo" if both["ảo"] == both["thật"]
                                               else "⚠ KHÁC Rê ảo, xem log"))
        return main

    def summary(self):
        lines = ["✔ ĐỦ DỮ LIỆU, đã xong." if self.finished else "Chưa đủ, nhưng vẫn gửi log được:", *self.checklist()]
        if self.mismatch:
            lines.append(f"⚠ {self.mismatch} bảng có chữ không khớp chuỗi Lua, xem log.")
        names = sorted(n for n in self.dialogs if n.startswith("Win_EquipServ_"))
        return lines + ([f"Bảng nâng cấp đã thấy: {', '.join(names)}."] if names else [])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid", type=int, nargs="?")
    parser.add_argument("--chuot-that", action="store_true", help="Không dùng Rê ảo, chỉ quan sát chuột thật.")
    args = parser.parse_args()
    try:
        enable_thread_dpi_awareness()
    except Exception:
        print("Không bật được đo tọa độ theo DPI màn hình. Đã dừng.")
        return 1
    folder = LOG_DIR / time.strftime("%Y%m%d_%H%M%S")
    folder.mkdir(parents=True, exist_ok=True)
    code = 1
    with (folder / "bang.jsonl").open("x", encoding="utf8") as log:
        def record(row):
            print(json.dumps(row, ensure_ascii=False, default=str), file=log, flush=True)

        link = probe = None
        lines = []
        try:
            pid, hwnd, pos, digest = choose(args.pid, INTRO.format(minutes=DURATION_S // 60))
            record(dict(pid=pid, build=digest, **pos._asdict()))
            link = FridaLink(pid, record, check=lambda: verify(pid, hwnd, geometry(hwnd)))
            with link as session:
                note = lambda text: record({"note": text})  # noqa: E731
                shared = SharedLink(session)
                hook = None if args.chuot_that else VirtualHoverHook(note, sessions=shared)
                lua = TooltipTextReader(note, sessions=shared)
                try:
                    lua.attach(hwnd)
                    if hook is not None:
                        hook.attach(hwnd)
                    probe = Probe(session, pid, hwnd, digest, record, lambda n: folder / f"bang_{n:02d}.png",
                                  hook=hook, lua=lua)
                    probe.run()
                finally:  # Kể cả Ctrl+C: trả game về chuột thật rồi gỡ hook trước khi đóng phiên.
                    if hook is not None:
                        hook.detach("Bản dò xong.")
                    lua.detach("Bản dò xong.")
            code = 0
        except KeyboardInterrupt:
            lines, code = ["Đã dừng bằng Ctrl+C. Những gì đã thấy đều đã ghi."], 0
        except (StopProbe, VirtualHoverError) as exc:
            lines = [f"✘ {exc}"]  # Bản game lạ: câu này có SHA-256.
        except Exception as exc:
            lines = [failure(link, exc)] if link else [
                "Windows chặn quyền kiểm tra tệp game. Không tự nâng quyền." if denied_error(exc)
                else f"Không xác định được cửa sổ hoặc tệp game ({type(exc).__name__}). Đã dừng."]
        if probe is not None:
            lines += probe.summary()
        lines.append(f"ĐÃ DỪNG. {link.status() if link else 'Chưa gắn Frida.'}")
        record({"report": lines})
    print("\n".join(lines))
    print("\nGửi lại cả thư mục:", folder)
    return code


if __name__ == "__main__":
    sys.exit(main())
