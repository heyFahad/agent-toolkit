import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(ROOT / "scripts"))
import worklog  # noqa: E402

PROFILE = json.loads((FIXTURES / "profile.json").read_text(encoding="utf-8"))
CUSTOM = {**PROFILE, "columns": [
    {"header": "Employee", "value": "E42"},
    {"header": "Day", "field": "date", "format": "%d/%m/%Y"},
    {"header": "Time", "field": "hours", "format": "decimal"},
    {"header": "What", "field": "description"}]}
NOW = datetime(2026, 12, 17, 10, 0, 0)


def row(**kw):
    return {"date": "2026-12-15", "hours": "01:30", "tag": "", "team": "", "description": "Fix login", **kw}


class Export(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.ledger = self.d / "exported.csv"

    def export(self, rows, profile=CUSTOM):
        return worklog.write_export(rows, self.d / "out", self.ledger, NOW, profile)

    def test_columns_order_format_and_fixed_value(self):
        text = self.export([row()]).read_text(encoding="utf-8")
        self.assertEqual(text.splitlines(), ["Employee,Day,Time,What", "E42,15/12/2026,1.5,Fix login"])

    def test_decimal_hours(self):
        for hours, want in {"01:00": "1", "01:30": "1.5", "00:05": "0.08", "01:45": "1.75", "10:00": "10"}.items():
            with self.subTest(hours):
                self.assertEqual(worklog.csv_row(row(hours=hours), CUSTOM)["Time"], want)

    def test_formats_have_defaults(self):
        profile = {"columns": [{"header": h, "field": h} for h in ("date", "hours", "description")]}
        self.assertEqual(worklog.csv_row(row(), profile),
                         {"date": "2026-12-15", "hours": "01:30", "description": "Fix login"})

    def test_ledger_keeps_its_own_columns(self):
        self.export([row()])
        with self.ledger.open(newline="", encoding="utf-8") as f:
            lines = list(csv.reader(f))
        self.assertEqual(lines, [["Date", "Hours", "Tag", "Description", "Team", "ExportedAt"],
                                 ["2026-12-15", "01:30", "", "Fix login", "", "2026-12-17T10:00:00"]])

    def test_ledger_is_backed_up_before_each_export(self):
        backup = self.d / "exported.backup.csv"
        self.export([row()])
        self.assertFalse(backup.exists())
        before = self.ledger.read_bytes()
        self.export([row(description="Second")])
        self.assertEqual(backup.read_bytes(), before)

    def test_a_failed_backup_stops_the_export(self):
        self.export([row()])
        before = self.ledger.read_bytes()
        (self.d / "exported.backup.csv").mkdir()
        with self.assertRaises(OSError):
            self.export([row(date="2026-12-20", description="Second")])
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertEqual(len(list((self.d / "out").glob("*.csv"))), 1)

    def test_non_ascii_survives_an_ascii_locale(self):
        code = ("import sys, json; from datetime import datetime; from pathlib import Path;"
                "sys.path.insert(0, sys.argv[1]); import worklog; d = Path(sys.argv[2]);"
                "p = json.loads(sys.argv[3]); r = json.loads(sys.argv[4]);"
                "worklog.write_export([r], d / 'out', d / 'exported.csv', datetime(2026, 12, 17), p)")
        env = {**os.environ, "LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}
        r = subprocess.run([sys.executable, "-c", code, str(ROOT / "scripts"), str(self.d),
                            json.dumps(CUSTOM), json.dumps(row(description="Zoë – café"))],
                           env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = next((self.d / "out").glob("*.csv")).read_text(encoding="utf-8")
        self.assertIn("Zoë – café", out)
        self.assertEqual(worklog.load_ledger(self.ledger)[0]["Description"], "Zoë – café")


if __name__ == "__main__":
    unittest.main()
