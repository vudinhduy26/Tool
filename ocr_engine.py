from __future__ import annotations

import os
import threading
import time
from typing import List, Optional, Tuple

import mss
import numpy as np
from PIL import Image, ImageEnhance, ImageOps
from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

from win_input import capture_window_screen_region, is_valid_window


class VietnameseOCREngine:
    """Bộ đọc chữ tối ưu cho giao diện game tiếng Việt (RapidOCR PP-OCRv5 Latin ONNX)."""

    def __init__(self) -> None:
        self._engine: RapidOCR | None = None
        self._lock = threading.Lock()

    def ensure_loaded(self) -> None:
        if self._engine is not None:
            return
        with self._lock:
            if self._engine is None:
                self._engine = RapidOCR(
                    params={
                        "Det.ocr_version": OCRVersion.PPOCRV4,
                        "Det.model_type": ModelType.MOBILE,
                        "Det.limit_side_len": 512,
                        "Rec.ocr_version": OCRVersion.PPOCRV5,
                        "Rec.lang_type": LangRec.LATIN,
                        "Rec.model_type": ModelType.MOBILE,
                        "Rec.rec_batch_num": 16,
                        "Global.use_cls": False,
                        "EngineConfig.onnxruntime.intra_op_num_threads": min(4, max(1, (os.cpu_count() or 2))),
                        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                    }
                )

    @staticmethod
    def capture_region(region: Tuple[int, int, int, int]) -> Image.Image:
        x, y, w, h = region
        monitor = {"left": int(x), "top": int(y), "width": int(w), "height": int(h)}
        with mss.mss() as sct:
            raw = sct.grab(monitor)
            return Image.frombytes("RGB", raw.size, raw.rgb)

    @staticmethod
    def preprocess(img: Image.Image, upscale: float = 2.5, invert: bool = False) -> Image.Image:
        out = img.convert("RGB")
        if invert:
            # Lấy kênh màu sáng nhất (R/G/B) rồi đảo màu -> chữ xanh lá/xanh dương/tím trên nền đen thành chữ ĐEN trên nền TRẮNG cực nét
            arr = np.array(out)
            max_ch = np.max(arr, axis=2)
            out = Image.fromarray((255 - max_ch).astype(np.uint8)).convert("RGB")
        if upscale and upscale > 1.01:
            new_w = max(1, int(round(out.width * upscale)))
            new_h = max(1, int(round(out.height * upscale)))
            out = out.resize((new_w, new_h), Image.Resampling.BILINEAR)
        return out

    def recognize_single_line(
        self, img: Image.Image, upscale: float, invert: bool, min_confidence: float
    ) -> list[str]:
        """Skip detection on an already segmented line without changing shared OCR flags."""
        self.ensure_loaded()
        recognize = getattr(self._engine, "recognize_txt", None)
        if recognize is None:
            return []
        proc = self.preprocess(img, upscale, invert)
        try:
            result = recognize([np.asarray(proc)])
        except Exception:
            # RapidOCR can raise on empty text. The caller retries with detection.
            return []
        if (not result.txts or len(result.txts) != 1 or result.scores is None
                or len(result.scores) != 1 or not result.scores[0] >= min_confidence):
            return []
        return [result.txts[0].strip()]

    def recognize_image(
        self,
        img: Image.Image,
        upscale: float = 2.5,
        invert: bool = False,
        *,
        min_confidence: Optional[float] = None,
    ) -> Tuple[List[str], Image.Image, float]:
        """
        Trả về (danh_sach_dong, anh_da_xu_ly, thoi_gian_giay).
        Các hộp chữ nằm trên cùng 1 hàng ngang sẽ tự động ghép thành 1 dòng thuộc tính.
        """
        self.ensure_loaded()
        assert self._engine is not None

        t0 = time.perf_counter()
        proc = self.preprocess(img, upscale=upscale, invert=invert)
        res = self._engine(np.array(proc))
        elapsed = time.perf_counter() - t0

        if res is None or not res.txts:
            return [], proc, elapsed
        if min_confidence is not None:
            scores = res.scores
            if scores is None or len(scores) != len(res.txts) or any(
                not score >= min_confidence for score in scores
            ):
                return [], proc, elapsed

        items = []
        boxes = res.boxes if res.boxes is not None else []
        for idx, txt in enumerate(res.txts):
            text = str(txt).strip()
            if not text:
                continue
            if idx < len(boxes):
                box = boxes[idx]
                ys = [float(p[1]) for p in box]
                xs = [float(p[0]) for p in box]
                y_center = (min(ys) + max(ys)) / 2.0
                x_left = min(xs)
                height = max(1.0, max(ys) - min(ys))
            else:
                y_center = float(idx * 20)
                x_left = 0.0
                height = 20.0
            items.append((y_center, x_left, height, text))

        if not items:
            return [], proc, elapsed

        # Sắp xếp từ trên xuống dưới, gom các mảnh cùng 1 hàng ngang
        items.sort(key=lambda it: it[0])
        rows: List[List[Tuple[float, float, float, str]]] = []
        for item in items:
            y_c, _x_l, h, _txt = item
            placed = False
            for row in rows:
                avg_y = sum(r[0] for r in row) / len(row)
                avg_h = sum(r[2] for r in row) / len(row)
                if abs(y_c - avg_y) <= max(10.0, avg_h * 0.58):
                    row.append(item)
                    placed = True
                    break
            if not placed:
                rows.append([item])

        rows.sort(key=lambda r: sum(x[0] for x in r) / len(r))
        lines: List[str] = []
        for row in rows:
            row.sort(key=lambda x: x[1])
            lines.append(" ".join(x[3] for x in row))

        return lines, proc, elapsed

    def scan_region(
        self,
        region: Tuple[int, int, int, int],
        upscale: float = 2.5,
        invert: bool = False,
        hwnd: Optional[int] = None,
        use_background_capture: bool = False,
    ) -> Tuple[List[str], Image.Image, Image.Image, float]:
        raw: Optional[Image.Image] = None
        if use_background_capture and is_valid_window(hwnd):
            raw = capture_window_screen_region(int(hwnd), region)
        if raw is None:
            raw = self.capture_region(region)
        lines, proc, elapsed = self.recognize_image(raw, upscale=upscale, invert=invert)
        return lines, raw, proc, elapsed
