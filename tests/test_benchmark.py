"""Benchmarks should never turn a partial pair into a claimed improvement."""

import csv
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from better_windows_mcp import benchmark, lifecycle, report, session


def row(arm, scenario="workflow"):
    return {
        "variant": arm,
        "scenario": scenario,
        "pair": 1,
        "kind": "normal",
        "passed": True,
        "seconds": 2.125,
        "calls": 15,
        "attempted": 7,
        "correct": 7,
        "blocked": 0,
        "wrong": 0,
        "false_success": 0,
        "ignored_private_note": "forbidden-secret",
    }


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.meta = {"pairs": 1, "scenarios": ["workflow", "relocate"], "dpi": 96}
        (self.dir / "environment.json").write_text(json.dumps(self.meta), encoding="utf-8")

    def save(self, rows):
        (self.dir / "trials.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")

    def test_resume_keeps_only_complete_pairs(self):
        rows = [row("native"), row("better"), row("better", "relocate")]
        self.save(rows)
        self.assertEqual(benchmark.resume_rows(self.dir, self.meta), rows[:2])

    def test_resume_rejects_reordered_trials_or_different_environments(self):
        self.save([row("better"), row("native")])
        with self.assertRaises(session.Blocked):
            benchmark.resume_rows(self.dir, self.meta)
        self.save([row("native"), row("better")])
        with self.assertRaises(session.Blocked):
            benchmark.resume_rows(self.dir, dict(self.meta, dpi=144))

    def test_export_limits_columns_and_escapes_html(self):
        # The summary can include an arbitrary scenario name from local testing.
        rows = [row("native", "</script>"), row("better", "</script>")]
        summary = report.export(rows, self.dir)
        self.assertEqual(summary["overall"]["pairs"], 1)
        html = (self.dir / "report.html").read_text(encoding="utf-8")
        self.assertEqual(html.count("</script>"), 1)
        self.assertNotIn("forbidden-secret", html)
        self.assertNotIn("/*REPORT_DATA*/", html)
        with (self.dir / "trials.csv").open(encoding="utf-8-sig") as f:
            exported = list(csv.DictReader(f))
        self.assertEqual(len(exported), 2)
        self.assertNotIn("ignored_private_note", exported[0])

    def test_ambiguous_control_is_never_selected(self):
        line = '├── [#2] (43,53) button "切换视图"'
        obs = SimpleNamespace(snapshot=SimpleNamespace(tree=line))
        self.assertEqual(benchmark.locate(obs, "button"), 2)
        obs.snapshot.tree += "\n" + line
        with self.assertRaises(session.Blocked):
            benchmark.locate(obs, "button")

    def test_comparison_allows_only_outer_branch_and_scroll_number_and_jitter(self):
        def normalized(tree):
            return benchmark.equivalent_tree(SimpleNamespace(tree=tree), "练习")

        full = (
            'desktop\n├── window "练习"\n'
            '│   ├── [#2] (40,50) 按钮 "切换"\n'
            '│   └── [#42] (56,78) 列表 "清单"  [v:0.0%]\n'
            '└── window "其他"'
        )
        local = (
            'desktop\n    └── window "练习"\n'
            '        ├── [#2] (40,50) 按钮 "切换"\n'
            '        └── [#3] (32,97) 列表 "清单"  [v:0.0%]'
        )
        self.assertEqual(normalized(full), normalized(local))
        for old, new in [
            ("0.0%", "30.0%"),
            ("清单", "清空"),
            ("切换", "关闭"),
            ("(40,50)", "(41,50)"),
            ("#2", "#7"),
        ]:
            self.assertNotEqual(normalized(full), normalized(local.replace(old, new)))
        with self.assertRaises(session.Blocked):
            normalized(local.replace("#3", "#2"))

    def test_reports_do_not_confuse_standard_and_elevated_runs(self):
        rows = [row("native"), row("better")]
        for level, label in [(8192, "普通权限"), (12288, "管理员模式"), (None, "权限未标注")]:
            report.export(rows, self.dir, input_integrity=level)
            header = (self.dir / "report.html").read_text(encoding="utf-8").split("</header>")[0]
            self.assertIn(label, header)

    def test_standard_suite_rejects_high_integrity(self):
        import asyncio

        bridge = SimpleNamespace(
            info=lambda: {"server_packages": {"windows-mcp": "0.9.1"}, "input_integrity": 12288}
        )
        with self.assertRaises(session.Blocked):
            asyncio.run(benchmark.benchmark(bridge, self.dir / "never", standard=True))
        self.assertFalse((self.dir / "never").exists())

    def test_native_only_discovery_does_not_fall_back_to_external(self):
        with (
            patch.object(session, "MANAGED", self.dir / "missing"),
            patch.object(session, "LEGACY", self.dir / "environment.json"),
        ):
            self.assertIsNone(session.discover(managed_only=True))

    def test_do_not_run_high_integrity_suite_on_medium_service(self):
        import asyncio

        bridge = SimpleNamespace(
            info=lambda: {"server_packages": {"windows-mcp": "0.9.1"}, "input_integrity": 8192}
        )
        with self.assertRaises(session.Blocked):
            asyncio.run(benchmark.benchmark(bridge, self.dir / "never"))
        self.assertFalse((self.dir / "never").exists())

    def test_launch_cancellation_is_a_clear_blocker(self):
        import pywintypes

        with patch(
            "win32com.shell.shell.ShellExecuteEx",
            side_effect=pywintypes.error(1223, "RunAs", "cancelled"),
        ):
            with self.assertRaisesRegex(session.Blocked, "UAC"):
                lifecycle.launch(True, False)


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_managed_only_flag_propagates(self):
        with (
            patch.object(lifecycle.session, "discover", return_value=None) as discover,
            patch.object(lifecycle, "launch", side_effect=session.Blocked("mocked")),
            patch.object(lifecycle, "connect", new_callable=AsyncMock) as connect,
        ):
            with self.assertRaisesRegex(session.Blocked, "mocked"):
                await lifecycle.start(admin=True, managed_only=True)
            discover.assert_called_once_with(managed_only=True)
            connect.assert_not_called()
