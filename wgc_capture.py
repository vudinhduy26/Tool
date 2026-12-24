from __future__ import annotations

import ctypes
import sys
import time
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from dataclasses import dataclass
from threading import Event

import win32gui
import win32process
from PIL import Image

from app_logger import write_log
from dpi_scale import describe_game_dpi
from win_input import get_client_screen_rect, get_window_info


Rect = tuple[int, int, int, int]
FRAME_TIMEOUT = 0.85
MAX_FRAME_AGE_NS = 500_000_000
POLL_INTERVAL = 0.015
MAX_POOL_RESIZES = 2
CAPTURE_ATTEMPTS = 3
# DWM tính khung cửa sổ bằng số thực rồi làm tròn từng mép, WGC làm tròn cả chiều dài: hai số có thể lệch 1 px khi Scale lẻ.
FRAME_TOLERANCE = 1


class WgcCaptureError(ValueError):
    pass


class _Transient(WgcCaptureError):
    """Có thể tự hết ở khung hình sau hoặc sau khi tạo lại bộ đệm."""


class _FrameMismatch(_Transient):
    """Khung hình không phải của khung cửa sổ đang đo."""


class _FrameSizeChanged(_Transient):
    """Bộ đệm nhỏ hơn khung hình hiện tại nên ảnh bị cắt; cần tạo lại bộ đệm."""


class WindowGeometryChanged(WgcCaptureError):
    """Cửa sổ game vẫn mở nhưng đã đổi vị trí, kích thước hoặc màn hình (DPI)."""


@dataclass(frozen=True)
class WindowGeometry:
    identity: tuple[int, int]
    client: Rect
    dwm: Rect
    window: Rect


def _xywh(edges) -> Rect:
    return edges.left, edges.top, edges.right - edges.left, edges.bottom - edges.top


def _geometry(hwnd: int) -> WindowGeometry:
    if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
        raise WgcCaptureError(f"WGC: cửa sổ HWND={hwnd} đã đóng, bị ẩn hoặc đang thu nhỏ.")
    thread_id, process_id = win32process.GetWindowThreadProcessId(hwnd)
    try:
        info = get_window_info(hwnd)
    except OSError as exc:
        raise WgcCaptureError(f"WGC: không đo được khung client vật lý của HWND={hwnd}.") from exc
    client = _xywh(info.rcClient)
    bounds = wintypes.RECT()
    dwm_get_attribute = ctypes.windll.dwmapi.DwmGetWindowAttribute
    dwm_get_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
    hr = dwm_get_attribute(hwnd, 9, ctypes.byref(bounds), ctypes.sizeof(bounds))  # DWMWA_EXTENDED_FRAME_BOUNDS
    if hr != 0 or min(client[2:]) <= 0:
        raise WgcCaptureError(f"WGC: không đo được khung client vật lý của HWND={hwnd}.")
    return WindowGeometry((thread_id, process_id), client, _xywh(bounds), _xywh(info.rcWindow))


def _matches_client(hwnd: int, expected: Rect, physical: Rect) -> bool:
    if expected == physical:
        return True
    # GetClientRect can round the extent on DPI-virtualized windows. Keep the
    # measured physical origin and crop in screen pixels without stretching.
    return (expected[:2] == physical[:2] and abs(expected[2] - physical[2]) <= 1
            and abs(expected[3] - physical[3]) <= 1 and expected == get_client_screen_rect(hwnd))


def _crop_box(geometry: WindowGeometry, size: tuple[int, int], bounds: Rect) -> Rect:
    # WGC normally excludes the invisible resize borders; GetWindowRect includes them. The frame belongs to the closer
    # one. Its top-left corner stays the origin; a 1 px difference only trims the right and bottom edges.
    def gap(rect):
        return max(abs(rect[2] - size[0]), abs(rect[3] - size[1]))

    measured = min((geometry.dwm, geometry.window), key=gap)
    if gap(measured) > FRAME_TOLERANCE:
        raise _FrameMismatch(f"WGC: kích thước frame {size} không khớp khung cửa sổ "
                              f"(DWM {geometry.dwm}, GetWindowRect {geometry.window}, client {geometry.client}).")
    cx, cy, cw, ch = geometry.client
    frame = fx, fy, fw, fh = (*measured[:2], *size)
    slack = 1 + gap(measured)
    x, y, w, h = bounds
    # Cửa sổ không nhận DPI: Windows làm tròn lên client vật lý (729 x 1,5 = 1093,5 -> 1094) nên khi phóng to client
    # dài hơn khung ảnh đúng 1 px (23/12 14:26). Chỉ co mép phải, mép dưới lại 1 px đó; lệch hơn vẫn là lỗi.
    right, bottom = min(cx + cw, fx + fw), min(cy + ch, fy + fh)
    if not (fx <= cx < right and fy <= cy < bottom and cx + cw - right <= slack and cy + ch - bottom <= slack
            and cx <= x < x + w <= cx + cw and cy <= y < y + h <= cy + ch and x < right and y < bottom):
        raise WgcCaptureError(f"WGC: vùng yêu cầu {bounds} nằm ngoài client {geometry.client} hoặc khung ảnh {frame}.")
    return x - fx, y - fy, min(x + w, right) - fx, min(y + h, bottom) - fy


def _usable_frame(timestamp: int, newer_than: int, now: int) -> bool:
    return newer_than < timestamp <= now and now - timestamp <= MAX_FRAME_AGE_NS


class WgcWindowCapture:
    def __init__(self, hwnd, geometry, closed, pool, software_bitmap, buffer_type, async_started,
                 resize_pool=None, pool_size=None, offset=(0, 0)):
        self.hwnd = hwnd
        self.geometry = geometry
        self._closed = closed
        self._pool = pool
        self._software_bitmap = software_bitmap
        self._buffer_type = buffer_type
        self._async_started = async_started
        self._last_timestamp = 0
        self._resize_pool = resize_pool
        self._pool_size = pool_size
        self._offset = offset  # Ảnh lệch bao nhiêu px so với vị trí thật, theo lần đo máy này.
        self._noted = False
        self._content = self._surface = None

    def verify(self) -> None:
        message = f"WGC: HWND={self.hwnd} đã đóng hoặc đổi vị trí, kích thước hay DPI. Hãy chạy lại Test OCR."
        if self._closed.is_set():
            raise WgcCaptureError(message)
        if _geometry(self.hwnd) != self.geometry:
            raise WindowGeometryChanged(message)

    def _read_bitmap(self, frame, size, box, stop, deadline) -> Image.Image:
        operation = self._software_bitmap.create_copy_from_surface_async(frame.surface)
        try:
            while operation.status == self._async_started:
                if stop.wait(POLL_INTERVAL) or time.monotonic() >= deadline:
                    raise _Transient("WGC: đã dừng hoặc hết thời gian đọc ảnh từ GPU.")
            bitmap = operation.get_results()
            try:
                # Bề mặt có cỡ của bộ đệm (item.size lúc tạo), còn nội dung là content_size nằm ở góc trên trái. Trên
                # Windows 10 item.size có thể lớn hơn content_size (log máy khác 23/12: lỗi mọi lượt dù cửa sổ đứng yên).
                width, height = self._surface = bitmap.pixel_width, bitmap.pixel_height
                if (width, height) != size:
                    note = (f"ảnh {width}x{height}, nội dung {size[0]}x{size[1]}, bộ đệm {self._pool_size}, "
                            f"cửa sổ DWM {self.geometry.dwm}, GetWindowRect {self.geometry.window}")
                    if width < size[0] or height < size[1]:
                        raise _FrameSizeChanged(f"WGC: bộ đệm ảnh nhỏ hơn cửa sổ ({note}).")
                    if not self._noted:
                        self._noted = True
                        write_log("wgc", f"Bộ đệm lớn hơn nội dung, cắt theo nội dung ở góc trên trái: {note}.")
                byte_count = width * height * 4
                pixels = self._buffer_type(byte_count)
                pixels.length = byte_count
                bitmap.copy_to_buffer(pixels)
                return Image.frombytes("RGB", (width, height), bytes(pixels), "raw", "BGRX").crop(box)
            finally:
                bitmap.close()
        finally:
            if operation.status == self._async_started:
                operation.cancel()
            if operation.status != self._async_started:
                operation.close()

    def grab(self, bounds: Rect, stop: Event) -> Image.Image:
        """Ảnh của `bounds` (px màn hình). Lỗi có thể tự hết thì tạo lại bộ đệm và thử lại, tối đa CAPTURE_ATTEMPTS lượt."""
        for attempt in range(1, CAPTURE_ATTEMPTS + 1):
            try:
                return self._grab_once(bounds, stop)
            except _Transient as exc:
                problem = exc
            if stop.is_set() or self._closed.is_set():
                break
            if attempt < CAPTURE_ATTEMPTS and self._resize_pool is not None:
                self._recreate(self._content or self._pool_size)
        details = self.describe()
        write_log("wgc", f"{problem} Đã thử {attempt} lượt. {details}")
        raise WgcCaptureError(f"{problem} Đã thử {attempt} lượt. {details}")

    def describe(self) -> str:
        """Đủ số liệu để tìm nguyên nhân trên máy khác mà không cần có máy đó."""
        version = sys.getwindowsversion()
        return (f"Windows {11 if version.build >= 22000 else version.major} build {version.build}; "
                f"cỡ khung {self._content or 'chưa có'}, cỡ bề mặt {self._surface or 'chưa có'}, bộ đệm {self._pool_size}, "
                f"DWM {self.geometry.dwm}, GetWindowRect {self.geometry.window}, client {self.geometry.client}; "
                f"{describe_game_dpi(self.hwnd, self.geometry.client)}")

    def _recreate(self, size) -> None:
        self._resize_pool(size)
        self._pool_size = size

    def _grab_once(self, bounds: Rect, stop: Event) -> Image.Image:
        newer_than = max(self._last_timestamp, time.perf_counter_ns())
        deadline = time.monotonic() + FRAME_TIMEOUT
        resizes, problem = 0, None
        self.verify()
        while not stop.is_set() and time.monotonic() < deadline:
            if self._closed.is_set():
                break
            frame = self._pool.try_get_next_frame()
            if frame is None:
                stop.wait(POLL_INTERVAL)
                continue
            try:
                ticks = frame.system_relative_time
                # WGC and perf_counter_ns use the Windows QPC clock. The projection
                # represents the frame timestamp as a timedelta with µs precision.
                timestamp = ((ticks.days * 86400 + ticks.seconds) * 1_000_000 + ticks.microseconds) * 1000
                if not _usable_frame(timestamp, newer_than, time.perf_counter_ns()):
                    continue
                content = frame.content_size
                size = self._content = content.width, content.height
                try:
                    left, top, right, bottom = _crop_box(self.geometry, size, bounds)
                    dx, dy = self._offset
                    box = left + dx, top + dy, right + dx, bottom + dy
                    image = self._read_bitmap(frame, size, box, stop, deadline)
                except _FrameSizeChanged as exc:
                    # Khung cửa sổ vẫn đúng (_crop_box vừa kiểm) nhưng cửa sổ đã lớn hơn lúc tạo bộ đệm.
                    problem, image = exc, None
                    if resizes >= MAX_POOL_RESIZES or self._resize_pool is None:
                        raise
                    resizes += 1
                except _FrameMismatch as exc:
                    # Khung hình từ trước hoặc giữa lúc cửa sổ đổi cỡ: cửa sổ đã khác thì báo đổi, còn không thì chờ khung mới.
                    self.verify()
                    problem = exc
                    continue
            finally:
                frame.close()
            if image is None:
                self._recreate(size)
                continue
            self.verify()
            if not _usable_frame(timestamp, newer_than, time.perf_counter_ns()):
                continue
            if max(high for _, high in image.getextrema()) <= 8:
                problem = _Transient("WGC: vùng chụp đen hoặc gần đen. Kiểm tra game và vùng OCR.")
                continue
            self._last_timestamp = timestamp
            return image
        self.verify()
        if stop.is_set():
            raise WgcCaptureError("WGC: đã dừng chụp.")
        raise problem or _Transient("WGC: hết thời gian chờ frame mới; game có thể đã ngừng cập nhật ảnh.")


@contextmanager
def open_wgc_window(hwnd: int, client: Rect | None = None, *, offset: tuple[int, int] | None = None):
    """Capture a single HWND on the calling worker thread using physical pixels.

    offset=None: dùng độ lệch ảnh đã đo của máy này (do_may.py), chỉ khi cấu hình còn khớp; không có thì 0.
    """
    if sys.version_info < (3, 11) or sys.getwindowsversion().build < 19041:
        raise WgcCaptureError("WGC cần Python 3.11 trở lên và Windows 10 phiên bản 2004 trở lên.")
    try:
        from winrt.runtime import ApartmentType, init_apartment, uninit_apartment
        from winrt.windows.foundation import AsyncStatus
        from winrt.windows.graphics.capture import Direct3D11CaptureFramePool, GraphicsCaptureSession
        from winrt.windows.graphics.capture.interop import create_for_window
        from winrt.windows.graphics import SizeInt32
        from winrt.windows.graphics.directx import DirectXPixelFormat
        from winrt.windows.graphics.directx.direct3d11.interop import create_direct3d11_device
        from winrt.windows.graphics.imaging import SoftwareBitmap
        from winrt.windows.storage.streams import Buffer
    except ImportError as exc:
        raise WgcCaptureError("WGC: thiếu thư viện, hãy cài requirements-wgc.txt.") from exc

    with ExitStack() as resources:
        set_dpi_context = ctypes.windll.user32.SetThreadDpiAwarenessContext
        set_dpi_context.argtypes = (ctypes.c_void_p,)
        set_dpi_context.restype = ctypes.c_void_p
        previous_context = set_dpi_context(ctypes.c_void_p(-4))  # Per-monitor aware v2
        if not previous_context:
            raise WgcCaptureError("WGC: không đặt được DPI theo màn hình cho luồng chụp.")
        resources.callback(set_dpi_context, previous_context)
        geometry = _geometry(hwnd)
        if client is not None and not _matches_client(hwnd, client, geometry.client):
            raise WgcCaptureError("WGC: khung client đã đổi hoặc tọa độ OCR không cùng tỷ lệ DPI.")
        if offset is None:
            from do_may import params
            offset = params(hwnd).offset
            if offset != (0, 0):
                write_log("wgc", f"Bù độ lệch ảnh {offset} px theo lần đo máy này.")
        init_apartment(ApartmentType.MULTI_THREADED)
        resources.callback(uninit_apartment)
        if not GraphicsCaptureSession.is_supported():
            raise WgcCaptureError("WGC không được hỗ trợ trên phiên Windows hoặc GPU hiện tại.")
        item = create_for_window(hwnd)
        closed = Event()
        token = item.add_closed(lambda *_: closed.set())
        resources.callback(item.remove_closed, token)
        # Keep the device reference until the pool and session have closed.
        # Let the WinRT projection release it without explicitly closing it.
        device = create_direct3d11_device()
        pool = Direct3D11CaptureFramePool.create_free_threaded(
            device, DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED, 2, item.size,
        )
        resources.callback(pool.close)

        def resize_pool(size) -> None:
            pool.recreate(device, DirectXPixelFormat.B8_G8_R8_A8_UINT_NORMALIZED, 2, SizeInt32(*size))

        session = pool.create_capture_session(item)
        resources.callback(session.close)
        session.is_cursor_capture_enabled = False
        capture = WgcWindowCapture(hwnd, geometry, closed, pool, SoftwareBitmap, Buffer, AsyncStatus.STARTED,
                                   resize_pool, (item.size.width, item.size.height), offset)
        capture.verify()
        session.start_capture()
        yield capture
