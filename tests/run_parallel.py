"""Chạy toàn bộ test, mỗi file test một tiến trình, nhiều tiến trình cùng lúc.

    python tests/run_parallel.py [số tiến trình] [tên module ...]
"""
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = {**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": os.pathsep.join((str(HERE.parent), str(HERE)))}


def run(target):
    start = time.perf_counter()
    done = subprocess.run([sys.executable, "-m", "unittest", target], cwd=HERE.parent, env=ENV,
                          stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace")
    count = re.search(r"^Ran (\d+) test", done.stderr, re.M)
    return target, done.returncode, int(count[1]) if count else 0, time.perf_counter() - start, done.stderr


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    workers = int(args.pop(0)) if args and args[0].isdigit() else max(2, (os.cpu_count() or 4) // 2)
    files = sorted(HERE.glob("test_*.py"), key=lambda p: -p.stat().st_size)  # File lớn chạy trước.
    targets = args or [p.stem for p in files]
    start = time.perf_counter()
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(run, targets))
    failed = [r for r in results if r[1]]
    for target, _code, _count, _took, text in failed:
        print(f"==== {target}\n{text}")
    print(f"{sum(r[2] for r in results)} test, {len(targets)} file, {workers} tiến trình, "
          f"{time.perf_counter() - start:.0f} s, hỏng: {[r[0] for r in failed] or 'không'}")
    for target, _code, _count, took, _text in sorted(results, key=lambda r: -r[3])[:3]:
        print(f"  lâu nhất: {target} {took:.1f} s")
    return bool(failed)


if __name__ == "__main__":
    sys.exit(main())
