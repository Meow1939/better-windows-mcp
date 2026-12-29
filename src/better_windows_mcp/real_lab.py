"""Isolated real applications. Never attach to an existing browser or editor."""

import asyncio
import json
import secrets
import subprocess
from pathlib import Path

import psutil
import pywintypes
import win32con
import win32gui as gui
import win32process

from .desktop import foreground, physical_pixels
from .session import Blocked


class RealLab:
    def __init__(self, app, scale, exe: Path, work: Path, bridge):
        self.bridge = bridge
        if (
            app not in ("edge", "chrome", "npp", "code")
            or scale not in (100, 150, 200)
            or (app == "npp" and scale != 100)
        ):
            raise ValueError("Unsupported profile")
        self.app, self.scale = app, scale
        self.exe = exe.resolve(strict=True)
        if (
            self.exe.name.casefold()
            != {
                "edge": "msedge.exe",
                "chrome": "chrome.exe",
                "code": "code.exe",
                "npp": "notepad++.exe",
            }[app]
        ):
            raise Blocked("程序文件名与所选的应用不一致。")
        self.nonce = secrets.token_hex(4)
        self.root = work.resolve() / f"{app}-{scale}-{self.nonce}"
        self.labels = [
            f"Probe{self.nonce}-{s}" + (".html" if app in ("edge", "chrome") else ".txt")
            for s in ["A", "B"]
        ]
        self.hwnd = None

    def launch(self):
        physical_pixels()
        self.root.mkdir(parents=True, exist_ok=False)
        docs = [self.root / label for label in self.labels]
        for doc in docs:
            text = "".join(
                f"{i:03d}   Reading and scrolling   测试阅读  第 {i} 行\n" for i in range(1, 210)
            )
            if self.app in ("edge", "chrome"):
                text = (
                    f'<!doctype html><meta charset="utf-8"><title>{doc.name}</title><script>document.title+=" @"+devicePixelRatio</script><h1>Reading</h1><pre>'
                    + text
                    + "</pre>"
                )
            doc.write_text(text, encoding="utf-8")
        common = [
            f"--user-data-dir={self.root / 'profile'}",
            "--force-renderer-accessibility",
            f"--force-device-scale-factor={self.scale / 100:g}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-sync",
            "--disable-background-networking",
        ]
        if self.app in ("edge", "chrome"):
            args = [*common, "--new-window", *[d.as_uri() for d in docs]]
        if self.app == "npp":
            if not (self.exe.parent / "doLocalConf.xml").exists():
                raise Blocked("请使用独立的 Notepad++ 便携版。")
            args = [
                "-multiInst",
                "-nosession",
                "-noPlugin",
                "-ro",
                "-fullReadOnlySavingForbidden",
                *map(str, docs),
            ]
        if self.app == "code":
            if (self.exe.parent / "data").exists():
                raise Blocked("请使用未创建 data 子目录的独立 Code 发行包。")
            prefs = self.root / "profile/User/settings.json"
            prefs.parent.mkdir(parents=True)
            prefs.write_text(
                json.dumps(
                    {
                        "workbench.startupEditor": "none",
                        "workbench.editor.enablePreview": False,
                        "window.restoreWindows": "none",
                        "update.mode": "none",
                        "telemetry.telemetryLevel": "off",
                        "workbench.tips.enabled": False,
                        "workbench.secondarySideBar.defaultVisibility": "hidden",
                        "editor.accessibilitySupport": "on",
                        "chat.disableAIFeatures": True,
                        "editor.minimap.enabled": False,
                        "window.title": "$" + "{activeEditorShort} - BWM",
                        "extensions.autoCheckUpdates": False,
                        "extensions.autoUpdate": False,
                        "workbench.editor.showTabs": "multiple",
                    }
                ),
                encoding="utf-8",
            )
            args = [
                *common,
                f"--extensions-dir={self.root / 'extensions'}",
                "--disable-extensions",
                "--new-window",
                "--sync",
                "off",
                "--skip-welcome",
                "--skip-sessions-welcome",
                "--skip-release-notes",
                "--disable-updates",
                "--disable-telemetry",
                "--disable-crash-reporter",
                "--use-inmemory-secretstorage",
                "--skip-add-to-recently-opened",
                *map(str, docs),
            ]
        self.p = subprocess.Popen(
            [str(self.exe), *args],
            cwd=self.root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.pid = self.p.pid
        self.created = psutil.Process(self.pid).create_time()

    def ismine(self, h):
        return (
            gui.IsWindow(h)
            and win32process.GetWindowThreadProcessId(h)[1] == self.pid
            and self.p.poll() is None
            and psutil.Process(self.pid).create_time() == self.created
            and Path(psutil.Process(self.pid).exe()).samefile(self.exe)
        )

    def validate(self):
        if not self.ismine(self.hwnd):
            raise Blocked("练习进程已更换。")
        w = foreground(self.pid, self.hwnd)
        if sum(label in w.title for label in self.labels) != 1:
            raise Blocked("不属于本次测试文档。")
        return w

    async def _prepare(self):
        # Give Windows a launcher it can identify as belonging to this test.
        # Only the launcher's own empty client area may receive this activation.
        physical_pixels()
        h = gui.CreateWindowEx(
            win32con.WS_EX_TOPMOST,
            "BUTTON",
            "Windows MCP  ·  Preparing test",
            win32con.WS_CAPTION | win32con.WS_VISIBLE | win32con.WS_POPUP,
            120,
            82,
            390,
            95,
            0,
            0,
            0,
            None,
        )
        try:
            gui.UpdateWindow(h)
            for count in (0, 1):
                gui.PumpWaitingMessages()
                if gui.GetForegroundWindow() == h:
                    break
                point = gui.ClientToScreen(h, (110, 28))
                if gui.WindowFromPoint(point) != h:
                    raise Blocked("准备窗口被遮挡。")
                await self.bridge.call("Click", loc=list(point), clicks=count)
                gui.PumpWaitingMessages()
                await asyncio.sleep(0.2)
            if gui.GetForegroundWindow() != h:
                raise Blocked("无法取得启动窗口焦点。")
            self.launch()
            for _ in range(18):
                gui.PumpWaitingMessages()
                await asyncio.sleep(0.1)
        finally:
            gui.DestroyWindow(h)
            await self.bridge.release()

    async def __aenter__(self):
        await self._prepare()
        try:
            for _ in range(130):
                found = []

                def scan(h, _, found=found):
                    if (
                        gui.IsWindowVisible(h)
                        and self.ismine(h)
                        and any(s in gui.GetWindowText(h) for s in self.labels)
                    ):
                        found.append(h)
                    return True

                gui.EnumWindows(scan, None)
                if len(found) == 1:
                    self.hwnd = found[0]
                    break
                if self.p.poll() is not None:
                    raise Blocked("独立测试进程提前退出。")
                await asyncio.sleep(0.2)
            if not self.hwnd:
                raise Blocked("找不到已启动的测试窗口。")
            await asyncio.sleep(1.0)
            if gui.GetWindowPlacement(self.hwnd)[1] == win32con.SW_SHOWMAXIMIZED:
                gui.ShowWindow(self.hwnd, win32con.SW_RESTORE)
            try:
                gui.SetForegroundWindow(self.hwnd)
            except pywintypes.error:
                pass
            await asyncio.sleep(1.2)
            gui.SetWindowPos(
                self.hwnd, win32con.HWND_TOPMOST, 100, 55, 1700, 905, win32con.SWP_SHOWWINDOW
            )
            await asyncio.sleep(0.2)
            for clicks in (0, 1):
                if gui.GetForegroundWindow() == self.hwnd:
                    break
                left, top, right, bottom = gui.GetClientRect(self.hwnd)
                point = None
                for x, y in ((50, 60), (25, 55), (80, 55), (50, 75), (25, 70), (80, 70)):
                    candidate = gui.ClientToScreen(self.hwnd, (right * x // 100, bottom * y // 100))
                    child = gui.WindowFromPoint(candidate)
                    if child and gui.GetAncestor(child, 2) == self.hwnd:
                        point = candidate
                        break
                if not point:
                    raise Blocked("找不到属于练习窗口的可见文档区域。")
                hit = gui.WindowFromPoint(point)
                if (
                    not self.ismine(self.hwnd)
                    or not gui.IsWindowEnabled(self.hwnd)
                    or not hit
                    or gui.GetAncestor(hit, 2) != self.hwnd
                    or self.nonce not in gui.GetWindowText(self.hwnd)
                ):
                    raise Blocked("测试窗口被遮挡或已改变。")
                await self.bridge.call("Click", loc=list(point), clicks=clicks)
                await asyncio.sleep(0.3)
            self.validate()
            await self.bridge.release()
            await asyncio.sleep(0.25)
            self.validate()
            return self
        except BaseException:
            await self.__aexit__(None, None, None)
            raise

    async def __aexit__(self, *args):
        try:
            await self.bridge.release()
        finally:
            await self.close_window()

    async def close_window(self):
        if self.hwnd and self.ismine(self.hwnd):
            gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            for _ in range(15):
                if not gui.IsWindow(self.hwnd):
                    break
                await asyncio.sleep(0.15)
        if self.p.poll() is None and not self.hwnd:

            def cleanup(h, _):
                if self.ismine(h) and gui.IsWindowVisible(h):
                    gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
                return True

            gui.EnumWindows(cleanup, None)
