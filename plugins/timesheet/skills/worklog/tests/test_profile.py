import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SCRIPT = ROOT / "scripts" / "worklog.py"
sys.path.insert(0, str(ROOT / "scripts"))
import worklog  # noqa: E402

PROFILE = json.loads((FIXTURES / "profile.json").read_text(encoding="utf-8"))


class DataRoot(unittest.TestCase):
    def test_argument_beats_environment_beats_home(self):
        with mock.patch.dict(os.environ, {"WORKLOG_HOME": "/from/env"}):
            self.assertEqual(worklog.data_root("/from/arg"), Path("/from/arg"))
            self.assertEqual(worklog.data_root(None), Path("/from/env"))
        with mock.patch.dict(os.environ):
            os.environ.pop("WORKLOG_HOME", None)
            self.assertEqual(worklog.data_root(None), Path.home() / ".worklog")

    def test_expands_home_and_keeps_spaces(self):
        with mock.patch.dict(os.environ, {"WORKLOG_HOME": "~/My Logs"}):
            self.assertEqual(worklog.data_root(None), Path.home() / "My Logs")

    def test_relative_folder_becomes_absolute(self):
        self.assertEqual(worklog.data_root("logs"), Path.cwd() / "logs")


class Profile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "profile.json"

    def test_starter_and_fixture_profiles_are_valid(self):
        for path in (ROOT / "assets" / "starter" / "profile.json", FIXTURES / "profile.json"):
            self.assertEqual(worklog.profile_problems(json.loads(path.read_text(encoding="utf-8"))), [])

    def test_starter_ships_the_default_limits(self):
        starter = worklog.load_profile(ROOT / "assets" / "starter" / "profile.json")
        self.assertEqual(starter["limits"], {"description_chars": 500, "row_minutes_min": 5,
                                             "row_minutes_max": 120})
        self.assertEqual([c["header"] for c in starter["columns"]],
                         ["Date", "Hours", "Description", "Team", "Tag"])

    def test_broken_json_names_file_and_line(self):
        self.path.write_text('{\n  "version": 1,\n  oops\n}', encoding="utf-8")
        with self.assertRaises(worklog.DataError) as err:
            worklog.load_profile(self.path)
        self.assertIn("profile.json line 3", err.exception.problems[0])

    def test_missing_profile_says_to_run_init(self):
        with self.assertRaises(worklog.DataError) as err:
            worklog.load_profile(self.path)
        self.assertIn("init", err.exception.problems[0])

    def test_optional_settings_are_filled_in(self):
        self.path.write_text(json.dumps({"version": 1, "columns": PROFILE["columns"]}), encoding="utf-8")
        p = worklog.load_profile(self.path)
        self.assertEqual(p["limits"], {"description_chars": 500, "row_minutes_min": 5,
                                       "row_minutes_max": 120})
        self.assertEqual(p["day_hours"], {"low": 6, "target": 8, "high": 10})
        self.assertEqual((p["ticket_prefixes"], p["personal_folders"], p["downloads"]), ({}, [], "~/Downloads"))

    def test_null_turns_a_limit_off(self):
        self.path.write_text(json.dumps({"version": 1, "columns": PROFILE["columns"],
                                         "limits": {"row_minutes_max": None}}), encoding="utf-8")
        limits = worklog.load_profile(self.path)["limits"]
        self.assertIsNone(limits["row_minutes_max"])
        self.assertEqual(limits["row_minutes_min"], 5)

    def test_problems_name_what_is_wrong(self):
        def change(fn):
            p = copy.deepcopy(PROFILE)
            fn(p)
            return p
        col = lambda p, i, **kw: p["columns"][i].update(kw)  # noqa: E731
        cases = {
            "hours": change(lambda p: p["columns"].pop(1)),
            "more than one column is headed 'Date'": change(lambda p: col(p, 1, header="Date")),
            "'project'": change(lambda p: col(p, 2, field="project")),
            "either field or value": change(lambda p: col(p, 2, value="x")),
            "HH:MM or decimal": change(lambda p: col(p, 1, format="H")),
            "row_minutes_min": change(lambda p: p["limits"].update(row_minutes_min=200)),
            "version": change(lambda p: p.update(version=2)),
            "description_chars": change(lambda p: p["limits"].update(description_chars="500")),
            "day_hours": change(lambda p: p.update(day_hours={"low": 9, "target": 8, "high": 10})),
            "day, month and year": change(lambda p: col(p, 0, format="%d/%m")),
            "unknown setting 'colums'": change(lambda p: p.update(colums=[])),
            "columns": change(lambda p: p.update(columns=[])),
            "must be a JSON object": [],
        }
        for text, data in cases.items():
            with self.subTest(text):
                self.assertTrue(any(text in x for x in worklog.profile_problems(data)),
                                worklog.profile_problems(data))

    def test_a_weekday_does_not_stand_in_for_the_day(self):
        p = copy.deepcopy(PROFILE)
        for fmt in ("%Y-%m-%A",  # 2026-12-08 and 2026-12-15 would both read 2026-12-Tuesday
                    "%m-%d (%A)"):  # 2025-01-01 and 2031-01-01 would both read 01-01 (Wednesday)
            with self.subTest(fmt):
                p["columns"][0]["format"] = fmt
                self.assertTrue(any("day, month and year" in x for x in worklog.profile_problems(p)))

    def test_mapped_fields(self):
        p = {"columns": [{"header": "Who", "value": "E42"}, {"header": "Day", "field": "date"}]}
        self.assertEqual(worklog.mapped(p), {"date"})


class RootInCommands(unittest.TestCase):
    def test_draft_defaults_to_the_chosen_folder(self):
        with tempfile.TemporaryDirectory(prefix="my logs ") as d:
            d = Path(d)
            (d / "out").mkdir()
            for f in ("profile.json", "teams.json"):
                (d / f).write_text((FIXTURES / f).read_text(encoding="utf-8"), encoding="utf-8")
            (d / "out" / "tasks.json").write_text("[]", encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPT), "--root", str(d), "compute",
                                str(d / "out" / "tasks.json")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((d / "out" / "draft.json").exists())

    def test_a_broken_file_is_reported_without_a_traceback_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "profile.json").write_text("{", encoding="utf-8")
            (d / "tasks.json").write_text("[]", encoding="utf-8")
            r = subprocess.run([sys.executable, str(SCRIPT), "--root", str(d), "compute",
                                str(d / "tasks.json"), "-o", str(d / "draft.json")],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            self.assertIn("profile.json line 1", r.stderr)
            self.assertNotIn("Traceback", r.stderr)
            self.assertFalse((d / "draft.json").exists())


if __name__ == "__main__":
    unittest.main()
