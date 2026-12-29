"""Matched normal-task costs and round-level bootstrap intervals."""

from collections import Counter, defaultdict
from math import fsum
from random import Random
from statistics import median, quantiles

from .metrics import _pair_rows

SEED = 20261229
RESAMPLES = 10_000


def _arm(rows):
    attempts = [read for row in rows for read in row.get("reads", ())]
    observed = bool(rows) and all("reads" in row for row in rows)
    readers = Counter(
        step["reader"]
        for row in rows
        for step in row.get("steps", ())
        if isinstance(step.get("reader"), str) and step["reader"]
    )
    # Missing instrumentation in a legacy file is different from zero calls.
    snapshots = [r["tools"].get("Snapshot", 0) for r in rows if "tools" in r]
    times = [r["tool_seconds"].get("Snapshot", 0) for r in rows if "tool_seconds" in r]
    return {
        "total_seconds": fsum(r["seconds"] for r in rows),
        "median_seconds": median(r["seconds"] for r in rows) if rows else None,
        "calls": sum(r["calls"] for r in rows),
        "snapshot_calls": sum(snapshots) if len(snapshots) == len(rows) else None,
        "snapshot_seconds": fsum(times) if len(times) == len(rows) else None,
        "readers": dict(sorted(readers.items())),
        "read_attempts": len(attempts) if observed else None,
        "read_seconds": fsum(r["seconds"] for r in attempts) if observed else None,
        "completed_reads": sum(r["complete"] for r in attempts) if observed else None,
        "window_reads": (
            sum(r["source"] == "window_uia" and r["complete"] for r in attempts)
            if observed
            else None
        ),
    }


def _reductions(times):
    native = fsum(a for a, _ in times)
    better = fsum(b for _, b in times)
    ratios = [100 * (a - b) / a for a, b in times if a]
    return (
        100 * (native - better) / native if native else None,
        median(ratios) if ratios else None,
    )


def _interval(values):
    # The first and last of 39 inclusive sample quantiles are p2.5 and p97.5.
    # Do not quietly discard resamples with a zero native denominator.
    if not values or None in values:
        return None
    cuts = quantiles(values, n=40, method="inclusive")
    return [cuts[0], cuts[-1]]


def _bootstrap(blocks):
    totals, medians = [], []
    if len(blocks) >= 2:
        rng = Random(SEED)
        for _ in range(RESAMPLES):
            sample = rng.choices(blocks, k=len(blocks))
            total, middle = _reductions([trial for block in sample for trial in block])
            totals.append(total)
            medians.append(middle)
    return {
        "blocks": len(blocks),
        "seed": SEED,
        "resamples": len(totals),
        "total_reduction_pct_ci95": _interval(totals),
        "median_reduction_pct_ci95": _interval(medians),
    }


def _group(pairs):
    matched = [(a, b) for a, b in pairs if a["passed"] and b["passed"]]
    blocks = defaultdict(list)
    for a, b in matched:
        blocks[a["pair"]].append((a["seconds"], b["seconds"]))
    ordered = [sorted(blocks[k]) for k in sorted(blocks)]
    times = [trial for block in ordered for trial in block]
    total, middle = _reductions(times)
    return {
        "pairs": len(pairs),
        "both_passed": len(matched),
        "faster_pairs": sum(b < a for a, b in times),
        "tied_pairs": sum(b == a for a, b in times),
        "slower_pairs": sum(b > a for a, b in times),
        "relative_pairs": sum(a > 0 for a, _ in times),
        "native": _arm([a for a, _ in matched]),
        "better": _arm([b for _, b in matched]),
        "total_reduction_pct": total,
        "median_reduction_pct": middle,
        "bootstrap": _bootstrap(ordered),
    }


def analyze(rows: list[dict]) -> dict:
    """Compare normal tasks only, measuring costs on jointly successful pairs.

    Positive reductions mean less time in the better arm. The total reduction
    uses summed seconds, while the paired median gives each task equal weight.
    Each bootstrap draw samples whole round IDs with replacement, preserving
    both arms and all included scenarios within each round. The 95% intervals
    describe variation on this machine under repeated sampling of such rounds.
    Fewer than two rounds or undefined bootstrap ratios yield null intervals.
    """
    normal = [row for row in rows if row["kind"] == "normal"]
    pairs = _pair_rows(normal) if normal else []
    scenarios = defaultdict(list)
    for pair in pairs:
        scenarios[pair[0]["scenario"]].append(pair)
    return {
        "normal": _group(pairs),
        "by_scenario": {name: _group(scenarios[name]) for name in sorted(scenarios)},
    }
