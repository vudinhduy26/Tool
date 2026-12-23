"""Dò bảng thuộc tính của món đang rê, cùng nút và ô đặt món trong các bảng nâng cấp. Chỉ đọc.

Không click, không gõ phím, không di chuột, không ghi bộ nhớ game. Chủ tự mở bảng và tự rê chuột; bản dò ghi lại
những gì game đang vẽ: khung bảng thuộc tính, chữ của món, tên và khung control của các hộp đang mở.
"""
import argparse
import json
import sys
import time
from pathlib import Path

from PIL import ImageDraw

import layout_source as layout
from frida_link import FridaLink
from frida_tooltip import is_green, colored_lines, parse_item
from probe_layout import capture, choose, denied_error, failure
from quantity_source import StopProbe, geometry, verify
from tooltip_text import tooltip_log_lines
from win_input import enable_thread_dpi_awareness, get_physical_client_rect

LOG_DIR = Path(__file__).resolve().parent / "logs" / "DoBang32"
DURATION_S = 240
INTERVAL_S = 0.15
MAX_PICTURES = 14
INTRO = """Trong {seconds} giây, làm lần lượt (thứ tự nào cũng được), mỗi món rê yên khoảng 2 giây:
  1. Mở bảng tẩy VŨ KHÍ, đặt vũ khí vào ô, rê chuột vào vũ khí trong ô đó.
  2. Mở Nâng cấp trang bị > Truyền Kỳ > Đúc lại, rê vào món trong ô đặt món, rồi rê từng món Tứ Linh ở hàng trên.
  3. Mở Túi B, rê vào một món có nhiều dòng OPT và một món ít dòng.
  4. Đổi cỡ cửa sổ game (nhỏ lại rồi phóng to) và rê lại món ở bước 1.
Bản dò KHÔNG click, KHÔNG gõ phím, KHÔNG di chuột. Xong sớm thì bấm Ctrl+C."""


def panel_row(panel, origin, size):
    """Dòng log của một phần bảng. Chữ lạ chỉ ghi hình dạng, không ghi nội dung."""
    item = parse_item(panel.text, need_skill=False)
    return {"frame": panel.crop(origin, size), "control": panel.control, "dialog": panel.dialog,
            "chars": len(panel.text), "lines": tooltip_log_lines(panel.text),
            "green": sum(1 for color, _line in colored_lines(panel.text) if color and is_green(color)),
            "opts": list(item.opts) if item else [], "skill": item.skill if item else None}


def dialogs_row(snap):
    """Tên, khung và cờ của mọi hộp đang hiện cùng control của chúng. Không có chữ nào trong hộp."""
    keep = ("id", "kind", "name", "hit", "layer", "parent", "host", "scale", "pos", "size", "base")
    return [{k: d.get(k) for k in keep}
            | {"controls": [[c["name"], c["shown"], c["rect"], c["base"]] for c in d.get("controls", ())]}
            for d in snap.dialogs]


def layout_key(snap):
    return tuple((d["id"], *d["pos"], *d["size"], d["layer"]) for d in snap.dialogs)


def describe(rows):
    out = []
    for r in rows:
        x, y, w, h = r["frame"]
        where = f"{r['control'] or 'không rõ ô'} trong {r['dialog'] or 'không rõ hộp'}"
        out.append(f"✔ Bảng thuộc tính tại ({x}, {y}) cỡ {w}x{h} px, rê ở {where}: {len(r['opts'])} dòng OPT"
                   + (f", kỹ năng {r['skill']}" if r["skill"] else "") + ".")
    return out


def draw(image, rows):
    image = image.convert("RGB")
    pen = ImageDraw.Draw(image)
    for r in rows:
        x, y, w, h = r["frame"]
        pen.rectangle((x, y, x + w - 1, y + h - 1), outline="#ff00ff", width=2)
    return image


def observe(session, link, hwnd, digest, record, picture, *, seconds=DURATION_S, wait=time.sleep,
            clock=time.monotonic, say=print, grab=capture):
    """Ghi mỗi trạng thái mới một lần. Đổi cỡ cửa sổ thì đo lại rồi dò tiếp. Trả thống kê."""
    stats = {"panels": 0, "sizes": set(), "dialogs": set(), "problems": {}}
    end, pictures = clock() + seconds, 0
    last_layout = last_panel = None
    while clock() < end:
        pos = geometry(hwnd)
        try:
            with layout.LayoutReader(session, link.pid, hwnd, digest, pos) as reader:
                while clock() < end:
                    snap = reader.snapshot()
                    key = (pos.size, layout_key(snap))
                    if key != last_layout:
                        # Chỉ lấy tên control khi các hộp vừa đổi, để game không phải đọc nhiều mỗi khung hình.
                        full = reader.snapshot(full=True)
                        last_layout = (pos.size, layout_key(full))
                        stats["dialogs"] |= {d["name"] for d in full.dialogs}
                        record({"dialogs": dialogs_row(full), "viewport": full.viewport, "size": pos.size,
                                "dpi": [pos.monitor_dpi, pos.window_dpi], "hint_dialog": full.hint_dialog})
                    rows = [panel_row(p, pos.origin, pos.size) for p in snap.panels()]
                    if rows and (pos.size, rows) != last_panel:
                        last_panel = (pos.size, rows)
                        stats["panels"] += 1
                        stats["sizes"].add(pos.size)
                        path = None
                        if pictures < MAX_PICTURES:
                            image, _note = grab(hwnd, get_physical_client_rect(hwnd))
                            pictures += 1
                            path = picture(pictures)
                            draw(image, rows).save(path)
                        record({"panel": rows, "size": pos.size, "picture": path and path.name})
                        for line in describe(rows):
                            say(line)
                    elif not rows:
                        last_panel = None
                    wait(INTERVAL_S)
        except StopProbe as exc:
            text = str(exc)
            if text not in stats["problems"]:
                record({"problem": text})
                say(f"  (dò lại: {text})")
            stats["problems"][text] = stats["problems"].get(text, 0) + 1
            verify(link.pid, hwnd, geometry(hwnd))  # Mất cửa sổ hoặc đổi game thì dừng hẳn.
            wait(0.5)
    return stats


def summary(stats):
    lines = [f"Đã ghi {stats['panels']} bảng thuộc tính ở {len(stats['sizes'])} cỡ cửa sổ."]
    if not stats["panels"]:
        lines.append("✘ Không thấy bảng thuộc tính nào. Vẫn gửi log: log cho biết game đang vẽ bảng bằng cách nào.")
    lines += [f"  Đã thấy hộp {name}." for name in sorted(filter(None, stats["dialogs"])) if "Equip" in name]
    return lines


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid", type=int, nargs="?")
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

        link = None
        try:
            pid, hwnd, pos, digest = choose(args.pid, INTRO.format(seconds=DURATION_S))
            record(dict(pid=pid, build=digest, **pos._asdict()))
            link = FridaLink(pid, record, check=lambda: verify(pid, hwnd, geometry(hwnd)))
            stats = {"panels": 0, "sizes": set(), "dialogs": set(), "problems": {}}
            with link as session:
                print("Bắt đầu. Hãy rê chuột vào các món.")
                stats = observe(session, link, hwnd, digest, record, lambda n: folder / f"bang_{n:02d}.png")
            lines, code = summary(stats), 0
        except KeyboardInterrupt:
            lines, code = ["Đã dừng bằng Ctrl+C. Những gì đã thấy đều đã ghi."], 0
        except StopProbe as exc:
            lines = [f"✘ {exc}"]  # Bản game lạ: câu này có SHA-256.
        except Exception as exc:
            lines = [failure(link, exc)] if link else [
                "Windows chặn quyền kiểm tra tệp game. Không tự nâng quyền." if denied_error(exc)
                else f"Không xác định được cửa sổ hoặc tệp game ({type(exc).__name__}). Đã dừng."]
        lines.append(f"ĐÃ DỪNG. {link.status() if link else 'Chưa gắn Frida.'}")
        record({"report": lines})
    print("\n".join(lines))
    print("\nGửi lại cả thư mục:", folder)
    return code


if __name__ == "__main__":
    sys.exit(main())
