"""Offline cost comparison tests with synthetic paired runs."""

import json
import unittest

from better_windows_mcp.performance import analyze


def trials(pair, scenario, native, better):
    return [
        {
            "kind": "normal",
            "scenario": scenario,
            "pair": pair,
            "variant": variant,
            "passed": True,
            "seconds": seconds,
            "attempted": 1,
            "correct": 1,
            "wrong": 0,
            "false_success": 0,
            "calls": 3,
            "tools": {"Click": 1, "Snapshot": 2},
            "tool_seconds": {"Click": 0.25, "Snapshot": 0.5},
            "steps": [{"action": "click"}],
        }
        for variant, seconds in (("native", native), ("better", better))
    ]


class PerformanceTests(unittest.TestCase):
    def test_read_fallback_costs_are_counted_and_not_double_credited(self):
        rows = trials(1, "workflow", 10, 7)
        rows[1]["reads"] = [
            {"source": "window_uia", "seconds": 0.25, "complete": False},
            {"source": "snapshot", "seconds": 0.5, "complete": True},
            {"source": "window_uia", "seconds": 0.125, "complete": True},
        ]
        stats = analyze(rows)["normal"]
        self.assertIsNone(stats["native"]["read_seconds"])
        self.assertEqual(stats["better"]["read_attempts"], 3)
        self.assertEqual(stats["better"]["completed_reads"], 2)
        self.assertEqual(stats["better"]["window_reads"], 1)
        self.assertEqual(stats["better"]["read_seconds"], 0.875)

    def test_normal_only_weighted_total_and_per_pair_median(self):
        rows = trials(1, "workflow", 10, 5) + trials(1, "relocate", 1, 2)
        rows.extend({**r, "kind": "fault"} for r in trials(1, "replay", 900, 1))
        rows[1]["steps"][0]["reader"] = "win32"
        result = analyze(rows)
        group = result["normal"]
        self.assertEqual(set(result["by_scenario"]), {"workflow", "relocate"})
        self.assertEqual(result["by_scenario"]["workflow"]["total_reduction_pct"], 50)
        self.assertEqual(group["faster_pairs"], 1)
        self.assertEqual(group["slower_pairs"], 1)
        self.assertEqual(group["native"]["total_seconds"], 11)
        self.assertEqual(group["better"]["median_seconds"], 3.5)
        self.assertEqual(group["native"]["snapshot_calls"], 4)
        self.assertEqual(group["better"]["snapshot_seconds"], 1)
        self.assertEqual(group["better"]["readers"], {"win32": 1})
        self.assertEqual(group["native"]["readers"], {})
        self.assertAlmostEqual(group["total_reduction_pct"], 100 * 4 / 11)
        self.assertEqual(group["median_reduction_pct"], -25)
        self.assertIsNone(group["bootstrap"]["median_reduction_pct_ci95"])
        self.assertEqual(group["bootstrap"]["resamples"], 0)

    def test_opposing_task_changes_cancel_within_each_bootstrap_block(self):
        # Each round contains one faster and one slower task. Independently
        # sampling individual tasks would produce a nonzero interval width.
        rows = (
            trials(1, "workflow", 10, 5)
            + trials(1, "relocate", 10, 15)
            + trials(2, "workflow", 10, 15)
            + trials(2, "relocate", 10, 5)
        )
        result = analyze(rows)
        self.assertEqual(result, analyze(rows[::-1]))
        stats = result["normal"]["bootstrap"]
        self.assertEqual(stats["blocks"], 2)
        self.assertEqual(stats["resamples"], 10_000)
        self.assertEqual(stats["seed"], 20261229)
        self.assertEqual(stats["total_reduction_pct_ci95"], [0, 0])
        self.assertEqual(stats["median_reduction_pct_ci95"], [0, 0])
        workflow = result["by_scenario"]["workflow"]["bootstrap"]
        self.assertEqual(workflow["total_reduction_pct_ci95"], [-50, 50])
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_failures_do_not_reduce_cost_and_old_records_may_lack_telemetry(self):
        rows = trials(1, "workflow", 99, 0) + trials(2, "workflow", 10, 10)
        rows[1]["passed"] = False
        for key in ("steps", "tools", "tool_seconds"):
            del rows[2][key]
        group = analyze(rows)["normal"]
        self.assertEqual(group["pairs"], 2)
        self.assertEqual(group["both_passed"], 1)
        self.assertEqual(group["tied_pairs"], 1)
        self.assertEqual(group["total_reduction_pct"], 0)
        self.assertEqual(group["native"]["total_seconds"], 10)
        self.assertIsNone(group["native"]["snapshot_calls"])
        self.assertIsNone(group["native"]["snapshot_seconds"])
        self.assertEqual(group["native"]["readers"], {})
        self.assertEqual(group["better"]["snapshot_calls"], 2)

    def test_zero_baselines_and_absent_normal_tasks(self):
        group = analyze(trials(1, "workflow", 0, 2) + trials(2, "workflow", 0, 2))["normal"]
        self.assertIsNone(group["total_reduction_pct"])
        self.assertIsNone(group["median_reduction_pct"])
        self.assertIsNone(group["bootstrap"]["total_reduction_pct_ci95"])
        self.assertEqual(group["relative_pairs"], 0)
        faults = [{**r, "kind": "fault"} for r in trials(1, "replay", 3, 1)]
        result = analyze(faults)
        self.assertEqual(result["by_scenario"], {})
        self.assertEqual(result["normal"]["pairs"], 0)
        self.assertIsNone(result["normal"]["better"]["median_seconds"])
        self.assertIsNone(result["normal"]["total_reduction_pct"])

    def test_unpaired_and_duplicate_trials_rejected(self):
        rows = trials(1, "workflow", 2, 1)
        for invalid in (rows[:1], rows + rows):
            with self.assertRaises(ValueError):
                analyze(invalid)
