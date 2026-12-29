"""Export application comparisons with public labels and measured fields only."""

import csv
import json
from pathlib import Path

from .real_metrics import summarize

# Only reviewed public names may become keys in the report or cells in the CSV.
ALLOWED_APPS = ("VS Code", "Microsoft Edge", "Google Chrome", "Notepad++", "Notepad++ Scintilla")
COLUMNS = (
    "app",
    "scale_pct",
    "scenario",
    "pair",
    "variant",
    "passed",
    "seconds",
    "attempted",
    "correct",
    "wrong",
    "blocked",
    "calls",
    "reads",
    "read_seconds",
)


def export(rows: list[dict], output: Path) -> dict:
    """Save an offline report. Validate the complete input before writing any file."""
    public = []
    for row in rows:
        if not isinstance(row, dict) or row.get("app") not in ALLOWED_APPS:
            raise ValueError("Unapproved application label")
        public.append({k: row[k] for k in COLUMNS if k in row})
    summary = summarize(public)
    payload = json.dumps({"rows": public, "summary": summary}, allow_nan=False).replace(
        "<", r"\u003c"
    )
    template = Path(__file__).with_name("real_report.html").read_text(encoding="utf-8")
    marker = "/*REPORT_DATA*/null"
    if template.count(marker) != 1:
        raise ValueError("Invalid application report template")
    output.mkdir(parents=True, exist_ok=True)
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    (output / "report.html").write_text(template.replace(marker, payload), encoding="utf-8")
    with (output / "trials.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(public)
    return summary
