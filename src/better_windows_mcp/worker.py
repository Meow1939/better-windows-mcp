"""Private worker process for the optional, locally managed Windows MCP."""

import asyncio
import os
import secrets
import socket
from contextlib import contextmanager

HOST = "127.0.0.1"
DESKTOP_TOOLS = (
    "ControlStatus",
    "DisplayInventory",
    "Snapshot",
    "Screenshot",
    "Click",
    "Type",
    "Scroll",
    "Shortcut",
)


@contextmanager
def _single_instance(user_sid):
    import win32api
    import win32event
    import winerror

    # Object existence is the lock. Windows drops it when the last handle closes.
    mutex = win32event.CreateMutex(None, False, "Global\\BetterWindowsMCP-" + user_sid)
    try:
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            raise RuntimeError("此用户已有托管实例正在启动或运行。")
        yield
    finally:
        mutex.Close()


def _guard(app, port, token):
    expected_host = f"{HOST}:{port}".encode("ascii")
    expected_auth = f"Bearer {token}".encode("ascii")

    async def guarded(scope, receive, send):
        if scope["type"] == "lifespan":
            return await app(scope, receive, send)
        if scope["type"] != "http":  # WebSockets are disabled in Uvicorn.
            raise RuntimeError("仅支持 HTTP。")

        headers = [(key.lower(), value) for key, value in scope["headers"]]
        hosts = [v for k, v in headers if k == b"host"]
        auth = [v for k, v in headers if k == b"authorization"]
        client = scope.get("client")
        extra = []
        has_origin = any(k == b"origin" for k, _ in headers)
        if not client or client[0] != HOST or hosts != [expected_host] or has_origin:
            status = 403
        elif len(auth) != 1 or not secrets.compare_digest(auth[0], expected_auth):
            status = 401
            extra = [(b"www-authenticate", b"Bearer")]
        elif scope["path"] != "/mcp":
            status = 404
        else:
            # Neither MCP tools nor the upstream HTTP context need the credential.
            clean = [(k, v) for k, v in headers if k != b"authorization"]
            return await app({**scope, "headers": clean}, receive, send)
        await send({"type": "http.response.start", "status": status, "headers": extra})
        await send({"type": "http.response.body", "body": b""})

    return guarded


def _build_app(all_tools):
    # Set these in the dedicated worker before importing the upstream modules.
    os.environ.update(
        ANONYMIZED_TELEMETRY="false",
        WINDOWS_MCP_DEBUG="false",
        WINDOWS_MCP_PROFILE_SNAPSHOT="false",
        WINDOWS_MCP_WATCHDOG="false",
        FASTMCP_ENV_FILE=os.devnull,
        FASTMCP_DEBUG="false",
        FASTMCP_LOG_ENABLED="false",
        FASTMCP_TELEMETRY_MODE="off",
        FASTMCP_CHECK_FOR_UPDATES="off",
        OTEL_SDK_DISABLED="true",
    )
    from windows_mcp import __main__ as upstream

    # These private hooks are pinned to windows-mcp 0.9.1. Keep its lifespan,
    # desktop consent and takeover middleware intact, without reading global TOML.
    upstream.install_selfpipe_guard()
    mcp = upstream._build_mcp()
    if not all_tools:
        upstream._apply_tool_filter(mcp, list(DESKTOP_TOOLS), None)
    return mcp.http_app(path="/mcp", stateless_http=False)


async def _serve(app, session):
    import psutil
    import uvicorn
    import win32api

    token = secrets.token_urlsafe(32)
    run_id = None
    failed = False

    async def tick():
        # Uvicorn's first notification follows lifespan.startup and listen().
        nonlocal run_id, failed
        try:
            if run_id is None:
                run_id = session.publish(port, token)
            if session.stop_requested(run_id):
                server.should_exit = True
        except OSError, RuntimeError, ValueError, win32api.error, psutil.Error:
            # Shut down via the normal ASGI lifespan even if state IO fails.
            server.should_exit = failed = True

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
        config = uvicorn.Config(
            _guard(app, port, token),
            host=HOST,
            port=port,
            workers=1,
            ws="none",
            lifespan="on",
            proxy_headers=False,
            access_log=False,
            log_config=None,
            log_level="critical",
            callback_notify=tick,
            timeout_notify=0,
            timeout_graceful_shutdown=5,
        )
        server = uvicorn.Server(config)
        try:
            await server.serve(sockets=[sock])
        finally:
            if run_id is not None:
                session.retire(run_id)
        if failed:
            raise RuntimeError("托管会话状态无法写入或核验，服务已停止。")


def run(all_tools: bool = False) -> None:
    """Run in a dedicated Windows process until this session receives a stop request."""
    from . import session

    with _single_instance(session.user_sid()):
        app = _build_app(all_tools)
        asyncio.run(_serve(app, session), loop_factory=asyncio.SelectorEventLoop)
