"""One fresh observation, one bounded action, one independent read-back."""

import asyncio
import io
import re
import secrets
import time
from dataclasses import dataclass
from typing import Literal

from PIL import Image

from .client import Bridge, Snapshot, scoped_tree
from .desktop import Window, check_hit, foreground, pixel_to_screen
from .native import form_state, supports
from .session import Blocked
from .targets import confirmed, public_targets, read_scope, select, tab_hit

Action = Literal["click", "scroll_down", "scroll_up", "type", "clear"]
REF = re.compile(r"^[ │├└─]*\[#(\d+)\][ ]+\((-?\d+),[ ]*(-?\d+)\)", re.MULTILINE)
MAX_AGE = 60


def semantic_tree(tree):
    """Windows MCP samples a different inner point for scroll nodes on each read."""

    def stable(match):
        line = match.string[match.end() :].partition("\n")[0]
        if re.search(r"\[[vh]:-?[\d.]+%\]$", line):
            return match.group(0).split("(")[0] + "(scroll)"
        return match.group(0)

    # A scoped window may have siblings in a full-desktop Snapshot, never
    # in a single-HWND tree. Normalize just that outer connector.
    if tree.startswith(("    ├── window ", "    └── window ")):
        tree = "\n".join(line.removeprefix("    ") for line in tree.split("\n"))
    if tree.startswith("├── window "):
        lines = tree.split("\n")
        lines[0] = "└" + lines[0][1:]
        tree = "\n".join(" " + s[1:] if s.startswith("│   ") else s for s in lines)
    return REF.sub(stable, tree)


@dataclass
class Observation:
    revision: str
    at: float
    window: Window
    snapshot: Snapshot
    native: dict | None = None
    scope: str = "window"
    target: object = None

    def public(self):
        return {
            "scope": self.scope,
            "untrusted_targets": public_targets(self.scope, self.target)
            if self.scope != "window"
            else [],
            "revision": self.revision,
            "title": self.window.title,
            "region": self.window.region,
            "dpi": self.window.dpi,
            "integrity": self.window.level,
            "image_size": self.snapshot.size,
            "reader": self.snapshot.reader,
            "untrusted_ui_tree": self.snapshot.tree[:24000],
            "truncated": len(self.snapshot.tree) > 24000 or not self.snapshot.complete,
        }

    def resolve(self, ref, pixel):
        if (ref is None) == (pixel is None):
            raise Blocked("请提供一个控件编号或截图像素点，二选一。")
        if ref is not None:
            matches = [
                (int(x), int(y))
                for label, x, y in REF.findall(self.snapshot.tree[:24000])
                if int(label) == ref
            ]
            if len(matches) != 1:
                raise Blocked("未找到唯一控件，请重新读取界面。")
            return matches[0]
        if self.snapshot.size is None or len(pixel) != 2:
            raise Blocked("使用图像坐标前，请先带图观察。")
        return pixel_to_screen(pixel, self.window.region, self.snapshot.size)


def plan(action: Action, point, text: str):
    loc = list(point)
    if action != "type" and text:
        raise Blocked("只有 type 可以带入文本。")
    if action == "click":
        return "Click", dict(loc=loc, clicks=1, button="left")
    if action in ("scroll_up", "scroll_down"):
        return "Scroll", dict(loc=loc, type="vertical", direction=action[7:], wheel_times=1)
    if action in ("type", "clear"):
        if action == "type" and (
            not text or len(text) > 256 or not text.isprintable() or "{" in text or "}" in text
        ):
            raise Blocked("请输入 1 至 256 个可打印字符，禁止换行、制表符和按键转义。")
        return "Type", dict(loc=loc, text=text, clear=action == "clear", press_enter=False)
    raise Blocked("不支持的动作。")


def patch_at(snap, pixel):
    x, y = pixel
    with Image.open(io.BytesIO(snap.image)) as image:
        return image.crop((x - 16, y - 16, x + 17, y + 17)).convert("RGB").tobytes()


def expected(tree: str, appears: str, disappears: str) -> bool:
    return (
        bool(tree.strip())
        and (not appears or appears in tree)
        and (not disappears or disappears not in tree)
    )


class Guard:
    def __init__(self, bridge: Bridge, pid: int, *, fast_native=True):
        self.bridge = bridge
        self.pid = pid
        self.last: Observation | None = None
        self.lock = asyncio.Lock()
        self.pinned = None
        self.fast_native = fast_native

    async def _read(self, vision: bool, *, settling=False):
        w = foreground(self.pid)
        identity = (w.hwnd, w.created)
        if self.pinned and self.pinned != identity:
            raise Blocked("目标窗口已更换，请检查弹窗。切换目标需要重启桥接。")
        start_state = form_state(w) if self.fast_native else None
        snap = None
        if not vision and getattr(self.bridge, "reader", None):
            snap = await self.bridge.window_snapshot(w)
            if snap and start_state:
                end_state = form_state(w)
                if end_state != start_state:
                    # A delayed label update can straddle a post-action read.
                    # Discard the entire tree. Never retry input, preflight,
                    # focus changes, timeouts, or an unreadable native state.
                    if not settling or not end_state or w != foreground(self.pid, w.hwnd):
                        raise Blocked("读取期间原生控件已改变，请重新观察。")
                    start_state = end_state
                    snap = await self.bridge.window_snapshot(w)
                    if not snap or form_state(w) != start_state:
                        raise Blocked("回读期间界面持续变化，请核对状态。")
        if snap is None:
            if w != foreground(self.pid, w.hwnd):
                raise Blocked("回退读取前窗口已改变，请重新观察。")
            snap = await self.bridge.snapshot(w.region, vision)
        snap.tree = scoped_tree(snap.tree, w.title)
        if w != foreground(self.pid, w.hwnd):
            raise Blocked("读取期间目标窗口发生改变，请重新观察。")
        self.pinned = identity
        stable = start_state if start_state and start_state == form_state(w) else None
        return Observation(secrets.token_hex(8), time.monotonic(), w, snap, stable)

    async def _focused(self, scope):
        w = foreground(self.pid)
        identity = (w.hwnd, w.created)
        if self.pinned and self.pinned != identity:
            raise Blocked("窗口已更换。")
        state = await read_scope(self.bridge, w, scope)
        if w != foreground(self.pid, w.hwnd):
            raise Blocked("目标窗口在读取时变化。")
        self.pinned = identity
        snap = Snapshot("", None, None, complete=False, reader=scope)
        return Observation(
            secrets.token_hex(8), time.monotonic(), w, snap, scope=scope, target=state
        )

    async def observe(self, vision=False, scope="window"):
        async with self.lock:
            self.last = None
            if scope != "window" and vision:
                raise Blocked("局部模式不提供图像。")
            self.last = (
                await self._read(vision) if scope == "window" else await self._focused(scope)
            )
            return self.last

    async def _focused_action(self, before, ref, action):
        scope = before.scope
        point = select(scope, before.target, ref, action)
        current = await self._focused(scope)
        if before.window != current.window or before.target != current.target:
            raise Blocked("目标状态、坐标或窗口发生变化，禁止使用旧观察。")
        tool, args = plan(action, point, "")
        if scope == "tabs":
            await tab_hit(self.bridge, current.window, current.target[ref])
        check_hit(current.window, point, self.bridge.session.pid, verified_tab=scope == "tabs")
        try:
            await self.bridge.call(tool, **args)
            await asyncio.sleep(0.15)
            after = await self._focused(scope)
        except Exception:
            raise Blocked("动作结果未知，请重新观察，切勿重放。") from None
        ok = confirmed(scope, before.target, after.target, ref, action)
        if ok:
            self.last = after
        return {
            "tool": tool,
            "call_returned": True,
            "preflight": scope,
            "reader_after": scope,
            "ui_expectation": "matched" if ok else "unconfirmed",
            "revision_after": after.revision if ok else None,
            "business_completed": None,
            "untrusted_targets_after": public_targets(scope, after.target),
        }

    async def act(
        self,
        revision: str,
        action: Action,
        *,
        ref: int | None = None,
        pixel: list[int] | None = None,
        text="",
        appears="",
        disappears="",
        after_vision=False,
    ):
        async with self.lock:
            before, self.last = self.last, None
            if not before or before.revision != revision or time.monotonic() - before.at > MAX_AGE:
                raise Blocked("观察已过期或已被使用，请重新观察。")
            if before.scope != "window":
                if pixel is not None or any((text, appears, disappears, after_vision)):
                    raise Blocked("局部范围只支持对应动作和编号。")
                return await self._focused_action(before, ref, action)
            point = before.resolve(ref, pixel)
            tool, args = plan(action, point, text)
            if appears and disappears:
                raise Blocked("一次只检查一个出现或消失条件。")
            check = bool(appears or disappears)
            if check and not before.snapshot.tree:
                raise Blocked("控件树中缺少目标窗口，无法检查变化前的状态。")
            if check and not before.snapshot.complete:
                raise Blocked("控件树不完整，无法确认操作前条件。")
            if check and expected(before.snapshot.tree, appears, disappears):
                raise Blocked("预期条件在操作前已经成立，不重复执行。")
            fast = (
                pixel is None
                and before.snapshot.complete
                and time.monotonic() - before.at < 5
                and supports(before.native, point, action)
            )
            if before.native and form_state(before.window) != before.native:
                raise Blocked("原生控件位置、状态或文字已改变，禁止使用旧观察。")
            current = before if fast else await self._read(pixel is not None)
            if current.window != before.window or semantic_tree(
                current.snapshot.tree
            ) != semantic_tree(before.snapshot.tree):
                raise Blocked("窗口或控件树已变化，原定位失效。")
            if pixel is not None and (
                current.snapshot.size != before.snapshot.size
                or patch_at(current.snapshot, pixel) != patch_at(before.snapshot, pixel)
            ):
                raise Blocked("落点附近图像已变化，禁止使用旧坐标。")
            check_hit(current.window, point, self.bridge.session.pid, require_edit=tool == "Type")
            try:
                await self.bridge.call(tool, **args)
                deadline = time.monotonic() + 2
                while True:
                    await asyncio.sleep(0.05 if fast else 0.18)
                    after = await self._read(after_vision, settling=True)
                    if (
                        not check
                        or expected(after.snapshot.tree, appears, disappears)
                        or time.monotonic() >= deadline
                    ):
                        break
            except Exception:
                raise Blocked(
                    "动作可能已执行，无法可靠回读。请先核查当前状态，切勿重放。"
                ) from None
            verdict = "unchecked"
            if check:
                verdict = (
                    "matched"
                    if expected(after.snapshot.tree, appears, disappears)
                    and (not disappears or after.snapshot.complete)
                    else "unconfirmed"
                )
            # Reuse the read-back for targeting, never as authorization to repeat.
            # The next action still gets a fresh preflight snapshot.
            changed = semantic_tree(before.snapshot.tree) != semantic_tree(after.snapshot.tree)
            if (
                verdict != "unconfirmed"
                and after.snapshot.tree
                and (
                    changed
                    or before.window != after.window
                    or (before.native and after.native and before.native != after.native)
                )
            ):
                self.last = after
            return {
                "tool": tool,
                "preflight": "native" if fast else "uia",
                "reader_after": after.snapshot.reader,
                "call_returned": True,
                "ui_expectation": verdict,
                "revision_after": self.last.revision if self.last else None,
                "tree_changed": changed,
                "business_completed": None,
                "untrusted_ui_tree_after": after.snapshot.tree[:24000],
            }
