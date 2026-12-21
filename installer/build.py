"""Run from repository root in a dedicated x64 virtual environment."""
import hashlib
import importlib.metadata as md
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request

assert sys.prefix != sys.base_prefix and sys.maxsize > 2**32
work = Path(".build").resolve()
stage = work / "stage"
stage.mkdir(exist_ok=True)
for name in "app app_logger bag_config bag_cursorless bag_filter_tab bag_tooltip config game_target matcher ocr_engine screen_selector tu_linh_tab ui_layout weapon_scan weapon_skill_catalog wgc_capture win_input".split():
    src = Path(name + ".py")
    code = src.read_text(encoding="utf8")
    if name in ("config", "game_target", "win_input"):
        old = "Path(__file__).resolve().parent"
        assert code.count(old) == 1
        code = code.replace(old, "Path.cwd()")
    (stage / src).write_text(code, encoding="utf8")
shutil.copy("installer/unavailable.py", stage / "virtual_hover.py")
shutil.copy("installer/launch.py", stage)
shutil.copy("weapon_skills.json", stage)
models = Path(sys.prefix) / "Lib/site-packages/rapidocr/models"
for key, digest in {
    "PP-OCRv4/det/ch_PP-OCRv4_det_mobile.onnx": "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
    "PP-OCRv5/rec/latin_PP-OCRv5_rec_mobile.onnx": "b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a",
}.items():
    dest = models / Path(key).name
    if not dest.exists():
        urllib.request.urlretrieve("https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/" + key, dest)
    if hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
        raise ValueError(dest)

licenses = stage / "licenses"
licenses.mkdir(exist_ok=True)
shutil.copy(Path(sys.base_prefix) / "LICENSE.txt", licenses / "python.txt")
for dist in md.distributions():
    for file in dist.files or []:
        if file.name.lower().startswith(("license", "copying", "notice")) and file.suffix != ".pyc":
            shutil.copy(dist.locate_file(file), licenses / (dist.name + "-" + file.name))
os.chdir(stage)
subprocess.run([sys.executable, "-I", "-m", "PyInstaller", "--noconfirm", "--windowed",
                "--name", "TNGHOffline", "--exclude-module", "frida",
                "--collect-all", "rapidocr", "--collect-submodules", "winrt",
                "--hidden-import", "pynput.keyboard._win32", "--hidden-import", "pynput.mouse._win32",
                "--add-data", "weapon_skills.json;.", "--add-data", "licenses;licenses",
                "launch.py"], check=True)
