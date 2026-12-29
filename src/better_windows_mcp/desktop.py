"""Read-only Win32 checks. Input always goes through the Windows MCP server."""

import ctypes as ct
import os
from ctypes import wintypes as wt
from dataclasses import dataclass

import psutil
import win32api
import win32gui as gui
import win32process
import win32ts

from .session import Blocked, integrity

user32 = ct.WinDLL("user32", use_last_error=True)


def physical_pixels():
    if not user32.SetThreadDpiAwarenessContext(ct.c_void_p(-4)):
        raise Blocked("无法设置线程 DPI 感知。")


class ThreadInfo(ct.Structure):
    _fields_ = (
        [("cbSize", wt.DWORD), ("flags", wt.DWORD)]
        + [(name, wt.HWND) for name in ("active", "focus", "capture", "menu", "move", "caret")]
        + [("rect", wt.RECT)]
    )


def focused(thread):
    info = ThreadInfo()
    info.cbSize = ct.sizeof(info)
    if not user32.GetGUIThreadInfo(thread, ct.byref(info)):
        return None
    return info.focus


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    created: float
    title: str
    region: tuple[int, int, int, int]
    dpi: int
    focus: int | None
    level: int | None


def foreground(pid: int, expected_hwnd: int | None = None) -> Window:
    physical_pixels()
    hwnd = gui.GetForegroundWindow()
    if not hwnd or (expected_hwnd and hwnd != expected_hwnd):
        raise Blocked("前台窗口已改变，检查弹窗或人工操作。")
    thread, owner = win32process.GetWindowThreadProcessId(hwnd)
    if owner != pid:
        raise Blocked("前台进程与授权目标不符，请先将目标窗口置于前台。")
    if not gui.IsWindowEnabled(hwnd) or not gui.IsWindowVisible(hwnd) or gui.IsIconic(hwnd):
        raise Blocked("窗口不可见、已最小化或处于禁用状态。")
    l, t, r, b = gui.GetClientRect(hwnd)
    x, y = gui.ClientToScreen(hwnd, (l, t))
    right, bottom = gui.ClientToScreen(hwnd, (r, b))
    vx, vy, vw, vh = [win32api.GetSystemMetrics(i) for i in (76, 77, 78, 79)]
    bounds = (max(x, vx), max(y, vy), min(right, vx + vw), min(bottom, vy + vh))
    if bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
        raise Blocked("目标客户区不在可见桌面。")
    return Window(
        hwnd,
        pid,
        psutil.Process(pid).create_time(),
        gui.GetWindowText(hwnd),
        bounds,
        user32.GetDpiForWindow(wt.HWND(hwnd)),
        focused(thread),
        integrity(pid),
    )


def pixel_to_screen(point, region, size):
    """Map a non-letterboxed capture into virtual desktop pixels, including negative origins."""
    x, y = point
    w, h = size
    l, t, r, b = region
    if not (0 <= x < w and 0 <= y < h and l < r and t < b):
        raise Blocked("点位超出截图。")
    return l + x * (r - l) // w, t + y * (b - t) // h


def _owns_surface(window, child):
    pid = win32process.GetWindowThreadProcessId(child)[1]
    if pid == window.pid:
        return True
    try:
        surface = psutil.Process(pid)
        owner = psutil.Process(window.pid)
        return (
            surface.ppid() == window.pid
            and owner.create_time() == window.created
            and surface.create_time() >= window.created
            and os.path.samefile(surface.exe(), owner.exe())
            and "--type=gpu-process" in surface.cmdline()
        )
    except psutil.Error, OSError:
        return False


def check_hit(window, point, input_pid, *, require_edit=False, verified_tab=False):
    physical_pixels()
    if foreground(window.pid, window.hwnd) != window:
        raise Blocked("前台、焦点、标题或位置已变化，重新观察。")
    if win32ts.ProcessIdToSessionId(window.pid) != win32ts.ProcessIdToSessionId(input_pid):
        raise Blocked("输入进程与目标处于不同 Windows 会话。")
    source = integrity(input_pid)
    if source is None or window.level is None or source < window.level:
        raise Blocked("完整性级别未知或输入进程权限不足，请检查 UIPI。")
    x, y = point
    l, t, r, b = window.region
    if not (l <= x < r and t <= y < b):
        raise Blocked("拒绝在目标客户区以外操作。")
    hit = gui.WindowFromPoint((x, y))
    if not hit or gui.GetAncestor(hit, 2) != window.hwnd or not gui.IsWindowEnabled(hit):
        raise Blocked("落点有遮挡、被禁用或不属于目标窗口。")
    # WindowFromPoint skips disabled controls and may report their parent.
    child = gui.ChildWindowFromPointEx(window.hwnd, gui.ScreenToClient(window.hwnd, (x, y)), 1)
    if child and not gui.IsWindowEnabled(child):
        # Edge can place a disabled, transparent D3D surface over enabled
        # accessible tabs. Only accept it after a matching UIA hit test.
        if not (
            verified_tab
            and not require_edit
            and hit == window.hwnd
            and gui.GetClassName(hit) == "Chrome_WidgetWin_1"
            and gui.GetClassName(child) == "Intermediate D3D Window"
            and gui.GetWindowLong(child, -20) & 0x20
            and _owns_surface(window, child)
        ):
            raise Blocked("落点对应的子控件处于禁用状态。")
    if require_edit:
        cls = gui.GetClassName(hit).lower()
        if hit != window.focus or not (
            cls == "edit" or cls.startswith(("windowsforms10.edit.", "richedit"))
        ):
            raise Blocked("仅允许向已聚焦的原生编辑框输入，请先点击并核对焦点。")
        if gui.GetWindowLong(hit, -16) & (0x20 | 0x800):
            raise Blocked("禁止操作密码框或只读编辑框。")
    return hit
