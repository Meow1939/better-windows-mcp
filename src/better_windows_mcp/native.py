"""Short-lived preflight for simple WinForms. All writes still go to Windows MCP."""

import ctypes as ct
from ctypes import wintypes as wt

import pywintypes
import win32gui as gui

from .desktop import user32


def _query(hwnd, message, size=0, address=0):
    value = ct.c_size_t()
    # SMTO_BLOCK | SMTO_ABORTIFHUNG. Avoid waiting on an unresponsive UI.
    if not user32.SendMessageTimeoutW(
        wt.HWND(hwnd), message, wt.WPARAM(size), wt.LPARAM(address), 3, 50, ct.byref(value)
    ):
        raise OSError("control not responding")
    return value.value


def _state(hwnd, kind, style):
    if kind == "listbox":
        return tuple(_query(hwnd, msg) for msg in (0x018B, 0x018E, 0x0188))  # count, top, current
    if kind == "edit" and style & 0x20:
        raise ValueError("password control")
    # Keep only a process-local equality value, never the contents.
    buf = ct.create_unicode_buffer(1025)
    count = _query(hwnd, 0x000D, len(buf), ct.addressof(buf))  # WM_GETTEXT
    if count >= len(buf) - 1:
        raise ValueError("long control text")
    return hash(buf.value)


def form_state(window):
    """Return None unless all visible child windows are simple, direct WinForms children."""
    try:
        if not gui.GetClassName(window.hwnd).lower().startswith("windowsforms10.window."):
            return None
        children = []
        gui.EnumChildWindows(window.hwnd, lambda h, _: children.append(h) or True, None)
        if not 0 < len(children) <= 64:
            return None
        result = {}
        for h in children:
            if not gui.IsWindowVisible(h):
                continue
            cls = gui.GetClassName(h).lower().split(".")
            if len(cls) < 3 or cls[0] != "windowsforms10" or gui.GetParent(h) != window.hwnd:
                return None
            kind = cls[1]
            if kind not in ("static", "edit", "button", "listbox"):
                return None
            style = gui.GetWindowLong(h, -16)
            result[h] = (
                kind,
                gui.GetWindowRect(h),
                style,
                gui.IsWindowEnabled(h),
                _state(h, kind, style),
            )
        return result or None
    except OSError, ValueError, pywintypes.error:
        return None


def supports(state, point, action):
    if not state:
        return False
    hit = gui.WindowFromPoint(point)
    if hit not in state:
        return False
    kind, _, _, enabled, _ = state[hit]
    if not enabled:
        return False
    if action.startswith("scroll_"):
        return kind == "listbox"
    if action == "click":
        return kind in {"button", "edit"}
    return kind == "edit"
