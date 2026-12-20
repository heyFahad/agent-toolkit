import json
import csv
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
ACME = "Acme - Development"
OTHER = "Other"


def task(desc, *ranges, date="2026-12-11", brk=False, team=ACME, tag="Coding"):
    return {"date": date, "description": desc, "team": team, "tag": tag,
            "ranges": list(ranges), "break": brk}


class Rules(unittest.TestCase):
    RULES = [
        {"pattern": "^time logging$", "team": OTHER, "tag": "Documentation"},
        {"pattern": "^sync$", "description": "ABC-1: Search sync – Sam, Alex", "tag": "Meeting"},
    ]

    def test_rule_fills_team_and_tag_and_keeps_original(self):
        rows = worklog.compute([task("Time Logging", "10:15-10:26", team="", tag="")], self.RULES)
        self.assertEqual((rows[0]["team"], rows[0]["tag"]), (OTHER, "Documentation"))
        self.assertEqual(rows[0]["original"], "Time Logging")

    def test_rule_renames_and_overrides(self):
        t = dict(task("Sync", "2:00-2:30", tag="Coding"), calendar=True)
        rows = worklog.compute([t], self.RULES)
        self.assertEqual(rows[0]["description"], "ABC-1: Search sync – Sam, Alex")
        self.assertEqual(rows[0]["tag"], "Meeting")
        self.assertEqual(rows[0]["team"], ACME)
        self.assertEqual(rows[0]["original"], "Sync")

    def test_no_rules_leaves_rows_alone(self):
        rows = worklog.compute([task("Sync", "2:00-2:30")])
        self.assertEqual(rows[0]["description"], "Sync")

    def test_remember_upserts_rule_by_original(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "rules.json"
            path.write_text('[{"pattern": "^sync$", "tag": "Coding"}]')
            row = {"original": "Sync", "description": "ABC-1: Search sync", "team": ACME,
                   "tag": "Meeting", "remember": True}
            worklog.remember_rules(path, [row, dict(row, original="Other", remember=False)])
            got = worklog.load_rules(path)
            self.assertEqual(got, [{"pattern": "^sync$", "team": ACME, "tag": "Meeting",
                                    "description": "ABC-1: Search sync"}])
            self.assertEqual(worklog.load_rules(Path(d) / "missing.json"), [])

    def test_remember_without_rename_has_no_description(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "rules.json"
            worklog.remember_rules(path, [{"original": "A (b)", "description": "A (b)",
                                           "team": OTHER, "tag": "Meeting", "remember": True}])
            rule = worklog.load_rules(path)[0]
            self.assertEqual(rule, {"pattern": r"^a\ \(b\)$", "team": OTHER, "tag": "Meeting"})
            rows = worklog.compute([task("a (B)", "2:00-2:30", team="", tag="")], [rule])
            self.assertEqual(rows[0]["tag"], "Meeting")


class ToMinutes(unittest.TestCase):
    def test_morning_and_afternoon(self):
        self.assertEqual(worklog.to_minutes("11:25"), 11 * 60 + 25)
        self.assertEqual(worklog.to_minutes("12:10"), 12 * 60 + 10)
        self.assertEqual(worklog.to_minutes("1:00"), 13 * 60)
        self.assertEqual(worklog.to_minutes("9:45"), 21 * 60 + 45)
        self.assertEqual(worklog.to_minutes("10:15"), 10 * 60 + 15)

    def test_exact_times(self):
        self.assertEqual(worklog.to_minutes("9:15am"), 9 * 60 + 15)
        self.assertEqual(worklog.to_minutes("11:30pm"), 23 * 60 + 30)
        self.assertEqual(worklog.to_minutes("12:45am"), 45)
        self.assertEqual(worklog.to_minutes("12:45am+1"), 24 * 60 + 45)
        self.assertEqual(worklog.to_minutes("23:10"), 23 * 60 + 10)
        self.assertEqual(worklog.to_minutes("24:45"), 24 * 60 + 45)
        with self.assertRaises(ValueError):
            worklog.to_minutes("13:00pm")


class PastMidnight(unittest.TestCase):
    def test_ranges_that_cross_midnight(self):
        self.assertEqual(worklog.parse_range("11:30pm-12:45am"), (23 * 60 + 30, 24 * 60 + 45))
        self.assertEqual(worklog.parse_range("23:30-0:45"), (23 * 60 + 30, 24 * 60 + 45))
        self.assertEqual(worklog.parse_range("12:15am+1-1:30am+1"), (24 * 60 + 15, 25 * 60 + 30))
        self.assertEqual(worklog.parse_range("9:30-10:15"), (21 * 60 + 30, 22 * 60 + 15))
        with self.assertRaises(ValueError):
            worklog.parse_range("2:00-1:00")

    def test_clock_text_reads_back_the_same(self):
        for m in (9 * 60 + 15, 10 * 60, 12 * 60 + 5, 21 * 60 + 59, 22 * 60, 23 * 60 + 30,
                  24 * 60, 24 * 60 + 45, 26 * 60):
            self.assertEqual(worklog.to_minutes(worklog.fmt_clock(m)), m, worklog.fmt_clock(m))
        self.assertEqual(worklog.fmt_span([(23 * 60 + 30, 24 * 60 + 45)]), "11:30pm–12:45am+1")

    def test_a_release_past_midnight_counts_on_its_day(self):
        rows = worklog.compute([dict(task("Release", "9:00-11:30pm", "11:30pm-12:45am"), calendar=True)])
        self.assertEqual(rows[0]["hours"], "03:45")
        self.assertEqual(rows[0]["span"], "9:00–12:45am+1")


class Compute(unittest.TestCase):
    def test_over_two_hours_is_warned(self):
        rows = worklog.compute([task("Resume", "10:30-11:48", "12:08-1:10")])
        self.assertEqual(rows[0]["hours"], "02:20")
        self.assertIn("over 2 hours: split it into smaller tasks", rows[0]["warnings"])

    def test_under_five_minutes_is_warned(self):
        rows = worklog.compute([task("Standup", "4:00-4:03"), task("Notes", "4:10-4:15")])
        self.assertIn("under 5 minutes: merge it into a related row", rows[0]["warnings"])
        self.assertEqual(rows[1]["warnings"], [])

    def test_two_hours_after_breaks_is_not_warned(self):
        rows = worklog.compute([task("Resume", "11:00-1:30"),
                                task("Lunch", "1:00-1:30", brk=True)])
        self.assertEqual(rows[0]["hours"], "02:00")
        self.assertEqual(rows[0]["warnings"], [])

    def test_calendar_event_may_exceed_two_hours(self):
        t = dict(task("Workshop", "11:00-2:00"), calendar=True)
        rows = worklog.compute([t])
        self.assertEqual(rows[0]["warnings"], [])
        self.assertTrue(rows[0]["calendar"])

    def test_range_crossing_noon(self):
        rows = worklog.compute([task("Resume", "11:25-1:00")])
        self.assertEqual(rows[0]["hours"], "01:35")

    def test_morning_start_before_eleven(self):
        rows = worklog.compute([task("Time logging", "10:45-11:25")])
        self.assertEqual(rows[0]["hours"], "00:40")

    def test_ten_am_range_is_morning(self):
        rows = worklog.compute([task("Shoutouts", "10:15-10:45"), task("Reading", "10:40-11:00"),
                                task("AFK", "10:30-10:35", brk=True)])
        self.assertEqual(rows[0]["hours"], "00:25")
        self.assertIn("overlaps Reading", rows[0]["warnings"])
        self.assertEqual(rows[0]["span"], "10:15–10:45")

    def test_ten_pm_range_stays_evening(self):
        rows = worklog.compute([task("Late", "9:30-10:15")])
        self.assertEqual(rows[0]["hours"], "00:45")

    def test_backwards_range_is_warned_not_guessed(self):
        rows = worklog.compute([task("Typo", "5:00-4:00")])
        self.assertEqual(rows[0]["hours"], "")
        self.assertTrue(any("ends before" in w for w in rows[0]["warnings"]))

    def test_repeated_ranges_are_summed(self):
        rows = worklog.compute([task("PR", "1:00-1:15", "5:00 - 5:25")])
        self.assertEqual(rows[0]["hours"], "00:40")

    def test_break_subtracted_and_overlap_warned(self):
        rows = worklog.compute([
            task("Android build", "5:00-6:15", "7:00-7:20"),
            task("Places debug", "4:10-5:35"),
            task("Prayer", "5:15-5:45", brk=True),
        ])
        by = {r["description"]: r for r in rows}
        self.assertEqual(set(by), {"Android build", "Places debug"})
        self.assertEqual(by["Android build"]["hours"], "01:05")  # 75-30+20
        self.assertEqual(by["Places debug"]["hours"], "01:05")  # 85-20 (prayer overlaps 5:15-5:35 only)
        self.assertTrue(any("overlaps" in w for w in by["Places debug"]["warnings"]))

    def test_break_on_other_date_ignored(self):
        rows = worklog.compute([
            task("Work", "5:00-6:00"),
            task("Prayer", "5:15-5:45", brk=True, date="2026-12-12"),
        ])
        self.assertEqual(rows[0]["hours"], "01:00")

    def test_unreadable_break_is_warned_on_same_date_tasks(self):
        rows = worklog.compute([
            task("Work", "1:00-2:00"),
            task("Lunch", "1:30-2:00ish", brk=True),
        ])
        self.assertTrue(any("Lunch" in w for w in rows[0]["warnings"]))

    def test_span_lists_clock_ranges_as_written(self):
        rows = worklog.compute([task("A", "10:30-11:48", "12:08-1:10", "1:55-3:45")])
        self.assertEqual(rows[0]["span"], "10:30–11:48, 12:08–1:10, 1:55–3:45")
        self.assertNotIn("span", worklog.compute([task("B")])[0])

    def test_rounds_to_five_minutes(self):
        rows = worklog.compute([task("Odd", "2:00-2:43")])
        self.assertEqual(rows[0]["hours"], "00:45")

    def test_no_ranges_gives_blank_hours(self):
        rows = worklog.compute([task("From session")])
        self.assertEqual(rows[0]["hours"], "")
        self.assertIn("no time recorded", rows[0]["warnings"])


class Ledger(unittest.TestCase):
    def test_filter_new_drops_exported_case_insensitively(self):
        ledger = [{"Date": "2026-12-11", "Hours": "01:00", "Tag": "Coding",
                   "Description": "Fix Bug ", "Team": ACME, "ExportedAt": "x"}]
        rows = [{"date": "2026-12-11", "hours": "01:00", "tag": "Coding",
                 "description": "fix bug", "team": ACME},
                {"date": "2026-12-11", "hours": "01:00", "tag": "Coding",
                 "description": "new work", "team": ACME}]
        self.assertEqual([r["description"] for r in worklog.filter_new(rows, ledger)],
                         ["new work"])


class LedgerKey(unittest.TestCase):
    def test_tag_or_team_changed_in_review_still_counts_as_exported(self):
        ledger = [{"Date": "2026-12-14", "Hours": "00:40", "Tag": "Reviews",
                   "Description": "Time logging", "Team": OTHER, "ExportedAt": "x"}]
        rows = [{"date": "2026-12-14", "hours": "00:40", "tag": "",
                 "description": "Time  logging", "team": ACME}]
        self.assertEqual(worklog.filter_new(rows, ledger), [])


class Validate(unittest.TestCase):
    def setUp(self):
        self.teams = worklog.load_teams(FIXTURES / "teams.json")

    def test_description_limit_and_line_breaks(self):
        ok = {"date": "2026-12-11", "hours": "01:00", "tag": "Coding", "team": ACME}
        rows = [dict(ok, description="a" * 500), dict(ok, description="a" * 501),
                dict(ok, description="first\nsecond")]
        errors = worklog.validate(rows, self.teams)
        self.assertEqual(errors, ["row 2: description is 501 characters; the portal allows 500",
                                  "row 3: description has a line break; keep it on one line"])

    def test_tag_must_belong_to_team(self):
        rows = [{"date": "2026-12-11", "hours": "01:00", "tag": "Backlog groming",
                 "description": "a", "team": ACME},
                {"date": "2026-12-11", "hours": "01:00", "tag": "Coding",
                 "description": "b", "team": OTHER},
                {"date": "2026-12-11", "hours": "01:00", "tag": "Interviewing",
                 "description": "c", "team": OTHER}]
        errors = worklog.validate(rows, self.teams)
        self.assertEqual(len(errors), 2)
        self.assertTrue(errors[0].startswith("row 1:"))
        self.assertTrue(errors[1].startswith("row 2:"))

    def test_empty_tag_message(self):
        rows = [{"date": "2026-12-11", "hours": "01:00", "tag": "",
                 "description": "a", "team": ACME}]
        self.assertEqual(worklog.validate(rows, self.teams), ["row 1: tag is empty"])

    def test_blank_hours_bad_date_unknown_team(self):
        rows = [{"date": "Dec 11", "hours": "", "tag": "Coding",
                 "description": "", "team": "Nope"}]
        self.assertGreaterEqual(len(worklog.validate(rows, self.teams)), 3)


class WriteExport(unittest.TestCase):
    def test_ledger_without_trailing_newline_stays_intact(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            ledger = d / "exported.csv"
            ledger.write_text("Date,Hours,Tag,Description,Team,ExportedAt\n"
                              f"2026-12-11,01:00,Coding,Old,{ACME},x")
            rows = [{"date": "2026-12-12", "hours": "01:00", "tag": "Coding",
                     "description": "New", "team": ACME}]
            worklog.write_export(rows, d / "out", ledger, datetime(2026, 12, 17), PROFILE)
            led = worklog.load_ledger(ledger)
            self.assertEqual([r["Description"] for r in led], ["Old", "New"])

    def test_csv_quoting_and_ledger_append(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            ledger = d / "exported.csv"
            ledger.write_text("Date,Hours,Tag,Description,Team,ExportedAt\n")
            rows = [{"date": "2026-12-15", "hours": "01:30", "tag": "Coding",
                     "description": 'He said "hi", ok', "team": ACME},
                    {"date": "2026-12-16", "hours": "00:30", "tag": "Meeting",
                     "description": "Standup", "team": ACME}]
            now = datetime(2026, 12, 17, 10, 0, 0)
            path = worklog.write_export(rows, d / "out", ledger, now, PROFILE)
            self.assertEqual(path.name, "2026-12-15_to_2026-12-16.csv")
            out = list(csv.DictReader(path.read_text().splitlines()))
            self.assertEqual(out[0]["Description"], 'He said "hi", ok')
            self.assertEqual(list(out[0]), ["Date", "Hours", "Tag", "Description", "Team"])
            led = list(csv.DictReader(ledger.read_text().splitlines()))
            self.assertEqual(len(led), 2)
            self.assertEqual(led[0]["ExportedAt"], "2026-12-17T10:00:00")
            second = worklog.write_export(rows[:1], d / "out", ledger, now, PROFILE)
            self.assertEqual(second.name, "2026-12-15_to_2026-12-15.csv")
            third = worklog.write_export(rows[:1], d / "out", ledger, now, PROFILE)
            self.assertEqual(third.name, "2026-12-15_to_2026-12-15-2.csv")


if __name__ == "__main__":
    unittest.main()
