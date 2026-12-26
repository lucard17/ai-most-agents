"""`report.md` of an agent: manifest key `report`, the show line, `aia agent check`, `aia agent report` (docs/agent.md "Report")."""

from __future__ import annotations

import json
import os
import time
import unittest

from aia import agent, agent_report
from test_agent import SECRET, Base, cli
from test_agent_write import Repo
from test_agent_write import cli as wcli

GOOD = """# Report of alpha

## Goal now
Keep the nightly import healthy.

## For whom
The on-call person.

## Sources
- `date`
- `git status --short`

## Show
- Import: good - finished before 06:00; bad - not finished

Updated: 2026-12-20
"""


def at(day):
    """Noon UTC-independent local epoch of an ISO day, for AIA_NOW."""
    y, m, d = (int(x) for x in day.split("-"))
    return time.mktime((y, m, d, 12, 0, 0, 0, 0, -1))


class Show(Base):
    def setUp(self):
        super().setUp()
        self.role("alpha")
        self.manifest("alpha", {"version": 1})
        self.rp = os.path.join(self.dir1, "alpha", "report.md")

    def view(self, now="2026-12-26"):
        os.environ["AIA_NOW"] = str(at(now))
        return agent.view(self.cfg(), "alpha")

    def test_manifest_key_report_is_accepted_and_typed(self):
        self.manifest("alpha", {"version": 1, "report": "docs/status.md"})
        _m, problems = agent.load_manifest(self.cfg(), "alpha")
        self.assertEqual(problems, [])
        self.manifest("alpha", {"version": 1, "report": 5})
        _m, problems = agent.load_manifest(self.cfg(), "alpha")
        self.assertEqual(problems, ["error: manifest key 'report' must be a str"])
        self.manifest("alpha", {"version": 1, "report": "../outside.md"})
        self.assertTrue(any("relative path" in p for p in agent.load_manifest(self.cfg(), "alpha")[1]))

    def test_no_report_is_none(self):
        v = self.view()
        self.assertFalse(v["report"]["present"])
        rc, out, _ = cli("show", "alpha")
        self.assertIn("  report:    none", out)

    def test_fresh_report_shows_path_date_and_days(self):
        self.write(self.rp, GOOD)
        v = self.view("2026-12-26")
        r = v["report"]
        self.assertEqual((r["updated"], r["days"], r["stale"]), ("2026-12-20", 6, False))
        os.environ["AIA_NOW"] = str(at("2026-12-26"))
        rc, out, _ = cli("show", "alpha")
        self.assertIn("  report:    %s (updated 2026-12-20, 6 days)" % self.rp, out)
        self.assertNotIn("stale", out.split("report:")[1].splitlines()[0])
        self.assertEqual(json.loads(cli("show", "alpha", "--json")[1])["report"]["days"], 6)

    def test_stale_after_the_configured_days(self):
        self.write(self.rp, GOOD)
        self.assertTrue(self.view("2027-01-10")["report"]["stale"])        # 21 days > 14
        self.assertFalse(self.view("2027-01-03")["report"]["stale"])       # 14 days is not over
        self.config({"agent": {"report_stale_days": 3}}, user=True)
        self.assertTrue(self.view("2026-12-26")["report"]["stale"])        # 6 days > 3
        rc, out, _ = cli("show", "alpha")
        self.assertIn("[stale: over 3 days]", out)

    def test_the_manifest_names_another_file(self):
        self.manifest("alpha", {"version": 1, "report": "docs/status.md"})
        self.write(os.path.join(self.dir1, "alpha", "docs", "status.md"), GOOD)
        self.assertTrue(self.view()["report"]["present"])

    def test_last_report_of_the_home_is_in_the_view(self):
        self.write(os.path.join(self.dir1, "alpha", "report.md"), GOOD)
        self.assertIsNone(agent_report.last_of(None))
        home = os.path.join(self.tmp, "wh")
        self.write(os.path.join(home, "report-last.md"), "a\nb\nc\n")
        self.assertEqual(agent_report.last_of(home)["head"], ["a", "b", "c"])


class Check(Base):
    def setUp(self):
        super().setUp()
        self.manifest("alpha", {"version": 1})
        self.rp = os.path.join(self.dir1, "alpha", "report.md")

    def test_a_good_report_is_clean(self):
        self.write(self.rp, GOOD)
        rc, out, _ = cli("check", "alpha")
        self.assertEqual((rc, out), (0, ""))

    def test_missing_headings_and_updated_are_warnings(self):
        self.write(self.rp, "# R\n\n## Goal now\nx\n")
        rc, out, _ = cli("check", "alpha")
        self.assertEqual(rc, 0)
        for h in ("For whom", "Sources", "Show"):
            self.assertIn("no section `## %s`" % h, out)
        self.assertIn("no valid `Updated: YYYY-MM-DD` line", out)
        self.write(self.rp, GOOD.replace("2026-12-20", "2026-13-40"))
        self.assertIn("no valid `Updated", cli("check", "alpha")[1])

    def test_too_long_is_a_warning(self):
        self.write(self.rp, GOOD + "filler\n" * 60)
        rc, out, _ = cli("check", "alpha")
        self.assertEqual(rc, 0)
        self.assertIn("more than 60", out)

    def test_goal_longer_than_three_lines_is_a_warning(self):
        self.write(self.rp, GOOD.replace("Keep the nightly import healthy.", "a\nb\nc\nd"))
        self.assertIn("longer than 3 lines", cli("check", "alpha")[1])

    def test_a_secret_is_an_error_and_never_printed(self):
        self.write(self.rp, GOOD.replace("`date`", "token: " + SECRET))
        rc, out, err = cli("check", "alpha")
        self.assertEqual(rc, 1)
        self.assertIn("error: report.md looks like it holds a secret", out)
        self.assertNotIn(SECRET, out + err)
        self.assertNotIn("abcdefghij", out + err)


class Print(Base):
    def setUp(self):
        super().setUp()
        self.role("alpha", "---\ndescription: keeps the import healthy\n---\nrole\n")
        self.manifest("alpha", {"version": 1})
        self.rp = os.path.join(self.dir1, "alpha", "report.md")

    def test_report_prints_the_file_and_its_path(self):
        self.write(self.rp, GOOD)
        self.assertEqual(cli("report", "alpha"), (0, GOOD, ""))
        self.assertEqual(cli("report", "alpha", "--path")[1], self.rp + "\n")

    def test_no_file_says_so_and_points_to_the_template(self):
        rc, out, _ = cli("report", "alpha")
        self.assertEqual(rc, 1)
        self.assertIn("no report.md for alpha", out)
        self.assertIn("--template", out)
        self.assertFalse(os.path.exists(self.rp))

    def test_template_has_the_headings_the_role_and_no_secret_and_writes_nothing(self):
        rc, out, _ = cli("report", "alpha", "--template")
        self.assertEqual(rc, 0)
        for h in agent_report.HEADINGS:
            self.assertIn("## %s" % h, out)
        self.assertIn("keeps the import healthy", out)
        self.assertRegex(out, r"Updated: \d{4}-\d{2}-\d{2}")
        self.assertEqual(agent_report.text_problems(out), [])               # a template passes its own check
        self.assertFalse(os.path.exists(self.rp))

    def test_unknown_agent_exits_2_and_bad_options_are_usage(self):
        self.assertEqual(cli("report", "nobody")[0], 2)
        self.assertEqual(cli("report", "alpha", "--path", "--template")[0], 2)

    def test_a_session_without_a_name_is_refused(self):
        rc, _o, err = cli("report")
        self.assertEqual(rc, 2)
        self.assertIn("no <name>", err)


class Write(Repo):
    def test_write_makes_one_commit_of_only_the_report(self):
        self.manifest("alpha", {"version": 1})
        self.write(os.path.join(self.dir1, "other.txt"), "stray")
        before = self.count()
        rc, out, err = wcli("report", "alpha", "--write", "-", stdin=GOOD)
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.count(), before + 1)
        self.assertEqual(self.subject(), "chore(agent): alpha report (cli)")
        self.assertEqual(self.files_of_last(), ["alpha/report.md"])
        self.assertEqual(self.read(os.path.join(self.dir1, "alpha", "report.md")), GOOD)

    def test_a_secret_text_is_refused_and_nothing_is_written(self):
        self.manifest("alpha", {"version": 1})
        before = self.count()
        rc, out, err = wcli("report", "alpha", "--write", "-", stdin="password: " + SECRET + "\n")
        self.assertEqual(rc, 1)
        self.assertNotIn(SECRET, out + err)
        self.assertFalse(os.path.exists(os.path.join(self.dir1, "alpha", "report.md")))
        self.assertEqual(self.count(), before)


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _text(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


class Skills(unittest.TestCase):
    def test_the_report_skill_carries_its_rules(self):
        t = _text("skills", "report", "SKILL.md")
        self.assertTrue(t.startswith("---\nname: report\ndescription: "))
        for needed in ("aia agent report", "## Sources", "## Show", "Read-only commands only", "report-last.md",
                       "--template", "--write", "chore(agent): <name> report (cli)", "Never post to a chat", "skipped"):
            self.assertIn(needed, t)

    def test_sleep_proposes_a_refresh_and_never_edits_the_report(self):
        for p in (("skills", "sleep", "SKILL.md"), ("mcode", "skills", "sleep", "SKILL.md")):
            t = _text(*p)
            self.assertIn("proposal: refresh report.md (<why>)", t)
            self.assertIn("Do not edit `report.md` at night", t)


if __name__ == "__main__":
    unittest.main()
