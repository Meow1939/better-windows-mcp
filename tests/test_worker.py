"""Exercise the worker without importing the desktop or installing input hooks."""

import asyncio
import os
import secrets
import socket
import sys
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from better_windows_mcp import worker


class GateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.app = AsyncMock()
        self.send = AsyncMock()
        self.host = (b"host", b"127.0.0.1:1337")
        self.auth = (b"authorization", b"Bearer test")
        self.guard = worker._guard(self.app, 1337, "test")

    async def request(self, headers, client="127.0.0.1", path="/mcp"):
        self.send.reset_mock()
        scope = {"type": "http", "headers": headers, "client": (client, 50000), "path": path}
        await self.guard(scope, None, self.send)
        if self.send.await_count:
            return self.send.await_args_list[0].args[0]["status"]

    async def test_reject_ambiguous_or_untrusted_requests(self):
        valid = [self.host, self.auth]
        for headers, status in [
            ([self.host], 401),
            ([self.host, (b"Authorization", b"Bearer wrong")], 401),
            (valid + [self.auth], 401),
            ([self.auth], 403),
            ([(b"host", b"localhost:1337"), self.auth], 403),
            (valid + [self.host], 403),
            (valid + [(b"Origin", b"null")], 403),
            (valid + [(b"origin", b"")], 403),
        ]:
            self.assertEqual(await self.request(headers), status)
        forwarded = valid + [(b"x-forwarded-for", b"127.0.0.1")]
        self.assertEqual(await self.request(forwarded, client="192.0.2.1"), 403)
        self.assertEqual(await self.request(valid, path="/health"), 404)
        self.app.assert_not_awaited()

    async def test_only_forward_authenticated_mcp_without_the_secret(self):
        await self.request([self.host, self.auth])
        self.app.assert_awaited_once()
        self.assertEqual(self.app.await_args.args[0]["headers"], [self.host])


class WorkerTests(unittest.TestCase):
    def test_default_profile_and_explicit_full_profile(self):
        upstream = Mock()
        with (
            patch.dict(os.environ),
            patch.dict(sys.modules, {"windows_mcp": Mock(__main__=upstream)}),
        ):
            worker._build_app(False)
            self.assertEqual(os.environ["ANONYMIZED_TELEMETRY"], "false")
            self.assertEqual(os.environ["FASTMCP_TELEMETRY_MODE"], "off")
            allowed = upstream._apply_tool_filter.call_args.args[1]
            self.assertCountEqual(
                allowed,
                [
                    "ControlStatus",
                    "DisplayInventory",
                    "Snapshot",
                    "Screenshot",
                    "Click",
                    "Type",
                    "Scroll",
                    "Shortcut",
                ],
            )
            worker._build_app(True)
            upstream._apply_tool_filter.assert_called_once()

    @unittest.skipUnless(sys.platform == "win32", "Win32 mutex")
    def test_exclusive_lock_releases_on_exit(self):
        name = "test-" + secrets.token_hex(16)
        with (
            worker._single_instance(name),
            self.assertRaises(RuntimeError),
            worker._single_instance(name),
        ):
            self.fail("Second worker acquired the lock")
        with worker._single_instance(name):
            pass

    @unittest.skipUnless(sys.platform == "win32", "SO_EXCLUSIVEADDRUSE")
    def test_publish_after_listen_and_retire_after_shutdown(self):
        events = []

        async def inert_app(scope, receive, send):
            self.assertEqual(scope["type"], "lifespan")
            for event in ("startup", "shutdown"):
                self.assertEqual((await receive())["type"], f"lifespan.{event}")
                events.append(event)
                await send({"type": f"lifespan.{event}.complete"})

        def publish(port, token):
            self.assertGreaterEqual(len(token), 40)
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                events.append("published")
            return "our-run"

        session = Mock()
        session.publish.side_effect = publish
        session.stop_requested.return_value = True
        session.retire.side_effect = lambda _: events.append("retired")
        asyncio.run(
            asyncio.wait_for(worker._serve(inert_app, session), 10),
            loop_factory=asyncio.SelectorEventLoop,
        )
        self.assertEqual(events, ["startup", "published", "shutdown", "retired"])
        self.assertEqual(session.stop_requested.call_args, call("our-run"))
        session.retire.assert_called_once_with("our-run")
