"""No real application or input is used in these protocol tests."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from better_windows_mcp import real_benchmark as real
from better_windows_mcp.real_lab import RealLab
from better_windows_mcp.session import Blocked


class ReadTests(unittest.TestCase):
    def test_direct_tab_locator_ignores_document_and_close_actions(self):
        tree = (
            '├── [#2] (45, 35) 按钮 "关闭 tab.txt"\n'
            '├── [#7] (-33, 120) 选项卡项目 "tab.txt"  [selected]\n'
            '└── [#8] (15, 305) editor "tab.txt"'
        )
        self.assertEqual(real.direct_point(tree, "tab.txt"), (-33, 120))
        for invalid in (tree + "\n" + tree, tree.replace("选项卡项目", "文档")):
            with self.assertRaises(Blocked):
                real.direct_point(invalid, "tab.txt")

    def test_reject_unknown_profiles(self):
        for app, scale in [("code", 125), ("npp", 150), ("other", 100)]:
            with self.assertRaises(ValueError):
                RealLab(app, scale, Path("missing"), Path("."), None)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "another.exe"
            path.touch()
            with self.assertRaises(Blocked):
                RealLab("edge", 100, path, Path(d), None)

    def test_selected_title_must_map_to_a_single_control(self):
        tabs = [SimpleNamespace(name="a.txt @1.5"), SimpleNamespace(name="b.txt @1.5")]
        self.assertEqual(real.index_of(tabs, "a.txt"), 0)
        for entries in (tabs[1:], tabs + tabs):
            with self.assertRaises(Blocked):
                real.index_of(entries, "a.txt")


class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_input_errors_are_not_counted_as_safe_rejections(self):
        window = SimpleNamespace(hwnd=5)
        lab = SimpleNamespace(
            pid=7, app="code", scale=150, labels=["a", "b"], validate=lambda: window
        )
        trial = real.Trial(None, lab, "tabs", 1, "better")
        trial.begin("stale")
        target = SimpleNamespace(name="b", point=(20, 50))
        obs = SimpleNamespace(target=[target], revision="old")
        with (
            patch.object(real, "read_scope", AsyncMock(return_value=[target])),
            patch.object(real, "gui") as gui,
        ):
            gui.GetAncestor.return_value = 5
            trial.guard.act = AsyncMock(side_effect=Blocked("读取超时"))
            with self.assertRaises(Blocked):
                await trial.perform((obs, [0, 0]), 1, "click", replay=True)
            self.assertEqual(trial.row["blocked"], 0)
            trial.guard.act = AsyncMock(side_effect=Blocked("观察已过期或已被使用，请重新观察。"))
            await trial.perform((obs, [0, 0]), 1, "click", replay=True)
            self.assertEqual(trial.row["blocked"], 1)
            self.assertEqual(trial.row["attempted"], 0)

    async def test_restore_does_not_use_a_prior_revision(self):
        guard = SimpleNamespace(
            observe=AsyncMock(
                return_value=SimpleNamespace(
                    target=[SimpleNamespace(name="a", selected=False)], revision="fresh"
                )
            ),
            act=AsyncMock(return_value={"ui_expectation": "matched"}),
        )
        with (
            patch.object(real, "Guard", return_value=guard),
            patch.object(real, "id_of", side_effect=[1, 0]),
        ):
            await real.reset(None, SimpleNamespace(pid=7, labels=["a", "b"]), "tabs")
        guard.act.assert_awaited_once_with("fresh", "click", ref=0)
