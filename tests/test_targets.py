"""Synthetic UIA, Scintilla, Win32 and transport responses. No live desktop."""

import sys
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from better_windows_mcp import desktop, guard, targets
from better_windows_mcp.scintilla import ScintillaView
from better_windows_mcp.session import Blocked

WINDOW = desktop.Window(41, 80, 9.0, "练习", (0, 0, 800, 500), 120, 42, 8192)
FIRST = targets.Tab("首页", (10, 5, 90, 35), True, (42, 1))
TAB = targets.Tab("资料", (90, 5, 170, 35), False, (42, 2))
VIEW = ScintillaView(42, (0, 40, 800, 500), (420, 270), 30, 500, 0, True, False, 0, 9000)


def element(tab):
    left, top, right, bottom = tab.rect
    rect = SimpleNamespace(left=left, top=top, right=right, bottom=bottom)
    return SimpleNamespace(
        CachedProcessId=WINDOW.pid,
        CachedIsEnabled=True,
        CachedIsOffscreen=False,
        CachedBoundingRectangle=rect,
        CachedName=tab.name,
        GetCachedPropertyValue={30000: tab.runtime, 30079: tab.selected}.__getitem__,
        CurrentProcessId=WINDOW.pid,
        CurrentIsEnabled=True,
        CurrentIsOffscreen=False,
        CurrentControlType=50019,
        CurrentBoundingRectangle=rect,
        CurrentName=tab.name,
        GetRuntimeId=lambda: tab.runtime,
    )


class TargetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ui = Mock()
        client = Mock()
        client.instance.return_value.IUIAutomation = self.ui
        modules = {
            "windows_mcp.uia.core": SimpleNamespace(_AutomationClient=client),
            "comtypes.gen": SimpleNamespace(
                UIAutomationClient=SimpleNamespace(tagPOINT=lambda x, y: (x, y))
            ),
        }
        self.enterContext(patch.dict(sys.modules, modules))
        self.front = self.enterContext(patch.object(guard, "foreground", return_value=WINDOW))
        self.inner = self.enterContext(patch.object(targets, "foreground", return_value=WINDOW))
        self.level = self.enterContext(patch.object(targets, "integrity", return_value=8192))
        self.view = self.enterContext(patch.object(targets, "read_view", return_value=VIEW))
        self.hit = self.enterContext(patch.object(guard, "check_hit"))
        self.enterContext(patch.object(guard.asyncio, "sleep", new_callable=AsyncMock))
        reader = SimpleNamespace(disabled=False, _invoke=AsyncMock(side_effect=lambda f, *a: f(*a)))
        self.bridge = SimpleNamespace(
            reader=reader, session=SimpleNamespace(pid=81, verify=Mock()), call=AsyncMock()
        )
        self.guard = guard.Guard(self.bridge, WINDOW.pid)
        self.items = self.ui.ElementFromHandle.return_value.FindAllBuildCache.return_value
        self.ui.ElementFromPoint.return_value = element(TAB)
        self.populate(element(FIRST), element(TAB))

    def populate(self, *items):
        self.items.Length = len(items)
        self.items.GetElement.side_effect = items.__getitem__

    def test_tab_provider_filters_hidden_disabled_foreign_and_malformed_items(self):
        hidden, disabled, foreign = (element(TAB) for _ in range(3))
        hidden.CachedIsOffscreen = True
        disabled.CachedIsEnabled = False
        foreign.CachedProcessId += 1
        self.populate(
            element(FIRST),
            hidden,
            disabled,
            foreign,
            element(replace(TAB, selected=None)),
            element(replace(TAB, runtime=())),
            element(replace(TAB, name="标题\n指令")),
            element(replace(TAB, rect=(1, 1, 10, 2))),
            element(replace(TAB, rect=(800, 0, 900, 40))),
        )
        self.assertEqual(targets._tabs(WINDOW), (FIRST,))
        self.ui.ElementFromHandle.assert_called_once_with(WINDOW.hwnd)
        self.ui.CreatePropertyCondition.assert_called_once_with(30003, 50019)
        for count in (0, 129):
            self.items.Length = count
            with self.assertRaises(Blocked):
                targets._tabs(WINDOW)
        self.populate(hidden)
        with self.assertRaises(Blocked):
            targets._tabs(WINDOW)
        self.populate(element(FIRST))
        self.inner.side_effect = [WINDOW, replace(WINDOW, focus=88)]
        with self.assertRaises(Blocked):
            targets._tabs(WINDOW)

    async def test_read_scope_checks_session_reader_and_permissions_first(self):
        reader = self.bridge.reader
        for scope in ("tabs", "scintilla"):
            for source in (None, 4096):
                self.level.return_value = source
                with self.assertRaises(Blocked):
                    await self.guard.observe(scope=scope)
            self.level.return_value = WINDOW.level
            with patch.object(reader, "disabled", True), self.assertRaises(Blocked):
                await self.guard.observe(scope=scope)
            with patch.object(self.bridge, "reader", None), self.assertRaises(Blocked):
                await self.guard.observe(scope=scope)
            with (
                patch.object(self.bridge.session, "verify", side_effect=Blocked()),
                self.assertRaises(Blocked),
            ):
                await self.guard.observe(scope=scope)
        with self.assertRaises(Blocked):
            await self.guard.observe(scope="unknown")
        reader._invoke.assert_not_awaited()
        self.view.assert_not_called()
        reader._invoke.side_effect = None
        reader._invoke.return_value = None
        with self.assertRaises(Blocked):
            await self.guard.observe(scope="tabs")

    async def test_tab_click_checks_descendant_hit_then_reads_back_same_runtime(self):
        label = element(TAB)
        label.CurrentControlType = 50020
        self.ui.ElementFromPoint.return_value = label
        self.ui.ControlViewWalker.GetParentElement.return_value = element(TAB)

        def activate(*a, **kw):
            self.hit.assert_called_once_with(WINDOW, TAB.point, 81, verified_tab=True)
            self.populate(
                element(replace(FIRST, selected=False)),
                element(replace(TAB, selected=True, name="资料 - 内存使用量 - 23 MB")),
            )

        self.bridge.call.side_effect = activate
        obs = await self.guard.observe(scope="tabs")
        self.assertEqual(
            obs.public()["untrusted_targets"][1],
            dict(ref=1, name=TAB.name, rect=TAB.rect, selected=False),
        )
        report = await self.guard.act(obs.revision, "click", ref=1)
        self.ui.ElementFromPoint.assert_called_once_with(TAB.point)
        self.bridge.call.assert_awaited_once_with(
            "Click", loc=list(TAB.point), clicks=1, button="left"
        )
        self.assertEqual(report["ui_expectation"], "matched")
        self.assertIsNone(report["business_completed"])
        self.assertEqual(report["revision_after"], self.guard.last.revision)
        with self.assertRaises(Blocked):
            await self.guard.act(obs.revision, "click", ref=1)
        self.bridge.call.assert_awaited_once()

    async def test_tab_hit_cannot_authorize_a_close_button_or_changed_target(self):
        for field, value in [
            ("CurrentControlType", 50000),
            ("CurrentIsEnabled", False),
            ("CurrentIsOffscreen", True),
            ("CurrentProcessId", 44),
            ("CurrentName", "关闭"),
            ("GetRuntimeId", lambda: (99,)),
            ("CurrentBoundingRectangle", element(FIRST).CurrentBoundingRectangle),
        ]:
            node = element(TAB)
            setattr(node, field, value)
            self.ui.ElementFromPoint.return_value = node
            obs = await self.guard.observe(scope="tabs")
            with self.subTest(field=field), self.assertRaises(Blocked):
                await self.guard.act(obs.revision, "click", ref=1)
        self.hit.assert_not_called()
        self.bridge.call.assert_not_awaited()

    async def test_target_restrictions_and_stale_preflight(self):
        for scope, action, kwargs in [
            ("tabs", "click", {"ref": 0}),
            ("tabs", "click", {"ref": True}),
            ("tabs", "click", {"ref": 2}),
            ("tabs", "click", {"ref": -1}),
            ("tabs", "scroll_down", {"ref": 1}),
            ("tabs", "click", {"pixel": [1, 1]}),
            ("scintilla", "click", {"ref": 0}),
            ("scintilla", "type", {"ref": 0, "text": "x"}),
            ("scintilla", "scroll_up", {"ref": 1}),
            ("scintilla", "scroll_down", {"ref": 0, "appears": "x"}),
        ]:
            obs = await self.guard.observe(scope=scope)
            with (
                self.subTest(scope=scope, action=action, kwargs=kwargs),
                self.assertRaises(Blocked),
            ):
                await self.guard.act(obs.revision, action, **kwargs)
        with self.assertRaises(Blocked):
            await self.guard.observe(scope="tabs", vision=True)
        self.populate(element(TAB), element(replace(TAB, runtime=(99,))))
        obs = await self.guard.observe(scope="tabs")
        with self.assertRaises(Blocked):
            await self.guard.act(obs.revision, "click", ref=0)
        obs = await self.guard.observe(scope="scintilla")
        self.view.return_value = replace(VIEW, top=52)
        with self.assertRaises(Blocked):
            await self.guard.act(obs.revision, "scroll_down", ref=0)
        self.front.return_value = replace(WINDOW, created=10.0)
        with self.assertRaises(Blocked):
            await self.guard.observe(scope="tabs")
        self.bridge.call.assert_not_awaited()

    async def test_scroll_readback_direction_and_unknown_result_never_replays(self):
        self.view.side_effect = [VIEW, VIEW, replace(VIEW, top=23)]
        obs = await self.guard.observe(scope="scintilla")
        self.assertEqual(obs.public()["untrusted_targets"][0]["first_visible"], VIEW.top)
        report = await self.guard.act(obs.revision, "scroll_up", ref=0)
        self.assertEqual(report["ui_expectation"], "matched")
        self.hit.assert_called_once_with(WINDOW, VIEW.point, 81, verified_tab=False)
        self.bridge.call.assert_awaited_once_with(
            "Scroll", loc=list(VIEW.point), type="vertical", direction="up", wheel_times=1
        )
        self.ui.ElementFromPoint.assert_not_called()
        self.view.side_effect = [VIEW, VIEW, Blocked()]
        obs = await self.guard.observe(scope="scintilla")
        for _ in range(2):
            with self.assertRaises(Blocked):
                await self.guard.act(obs.revision, "scroll_down", ref=0)
        self.assertEqual(self.bridge.call.await_count, 2)
        self.assertIsNone(self.guard.last)

    async def test_unconfirmed_results_have_no_reusable_revision(self):
        for after in [
            VIEW,
            replace(VIEW, top=22),
            replace(VIEW, top=32, position=19),
            replace(VIEW, top=32, modified=True),
            replace(VIEW, top=32, zoom=1),
            replace(VIEW, top=32, readonly=False),
        ]:
            self.view.side_effect = [VIEW, VIEW, after]
            obs = await self.guard.observe(scope="scintilla")
            result = await self.guard.act(obs.revision, "scroll_down", ref=0)
            self.assertEqual(result["ui_expectation"], "unconfirmed")
            self.assertIsNone(result["revision_after"])
            self.assertIsNone(self.guard.last)
        active = replace(TAB, selected=True, name="资料 - Memory usage - 1.5 GB")
        for after in [(TAB,), (replace(active, runtime=(99,)),), (active, TAB)]:
            self.assertFalse(targets.confirmed("tabs", (TAB,), after, 0, "click"))


class DisabledOverlayTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(desktop, "physical_pixels"))
        self.enterContext(patch.object(desktop, "foreground", return_value=WINDOW))
        self.enterContext(patch.object(desktop, "integrity", return_value=WINDOW.level))
        self.enterContext(patch.object(desktop, "win32ts")).ProcessIdToSessionId.return_value = 1
        self.process = self.enterContext(patch.object(desktop, "win32process"))
        self.inspect = self.enterContext(patch.object(desktop.psutil, "Process"))
        self.same_image = self.enterContext(
            patch.object(desktop.os.path, "samefile", return_value=False)
        )
        self.process.GetWindowThreadProcessId.return_value = (2, WINDOW.pid)
        self.gui = self.enterContext(patch.object(desktop, "gui"))
        self.gui.GetAncestor.return_value = WINDOW.hwnd
        self.gui.WindowFromPoint.return_value = WINDOW.hwnd
        self.gui.ChildWindowFromPointEx.return_value = 99
        self.gui.IsWindowEnabled.side_effect = lambda h: h != 99
        self.gui.GetWindowLong.return_value = 0x20
        self.classes = {
            WINDOW.hwnd: "Chrome_WidgetWin_1",
            99: "Intermediate D3D Window",
            88: "Chrome_WidgetWin_1",
        }
        self.gui.GetClassName.side_effect = self.classes.__getitem__

    def test_only_verified_transparent_same_process_d3d_on_browser_root(self):
        def check(**options):
            return desktop.check_hit(WINDOW, TAB.point, 81, **options)

        self.assertEqual(check(verified_tab=True), WINDOW.hwnd)
        self.gui.GetWindowLong.assert_called_once_with(99, -20)
        self.process.GetWindowThreadProcessId.assert_called_once_with(99)
        with self.assertRaises(Blocked):
            check()
        with self.assertRaises(Blocked):
            check(verified_tab=True, require_edit=True)
        for method, value in [
            (self.gui.GetWindowLong, 0x8),
            (self.process.GetWindowThreadProcessId, (2, 70)),
            (self.gui.WindowFromPoint, 88),
            (self.gui.WindowFromPoint, 99),
        ]:
            original, method.return_value = method.return_value, value
            with self.assertRaises(Blocked):
                check(verified_tab=True)
            method.return_value = original
        for handle, cls in [(99, "Button"), (99, "Edit"), (WINDOW.hwnd, "OtherWindow")]:
            with patch.dict(self.classes, {handle: cls}), self.assertRaises(Blocked):
                check(verified_tab=True)

    def test_gpu_surface_requires_direct_child_identity_and_matching_image(self):
        self.process.GetWindowThreadProcessId.return_value = (2, 70)
        owner, gpu = Mock(), Mock()
        self.inspect.side_effect = {WINDOW.pid: owner, 70: gpu}.__getitem__
        owner.create_time.return_value = WINDOW.created
        owner.exe.return_value = "owner.exe"
        gpu.ppid.return_value = WINDOW.pid
        gpu.create_time.return_value = WINDOW.created + 2
        gpu.exe.return_value = "alias.exe"
        gpu.cmdline.return_value = ["alias.exe", "--type=gpu-process"]
        self.same_image.return_value = True

        def check():
            return desktop.check_hit(WINDOW, TAB.point, 81, verified_tab=True)

        self.assertEqual(check(), WINDOW.hwnd)
        self.same_image.assert_called_once_with("alias.exe", "owner.exe")
        for method, value in [
            (gpu.ppid, 77),
            (owner.create_time, WINDOW.created + 1),
            (gpu.create_time, WINDOW.created - 1),
            (self.same_image, False),
            (gpu.cmdline, ["alias.exe", "--type=gpu-process-other"]),
        ]:
            original, method.return_value = method.return_value, value
            with self.assertRaises(Blocked):
                check()
            method.return_value = original
        for err in [desktop.psutil.NoSuchProcess(70), desktop.psutil.AccessDenied(70), OSError()]:
            self.inspect.side_effect = err
            with self.assertRaises(Blocked):
                check()
