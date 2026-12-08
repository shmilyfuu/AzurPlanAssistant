"""Android capture and input through the local ADB server."""
from pathlib import Path
from dataclasses import dataclass
import os
import hashlib
import tempfile
import re
import shutil
import subprocess
import struct
import logging
from threading import Event, Lock, Thread
import time

import numpy as np
import psutil
from PySide6.QtGui import QImage

from .capture import Snapshot


BUNDLED_DIR = Path(__file__).resolve().parents[1] / "vendor" / "adb"
ADB_SHA256 = "56656270da132f44e9cb4fb86a12ba965635c80423d43dcdd944d9fec4ab4622"
ADB_PARTS = 10
ADB_DLLS = {
    "AdbWinApi.dll": "dac0ae89f24462c36bcba061c6855e81aa309e97",
    "AdbWinUsbApi.dll": "c5968bb0d96f1ffdece586f704199a697c8a9eee",
}


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def bundled_adb():
    executable = BUNDLED_DIR / "adb.exe"
    parts = BUNDLED_DIR / "parts"
    if not parts.is_dir() and not executable.is_file():
        return None
    for name, expected in ADB_DLLS.items():
        dll = BUNDLED_DIR / name
        if not dll.is_file():
            raise RuntimeError(f"内置 ADB 缺少依赖：{name}，请重新更新仓库")
        data = dll.read_bytes()
        blob_hash = hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()
        if blob_hash != expected:
            raise RuntimeError(f"内置 ADB 依赖完整性校验失败：{name}")
    if executable.is_file() and _sha256(executable) == ADB_SHA256:
        return str(executable)
    fd, temp_name = tempfile.mkstemp(prefix="adb-", suffix=".tmp", dir=BUNDLED_DIR)
    temporary = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as output:
            for i in range(ADB_PARTS):
                part = parts / f"adb.{i:03d}"
                if not part.is_file():
                    raise RuntimeError(f"内置 ADB 缺少文件：{part.name}，请重新更新仓库")
                with part.open("rb") as source:
                    shutil.copyfileobj(source, output)
        if _sha256(temporary) != ADB_SHA256:
            raise RuntimeError("内置 ADB 完整性校验失败，请重新更新仓库")
        os.replace(temporary, executable)
    finally:
        temporary.unlink(missing_ok=True)
    return str(executable)


def find_adb(explicit=""):
    if explicit.strip():
        path = Path(explicit.strip().strip('"'))
        if path.is_file():
            return str(path.resolve())
        raise RuntimeError(f"ADB 文件不存在：{path}")
    bundled = bundled_adb()
    if bundled:
        return bundled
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


def run_adb(adb, *args, timeout=8, include_stderr=False):
    try:
        result = subprocess.run([adb, *args], capture_output=True,
                                timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ADB 命令超时：{args[0]}") from exc
    if result.returncode:
        message = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ADB 执行失败：{message}")
    return (result.stdout, result.stderr) if include_stderr else result.stdout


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


@dataclass(frozen=True)
class AndroidDisplay:
    physical_id: str
    logical_id: int
    name: str

    @property
    def label(self):
        primary = "（主屏）" if self.logical_id == 0 else ""
        return f"{self.name} | 显示器 {self.logical_id}{primary}"


def logical_display_ids(display):
    logical = {}
    for line in display.splitlines():
        if "mBaseDisplayInfo=DisplayInfo{" not in line:
            continue
        ident = re.search(r'\bdisplayId\s*[=:]?\s*(\d+)', line)
        unique = re.search(r'\buniqueId\s*[=:]?\s*"local:(\d+)"', line)
        if ident and unique:
            logical[unique.group(1)] = int(ident.group(1))
    return logical


def parse_display_mapping(surface, display):
    physical = {}
    for line in surface.splitlines():
        match = re.match(r"\s*Display\s+(\d+)\s+\(HWC display \d+\)", line)
        if match:
            name = re.search(r'displayName="([^"]*)"', line)
            physical[match.group(1)] = name.group(1) if name else "Android"
    logical = logical_display_ids(display)
    displays = [
        AndroidDisplay(pid, logical[pid], name)
        for pid, name in physical.items() if pid in logical
    ]
    return sorted(displays, key=lambda item: item.logical_id)


def list_displays(adb, serial):
    surface = run_adb(adb, "-s", serial, "shell", "dumpsys", "SurfaceFlinger",
                      "--display-id").decode("utf-8", errors="replace")
    display = run_adb(adb, "-s", serial, "shell", "dumpsys", "display").decode(
        "utf-8", errors="replace")
    result = parse_display_mapping(surface, display)
    if not result:
        raise RuntimeError("未找到可匹配的 Android 物理/逻辑显示器，请检查 ADB 显示器信息")
    return result


def decode_raw_screencap(data):
    """Decode Android raw screencap, with either a 12- or 16-byte header."""
    if len(data) < 12:
        raise ValueError("RAW 截图头不完整")
    w, h, pixel_format = struct.unpack_from("<III", data)
    if not (1 <= w <= 16384 and 1 <= h <= 16384):
        raise ValueError(f"RAW 截图尺寸无效：{w}x{h}")
    channels = {1: 4, 2: 4, 3: 3}.get(pixel_format)
    if channels is None:
        raise ValueError(f"RAW 像素格式暂不支持：{pixel_format}")
    offset = len(data) - w*h*channels
    if offset not in (12, 16):
        raise ValueError(f"RAW 截图长度不符：{len(data)} 字节，{w}x{h}，格式={pixel_format}")
    rgb = np.frombuffer(data, dtype=np.uint8, offset=offset).reshape(h, w, channels)
    return rgb[:, :, 2::-1].copy()


class ADBCapture:
    default_format = "RAW"

    def __init__(self, adb, serial, display):
        self.adb = adb
        self.serial = serial
        self.display = display
        self.last_capture_ms = 0.0
        self.capture_format = self.default_format
        self.lock = Lock()
        self.stop = Event()
        self.latest = None
        self.error = ""
        self.mapping_error = ""
        self.mapping_checked_at = None
        self.worker = Thread(target=self._loop, name="ADB capture", daemon=True)
        self.mapping_worker = Thread(target=self._check_mapping, name="ADB display", daemon=True)
        self.mapping_worker.start()
        self.worker.start()

    def _check_mapping(self):
        while not self.stop.is_set():
            try:
                raw = run_adb(self.adb, "-s", self.serial, "shell", "dumpsys",
                              "display").decode("utf-8", errors="replace")
                logical = logical_display_ids(raw)
                if not logical:
                    raise RuntimeError("未能读取 Android 显示器映射")
                if logical.get(self.display.physical_id) != self.display.logical_id:
                    with self.lock:
                        self.mapping_error = "ADB 显示器映射已变化，请重新连接并取点"
                    return
                with self.lock:
                    self.mapping_checked_at = time.monotonic()
                    self.mapping_error = ""
            except Exception as exc:
                with self.lock:
                    self.mapping_error = f"ADB 显示器校验失败：{exc}"
            if self.stop.wait(3.0):
                return

    def _frame(self):
        if self.capture_format == "RAW":
            raw, stderr = run_adb(
                self.adb, "-s", self.serial, "exec-out", "screencap",
                "-d", self.display.physical_id, include_stderr=True)
            try:
                pixels = decode_raw_screencap(raw)
            except ValueError as exc:
                logging.warning("ADB RAW 解码失败：%s | 文件头=%r stderr=%r，切换 PNG",
                                exc, raw[:32], stderr[:256])
                self.capture_format = "PNG"
            else:
                return Snapshot(pixels, time.monotonic())
        png, stderr = run_adb(
            self.adb, "-s", self.serial, "exec-out", "screencap",
            "-d", self.display.physical_id, "-p", include_stderr=True)
        if not png.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError(
                f"ADB 截图格式错误：显示器={self.display.logical_id} "
                f"物理ID={self.display.physical_id} 字节={len(png)} "
                f"文件头={png[:128]!r} stderr={stderr[:256]!r}")
        image = QImage.fromData(png, "PNG")
        if image.isNull():
            raise RuntimeError(
                f"ADB 截图解码失败：显示器={self.display.logical_id} "
                f"物理ID={self.display.physical_id} 字节={len(png)} "
                f"文件头={png[:32]!r} stderr={stderr[:256]!r}")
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
                    self.last_capture_ms = (time.monotonic()-start)*1000
                    self.error = ""
            except Exception as exc:
                with self.lock:
                    self.latest = None
                    self.error = str(exc)
            period = {"RAW": 0.1, "IPC": 1/30}.get(self.capture_format, 0.4)
            self.stop.wait(max(0.005, period-(time.monotonic()-start)))

    def snapshot(self):
        with self.lock:
            if self.mapping_error:
                raise RuntimeError(self.mapping_error)
            if self.error:
                raise RuntimeError(self.error)
            if self.mapping_checked_at is None:
                return None
            if time.monotonic()-self.mapping_checked_at > 10:
                raise RuntimeError("ADB 显示器校验已过期，请等待重新校验")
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
        run_adb(self.adb, "-s", self.serial, "shell", "input",
                "-d", str(self.display.logical_id), "tap", str(x), str(y))
        return (f"ADB {self.serial} 显示器={self.display.logical_id} tap={point} 尺寸={w}x{h} "
                f"ADB tap 耗时={(time.monotonic()-start)*1000:.0f}ms")

    def close(self):
        self.stop.set()
        self.worker.join(timeout=9)
        self.mapping_worker.join(timeout=9)
