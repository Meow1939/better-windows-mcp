"""Synthetic observations only, no live desktop or MCP connection."""

import json
import unittest

from better_windows_mcp.metrics import summarize


def trial(variant, pair=1, **overrides):
    return {
        "pair": pair,
        "variant": variant,
        "scenario": "routine",
        "kind": "normal",
        "passed": True,
        "attempted": 2,
        "correct": 2,
        "wrong": 0,
        "false_success": 0,
        "calls": 4,
        "seconds": 6.0,
        **overrides,
    }


class MetricTests(unittest.TestCase):
    def test_scenarios_use_independent_pair_identifiers(self):
        fault = {"scenario": "blocked", "kind": "fault"}
        rows = [
            trial("better", **fault, attempted=0, correct=0, confidential="not published"),
            trial("native"),
            trial("native", **fault, passed=False, correct=0, wrong=2, false_success=2),
            trial("better"),
        ]
        result = summarize(rows)
        self.assertNotIn("not published", json.dumps(result, allow_nan=False))
        self.assertEqual(result["by_kind"]["normal"]["pairs"], 1)
        self.assertEqual(result["by_kind"]["fault"], result["by_scenario"]["blocked"])
        group = result["overall"]
        self.assertEqual(group["pairs"], 2)
        self.assertEqual(group["native"]["wrong"], 2)
        self.assertEqual(group["native"]["wrong_runs"], 1)
        self.assertEqual(group["native"]["wrong_run_rate"], 0.5)
        self.assertEqual(group["native"]["false_success_rate"], 0.5)
        self.assertEqual(group["paired"]["success_delta_pp"], 50)
        self.assertEqual(group["paired"]["false_success_delta_pp"], -50)
        self.assertEqual(group["paired"]["action_accuracy_delta_pp"], 50)
        self.assertIsNone(result["by_kind"]["fault"]["better"]["action_accuracy"])
        self.assertIsNone(result["by_kind"]["fault"]["paired"]["action_accuracy_delta_pp"])

    def test_paired_costs_are_not_differences_between_arm_medians(self):
        rows = []
        for i, (a, b) in enumerate(((1, 12), (10, 8), (11, 10))):
            rows.extend([trial("native", i, seconds=a), trial("better", i, seconds=b, calls=3)])
        # One very fast failure must not earn an efficiency improvement.
        rows.extend([trial("native", 4, seconds=100), trial("better", 4, seconds=0, passed=False)])
        paired = summarize(rows)["overall"]["paired"]
        self.assertEqual(paired["both_passed"], 3)
        self.assertEqual(paired["native_only"], 1)
        self.assertEqual(paired["seconds"]["native_median"], 10)
        self.assertEqual(paired["seconds"]["better_median"], 10)
        self.assertEqual(paired["seconds"]["delta_median"], -1)
        self.assertAlmostEqual(paired["seconds"]["reduction_pct_median"], 100 / 11)
        self.assertEqual(paired["calls"]["reduction_pct_median"], 25)

    def test_zero_cost_baseline_and_no_discordance(self):
        rows = [trial("native", seconds=0), trial("better", seconds=0.5)]
        paired = summarize(rows)["overall"]["paired"]
        self.assertEqual(paired["seconds"]["delta_median"], 0.5)
        self.assertIsNone(paired["seconds"]["reduction_pct_median"])
        self.assertEqual(paired["seconds"]["relative_pairs"], 0)
        self.assertIsNone(paired["exact_mcnemar_p"])

    def test_forward_and_reverse_discordance(self):
        for winner in ("native", "better"):
            with self.subTest(winner=winner):
                rows = [
                    trial(v, i, passed=v == winner) for i in range(6) for v in ("native", "better")
                ]
                rows.extend([trial("native", 6, passed=False), trial("better", 6, passed=False)])
                paired = summarize(rows)["overall"]["paired"]
                self.assertEqual(paired["exact_mcnemar_p"], 2 / 64)
                self.assertEqual(paired[winner + "_only"], 6)
                self.assertEqual(paired["both_failed"], 1)
                self.assertEqual(paired["both_passed"], 0)
                self.assertIsNone(paired["seconds"]["native_median"])
                self.assertIsNone(paired["calls"]["delta_median"])

    def test_pooled_accuracy_and_unclassified_actions(self):
        rows = [
            trial("native"),
            trial("better"),
            trial("native", 2, correct=1, attempted=4, wrong=2, passed=False),
            trial("better", 2),
        ]
        native = summarize(rows)["overall"]["native"]
        self.assertEqual(native["action_accuracy"], 3 / 6)
        self.assertEqual(native["unclassified"], 1)

    def test_incomplete_or_ambiguous_groups(self):
        a, b = trial("native"), trial("better")
        for rows in [
            [],
            [a],
            [a, a, b],
            [a, trial("better", pair=2)],
            [a, trial("better", scenario="elsewhere")],
            [a, trial("better", kind="fault")],
        ]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                summarize(rows)

    def test_malformed_records_rejected(self):
        for overrides in [
            {"kind": "training"},
            {"passed": "false"},
            {"wrong": True},
            {"attempted": 1},
            {"wrong": -1},
            {"calls": 1},
            {"correct": 1.5},
            {"seconds": float("nan")},
            {"seconds": float("inf")},
            {"seconds": -1},
        ]:
            with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                summarize([trial("native"), trial("better", **overrides)])
        with self.assertRaises(ValueError):
            summarize([trial("native"), {}])
