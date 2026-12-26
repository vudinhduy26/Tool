"""Bước dựng: mọi DLL mà gói cần phải nằm trong gói hoặc có sẵn trên Windows 10 sạch.

Máy dựng thường đã cài Visual C++, nên gói thiếu DLL vẫn chạy ở đây mà không mở được trên máy khác.
Chạy riêng: python exe/kiem_dll.py <thư mục TNGH-Tool>
"""
import sys
from pathlib import Path

# DLL thuộc Windows 10 64-bit sạch. Chỉ thêm tên khi chắc nó đi kèm Windows, không phải do phần mềm khác cài vào System32.
# mf, mfplat, mfreadwrite (cv2 cần) không có trên Windows bản N; launch.py chỉ cách cài thêm.
WINDOWS = frozenset(f"{name}.dll" for name in """
advapi32 avicap32 bcrypt comctl32 comdlg32 crypt32 d3d11 dbghelp dnsapi dxgi gdi32 imm32 iphlpapi kernel32 mf mfplat
mfreadwrite msimg32 msvcrt ncrypt netapi32 ntdll ntdsapi ole32 oleaut32 pdh powrprof propsys psapi rpcrt4 secur32 setupapi
shell32 shlwapi user32 userenv version winmm ws2_32
""".split())


def imports(path: Path) -> set[str]:
    import pefile  # Đi kèm PyInstaller.

    with pefile.PE(str(path), fast_load=True) as pe:
        pe.parse_data_directories([pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                                   pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"]])
        return {entry.dll.decode().lower() for kind in ("DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT")
                for entry in getattr(pe, kind, ())}


def missing(dist: Path, read=imports) -> dict[str, list[str]]:
    """{DLL thiếu: [file cần nó]}. DLL trong gói chỉ tính khi nằm ở nơi Windows sẽ tìm khi nạp file đó."""
    files = [p for p in dist.rglob("*") if p.suffix.lower() in (".dll", ".pyd", ".exe")]
    # PyInstaller thêm _internal; numpy, shapely thêm thư mục .libs của mình; pywin32 nạp sẵn pywin32_system32.
    shared = {p.name.lower() for p in files if p.parent == dist / "_internal"
              or p.parent.name.lower().endswith(".libs") or p.parent.name == "pywin32_system32"}
    beside: dict[Path, set[str]] = {}
    for p in files:
        beside.setdefault(p.parent, set()).add(p.name.lower())
    lost: dict[str, list[str]] = {}
    for p in files:
        for name in read(p):
            if (name not in WINDOWS and not name.startswith(("api-ms-win-", "ext-ms-"))
                    and name not in shared and name not in beside[p.parent]):
                lost.setdefault(name, []).append(p.relative_to(dist).as_posix())
    return lost


def check(dist: Path) -> None:
    lost = missing(dist)
    if lost:
        raise SystemExit("Gói thiếu DLL, máy khác sẽ không mở được tool:\n" + "\n".join(
            f"  {name}: {', '.join(sorted(users))} cần" for name, users in sorted(lost.items())))


if __name__ == "__main__":
    check(Path(sys.argv[1]))
    print("Đủ DLL")
