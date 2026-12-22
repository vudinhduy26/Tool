"""BẢN THỬ CHỈ ĐỌC: xem bộ đếm 'Dùng X/130' mà Frida đọc được, để đối chiếu với số trên game.

Không rê chuột, không bấm, không gõ phím, không sửa bộ nhớ game, không mua/hủy. Chỉ gắn Frida (chỉ đọc) vào game,
ghi lại MỌI chuỗi '%d/%d' game vẽ (Túi B, Túi Đế Vương, ...), theo từng chỗ gọi (địa chỉ trong xajh.exe):
- in ra màn hình và ghi logs/dem_tui_b_<giờ>.jsonl mỗi khi số đổi, khi nguồn ngừng vẽ (túi đóng) hoặc vẽ lại;
- cứ 5 s in bảng tóm tắt: giá trị, số lần vẽ/giây, đã bao lâu chưa vẽ lại;
- dòng đầu log ghi PID, đường dẫn exe, cửa sổ game; gõ ghi chú rồi Enter (hoặc Enter trống) để ĐÁNH MỐC thời điểm
  thao tác (VD "bam huy", "dong tui") kèm số hiện tại của mọi nguồn, để đối chiếu độ trễ.

Chạy: DemTuiB_Thu.bat (quyền Admin). Dừng: Ctrl+C hoặc đóng cửa sổ; tự dừng sau --minutes phút (mặc định 15).
"""
from __future__ import annotations

import argparse
import datetime
import json
import queue
import sys
import threading
import time

from bag_counter import FRESH_MS, parse_pair
from config import APP_DIR
from tooltip_text import AGENT_SOURCE, attach_hint

TTL_MS = 10 * 60 * 1000
SUMMARY_S = 5.0
POLL_S = 0.25


def now_text() -> str:
    return datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]


def pick_game(pid_arg):
    from game_target import list_game_processes
    games = list_game_processes()
    if pid_arg:
        for game in games:
            if game.pid == pid_arg:
                return game
        print(f"Không thấy game xajh.exe có PID {pid_arg}. Game đang mở: "
              + (", ".join(g.label() for g in games) or "không có"))
        return None
    if len(games) == 1:
        return games[0]
    if not games:
        print("Không thấy cửa sổ game xajh.exe nào đang mở.")
        return None
    print("Đang mở nhiều game:")
    for game in games:
        print("  " + game.label())
    try:
        chosen = int(input("Nhập PID của game cần đọc: ").strip())
    except (ValueError, EOFError):
        return None
    return next((g for g in games if g.pid == chosen), None)


def start_marks(marks) -> None:
    """Luồng nền đọc bàn phím: mỗi Enter = một mốc (giờ lấy NGAY lúc Enter, không phải lúc ghi)."""
    def reader():
        while True:
            try:
                line = sys.stdin.readline()
            except Exception:
                return
            if not line:
                return
            marks.put((now_text(), line.strip() or "(mốc)"))
    threading.Thread(target=reader, name="danh-moc", daemon=True).start()


def describe(src: dict, now: int, total: int) -> str:
    age = now - int(src.get("last", 0))
    pair = parse_pair(src.get("out"))
    state = "đang vẽ" if age <= FRESH_MS else f"NGỪNG vẽ {age / 1000:.1f} s (cửa sổ đóng?)"
    mark = " ★ ứng viên Túi B" if pair and pair[1] == total else ""
    return f"{src.get('ra')}: {src.get('out')} | {state}{mark}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Bản thử chỉ đọc: bộ đếm 'Dùng X/130' bằng Frida.")
    parser.add_argument("--pid", type=int, default=0, help="PID game (mặc định: tự chọn nếu chỉ mở một game)")
    parser.add_argument("--minutes", type=float, default=15.0, help="Tự dừng sau chừng này phút")
    parser.add_argument("--total", type=int, default=130, help="Sức chứa Túi B để đánh dấu ứng viên (mặc định 130)")
    args = parser.parse_args()

    game = pick_game(args.pid)
    if game is None:
        return 1
    try:
        import frida
    except ImportError:
        print("Chưa cài Frida (pip install frida==17.*).")
        return 1
    logs = APP_DIR / "logs"
    logs.mkdir(exist_ok=True)
    out_path = logs / f"dem_tui_b_{datetime.datetime.now():%Y%m%d_%H%M%S}.jsonl"
    print(f"[{now_text()}] Game: {game.label()}")
    print(f"[{now_text()}] Gắn Frida (CHỈ ĐỌC, không bấm/không rê/không sửa game)...")
    try:
        session = frida.attach(game.pid)
        script = session.create_script(AGENT_SOURCE)
        script.load()
    except Exception as exc:
        print(f"Gắn Frida thất bại: {type(exc).__name__}: {exc}.{attach_hint(exc)}")
        print("Nếu báo 'unable to allocate target memory': chạy lại lần nữa (thường lần hai được) hoặc khởi động lại game.")
        return 1
    api = getattr(script, "exports_sync", None) or script.exports
    problem = api.counter_problem()
    if problem:
        print(f"Không đọc được bộ đếm: {problem}.")
        session.detach()
        return 1
    api.counter_discover(TTL_MS)
    print(f"[{now_text()}] Đang ghi mọi chuỗi '%d/%d' game vẽ. Log: {out_path}")
    print("Làm theo HUONG_DAN_DEM_TUI_B.md; mỗi bước ghi lại số trên game để đối chiếu. Ctrl+C để dừng.")
    print("ĐÁNH MỐC: gõ ghi chú ngắn (VD: bam huy, dong tui, mo tui) rồi Enter NGAY lúc thao tác; Enter trống cũng được.\n")
    marks: "queue.Queue[tuple[str, str]]" = queue.Queue()
    start_marks(marks)

    seen: dict[str, dict] = {}
    last_summary = time.monotonic()
    last_calls = None
    end = time.monotonic() + args.minutes * 60
    try:
        with out_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"t": now_text(), "event": "bat_dau", "pid": game.pid, "exe": game.exe,
                                 "hwnd": game.hwnd, "title": game.title, "total": args.total}, ensure_ascii=False) + "\n")
            fh.flush()

            def write(event: str, src: dict, now: int, extra=None):
                row = {"t": now_text(), "event": event, "ra": src.get("ra"), "addr": src.get("addr"),
                       "out": src.get("out"), "age_ms": now - int(src.get("last", 0)), "n": src.get("n"),
                       "candidate": bool(parse_pair(src.get("out")) and parse_pair(src.get("out"))[1] == args.total)}
                if extra:
                    row.update(extra)
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                fh.flush()

            while time.monotonic() < end:
                snap = api.counter_read(TTL_MS)
                now = int(snap.get("now", 0))
                while not marks.empty():
                    at, note = marks.get_nowait()
                    values = {str(s.get("ra")): s.get("out") for s in snap.get("sources") or []}
                    print(f"[{at}] MỐC '{note}': " + ", ".join(f"{k}={v}" for k, v in values.items()))
                    fh.write(json.dumps({"t": at, "event": "moc", "note": note, "pid": game.pid, "values": values},
                                        ensure_ascii=False) + "\n")
                    fh.flush()
                for src in snap.get("sources") or []:
                    key = str(src.get("addr"))
                    prev = seen.get(key)
                    fresh = now - int(src.get("last", 0)) <= FRESH_MS
                    if prev is None:
                        print(f"[{now_text()}] NGUỒN MỚI {describe(src, now, args.total)}")
                        write("nguon_moi", src, now)
                    elif prev["out"] != src.get("out"):
                        print(f"[{now_text()}] ĐỔI {src.get('ra')}: {prev['out']} → {src.get('out')}"
                              + (" ★ Túi B?" if parse_pair(src.get('out')) and parse_pair(src.get('out'))[1] == args.total else ""))
                        write("doi_so", src, now, {"before": prev["out"]})
                    elif prev["fresh"] != fresh:
                        print(f"[{now_text()}] {'VẼ LẠI' if fresh else 'NGỪNG VẼ'} {describe(src, now, args.total)}")
                        write("ve_lai" if fresh else "ngung_ve", src, now)
                    seen[key] = {"out": src.get("out"), "fresh": fresh, "n": int(src.get("n", 0)), "t": now}
                if time.monotonic() - last_summary >= SUMMARY_S:
                    calls = int(snap.get("calls", 0))
                    rate = "" if last_calls is None else f", _vswprintf {(calls - last_calls) / SUMMARY_S:.0f} lần/s"
                    last_calls = calls
                    print(f"[{now_text()}] --- Tóm tắt ({len(seen)} nguồn{rate}) ---")
                    for src in snap.get("sources") or []:
                        print("    " + describe(src, now, args.total))
                    fh.write(json.dumps({"t": now_text(), "event": "tom_tat", "calls": calls,
                                         "sources": [{k: s.get(k) for k in ("ra", "out", "n", "last", "changed")}
                                                     for s in snap.get("sources") or []], "now": now},
                                        ensure_ascii=False) + "\n")
                    last_summary = time.monotonic()
                time.sleep(POLL_S)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            api.counter_stop()
        except Exception:
            pass
        try:
            script.unload()
            session.detach()
        except Exception:
            pass
    print(f"\n[{now_text()}] Đã gỡ Frida khỏi game. Log: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
