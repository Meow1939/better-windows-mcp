"""Read scalar Scintilla state without fetching document text or changing focus."""

import ctypes as ct
import os
from ctypes import wintypes as wt
from dataclasses import dataclass
from enum import IntEnum

import win32gui as gui
import win32process
import win32ts

from .desktop import Window, foreground, user32
from .session import Blocked, integrity


@dataclass(frozen=True)
class ScintillaView:
    """Physical client bounds, visible display row, document lines and byte offsets."""

    hwnd: int
    rect: tuple[int, int, int, int]
    point: tuple[int, int]
    top: int
    lines: int
    position: int
    readonly: bool
    modified: bool
    zoom: int
    length: int


# Scintilla.h, scalar getters only. Messages with pointers are unsafe across processes.
class _Get(IntEnum):
    LENGTH = 2006
    CURRENTPOS = 2008
    READONLY = 2140
    FIRSTVISIBLELINE = 2152
    LINECOUNT = 2154
    MARGINLEFT = 2156
    MARGINRIGHT = 2158
    MODIFY = 2159
    MARGINWIDTHN = 2243
    MARGINS = 2253
    ZOOM = 2374
    FOCUS = 2381


def _scalar(hwnd: int, message: _Get, index: int = 0) -> int:
    result = ct.c_ssize_t()  # LRESULT is signed, notably for negative zoom levels.
    # SMTO_BLOCK | SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT
    if not user32.SendMessageTimeoutW(
        wt.HWND(hwnd), int(message), wt.WPARAM(index), wt.LPARAM(0), 0x23, 80, ct.byref(result)
    ):
        raise Blocked("Scintilla 读取失败或超时。")
    return result.value


def _editor(w: Window) -> int:
    if not w.focus or foreground(w.pid, w.hwnd) != w:
        raise Blocked("窗口或输入焦点已变化。")
    children = []
    gui.EnumChildWindows(w.hwnd, lambda h, _: children.append(h) or True, None)
    editors = [
        h
        for h in children
        if gui.IsWindowVisible(h) and gui.GetClassName(h).casefold() == "scintilla"
    ]
    if len(editors) != 1:
        raise Blocked("需要唯一可见的 Scintilla 编辑器。")
    hwnd = editors[0]
    if (
        hwnd != w.focus
        or not gui.IsWindowEnabled(hwnd)
        or gui.GetAncestor(hwnd, 2) != w.hwnd
        or win32process.GetWindowThreadProcessId(hwnd)[1] != w.pid
        or _scalar(hwnd, _Get.FOCUS) != 1
    ):
        raise Blocked("Scintilla 归属、焦点或启用状态不符。")
    return hwnd


def _sample(w: Window) -> ScintillaView:
    hwnd = _editor(w)
    x, y, right, bottom = gui.GetClientRect(hwnd)
    x, y = gui.ClientToScreen(hwnd, (x, y))
    right, bottom = gui.ClientToScreen(hwnd, (right, bottom))
    l, t, r, b = w.region
    rect = max(l, x), max(t, y), min(r, right), min(b, bottom)
    count = _scalar(hwnd, _Get.MARGINS)
    if not 0 <= count <= 32:
        raise Blocked("Scintilla 边距数量异常。")
    margins = [_scalar(hwnd, _Get.MARGINWIDTHN, i) for i in range(count)]
    left_pad, right_pad = _scalar(hwnd, _Get.MARGINLEFT), _scalar(hwnd, _Get.MARGINRIGHT)
    # Exclude clickable line numbers and folding/marker gutters before clipping.
    start = max(rect[0], x + sum(margins) + left_pad)
    end = min(rect[2], right - right_pad)
    if min(left_pad, right_pad, *margins) < 0 or end - start < 4 or rect[3] - rect[1] < 4:
        raise Blocked("Scintilla 可见文本区不足。")
    point = (start + end) // 2, (rect[1] + rect[3]) // 2
    if gui.WindowFromPoint(point) != hwnd:
        raise Blocked("Scintilla 文本区被遮挡。")
    top = _scalar(hwnd, _Get.FIRSTVISIBLELINE)
    lines = _scalar(hwnd, _Get.LINECOUNT)
    pos = _scalar(hwnd, _Get.CURRENTPOS)
    length = _scalar(hwnd, _Get.LENGTH)
    readonly = _scalar(hwnd, _Get.READONLY)
    modified = _scalar(hwnd, _Get.MODIFY)
    # Display rows can outnumber document lines when wrapping is enabled.
    if top < 0 or lines < 1 or not 0 <= pos <= length or {readonly, modified} - {0, 1}:
        raise Blocked("Scintilla 返回了无效的视图状态。")
    return ScintillaView(
        hwnd,
        rect,
        point,
        top,
        lines,
        pos,
        bool(readonly),
        bool(modified),
        _scalar(hwnd, _Get.ZOOM),
        length,
    )


def read_view(window: Window) -> ScintillaView:
    """Read the uniquely focused editor twice. Refuse changes and ambiguous replies."""
    try:
        pid = os.getpid()
        level = integrity(pid)
        if level is None or window.level is None or level < window.level:
            raise Blocked("无法确认当前读取进程具备足够的完整性级别。")
        if win32ts.ProcessIdToSessionId(pid) != win32ts.ProcessIdToSessionId(window.pid):
            raise Blocked("Scintilla 目标不在当前 Windows 会话。")
        view = _sample(window)
        if view != _sample(window) or foreground(window.pid, window.hwnd) != window:
            raise Blocked("读取期间 Scintilla 状态发生变化，请重新观察。")
        return view
    except Blocked:
        raise
    except Exception:
        raise Blocked("无法安全读取 Scintilla 编辑器。") from None
