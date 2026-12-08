import ctypes
from ctypes import wintypes
import time

import psutil
import win32api
import win32con
import win32gui
import win32process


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


def _window_dpi(hwnd):
    user32 = ctypes.windll.user32
    get_context = user32.GetWindowDpiAwarenessContext
    get_context.argtypes = [wintypes.HWND]
    get_context.restype = ctypes.c_void_p
    get_awareness = user32.GetAwarenessFromDpiAwarenessContext
    get_awareness.argtypes = [ctypes.c_void_p]
    get_awareness.restype = ctypes.c_int
    get_dpi = user32.GetDpiForWindow
    get_dpi.argtypes = [wintypes.HWND]
    get_dpi.restype = wintypes.UINT
    return get_dpi(hwnd), get_awareness(get_context(hwnd))


def _receiving_window(hwnd, pid, screen_point):
    """Find the visible, enabled child under the point within the game window."""
    find_child = ctypes.windll.user32.ChildWindowFromPointEx
    find_child.argtypes = [wintypes.HWND, wintypes.POINT, wintypes.UINT]
    find_child.restype = wintypes.HWND
    current = hwnd
    while True:
        point = win32gui.ScreenToClient(current, screen_point)
        child = find_child(current, wintypes.POINT(*point), 0x0007)
        if not child or child == current:
            return current
        if win32process.GetWindowThreadProcessId(child)[1] != pid:
            return current
        current = child


def _logical_client_point(hwnd, screen_point):
    # Mouse messages carry coordinates in the receiving window's client units.
    origin = win32gui.ClientToScreen(hwnd, (0, 0))
    dpi, awareness = _window_dpi(hwnd)
    if awareness == 2:
        return win32gui.ScreenToClient(hwnd, screen_point), dpi, awareness
    convert = ctypes.windll.user32.PhysicalToLogicalPointForPerMonitorDPI
    convert.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    convert.restype = wintypes.BOOL
    point = wintypes.POINT(*screen_point)
    base = wintypes.POINT(*origin)
    if not convert(hwnd, ctypes.byref(point)) or not convert(hwnd, ctypes.byref(base)):
        raise RuntimeError("目标窗口 DPI 坐标转换失败")
    return (point.x - base.x, point.y - base.y), dpi, awareness


def _post_click(hwnd, point, hold):
    pos = win32api.MAKELONG(*point)
    win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, pos)
    # Allow the target's UI update to process the move before pressing.
    time.sleep(0.10)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, pos)
    try:
        time.sleep(hold)
    finally:
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, pos)


def click(hwnd, pid, point, expected_size, mode, hold=0.05):
    ox, oy, w, h = validate_window(hwnd, pid)
    x, y = point
    if (w, h) != expected_size or not (0 <= x < w and 0 <= y < h):
        raise RuntimeError("窗口尺寸或点击坐标已变化，请重新取点")
    if mode not in ("post", "hybrid", "foreground"):
        raise ValueError("未知点击方式")
    if mode == "foreground" and not foreground(hwnd):
        raise RuntimeError("前台测试需要游戏拥有焦点")
    screen_point = win32gui.ClientToScreen(hwnd, (x, y))
    receiver = _receiving_window(hwnd, pid, screen_point)
    local_point, dpi, awareness = _logical_client_point(receiver, screen_point)
    if not all(-32768 <= v <= 32767 for v in local_point):
        raise RuntimeError("窗口消息坐标超出范围")
    original = win32api.GetCursorPos()
    detail = (
        f"客户区原点=({ox}, {oy}) 尺寸={w}x{h} "
        f"取点={point} 屏幕={screen_point} "
        f"接收窗口={receiver:#x}/{win32gui.GetClassName(receiver)} "
        f"消息坐标={local_point} DPI={dpi} awareness={awareness} "
        f"原鼠标={original}"
    )
    if mode == "post":
        _post_click(receiver, local_point, hold)
        return detail + f" 完成时鼠标={win32api.GetCursorPos()}"
    try:
        if mode == "hybrid" and not foreground(hwnd):
            win32gui.PostMessage(hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
            time.sleep(0.02)
        win32api.SetCursorPos(screen_point)
        time.sleep(0.10)
        reached = win32api.GetCursorPos()
        if reached != screen_point:
            raise RuntimeError(f"真实鼠标未到达目标：{reached} / {screen_point}")
        if mode == "hybrid":
            _post_click(receiver, local_point, hold)
        else:
            if not foreground(hwnd) or win32gui.GetAncestor(win32gui.WindowFromPoint(screen_point), 2) != hwnd:
                raise RuntimeError("点击位置被其他窗口覆盖或焦点已变化")
            win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
            try:
                time.sleep(hold)
            finally:
                win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        # Leave the cursor at the target until the release can be processed.
        time.sleep(0.10)
        return detail + f" 移动到={reached} 完成时鼠标={win32api.GetCursorPos()}"
    finally:
        if win32api.GetCursorPos() == screen_point:
            win32api.SetCursorPos(original)
