"""Exercise the real guard with synthetic UI trees, images and Win32 responses."""

import asyncio
import io
import itertools
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image

from better_windows_mcp import client, desktop, guard
from better_windows_mcp.session import Blocked

WINDOW = desktop.Window(11, 70, 12.5, "练习窗口", (-800, -200, 0, 200), 144, 12, 8192)
POINT = (-400, 20)


def snapshot(label="切换", *, vision=False, changed=False):
    tree = (
        "desktop\n"
        '    ├── window "后台"\n'
        '    │   └── [#3] (-60, 0) button "后台消息"  [action: click]\n'
        '    ├── window "练习窗口"\n'
        f'    │   └── [#4] (-400, 20) button "{label}"  [action: click]\n'
        '    └── window "其他应用"\n'
        '        └── text "私有内容"'
    )
    if not vision:
        return client.Snapshot(tree, None, None)
    buf = io.BytesIO()
    with Image.new("RGB", (400, 200), "white") as image:
        if changed:
            image.putpixel((201, 110), (0, 0, 0))
        image.save(buf, format="PNG")
    return client.Snapshot(tree, buf.getvalue(), (400, 200))


class GuardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.bridge = SimpleNamespace(
            session=SimpleNamespace(pid=80), snapshot=AsyncMock(), call=AsyncMock()
        )
        self.guard = guard.Guard(self.bridge, WINDOW.pid)
        self.enterContext(patch.object(guard, "form_state", return_value=None))
        self.foreground = self.enterContext(patch.object(guard, "foreground", return_value=WINDOW))
        self.hit = self.enterContext(patch.object(guard, "check_hit"))
        # A local clock keeps the postcondition timeout deterministic without
        # touching the event loop's clock or waiting for real UI changes.
        clock = self.enterContext(patch.object(guard, "time"))
        clock.monotonic.side_effect = itertools.count(step=3).__next__
        self.enterContext(patch.object(guard, "asyncio", SimpleNamespace(sleep=AsyncMock())))
        self.bridge.snapshot.side_effect = lambda *args: snapshot()

    async def test_concurrent_replay_dispatches_exactly_once(self):
        obs = await self.guard.observe()
        results = await asyncio.gather(
            *(self.guard.act(obs.revision, "click", ref=4) for _ in range(2)),
            return_exceptions=True,
        )
        self.assertEqual(sum(isinstance(r, Blocked) for r in results), 1)
        result = next(r for r in results if isinstance(r, dict))
        self.assertEqual(result["ui_expectation"], "unchecked")
        self.assertIsNone(result["business_completed"])
        self.bridge.call.assert_awaited_once_with("Click", loc=list(POINT), clicks=1, button="left")

    async def test_superseded_and_expired_observations_never_dispatch(self):
        stale = await self.guard.observe()
        await self.guard.observe()
        with self.assertRaises(Blocked):
            await self.guard.act(stale.revision, "click", ref=4)
        expired = await self.guard.observe()
        expired.at -= guard.MAX_AGE + 1
        with self.assertRaises(Blocked):
            await self.guard.act(expired.revision, "click", ref=4)
        self.bridge.call.assert_not_awaited()

    async def test_focus_geometry_or_identity_drift_blocks_input(self):
        for change in (
            {"focus": None},
            {"region": (-799, -200, 0, 200)},
            {"hwnd": 99},
            {"created": 42},
        ):
            with self.subTest(change=change):
                self.foreground.return_value = WINDOW
                obs = await self.guard.observe()
                self.foreground.return_value = replace(WINDOW, **change)
                with self.assertRaises(Blocked):
                    await self.guard.act(obs.revision, "type", ref=4, text="练习123")
        self.bridge.call.assert_not_awaited()

    async def test_changed_tree_or_changed_pixels_block_input(self):
        for vision in (False, True):
            with self.subTest(vision=vision):
                self.bridge.snapshot.side_effect = [
                    snapshot(vision=vision),
                    snapshot(vision=True, changed=True) if vision else snapshot("不同按钮"),
                ]
                obs = await self.guard.observe(vision)
                target = {"pixel": [200, 110]} if vision else {"ref": 4}
                with self.assertRaises(Blocked):
                    await self.guard.act(obs.revision, "click", **target)
        self.bridge.call.assert_not_awaited()

    async def test_pixel_scroll_uses_physical_coordinates_and_one_notch(self):
        self.bridge.snapshot.side_effect = [
            snapshot(vision=True),
            snapshot(vision=True),
            snapshot(),
        ]
        obs = await self.guard.observe(True)
        await self.guard.act(obs.revision, "scroll_down", pixel=[200, 110])
        self.hit.assert_called_once_with(WINDOW, POINT, 80, require_edit=False)
        self.bridge.call.assert_awaited_once_with(
            "Scroll", loc=list(POINT), type="vertical", direction="down", wheel_times=1
        )

    async def test_dispatch_error_or_lost_readback_consumes_revision(self):
        for error_at in ("dispatch", "readback"):
            with self.subTest(error_at=error_at):
                self.bridge.call.reset_mock()
                self.bridge.call.side_effect = TimeoutError() if error_at == "dispatch" else None
                self.bridge.snapshot.side_effect = [snapshot(), snapshot(), TimeoutError()]
                obs = await self.guard.observe()
                for _ in range(2):
                    with self.assertRaises(Blocked):
                        await self.guard.act(obs.revision, "type", ref=4, text="练习123")
                self.bridge.call.assert_awaited_once_with(
                    "Type", loc=list(POINT), text="练习123", clear=False, press_enter=False
                )
                self.assertTrue(self.hit.call_args.kwargs["require_edit"])

    async def test_already_satisfied_or_ambiguous_expectation_stops_before_click(self):
        for condition in (
            {"appears": "切换"},
            {"disappears": "不存在"},
            {"appears": "恢复", "disappears": "切换"},
        ):
            with self.subTest(condition=condition):
                obs = await self.guard.observe()
                with self.assertRaises(Blocked):
                    await self.guard.act(obs.revision, "click", ref=4, **condition)
        self.bridge.call.assert_not_awaited()

    async def test_check_results_never_claim_business_completion_or_retry_actions(self):
        for condition, verdict in (
            ({"appears": "恢复"}, "matched"),
            ({"disappears": "切换"}, "matched"),
            ({"appears": "后台消息"}, "unconfirmed"),
        ):
            with self.subTest(condition=condition):
                self.bridge.call.reset_mock()
                self.bridge.snapshot.side_effect = [snapshot(), snapshot(), snapshot("恢复")]
                obs = await self.guard.observe()
                result = await self.guard.act(obs.revision, "click", ref=4, **condition)
                self.assertEqual(result["ui_expectation"], verdict)
                self.assertTrue(result["tree_changed"])
                self.assertIsNone(result["business_completed"])
                self.assertNotIn("后台消息", result["untrusted_ui_tree_after"])
                with self.assertRaises(Blocked):
                    await self.guard.act(obs.revision, "click", ref=4)
                self.bridge.call.assert_awaited_once()

    async def test_missing_target_tree_cannot_prove_disappearance(self):
        self.bridge.snapshot.side_effect = [
            snapshot(),
            snapshot(),
            client.Snapshot('desktop\n    └── window "其他应用"', None, None),
        ]
        obs = await self.guard.observe()
        result = await self.guard.act(obs.revision, "click", ref=4, disappears="切换")
        self.assertEqual(result["ui_expectation"], "unconfirmed")
        self.bridge.call.assert_awaited_once()

    async def test_background_references_cannot_be_resolved(self):
        obs = await self.guard.observe()
        public = obs.public()["untrusted_ui_tree"]
        self.assertIn("切换", public)
        self.assertNotIn("后台消息", public)
        self.assertNotIn("私有内容", public)
        with self.assertRaises(Blocked):
            await self.guard.act(obs.revision, "click", ref=3)
        self.bridge.call.assert_not_awaited()

    async def test_embedded_reference_in_user_content_is_not_a_control(self):
        self.bridge.snapshot.side_effect = lambda *args: snapshot("订单 [#99] (-40, 15)")
        obs = await self.guard.observe()
        self.assertEqual(obs.resolve(4, None), POINT)
        with self.assertRaises(Blocked):
            await self.guard.act(obs.revision, "click", ref=99)
        self.bridge.call.assert_not_awaited()


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    async def test_reject_tool_errors_including_legacy_text_and_never_retry(self):
        schema = SimpleNamespace(name="Click", input_schema={"type": "object"})
        for response in (
            TimeoutError(),
            SimpleNamespace(is_error=True, content=[]),
            SimpleNamespace(is_error=False, content=[SimpleNamespace(text="Error: input failed")]),
        ):
            with self.subTest(response=response):
                transport = SimpleNamespace(call_tool=AsyncMock(side_effect=[response]))
                bridge = client.Bridge(None, transport, [schema], {})
                with self.assertRaises(Blocked):
                    await bridge.call("Click", loc=list(POINT))
                transport.call_tool.assert_awaited_once()

    async def test_schema_mismatch_blocks_before_transport(self):
        schema = SimpleNamespace(name="Click", input_schema={"required": ["loc"]})
        transport = SimpleNamespace(call_tool=AsyncMock())
        bridge = client.Bridge(None, transport, [schema], {})
        with self.assertRaises(Blocked):
            await bridge.call("Click", coordinates=list(POINT))
        transport.call_tool.assert_not_awaited()


class InputTests(unittest.TestCase):
    def test_reject_shortcut_escapes_and_control_characters(self):
        for text in ("", "中{Enter}", "{Ctrl}a", "中}", "中\n文", "中\t文", "中\x00", "字" * 257):
            with self.subTest(text=text), self.assertRaises(Blocked):
                guard.plan("type", POINT, text)
        self.assertEqual(
            guard.plan("clear", POINT, ""),
            ("Type", {"loc": list(POINT), "text": "", "clear": True, "press_enter": False}),
        )

    def test_duplicate_window_names_are_ambiguous(self):
        tree = snapshot().tree.replace('window "后台"', 'window "练习窗口"')
        with self.assertRaises(Blocked):
            client.scoped_tree(tree, WINDOW.title)

    def test_negative_crop_origin_and_exclusive_edges(self):
        def convert(x, y):
            return desktop.pixel_to_screen((x, y), WINDOW.region, (400, 200))

        self.assertEqual(convert(0, 0), (-800, -200))
        self.assertEqual(convert(399, 199), (-2, 198))
        for x, y in [(-1, 0), (400, 0), (0, 200), (0, -1)]:
            with self.subTest(point=(x, y)), self.assertRaises(Blocked):
                convert(x, y)

    def test_wrong_focus_password_readonly_and_occlusion_are_blocked(self):
        with (
            patch.object(desktop, "physical_pixels"),
            patch.object(desktop, "foreground", return_value=WINDOW),
            patch.object(desktop, "integrity", return_value=8192),
            patch.object(desktop, "win32ts") as ts,
            patch.object(desktop, "gui") as gui,
        ):
            ts.ProcessIdToSessionId.return_value = 1
            gui.IsWindowEnabled.return_value = True
            gui.GetClassName.return_value = "Edit"
            for hit, ancestor, style in [(99, 11, 0), (12, 11, 0x20), (12, 11, 0x800), (12, 99, 0)]:
                gui.WindowFromPoint.return_value = hit
                gui.GetAncestor.return_value = ancestor
                gui.GetWindowLong.return_value = style
                with (
                    self.subTest(hit=hit, ancestor=ancestor, style=style),
                    self.assertRaises(Blocked),
                ):
                    desktop.check_hit(WINDOW, POINT, 80, require_edit=True)
