"""Dò khung nút Mua, lưới Túi B, nút Hủy... trong game, chỉ đọc: không click, không gõ phím, không ghi bộ nhớ game.

In và ghi log từng khung theo px màn hình, so với vị trí đang lưu, kèm ảnh chụp có vẽ khung.
"""
import argparse
import json
import sys
import time
from pathlib import Path
from threading import Event

import win32gui
from PIL import Image, ImageDraw, ImageFont

import layout_source as layout
from frida_link import FridaLink, describe_error
from bag_config import BagFilterConfig, compute_grid_centers, to_screen_pixels
from probe_quantity import game_windows
from quantity_source import StopProbe, denied_error, geometry, identify, verify
from virtual_hover import load_frida
from wgc_capture import open_wgc_window
from win_input import enable_thread_dpi_awareness, get_monitor_rects, get_physical_client_rect

LOG_DIR = Path(__file__).resolve().parent / "logs" / "ThuKhung32"
COLORS = {"bag": "#22c55e", "keep": "#c084fc", "popup": "#facc15", "shop": "#fb923c", "shop_list": "#fb923c",
          "Btn_Destroy": "#ef4444", "Btn_Arrange": "#38bdf8"}


INTRO = """Trong game tự mở Túi B, Shop J và (nếu dùng) Túi Đế Vương. Muốn kiểm nút Mua thì tự mở hộp Mua.
Bản dò KHÔNG click, KHÔNG gõ phím, KHÔNG mua, KHÔNG hủy."""


def choose(pid, intro=INTRO):
    print(intro)
    windows = game_windows(pid)
    if not windows:
        raise StopProbe("Không thấy cửa sổ game đang hiện. Chưa gắn Frida.")
    digests = [identify(owner) for owner, _ in windows]
    for number, ((owner, hwnd), digest) in enumerate(zip(windows, digests), 1):
        profile = layout.BUILDS.get(digest)
        label = profile["label"] if profile else "Bản khác (chưa hỗ trợ)"
        print(f"  {number}. {label}, PID {owner}: {win32gui.GetWindowText(hwnd)}")
    try:
        answer = input("Gõ số của cửa sổ game cần dò rồi Enter (bỏ trống = dừng): ").strip()
    except EOFError:
        answer = ""
    if answer not in {str(n) for n in range(1, len(windows) + 1)}:
        raise StopProbe("Đã dừng trước khi gắn Frida.")
    (selected, hwnd), digest = windows[int(answer) - 1], digests[int(answer) - 1]
    if digest not in layout.BUILDS:
        raise StopProbe(f"PID {selected} chạy bản game chưa đối chiếu, SHA-256 {digest}. Chưa gắn Frida.")
    return selected, hwnd, geometry(hwnd), digest


def wanted(snap):
    """Mọi control cần dò trong các hộp đang mở. Hộp chưa mở thì bỏ qua và báo riêng."""
    targets = []
    if snap.shown("bag"):
        targets += [layout.bag_cell(i) for i in range(35)] + [layout.SORT, layout.DESTROY]
    for bag in layout.KEEP_BAGS:
        if snap.shown("keep", bag):
            targets += [layout.keep_cell(bag, i) for i in range(20)]
    if snap.shown("shop_list"):
        targets += [layout.shop_buy(n) for n in range(1, 11)]
    if snap.shown("popup"):
        targets += [layout.CONFIRM, layout.QUANTITY]
    return targets


def saved_points(config, client):
    """[(nhãn, loại, số ô, điểm px)] của mọi vị trí đang lưu."""
    rows = []

    def grid(kind, region, count, cols):
        if region:
            pixels = to_screen_pixels(region, client)
            rows.extend((f"ô #{i + 1}", kind, i, p) for i, p in enumerate(compute_grid_centers(pixels, count, cols)))

    grid("bag", config.bag_grid_region, config.bag_rows, config.bag_cols)
    grid("keep", config.keep_grid_region, config.keep_rows, config.keep_cols)
    for label, kind, point in (("Nút Hủy", "Btn_Destroy", config.destroy_btn_point),
                               ("Nút Sắp xếp", "Btn_Arrange", config.sort_btn_point),
                               ("Nút Mua (popup)", "popup", config.buy_confirm_point)):
        if point:
            rows.append((label, kind, None, to_screen_pixels(point, client)))
    rows.extend((f"Shop J {item.name}", "shop_list", None, to_screen_pixels(item.point, client))
                for item in config.shop_items)
    return rows


def measure(reader, wait, attempts=20):
    """Bản chụp và khung giống hệt nhau qua hai lần liên tiếp; control sai được giữ lại kèm lý do."""
    previous = None
    for _ in range(attempts):
        snap = reader.snapshot()
        frames, problems = {}, {}
        for target in wanted(snap):
            try:
                frames[target] = snap.frame(target)
            except StopProbe as exc:
                problems[target] = str(exc)
        if (frames, problems) == previous:
            return snap, frames, problems
        previous = frames, problems
        wait(0.1)
    raise StopProbe("Các hộp trong game chưa đứng yên. Đừng kéo hộp rồi chạy lại.")


def compare(frames, saved, problems=None):
    """So từng vị trí đã lưu với khung trong game. Không so được thì why nói rõ hộp chưa mở hay chưa xác minh được."""
    problems = problems or {}
    rows = []
    controls = {"Btn_Destroy": layout.DESTROY, "Btn_Arrange": layout.SORT, "popup": layout.CONFIRM}
    for label, kind, index, point in saved:
        if kind == "bag":
            found = [layout.bag_cell(index)] if index < 35 else []
        elif kind == "keep":
            found = [layout.keep_cell(bag, index) for bag in layout.KEEP_BAGS] if index < 20 else []
        elif kind == "shop_list":
            found = [layout.shop_buy(n) for n in range(1, 11)]
        else:
            found = [controls[kind]]
        failed = [problems[t] for t in found if t in problems]
        found = [t for t in found if t in frames]
        if not found:
            why = f"đã mở nhưng không xác minh được: {failed[0]}" if failed else "hộp chưa mở"
            rows.append(dict(saved=label, kind=kind, point=point, target=None, bag=None, delta=None, ok=None, why=why))
            continue
        nearest = min(found, key=lambda t: sum((a - b) ** 2 for a, b in zip(frames[t].center, point)))
        delta = tuple(a - b for a, b in zip(point, frames[nearest].center))
        rows.append(dict(saved=label, kind=kind, point=point, target=str(nearest), bag=nearest.bag, delta=delta,
                         ok=frames[nearest].contains(point)))
    return rows


def under_bag(snap):
    """Hộp có khung giao với lưới Túi B nhưng nằm dưới Túi B, kèm lý do không che."""
    try:
        bag = snap.dialog("bag")
        left, top, width, height = layout.bounds([snap.frame(layout.bag_cell(i)) for i in range(35)])
    except StopProbe:
        return []
    names = []
    for other in snap.dialogs[snap.dialogs.index(bag) + 1:]:
        x, y, w, h = snap.dialog_frame(other)
        if other["layer"] and x < left + width and left < x + w and y < top + height and top < y + h:
            names.append(other["name"])
    return names


def describe_window(snap, client, monitors):
    left, top, right, bottom = snap.viewport
    full = client in monitors
    low, high = layout.expected_scale(right - left, bottom - top)
    scale = next((d["scale"] for d in snap.dialogs if d["kind"]), None)
    yield (f"Vùng game {client[2]}x{client[3]} tại ({client[0]}, {client[1]}) px, trong game "
           f"{right - left}x{bottom - top}, DPI màn hình/cửa sổ {snap.pos.monitor_dpi}/{snap.pos.window_dpi}"
           f"{', TOÀN MÀN HÌNH' if full else ''}.")
    if scale is not None:
        note = "" if low - 0.001 <= scale <= high + 0.051 else f" ⚠ khác khoảng dự kiến {low:.4f}..{high:.4f}"
        yield f"Tỷ lệ giao diện trong game: {scale:.4f}.{note}"


def report(snap, frames, problems, rows, client, monitors):
    lines = list(describe_window(snap, client, monitors))
    for kind in ("bag", "shop", "popup"):
        if not snap.shown(kind):
            lines.append(f"– {layout.TITLES[kind]}: chưa mở nên chưa kiểm.")
            continue
        try:
            x, y, w, h = snap.dialog_frame(snap.dialog(kind))
            lines.append(f"✔ {layout.TITLES[kind]}: hộp ({x:.0f}, {y:.0f}) cỡ {w:.0f}x{h:.0f} px.")
            if kind != "popup" and (problem := layout.reference_problem(snap, kind)):
                lines.append(f"  ⚠ {problem}.")
        except StopProbe as exc:
            lines.append(f"✘ {exc}")
    for kind, bag, total, cols in (("bag", None, 35, 5), *(("keep", b, 20, 5) for b in layout.KEEP_BAGS)):
        cells = [f for t, f in frames.items() if t.kind == kind and t.bag == bag and t.control.startswith("Item_")]
        failed = next((text for t, text in problems.items() if t.kind == kind and t.bag == bag), None)
        if failed:
            lines.append(f"✘ Lưới {layout.TITLES[kind]}{f' {bag}' if bag else ''}: đã mở nhưng không xác minh được.")
            continue
        if not snap.shown(kind, bag):
            if kind == "keep":
                lines.append(f"– Túi Đế Vương {bag}: chưa mở.")
            continue
        try:
            layout.check_grid(cells, total // cols, cols)
            x, y, w, h = layout.bounds(cells)
            lines.append(f"✔ Lưới {layout.TITLES[kind]}{f' {bag}' if bag else ''}: {total // cols} hàng x {cols} cột, "
                         f"vùng ({x}, {y}) cỡ {w}x{h} px.")
        except StopProbe as exc:
            lines.append(f"✘ Lưới {layout.TITLES[kind]}{f' {bag}' if bag else ''}: {exc}")
    for target, frame in frames.items():
        if not target.control.startswith("Item_"):
            lines.append(f"✔ {target}: tâm {frame.center}, cỡ {frame.width:.0f}x{frame.height:.0f} px.")
    lines += [f"✘ {text}" for text in dict.fromkeys(problems.values())]
    for target in frames:
        if by := snap.cover(target):
            lines.append(f"⚠ {target} đang bị {by} che; F7 sẽ không bấm khi còn che.")
    if names := under_bag(snap):
        lines.append(f"Hộp giao với lưới Túi B nhưng nằm DƯỚI Túi B nên không che: {', '.join(names)}.")
    lines.append("So với vị trí đang lưu (lưu trừ khung game, px):")
    for kind, title in (("bag", "Lưới Túi B"), ("keep", "Lưới Túi Đế Vương")):
        grid = [r for r in rows if r["kind"] == kind]
        if grid and all(r["ok"] is not None for r in grid):
            worst = max(grid, key=lambda r: max(map(abs, r["delta"])))
            bad = sum(not r["ok"] for r in grid)
            where = f" ({grid[0]['bag']})" if grid[0]["bag"] else ""
            lines.append(f"  {title}{where}: " + (f"⚠ {bad} ô lưu nằm ngoài ô thật" if bad else "mọi ô lưu nằm trong ô thật")
                         + f"; lệch nhiều nhất {worst['delta']} ở {worst['saved']}.")
        elif grid:
            why = next(r["why"] for r in grid if r["ok"] is None)
            lines.append(f"  {title}: chưa so được, {why.rstrip('.')}.")
    for r in (r for r in rows if r["kind"] not in ("bag", "keep")):
        if r["ok"] is None:
            lines.append(f"  {r['saved']}: chưa so được, {r['why'].rstrip('.')}.")
        else:
            lines.append(f"  {r['saved']}: " + ("" if r["ok"] else "⚠ KHÔNG nằm trong ")
                         + f"{r['target']}, lệch {r['delta']}.")
    return lines


def draw(image, frames, rows, snap, origin):
    """Khung game tìm được: hình chữ nhật có số. Vị trí đang lưu: dấu cộng trắng."""
    image = image.convert("RGB")
    pen = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=13)
    for target, f in frames.items():
        x, y = f.left - origin[0], f.top - origin[1]
        color = COLORS.get(target.control, COLORS[target.kind])
        pen.rectangle((x, y, x + f.width - 1, y + f.height - 1), outline=color, width=2)
        text = (str(int(target.control[5:]) + 1) if target.control.startswith("Item_")
                else {"Btn_Destroy": "HUY", "Btn_Arrange": "XEP", "Btn_Buy": "MUA", "Edt_InputNum": "SL"}.get(target.control)
                or target.control.removeprefix("Btn_Buy"))
        pen.text((x + 3, y + 1), text, fill=color, font=font, stroke_width=2, stroke_fill="black")
        if snap.cover(target):
            pen.line((x, y, x + f.width, y + f.height), fill="#ff00ff", width=2)
    for row in rows:
        x, y = row["point"][0] - origin[0], row["point"][1] - origin[1]
        for width, color in ((3, "black"), (1, "white")):
            pen.line((x - 5, y, x + 5, y), fill=color, width=width)
            pen.line((x, y - 5, x, y + 5), fill=color, width=width)
    return image


def capture(hwnd, client):
    try:
        with open_wgc_window(hwnd, client) as window:
            image = window.grab(client, Event())
            return image, f"Chụp ảnh cửa sổ bằng WGC: được, {image.width}x{image.height} px."
    except Exception as exc:
        return (Image.new("RGB", client[2:], "#202020"),
                f"⚠ Chụp ảnh cửa sổ bằng WGC KHÔNG được ({exc}). Khung được vẽ trên nền xám; chế độ ngầm sẽ không "
                "chạy được ở cách hiển thị này.")


def run(link, hwnd, pos, digest, config, log, picture):
    client = get_physical_client_rect(hwnd)
    if not client:
        raise StopProbe("Không đo được vùng game.")
    raw = {}
    # Chụp trước khi gắn: lượt dò lỗi vẫn có ảnh cho biết hộp nào đang mở.
    before, note = capture(hwnd, client)
    before.save(picture)
    with link as session:
        with layout.LayoutReader(session, link.pid, hwnd, digest, pos, record=raw.update, trace=link.trace) as reader:
            try:
                snap, frames, problems = measure(reader, time.sleep)
                link.trace({"step": "chụp ảnh"})
                image, note = capture(hwnd, client)
                if measure(reader, time.sleep)[1:] != (frames, problems):
                    raise StopProbe("Hộp trong game đổi chỗ trong lúc chụp ảnh. Hãy chạy lại.")
            finally:
                print(json.dumps({"raw": raw}, ensure_ascii=False), file=log, flush=True)
    rows = compare(frames, saved_points(config, client), problems)
    draw(image, frames, rows, snap, client[:2]).save(picture)
    for target, frame in frames.items():
        print(json.dumps({"target": str(target), "frame": [round(v, 1) for v in frame], "center": frame.center,
                          "cover": snap.cover(target)}, ensure_ascii=False), file=log)
    for row in rows:
        print(json.dumps(row, ensure_ascii=False), file=log)
    return [note, *report(snap, frames, problems, rows, client, get_monitor_rects())]


def failure(link, exc):
    """Câu báo lỗi: bước đang làm, loại và nội dung lỗi, việc nên làm."""
    text = f"✘ Lỗi ở bước {link.failed_at or link.step}: {describe_error(exc)}."
    if link.reason:
        text += f" Phiên Frida đã đứt: {link.reason}."
    if link.session is None and link.low_memory:
        text += (" Game 32-bit không còn đủ vùng nhớ trống để nạp Frida, đã thử lại hết số lần cho phép."
                 " Hãy khởi động lại game rồi dò lại; dò tiếp trên game này chỉ tốn thêm bộ nhớ của game.")
    elif denied_error(exc):
        text += " Windows chặn quyền. Nếu game chạy Admin, có thể cần mở cùng mức quyền. Không tự nâng quyền."
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pid", type=int, nargs="?")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    try:
        enable_thread_dpi_awareness()
    except Exception:
        print("Không bật được đo tọa độ theo DPI màn hình. Đã dừng.")
        return 1
    if args.offline:
        print("OFFLINE OK", sys.executable, load_frida().__version__)
        return 0
    try:
        pid, hwnd, pos, digest = choose(args.pid)
    except (StopProbe, KeyboardInterrupt) as exc:
        print(str(exc) or "Đã dừng.")
        return 1
    except Exception as exc:
        print("Windows chặn quyền kiểm tra tệp game. Không tự nâng quyền." if denied_error(exc)
              else "Không xác định được cửa sổ hoặc tệp game. Đã dừng.")
        return 1
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = LOG_DIR / f"Khung_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns()}.jsonl"
    picture = out.with_suffix(".png")
    code = 1
    with out.open("x", encoding="utf8") as log:
        def record(row):
            print(json.dumps(row, ensure_ascii=False, default=str), file=log, flush=True)

        record(dict(pid=pid, hwnd=hwnd, build=digest, **pos._asdict()))
        link = FridaLink(pid, record, check=lambda: verify(pid, hwnd, pos))
        try:
            lines = run(link, hwnd, pos, digest, BagFilterConfig.load(), log, picture)
            lines.append("Ảnh vẽ khung: khung màu là vị trí Frida tìm được, dấu cộng trắng là vị trí đang lưu, "
                         "gạch chéo hồng là đang bị che.")
            code = 0
        except KeyboardInterrupt:
            lines = ["Đã dừng bằng Ctrl+C."]
        except StopProbe as exc:
            lines = [f"✘ {exc}"]
        except Exception as exc:
            lines = [failure(link, exc)]
        lines.append(f"ĐÃ DỪNG. {link.status()}")
        record({"report": lines})
    print("\n".join(lines))
    print("\nLog:", out)
    if picture.exists():
        print("Ảnh:", picture)
    return code


if __name__ == "__main__":
    sys.exit(main())
