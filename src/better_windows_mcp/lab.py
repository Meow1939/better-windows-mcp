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

from .desktop import foreground
from .session import Blocked


class Lab:
    def __init__(self):
        self.tag = "BWM-" + secrets.token_hex(5)
        self.hwnd = None

    async def __aenter__(self):
        self.dir = tempfile.TemporaryDirectory(prefix="better-windows-mcp-")
        self.file = Path(self.dir.name) / "state.json"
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
            w = foreground(self.proc.pid, self.hwnd)
            if w.title != self.initial["title"] or list(w.region) != self.initial["region"]:
                raise Blocked("练习窗口标题或物理坐标不匹配。")
            return self
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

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
