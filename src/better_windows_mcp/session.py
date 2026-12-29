"""Per-user sessions. Only loopback listeners of the expected process are trusted."""

import base64
import json
import os
import re
import secrets
import sys
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from urllib.parse import urlsplit

import psutil
import win32api
import win32con
import win32crypt
import win32file
import win32security as security
import win32ts


class Blocked(RuntimeError):
    """Only pass messages safe for CLI/MCP display to this exception."""


ROOT = Path(os.environ["LOCALAPPDATA"]) / "BetterWindowsMCP"
MANAGED = ROOT / "session.json"
LEGACY = ROOT.parent / "Codex-WindowsMCP" / "session.json"


def user_sid():
    token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    return security.ConvertSidToStringSid(
        security.GetTokenInformation(token, security.TokenUser)[0]
    )


def check_acl(path: Path):
    if path.is_symlink() or path.is_junction() or path.stat().st_file_attributes & 0x400:
        raise Blocked("凭据路径包含重解析点。")
    sd = security.GetFileSecurity(str(path), security.DACL_SECURITY_INFORMATION)
    acl = sd.GetSecurityDescriptorDacl()
    allowed = {user_sid(), "S-1-5-18"}
    if acl is None or not acl.GetAceCount():
        raise Blocked("凭据路径缺少指定的访问控制。")
    for index in range(acl.GetAceCount()):
        head, _, sid = acl.GetAce(index)
        if (
            head[0] != security.ACCESS_ALLOWED_ACE_TYPE
            or security.ConvertSidToStringSid(sid) not in allowed
        ):
            raise Blocked("凭据只允许当前用户和 SYSTEM 访问，请核对文件及父目录的 ACL。")


def private_dir(path: Path):
    if not path.exists():
        attrs = security.SECURITY_ATTRIBUTES()
        attrs.SECURITY_DESCRIPTOR = security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            f"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;{user_sid()})", security.SDDL_REVISION_1
        )
        try:
            win32file.CreateDirectory(str(path), attrs)
        except win32api.error as exc:
            if exc.winerror != 183:
                raise
    check_acl(path)


def integrity(pid: int) -> int | None:
    """Mandatory integrity RID (8192 medium, 12288 high). Unknown stays unknown."""
    try:
        handle = win32api.OpenProcess(0x1000, False, pid)
        token = security.OpenProcessToken(handle, win32con.TOKEN_QUERY)
        sid, _ = security.GetTokenInformation(token, security.TokenIntegrityLevel)
        return int(security.ConvertSidToStringSid(sid).split("-")[-1])
    except win32api.error, OSError:
        return None


def port_of(endpoint: str) -> int:
    try:
        port = urlsplit(endpoint).port
    except ValueError, TypeError:
        port = None
    if not port or endpoint != f"http://127.0.0.1:{port}/mcp":
        raise Blocked("仅支持固定回环地址 http://127.0.0.1:<port>/mcp。")
    return port


@dataclass(frozen=True)
class Session:
    path: Path
    endpoint: str
    pid: int
    created: float
    image: str
    secret: str = field(repr=False)
    window_reader: bool = False

    def verify(self):
        port = port_of(self.endpoint)
        try:
            proc = psutil.Process(self.pid)
            if abs(proc.create_time() - self.created) > 0.001 or not os.path.samefile(
                proc.exe(), self.image
            ):
                raise Blocked("服务进程身份已变化，禁止发送凭据。")
            if win32ts.ProcessIdToSessionId(self.pid) != win32ts.ProcessIdToSessionId(os.getpid()):
                raise Blocked("服务不在当前 Windows 会话。")
            listeners = [
                (c.laddr.ip, c.pid)
                for c in psutil.net_connections(kind="tcp")
                if c.status == psutil.CONN_LISTEN and c.laddr.port == port
            ]
            if listeners != [("127.0.0.1", self.pid)]:
                raise Blocked("端口未监听、存在其他绑定或实际监听进程不符。")
        except (OSError, psutil.Error, win32api.error) as exc:
            raise Blocked("无法核对服务进程。请检查会话是否已过期。") from exc


def read_metadata(path: Path):
    check_acl(path.parent)
    check_acl(path)
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load(path: Path) -> Session:
    data = read_metadata(path)
    if path == MANAGED:
        created = data["created"]
        token = win32crypt.CryptUnprotectData(
            base64.b64decode(data["protected"]), None, None, None, 1
        )[1].decode("ascii")
    else:
        # Existing sessions use .NET DateTime.Ticks (100 ns since 0001-01-01).
        created = (int(data["listener_creation_ticks"]) - 621355968000000000) / 10_000_000
        token = data["token"]
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{16,1024}", token):
        raise Blocked("会话凭据无效。")
    enabled = (
        path == MANAGED
        and data.get("window_reader") is True
        and data.get("server_packages", {}).get("windows-mcp") == "0.9.1"
    )
    session = Session(
        path, data["endpoint"], data["pid"], created, data["listener_image"], token, enabled
    )
    session.verify()
    return session


def discover(managed_only=False) -> Session | None:
    for path in (MANAGED,) if managed_only else (MANAGED, LEGACY):
        if path.exists():
            meta = read_metadata(path)
            if not psutil.pid_exists(meta["pid"]):
                continue
            return load(path)
    return None


def publish(port: int, token: str) -> str:
    private_dir(ROOT)
    run_id = secrets.token_hex(16)
    proc = psutil.Process()
    protected = win32crypt.CryptProtectData(token.encode("ascii"), None, None, None, None, 1)
    state = {
        "server_packages": {k: metadata.version(k) for k in ("windows-mcp", "fastmcp", "mcp")},
        "server_python": sys.version.split()[0],
        "window_reader": not bool(os.environ.get("WINDOWS_MCP_EXCLUDE_PROCESSES")),
        "run_id": run_id,
        "pid": os.getpid(),
        "created": proc.create_time(),
        "listener_image": proc.exe(),
        "endpoint": f"http://127.0.0.1:{port}/mcp",
        "protected": base64.b64encode(protected).decode("ascii"),
    }
    tmp = ROOT / f"{run_id}.tmp"
    with tmp.open("x", encoding="utf-8") as f:
        json.dump(state, f)
    check_acl(tmp)
    tmp.replace(MANAGED)
    return run_id


def stop_path(run_id: str):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id):
        raise Blocked("服务标识格式无效。")
    return ROOT / f"{run_id}.stop"


def stop_requested(run_id: str) -> bool:
    return stop_path(run_id).exists()


def retire(run_id: str):
    if MANAGED.exists() and read_metadata(MANAGED)["run_id"] == run_id:
        MANAGED.unlink()
    stop_path(run_id).unlink(missing_ok=True)
