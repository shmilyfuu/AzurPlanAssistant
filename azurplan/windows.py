import ctypes
from ctypes import wintypes
import time

import psutil
import win32api
import win32con
import win32gui
import win32process


def enable_dpi_awareness():
    user32 = ctypes.windll.user32
    try:
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except AttributeError:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        user32.SetProcessDPIAware()


def game_windows():
    results = []

    def visit(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        try:
            title = win32gui.GetWindowText(hwnd)
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            try:
                name = psutil.Process(pid).name().lower()
            except psutil.Error:
                name = ""
            if name == "azurpromilia.exe" or (
                win32gui.GetClassName(hwnd) == "UnityWndClass"
                and any(s in title.lower() for s in ("蓝色星原", "藍色星原", "azurpromilia", "azur promilia"))
            ):
                results.append((hwnd, pid, title))
        except Exception:
            pass

    win32gui.EnumWindows(visit, None)
    return results


def validate_window(hwnd, pid):
    if not win32gui.IsWindow(hwnd):
        raise RuntimeError("游戏窗口已关闭")
    if win32process.GetWindowThreadProcessId(hwnd)[1] != pid:
        raise RuntimeError("游戏窗口已变化，请重新选择")
    if win32gui.IsIconic(hwnd):
        raise RuntimeError("游戏窗口已最小化")
    return client_bounds(hwnd)


def client_bounds(hwnd):
    _, _, w, h = win32gui.GetClientRect(hwnd)
    x, y = win32gui.ClientToScreen(hwnd, (0, 0))
    if w <= 0 or h <= 0:
        raise RuntimeError("游戏客户区尺寸无效")
    return x, y, w, h


def dwm_bounds(hwnd):
    rect = wintypes.RECT()
    result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd), 9, ctypes.byref(rect), ctypes.sizeof(rect)
    )
    if result == 0:
        return rect.left, rect.top, rect.right, rect.bottom
    return None


def foreground(hwnd):
    return win32gui.GetForegroundWindow() == hwnd


def _post_click(hwnd, x, y, hold):
    pos = win32api.MAKELONG(x, y)
    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, pos)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, pos)
    try:
        time.sleep(hold)
    finally:
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, pos)


def click(hwnd, pid, point, expected_size, mode, hold=0.05):
    _, _, w, h = validate_window(hwnd, pid)
    x, y = point
    if (w, h) != expected_size or not (0 <= x < w and 0 <= y < h):
        raise RuntimeError("窗口尺寸或点击坐标已变化，请重新取点")
    if mode == "post":
        _post_click(hwnd, x, y, hold)
        return
    if mode not in ("hybrid", "foreground"):
        raise ValueError("未知点击方式")
    if mode == "foreground" and not foreground(hwnd):
        raise RuntimeError("前台测试需要游戏拥有焦点")
    original = win32api.GetCursorPos()
    target = win32gui.ClientToScreen(hwnd, (x, y))
    try:
        if mode == "hybrid" and not foreground(hwnd):
            win32gui.PostMessage(hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
            time.sleep(0.02)
        win32api.SetCursorPos(target)
        time.sleep(0.02)
        if win32api.GetCursorPos() != target:
            raise RuntimeError("真实鼠标未到达目标位置")
        if mode == "hybrid":
            _post_click(hwnd, x, y, hold)
        else:
            if not foreground(hwnd) or win32gui.GetAncestor(win32gui.WindowFromPoint(target), 2) != hwnd:
                raise RuntimeError("点击位置被其他窗口覆盖或焦点已变化")
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            try:
                time.sleep(hold)
            finally:
                win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    finally:
        if win32api.GetCursorPos() == target:
            win32api.SetCursorPos(original)
