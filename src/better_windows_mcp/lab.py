"""Isolated WinForms test oracle. No test input is sent to business windows."""

import asyncio
import json
import os
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

import pywintypes
import win32con
import win32gui
import win32process

from .desktop import foreground, physical_pixels
from .session import Blocked


class Lab:
    def __init__(self, *, bridge=None, scenarios=False):
        self.bridge = bridge
        self.scenarios = scenarios
        self.tag = "BWM-" + secrets.token_hex(5)
        self.hwnd = None

    async def __aenter__(self):
        self.dir = tempfile.TemporaryDirectory(prefix="better-windows-mcp-")
        self.file = Path(self.dir.name) / "state.json"
        self.control = Path(self.dir.name) / "scenario.txt"
        if self.scenarios:
            self.control.write_text("normal", encoding="ascii")
        ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        self.proc = subprocess.Popen(
            [
                str(ps),
                "-NoProfile",
                "-NonInteractive",
                "-STA",
                "-ExecutionPolicy",
                "RemoteSigned",
                "-File",
                str(Path(__file__).with_name("fixture.ps1")),
                "-StateFile",
                str(self.file),
                "-Tag",
                self.tag,
                *(["-ControlFile", str(self.control)] if self.scenarios else []),
            ],
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            self.initial = await self.wait(
                lambda s: s["pid"] == self.proc.pid and self.tag in s["title"], 12
            )
            self.hwnd = self.initial["hwnd"]
            if win32process.GetWindowThreadProcessId(self.hwnd)[1] != self.proc.pid:
                raise Blocked("练习窗口进程不匹配。")
            if win32gui.GetForegroundWindow() != self.hwnd:
                try:
                    win32gui.SetForegroundWindow(self.hwnd)
                except pywintypes.error:
                    pass  # The OS may deny foreground activation.
                for _ in range(20):
                    if win32gui.GetForegroundWindow() == self.hwnd:
                        break
                    await asyncio.sleep(0.15)
            if self.bridge is not None and win32gui.GetForegroundWindow() != self.hwnd:
                await self.activate()
            w = foreground(self.proc.pid, self.hwnd)
            if w.title != self.initial["title"] or list(w.region) != self.initial["region"]:
                raise Blocked("练习窗口标题或物理坐标不匹配。")
            return self
        except BaseException:
            try:
                if self.bridge:
                    await self.bridge.release()
            finally:
                await self.__aexit__(None, None, None)
            raise

    async def activate(self):
        """Activate only our visible title strip. Re-check after any consent prompt."""
        physical_pixels()
        left, top, right, bottom = self.initial["region"]
        point = (left + (right - left) // 4, top + (bottom - top) // 16)
        for clicks in (0, 1):
            hit = win32gui.WindowFromPoint(point)
            if (
                not hit
                or win32gui.GetAncestor(hit, 2) != self.hwnd
                or win32process.GetWindowThreadProcessId(hit)[1] != self.proc.pid
                or win32gui.GetWindowText(self.hwnd) != self.initial["title"]
                or win32gui.ClientToScreen(self.hwnd, (0, 0)) != (left, top)
            ):
                raise Blocked("练习窗口被遮挡或移动，停止激活。")
            if win32gui.GetForegroundWindow() == self.hwnd:
                return
            await self.bridge.call("Click", loc=list(point), clicks=clicks)
            await asyncio.sleep(0.25)

    async def wait(self, predicate, seconds=4):
        limit = time.monotonic() + seconds
        while time.monotonic() < limit:
            if self.proc.poll() is not None:
                raise Blocked("练习窗口提前退出，请检查 Windows PowerShell 脚本执行策略。")
            try:
                state = json.loads(self.file.read_text(encoding="utf-8-sig"))
                if predicate(state):
                    return state
            except FileNotFoundError, PermissionError:
                pass
            await asyncio.sleep(0.08)
        raise Blocked("独立窗口状态未达到预期，已停止，未重试动作。")

    async def scenario(self, name):
        if not self.scenarios or name not in {"normal", "swap", "disabled", "reset"}:
            raise ValueError("unknown lab scenario")
        tmp = self.control.with_suffix(".tmp")
        tmp.write_text(name, encoding="ascii")
        # The form briefly holds a non-delete-sharing file handle while reading.
        # Only retry metadata replacement, never an input or a desktop action.
        for attempt in range(10):
            try:
                tmp.replace(self.control)
                break
            except PermissionError as exc:
                if exc.winerror not in (5, 32) or attempt == 9:
                    raise
                await asyncio.sleep(0.02)
        return await self.wait(lambda state: state.get("scenario") == name)

    async def __aexit__(self, *args):
        if self.proc.poll() is None:
            if (
                self.hwnd
                and win32gui.IsWindow(self.hwnd)
                and win32process.GetWindowThreadProcessId(self.hwnd)[1] == self.proc.pid
            ):
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            try:
                await asyncio.to_thread(self.proc.wait, 2)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                await asyncio.to_thread(self.proc.wait, 2)
        self.dir.cleanup()
