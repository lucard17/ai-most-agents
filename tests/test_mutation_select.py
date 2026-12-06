"""ci spec (openspec change ci-mutation-on-diff): a pull request runs the mutation lists its diff touches;
the full run is nightly. Red on the repository before the change: no selector, the step loops over every list."""

from __future__ import annotations

import fnmatch
import glob
import importlib.util
import json
import os
import re
import unittest

repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("mutation_select", os.path.join(repo, "tools", "mutation_select.py"))
ms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ms)


def lists():
    out = {}
    for p in sorted(glob.glob(os.path.join(repo, "tools", "mutations-*.json"))):
        out[os.path.basename(p)] = json.load(open(p, encoding="utf-8"))
    return out


def patterns():
    return json.load(open(os.path.join(repo, "tools", "mutation-tests.json"), encoding="utf-8"))


def sel(changed):
    got, _ = ms.select(changed, lists(), patterns())
    return [os.path.basename(p) for p, _ in got]


class Selector(unittest.TestCase):
    def test_one_module_selects_its_list(self):
        # WHEN a diff names only src/aia/idle.py  THEN the lists naming it, with their patterns
        got = dict((os.path.basename(p), pat) for p, pat in ms.select(["src/aia/idle.py"], lists(), patterns())[0])
        self.assertEqual(got, {"mutations-context-window.json": "test_session_window.py",
                               "mutations-idle.json": "test_idle*.py"})

    def test_shared_module_selects_every_list_naming_it(self):
        # hooks.py is held by nine lists; no other may run
        self.assertEqual(sorted(sel(["src/aia/hooks.py"])),
                         ["mutations-ask-guard.json", "mutations-context-window.json", "mutations-home.json",
                          "mutations-recipe.json", "mutations-reply-shape.json", "mutations-restart-provider.json",
                          "mutations-restart.json", "mutations-session-config.json", "mutations-stats.json"])

    def test_a_test_file_selects_the_lists_whose_pattern_it_matches(self):
        self.assertEqual(sel(["tests/test_restart_deliver.py"]),
                         ["mutations-recipe.json", "mutations-restart.json"])
        # a pattern may be a comma list: a file named second or later in it selects the list too
        self.assertEqual(sel(["tests/test_tiers_budget.py"]),
                         ["mutations-home.json", "mutations-restart.json", "mutations-stats.json"])

    def test_the_list_file_itself_selects_its_list(self):
        self.assertEqual(sel(["tools/mutations-idle.json"]), ["mutations-idle.json"])

    def test_a_tool_change_smokes_the_smallest_list_only(self):
        # the tool itself is what broke — every list is affected, running all is the wall again
        for f in ("tools/mutate.py", "tools/mutation_select.py", "tools/mutation-tests.json",
                  "tests/helpers.py", ".github/workflows/test.yml"):
            got = sel([f, "src/aia/idle.py"])
            self.assertEqual(got, ["mutations-ci.json"], f)  # the fewest mutations — pinned by name on purpose

    def test_an_unlisted_source_is_reported_not_failed(self):
        got, warns = ms.select(["src/aia/brand_new.py"], lists(), patterns())
        self.assertEqual(got, [])
        self.assertIn("::warning::src/aia/brand_new.py", "\n".join(warns))

    def test_a_change_touching_no_list_selects_nothing(self):
        got, warns = ms.select(["README.md", "docs/decisions.md"], lists(), patterns())
        self.assertEqual((got, warns), ([], []))

    def test_a_list_without_a_pattern_falls_back_loudly(self):
        ls, pats = lists(), dict(patterns())
        pats.pop("mutations-idle.json")
        got, warns = ms.select(["src/aia/idle.py"], ls, pats)
        self.assertIn(("tools/mutations-idle.json", "test*.py"), got)
        self.assertIn("::warning::", "\n".join(warns))

    def test_every_list_has_its_pattern(self):
        missing = sorted(set(lists()) - set(patterns()))
        self.assertEqual(missing, [], "lists without a test pattern: %s" % missing)

    def test_a_pattern_matches_its_own_feature_tests(self):
        tests = [os.path.basename(p) for p in glob.glob(os.path.join(repo, "tests", "test_*.py"))]
        for name, pats in patterns().items():
            for pat in pats.split(","):   # a value may be a comma list — each part must hit a test file
                self.assertTrue(any(fnmatch.fnmatch(t, pat) for t in tests), "%s pattern %s matches no test" % (name, pat))


class Workflows(unittest.TestCase):
    """The shape of the two workflows — a mutation step that runs the wall again is the defect, so pin it."""

    @classmethod
    def setUpClass(cls):
        cls.test_yml = os.path.join(repo, ".github", "workflows", "test.yml")
        cls.nightly = os.path.join(repo, ".github", "workflows", "mutation-nightly.yml")

    def read(self, path):
        if not os.path.exists(path):  # the mutation copy carries no .github — the shape is checked on the checkout
            self.skipTest("%s is not in this copy" % path)
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_the_pull_request_step_selects_and_is_time_limited(self):
        t = self.read(self.test_yml)
        self.assertIn("fetch-depth: 0", t)                       # the diff needs history
        self.assertIn("mutation_select.py", t)                   # the step asks the selector
        self.assertNotIn("for m in tools/mutations-*.json", t)   # not the wall loop again
        self.assertLessEqual(int(re.search(r"timeout-minutes:\s*(\d+)", t).group(1)), 60)
        self.assertIn("refs/heads/main", t)                      # a push to a branch with a PR does not repeat it

    def test_the_nightly_runs_every_list_one_job_each(self):
        t = self.read(self.nightly)
        self.assertIn("schedule:", t)
        self.assertRegex(t, r"cron:\s*\"?\d*[1-9]\d* \d+ \* \* \*")     # off the hour
        self.assertIn("workflow_dispatch", t)
        self.assertIn("fail-fast: false", t)
        self.assertLessEqual(int(re.search(r"timeout-minutes:\s*(\d+)", t).group(1)), 360)
        for p in glob.glob(os.path.join(repo, "tools", "mutations-*.json")):
            name = os.path.basename(p)
            self.assertIn(name, t, "%s is in no nightly job" % name)
            self.assertRegex(t, r"%s.*?%s" % (re.escape(name), re.escape(patterns()[name]).replace("\\*", ".*")))


if __name__ == "__main__":
    unittest.main()
