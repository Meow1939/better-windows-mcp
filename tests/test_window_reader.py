"""Single-window UIA reads with synthetic foreground, provider and transport."""

import os
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from better_windows_mcp import client, desktop, guard, window_reader
from better_windows_mcp.session import Blocked

WINDOW = desktop.Window(41, 80, 9.0, "练习", (0, 0, 800, 500), 120, 42, 8192)
TREE = 'desktop\n    └── window "练习"\n        └── [#1] (50,70) button "切换"'
OTHER = replace(WINDOW, hwnd=45, title="其他窗口")
TOOL = SimpleNamespace(name="Snapshot", input_schema={})


async def on_mock_uia_thread(func, *args):
    return func(*args)


class ReaderPolicyTests(unittest.TestCase):
    def test_requires_explicit_session_support_schema_and_pinned_version(self):
        allowed = SimpleNamespace(window_reader=True)
        with (
            patch.dict(
                os.environ, WINDOWS_MCP_EXCLUDE_PROCESSES="", BETTER_WINDOWS_MCP_READER="auto"
            ),
            patch.object(window_reader.metadata, "version", return_value="0.9.1") as version,
        ):
            self.assertTrue(window_reader.available(allowed, {"Snapshot"}))
            self.assertFalse(window_reader.available(allowed, {"Screenshot"}))
            for session in (SimpleNamespace(), SimpleNamespace(window_reader=False)):
                self.assertFalse(window_reader.available(session, {"Snapshot"}))
            version.return_value = "0.9.0"
            self.assertFalse(window_reader.available(allowed, {"Snapshot"}))

    def test_exclusions_or_disable_switch_prevent_reader_construction(self):
        for disabled, excluded in [("off", ""), ("auto", "example.exe")]:
            with (
                self.subTest(setting=disabled, exclusion=excluded),
                patch.dict(
                    os.environ,
                    WINDOWS_MCP_EXCLUDE_PROCESSES=excluded,
                    BETTER_WINDOWS_MCP_READER=disabled,
                ),
                patch.object(window_reader.metadata, "version", return_value="0.9.1"),
            ):
                bridge = client.Bridge(SimpleNamespace(window_reader=True), None, [TOOL], {})
                self.assertIsNone(bridge.reader)


class WindowReadTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.session = SimpleNamespace(verify=Mock(), pid=86, window_reader=True)
        with patch.object(client, "available", return_value=True):
            self.bridge = client.Bridge(self.session, None, [TOOL], {})
        self.bridge.snapshot = AsyncMock(side_effect=lambda *a: client.Snapshot(TREE, None, None))
        self.bridge.call = AsyncMock()
        self.guard = guard.Guard(self.bridge, WINDOW.pid, fast_native=False)
        self.enterContext(patch.object(guard, "check_hit"))
        self.enterContext(patch.object(guard, "supports", return_value=False))
        self.outer = self.enterContext(patch.object(guard, "foreground", return_value=WINDOW))
        self.inner = self.enterContext(
            patch.object(window_reader, "foreground", return_value=WINDOW)
        )
        self.level = self.enterContext(patch.object(window_reader, "integrity", return_value=8192))
        self.loader = self.enterContext(
            patch.object(window_reader, "_load", return_value=on_mock_uia_thread)
        )
        self.factory = self.enterContext(patch.object(window_reader, "_desktop"))
        self.read = self.factory.return_value.tree.get_state
        self.state = SimpleNamespace(
            status=True,
            truncated=False,
            failed_handles=[],
            semantic_tree_root=object(),
            semantic_tree_to_string=Mock(return_value=TREE),
        )
        self.read.return_value = self.state

    async def test_prime_only_loads_modules_then_every_read_uses_current_hwnd(self):
        self.assertTrue(await self.bridge.reader.prime())
        self.read.assert_not_called()
        for label in ("切换", "恢复"):
            self.state.semantic_tree_to_string.return_value = TREE.replace("切换", label)
            obs = await self.guard.observe()
            self.assertEqual(obs.snapshot.reader, "window_uia")
            self.assertIn(label, obs.snapshot.tree)
            self.assertEqual(obs.resolve(1, None), (50, 70))
        self.assertEqual(self.read.call_args_list, [call(WINDOW.hwnd, [], use_dom=False)] * 2)
        self.assertEqual(self.session.verify.call_count, 2)
        self.loader.assert_called_once()
        self.bridge.snapshot.assert_not_awaited()

    async def test_ui_text_is_normalized_like_upstream_snapshot(self):
        self.state.semantic_tree_to_string.return_value = TREE.replace(
            "切换", "切换\ue012\ud83d\udc37\udc00"
        )
        obs = await self.guard.observe()
        self.assertEqual(obs.snapshot.reader, "window_uia")
        self.assertIn("切换🐷�", obs.snapshot.tree)

    async def test_local_native_path_always_reads_again_after_actual_input(self):
        self.guard.fast_native = True
        events = []

        def render():
            events.append("read")
            return TREE.replace("切换", "恢复") if "Click" in events else TREE

        async def send(name, **kwargs):
            events.append(name)

        self.state.semantic_tree_to_string.side_effect = render
        self.bridge.call.side_effect = send
        with (
            patch.object(guard, "supports", return_value=True),
            patch.object(guard, "form_state", return_value={42: "stable"}),
        ):
            obs = await self.guard.observe()
            result = await self.guard.act(obs.revision, "click", ref=1, appears="恢复")
            self.assertEqual(result["reader_after"], "window_uia")
            self.assertEqual(result["ui_expectation"], "matched")
            self.assertEqual(events, ["read", "Click", "read"])
            with self.assertRaisesRegex(Blocked, "过期或已被使用"):
                await self.guard.act(obs.revision, "click", ref=1)
            self.assertEqual(events, ["read", "Click", "read"])

    async def test_relocated_and_disabled_native_targets_stop_before_input(self):
        self.guard.fast_native = True
        state = {42: ("button", (40, 60, 60, 80), 0, True, 1)}
        for rect, enabled in [((80, 60, 100, 80), True), ((40, 60, 60, 80), False)]:
            with patch.object(guard, "form_state", return_value=state) as capture:
                obs = await self.guard.observe()
                capture.return_value = {42: ("button", rect, 0, enabled, 1)}
                with self.assertRaisesRegex(Blocked, "原生控件位置"):
                    await self.guard.act(obs.revision, "click", ref=1)
                self.assertIsNone(self.guard.last)
        self.bridge.call.assert_not_awaited()
        self.bridge.snapshot.assert_not_awaited()

    async def test_unverified_session_cannot_trigger_any_capture(self):
        self.session.verify.side_effect = Blocked("listener changed")
        with self.assertRaises(Blocked):
            await self.guard.observe()
        self.loader.assert_not_called()
        self.bridge.snapshot.assert_not_awaited()

    async def test_lower_or_unknown_integrity_uses_real_snapshot_path(self):
        for source, target in [(8192, 12288), (None, 8192), (12288, None)]:
            with self.subTest(source=source, target=target):
                self.level.return_value = source
                self.outer.return_value = replace(WINDOW, level=target)
                self.bridge.snapshot.reset_mock()
                obs = await self.guard.observe()
                self.assertEqual(obs.snapshot.reader, "snapshot")
                self.bridge.snapshot.assert_awaited_once_with(WINDOW.region, False)
        self.loader.assert_not_called()

    async def test_foreground_change_on_either_side_of_uia_aborts_without_fallback(self):
        for sequence in [[OTHER], [WINDOW, replace(WINDOW, focus=44)]]:
            with self.subTest(sequence=sequence):
                self.inner.side_effect = sequence
                with self.assertRaises(Blocked):
                    await self.guard.observe()
                self.assertIsNone(self.guard.last)
        self.read.assert_called_once()
        self.bridge.snapshot.assert_not_awaited()

    async def test_window_change_during_fallback_or_after_read_invalidates_result(self):
        for result in ("", TREE):
            with self.subTest(local=bool(result)):
                self.state.semantic_tree_to_string.return_value = result
                self.outer.side_effect = [WINDOW, OTHER]
                with self.assertRaises(Blocked):
                    await self.guard.observe()
                self.assertIsNone(self.guard.last)
        self.bridge.snapshot.assert_not_awaited()

    async def test_pinned_window_cannot_be_replaced_after_success(self):
        await self.guard.observe()
        self.outer.return_value = OTHER
        with self.assertRaises(Blocked):
            await self.guard.observe()
        self.read.assert_called_once()
        self.assertIsNone(self.guard.last)

    async def test_native_drift_while_reading_blocks_observation(self):
        self.guard.fast_native = True
        with (
            patch.object(guard, "form_state", side_effect=[{42: "切换"}, {42: "其他"}]),
            self.assertRaises(Blocked),
        ):
            await self.guard.observe()
        self.bridge.snapshot.assert_not_awaited()

    async def test_only_post_action_drift_can_refresh_once_without_input(self):
        self.guard.fast_native = True
        one, two, three = ({42: n} for n in range(3))
        with patch.object(guard, "form_state", side_effect=[one, two, two, two]):
            result = await self.guard._read(False, settling=True)
        self.assertEqual(result.native, two)
        self.assertEqual(self.read.call_count, 2)
        with (
            patch.object(guard, "form_state", side_effect=[one, two, three]),
            self.assertRaises(Blocked),
        ):
            await self.guard._read(False, settling=True)
        self.assertEqual(self.read.call_count, 4)
        self.bridge.call.assert_not_awaited()

    async def test_provider_failure_disables_local_lane_and_falls_back(self):
        self.read.side_effect = OSError("UI provider error")
        for _ in range(2):
            obs = await self.guard.observe()
            self.assertEqual(obs.snapshot.reader, "snapshot")
        self.assertTrue(self.bridge.reader.disabled)
        self.read.assert_called_once()
        self.assertEqual(self.bridge.snapshot.await_count, 2)

    async def test_timeout_invalidates_pending_action_without_immediate_retry(self):
        obs = await self.guard.observe()
        self.read.side_effect = TimeoutError("provider still busy")
        with self.assertRaises(Blocked):
            await self.guard.act(obs.revision, "click", ref=1)
        self.assertIsNone(self.guard.last)
        self.assertTrue(self.bridge.reader.disabled)
        self.bridge.snapshot.assert_not_awaited()
        self.bridge.call.assert_not_awaited()
        self.assertEqual((await self.guard.observe()).snapshot.reader, "snapshot")
        self.bridge.snapshot.assert_awaited_once_with(WINDOW.region, False)

    async def test_missing_or_incomplete_local_tree_falls_back(self):
        variants = [
            {"status": False},
            {"truncated": True},
            {"failed_handles": [WINDOW.hwnd]},
            {"semantic_tree_root": None},
            {"semantic_tree_to_string": Mock(return_value=TREE.replace("练习", "后台"))},
        ]
        for changes in variants:
            with self.subTest(fields=list(changes)):
                self.read.return_value = SimpleNamespace(**(vars(self.state) | changes))
                self.bridge.snapshot.reset_mock()
                obs = await self.guard.observe()
                self.assertEqual(obs.snapshot.reader, "snapshot")
                self.bridge.snapshot.assert_awaited_once_with(WINDOW.region, False)
        self.assertFalse(self.bridge.reader.disabled)

    async def test_vision_uses_snapshot_even_if_local_reader_available(self):
        self.bridge.snapshot.side_effect = None
        self.bridge.snapshot.return_value = client.Snapshot(TREE, b"png", (400, 250))
        obs = await self.guard.observe(vision=True)
        self.bridge.snapshot.assert_awaited_once_with(WINDOW.region, True)
        self.loader.assert_not_called()
        self.assertEqual(obs.snapshot.image, b"png")
        self.assertEqual(obs.resolve(None, [25, 35]), (50, 70))
