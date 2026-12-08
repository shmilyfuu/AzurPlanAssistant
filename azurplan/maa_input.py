"""MaaFramework interaction diagnostics."""
from importlib.metadata import version
import logging
from pathlib import Path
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
LOG_DIR = Path(__file__).resolve().parents[1] / "diagnostics" / "maa"
_logging_ready = False


def configure_logging():
    global _logging_ready
    if _logging_ready:
        return
    from maa.tasker import Tasker

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if not Tasker.set_log_dir(LOG_DIR):
        raise RuntimeError("Maa 原生日志路径配置失败")
    _logging_ready = True
    logging.info("Maa 原生日志目录：%s", LOG_DIR)


def _wait(job, label):
    start = time.monotonic()
    try:
        job.wait()
        logging.info("Maa %s：job=%s status=%s 耗时=%.1fms",
                     label, job.job_id, job.status, (time.monotonic()-start)*1000)
        if not job.succeeded:
            raise RuntimeError(f"Maa {label} 失败（{job.status}）")
        return job
    except Exception:
        logging.exception("Maa %s 异常", label)
        raise


def window_state(hwnd, point):
    screen = win32gui.ClientToScreen(hwnd, point)
    hit = win32gui.WindowFromPoint(screen)
    root = win32gui.GetAncestor(hit, 2) if hit else 0
    return (
        f"屏幕坐标={screen} 目标遮挡={root != hwnd} "
        f"命中窗口={hit:#x} 根窗口={root:#x} "
        f"前台={win32gui.GetForegroundWindow():#x} "
        f"最小化={bool(win32gui.IsIconic(hwnd))} "
        f"虚拟屏幕={tuple(win32api.GetSystemMetrics(i) for i in (76, 77, 78, 79))} "
        f"鼠标={win32api.GetCursorPos()} 窗口={win32gui.GetWindowRect(hwnd)}"
    )


class MaaSession:
    def __init__(self):
        self.ctrl = None
        self.key = None

    def close(self):
        if self.ctrl is not None:
            self.ctrl = None
            self.key = None
            logging.info("Maa 控制器已释放")

    def _connect(self, hwnd, pid, mode):
        from maa.controller import Win32Controller
        from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum

        configure_logging()
        key = (hwnd, pid, mode)
        if self.ctrl is not None and self.key == key:
            logging.info("Maa 复用控制器：%s", METHODS[mode])
            return self.ctrl
        self.close()
        self.ctrl = Win32Controller(
            hwnd,
            screencap_method=MaaWin32ScreencapMethodEnum.FramePool,
            mouse_method=getattr(MaaWin32InputMethodEnum, METHODS[mode]),
            keyboard_method=MaaWin32InputMethodEnum.PostMessage,
        )
        try:
            _wait(self.ctrl.post_connection(), "连接")
            if not self.ctrl.set_screenshot_use_raw_size(True):
                raise RuntimeError("Maa 原始截图尺寸设置失败")
        except Exception:
            self.close()
            raise
        self.key = key
        logging.info("Maa 新建控制器：%s", METHODS[mode])
        return self.ctrl

    def click(self, hwnd, pid, point, expected_size, mode, hold):
        _, _, w, h = validate_window(hwnd, pid)
        x, y = point
        if (w, h) != expected_size or not (0 <= x < w and 0 <= y < h):
            raise RuntimeError("窗口尺寸或点击坐标已变化，请重新取点")

        logging.info("Maa 操作前：%s", window_state(hwnd, point))
        ctrl = self._connect(hwnd, pid, mode)
        try:
            image = _wait(ctrl.post_screencap(), "截图").get()
            if image is None or image.shape[:2] != (h, w):
                shape = None if image is None else image.shape[:2]
                raise RuntimeError(f"Maa 截图尺寸不匹配：{shape} / {(h, w)}")
            if validate_window(hwnd, pid)[2:] != expected_size:
                raise RuntimeError("点击前窗口尺寸已变化，请重新取点")
            logging.info("Maa 按下前：%s hold=%.1fms", window_state(hwnd, point), hold*1000)
            try:
                _wait(ctrl.post_touch_down(x, y), "按下")
                logging.info("Maa 按下后：%s", window_state(hwnd, point))
                time.sleep(hold)
            finally:
                _wait(ctrl.post_touch_up(), "释放")
            logging.info("Maa 释放后：%s", window_state(hwnd, point))
        except Exception:
            self.close()
            raise
        return (
            f"MaaFw {version('MaaFw')} {METHODS[mode]} HWND={hwnd:#x} "
            f"原始截图={w}x{h} 取点={point} 按下={hold*1000:.0f}ms "
            f"{window_state(hwnd, point)}"
        )
