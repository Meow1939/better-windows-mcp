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
    "snapshot_calls",
    "window_reads",
    "completed_reads",
    "read_seconds",
)


def export(rows, output: Path, performance=None, *, input_integrity=None):
    summary = summarize(rows)
    template = Path(__file__).with_name("report.html").read_text(encoding="utf-8")
    label = {8192: "普通权限", 12288: "管理员模式"}.get(input_integrity, "权限未标注")
    template = template.replace("<!--INTEGRITY-->", label)
    data = []
    for row in rows:
        item = {key: row.get(key) for key in COLUMNS}
        if "reads" in row:
            reads = row["reads"]
            item.update(
                snapshot_calls=row["tools"].get("Snapshot", 0),
                window_reads=sum(r["source"] == "window_uia" and r["complete"] for r in reads),
                completed_reads=sum(r["complete"] for r in reads),
                read_seconds=round(sum(r["seconds"] for r in reads), 6),
            )
        data.append(item)
    payload = json.dumps(
        {"rows": data, "summary": summary, "performance": performance},
        ensure_ascii=True,
        allow_nan=False,
    ).replace("<", r"\u003c")
    (output / "report.html").write_text(
        template.replace("/*REPORT_DATA*/null", payload), encoding="utf-8"
    )
    with (output / "trials.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(data)
    return summary
