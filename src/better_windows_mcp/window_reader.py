"""Read a fresh, single-window Windows MCP semantic tree on its UIA thread."""

import asyncio
import os
from importlib import metadata

from .desktop import foreground
from .session import Blocked, integrity


def available(session, schemas):
    # An external endpoint may have different policy, exclusions or a different
    # renderer. Never infer consent from a locally installed package alone.
    return (
        getattr(session, "window_reader", False) is True
        and "Snapshot" in schemas
        and not os.environ.get("WINDOWS_MCP_EXCLUDE_PROCESSES")
        and os.environ.get("BETTER_WINDOWS_MCP_READER", "auto") == "auto"
        and metadata.version("windows-mcp") == "0.9.1"
    )


def _load():
    from windows_mcp.infrastructure.thread_affinity import run_uia_affine

    return run_uia_affine


def _desktop():
    from windows_mcp.desktop.service import Desktop

    return Desktop()


def _prime():
    # Only import dependencies. Never retain the Desktop or a previous tree.
    _desktop()


def _capture(w):
    desktop = _desktop()
    from windows_mcp.desktop.utils import remove_private_use_chars, repair_surrogates

    if foreground(w.pid, w.hwnd) != w:
        raise Blocked("读取线程启动前窗口已改变。")
    state = desktop.tree.get_state(w.hwnd, [], use_dom=False)
    if foreground(w.pid, w.hwnd) != w:
        raise Blocked("读取目标窗口期间焦点或界面已变化。")
    if not state.status or state.truncated or state.failed_handles or not state.semantic_tree_root:
        return None
    return repair_surrogates(remove_private_use_chars(state.semantic_tree_to_string()))


class WindowReader:
    def __init__(self):
        self.run = None
        self.disabled = False
        self.lock = asyncio.Lock()

    async def _invoke(self, func, *args):
        async with self.lock:
            if self.disabled:
                return None
            try:
                if self.run is None:
                    self.run = await asyncio.to_thread(_load)
                async with asyncio.timeout(2.5):
                    return await self.run(func, *args)
            except Blocked:
                raise
            except TimeoutError:
                # A cancelled COM task may still be executing. Do not race it
                # with a second read or dispatch the pending action.
                self.disabled = True
                raise Blocked("窗口读取超时。停止当前操作，请核对窗口后重新观察。") from None
            except Exception:
                # Unavailable private API, COM/provider error etc. Fall back to
                # the real service without exposing exception data or UI text.
                self.disabled = True
                return None

    async def prime(self):
        await self._invoke(_prime)
        return not self.disabled

    async def capture(self, w):
        if self.disabled or w.level is None:
            return None
        client_level = integrity(os.getpid())
        if client_level is None or client_level < w.level:
            return None
        return await self._invoke(_capture, w)
