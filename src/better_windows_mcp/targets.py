"""Narrow, explicit observation scopes for tab selection and read-only scrolling."""

import os
import re
from dataclasses import dataclass

from .desktop import foreground
from .scintilla import read_view
from .session import Blocked, integrity


@dataclass(frozen=True)
class Tab:
    name: str
    rect: tuple[int, int, int, int]
    selected: bool
    runtime: tuple[int, ...]

    @property
    def point(self):
        left, top, right, bottom = self.rect
        return (left + right) // 2, (top + bottom) // 2


def _document(name):
    # Edge appends live memory usage to the accessible name on activation.
    # Use solely for postconditions, never for choosing a destination.
    return re.sub(r" - (?:内存使用量|Memory usage) - [0-9.,]+ [KMGT]B$", "", name)


def _tabs(w):
    # Query only this HWND on the same thread that owns the upstream COM apartment.
    from windows_mcp.uia.core import _AutomationClient

    if foreground(w.pid, w.hwnd) != w:
        raise Blocked("读取前窗口改变。")
    ui = _AutomationClient.instance().IUIAutomation
    node = ui.ElementFromHandle(w.hwnd)
    cache = ui.CreateCacheRequest()
    for prop in (30000, 30001, 30002, 30003, 30005, 30010, 30022, 30079):
        cache.AddProperty(prop)
    # ControlType == TabItem, with SelectionItem.IsSelected.
    items = node.FindAllBuildCache(4, ui.CreatePropertyCondition(30003, 50019), cache)
    if not 1 <= items.Length <= 128:
        raise Blocked("没有可核对的标签页或标签页过多。")
    result = []
    for index in range(items.Length):
        t = items.GetElement(index)
        if t.CachedProcessId != w.pid or t.CachedIsOffscreen or not t.CachedIsEnabled:
            continue
        r = t.CachedBoundingRectangle
        rect = (r.left, r.top, r.right, r.bottom)
        name = t.CachedName
        selected = t.GetCachedPropertyValue(30079)
        if not name or not name.isprintable() or len(name) > 512 or not isinstance(selected, bool):
            continue
        if r.right - r.left < 20 or r.bottom - r.top < 10:
            continue
        tab = Tab(name, rect, selected, tuple(t.GetCachedPropertyValue(30000)))
        x, y = tab.point
        l, top, right, b = w.region
        if tab.runtime and l <= x < right and top <= y < b:
            result.append(tab)
    if not result or foreground(w.pid, w.hwnd) != w:
        raise Blocked("无有效标签页或窗口在读取期间改变。")
    return tuple(result)


def _tab_hit(w, tab):
    from comtypes.gen import UIAutomationClient as U
    from windows_mcp.uia.core import _AutomationClient

    if foreground(w.pid, w.hwnd) != w:
        raise Blocked("命中核验前窗口改变。")
    ui = _AutomationClient.instance().IUIAutomation
    node = ui.ElementFromPoint(U.tagPOINT(*tab.point))
    for _ in range(5):
        if (
            not node
            or node.CurrentProcessId != w.pid
            or not node.CurrentIsEnabled
            or node.CurrentIsOffscreen
        ):
            return False
        kind = node.CurrentControlType
        if kind == 50019:
            r = node.CurrentBoundingRectangle
            return (
                tuple(node.GetRuntimeId()) == tab.runtime
                and node.CurrentName == tab.name
                and (r.left, r.top, r.right, r.bottom) == tab.rect
            )
        if kind not in (50020, 50026, 50006):
            return False
        node = ui.ControlViewWalker.GetParentElement(node)
    return False


async def tab_hit(bridge, w, tab):
    if not await bridge.reader._invoke(_tab_hit, w, tab):
        raise Blocked("实际落点不是已核验的标签，或命中了其他控件。")


async def read_scope(bridge, w, scope):
    if not bridge.reader or bridge.reader.disabled:
        raise Blocked("局部读取不可用。请恢复默认窗口读取。")
    bridge.session.verify()
    level = integrity(os.getpid())
    if w.level is None or level is None or level < w.level:
        raise Blocked("目标窗口权限高于局部读取进程。")
    if scope == "scintilla":
        return read_view(w)
    if scope != "tabs":
        raise Blocked("未知目标范围。")
    tabs = await bridge.reader._invoke(_tabs, w)
    if not tabs:
        raise Blocked("无法核对标签页，停止操作。")
    return tabs


def public_targets(scope, state):
    if scope == "tabs":
        return [
            {"ref": index, "name": tab.name, "rect": tab.rect, "selected": tab.selected}
            for index, tab in enumerate(state)
        ]
    return [
        {
            "ref": 0,
            "rect": state.rect,
            "first_visible": state.top,
            "lines": state.lines,
            "position_bytes": state.position,
            "length_bytes": state.length,
            "readonly": state.readonly,
            "zoom": state.zoom,
            "modified": state.modified,
        }
    ]


def select(scope, state, ref, action):
    if type(ref) is not int or ref < 0:
        raise Blocked("需要当前观察给出的控件编号。")
    if scope == "tabs":
        if action != "click" or ref >= len(state):
            raise Blocked("标签范围仅允许点击一个有效标签。")
        tab = state[ref]
        if tab.selected or sum(item.name == tab.name for item in state) != 1:
            raise Blocked("标签已选中或名称不唯一。")
        return tab.point
    if ref != 0 or action not in ("scroll_up", "scroll_down"):
        raise Blocked("编辑区范围仅允许滚动。")
    return state.point


def confirmed(scope, before, after, ref, action):
    if scope == "tabs":
        target = before[ref]
        matches = [t for t in after if _document(t.name) == _document(target.name)]
        return len(matches) == 1 and matches[0].selected and matches[0].runtime == target.runtime
    return (
        before.hwnd == after.hwnd
        and before.rect == after.rect
        and before.length == after.length
        and before.lines == after.lines
        and before.readonly == after.readonly
        and before.zoom == after.zoom
        and before.modified == after.modified
        and before.position == after.position
        and (after.top > before.top if action == "scroll_down" else after.top < before.top)
    )
