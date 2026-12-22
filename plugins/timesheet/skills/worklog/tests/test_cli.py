import json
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


def line(**kw):
    return json.dumps(kw) + "\n"


class Sessions(unittest.TestCase):
    def test_lists_only_sessions_with_human_prompts_in_range(self):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d) / "-Users-me-proj"
            proj.mkdir()
            base = {"cwd": "/Users/me/proj", "gitBranch": "fix/ABC-1", "sessionId": "s1"}
            (proj / "s1.jsonl").write_text(
                line(type="custom-title", customTitle="Node upgrade", sessionId="s1")
                + line(type="user", origin={"kind": "human"}, timestamp="2026-12-15T12:27:08Z",
                       message={"role": "user", "content": [
                           {"type": "text", "text": "Upgrade node on staging"},
                           {"type": "image"}]}, **base)
                + line(type="user", timestamp="2026-12-15T12:28:00Z",
                       message={"role": "user", "content": [{"type": "tool_result"}]}, **base))
            (proj / "s2.jsonl").write_text(
                line(type="user", origin={"kind": "human"}, timestamp="2026-12-01T10:00:00Z",
                     message={"role": "user", "content": "old"}, cwd="/x", sessionId="s2"))
            (proj / "s3.jsonl.wakatime").write_text("not json")
            got = worklog.sessions("2026-12-15", "2026-12-16", root=d)
            self.assertEqual(len(got), 1)
            s = got[0]
            self.assertEqual(s["title"], "Node upgrade")
            self.assertEqual(s["branch"], "fix/ABC-1")
            self.assertEqual(s["cwd"], "/Users/me/proj")
            self.assertEqual([x["text"] for x in s["prompts"]], ["Upgrade node on staging"])
            local = worklog._local_time("2026-12-15T12:27:08Z")
            self.assertEqual(s["prompts"][0]["at"], local)
            self.assertEqual(s["first"], local)
            self.assertEqual(worklog.sessions("2026-12-15", "2026-12-16", root=d,
                                              exclude=["/me/proj"]), [])

    def test_caps_prompts_per_session(self):
        with tempfile.TemporaryDirectory() as d:
            proj = Path(d) / "p"
            proj.mkdir()
            (proj / "s.jsonl").write_text("".join(
                line(type="user", origin={"kind": "human"}, timestamp=f"2026-12-15T10:{i:02d}:00Z",
                     message={"content": f"p{i}"}, cwd="/w", sessionId="s") for i in range(30)))
            got = worklog.sessions("2026-12-15", "2026-12-15", root=d, max_prompts=5)
            self.assertEqual([x["text"] for x in got[0]["prompts"]], ["p0", "p1", "p2", "p3", "p4"])
            self.assertEqual(got[0]["prompt_count"], 30)


class ComputeCommand(unittest.TestCase):
    def test_writes_draft_without_exported_rows_and_with_errors(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for f in ("profile.json", "teams.json"):
                (d / f).write_text((FIXTURES / f).read_text())
            (d / "exported.csv").write_text(
                "Date,Hours,Tag,Description,Team,ExportedAt\n"
                "2026-12-15,01:00,Coding,Done already,Acme - Development,x\n")
            tasks = [
                {"date": "2026-12-15", "description": "Done already", "team": "Acme - Development",
                 "tag": "Coding", "ranges": ["2:00-3:00"]},
                {"date": "2026-12-15", "description": "New", "team": "Acme - Development",
                 "tag": "Backlog groming", "ranges": ["3:00-4:00"]},
            ]
            (d / "tasks.json").write_text(json.dumps(tasks))
            r = subprocess.run([sys.executable, "-I", str(SCRIPT), "--root", str(d), "compute",
                                str(d / "tasks.json"), "-o", str(d / "draft.json")],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            draft = json.loads((d / "draft.json").read_text())
            self.assertEqual([x["description"] for x in draft["rows"]], ["New"])
            self.assertEqual(draft["rows"][0]["warnings"], [])
            self.assertIn("not allowed", r.stdout)
            self.assertIn("1 already exported", r.stdout)


if __name__ == "__main__":
    unittest.main()
