"""Android capture and input through the local ADB server."""
from pathlib import Path
import os
import re
import shutil
import subprocess
from threading import Event, Lock, Thread
import time

import numpy as np
import psutil
from PySide6.QtGui import QImage

from .capture import Snapshot


def find_adb(explicit=""):
    if explicit.strip():
        path = Path(explicit.strip().strip('"'))
        if path.is_file():
            return str(path.resolve())
        raise RuntimeError(f"ADB 文件不存在：{path}")
    found = shutil.which("adb")
    if found:
        return found
    for proc in psutil.process_iter(["name", "exe"]):
        try:
            name = (proc.info["name"] or "").lower()
            exe = proc.info["exe"]
            if not exe or "mumu" not in name:
                continue
            path = Path(exe)
            for parent in (path.parent, path.parent.parent, path.parent.parent.parent):
                for relative in ("adb.exe", "shell/adb.exe", "nx_device/adb.exe",
                                 "platform-tools/adb.exe"):
                    candidate = parent / relative
                    if candidate.is_file():
                        return str(candidate)
        except (OSError, psutil.Error):
            continue
    raise RuntimeError("未找到 adb.exe，请填写 MuMu 自带 adb.exe 的完整路径")


def run_adb(adb, *args, timeout=8):
    try:
        result = subprocess.run([adb, *args], capture_output=True,
                                timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ADB 命令超时：{args[0]}") from exc
    if result.returncode:
        message = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ADB 执行失败：{message}")
    return result.stdout


def connect_device(adb, address):
    address = address.strip()
    match = re.fullmatch(r"(?:127\.0\.0\.1|localhost):([0-9]{1,5})", address)
    if not match or not 1 <= int(match.group(1)) <= 65535:
        raise RuntimeError("请输入本机 ADB 地址，例如 127.0.0.1:16384")
    serial = f"127.0.0.1:{int(match.group(1))}"
    message = run_adb(adb, "connect", serial).decode("utf-8", errors="replace").strip()
    state = run_adb(adb, "-s", serial, "get-state").decode("utf-8", errors="replace").strip()
    if state != "device":
        raise RuntimeError(f"ADB 设备不可用：{message} / {state}")
    return serial


class ADBCapture:
    def __init__(self, adb, serial):
        self.adb = adb
        self.serial = serial
        self.lock = Lock()
        self.stop = Event()
        self.latest = None
        self.error = ""
        self.worker = Thread(target=self._loop, name="ADB capture", daemon=True)
        self.worker.start()

    def _frame(self):
        png = run_adb(self.adb, "-s", self.serial, "exec-out", "screencap", "-p")
        image = QImage.fromData(png, "PNG")
        if image.isNull():
            raise RuntimeError("ADB 截图解码失败")
        image = image.convertToFormat(QImage.Format.Format_BGR888)
        h, w = image.height(), image.width()
        stride = image.bytesPerLine()
        pixels = np.frombuffer(image.constBits(), dtype=np.uint8).reshape(h, stride)
        return Snapshot(pixels[:, :w*3].reshape(h, w, 3).copy(), time.monotonic())

    def _loop(self):
        while not self.stop.is_set():
            start = time.monotonic()
            try:
                snap = self._frame()
                with self.lock:
                    self.latest = snap
                    self.error = ""
            except Exception as exc:
                with self.lock:
                    self.latest = None
                    self.error = str(exc)
            self.stop.wait(max(0.05, 0.4-(time.monotonic()-start)))

    def snapshot(self):
        with self.lock:
            if self.error:
                raise RuntimeError(self.error)
            return self.latest

    def tap(self, point, expected_size):
        snap = self.snapshot()
        if snap is None or time.monotonic()-snap.timestamp > 3:
            raise RuntimeError("ADB 截图已过期，请等待新画面")
        h, w = snap.pixels.shape[:2]
        x, y = point
        if (w, h) != expected_size or not (0 <= x < w and 0 <= y < h):
            raise RuntimeError("安卓画面尺寸或坐标已变化，请重新取点")
        start = time.monotonic()
        run_adb(self.adb, "-s", self.serial, "shell", "input", "tap", str(x), str(y))
        return (f"ADB {self.serial} tap={point} 尺寸={w}x{h} "
                f"耗时={(time.monotonic()-start)*1000:.0f}ms")

    def close(self):
        self.stop.set()
        self.worker.join(timeout=9)
