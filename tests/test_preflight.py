"""Exercise both preflight paths without accessing a desktop or an MCP process."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from better_windows_mcp import client, desktop, guard, native
from better_windows_mcp.session import Blocked

WINDOW = desktop.Window(31, 99, 10.0, "练习", (-200, 50, 300, 400), 120, 32, 8192)
POINT = (-30, 100)
BUTTON = 32
STATE = {BUTTON: ("button", (-50, 80, -10, 120), 0, True, hash("切换"))}


def tree(label="切换", scroll="(-21,210)", indent=""):
    return (
        "desktop\n"
        f'{indent}├── window "后台"\n'
        f'{indent}│   └── [#0] (-55,100) button "无关"\n'
        f'{indent}└── window "练习"\n'
        f'{indent}    ├── [#1] (-30,100) button "{label}"  [action: click]\n'
        f'{indent}    └── [#2] {scroll} list "清单"  [action: scroll]  [v:0.0%]'
    )


def snapshot(**kwargs):
    return client.Snapshot(tree(**kwargs), None, None)


class TreeTests(unittest.TestCase):
    def test_both_upstream_indents_select_only_the_target_window(self):
        for indent in ("", "    "):
            with self.subTest(indent=indent):
                content = "UI Tree:\n" + tree(indent=indent)
                scoped = client.scoped_tree(client.decode_tree(json.dumps([content])), WINDOW.title)
                self.assertIn("切换", scoped)
                self.assertNotIn("无关", scoped)
                self.assertEqual([r[0] for r in guard.REF.findall(scoped)], ["1", "2"])
                nested = tree(indent=indent) + f'\n{indent}    └── window "内层"'
                self.assertEqual(client.scoped_tree(nested, "内层"), "")

    def test_only_random_scroll_points_are_ignored(self):
        for axis in ("v", "h"):
            original = tree().replace("[v:", f"[{axis}:")
            moved = original.replace("(-21,210)", "(80, 300)")
            stable = guard.semantic_tree(original)
            self.assertEqual(stable, guard.semantic_tree(moved))
            for old, new in [("0.0%", "5.1%"), ("清单", "其他"), ("(-30,100)", "(80,100)")]:
                with self.subTest(axis=axis, change=old):
                    self.assertNotEqual(stable, guard.semantic_tree(moved.replace(old, new)))


class NativeTests(unittest.TestCase):
    def test_disabled_child_is_detected_when_hit_test_returns_parent(self):
        with (
            patch.object(desktop, "physical_pixels"),
            patch.object(desktop, "foreground", return_value=WINDOW),
            patch.object(desktop, "integrity", return_value=12288),
            patch.object(desktop, "win32ts") as ts,
            patch.object(desktop, "gui") as gui,
        ):
            ts.ProcessIdToSessionId.return_value = 1
            gui.GetAncestor.return_value = gui.WindowFromPoint.return_value = WINDOW.hwnd
            gui.IsWindowEnabled.side_effect = lambda h: h != BUTTON
            gui.ScreenToClient.return_value = (170, 50)
            gui.ChildWindowFromPointEx.return_value = BUTTON
            with self.assertRaises(Blocked):
                desktop.check_hit(WINDOW, POINT, 100)
            gui.ChildWindowFromPointEx.assert_called_once_with(WINDOW.hwnd, (170, 50), 1)

    def test_form_capture_falls_back_on_timeout_or_password(self):
        with patch.object(native, "gui") as gui, patch.object(native, "_query") as query:
            gui.GetClassName.side_effect = lambda h: (
                "WindowsForms10.Window.8" if h == WINDOW.hwnd else "WindowsForms10.EDIT.2"
            )
            gui.EnumChildWindows.side_effect = lambda h, callback, data: callback(BUTTON, data)
            gui.GetParent.return_value = WINDOW.hwnd
            gui.IsWindowVisible.return_value = True
            gui.GetWindowLong.return_value = 0x20
            self.assertIsNone(native.form_state(WINDOW))
            query.assert_not_called()
            gui.GetWindowLong.return_value = 0
            query.side_effect = OSError("timeout")
            self.assertIsNone(native.form_state(WINDOW))
            query.assert_called_once()


class PreflightTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bridge = SimpleNamespace(
            session=SimpleNamespace(pid=100), snapshot=AsyncMock(), call=AsyncMock()
        )
        self.guard = guard.Guard(self.bridge, WINDOW.pid)
        self.enterContext(patch.object(guard, "foreground", return_value=WINDOW))
        self.hit = self.enterContext(patch.object(guard, "check_hit", return_value=BUTTON))
        self.form = self.enterContext(patch.object(guard, "form_state", return_value=STATE))
        self.gui = self.enterContext(patch.object(native, "gui"))
        self.gui.WindowFromPoint.return_value = BUTTON
        self.enterContext(patch.object(guard, "asyncio", SimpleNamespace(sleep=AsyncMock())))
        self.clock = self.enterContext(patch.object(guard, "time"))
        self.clock.monotonic.return_value = 15.0

    async def test_stable_native_control_skips_only_the_pre_action_snapshot(self):
        self.bridge.snapshot.side_effect = [snapshot(), snapshot(label="恢复")]
        obs = await self.guard.observe()
        result = await self.guard.act(obs.revision, "click", ref=1, appears="恢复")
        self.assertEqual(result["preflight"], "native")
        self.assertEqual(result["ui_expectation"], "matched")
        self.assertEqual(self.bridge.snapshot.await_count, 2)
        self.hit.assert_called_once_with(WINDOW, POINT, 100, require_edit=False)
        self.bridge.call.assert_awaited_once_with("Click", loc=list(POINT), clicks=1, button="left")

    async def test_changed_or_unreadable_native_control_never_dispatches(self):
        kind, rect, style, _, value = STATE[BUTTON]
        for current in [
            {BUTTON: (kind, rect, style, False, value)},
            {BUTTON: (kind, (50, 80, 90, 120), style, True, value)},
            {BUTTON: (kind, rect, style, True, value + 1)},
            None,
        ]:
            with self.subTest(change=current):
                self.form.side_effect = [STATE, STATE, current]
                self.bridge.snapshot.side_effect = [snapshot()]
                obs = await self.guard.observe()
                with self.assertRaises(Blocked):
                    await self.guard.act(obs.revision, "click", ref=1)
        self.bridge.call.assert_not_awaited()

    async def test_unavailable_native_control_rechecks_uia_ignoring_scroll_jitter(self):
        self.form.return_value = None
        self.bridge.snapshot.side_effect = [
            snapshot(),
            snapshot(scroll="(75,280)"),
            snapshot(scroll="(-30,250)"),
        ]
        obs = await self.guard.observe()
        result = await self.guard.act(obs.revision, "click", ref=1)
        self.assertEqual(result["preflight"], "uia")
        self.assertEqual(self.bridge.snapshot.await_count, 3)
        self.assertFalse(result["tree_changed"])
        self.assertIsNone(result["revision_after"])
        self.bridge.call.assert_awaited_once()

    async def test_five_second_old_reference_requires_a_full_recheck(self):
        self.bridge.snapshot.side_effect = [snapshot(), snapshot(label="其他操作")]
        obs = await self.guard.observe()
        self.clock.monotonic.return_value += 5
        with self.assertRaises(Blocked):
            await self.guard.act(obs.revision, "click", ref=1)
        self.assertEqual(self.bridge.snapshot.await_count, 2)
        self.bridge.call.assert_not_awaited()

    async def test_incomplete_readback_cannot_prove_disappearance(self):
        for reason in ("truncated", "incomplete"):
            with self.subTest(note=reason):
                text = f"UI Tree:\n{tree(label='恢复')}\n\n... [{reason}: omitted]"
                bridge = client.Bridge(None, None, [], {})
                bridge.call = AsyncMock(return_value=[SimpleNamespace(text=text)])
                after = await bridge.snapshot(WINDOW.region)
                self.assertFalse(after.complete)
                self.bridge.snapshot.side_effect = [snapshot(), after]
                obs = await self.guard.observe()
                result = await self.guard.act(obs.revision, "click", ref=1, disappears="切换")
                self.assertEqual(result["ui_expectation"], "unconfirmed")
                self.assertIsNone(result["revision_after"])

    async def test_incomplete_initial_tree_blocks_a_text_assertion(self):
        partial = snapshot()
        partial.complete = False
        self.bridge.snapshot.side_effect = [partial]
        obs = await self.guard.observe()
        self.assertTrue(obs.public()["truncated"])
        with self.assertRaises(Blocked):
            await self.guard.act(obs.revision, "click", ref=1, disappears="切换")
        self.bridge.call.assert_not_awaited()
