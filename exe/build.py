"""Dựng bản EXE onedir. Chạy từ gốc repo bằng python của venv build (xem build_exe.ps1)."""
import hashlib
import importlib.metadata as md
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))  # Chạy bằng python -I.
from kiem_dll import check as check_dlls  # noqa: E402

assert sys.prefix != sys.base_prefix and sys.maxsize > 2**32, "Cần venv Python 64-bit"
import frida  # noqa: F401  bản EXE bắt buộc có Frida

ROOT = Path.cwd()
assert (ROOT / "app.py").exists(), "Chạy từ gốc repo"
NAME = "TNGH-Tool"
WORK = ROOT / ".build-exe"
DIST = WORK / "dist" / NAME
INTERNAL = DIST / "_internal"
sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip() or "local"

models = Path(sys.prefix) / "Lib/site-packages/rapidocr/models"
MODELS = {
    "PP-OCRv4/det/ch_PP-OCRv4_det_mobile.onnx": "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
    "PP-OCRv5/rec/latin_PP-OCRv5_rec_mobile.onnx": "b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a",
}
for key, digest in MODELS.items():
    dest = models / Path(key).name
    if not dest.exists():
        urllib.request.urlretrieve("https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/" + key, dest)
    if hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
        raise ValueError(f"Sai SHA256 {dest}")

stage = WORK / "stage"
shutil.rmtree(stage, ignore_errors=True)
(stage / "licenses").mkdir(parents=True)
shutil.copytree(ROOT / "templates", stage / "defaults" / "templates")
shutil.copy(Path(sys.base_prefix) / "LICENSE.txt", stage / "licenses" / "python.txt")
for dist in md.distributions():
    for file in dist.files or []:
        if file.name.lower().startswith(("license", "copying", "notice")) and file.suffix != ".pyc":
            shutil.copy(dist.locate_file(file), stage / "licenses" / (dist.name + "-" + file.name))

shutil.rmtree(DIST, ignore_errors=True)
for name in ("TNGH-Tool", "TNGH-Thu"):
    shutil.rmtree(WORK / f"work-{name}", ignore_errors=True)
    (WORK / f"work-{name}").mkdir()
# TNGH-Thu là cùng chương trình nhưng có cửa sổ lệnh, để chạy thử có giới hạn (thu_that.py) và dừng được bằng Ctrl+C.
TRIAL = "TNGH-Thu"
shutil.rmtree(WORK / "dist" / TRIAL, ignore_errors=True)
builds = [subprocess.Popen([sys.executable, "-I", "-m", "PyInstaller", "--noconfirm", window,
                "--name", name, "--paths", str(ROOT),
                "--workpath", str(WORK / f"work-{name}"), "--distpath", str(WORK / "dist"),
                "--specpath", str(WORK / f"work-{name}"),
                "--collect-all", "frida", "--collect-all", "rapidocr", "--collect-submodules", "winrt",
                "--hidden-import", "pynput.keyboard._win32", "--hidden-import", "pynput.mouse._win32",
                "--exclude-module", "tests",
                "--add-data", f"{ROOT / 'weapon_skills.json'};.",
                "--add-data", f"{ROOT / 'item_addons.json'};.",
                "--add-data", f"{stage / 'defaults'};defaults", "--add-data", f"{stage / 'licenses'};licenses",
                str(ROOT / "exe" / "launch.py")]) for name, window in ((NAME, "--windowed"), (TRIAL, "--console"))]
if any([build.wait() for build in builds]):
    raise SystemExit("PyInstaller báo lỗi")
other = WORK / "dist" / TRIAL
files = [{p.relative_to(d) for p in d.rglob("*")} for d in (INTERNAL, other / "_internal")]
if files[0] != files[1]:
    raise SystemExit(f"Hai bản dựng khác nhau: {files[0] ^ files[1]}")
shutil.copy(other / f"{TRIAL}.exe", DIST)

# Máy đích có thể thiếu Visual C++ Redistributable mà ONNX Runtime/OpenCV cần.
crt = sorted(Path("C:/Program Files (x86)/Microsoft Visual Studio/2022").glob("*/VC/Redist/MSVC/*/x64/Microsoft.VC143.CRT"))
if not crt:
    raise SystemExit("Thiếu Visual Studio 2022 x64 redistributable (Microsoft.VC143.CRT)")
for dll in crt[-1].glob("*.dll"):
    if not (INTERNAL / dll.name).exists():
        shutil.copy(dll, INTERNAL)

check_dlls(DIST)

for name in ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx", "ch_PP-OCRv5_det_mobile.onnx"):
    (INTERNAL / "rapidocr" / "models" / name).unlink(missing_ok=True)
for key in MODELS:
    assert (INTERNAL / "rapidocr" / "models" / Path(key).name).exists(), key

# Cấu hình mặc định để tham khảo; app tự tạo config.json... cạnh exe khi lưu lần đầu.
defaults = DIST / "cau_hinh_mac_dinh"
defaults.mkdir()
for name in ("config.example.json", "bag_config.example.json", "window_layout.example.json"):
    shutil.copy(ROOT / name, defaults / name)
for name in ("HUONG_DAN_SU_DUNG.md",):
    shutil.copy(ROOT / name, DIST / name)
for name in ("DOC_TRUOC.txt", "ChayDoOPT.bat", "ChayDoOPT.ps1"):
    shutil.copy(ROOT / "exe" / name, DIST / name)

# Không đưa cấu hình, log hay ảnh cá nhân của máy build vào gói.
blocked = [p for p in DIST.rglob("*") if p.is_file() and (
    p.suffix == ".log" or p.name in ("config.json", "bag_config.json", "tu_linh_config.json",
                                     "game_target.json", "window_layout.json", "crash.log")
    or "matches" in p.parts or "logs" in p.relative_to(DIST).parts[:1])]
if blocked:
    raise SystemExit(f"File không được có trong gói: {blocked}")

archive = WORK / f"{NAME}-{sha}.zip"
archive.unlink(missing_ok=True)
with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
    for p in sorted(DIST.rglob("*")):
        z.write(p, Path(NAME) / p.relative_to(DIST))
print(archive, round(archive.stat().st_size / 2**20, 1), "MB")
