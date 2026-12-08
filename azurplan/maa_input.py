"""MaaFramework single-click diagnostics."""
from importlib.metadata import version
import time

import win32api
import win32gui

from .windows import validate_window

METHODS = {
    "maa_touch": "AnchoredTouch",
    "maa_post_window": "PostMessageWithWindowPos",
    "maa_send_window": "SendMessageWithWindowPos",
    "maa_send": "SendMessage",
}


def _wait(job, label):
    job.wait()
    if not job.succeeded:
        raise RuntimeError(f"Maa {label} 失败（{job.status}）")
    return job


def click_maa(hwnd, pid, point, expected_size, mode, hold):
    from maa.controller import Win32Controller
    from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum

    _, _, w, h = validate_window(hwnd, pid)
    x, y = point
    if (w, h) != expected_size or not (0 <= x < w and 0 <= y < h):
        raise RuntimeError("窗口尺寸或点击坐标已变化，请重新取点")

    name = METHODS[mode]
    method = getattr(MaaWin32InputMethodEnum, name)
    before_cursor = win32api.GetCursorPos()
    before_window = win32gui.GetWindowRect(hwnd)
    ctrl = Win32Controller(
        hwnd,
        screencap_method=MaaWin32ScreencapMethodEnum.FramePool,
        mouse_method=method,
        keyboard_method=MaaWin32InputMethodEnum.PostMessage,
    )
    try:
        _wait(ctrl.post_connection(), "连接")
        if not ctrl.set_screenshot_use_raw_size(True):
            raise RuntimeError("Maa 原始截图尺寸设置失败")
        image = _wait(ctrl.post_screencap(), "截图").get()
        if image is None or image.shape[:2] != (h, w):
            shape = None if image is None else image.shape[:2]
            raise RuntimeError(f"Maa 截图尺寸不匹配：{shape} / {(h, w)}")
        if validate_window(hwnd, pid)[2:] != expected_size:
            raise RuntimeError("点击前窗口尺寸已变化，请重新取点")

        try:
            _wait(ctrl.post_touch_down(x, y), "按下")
            time.sleep(hold)
        finally:
            _wait(ctrl.post_touch_up(), "释放")
    finally:
        # Releasing the controller also releases its temporary window state.
        del ctrl

    after_cursor = win32api.GetCursorPos()
    after_window = win32gui.GetWindowRect(hwnd)
    return (
        f"MaaFw {version('MaaFw')} {name} HWND={hwnd:#x} "
        f"原始截图={w}x{h} 取点={point} "
        f"鼠标={before_cursor} → {after_cursor} "
        f"窗口={before_window} → {after_window}"
    )
