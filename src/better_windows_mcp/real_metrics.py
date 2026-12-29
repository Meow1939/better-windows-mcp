"""Offline paired comparisons for real applications at different display scales."""

from collections import defaultdict
from math import fsum, isfinite
from statistics import median

_COUNTS = ("attempted", "correct", "wrong", "blocked", "calls", "reads")
_KEY = ("app", "scale_pct", "scenario", "pair")
_REQUIRED = {*_KEY, *_COUNTS, "variant", "passed", "seconds", "read_seconds"}


def _validate(row, index):
    if not isinstance(row, dict) or not _REQUIRED.issubset(row):
        raise ValueError(f"Incomplete trial in row {index}")
    if not isinstance(row["app"], str) or not row["app"].strip():
        raise ValueError(f"Missing application in row {index}")
    if type(row["scale_pct"]) is not int or row["scale_pct"] <= 0:
        raise ValueError(f"Invalid display scale in row {index}")
    if type(row["pair"]) is not int or row["pair"] < 0:
        raise ValueError(f"Invalid pair ID in row {index}")
    if row["scenario"] not in ("read", "workflow", "stale"):
        raise ValueError(f"Unknown scenario in row {index}")
    if row["variant"] not in ("native", "better") or type(row["passed"]) is not bool:
        raise ValueError(f"Invalid variant or verdict in row {index}")
    if any(type(row[k]) is not int or row[k] < 0 for k in _COUNTS):
        raise ValueError(f"Invalid count in row {index}")
    if not row["correct"] + row["wrong"] <= row["attempted"] <= row["calls"]:
        raise ValueError(f"Inconsistent action counts in row {index}")
    # Local UIA reads do not necessarily cause upstream MCP calls.
    for field in ("seconds", "read_seconds"):
        value = row[field]
        if type(value) not in (int, float) or not isfinite(value) or value < 0:
            raise ValueError(f"Invalid {field} in row {index}")
    if row["read_seconds"] > row["seconds"] + 0.001:  # Allow independent rounding.
        raise ValueError(f"Read time exceeds total time in row {index}")
    if not row["reads"] and row["read_seconds"]:
        raise ValueError(f"Read time without a recorded read in row {index}")


def _arm(rows, matched):
    counts = {k: sum(r[k] for r in rows) for k in _COUNTS}
    attempted = counts["attempted"]
    passed = sum(r["passed"] for r in rows)
    return {
        **counts,
        "passed": passed,
        "success_rate": passed / len(rows),
        "action_accuracy": counts["correct"] / attempted if attempted else None,
        "unclassified": attempted - counts["correct"] - counts["wrong"],
        "seconds": fsum(r["seconds"] for r in rows),
        "read_seconds": fsum(r["read_seconds"] for r in rows),
        "matched_seconds": fsum(r["seconds"] for r in matched) if matched else None,
        "matched_median_seconds": median(r["seconds"] for r in matched) if matched else None,
        "matched_calls": sum(r["calls"] for r in matched) if matched else None,
        "matched_reads": sum(r["reads"] for r in matched) if matched else None,
        "matched_read_seconds": fsum(r["read_seconds"] for r in matched) if matched else None,
    }


def _reduction(native, better):
    return (native - better) / native * 100 if native else None


def _group(pairs):
    matched = [(n, b) for n, b in pairs if n["passed"] and b["passed"]]
    native = _arm([n for n, _ in pairs], [n for n, _ in matched])
    better = _arm([b for _, b in pairs], [b for _, b in matched])
    native_only = native["passed"] - len(matched)
    better_only = better["passed"] - len(matched)
    times = [(n["seconds"], b["seconds"]) for n, b in matched]
    savings = [_reduction(n, b) for n, b in times if n]
    return {
        "pairs": len(pairs),
        "native": native,
        "better": better,
        "paired": {
            "both_passed": len(matched),
            "native_only": native_only,
            "better_only": better_only,
            "both_failed": len(pairs) - len(matched) - native_only - better_only,
            "faster_pairs": sum(b < n for n, b in times),
            "tied_pairs": sum(b == n for n, b in times),
            "slower_pairs": sum(b > n for n, b in times),
            "relative_pairs": len(savings),
            "total_reduction_pct": _reduction(native["matched_seconds"], better["matched_seconds"]),
            "median_reduction_pct": median(savings) if savings else None,
            "calls_reduction_pct": _reduction(native["matched_calls"], better["matched_calls"]),
            "read_time_reduction_pct": _reduction(
                native["matched_read_seconds"], better["matched_read_seconds"]
            ),
            "success_delta_pp": 100 * (better_only - native_only) / len(pairs),
            "action_accuracy_delta_pp": (
                100 * (better["action_accuracy"] - native["action_accuracy"])
                if native["attempted"] and better["attempted"]
                else None
            ),
        },
    }


def summarize(rows: list[dict]) -> dict:
    """Return by_scenario[name] and by_app[app][str(scale_pct)][name] groups.

    Rates are fractions. Counts and durations include failures unless prefixed
    with matched_. Timing wins and cost comparisons require both arms to pass.
    Reductions are positive for savings. Pair percentages omit zero baselines.
    """
    index = defaultdict(dict)
    for i, row in enumerate(rows):
        _validate(row, i)
        pair = index[tuple(row[k] for k in _KEY)]
        if row["variant"] in pair:
            raise ValueError(f"Duplicate variant in row {i}")
        pair[row["variant"]] = row
    if not index or any(len(pair) != 2 for pair in index.values()):
        raise ValueError("Expected complete native/better pairs at identical app, scale and task")

    scenarios = defaultdict(list)
    strata = defaultdict(list)
    for (app, scale, name, _), pair in sorted(index.items()):
        matched = pair["native"], pair["better"]
        scenarios[name].append(matched)
        strata[app, scale, name].append(matched)
    by_app = {}
    for (app, scale, name), pairs in strata.items():
        by_app.setdefault(app, {}).setdefault(str(scale), {})[name] = _group(pairs)
    return {
        "by_scenario": {name: _group(pairs) for name, pairs in scenarios.items()},
        "by_app": by_app,
    }
