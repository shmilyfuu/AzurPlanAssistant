"""MuMu external renderer IPC diagnostic backend."""
import ctypes as C
import logging
import multiprocessing
import os
from pathlib import Path
import subprocess
from threading import Lock
import time

import numpy as np

from .adb_discovery import find_mumu_managers, manager_info, query_game_displays
from .adb_input import ADBCapture, run_adb
from .capture import Snapshot

PACKAGE = "com.manjuu.promilia"
DLL_PATHS = (
    "nx_device/15.0/shell/sdk/external_renderer_ipc.dll",
    "nx_device/12.0/shell/sdk/external_renderer_ipc.dll",
    "shell/sdk/external_renderer_ipc.dll",
    "nx_main/sdk/external_renderer_ipc.dll",
)


def instance_indices(payload, serial):
    """Match the actual ADB port to an explicit manager instance index."""
    found = set()

    def visit(value, key=None):
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            if "adb_port" in value:
                host = value.get("adb_host_ip") or "127.0.0.1"
                try:
                    port = int(value["adb_port"])
                    index = int(value.get("index", key))
                except (TypeError, ValueError):
                    return
                if (host in ("127.0.0.1", "localhost")
                        and serial == f"127.0.0.1:{port}" and index >= 0
                        and value.get("is_android_started") is not False
                        and value.get("is_process_started") is not False):
                    found.add(index)
                return
            for child_key, item in value.items():
                visit(item, child_key)

    visit(payload)
    return found


def find_ipc_target(serial, android_version):
    matches = set()
    for manager in find_mumu_managers():
        try:
            indices = instance_indices(manager_info(manager), serial)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            logging.warning("IPC 实例查询失败：%s | %s", manager, exc)
            continue
        for index in indices:
            for root in (manager.parent, manager.parent.parent):
                # Prefer the Android container version actually selected via ADB.
                major = android_version.split(".")[0]
                if major in ("12", "15"):
                    candidates = (f"nx_device/{major}.0/shell/sdk/external_renderer_ipc.dll",
                                  "shell/sdk/external_renderer_ipc.dll",
                                  "nx_main/sdk/external_renderer_ipc.dll")
                else:
                    candidates = DLL_PATHS
                dll = next((root / p for p in candidates if (root / p).is_file()), None)
                if dll:
                    matches.add((str(root.resolve()), index, str(dll.resolve())))
                    break
    if len(matches) != 1:
        raise RuntimeError(f"无法唯一定位 MuMu IPC 实例：{serial} | 候选={sorted(matches)}")
    return matches.pop()


def _bind(lib, name, args, result=C.c_int):
    function = getattr(lib, name)
    function.argtypes = args
    function.restype = result
    return function


class NativeSession:
    """DLL is loaded only in the isolated child process."""
    def __init__(self, root, index, dll, expected_display):
        self.handle = 0
        self.display = expected_display
        self.last_check = 0.0
        self.width = self.height = 0
        self.buffer = None
        with os.add_dll_directory(str(Path(dll).parent)):
            lib = C.CDLL(dll)
        self.lib = lib
        integer = C.c_int
        pointer = C.POINTER(integer)
        self.disconnect = _bind(lib, "nemu_disconnect", [integer], None)
        self.get_display = _bind(lib, "nemu_get_display_id", [integer, C.c_char_p, integer])
        self.capture = _bind(lib, "nemu_capture_display",
                             [integer, C.c_uint, integer, pointer, pointer, C.c_void_p])
        self.down = getattr(lib, "nemu_input_event_finger_touch_down", None)
        self.up = getattr(lib, "nemu_input_event_finger_touch_up", None)
        if self.down is not None and self.up is not None:
            self.down = _bind(lib, "nemu_input_event_finger_touch_down", [integer]*5)
            self.up = _bind(lib, "nemu_input_event_finger_touch_up", [integer]*3)
        else:
            self.down = self.up = None
        connect = _bind(lib, "nemu_connect", [C.c_wchar_p, integer])
        self.handle = connect(root, index)
        if self.handle <= 0:
            self.handle = 0
            raise RuntimeError("nemu_connect 返回无效句柄")
        try:
            self.check_display()
            self.resize()
        except Exception:
            self.close()
            raise

    def check_display(self):
        actual = self.get_display(self.handle, PACKAGE.encode("utf-8"), 0)
        if actual != self.display:
            raise RuntimeError(f"IPC 游戏显示器={actual}，ADB 游戏显示器={self.display}；请重新连接")
        self.last_check = time.monotonic()

    def resize(self):
        w, h = C.c_int(), C.c_int()
        code = self.capture(self.handle, self.display, 0, C.byref(w), C.byref(h), None)
        if code or not (1 <= w.value <= 8192 and 1 <= h.value <= 8192
                        and w.value*h.value <= 16_777_216):
            raise RuntimeError(f"IPC 获取尺寸失败：ret={code} | {w.value}x{h.value}")
        self.width, self.height = w.value, h.value
        self.buffer = (C.c_ubyte * (self.width*self.height*4))()

    def frame(self):
        if time.monotonic()-self.last_check >= 1:
            self.check_display()
        w, h = C.c_int(self.width), C.c_int(self.height)
        code = self.capture(self.handle, self.display, len(self.buffer),
                            C.byref(w), C.byref(h), self.buffer)
        if code or (w.value, h.value) != (self.width, self.height):
            self.resize()
            raise RuntimeError(f"IPC 截图失败或尺寸变化：ret={code} | {w.value}x{h.value}")
        rgba = np.ctypeslib.as_array(self.buffer).reshape(self.height, self.width, 4)
        return rgba[::-1, :, 2::-1].copy()

    def tap(self, point, size):
        if self.down is None or self.up is None:
            raise RuntimeError("当前 IPC DLL 缺少多显示器 finger touch 接口")
        self.check_display()
        self.resize()
        x, y = point
        if size != (self.width, self.height) or not (0 <= x < self.width and 0 <= y < self.height):
            raise RuntimeError("IPC 画面尺寸或坐标变化，请重新取点")
        start = time.monotonic()
        code_down = self.down(self.handle, self.display, 1, x, y)
        try:
            if code_down:
                raise RuntimeError(f"IPC finger touch down 失败：ret={code_down}")
            time.sleep(0.05)
        finally:
            code_up = self.up(self.handle, self.display, 1)
            if code_up:
                raise RuntimeError(f"IPC finger touch up 失败：ret={code_up}")
        return (time.monotonic()-start)*1000

    def close(self):
        if self.handle > 0:
            handle, self.handle = self.handle, 0
            self.disconnect(handle)


def ipc_worker(pipe, target, expected_display):
    session = None
    try:
        session = NativeSession(*target, expected_display)
        pipe.send((True, (session.display, session.width, session.height, session.down is not None)))
        while True:
            request, args = pipe.recv()
            if request == "close":
                break
            try:
                if request == "frame":
                    value = session.frame()
                elif request == "tap":
                    value = session.tap(*args)
                else:
                    raise RuntimeError("未知 IPC 请求")
                pipe.send((True, value))
            except Exception as exc:
                pipe.send((False, str(exc)))
    except EOFError:
        pass
    except Exception as exc:
        try:
            pipe.send((False, str(exc)))
        except (OSError, EOFError):
            pass
    finally:
        if session is not None:
            session.close()
        pipe.close()


class IpcClient:
    def __init__(self, target, expected_display):
        self.lock = Lock()
        self.closed = False
        ctx = multiprocessing.get_context("spawn")
        self.pipe, child = ctx.Pipe()
        self.process = ctx.Process(target=ipc_worker, args=(child, target, expected_display),
                                   name="MuMu IPC", daemon=True)
        try:
            self.process.start()
        except Exception:
            self.pipe.close()
            raise
        finally:
            child.close()
        try:
            self.info = self._receive(8)
        except Exception:
            self.close()
            raise

    def _receive(self, timeout):
        if not self.pipe.poll(timeout):
            self._terminate()
            raise RuntimeError("MuMu IPC 调用超时，子进程已终止，请重新连接")
        try:
            ok, value = self.pipe.recv()
        except (OSError, EOFError) as exc:
            self._terminate()
            raise RuntimeError("MuMu IPC 子进程退出，请重新连接") from exc
        if not ok:
            raise RuntimeError(value)
        return value

    def call(self, operation, *args):
        with self.lock:
            if self.closed or not self.process.is_alive():
                raise RuntimeError("MuMu IPC 已断开，请重新连接")
            try:
                self.pipe.send((operation, args))
            except (OSError, EOFError) as exc:
                self._terminate()
                raise RuntimeError("MuMu IPC 请求发送失败，请重新连接") from exc
            return self._receive(3)

    def _terminate(self):
        self.closed = True
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(1)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(1)

    def close(self):
        with self.lock:
            if not self.closed and self.process.is_alive():
                try:
                    self.pipe.send(("close", ()))
                    self.process.join(1)
                except (OSError, EOFError):
                    pass
            self._terminate()
            self.pipe.close()


class NemuCapture(ADBCapture):
    default_format = "IPC"

    def __init__(self, adb, serial, display):
        if query_game_displays(adb, serial) != {display.logical_id}:
            raise RuntimeError("IPC 后端要求唯一识别到游戏显示器，请启动蓝色星原后重新连接")
        version = run_adb(adb, "-s", serial, "shell", "getprop",
                          "ro.build.version.release").decode("utf-8", errors="replace").strip()
        target = find_ipc_target(serial, version)
        logging.info("MuMu IPC：root=%s index=%s dll=%s", *target)
        self.ipc = IpcClient(target, display.logical_id)
        self.description = (f"实例={target[1]} | DLL={target[2]} | "
                            f"IPC 显示器={self.ipc.info[0]} | "
                            f"尺寸={self.ipc.info[1]}x{self.ipc.info[2]} | "
                            f"finger touch={self.ipc.info[3]}")
        try:
            super().__init__(adb, serial, display)
        except Exception:
            self.ipc.close()
            raise

    def _frame(self):
        pixels = self.ipc.call("frame")
        return Snapshot(pixels, time.monotonic())

    def tap(self, point, expected_size):
        snap = self.snapshot()
        if snap is None or time.monotonic()-snap.timestamp > 3:
            raise RuntimeError("IPC 截图已过期，请等待新画面")
        h, w = snap.pixels.shape[:2]
        if (w, h) != expected_size:
            raise RuntimeError("IPC 画面尺寸变化，请重新取点")
        start = time.monotonic()
        native_ms = self.ipc.call("tap", point, expected_size)
        return (f"IPC 显示器={self.display.logical_id} tap={point} 尺寸={w}x{h} "
                f"原生触控={native_ms:.0f}ms | IPC 调用总耗时={(time.monotonic()-start)*1000:.0f}ms")

    def close(self):
        self.stop.set()
        self.worker.join(timeout=5)
        self.ipc.close()
        self.mapping_worker.join(timeout=9)
