import contextlib
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).resolve().parent / "fixtures"
sys.path.insert(0, str(ROOT / "scripts"))
import worklog  # noqa: E402

B = "Acme - Development"


def row(**kw):
    r = {"date": "2026-12-15", "hours": "01:00", "team": B, "tag": "Coding",
         "description": "Work", "warnings": []}
    r.update(kw)
    return r


class Review(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.d = Path(self.tmp.name)
        for f in ("profile.json", "teams.json"):
            (d / f).write_text((FIXTURES / f).read_text())
        (d / "exported.csv").write_text(
            "Date,Hours,Tag,Description,Team,ExportedAt\n"
            f"2026-12-15,02:00,Coding,Old,{B},x\n")
        (d / "draft.json").write_text(json.dumps({"rows": [row()]}))
        self.server = worklog.make_server(d / "draft.json", d, port=0)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def post(self, path, body):
        req = urllib.request.Request(self.url + path, json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_state_and_page(self):
        with urllib.request.urlopen(self.url + "/api/state") as r:
            st = json.loads(r.read())
        self.assertEqual(st["rows"][0]["description"], "Work")
        self.assertIn("Interviewing", st["teams"]["Other"])
        self.assertEqual(st["exported_dates"], {"2026-12-15": "02:00"})
        with urllib.request.urlopen(self.url + "/") as r:
            self.assertIn(b"<html", r.read())

    def state(self):
        with urllib.request.urlopen(self.url + "/api/state") as r:
            return json.loads(r.read())

    def test_state_carries_the_profile_settings(self):
        st = self.state()
        self.assertEqual(st["limits"], {"description_chars": 500, "row_minutes_min": 5, "row_minutes_max": 120})
        self.assertEqual(st["day_hours"], {"low": 6, "target": 8, "high": 10})
        self.assertEqual(st["fields"], {"team": True, "tag": True})
        self.assertEqual(list(st["teams"]), ["Acme - Development", "Other"])
        self.assertEqual(st["tags"][0], "Architecture Design")
        self.assertIn("Interviewing", st["tags"])
        self.assertEqual(st["colors"], {})
        self.assertIs(st["downloads"], False)

    def test_page_holds_no_settings_of_its_own(self):
        page = worklog.PAGE.read_text(encoding="utf-8")
        for text in ('startsWith("Other")', "MAX_DESC = 500", "<= 120", "DAY_TARGET = 8", "short of 8h", "ver 2 hours"):
            self.assertNotIn(text, page)

    def test_invalid_finalize_writes_nothing(self):
        code, body = self.post("/api/finalize", {"rows": [row(tag="Interviewing")]})
        self.assertEqual(code, 400)
        self.assertTrue(body["errors"][0].startswith("row 1:"))
        self.assertFalse(list((self.d / "out").glob("*.csv")) if (self.d / "out").exists() else [])
        self.assertIsNone(self.server.result)

    def test_already_exported_row_is_rejected(self):
        code, body = self.post("/api/finalize", {"rows": [row(description="old", hours="02:00")]})
        self.assertEqual(code, 400)
        self.assertIn("already exported", body["errors"][0])

    def test_valid_finalize_writes_csv_and_ledger(self):
        code, body = self.post("/api/finalize", {"rows": [row(), row(description="More, \"x\"")]})
        self.assertEqual(code, 200, body)
        self.assertEqual(body["count"], 2)
        self.assertTrue(Path(body["path"]).exists())
        self.assertEqual(len(worklog.load_ledger(self.d / "exported.csv")), 3)
        self.assertEqual(self.server.result, ("EXPORTED", body["path"], 2))

    def test_no_downloads_folder_means_no_copy(self):
        code, body = self.post("/api/finalize", {"rows": [row()]})
        self.assertEqual(code, 200, body)
        self.assertIsNone(body["copy"])

    def test_copy_to_downloads_replaces_only_its_own_file(self):
        with tempfile.TemporaryDirectory() as dl:
            dl = Path(dl)
            (dl / "work-logs.csv").write_text("old")
            (dl / "other.csv").write_text("keep")
            src = self.d / "x.csv"
            src.write_text("new")
            self.assertEqual(worklog.copy_to_downloads(src, dl), dl / "work-logs.csv")
            self.assertEqual((dl / "work-logs.csv").read_text(), "new")
            self.assertEqual((dl / "other.csv").read_text(), "keep")
            self.assertEqual(sorted(x.name for x in dl.iterdir()), ["other.csv", "work-logs.csv"])
        self.assertIsNone(worklog.copy_to_downloads(src, self.d / "missing"))

    def test_save_keeps_review_open_and_rewrites_draft(self):
        rows = [row(hours="03:00", note="split this", calendar=True, junk="x", span="4:00–7:00")]
        code, body = self.post("/api/save", {"rows": rows})
        self.assertEqual(code, 200, body)
        self.assertIsNone(self.server.result)
        saved = json.loads((self.d / "draft.json").read_text())["rows"]
        self.assertEqual(saved[0]["hours"], "03:00")
        self.assertEqual(saved[0]["note"], "split this")
        self.assertTrue(saved[0]["calendar"])
        self.assertNotIn("junk", saved[0])
        self.assertEqual(saved[0]["span"], "4:00–7:00")
        with urllib.request.urlopen(self.url + "/api/state") as r:
            self.assertEqual(json.loads(r.read())["rows"][0]["note"], "split this")

    def test_save_keeps_the_notes_time_behind_changed_hours(self):
        changed = row(hours="00:30", span="5:05–5:35", notesSpan="5:05–5:12", notesHours="00:05")
        self.post("/api/save", {"rows": [changed, row(span="1:00–2:00")]})
        saved = json.loads((self.d / "draft.json").read_text())["rows"]
        self.assertEqual((saved[0]["notesSpan"], saved[0]["notesHours"]), ("5:05–5:12", "00:05"))
        self.assertNotIn("notesSpan", saved[1])

    def test_save_accepts_invalid_rows(self):
        code, _ = self.post("/api/save", {"rows": [row(team="", hours="")]})
        self.assertEqual(code, 200)

    def test_send_back_saves_and_closes(self):
        code, body = self.post("/api/send-back", {"rows": [row(note="wrong team"), row(description="B")]})
        self.assertEqual(code, 200, body)
        self.assertEqual(self.server.result, ("REVISE", str(self.d / "draft.json"), 1))
        saved = json.loads((self.d / "draft.json").read_text())["rows"]
        self.assertEqual([r["note"] for r in saved], ["wrong team", ""])
        code, _ = self.post("/api/save", {"rows": []})
        self.assertEqual(code, 409)

    def test_send_back_with_only_general_feedback(self):
        code, body = self.post("/api/send-back", {"rows": [row()], "feedback": " Use Meeting for syncs "})
        self.assertEqual(code, 200, body)
        self.assertEqual(self.server.result, ("REVISE", str(self.d / "draft.json"), 0, "feedback"))
        saved = json.loads((self.d / "draft.json").read_text())
        self.assertEqual(saved["feedback"], "Use Meeting for syncs")

    def test_send_back_with_nothing_for_claude_is_refused(self):
        code, body = self.post("/api/send-back", {"rows": [row()], "feedback": "  "})
        self.assertEqual(code, 400)
        self.assertIsNone(self.server.result)

    def test_save_keeps_general_feedback_and_state_returns_it(self):
        code, _ = self.post("/api/save", {"rows": [row()], "feedback": "Shorter titles"})
        self.assertEqual(code, 200)
        with urllib.request.urlopen(self.url + "/api/state") as r:
            self.assertEqual(json.load(r)["feedback"], "Shorter titles")
        self.post("/api/save", {"rows": [row()], "feedback": ""})
        self.assertNotIn("feedback", json.loads((self.d / "draft.json").read_text()))

    def test_save_and_finalize_write_remembered_rules(self):
        r = row(original="Standup", description="Acme standup", tag="Meeting", remember=True)
        code, _ = self.post("/api/save", {"rows": [r]})
        self.assertEqual(code, 200)
        saved = json.loads((self.d / "draft.json").read_text())["rows"][0]
        self.assertTrue(saved["remember"])
        self.assertEqual(saved["original"], "Standup")
        rules = worklog.load_rules(self.d / "rules.json")
        self.assertEqual(rules[0]["description"], "Acme standup")
        code, _ = self.post("/api/finalize", {"rows": [dict(r, tag="Coding")]})
        self.assertEqual(code, 200)
        self.assertEqual(worklog.load_rules(self.d / "rules.json")[0]["tag"], "Coding")

    def test_cancel(self):
        code, _ = self.post("/api/cancel", {})
        self.assertEqual(code, 200)
        self.assertEqual(self.server.result, ("CANCELLED",))


    def test_a_failed_export_is_reported_and_keeps_the_review_open(self):
        (self.d / "exported.backup.csv").mkdir()
        status, body = self.post("/api/finalize", {"rows": [row(description="New")]})
        self.assertEqual(status, 500)
        self.assertIn("nothing was exported", body["errors"][0])
        self.assertIsNone(self.server.result)


class ClearDrafts(unittest.TestCase):
    """Finalize clears the working files in out/; nothing else does."""

    post = Review.post
    tearDown = Review.tearDown
    WORKING = ["draft.json", "draft.before-split.json", "tasks.json"]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.d = Path(self.tmp.name)
        out = self.out = d / "out"
        out.mkdir()
        for f in ("profile.json", "teams.json"):
            (d / f).write_text((FIXTURES / f).read_text())
        for name in self.WORKING:
            (out / name).write_text(json.dumps({"rows": [row()]}))
        (out / "2026-12-01_to_2026-12-02.csv").write_text("older export")
        (out / "notes.json").write_text("{}")
        self.server = worklog.make_server(out / "draft.json", d, port=0)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True)
        self.thread.start()

    def names(self):
        return sorted(x.name for x in self.out.iterdir())

    def test_finalize_clears_working_files_and_keeps_the_final_rows(self):
        code, body = self.post("/api/finalize", {"rows": [row(span="1:00–2:00", calendar=True)]})
        self.assertEqual(code, 200, body)
        self.assertEqual(self.names(), ["2026-12-01_to_2026-12-02.csv", Path(body["path"]).name,
                                        "last-export.json", "notes.json"])
        last = json.loads((self.out / "last-export.json").read_text())["rows"][0]
        self.assertEqual((last["span"], last["calendar"]), ("1:00–2:00", True))

    def test_save_send_back_cancel_and_a_failed_finalize_clear_nothing(self):
        before = self.names()
        self.post("/api/save", {"rows": [row()]})
        self.assertEqual(self.post("/api/finalize", {"rows": [row(tag="Interviewing")]})[0], 400)
        self.post("/api/send-back", {"rows": [row(note="split")]})
        self.server.result = None
        self.post("/api/cancel", {})
        self.assertEqual(self.names(), before)

    def test_a_failed_cleanup_does_not_fail_the_export(self):
        with mock.patch.object(worklog, "clear_drafts", side_effect=OSError("denied")), \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code, body = self.post("/api/finalize", {"rows": [row()]})
        self.assertEqual(code, 200, body)
        self.assertEqual(self.server.result[0], "EXPORTED")
        self.assertIn("denied", err.getvalue())

    def test_a_draft_outside_out_clears_nothing(self):
        elsewhere = self.d / "draft.json"
        elsewhere.write_text("{}")
        before = self.names()
        worklog.clear_drafts(elsewhere, self.out, [row()])
        self.assertEqual(self.names(), before)
        self.assertTrue(elsewhere.exists())


class ReviewCommand(unittest.TestCase):
    def test_process_exits_after_finalize_and_prints_exported(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for f in ("profile.json", "teams.json"):
                (d / f).write_text((FIXTURES / f).read_text())
            (d / "exported.csv").write_text("Date,Hours,Tag,Description,Team,ExportedAt\n")
            (d / "draft.json").write_text(json.dumps({"rows": [row()]}))
            p = subprocess.Popen([sys.executable, "-I", str(ROOT / "scripts" / "worklog.py"),
                                  "--root", str(d), "review", str(d / "draft.json"),
                                  "--port", "0", "--downloads", str(d)],
                                 stdout=subprocess.PIPE, text=True)
            try:
                url = p.stdout.readline().split()[1]
                req = urllib.request.Request(url + "api/finalize", json.dumps({"rows": [row()]}).encode(),
                                             {"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                self.assertEqual(p.wait(timeout=5), 0)
                out = p.stdout.read()
                self.assertTrue(out.startswith("EXPORTED "))
                self.assertIn(f"COPIED {d / 'work-logs.csv'}", out)
            finally:
                if p.poll() is None:
                    p.kill()
                p.stdout.close()

def _free_port():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class ReviewPort(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        (self.d / "draft.json").write_text('{"rows": []}')
        for f in ("profile.json", "teams.json"):
            (self.d / f).write_text((FIXTURES / f).read_text())
        (self.d / "exported.csv").write_text("Date,Hours,Tag,Description,Team,ExportedAt\n")

    def test_port_taken_by_another_program_steps_to_the_next_one(self):
        import socket
        taken = socket.socket()
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        busy = taken.getsockname()[1]
        try:
            server = worklog.open_review_server(self.d / "draft.json", self.d, busy)
            # Not "busy + 1": another program may hold that one too.
            self.assertIn(server.server_address[1], range(busy + 1, busy + 21))
            server.server_close()
        finally:
            taken.close()

    def test_stale_review_of_the_same_folder_is_replaced_on_the_same_port(self):
        import subprocess
        port = _free_port()
        old = subprocess.Popen([sys.executable, "-I", str(ROOT / "scripts" / "worklog.py"),
                                "--root", str(self.d), "review", str(self.d / "draft.json"),
                                "--port", str(port), "--downloads", ""],
                               stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(old.stdout.readline().split()[1], f"http://127.0.0.1:{port}/")
            server = worklog.open_review_server(self.d / "draft.json", self.d, port)
            self.assertEqual(server.server_address[1], port)
            server.server_close()
            self.assertEqual(old.wait(timeout=5), 1)
            self.assertIn("CANCELLED", old.stdout.read())
        finally:
            if old.poll() is None:
                old.kill()
            old.stdout.close()

    def test_review_of_another_folder_is_left_running(self):
        import subprocess
        other = Path(tempfile.mkdtemp())
        for f in ("draft.json", "profile.json", "teams.json", "exported.csv"):
            (other / f).write_text((self.d / f).read_text())
        port = _free_port()
        old = subprocess.Popen([sys.executable, "-I", str(ROOT / "scripts" / "worklog.py"),
                                "--root", str(other), "review", str(other / "draft.json"),
                                "--port", str(port), "--downloads", ""],
                               stdout=subprocess.PIPE, text=True)
        try:
            old.stdout.readline()
            server = worklog.open_review_server(self.d / "draft.json", self.d, port)
            self.assertNotEqual(server.server_address[1], port)
            server.server_close()
            self.assertIsNone(old.poll())
        finally:
            old.kill()
            old.wait()
            old.stdout.close()


class ReviewRecord(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="my logs ")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.root = self.tmp / "data folder"
        (self.root / "out").mkdir(parents=True)
        for f in ("profile.json", "teams.json"):
            (self.root / f).write_text((FIXTURES / f).read_text())
        (self.root / "out" / "draft.json").write_text('{"rows": []}')
        self.record = self.root / "out" / "review.json"

    def start(self, script, port):
        import subprocess
        p = subprocess.Popen([sys.executable, str(script), "--root", str(self.root), "review",
                              "--port", str(port), "--downloads", ""], stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p, p.stdout.readline().split()[1]

    def test_review_from_another_plugin_version_is_replaced(self):
        import shutil
        other = self.tmp / "other version"
        shutil.copytree(ROOT, other, ignore=shutil.ignore_patterns("__pycache__"))
        port = _free_port()
        old, url = self.start(other / "scripts" / "worklog.py", port)
        self.assertEqual(json.loads(self.record.read_text()), {"pid": old.pid, "port": port})
        _, new_url = self.start(ROOT / "scripts" / "worklog.py", port)
        self.assertEqual(new_url, url)
        self.assertEqual(old.wait(timeout=5), 1)
        self.assertIn("CANCELLED replaced by a newer review", old.stdout.read())

    def test_review_on_a_later_port_is_replaced_too(self):
        old, _ = self.start(ROOT / "scripts" / "worklog.py", _free_port())
        self.start(ROOT / "scripts" / "worklog.py", _free_port())
        self.assertEqual(old.wait(timeout=5), 1)

    def test_a_stale_record_never_stops_another_program(self):
        import subprocess
        other = subprocess.Popen(["sleep", "30"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        for text in (json.dumps({"pid": other.pid, "port": _free_port()}), "{", "[]", '{"pid": "x"}'):
            with self.subTest(text):
                self.record.write_text(text)
                self.assertIsNone(worklog.stale_review(self.root))
        self.assertIsNone(other.poll())

    def test_record_is_removed_on_exit(self):
        p, url = self.start(ROOT / "scripts" / "worklog.py", _free_port())
        self.assertTrue(self.record.exists())
        req = urllib.request.Request(url + "api/cancel", b"{}", {"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=5).close()
        p.wait(timeout=5)
        self.assertFalse(self.record.exists())


if __name__ == "__main__":
    unittest.main()
