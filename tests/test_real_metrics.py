"""Synthetic tests for the offline application comparison."""

import json
import unittest

from better_windows_mcp.real_metrics import summarize


def pair(app="editor", scale=100, scenario="workflow", number=1, times=(10.0, 8.0)):
    return [
        {
            "app": app,
            "scale_pct": scale,
            "scenario": scenario,
            "pair": number,
            "variant": variant,
            "passed": True,
            "seconds": elapsed,
            "attempted": 1,
            "correct": 1,
            "wrong": 0,
            "blocked": 0,
            "calls": 3,
            "reads": 2,
            "read_seconds": elapsed / 2,
        }
        for variant, elapsed in zip(("native", "better"), times, strict=True)
    ]


class RealMetricTests(unittest.TestCase):
    def test_repeated_ids_are_scoped_to_application_scale_and_scenario(self):
        rows = (
            pair()
            + pair(scale=150, times=(2, 3))
            + pair(app="计算器", times=(4, 4))
            + pair(scenario="stale")
        )
        rows[0]["ui_text"] = "private"
        result = summarize(rows[::-1])
        self.assertEqual(result, summarize(rows))
        serialized = json.dumps(result, allow_nan=False)
        self.assertNotIn("private", serialized)
        self.assertEqual(json.loads(serialized), result)
        self.assertEqual(result["by_scenario"]["stale"]["pairs"], 1)
        workflow = result["by_scenario"]["workflow"]
        self.assertEqual(workflow["pairs"], 3)
        self.assertEqual(workflow["native"]["matched_seconds"], 16)
        self.assertEqual(workflow["better"]["matched_seconds"], 15)
        self.assertEqual(workflow["native"]["matched_median_seconds"], 4)
        self.assertEqual(workflow["better"]["read_seconds"], 7.5)
        paired = workflow["paired"]
        self.assertEqual(paired["both_passed"], 3)
        self.assertEqual(paired["total_reduction_pct"], 6.25)
        self.assertEqual(paired["median_reduction_pct"], 0)
        for key in ("faster_pairs", "slower_pairs", "tied_pairs"):
            self.assertEqual(paired[key], 1)
        editor = result["by_app"]["editor"]
        self.assertEqual(editor["150"]["workflow"]["paired"]["total_reduction_pct"], -50)
        self.assertEqual(editor["100"]["workflow"]["paired"]["total_reduction_pct"], 20)

    def test_failures_count_toward_outcomes_but_never_buy_time_savings(self):
        rows = pair() + pair(number=2, times=(100, 1)) + pair(number=3) + pair(number=4)
        rows[3].update(passed=False, wrong=1, correct=1, attempted=2)
        for i in (4, 6, 7):
            rows[i].update(passed=False, correct=0, wrong=1)
        group = summarize(rows)["by_scenario"]["workflow"]
        self.assertEqual(group["native"]["passed"], 2)
        self.assertEqual(group["native"]["success_rate"], 0.5)
        self.assertEqual(group["better"]["action_accuracy"], 3 / 5)
        self.assertEqual(group["better"]["calls"], 12)
        self.assertEqual(group["better"]["matched_calls"], 3)
        self.assertEqual(group["better"]["matched_reads"], 2)
        self.assertEqual(group["better"]["matched_read_seconds"], 4)
        self.assertEqual(group["native"]["seconds"], 130)
        self.assertEqual(group["native"]["matched_seconds"], 10)
        paired = group["paired"]
        for key in ("native_only", "better_only", "both_failed", "both_passed"):
            self.assertEqual(paired[key], 1)
        self.assertEqual(paired["total_reduction_pct"], 20)
        self.assertEqual(paired["read_time_reduction_pct"], 20)
        self.assertAlmostEqual(paired["action_accuracy_delta_pp"], 10)

    def test_blocking_is_not_an_attempt_and_no_shared_pass_has_no_reduction(self):
        rows = pair(scenario="stale")
        rows[0].update(passed=False, wrong=1, correct=0)
        rows[1].update(blocked=1, attempted=0, correct=0)
        group = summarize(rows)["by_scenario"]["stale"]
        self.assertIsNone(group["better"]["action_accuracy"])
        self.assertEqual(group["better"]["blocked"], 1)
        self.assertEqual(group["native"]["action_accuracy"], 0)
        self.assertEqual(group["paired"]["success_delta_pp"], 100)
        self.assertIsNone(group["paired"]["action_accuracy_delta_pp"])
        self.assertEqual(group["paired"]["both_passed"], 0)
        self.assertEqual(group["paired"]["faster_pairs"], 0)
        for key, value in group["paired"].items():
            if key.endswith("_reduction_pct"):
                self.assertIsNone(value)
        for key, value in group["native"].items():
            if key.startswith("matched_"):
                self.assertIsNone(value)

    def test_local_reads_and_zero_denominators(self):
        rows = pair(scenario="read", times=(0, 1))
        for row in rows:
            row.update(attempted=0, correct=0, calls=0)
        group = summarize(rows)["by_scenario"]["read"]
        self.assertEqual(group["native"]["reads"], 2)
        self.assertIsNone(group["better"]["action_accuracy"])
        self.assertEqual(group["paired"]["slower_pairs"], 1)
        self.assertEqual(group["paired"]["relative_pairs"], 0)
        self.assertIsNone(group["paired"]["total_reduction_pct"])
        self.assertIsNone(group["paired"]["median_reduction_pct"])
        self.assertIsNone(group["paired"]["calls_reduction_pct"])
        self.assertIsNone(group["paired"]["read_time_reduction_pct"])

    def test_different_application_scale_or_task_cannot_complete_a_pair(self):
        a, b = pair()
        for rows in (
            [],
            [a],
            [a, b, a],
            [a, {**b, "app": "other"}],
            [a, {**b, "scale_pct": 150}],
            [a, {**b, "pair": 2}],
            [a, {**b, "scenario": "read"}],
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                summarize(rows)

    def test_reject_missing_invalid_or_inconsistent_fields(self):
        a, b = pair()
        for key in b:
            with self.subTest(key=key), self.assertRaises(ValueError):
                summarize([a, {k: v for k, v in b.items() if k != key}])
        for change in (
            {"app": " "},
            {"scale_pct": 0},
            {"scale_pct": 100.0},
            {"pair": True},
            {"variant": "unknown"},
            {"scenario": "unknown"},
            {"passed": 1},
            {"attempted": -1},
            {"wrong": True},
            {"correct": 2},
            {"calls": 0},
            {"blocked": 0.1},
            {"seconds": float("inf")},
            {"read_seconds": float("nan")},
            {"read_seconds": -1},
            {"read_seconds": 9},
            {"reads": 0},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                summarize([a, {**b, **change}])
