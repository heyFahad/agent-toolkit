import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SCRIPT = ROOT / "scripts" / "worklog.py"
sys.path.insert(0, str(ROOT / "scripts"))
import worklog  # noqa: E402

NO_TEAMS = "teams.json: there are no teams yet, and your CSV has a team column"
SHARED = ("profile.json", "teams.json", "logging-rules.md")


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="my logs ")
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.root = self.d / "data"

    def write(self, name, data, folder=None):
        path = (folder or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *map(str, args)],
                              capture_output=True, text=True)


class Init(Folder):
    def test_creates_a_private_folder_that_passes_check(self):
        lines = worklog.init(self.root, None)
        self.assertEqual(lines, [f"CREATED {self.root / f}" for f in SHARED])
        self.assertEqual(stat.S_IMODE(os.stat(self.root).st_mode), 0o700)
        self.assertTrue((self.root / "out").is_dir())
        self.assertFalse((self.root / "exported.csv").exists())
        self.assertEqual(worklog.check(self.root, None), [NO_TEAMS])

    def test_never_overwrites(self):
        worklog.init(self.root, None)
        teams = self.write("teams.json", {"tag_lists": {"a": ["X"]}, "teams": {"Mine": "a"}})
        before = teams.read_bytes()
        self.assertIn(f"KEPT {teams}", worklog.init(self.root, None))
        self.assertEqual(teams.read_bytes(), before)

    def test_from_a_shared_folder_copies_only_the_three_shared_files(self):
        shared = self.d / "shared"
        self.write("profile.json", (FIXTURES / "profile.json").read_text(encoding="utf-8"), shared)
        self.write("teams.json", (FIXTURES / "teams.json").read_text(encoding="utf-8"), shared)
        for f in ("people.json", "rules.json", "exported.csv", "notes.txt"):
            self.write(f, "{}", shared)
        worklog.init(self.root, shared)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), sorted([*SHARED, "out"]))
        self.assertEqual((self.root / "teams.json").read_bytes(), (shared / "teams.json").read_bytes())

    def test_a_shared_folder_without_a_usable_profile_is_refused(self):
        shared = self.d / "shared"
        shared.mkdir()
        for text in (None, "{"):
            with self.subTest(text):
                if text:
                    self.write("profile.json", text, shared)
                with self.assertRaises(worklog.DataError):
                    worklog.init(self.root, shared)
                self.assertFalse(self.root.exists())


class Check(Folder):
    def setUp(self):
        super().setUp()
        worklog.init(self.root, None)
        self.write("teams.json", {"tag_lists": {"a": ["X"]}, "teams": {"Acme": "a"}})

    def sample(self, data):
        path = self.d / "sample.csv"
        path.write_bytes(data)
        return worklog.check(self.root, path)

    def test_sample_saved_by_excel_matches(self):
        self.assertEqual(self.sample(b"\xef\xbb\xbfDate, Hours ,Description,Team,Tag\r\n"
                                     b"2026-12-15,01:00,x,y,z\r\n"), [])

    def test_sample_differences_are_named(self):
        problems = " | ".join(self.sample(b"Date,Description,Hours,Billable\n"))
        self.assertIn("'Billable' has no column in profile.json", problems)
        self.assertIn("'Team' isn't in the sample", problems)
        self.assertIn("'Tag' isn't in the sample", problems)

    def test_sample_in_another_order_is_reported(self):
        self.assertEqual(len(self.sample(b"Hours,Date,Description,Team,Tag\n")), 1)
        self.assertIn("order", self.sample(b"Hours,Date,Description,Team,Tag\n")[0])

    def test_empty_sample_is_reported(self):
        self.assertEqual(self.sample(b""), ["sample.csv has no header row"])

    def test_bad_data_is_reported_by_file(self):
        self.write("teams.json", {"tag_lists": {"a": ["X"]}, "teams": {"Acme": "missing", "Beta": "a"},
                                  "colors": {"Beta": "red"}})
        self.write("rules.json", [{"pattern": "("}, {"pattern": "^x$", "team": "Old Name"}])
        self.write("people.json", {"Sam": {"email": "sam@example.com"}, "Alex": {"ambiguous": ["a@x.com"]},
                                   "Kim": {}})
        problems = worklog.check(self.root, None)
        for text in ("teams.json: team 'Acme' uses the tag list 'missing', which isn't there",
                     "teams.json: the colour for 'Beta' needs light and dark as #rrggbb",
                     "rules.json: rule 1 has a pattern that can't be read",
                     "rules.json: rule 2 uses the team 'Old Name', which isn't in teams.json",
                     "people.json: 'Kim' needs an email or ambiguous"):
            self.assertIn(text, problems)
        self.assertEqual(len(problems), 5)

    def test_prefixes_must_lead_to_a_known_team(self):
        p = json.loads((self.root / "profile.json").read_text(encoding="utf-8"))
        self.write("profile.json", {**p, "ticket_prefixes": {"ABC-": "Nope"}})
        self.assertEqual(worklog.check(self.root, None),
                         ["profile.json: the prefix 'ABC-' uses the team 'Nope', which isn't in teams.json"])

    def test_teams_are_not_checked_for_a_portal_without_them(self):
        p = json.loads((self.root / "profile.json").read_text(encoding="utf-8"))
        self.write("profile.json", {**p, "ticket_prefixes": {"ABC-": "Nope"},
                                    "columns": [c for c in p["columns"] if c["field"] != "team"]})
        self.write("rules.json", [{"pattern": "x", "team": "Old Name"}])
        self.assertEqual(worklog.check(self.root, None), [])

    def test_command_prints_ok_or_the_problems(self):
        r = self.cli("check")
        self.assertEqual((r.returncode, r.stdout), (0, "OK\n"))
        self.write("teams.json", "{\n oops")
        r = self.cli("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("teams.json line 2", r.stdout)


class CommandsCheckFirst(Folder):
    def setUp(self):
        super().setUp()
        worklog.init(self.root, None)
        self.write("teams.json", {"tag_lists": {"a": ["X"]}, "teams": {"Acme": "a"}})
        self.tasks = self.write("out/tasks.json", [{"date": "2026-12-15", "description": "Old thing",
                                                    "team": "Acme", "tag": "X", "ranges": ["2:00-3:00"]}])

    def test_unusable_data_stops_compute_and_review(self):
        self.write("teams.json", {"tag_lists": {}, "teams": {"Acme": "a"}})
        self.write("out/draft.json", {"rows": []})
        for args in (("compute", self.tasks, "-o", self.root / "out" / "new.json"), ("review", "--port", "0")):
            with self.subTest(args[0]):
                r = self.cli(*args)
                self.assertEqual(r.returncode, 2)
                self.assertIn("tag list 'a'", r.stderr)
                self.assertNotIn("Traceback", r.stderr)
        self.assertFalse((self.root / "out" / "new.json").exists())

    def test_a_rule_for_a_renamed_team_only_warns(self):
        self.write("rules.json", [{"pattern": "old", "team": "Old Name"}])
        r = self.cli("compute", self.tasks)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Old Name", r.stderr)
        self.assertIn("unknown team 'Old Name'", r.stdout)

    def test_init_command(self):
        r = self.cli("init")
        self.assertEqual(r.returncode, 0)
        self.assertIn("KEPT", r.stdout)


if __name__ == "__main__":
    unittest.main()
