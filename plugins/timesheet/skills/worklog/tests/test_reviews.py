"""Pull requests the person reviewed, read from GitHub through the gh CLI."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "worklog.py"
sys.path.insert(0, str(ROOT / "scripts"))
import worklog  # noqa: E402


def reviews(submitted, earlier=None):
    return {"pageInfo": {"hasPreviousPage": earlier is not None, "startCursor": earlier},
            "nodes": [{"submittedAt": t, "state": s} for t, s in submitted]}


def pr(number, *submitted, title="Retry webhooks", author="sam", earlier=None):
    return {"id": f"PR_{number}", "number": number, "title": title,
            "url": f"https://github.com/acme/api/pull/{number}", "author": {"login": author},
            "repository": {"nameWithOwner": "acme/api"}, "reviews": reviews(submitted, earlier)}


class FakeGitHub:
    """Answers `gh api user` and the search, one page per call."""

    def __init__(self, *pages, older=None):
        self.pages, self.calls, self.older = list(pages), [], older or {}

    def __call__(self, args):
        self.calls.append(args)
        if args[:2] == ["api", "user"]:
            return {"login": "me"}
        before = next((a[len("before="):] for a in args if a.startswith("before=")), None)
        if before:
            return {"data": {"node": {"reviews": self.older[before]}}}
        nodes = self.pages.pop(0)
        return {"data": {"search": {"nodes": nodes,
                                    "pageInfo": {"hasNextPage": bool(self.pages), "endCursor": "next"}}}}


class Reviews(unittest.TestCase):
    def setUp(self):
        old = os.environ.get("TZ")
        os.environ["TZ"] = "Asia/Karachi"  # UTC+5 all year
        time.tzset()

        def restore():
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()
        self.addCleanup(restore)

    def test_lists_each_day_and_pull_request_with_local_times(self):
        gh = FakeGitHub([
            pr(7, ("2026-12-15T08:00:00Z", "COMMENTED"), ("2026-12-15T09:30:00Z", "APPROVED")),
            pr(8, ("2026-12-14T18:30:00Z", "APPROVED"),  # 23:30 on the 14th: before FROM
                  ("2026-12-15T19:30:00Z", "APPROVED")),  # 00:30 on the 16th: after TO
            pr(9),  # reviewed only outside the dates
        ])
        self.assertEqual(worklog.pr_reviews("2026-12-15", "2026-12-15", gh), [
            {"date": "2026-12-15", "at": ["13:00", "14:30"], "pr": "acme/api#7", "title": "Retry webhooks",
             "url": "https://github.com/acme/api/pull/7", "author": "sam", "states": ["COMMENTED", "APPROVED"]},
        ])

    def test_a_review_on_another_day_is_listed_on_that_day(self):
        gh = FakeGitHub([pr(7, ("2026-12-15T08:00:00Z", "APPROVED"), ("2026-12-16T08:00:00Z", "APPROVED"))])
        found = worklog.pr_reviews("2026-12-15", "2026-12-16", gh)
        self.assertEqual([(r["date"], r["at"]) for r in found], [("2026-12-15", ["13:00"]), ("2026-12-16", ["13:00"])])

    def test_searches_others_pull_requests_and_follows_pages(self):
        gh = FakeGitHub([pr(7, ("2026-12-15T08:00:00Z", "APPROVED"))], [pr(8, ("2026-12-15T09:00:00Z", "APPROVED"))])
        found = worklog.pr_reviews("2026-12-15", "2026-12-15", gh)
        self.assertEqual([r["pr"] for r in found], ["acme/api#7", "acme/api#8"])
        search = " ".join(gh.calls[1])
        self.assertIn("reviewed-by:me -author:me", search)
        self.assertIn("updated:>=2026-12-14", search)  # FROM's local midnight is the 14th in UTC
        self.assertIn("after=next", " ".join(gh.calls[2]))

    def test_a_pull_request_with_many_reviews_is_read_back_to_the_dates(self):
        gh = FakeGitHub([pr(7, ("2026-12-16T08:00:00Z", "APPROVED"), earlier="c1")], older={
            "c1": reviews([("2026-12-15T08:00:00Z", "COMMENTED")], earlier="c0"),
            "c0": reviews([("2026-12-10T08:00:00Z", "COMMENTED")], earlier="never read"),
        })
        found = worklog.pr_reviews("2026-12-15", "2026-12-15", gh)
        self.assertEqual([(r["date"], r["at"]) for r in found], [("2026-12-15", ["13:00"])])
        self.assertNotIn("before=never read", [a for call in gh.calls for a in call])

    def test_without_gh_says_so_and_skips(self):
        with tempfile.TemporaryDirectory() as empty:
            r = subprocess.run([sys.executable, str(SCRIPT), "reviews", "2026-12-15", "2026-12-15"],
                               capture_output=True, text=True, timeout=10, env={**os.environ, "PATH": empty})
        self.assertEqual(r.returncode, 2)
        self.assertIn("GitHub CLI", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
