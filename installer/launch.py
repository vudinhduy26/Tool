import os
import sys
from pathlib import Path

test = sys.argv[1:] == ["--self-test"]
data = Path(os.environ["LOCALAPPDATA"]) / ("TNGHOfflineTest" if test else "TNGHOfflineData")
data.mkdir(parents=True, exist_ok=True)
os.chdir(data)
if sys.stdout is None:
    sys.stdout = sys.stderr = open(os.devnull, "w")

import app
from rapidocr.utils.download_file import DownloadFile
from virtual_hover import frida_problem

def missing_model(*args, **kwargs):
    raise RuntimeError("Thiếu dữ liệu OCR. Hãy cài lại TNGH Offline.")


DownloadFile._make_http_request = staticmethod(missing_model)
app.enable_dpi_awareness()
app._setup_crash_logging()
root = app.tk.Tk()
if test:
    import socket
    import traceback

    def offline(*args):
        raise RuntimeError("Unexpected network access")

    socket.socket.connect = offline
    app.AutoTayLuyenApp._start_hotkey_listener = lambda self: None
    app.AutoTayLuyenApp._warmup_ocr_async = lambda self: None

app.ttk.Label(root, text=frida_problem(), foreground="#9f3300").pack()
ui = app.AutoTayLuyenApp(root)
if test:
    with open("test.txt", "w", encoding="utf8") as report:
        try:
            from PIL import Image, ImageDraw, ImageFont
            import winrt.windows.graphics.capture.interop
            import winrt.windows.graphics.directx.direct3d11.interop
            import json
            book = next(w for w in root.winfo_children() if isinstance(w, app.ttk.Notebook))
            assert len(book.tabs()) == 3
            for tab in book.tabs():
                book.select(tab)
                root.update()
                print(book.tab(tab, "text"), file=report)
            ui._save_weapon_config()
            json.loads(Path("config.json").read_text(encoding="utf8"))
            assert json.loads((Path(__file__).parent / "weapon_skills.json").read_text(encoding="utf8"))
            ui.ocr.ensure_loaded()
            img = Image.new("RGB", (400, 90), "white")
            ImageDraw.Draw(img).text((15, 10), "TEST 123", font=ImageFont.truetype("arial.ttf", 46), fill="black")
            result = ui.ocr._engine(img)
            print(result.txts, file=report)
            assert "123" in " ".join(result.txts)
            print("PASS", file=report)
        except Exception:
            traceback.print_exc(file=report)
    root.destroy()
else:
    root.mainloop()
