"""Check the offline export contract without opening a browser or desktop."""

import csv
import json
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from better_windows_mcp import real_report
from better_windows_mcp.real_metrics import summarize


def pair(app="VS Code", scale=100, scenario="workflow"):
    return [
        {
            "app": app,
            "scale_pct": scale,
            "scenario": scenario,
            "pair": 1,
            "variant": variant,
            "passed": True,
            "seconds": 2.75,
            "attempted": 0,
            "correct": 0,
            "wrong": 0,
            "blocked": 0,
            "calls": 2,
            "reads": 2,
            "read_seconds": 1.25,
            "private": "unpublished-note",
            "steps": [{"text": "unpublished-message"}],
        }
        for variant in ("native", "better")
    ]


class Document(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.urls = []
        self.scripts = 0

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.scripts += 1
        for name, value in attrs:
            if name == "id":
                self.ids.append(value)
            elif name in {"src", "href", "srcset"}:
                self.urls.append(value)


class RealReportTests(unittest.TestCase):
    def setUp(self):
        self.output = Path(self.enterContext(tempfile.TemporaryDirectory())) / "export"

    def test_public_fields_and_summaries_are_consistent(self):
        rows = (
            pair()
            + pair("Microsoft Edge", 150, "read")
            + pair("Notepad++", 100, "stale")
            + pair("Notepad++ Scintilla", 100, "workflow")
        )
        rows[4].update(passed=False, attempted=1, wrong=1)
        rows[5].update(blocked=1)
        summary = real_report.export(rows, self.output)
        self.assertEqual(summary, summarize(rows))
        self.assertEqual(summary["by_scenario"]["stale"]["paired"]["both_passed"], 0)
        self.assertEqual(
            {f.name for f in self.output.iterdir()}, {"report.html", "trials.csv", "summary.json"}
        )
        for f in self.output.iterdir():
            self.assertNotIn("unpublished-", f.read_text(encoding="utf-8-sig"))
        self.assertEqual(
            json.loads((self.output / "summary.json").read_text(encoding="utf-8")), summary
        )
        html = (self.output / "report.html").read_text(encoding="utf-8")
        embedded = json.JSONDecoder().raw_decode(html.split("const data=", 1)[1])[0]
        self.assertEqual(embedded["summary"], summary)
        expected = [{k: r[k] for k in real_report.COLUMNS} for r in rows]
        self.assertEqual(embedded["rows"], expected)
        with (self.output / "trials.csv").open(encoding="utf-8-sig", newline="") as f:
            csv_rows = list(csv.DictReader(f))
        self.assertEqual(csv_rows, [{k: str(v) for k, v in r.items()} for r in expected])

    def test_single_scenario_offline_structure(self):
        real_report.export(pair("Microsoft Edge", 200, "read"), self.output)
        html = (self.output / "report.html").read_text(encoding="utf-8")
        doc = Document()
        doc.feed(html)
        self.assertEqual(doc.scripts, 1)
        self.assertFalse(doc.urls)
        self.assertEqual(len(doc.ids), len(set(doc.ids)))
        self.assertTrue({"tabs", "profile", "detail", "failures"}.issubset(doc.ids))
        self.assertIn("default-src 'none'", html)
        self.assertIn("共同达标", html)
        self.assertIn("渲染倍率", html)
        self.assertIn("未达标", html)
        self.assertNotIn("/*REPORT_DATA*/", html)
        self.assertNotIn("innerHTML", html)

    def test_rejects_unreviewed_names_and_incomplete_data_before_writing(self):
        for rows in (pair("=1+1"), pair("private-window-title"), pair()[:1]):
            with self.assertRaises(ValueError):
                real_report.export(rows, self.output)
            self.assertFalse(self.output.exists())

    def test_script_boundary_is_escaped_even_for_future_labels(self):
        with patch.object(real_report, "ALLOWED_APPS", ("</script>",)):
            real_report.export(pair("</script>"), self.output)
        html = (self.output / "report.html").read_text(encoding="utf-8")
        self.assertEqual(html.count("</script>"), 1)
        self.assertIn(r"\u003c/script>", html)
