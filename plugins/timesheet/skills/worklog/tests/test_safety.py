"""What must hold when files are damaged, drafts are waiting, or a write fails halfway."""
import argparse
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SCRIPT = ROOT / "scripts" / "worklog.py"
sys.path.insert(0, str(ROOT / "scripts"))
import worklog  # noqa: E402

B = "Acme - Development"
HEADER = "Date,Hours,Tag,Description,Team,ExportedAt\r\n"


def row(**kw):
    return {"date": "2026-12-15", "hours": "01:00", "team": B, "tag": "Coding",
            "description": "Work", "warnings": [], **kw}


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="my logs ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "data"
        (self.root / "out").mkdir(parents=True)
        for f in ("profile.json", "teams.json"):
            (self.root / f).write_bytes((FIXTURES / f).read_bytes())
        self.ledger = self.root / "exported.csv"
        self.draft = self.root / "out" / "draft.json"

    def write(self, name, data):
        path = self.root / name
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return path

    def edit(self, name, **changes):
        self.write(name, {**json.loads((self.root / name).read_text(encoding="utf-8")), **changes})

    def drop_columns(self, *fields):
        p = json.loads((self.root / "profile.json").read_text(encoding="utf-8"))
        self.edit("profile.json", columns=[c for c in p["columns"] if c.get("field") not in fields])

    def cli(self, *args, **env):
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(self.root), *map(str, args)],
                              capture_output=True, text=True, timeout=10, env={**os.environ, **env},
                              errors="replace")

    def serve(self, rows=None, draft=None):
        draft = draft or self.draft
        draft.write_text(json.dumps({"rows": rows or [row()]}))
        self.server = worklog.make_server(draft, self.root, port=0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, body=None, timeout=5, **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}",
                                     None if body is None else json.dumps(body).encode(), headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())


class DamagedLedger(Folder):
    LINE = f"2026-12-15,01:00,Coding,Work,{B},x\r\n"
    DAMAGED = {
        "dates rewritten by a spreadsheet": (HEADER + LINE.replace("2026-12-15", "12/15/26"), "line 2"),
        "hours rewritten by a spreadsheet": (HEADER + LINE.replace("01:00", "1:00:00"), "line 2"),
        "semicolons": ((HEADER + LINE).replace(",", ";"), "header"),
        "no header": (LINE, "header"),
        "a missing cell": (HEADER + LINE + "2026-12-16,01:00\r\n", "line 3"),
        "an emptied description": (HEADER + LINE.replace(",Work,", ", ,"), "line 2"),
    }

    def test_check_and_compute_name_the_line(self):
        tasks = self.write("out/tasks.json", [{"date": "2026-12-15", "description": "Work", "ranges": []}])
        for name, (text, where) in self.DAMAGED.items():
            with self.subTest(name):
                self.ledger.write_bytes(text.encode())
                found = " ".join(worklog.check(self.root, None))
                self.assertIn("exported.csv", found)
                self.assertIn(where, found)
                r = self.cli("compute", tasks)
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertNotIn("Traceback", r.stderr)
                self.assertFalse(self.draft.exists())

    def test_an_emptied_record_is_not_a_fresh_start(self):
        self.ledger.write_bytes(b"")
        self.assertIn("exported.csv is empty", " ".join(worklog.check(self.root, None)))

    def test_other_encodings_are_reported(self):
        self.ledger.write_bytes((HEADER + self.LINE.replace("Work", "Café")).encode("mac-roman"))
        self.assertIn("exported.csv isn't UTF-8 text", worklog.check(self.root, None))

    def test_many_damaged_lines_are_summed_up(self):
        self.ledger.write_text(HEADER + self.LINE.replace("2026-12-15", "12/15/26") * 40)
        self.assertLess(len(worklog.check(self.root, None)), 6)

    def test_damage_during_a_review_stops_finalize(self):
        self.ledger.write_text(HEADER + self.LINE)
        self.serve()
        self.ledger.write_text(HEADER + self.LINE.replace("2026-12-15", "12/15/26"))
        code, body = self.call("/api/finalize", {"rows": [row()]})
        self.assertEqual(code, 500)
        self.assertIn("exported.csv line 2", body["errors"][0])
        self.assertEqual(list((self.root / "out").glob("*.csv")), [])


class BrokenDraft(Folder):
    def test_review_refuses_a_draft_it_cannot_show(self):
        for text in (None, '{"rows": [', "[]", '{"rows": {}}', '{"rows": ["x"]}'):
            with self.subTest(text):
                if text:
                    self.draft.write_text(text)
                r = self.cli("review", "--port", "0")
                self.assertEqual(r.returncode, 2)
                self.assertIn("draft.json", r.stderr)
                self.assertNotIn("REVIEW_URL", r.stdout)
                self.assertNotIn("Traceback", r.stderr)

    def test_a_draft_broken_during_the_review_is_reported_to_the_page(self):
        self.serve()
        self.draft.write_text("{")
        code, body = self.call("/api/state")
        self.assertEqual(code, 500)
        self.assertIn("draft.json line 1", body["errors"][0])


class FailuresAroundAnExport(Folder):
    def test_a_rule_that_cannot_be_saved_does_not_hide_the_export(self):
        self.serve()
        self.write("rules.json", "{")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            code, _ = self.call("/api/finalize", {"rows": [row(remember=True, original="work")]})
        self.assertEqual(code, 200)
        self.assertEqual(self.server.result[0], "EXPORTED")
        self.assertIn("rules.json", err.getvalue())
        self.assertFalse(self.draft.exists())

    def test_a_rule_that_cannot_be_saved_does_not_block_saving(self):
        self.serve()
        self.write("rules.json", "null")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.call("/api/save", {"rows": [row(remember=True)]})[0], 200)

    def export(self):
        worklog.write_export([row()], self.root / "out", self.ledger, datetime(2026, 12, 20),
                             worklog.load_profile(self.root / "profile.json"))

    def test_no_csv_is_left_when_the_ledger_cannot_be_written(self):
        before = (HEADER + DamagedLedger.LINE.replace("Work", "Old")).encode()
        self.ledger.write_bytes(before)
        self.ledger.chmod(0o400)
        with self.assertRaises(OSError):
            self.export()
        self.assertEqual(os.listdir(self.root / "out"), [])
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_the_ledger_is_put_back_when_the_csv_cannot_be_finished(self):
        for before in (None, (HEADER + DamagedLedger.LINE.replace("Work", "Old")).encode().rstrip()):
            with self.subTest(before):
                if before:
                    self.ledger.write_bytes(before)
                with mock.patch.object(worklog.os, "replace", side_effect=on_csv(OSError("disk full"))), \
                        self.assertRaises(OSError):
                    self.export()
                self.assertEqual(os.listdir(self.root / "out"), [])
                self.assertEqual(self.ledger.read_bytes() if self.ledger.exists() else None, before)


def on_csv(error):
    """os.replace that fails only for the CSV, not for the JSON files written along the way."""
    real = os.replace

    def replace(src, dst):
        if str(dst).endswith(".csv"):
            raise error
        return real(src, dst)
    return replace


class Interruptions(Folder):
    def export(self):
        return worklog.write_export([row()], self.root / "out", self.ledger, datetime(2026, 12, 20),
                                    worklog.load_profile(self.root / "profile.json"))

    def test_an_interruption_after_the_csv_is_named_keeps_both(self):
        real = os.replace

        def replace_then_stop(*args):
            real(*args)
            if str(args[1]).endswith(".csv"):
                raise SystemExit

        with mock.patch.object(worklog.os, "replace", side_effect=replace_then_stop), \
                self.assertRaises(SystemExit):
            self.export()
        self.assertEqual(len(list((self.root / "out").glob("*.csv"))), 1)
        self.assertEqual(len(worklog.load_ledger(self.ledger)), 1)

    def review(self, inside_export):
        """Run `review`, finalize over HTTP, and call `inside_export` while the export runs."""
        self.draft.write_text(json.dumps({"rows": [row()]}))
        code = (
            "import os, signal, sys\n"
            f"sys.path.insert(0, {str(SCRIPT.parent)!r})\n"
            "import worklog\n"
            "real = worklog.write_export\n"
            "def slow(*a):\n"
            f"    {inside_export}\n"
            "    return real(*a)\n"
            "worklog.write_export = slow\n"
            f"sys.exit(worklog.main(['--root', {str(self.root)!r}, 'review', '--port', '0', '--downloads', '']))\n")
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        self.port = int(p.stdout.readline().split(":")[-1].strip("/\n"))
        return p

    def test_a_newer_review_does_not_cut_an_export_short(self):
        p = self.review("os.kill(os.getpid(), signal.SIGTERM)")
        self.assertEqual(self.call("/api/finalize", {"rows": [row()]})[0], 200)
        self.assertEqual(p.wait(timeout=5), 0)
        self.assertIn("EXPORTED", p.stdout.read())

    def test_a_newer_review_still_replaces_one_whose_export_failed(self):
        p = self.review("os.kill(os.getpid(), signal.SIGTERM); raise OSError('disk full')")
        self.assertEqual(self.call("/api/finalize", {"rows": [row()]})[0], 500)
        self.assertEqual(p.wait(timeout=5), 1)
        self.assertIn("CANCELLED replaced", p.stdout.read())

    def test_two_reviews_never_export_the_same_row(self):
        real, ports, codes = worklog.write_export, [], []

        def slow(*args):
            time.sleep(0.3)
            return real(*args)

        for _ in range(2):
            self.serve()
            ports.append(self.port)

        def finalize(port):
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/finalize",
                                         json.dumps({"rows": [row()]}).encode())
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    codes.append(r.status)
            except urllib.error.HTTPError as e:
                with e:
                    codes.append(e.code)

        with mock.patch.object(worklog, "write_export", side_effect=slow):
            threads = [threading.Thread(target=finalize, args=(p,)) for p in ports]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(sorted(codes), [200, 400])
        self.assertEqual(len(worklog.load_ledger(self.ledger)), 1)


class KilledExports(Folder):
    """The process dies partway through an export, with no chance to clean up."""
    OLD = (HEADER + f"2026-12-14,01:00,Coding,Old,{B},x\r\n").encode()

    def killed(self, where):
        code = (
            "import os, sys\n"
            "from datetime import datetime\n"
            "from pathlib import Path\n"
            f"sys.path.insert(0, {str(SCRIPT.parent)!r})\n"
            "import worklog\n"
            "real = os.replace\n"
            "def replace(*a):\n"
            "    if not str(a[1]).endswith('.csv'):\n"
            "        return real(*a)  # the export's own note, written before anything else\n"
            f"    {where}\n"
            "worklog.os.replace = replace\n"
            f"root = Path({str(self.root)!r})\n"
            f"worklog.write_export([{row()!r}], root / 'out', root / 'exported.csv', datetime(2026, 12, 20),\n"
            "                     worklog.load_profile(root / 'profile.json'))\n")
        self.assertEqual(subprocess.run([sys.executable, "-c", code], timeout=10).returncode, 9)

    def test_an_export_killed_before_its_csv_exists_is_undone(self):
        tasks = self.write("out/tasks.json", [{"date": "2026-12-15", "description": "Work", "team": B,
                                               "tag": "Coding", "ranges": ["2:00-3:00"]}])
        for before in (self.OLD, None):
            with self.subTest(before):
                self.ledger.write_bytes(before) if before else self.ledger.unlink()
                self.killed("os._exit(9)")
                r = self.cli("compute", tasks)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("1 rows drafted, 0 already exported", r.stdout)
                self.assertIn("undone", r.stderr)
                self.assertEqual(self.ledger.read_bytes() if self.ledger.exists() else None, before)
                self.assertEqual(sorted(os.listdir(self.root / "out")), ["draft.json", "tasks.json"])

    def test_compute_waits_for_an_export_that_started_after_the_program(self):
        # main() found nothing to recover; the export began before compute read the record.
        tasks = self.write("out/tasks.json", [{"date": "2026-12-15", "description": "Work", "team": B,
                                               "tag": "Coding", "ranges": ["2:00-3:00"]}])
        self.ledger.write_bytes(self.OLD)
        self.killed("os._exit(9)")
        args = argparse.Namespace(root=self.root, tasks=str(tasks), output=str(self.draft), force=False)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            worklog.cmd_compute(args)
        self.assertEqual(len(json.loads(self.draft.read_text())["rows"]), 1)
        self.assertEqual(self.ledger.read_bytes(), self.OLD)

    def test_forget_waits_for_an_export_that_started_after_the_program(self):
        self.ledger.write_bytes(self.OLD)
        self.killed("os._exit(9)")
        worklog.forget(self.ledger, "2026-12-14", "Old")
        self.assertEqual(worklog.load_ledger(self.ledger), [])  # the export's row was undone, not kept
        self.assertFalse((self.root / "out" / worklog.UNFINISHED_EXPORT).exists())

    def test_an_export_killed_after_its_csv_exists_is_kept(self):
        self.ledger.write_bytes(self.OLD)
        self.killed("real(*a); os._exit(9)")
        r = self.cli("check")
        self.assertEqual((r.returncode, r.stdout), (0, "OK\n"))
        self.assertIn("2026-12-15_to_2026-12-15.csv", r.stderr)
        self.assertEqual(len(worklog.load_ledger(self.ledger)), 2)
        self.assertEqual(os.listdir(self.root / "out"), ["2026-12-15_to_2026-12-15.csv"])
        self.assertEqual(self.cli("check").stderr, "")

    def test_an_open_review_recovers_before_it_exports(self):
        self.ledger.write_bytes(self.OLD)
        self.serve()
        self.killed("os._exit(9)")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.call("/api/finalize", {"rows": [row()]})[0], 200)
        self.assertEqual(len(worklog.load_ledger(self.ledger)), 2)


class InterruptedWrites(Folder):
    def test_a_failed_save_keeps_the_last_good_file(self):
        path = self.root / "rules.json"
        worklog.write_json(path, [{"match": "standup"}])
        before = path.read_bytes()
        with self.assertRaises(UnicodeEncodeError):  # fails partway through writing, as a full disk would
            worklog.write_json(path, [{"match": "\ud800"}])
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(sorted(os.listdir(self.root)), ["out", "profile.json", "rules.json", "teams.json"])

    def test_a_rewritten_file_keeps_its_permissions(self):
        path = self.root / "rules.json"
        path.write_text("[]")
        for mode in (0o644, 0o600):
            with self.subTest(oct(mode)):
                path.chmod(mode)
                worklog.write_json(path, [])
                self.assertEqual(path.stat().st_mode & 0o777, mode)

    def test_two_writers_of_one_file_do_not_share_a_temporary_file(self):
        path = self.root / "rules.json"
        (self.root / ".rules.json.tmp").mkdir()  # stands in for another review's write in progress
        worklog.write_json(path, [{"match": "standup"}])
        self.assertEqual(json.loads(path.read_text()), [{"match": "standup"}])

    def test_forget_killed_partway_leaves_the_record_whole(self):
        self.ledger.write_bytes((HEADER + f"2026-12-14,01:00,Coding,Old,{B},x\r\n"
                                 + f"2026-12-15,01:00,Coding,Work,{B},x\r\n").encode())
        before = self.ledger.read_bytes()
        code = (
            "import os, sys\n"
            f"sys.path.insert(0, {str(SCRIPT.parent)!r})\n"
            "import worklog\n"
            "def die(*a):\n"
            "    os._exit(9)\n"
            "worklog.csv.DictWriter.writerows = die\n"
            f"worklog.forget({str(self.ledger)!r}, '2026-12-14', 'Old')\n")
        self.assertEqual(subprocess.run([sys.executable, "-c", code], timeout=10).returncode, 9)
        self.assertEqual(self.ledger.read_bytes(), before)


class SavedDrafts(Folder):
    def setUp(self):
        super().setUp()
        self.tasks = self.write("out/tasks.json", [{"date": "2026-12-15", "description": "New",
                                                    "ranges": ["2:00-3:00"]}])

    def test_compute_keeps_a_draft_saved_from_the_page(self):
        worklog.save_draft(self.draft, [row(note="split this")])
        before = self.draft.read_bytes()
        r = self.cli("compute", self.tasks)
        self.assertEqual(r.returncode, 2)
        self.assertIn("--force", r.stderr)
        self.assertEqual(self.draft.read_bytes(), before)
        self.assertEqual(self.cli("compute", self.tasks, "--force").returncode, 0)
        self.assertIn("New", self.draft.read_text())

    def test_compute_replaces_a_draft_nobody_edited(self):
        self.assertEqual(self.cli("compute", self.tasks).returncode, 0)
        self.assertEqual(self.cli("compute", self.tasks).returncode, 0)

    def test_finalize_leaves_other_drafts_alone(self):
        for name in ("draft-nov.json", "tasks-nov.json"):
            self.write(f"out/{name}", {"rows": []})
        self.serve()
        self.assertEqual(self.call("/api/finalize", {"rows": [row()]})[0], 200)
        left = os.listdir(self.root / "out")
        self.assertIn("draft-nov.json", left)
        self.assertIn("tasks-nov.json", left)
        self.assertNotIn("draft.json", left)
        self.assertNotIn("tasks.json", left)

    def test_finalizing_a_named_draft_clears_its_own_tasks(self):
        self.write("out/tasks-nov.json", [])
        self.serve(draft=self.root / "out" / "draft-nov.json")
        self.assertEqual(self.call("/api/finalize", {"rows": [row()]})[0], 200)
        left = os.listdir(self.root / "out")
        self.assertIn("tasks.json", left)
        self.assertNotIn("tasks-nov.json", left)
        self.assertNotIn("draft-nov.json", left)


class ExportedRows(Folder):
    def setUp(self):
        super().setUp()
        self.ledger.write_bytes((HEADER + f"2026-12-15,01:00,Coding,Fix the login,{B},x\r\n"
                                 f"2026-12-15,00:30,Meeting,Daily standup,{B},x\r\n").encode())
        self.before = self.ledger.read_bytes()

    def test_forget_removes_one_row_and_keeps_a_backup(self):
        r = self.cli("forget", "2026-12-15", "fix  the LOGIN")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Fix the login", r.stdout)
        self.assertEqual([x["Description"] for x in worklog.load_ledger(self.ledger)], ["Daily standup"])
        self.assertEqual((self.root / "exported.backup.csv").read_bytes(), self.before)

    def test_forget_lists_that_days_rows_when_none_match(self):
        r = self.cli("forget", "2026-12-15", "Login")
        self.assertEqual(r.returncode, 1)
        self.assertIn("Daily standup", r.stdout)
        self.assertEqual(self.ledger.read_bytes(), self.before)

    def test_compute_shows_what_those_dates_already_have(self):
        tasks = self.write("out/tasks.json", [{"date": "2026-12-15", "description": "Repair the login page",
                                               "ranges": ["2:00-3:00"]}])
        out = self.cli("compute", tasks).stdout
        self.assertIn("Already exported", out)
        self.assertIn("Fix the login", out)


class TeamsAndTags(Folder):
    def test_without_a_team_column_every_listed_tag_is_allowed(self):
        self.drop_columns("team")
        self.write("teams.json", {"tag_lists": {"general": ["Meeting"]}, "teams": {}})
        self.assertEqual(worklog.check(self.root, None), [])
        self.serve()
        self.assertEqual(self.call("/api/state")[1]["tags"], ["Meeting"])
        self.assertEqual(self.call("/api/finalize", {"rows": [row(team="", tag="Meeting")]})[0], 200)

    def test_check_says_when_a_column_has_nothing_to_choose(self):
        self.write("teams.json", {"tag_lists": {"general": ["Meeting"]}, "teams": {}})
        self.assertIn("no teams yet", " ".join(worklog.check(self.root, None)))
        self.drop_columns("team")
        self.write("teams.json", {"tag_lists": {}, "teams": {}})
        self.assertIn("no tags yet", " ".join(worklog.check(self.root, None)))
        self.drop_columns("tag")
        self.assertEqual(worklog.check(self.root, None), [])

    def test_names_with_outer_spaces_are_refused(self):
        self.write("teams.json", {"tag_lists": {"a": ["Coding "]}, "teams": {"Acme ": "a"}})
        found = " ".join(worklog.check(self.root, None))
        self.assertIn("'Acme '", found)
        self.assertIn("'Coding '", found)


class LocalServer(Folder):
    def setUp(self):
        super().setUp()
        self.serve()

    def test_other_host_names_are_refused(self):
        for host in ("evil.example", f"evil.example:{self.port}", "127.0.0.1:1"):
            with self.subTest(host):
                for path, body in (("/", None), ("/api/state", None), ("/api/save", {"rows": []})):
                    self.assertEqual(self.call(path, body, Host=host)[0], 403)

    def test_localhost_can_load_and_save(self):
        host = f"localhost:{self.port}"
        self.assertEqual(self.call("/api/state", Host=host)[0], 200)
        self.assertEqual(self.call("/api/save", {"rows": [row()]}, Host=host, Origin=f"http://{host}")[0], 200)

    def test_an_idle_connection_does_not_block_the_page(self):
        with socket.create_connection(("127.0.0.1", self.port)):
            time.sleep(0.1)
            start = time.monotonic()
            self.assertEqual(self.call("/api/state")[0], 200)
            self.assertLess(time.monotonic() - start, 3)


class WrongShapes(Folder):
    def test_rules(self):
        self.ledger.write_bytes(HEADER.encode())
        for rules in (None, {}, ["x"], [{"pattern": "x", "team": []}], [{"pattern": "x", "description": 5}],
                      [{"pattern": 5}]):
            with self.subTest(rules):
                self.write("rules.json", rules if rules is not None else "null")
                self.assertIn("rules.json", " ".join(worklog.check(self.root, None)))

    def test_tasks(self):
        good = {"date": "2026-12-15", "description": "x"}
        for tasks in ({}, None, ["x"], [{"date": "2026-12-15"}], [{"description": "x"}],
                      [{**good, "ranges": "2:00-3:00"}], [{**good, "team": 5}]):
            with self.subTest(tasks):
                r = self.cli("compute", self.write("out/tasks.json", tasks if tasks is not None else "null"))
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn("tasks.json", r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_a_task_may_leave_out_team_tag_and_ranges(self):
        path = self.write("out/tasks.json", [{"date": "2026-12-15", "description": "x", "team": None}])
        self.assertEqual(self.cli("compute", path).returncode, 0)


class Values(Folder):
    def test_a_limit_that_clashes_with_a_default_is_reported(self):
        self.edit("profile.json", limits={"row_minutes_min": 200})
        self.assertIn("row_minutes_min (200) is larger than row_minutes_max (120)",
                      " ".join(worklog.check(self.root, None)))

    def test_a_remembered_choice_beats_an_earlier_broad_rule(self):
        path = self.write("rules.json", [{"pattern": "standup", "team": B}])
        worklog.remember_rules(path, [{"original": "Daily standup", "team": "Other", "remember": True}])
        rules = worklog.load_rules(path)
        self.assertEqual(worklog.apply_rules("Daily standup", rules)["team"], "Other")
        self.assertEqual(worklog.apply_rules("Team standup", rules)["team"], B)

    def test_only_dates_the_record_can_read_back_are_exported(self):
        self.serve()
        for date in ("20261215", "2026-W51-2"):
            with self.subTest(date):
                code, body = self.call("/api/finalize", {"rows": [row(date=date)]})
                self.assertEqual(code, 400)
                self.assertIn("YYYY-MM-DD", body["errors"][0])

    def test_a_remembered_entry_with_extra_spaces_matches_itself(self):
        path = self.root / "rules.json"
        worklog.remember_rules(path, [{"original": "Time  logging", "description": "Time logging",
                                       "team": "Other", "remember": True}])
        for text in ("Time  logging", "time logging"):
            self.assertEqual(worklog.apply_rules(text, worklog.load_rules(path)).get("team"), "Other")


class Setup(Folder):
    def sample(self, text, encoding):
        path = self.root / "sample.csv"
        path.write_bytes(text.encode(encoding))
        return worklog.sample_problems(worklog.load_profile(self.root / "profile.json"), path)

    def test_samples_in_other_encodings(self):
        head = "Date,Hours,Tag,Description,Team\r\n"
        self.assertEqual(self.sample(head, "utf-16"), [])
        p = json.loads((self.root / "profile.json").read_text(encoding="utf-8"))
        cols = [{**c, "header": "Durée " if c["field"] == "hours" else c["header"]} for c in p["columns"]]
        self.edit("profile.json", columns=cols)
        self.assertEqual(self.sample(head.replace("Hours", "Durée "), "cp1252"), [])

    def test_a_first_run_reports_only_the_missing_profile(self):
        (self.root / "profile.json").unlink()
        (self.root / "teams.json").unlink()
        self.assertEqual(len(worklog.check(self.root, None)), 1)

    def test_a_shared_folder_without_a_profile_is_named(self):
        shared = self.root / "shared"
        shared.mkdir()
        with self.assertRaises(worklog.DataError) as e:
            worklog.init(self.root / "new", shared)
        self.assertIn("shared", str(e.exception))
        self.assertNotIn("worklog.py init", str(e.exception))

    def test_a_terminal_that_is_not_utf8(self):
        tasks = self.write("out/tasks.json", [{"date": "2026-12-15", "description": "→ żółć", "ranges": []}])
        r = self.cli("compute", tasks, PYTHONIOENCODING="latin-1")
        self.assertEqual(r.returncode, 0, r.stderr)


class PageSource(unittest.TestCase):
    page = worklog.PAGE.read_text(encoding="utf-8")

    def test_a_failed_load_is_shown(self):
        self.assertIn("Couldn't load the draft", self.page)
        # Saving then would replace the unreadable draft with an empty one.
        failed = self.page.split("Couldn't load the draft")[0].rsplit("catch", 1)[1]
        for button in ("finalize", "save", "sendback", "sendmore", "discard"):
            self.assertIn(f'"{button}"', failed)

    def test_day_hours_are_whole_minutes(self):
        self.assertIn("Math.round(state.day_hours[key] * 60)", self.page)


if __name__ == "__main__":
    unittest.main()
