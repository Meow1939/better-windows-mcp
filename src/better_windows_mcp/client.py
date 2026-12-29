"""Low-level authorized bridge. The MCP-facing guard exports a narrower interface."""

import base64
import io
import json
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx2
import jsonschema
from PIL import Image

from .session import Blocked, Session, discover, integrity

REQUIRED = {"Snapshot", "Screenshot", "Click", "Type", "Scroll", "ControlStatus"}


def local_http(**options):
    options.update(trust_env=False, follow_redirects=False)
    return httpx2.AsyncClient(**options)


async def probe(session: Session):
    session.verify()
    body = {"jsonrpc": "2.0", "method": "tools/list", "id": 1}
    async with local_http(timeout=5) as http:
        anonymous = await http.post(session.endpoint, json=body)
        if anonymous.status_code not in (401, 403):
            raise Blocked("未能验证匿名访问被拒，已停止连接。")
        origin = await http.post(
            session.endpoint, json=body, headers={"Origin": "https://invalid.example"}
        )
        return {"anonymous": anonymous.status_code, "foreign_origin_anonymous": origin.status_code}


def validate(schemas, name, args):
    if name not in schemas:
        raise Blocked(f"当前实例未提供工具 {name}。")
    try:
        jsonschema.validate(args, schemas[name])
    except jsonschema.ValidationError, jsonschema.SchemaError:
        raise Blocked(f"{name} 参数与实时工具定义不符。") from None


@dataclass
class Snapshot:
    tree: str
    image: bytes | None
    size: tuple[int, int] | None


def decode_tree(text):
    # Some FastMCP releases serialize a text-only list as one JSON string.
    if text.lstrip().startswith(("[", '"')):
        value = json.loads(text)
        text = value[0] if isinstance(value, list) else value
    _, marker, tree = text.partition("UI Tree:\n")
    if not marker:
        raise Blocked("Snapshot 缺少预期的 UI Tree，拒绝使用未知格式。")
    return tree.strip()


def scoped_tree(tree, title):
    # A region filter is geometric. An occluded window can still be in the tree.
    lines = tree.split("\n\n", 1)[0].splitlines()
    groups = [i for i, s in enumerate(lines) if re.match(r"^    [├└]── ", s)]
    matching = [i for i in groups if lines[i][8:] == f'window "{title}"']
    if len(matching) > 1:
        raise Blocked("区域内存在多个同名窗口，不能确定控件归属。")
    if not matching:
        return ""
    first = matching[0]
    last = next((i for i in groups if i > first), len(lines))
    return "\n".join(lines[first:last])


class Bridge:
    def __init__(self, session, client, tools, checks):
        self.session = session
        self.client = client
        self.schemas = {tool.name: tool.input_schema for tool in tools}
        self.checks = checks

    async def call(self, name: str, **args):
        validate(self.schemas, name, args)
        try:
            result = await self.client.call_tool(name, args, raise_on_error=False)
        except Exception:
            raise Blocked(f"{name} 未获得可靠响应，结果未知。请重新观察，禁止自动重试。") from None
        if result.is_error or any(
            str(getattr(item, "text", ""))
            .lstrip()
            .lower()
            .startswith(("error capturing", "error saving", "error:"))
            for item in result.content
        ):
            raise Blocked(f"{name} 返回错误。请核对控制状态、权限和目标窗口，勿重复输入。")
        return result.content

    async def snapshot(self, region, vision=False):
        blocks = await self.call(
            "Snapshot",
            region=list(region),
            use_ui_tree=True,
            use_vision=vision,
            use_annotation=False,
        )
        text = "\n".join(getattr(b, "text", "") for b in blocks)
        tree = decode_tree(text)
        data, size = None, None
        if vision:
            part = next((b for b in blocks if b.type == "image"), None)
            if part is None:
                raise Blocked("未收到截图。")
            data = base64.b64decode(part.data, validate=True)
            with Image.open(io.BytesIO(data)) as im:
                size = im.size
                im.verify()
        return Snapshot(tree.strip(), data, size)

    async def release(self):
        await self.call("ControlStatus", release=True)

    def info(self):
        return {
            "endpoint": self.session.endpoint,
            "listener_pid": self.session.pid,
            "input_integrity": integrity(self.session.pid),
            "client_integrity": integrity(os.getpid()),
            "checks": self.checks,
            "tools": sorted(self.schemas),
            "missing": sorted(REQUIRED - self.schemas.keys()),
        }


@asynccontextmanager
async def connect(session: Session | None = None):
    from fastmcp import Client
    from fastmcp.client.transports import StreamableHttpTransport

    session = session or discover()
    if not session:
        raise Blocked("没有找到受支持的运行实例。请先执行 better-windows-mcp start。")
    checks = await probe(session)

    async def guard_request(request):
        if str(request.url) != session.endpoint:
            raise Blocked("拒绝向其他端点发送请求。")
        session.verify()

    def factory(**kw):
        return local_http(**kw, event_hooks={"request": [guard_request]})

    transport = StreamableHttpTransport(
        session.endpoint,
        auth=session.secret,
        httpx_client_factory=factory,
        max_sse_event_size=32 * 1024 * 1024,
    )
    async with Client(transport, timeout=45, init_timeout=12, cache=False) as client:
        tools = await client.list_tools()
        bridge = Bridge(session, client, tools, checks)
        await bridge.call("ControlStatus", release=False)
        yield bridge
