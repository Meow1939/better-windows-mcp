"""Real loopback transport and DPAPI with harmless tools, no desktop access."""

import asyncio
import json
import os
import secrets
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastmcp import Client, FastMCP

from better_windows_mcp import client, lifecycle, server, session, worker
from better_windows_mcp.session import Blocked


class SessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = temp / "private"
        self.enterContext(
            patch.multiple(
                session,
                ROOT=self.root,
                MANAGED=self.root / "session.json",
                LEGACY=temp / "none",
            )
        )

    def test_reject_remote_or_confusing_endpoints(self):
        for uri in [
            "https://example.com/mcp",
            "http://localhost:123/mcp",
            "http://127.0.0.1:123/mcp?x=1",
            "http://127.0.0.1:123/mcp/",
            "http://127.0.0.1:123@remote.invalid/mcp",
            "http://127.0.0.1:123/mcp#",
            "http://127.0.0.1:0/mcp",
            "http://127.0.0.1:99999/mcp",
        ]:
            with self.subTest(uri=uri), self.assertRaises(Blocked):
                session.port_of(uri)
        self.assertEqual(session.port_of("http://127.0.0.1:6123/mcp"), 6123)

    def test_protected_metadata_and_stale_pid(self):
        key = secrets.token_urlsafe(32)
        run_id = session.publish(12345, key)
        self.assertNotIn(key, session.MANAGED.read_text(encoding="utf-8"))
        record = session.read_metadata(session.MANAGED)
        record["created"] -= 60
        session.MANAGED.write_text(json.dumps(record), encoding="utf-8")
        with self.assertRaises(Blocked):
            session.load(session.MANAGED)
        with self.assertRaises(Blocked):
            session.stop_requested("../other")
        session.retire(run_id)
        self.assertFalse(session.MANAGED.exists())

    def test_text_snapshot_variants(self):
        tree = 'desktop\n    └── window "小窗"'
        text = "metadata\nUI Tree:\n" + tree
        for value in (text, json.dumps([text]), json.dumps(text)):
            self.assertEqual(client.decode_tree(value), tree)
        with self.assertRaises(Blocked):
            client.decode_tree("nothing here")

    async def test_mcp_transport_reuse_facade_and_orderly_stop(self):
        mcp = FastMCP("test-double")

        @mcp.tool(name="ControlStatus")
        def status(release: bool = False) -> bool:
            return release

        task = asyncio.create_task(worker._serve(mcp.http_app(path="/mcp"), session))
        try:
            async with asyncio.timeout(20):
                while not session.MANAGED.exists():
                    if task.done():
                        await task
                        self.fail("worker exited")
                    await asyncio.sleep(0.05)
            discovered = session.discover()
            self.assertEqual(discovered.pid, os.getpid())
            self.assertNotIn(discovered.secret, repr(discovered))
            reused = await lifecycle.start()
            self.assertTrue(reused["reused"])
            self.assertEqual(reused["checks"], {"anonymous": 401, "foreign_origin_anonymous": 403})
            self.assertEqual(reused["tools"], ["ControlStatus"])
            self.assertNotIn(discovered.secret, str(reused))
            async with Client(server.create_server(os.getpid())) as conn:
                tools = {t.name for t in await conn.list_tools()}
                self.assertSetEqual(tools, {"diagnose", "observe", "act", "release_control"})
                self.assertFalse((await conn.call_tool("diagnose", {})).is_error)
                args = {"revision": "invented", "action": "click", "ref": 0}
                self.assertTrue((await conn.call_tool("act", args, raise_on_error=False)).is_error)
            self.assertTrue((await lifecycle.stop())["stopped"])
            await asyncio.wait_for(task, timeout=10)
            self.assertFalse(session.MANAGED.exists())
            self.assertFalse((await lifecycle.stop())["stopped"])
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
