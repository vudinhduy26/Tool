"""Lưu log của tool ra file trong thư mục logs/ (mỗi ngày một file, tự xoá file cũ)."""
from __future__ import annotations

import datetime
import threading
from pathlib import Path

from config import APP_DIR

LOGS_DIR = APP_DIR / "logs"
KEEP_DAYS = 14

_lock = threading.Lock()
_cleaned = False


def _cleanup_old() -> None:
    global _cleaned
    if _cleaned:
        return
    _cleaned = True
    try:
        limit = datetime.datetime.now().timestamp() - KEEP_DAYS * 86400
        for p in LOGS_DIR.glob("*.log"):
            if p.stat().st_mtime < limit:
                p.unlink(missing_ok=True)
    except Exception:
        pass


def write_log(source: str, msg: str) -> None:
    """source: 'bag' | 'tuLinh' | 'main'... Không bao giờ ném lỗi ra ngoài."""
    try:
        now = datetime.datetime.now()
        with _lock:
            LOGS_DIR.mkdir(parents=True, exist_ok=True)
            _cleanup_old()
            path = LOGS_DIR / f"{now:%Y-%m-%d}.log"
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(f"[{now:%H:%M:%S}] [{source}] {msg}\n")
    except Exception:
        pass
