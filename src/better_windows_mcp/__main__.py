"""Console entry point."""

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from importlib import metadata
from pathlib import Path

from .session import MANAGED, Blocked, discover


def environment():
    ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    version = subprocess.run(
        [
            str(ps),
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "$PSVersionTable.PSVersion.ToString()",
        ],
        capture_output=True,
        text=True,
        timeout=8,
    ).stdout.strip()
    return {
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "powershell": version,
        "pwsh": shutil.which("pwsh"),
        "windows_mcp_module": str(metadata.distribution("windows-mcp").locate_file("windows_mcp")),
        "windows_mcp_on_path": shutil.which("windows-mcp"),
        "local_packages": {k: metadata.version(k) for k in ("windows-mcp", "fastmcp", "mcp")},
    }


async def dispatch(args):
    from .client import connect
    from .lifecycle import start, stop

    if args.command == "start":
        return await start(args.admin, args.all_tools, args.managed_only)
    if args.command == "stop":
        return await stop()
    if args.command == "doctor":
        env = environment()
        session = discover()
        if not session:
            return {**env, "connected": False, "next": "better-windows-mcp start"}
        async with connect(session) as bridge:
            result = {**env, "connected": True, "managed": session.path == MANAGED, **bridge.info()}
            if args.schemas:
                result["schemas"] = bridge.schemas
            return result
    if args.command == "demo":
        from .demo import exercise

        async with connect() as bridge:
            return await exercise(bridge, args.output)
    if args.command == "benchmark":
        from .benchmark import benchmark
        from .session import load

        if not MANAGED.exists():
            raise Blocked("请先启动与 benchmark 权限选项匹配的托管服务。")
        async with connect(load(MANAGED)) as bridge:
            return await benchmark(
                bridge,
                args.output,
                args.pairs,
                resume_from=args.resume_from,
                standard=args.standard,
            )
    if args.command == "real-benchmark":
        from contextlib import AsyncExitStack

        from .real_benchmark import benchmark
        from .real_report import export
        from .session import LEGACY, load

        if not MANAGED.exists():
            raise Blocked("请先启动 0.9.1 托管服务。")
        profiles = []
        for name in ("npp", "edge", "code"):
            exe = getattr(args, name)
            if exe is not None:
                for scale in [100] if name == "npp" else args.scales:
                    profiles.append((name, scale, exe))
        if not profiles:
            raise Blocked("请至少指定一个可信应用可执行文件。")
        async with AsyncExitStack() as stack:
            bridge = await stack.enter_async_context(connect(load(MANAGED)))
            setup = bridge
            if args.external_activation:
                if not LEGACY.exists():
                    raise Blocked("未找到指定的外部会话。")
                setup = await stack.enter_async_context(connect(load(LEGACY)))
            rows = await benchmark(bridge, setup, profiles, args.output, args.pairs)
        export(rows, args.output)
        return {"pairs": len(rows) // 2, "output": str(args.output)}


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(prog="better-windows-mcp", description="更好的 Windows MCP")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="核对进程、认证和实际工具").add_argument(
        "--schemas", action="store_true"
    )
    start = sub.add_parser("start", help="优先复用，必要时在本机启动")
    start.add_argument("--admin", action="store_true", help="需要时通过 UAC 以管理员身份启动")
    start.add_argument(
        "--managed-only", action="store_true", help="只复用本项目实例，不连接外部版本"
    )
    start.add_argument("--all-tools", action="store_true", help="新建实例时显式启用完整上游工具集")
    sub.add_parser("stop", help="仅停止本项目托管的实例")
    bench = sub.add_parser("benchmark", help="在真实练习窗口交替对照原版与增强策略")
    bench.add_argument("--pairs", type=int, default=6, choices=range(1, 31))
    bench.add_argument("--standard", action="store_true", help="仅允许普通权限实例，单独评测")
    bench.add_argument("--output", type=Path, required=True, help="全新的基准测试结果目录")
    bench.add_argument("--resume-from", type=Path, help="续跑同一计划，保留旧目录中的完整配对")
    real = sub.add_parser("real-benchmark", help="用独立本地文档测试真实应用，独占交互桌面")
    real.add_argument("--code", type=Path, help="独立 VS Code ZIP 的 Code.exe")
    real.add_argument("--edge", type=Path, help="Microsoft Edge 的 msedge.exe")
    real.add_argument("--npp", type=Path, help="专用 Notepad++ 便携版程序")
    real.add_argument("--output", type=Path, required=True)
    real.add_argument(
        "--scales", type=int, nargs="+", choices=(100, 150, 200), default=[100, 150, 200]
    )
    real.add_argument("--pairs", type=int, choices=range(1, 13), default=4)
    real.add_argument(
        "--external-activation",
        action="store_true",
        help="只用现有外部实例激活测试窗口，计时操作均用托管实例",
    )
    sub.add_parser("demo", help="真实操作独立练习窗口").add_argument(
        "--output", type=Path, help="全新的截图及报告目录"
    )
    serve = sub.add_parser("serve", help="以 stdio 提供目标受限的 MCP 服务")
    target = serve.add_mutually_exclusive_group(required=True)
    target.add_argument("--pid", type=int)
    target.add_argument("--app", help="前台可执行文件名，如 notepad.exe")
    if len(sys.argv) > 1 and sys.argv[1] == "_worker":
        sub.add_parser("_worker").add_argument("--all-tools", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "_worker":
            from .worker import run

            run(args.all_tools)
        elif args.command == "serve":
            from .server import create_server

            create_server(args.pid, args.app).run(transport="stdio", show_banner=False)
        else:
            result = asyncio.run(dispatch(args))
            print(json.dumps(result, ensure_ascii=False, indent=2))
            if result.get("connected") is False or result.get("missing"):
                return 1
    except Blocked as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print(
            f"操作中断 ({type(exc).__name__})，请检查环境、会话文件权限和实际连接。",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
