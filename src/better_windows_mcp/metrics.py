"""Paired Windows MCP benchmark summaries. No raw UI content is copied."""

from collections import defaultdict
from math import comb, isfinite
from statistics import median

_COUNTS = ("attempted", "correct", "wrong", "false_success", "calls")


def _pair_rows(rows):
    indexed = defaultdict(dict)
    kinds = {}
    for i, row in enumerate(rows):
        missing = {
            "pair",
            "variant",
            "kind",
            "scenario",
            "passed",
            "seconds",
            *_COUNTS,
        } - row.keys()
        if missing:
            raise ValueError(f"Row {i} missing fields: {sorted(missing)}")
        scenario, kind, variant = row["scenario"], row["kind"], row["variant"]
        if not isinstance(scenario, str) or not scenario.strip() or type(row["pair"]) is not int:
            raise ValueError(f"Invalid scenario or pair in row {i}")
        if kind not in ("normal", "fault") or variant not in ("native", "better"):
            raise ValueError(f"Invalid kind or variant in row {i}")
        if kinds.setdefault(scenario, kind) != kind:
            raise ValueError("Each scenario must have exactly one kind")
        seconds = row["seconds"]
        if type(seconds) not in (float, int) or not isfinite(seconds) or seconds < 0:
            raise ValueError(f"Invalid elapsed time in row {i}")
        if type(row["passed"]) is not bool:
            raise ValueError(f"Expected a boolean verdict in row {i}")
        if any(type(row[k]) is not int or row[k] < 0 for k in _COUNTS):
            raise ValueError(f"Invalid counts in row {i}")
        if not row["correct"] + row["wrong"] <= row["attempted"] <= row["calls"]:
            raise ValueError(f"Inconsistent action counts in row {i}")
        pair = indexed[kind, scenario, row["pair"]]
        if variant in pair:
            raise ValueError(f"Duplicate variant in row {i}")
        pair[variant] = row
    if not indexed or any(len(p) != 2 for p in indexed.values()):
        raise ValueError("Expected complete native/better pairs")
    return [(p["native"], p["better"]) for p in indexed.values()]


def _arm(rows):
    totals = {k: sum(row[k] for row in rows) for k in (*_COUNTS, "seconds")}
    n = len(rows)
    passed = sum(row["passed"] for row in rows)
    wrong_runs = sum(row["wrong"] > 0 for row in rows)
    false_runs = sum(row["false_success"] > 0 for row in rows)
    attempted = totals["attempted"]
    return {
        **totals,
        "passed": passed,
        "success_rate": passed / n,
        "action_accuracy": totals["correct"] / attempted if attempted else None,
        "unclassified": attempted - totals["correct"] - totals["wrong"],
        "wrong_runs": wrong_runs,
        "wrong_run_rate": wrong_runs / n,
        "false_success_runs": false_runs,
        "false_success_rate": false_runs / n,
    }


def _cost(pairs, key):
    native = [a[key] for a, _ in pairs]
    better = [b[key] for _, b in pairs]
    deltas = [b - a for a, b in zip(native, better, strict=True)]
    reductions = [100 * (a - b) / a for a, b in zip(native, better, strict=True) if a]
    return {
        "native_median": median(native) if native else None,
        "better_median": median(better) if better else None,
        "delta_median": median(deltas) if deltas else None,
        "reduction_pct_median": median(reductions) if reductions else None,
        "relative_pairs": len(reductions),
    }


def _exact_mcnemar(native_only, better_only):
    """Two-sided fair-coin test on discordant pairs, undefined with no discordance."""
    n = native_only + better_only
    if n == 0:
        return None
    tail = sum(comb(n, i) for i in range(min(native_only, better_only) + 1))
    return min(1.0, (2 * tail) / (2**n))


def _group(pairs):
    native = _arm([a for a, _ in pairs])
    better = _arm([b for _, b in pairs])
    successes = [(a, b) for a, b in pairs if a["passed"] and b["passed"]]
    native_only = native["passed"] - len(successes)
    better_only = better["passed"] - len(successes)

    def change(key):
        if native[key] is None or better[key] is None:
            return None
        return 100 * (better[key] - native[key])

    return {
        "pairs": len(pairs),
        "native": native,
        "better": better,
        "paired": {
            "both_passed": len(successes),
            "native_only": native_only,
            "better_only": better_only,
            "both_failed": len(pairs) - len(successes) - native_only - better_only,
            "exact_mcnemar_p": _exact_mcnemar(native_only, better_only),
            "success_delta_pp": change("success_rate"),
            "action_accuracy_delta_pp": change("action_accuracy"),
            "wrong_run_delta_pp": change("wrong_run_rate"),
            "false_success_delta_pp": change("false_success_rate"),
            "seconds": _cost(successes, "seconds"),
            "calls": _cost(successes, "calls"),
        },
    }


def summarize(rows: list[dict]) -> dict:
    """Compare matched (kind, scenario, pair) trials, including failures.

    Rates are fractions. Accuracy pools correct / attempted actions. Error rates
    count affected trials, even when several errors occurred in one trial.
    Percentage-point changes are better minus native. Cost comparisons only use
    shared successes. Positive relative reductions indicate savings.

    Use per-kind and per-scenario results for interpretation. The overall result
    reflects the chosen test mix. McNemar's p assumes independent matched pairs,
    an assumption that repeated runs on a single desktop may not satisfy.
    """
    pairs = _pair_rows(rows)

    def grouped(key):
        groups = defaultdict(list)
        for pair in pairs:
            groups[pair[0][key]].append(pair)
        return {name: _group(groups[name]) for name in sorted(groups)}

    return {
        "overall": _group(pairs),
        "by_kind": grouped("kind"),
        "by_scenario": grouped("scenario"),
    }
