"""Điểm vào của bản EXE (PyInstaller onedir). Giữ nguyên Frida và mọi chế độ chuột của app.py."""
import ctypes
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

SELF_TEST = "--self-test" in sys.argv[1:]
COMPARE = "--do-bo-nho" in sys.argv[1:]  # Chỉ đọc: đối chiếu bộ nhớ với kết quả rê; xem do_bo_nho.py.
CHECK_READ = COMPARE or "--kiem-tra-doc" in sys.argv[1:]  # Chỉ đọc, cho một PID; xem kiem_tra_doc.py.
# Chạy thử có giới hạn, bấm thật trên nhân vật của chủ (thu_that.py). Chỉ TNGH-Thu.exe làm được, và tệp đó không có trong
# gói gửi máy khác.
FROZEN = getattr(sys, "frozen", False)
TRIAL = Path(sys.executable).stem == "TNGH-Thu" if FROZEN else "--thu" in sys.argv[1:]
if FROZEN and not TRIAL and "--thu" in sys.argv[1:]:
    sys.exit("Bản này không có lệnh chạy thử thật.")
BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))

if sys.stdout is None:
    sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _elevate() -> None:
    """Chạy lại bằng quyền Admin như ChayTool.bat để Frida gắn được vào game chạy quyền Admin."""
    if SELF_TEST or CHECK_READ or TRIAL or "--no-admin" in sys.argv[1:] or ctypes.windll.shell32.IsUserAnAdmin():
        return
    args = subprocess.list2cmdline(sys.argv[1:])
    if ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, args, str(Path(sys.executable).parent), 1) > 32:
        sys.exit(0)
    # Người dùng từ chối UAC: vẫn mở tool, Frida sẽ tự báo lỗi nếu không gắn được game.


def _broken_message(exc: Exception) -> str:
    while isinstance(cause := exc.__cause__ or exc.__context__, (ImportError, OSError)):
        exc = cause  # numpy bọc lỗi gốc trong một bài hướng dẫn dài bằng tiếng Anh.
    detail = (str(exc).strip().splitlines() or [""])[0][:200]
    part = getattr(exc, "name", None) or detail
    text = (f"TNGH-Tool chưa mở được vì thiếu một phần của chương trình.\n\nPhần bị thiếu: {part}\n\nCách xử lý:\n"
            "1. Giải nén lại cả file ZIP ra một thư mục mới, rồi mở TNGH-Tool.exe trong thư mục đó. "
            "Đừng mở tool ngay trong file ZIP, đừng chỉ chép riêng file TNGH-Tool.exe.\n"
            "2. Nếu phần mềm diệt virus báo đã xóa file của tool, hãy khôi phục file đó.\n")
    if part.startswith("cv2"):
        text += "3. Nếu máy dùng Windows bản N: vào Cài đặt > Ứng dụng > Tính năng tùy chọn, thêm \"Media Feature Pack\".\n"
    return text + f"\nVẫn không được thì chụp cửa sổ này gửi lại.\nChi tiết: {detail}"


@contextmanager
def _startup_imports():
    """Thiếu DLL hay file trong gói thì báo bằng tiếng Việt thay cho bảng lỗi kỹ thuật."""
    try:
        yield
    except (ImportError, OSError) as exc:
        quiet = SELF_TEST or CHECK_READ or TRIAL  # Có người chạy lệnh đọc lỗi gốc, không ai bấm hộp thông báo.
        if quiet or not isinstance(exc, ImportError) and getattr(exc, "winerror", None) not in (126, 127, 193):
            raise
        ctypes.windll.user32.MessageBoxW(None, _broken_message(exc), "TNGH-Tool chưa mở được", 0x10 | 0x10000)
        sys.exit(1)


def _outside_runtimes() -> list:
    """Thư viện Visual C++ mà tiến trình đang lấy từ ngoài gói; máy sạch không có các file này."""
    import win32api
    import win32process

    handle = win32api.GetCurrentProcess()
    paths = [Path(win32process.GetModuleFileNameEx(handle, m)) for m in win32process.EnumProcessModules(handle)]
    return sorted(str(p) for p in paths if p.name.lower().startswith(
        ("mfc1", "msvcp1", "vcruntime", "concrt", "vccorlib", "vcomp")) and not p.is_relative_to(BUNDLE))


def _install_defaults(app_dir: Path) -> None:
    """Chép ảnh mẫu lần đầu; không bao giờ ghi đè file người dùng đã có cạnh exe."""
    src = BUNDLE / "defaults" / "templates"
    dest = app_dir / "templates"
    dest.mkdir(exist_ok=True)
    for f in src.glob("*.png"):
        if not (dest / f.name).exists():
            shutil.copy2(f, dest / f.name)


def _block_model_download() -> None:
    from rapidocr.utils.download_file import DownloadFile

    def missing_model(*args, **kwargs):
        raise RuntimeError("Thiếu mô hình OCR trong _internal. Hãy giải nén lại bản EXE.")

    DownloadFile._make_http_request = staticmethod(missing_model)


def _self_test(app, root, ui, report) -> None:
    import json
    import socket

    from PIL import Image, ImageDraw, ImageFont

    def offline(*args):
        raise RuntimeError("Unexpected network access")

    socket.socket.connect = offline
    exe_dir = Path(sys.executable).resolve().parent
    print("exe", sys.executable, file=report)
    print("APP_DIR", app.APP_DIR, file=report)
    assert app.APP_DIR == exe_dir and Path.cwd() == exe_dir

    import frida
    import virtual_hover
    print("frida", frida.__version__, file=report)
    assert virtual_hover.frida_problem() == "", virtual_hover.frida_problem()
    assert virtual_hover.load_frida() is frida
    # Gắn thử Frida vào ping.exe 32-bit (game cũng 32-bit), không đụng tới game.
    ping = subprocess.Popen([os.path.expandvars(r"%SystemRoot%\SysWOW64\PING.EXE"), "-n", "30", "127.0.0.1"],
                            creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        session = frida.attach(ping.pid)
        got = []
        script = session.create_script("send(Process.arch)")
        script.on("message", lambda message, data: got.append(message))
        script.load()
        for _ in range(50):
            if got:
                break
            time.sleep(0.1)
        session.detach()
        print("frida attach", got, file=report)
        assert got and got[0].get("payload") == "ia32", got
    finally:
        ping.kill()

    import winrt.windows.graphics.capture.interop  # noqa: F401
    import winrt.windows.graphics.directx.direct3d11.interop  # noqa: F401
    import wgc_capture  # noqa: F401
    print("winrt ok", file=report)

    book = next(w for w in root.winfo_children() if isinstance(w, app.ttk.Notebook))
    assert len(book.tabs()) == 3
    for tab in book.tabs():
        book.select(tab)
        root.update()
        print("tab", book.tab(tab, "text"), file=report)

    ui._save_weapon_config()
    assert json.loads((exe_dir / "config.json").read_text(encoding="utf-8"))
    assert (exe_dir / "templates" / "bag_title.png").exists()
    import weapon_skill_catalog
    assert weapon_skill_catalog.CATALOG_PATH.exists()

    ui.ocr.ensure_loaded()
    img = Image.new("RGB", (420, 90), "white")
    ImageDraw.Draw(img).text((15, 10), "TEST 123", font=ImageFont.truetype("arial.ttf", 46), fill="black")
    result = ui.ocr._engine(img)
    print("ocr", result.txts, file=report)
    assert "123" in " ".join(result.txts)
    print("Visual C++ ngoài gói", _outside_runtimes(), file=report)
    print("PASS", file=report)


def main() -> None:
    _elevate()
    if (CHECK_READ or TRIAL) and not getattr(sys, "frozen", False):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    if TRIAL and not SELF_TEST:
        for stream in (sys.stdout, sys.stderr):
            stream.reconfigure(encoding="utf-8", errors="replace")
        import thu_that
        trial = thu_that.parse_args(sys.argv[1:])
        for name in ("TNGH_SCAN_ONLY", "TNGH_NO_BUY"):  # Xem trước thì khóa cả hai ngay từ lúc nạp app.
            os.environ[name] = "0" if trial.real else "1"
        os.environ["TNGH_NO_BUY"] = "1" if trial.part == "vu-khi" or trial.resume else os.environ["TNGH_NO_BUY"]
    if CHECK_READ:
        os.environ["TNGH_SCAN_ONLY"] = os.environ["TNGH_NO_BUY"] = "1"  # Trước khi nạp app.
        import kiem_tra_doc
        try:
            pid = kiem_tra_doc.pid_argument(sys.argv[1:], "--do-bo-nho" if COMPARE else kiem_tra_doc.FLAG)
        except ValueError as exc:
            sys.exit(str(exc))
    with _startup_imports():
        import app

    os.chdir(app.APP_DIR)
    _install_defaults(app.APP_DIR)
    _block_model_download()
    app._setup_crash_logging()
    app.enable_dpi_awareness()
    if CHECK_READ or TRIAL and not SELF_TEST:
        if COMPARE and not TRIAL:
            import do_bo_nho
            code = kiem_tra_doc.run(app, pid, only=do_bo_nho.check, folder="DoBoNho", total=do_bo_nho.TOTAL_S,
                                    hard=do_bo_nho.HARD_S)
        else:
            code = thu_that.run(app, trial) if TRIAL else kiem_tra_doc.run(app, pid)
        sys.stdout.flush()
        os._exit(code)  # Luồng nền còn lại không được giữ tiến trình.
    if SELF_TEST:
        app.AutoTayLuyenApp._start_hotkey_listener = lambda self: None
        app.AutoTayLuyenApp._warmup_ocr_async = lambda self: None
    root = app.tk.Tk()
    ui = app.AutoTayLuyenApp(root)
    if not SELF_TEST:
        root.mainloop()
        return
    import traceback
    with open(app.APP_DIR / "self_test.txt", "w", encoding="utf-8") as report:
        try:
            _self_test(app, root, ui, report)
        except BaseException:
            traceback.print_exc(file=report)
    root.destroy()


if __name__ == "__main__":
    main()
