"""Lifecycle operations never terminate a PID or touch another app's session."""

import asyncio
import os
import subprocess
import sys
import time

from . import session
from .client import connect
from .session import Blocked


def launch(admin: bool, all_tools: bool):
    args = ["-I", "-m", "better_windows_mcp", "_worker"]
    if all_tools:
        args.append("--all-tools")
    if admin:
        import pywintypes
        from win32com.shell import shell, shellcon

        try:
            return shell.ShellExecuteEx(
                fMask=shellcon.SEE_MASK_NOCLOSEPROCESS,
                lpVerb="runas",
                lpFile=sys.executable,
                lpParameters=subprocess.list2cmdline(args),
                lpDirectory=os.environ["SystemRoot"],
                nShow=0,
            )["hProcess"]
        except pywintypes.error as exc:
            if exc.winerror == 1223:
                raise Blocked("UAC 未获确认或已取消，没有启动管理员实例。") from None
            raise Blocked(f"管理员启动失败，Windows 错误码 {exc.winerror}。") from None
    if (session.integrity(os.getpid()) or 0) >= 12288:
        raise Blocked("当前终端已提权，请改用普通终端或明确指定 --admin。")
    return subprocess.Popen(
        [sys.executable, *args],
        cwd=os.environ["SystemRoot"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
    )


async def start(admin=False, all_tools=False, managed_only=False):
    existing = session.discover(managed_only=managed_only)
    if existing:
        async with connect(existing) as bridge:
            info = bridge.info()
            if admin and (info["input_integrity"] or 0) < 12288:
                raise Blocked("已有较低权限服务。请由其所有者停止后再启动管理员实例。")
            if all_tools and "PowerShell" not in bridge.schemas:
                raise Blocked("已有受限实例。不会自动扩权，请核对 doctor 的工具列表。")
            return {"reused": True, **info}
    child = launch(admin, all_tools)
    limit = time.monotonic() + 60
    while time.monotonic() < limit:
        await asyncio.sleep(0.3)
        if session.MANAGED.exists():
            try:
                worker = session.load(session.MANAGED)
            except Blocked:
                worker = None
            if worker:
                async with connect(worker) as bridge:
                    info = bridge.info()
                    if admin and (info["input_integrity"] or 0) < 12288:
                        raise Blocked("监听进程未通过高完整性校验，请先用 stop 停止。")
                    return {"reused": False, **info}
        if admin:
            import win32event

            exited = win32event.WaitForSingleObject(child, 0) == win32event.WAIT_OBJECT_0
        else:
            exited = child.poll() is not None
        if exited:
            raise Blocked("服务启动进程已退出，请检查安装、身份及凭据目录权限。")
    raise Blocked("未确认启动成功。请用 doctor 核对服务，必要时用 stop 停止本项目实例。")


async def stop():
    if not session.MANAGED.exists():
        return {"stopped": False, "reason": "未发现本项目的托管会话。外部实例保持原状。"}
    worker = session.load(session.MANAGED)
    record = session.read_metadata(session.MANAGED)
    if record["pid"] != worker.pid or record["created"] != worker.created:
        raise Blocked("会话已变化，取消停止。")
    # A per-run signal is checked by the worker that minted the ID, including
    # when its MCP handler is unavailable. Never force-kill an arbitrary PID.
    session.stop_path(record["run_id"]).touch(exist_ok=True)
    for _ in range(100):
        await asyncio.sleep(0.15)
        if not session.MANAGED.exists():
            return {"stopped": True}
    raise Blocked("已发出停止请求，超时仍未确认退出。请检查原进程，勿按旧 PID 强制终止。")
