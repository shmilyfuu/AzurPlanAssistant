from dataclasses import dataclass
from threading import Lock
import time

import numpy as np
import win32gui

from .windows import client_bounds, dwm_bounds, foreground, validate_window


@dataclass(frozen=True)
class Snapshot:
    pixels: np.ndarray
    timestamp: float


def crop_client(frame, client, candidates):
    x, y, w, h = client
    fh, fw = frame.shape[:2]
    if (fw, fh) == (w, h):
        return frame[:, :, :3].copy()
    for rect in candidates:
        if rect is None:
            continue
        left, top, right, bottom = rect
        dx, dy = x - left, y - top
        if (right - left, bottom - top) == (fw, fh) and (
            0 <= dx <= fw - w and 0 <= dy <= fh - h
        ):
            return frame[dy:dy + h, dx:dx + w, :3].copy()
    raise RuntimeError(f"WGC 尺寸 {fw}x{fh} 无法对应客户区 {w}x{h}")


class WGCCapture:
    def __init__(self, hwnd, pid):
        from windows_capture import WindowsCapture

        self.lock = Lock()
        self.latest = None
        self.error = ""
        self.closed = False
        self.capture = WindowsCapture(window_hwnd=hwnd, cursor_capture=False,
                                      draw_border=None, minimum_update_interval=200)

        @self.capture.event
        def on_frame_arrived(frame, capture_control):
            now = time.monotonic()
            try:
                client = validate_window(hwnd, pid)
                pixels = crop_client(frame.frame_buffer, client,
                                     (dwm_bounds(hwnd), win32gui.GetWindowRect(hwnd)))
                with self.lock:
                    self.latest = Snapshot(pixels, now)
                    self.error = ""
            except Exception as exc:
                with self.lock:
                    self.latest = None
                    self.error = str(exc)

        @self.capture.event
        def on_closed():
            with self.lock:
                self.closed = True

        self.control = self.capture.start_free_threaded()

    def snapshot(self):
        with self.lock:
            if self.closed or self.control.is_finished():
                raise RuntimeError("WGC 会话已结束，请重新连接")
            if self.error:
                raise RuntimeError(self.error)
            return self.latest

    def close(self):
        if not self.control.is_finished():
            self.control.stop()


class MSSCapture:
    def __init__(self, hwnd, pid):
        import mss

        self.hwnd = hwnd
        self.pid = pid
        self.mss = mss.mss()

    def snapshot(self):
        x, y, w, h = validate_window(self.hwnd, self.pid)
        if not foreground(self.hwnd):
            raise RuntimeError("MSS 仅供游戏处于前台时测试")
        raw = self.mss.grab({"left": x, "top": y, "width": w, "height": h})
        return Snapshot(np.array(raw)[:, :, :3].copy(), time.monotonic())

    def close(self):
        self.mss.close()
