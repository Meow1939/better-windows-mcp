"""Export an offline comparison without recording process IDs, credentials or UI text."""

import csv
import json
from pathlib import Path

from .metrics import summarize

COLUMNS = (
    "pair",
    "scenario",
    "kind",
    "variant",
    "passed",
    "seconds",
    "calls",
    "attempted",
    "correct",
    "wrong",
    "blocked",
    "false_success",
)


def export(rows, output: Path):
    summary = summarize(rows)
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    data = [{key: row[key] for key in COLUMNS} for row in rows]
    payload = json.dumps(
        {"rows": data, "summary": summary}, ensure_ascii=True, allow_nan=False
    ).replace("<", r"\u003c")
    (output / "report.html").write_text(
        template.replace("/*REPORT_DATA*/null", payload), encoding="utf-8"
    )
    with (output / "trials.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(data)
    return summary
