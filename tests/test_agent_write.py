"""`aia agent new|adopt|set|retire|restore` — the writing verbs, one commit per save (docs/agent.md, "Writing verbs")."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import SID

from aia import agent, agent_write, cli_agent, cli_forget, recipe, sessions
from test_agent import Base

SECRET = "sk-" + "abcdefghijklmnopqrstuv0123456789"


def cli(*argv, stdin=None, tty=False):
    out, err = io.StringIO(), io.StringIO()
    old = sys.stdin
    sys.stdin = io.StringIO(stdin or "")
    try:
        with redirect_stdout(out), redirect_stderr(err), mock.patch.object(agent_write, "_isatty", lambda: tty):
            rc = cli_agent.main(list(argv))
    finally:
        sys.stdin = old
    return rc, out.getvalue(), err.getvalue()


def git(repo, *args):
    return subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True, check=True).stdout.strip()


class Repo(Base):
    def setUp(self):
        super().setUp()
        os.makedirs(self.dir1)
        git(self.dir1, "init", "-q")
        git(self.dir1, "config", "user.name", "t")
        git(self.dir1, "config", "user.email", "t@example.invalid")
        self.write(os.path.join(self.dir1, "README"), "x")
        git(self.dir1, "add", "README")
        git(self.dir1, "commit", "-q", "-m", "init")

    def count(self):
        return int(git(self.dir1, "rev-list", "--count", "HEAD"))

    def subject(self):
        return git(self.dir1, "log", "-1", "--format=%s")

    def files_of_last(self):
        return git(self.dir1, "show", "--name-only", "--format=", "HEAD").split()

    def mf(self, name, d=None):
        with open(os.path.join(d or self.dir1, name, "agent.json"), encoding="utf-8") as f:
            return json.load(f)


class New(Repo):
    def test_flags_write_the_manifest_and_commit_only_the_folder(self):
        stray = os.path.join(self.dir1, "other-people.txt")
        self.write(stray, "mine")
        rc, out, _ = cli("new", "alpha", "--description", "does things", "--provider", "go", "--model", "sonnet",
                         "--state", "running", "--sleep", "off", "--plugin", "superpowers@x=off")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.mf("alpha"), {"version": 1, "name": "alpha", "description": "does things", "provider": "go",
                                            "model": "sonnet", "state": "running", "sleep": False,
                                            "plugins": {"superpowers@x": False}})
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.subject(), "chore(agent): alpha new (cli)")
        self.assertEqual(self.files_of_last(), ["alpha/agent.json"])
        self.assertIn("?? other-people.txt", git(self.dir1, "status", "--short"))   # stays untracked

    def test_non_tty_without_yes_names_the_missing_flag_and_writes_nothing(self):
        rc, _out, err = cli("new", "alpha")
        self.assertEqual(rc, 2)
        self.assertIn("--description", err)
        self.assertFalse(os.path.exists(os.path.join(self.dir1, "alpha")))

    def test_yes_takes_the_defaults(self):
        rc, _out, _ = cli("new", "alpha", "--yes")
        self.assertEqual(rc, 0)
        self.assertEqual(self.mf("alpha"), {"version": 1, "name": "alpha"})

    def test_an_existing_agent_is_refused(self):
        self.manifest("alpha", {"version": 1})
        rc, _out, err = cli("new", "alpha", "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("already", err)
        self.assertEqual(self.count(), 1)

    def test_a_secret_looking_value_is_refused_without_echo(self):
        rc, out, err = cli("new", "alpha", "--description", "key " + SECRET)
        self.assertEqual(rc, 1)
        self.assertNotIn(SECRET, out + err)
        self.assertIn("looks like a secret", err)
        self.assertFalse(os.path.exists(os.path.join(self.dir1, "alpha")))

    def test_a_bad_flag_value_is_a_usage_error(self):
        rc, _out, err = cli("new", "alpha", "--description", "x", "--state", "dead")
        self.assertEqual(rc, 2)
        self.assertIn("state", err)

    def test_a_scripted_tty_run_asks_what_was_not_given(self):
        script = "writes code\n\nprov\nsonnet\nlocal\nasleep\noff\nsuperpowers@x=off\n"
        rc, out, _ = cli("new", "alpha", stdin=script, tty=True)
        self.assertEqual(rc, 0, out)
        self.assertIn("Where it lives (local or a host) [local]", out)
        self.assertEqual(self.mf("alpha"), {"version": 1, "name": "alpha", "description": "writes code", "provider": "prov",
                                            "model": "sonnet", "place": "local", "state": "asleep", "sleep": False,
                                            "plugins": {"superpowers@x": False}})

    def test_tty_asks_again_on_a_bad_answer_and_skips_given_flags(self):
        script = "\nreal\n\n\n\n\nmaybe\non\n\n"          # empty description, then a real one; bad sleep then on
        rc, out, _ = cli("new", "alpha", "--state", "off", stdin=script, tty=True)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Desired state", out)
        self.assertIn("a value is needed", out)
        self.assertEqual(self.mf("alpha")["sleep"], True)
        self.assertEqual(self.mf("alpha")["state"], "off")

    def test_outside_git_the_file_is_written_and_no_commit_is_made(self):
        plain = os.path.join(self.tmp, "plain")
        self.config({"agent": {"dirs": [plain]}}, user=True)
        rc, out, _ = cli("new", "alpha", "--yes")
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.isfile(os.path.join(plain, "alpha", "agent.json")))
        self.assertIn("not in a git repo", out)

    def test_a_refusing_commit_hook_keeps_the_file_and_exits_1(self):
        hook = os.path.join(self.dir1, ".git", "hooks", "pre-commit")
        self.write(hook, "#!/bin/sh\necho no-way-from-hook >&2\nexit 1\n")
        os.chmod(hook, 0o755)
        rc, _out, err = cli("new", "alpha", "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("no-way-from-hook", err)
        self.assertTrue(os.path.isfile(os.path.join(self.dir1, "alpha", "agent.json")))
        self.assertEqual(self.count(), 1)


class Adopt(Repo):
    def test_adopt_makes_a_manifest_from_the_role_and_recipe(self):
        self.role("beta", "---\ndescription: flat role\nmodel: sonnet\n---\nx\n")
        recipe._write({"name": "beta", "session_id": SID, "cwd": self.project, "agent": "beta", "kind": "interactive",
                       "args": [], "user_set": [], "settings": {"model": "opus"}})
        rc, out, _ = cli("adopt", "beta")
        self.assertEqual(rc, 0, out)
        m = self.mf("beta")
        self.assertEqual((m["version"], m["name"], m["description"], m["place"], m["model"]), (1, "beta", "flat role", "local", "opus"))
        self.assertNotIn("state", m)
        self.assertEqual(self.subject(), "chore(agent): beta adopt (cli)")

    def test_adopt_refuses_an_existing_manifest_and_an_unknown_name(self):
        self.manifest("beta", {"version": 1})
        self.assertEqual(cli("adopt", "beta")[0], 1)
        self.assertEqual(cli("adopt", "nobody")[0], 2)
        self.assertEqual(self.count(), 1)


class Functions(Repo):
    """`new` and `adopt` as plain functions (the panel calls them, via="panel")."""

    def test_new_returns_the_commit_and_puts_via_in_the_subject(self):
        self.write(os.path.join(self.dir1, "stray.txt"), "left alone")
        r = agent_write.new(__import__("aia.config", fromlist=["load"]).load(), "gamma",
                            {"description": "d", "sleep": False, "plugins": {"sp@m": False}}, via="panel")
        self.assertEqual(r["status"], "committed")
        self.assertEqual(r["commit"], git(self.dir1, "rev-parse", "--short", "HEAD"))
        self.assertEqual(self.subject(), "chore(agent): gamma new (panel)")
        self.assertEqual(self.files_of_last(), ["gamma/agent.json"])
        m = self.mf("gamma")
        self.assertEqual((m["description"], m["sleep"], m["plugins"]), ("d", False, {"sp@m": False}))

    def test_new_refuses_with_the_cores_words(self):
        from aia import config
        cfg = config.load()
        with self.assertRaisesRegex(agent_write.Refused, "description is needed"):
            agent_write.new(cfg, "gamma", {}, via="panel")
        with self.assertRaisesRegex(agent_write.Refused, "looks like a secret"):
            agent_write.new(cfg, "gamma", {"description": SECRET}, via="panel")
        with self.assertRaisesRegex(agent_write.Refused, "state is one of"):
            agent_write.new(cfg, "gamma", {"description": "d", "state": "x"}, via="panel")
        with self.assertRaisesRegex(agent_write.Refused, "not a usable agent name"):
            agent_write.new(cfg, "../x", {"description": "d"}, via="panel")
        agent_write.new(cfg, "gamma", {"description": "d"}, via="panel")
        with self.assertRaisesRegex(agent_write.Refused, "already has a folder or manifest"):
            agent_write.new(cfg, "gamma", {"description": "d"}, via="panel")
        self.assertEqual(self.count(), 2)

    def test_adopt_function_and_its_refusals(self):
        from aia import config
        self.role("beta", "---\ndescription: flat role\n---\nx\n")
        cfg = config.load()
        r = agent_write.adopt(cfg, "beta", via="panel")
        self.assertEqual(self.subject(), "chore(agent): beta adopt (panel)")
        self.assertTrue(r["commit"])
        with self.assertRaisesRegex(agent_write.Refused, "already has a manifest"):
            agent_write.adopt(cfg, "beta", via="panel")
        with self.assertRaisesRegex(agent_write.Refused, "no agent 'nobody'"):
            agent_write.adopt(cfg, "nobody", via="panel")


class Set(Repo):
    def setUp(self):
        super().setUp()
        cli("new", "alpha", "--description", "d")
        self.base = self.count()

    def test_keys_session_keys_and_plugins_one_commit(self):
        rc, out, _ = cli("set", "alpha", "model=sonnet", "state=off", "session.window=500000", "session.ping.pct=60",
                         "session.tiers=20,35,50", "plugins.superpowers@x=off")
        self.assertEqual(rc, 0, out)
        m = self.mf("alpha")
        self.assertEqual((m["model"], m["state"]), ("sonnet", "off"))
        self.assertEqual(m["session"], {"window": 500000, "ping": {"pct": 60}, "tiers": [20, 35, 50]})
        self.assertEqual(m["plugins"], {"superpowers@x": False})
        self.assertEqual(self.count(), self.base + 1)
        self.assertIn("plugins superpowers@x off", self.subject())
        self.assertTrue(self.subject().endswith("(cli)"))
        self.assertTrue(self.subject().isascii())

    def test_dash_removes_keys_and_empty_dicts(self):
        cli("set", "alpha", "plugins.p@x=on", "session.window=500000")
        rc, _out, _ = cli("set", "alpha", "plugins.p@x=-", "session.window=-", "description=-")
        self.assertEqual(rc, 0)
        self.assertEqual(self.mf("alpha"), {"version": 1, "name": "alpha"})

    def test_an_invalid_value_writes_nothing_and_commits_nothing(self):
        before = self.mf("alpha")
        for item in ("state=dead", "session.window=3", "session.nope=1", "plugins.bad name=on", "nokey=1", "name=other", "model=a b"):
            rc, _o, err = cli("set", "alpha", "model=sonnet", item)
            self.assertNotEqual(rc, 0, item)
        self.assertEqual(self.mf("alpha"), before)
        self.assertEqual(self.count(), self.base)

    def test_a_secret_looking_value_is_refused(self):
        rc, out, err = cli("set", "alpha", "description=" + SECRET)
        self.assertEqual(rc, 1)
        self.assertNotIn(SECRET, out + err)
        self.assertEqual(self.count(), self.base)

    def test_no_change_makes_no_commit(self):
        cli("set", "alpha", "state=off")
        n = self.count()
        rc, out, _ = cli("set", "alpha", "state=off")
        self.assertEqual((rc, self.count()), (0, n))
        self.assertIn("no change", out)

    def test_set_without_a_manifest_is_refused(self):
        self.assertEqual(cli("set", "ghost", "state=off")[0], 1)

    def test_unrelated_dirty_files_are_not_committed(self):
        self.write(os.path.join(self.dir1, "alpha", "notes.txt"), "mine")
        self.write(os.path.join(self.dir1, "zzz.txt"), "mine")
        git(self.dir1, "add", "zzz.txt")                       # staged by someone else
        cli("set", "alpha", "state=off")
        self.assertEqual(sorted(self.files_of_last()), ["alpha/agent.json", "alpha/notes.txt"])   # the agent's own folder
        self.assertNotIn("zzz.txt", self.files_of_last())
        self.assertIn("A  zzz.txt", git(self.dir1, "status", "--short"))


class Retire(Repo):
    def setUp(self):
        super().setUp()
        cli("new", "alpha", "--description", "d")
        self.role("alpha")
        recipe._write({"name": "alpha", "session_id": SID, "cwd": self.project, "agent": "alpha", "kind": "interactive",
                       "args": [], "user_set": []})
        self.n = int(git(self.dir1, "rev-list", "--count", "HEAD"))

    def go(self, *argv, live=False):
        close = mock.Mock(return_value=0)
        forget = mock.Mock(return_value=1)
        sess = mock.Mock()
        sess.live = {"status": "idle"} if live else None
        with mock.patch.object(sessions, "close", close), mock.patch.object(cli_forget, "forget", forget), \
                mock.patch("aia.session.Session", return_value=sess):
            rc, out, err = cli("retire", "alpha", *argv)
        return rc, out, err, close, forget

    def test_without_yes_it_prints_the_plan_and_changes_nothing(self):
        rc, out, _e, close, forget = self.go(live=True)
        self.assertEqual(rc, 0)
        self.assertIn("plan only", out)
        self.assertIn("aia close alpha --yes", out)
        self.assertIn("left as it is", out)
        close.assert_not_called()
        forget.assert_not_called()
        self.assertTrue(os.path.isfile(recipe.path("alpha")))
        self.assertTrue(os.path.isdir(os.path.join(self.dir1, "alpha")))
        self.assertEqual(self.count(), self.n)

    def test_yes_closes_forgets_removes_the_recipe_and_git_mvs_to_archive(self):
        rc, out, _e, close, forget = self.go("--yes", live=True)
        self.assertEqual(rc, 0, out)
        close.assert_called_once_with(["alpha", "--yes"])
        self.assertEqual(forget.call_args[0][1], ["alpha"])
        self.assertFalse(os.path.exists(recipe.path("alpha")))
        self.assertFalse(os.path.exists(os.path.join(self.dir1, "alpha")))
        self.assertTrue(os.path.isfile(os.path.join(self.dir1, "archive", "alpha", "agent.json")))
        self.assertEqual(self.count(), self.n + 1)
        self.assertEqual(self.subject(), "chore(agent): alpha retire (cli)")
        self.assertEqual(git(self.dir1, "status", "--short"), "")
        self.assertTrue(os.path.isfile(os.path.join(self.roles, "alpha.md")))           # the role file stays

    def test_a_session_that_does_not_close_stops_everything(self):
        close = mock.Mock(return_value=1)
        sess = mock.Mock(live={"status": "busy"})
        with mock.patch.object(sessions, "close", close), mock.patch("aia.session.Session", return_value=sess):
            rc, _o, _e = cli("retire", "alpha", "--yes")
        self.assertEqual(rc, 1)
        self.assertTrue(os.path.isfile(recipe.path("alpha")))
        self.assertTrue(os.path.isdir(os.path.join(self.dir1, "alpha")))

    def test_restore_moves_it_back_in_one_commit_and_does_not_raise_it(self):
        self.go("--yes")
        rc, out, _ = cli("restore", "alpha")
        self.assertEqual(rc, 0, out)
        self.assertIn("aia up alpha", out)
        self.assertTrue(os.path.isfile(os.path.join(self.dir1, "alpha", "agent.json")))
        self.assertFalse(os.path.exists(os.path.join(self.dir1, "archive", "alpha")))
        self.assertEqual(self.count(), self.n + 2)
        self.assertEqual(self.subject(), "chore(agent): alpha restore (cli)")
        self.assertEqual(git(self.dir1, "status", "--short"), "")
        self.assertEqual(cli("restore", "alpha")[0], 1)                                   # nothing archived now

    def test_outside_git_the_folder_moves_without_a_commit(self):
        plain = os.path.join(self.tmp, "plain")
        self.config({"agent": {"dirs": [plain]}}, user=True)
        self.manifest("gamma", {"version": 1}, d=plain)
        sess = mock.Mock(live=None)
        with mock.patch("aia.session.Session", return_value=sess), mock.patch.object(cli_forget, "forget", mock.Mock()):
            rc, out, _ = cli("retire", "gamma", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertTrue(os.path.isfile(os.path.join(plain, "archive", "gamma", "agent.json")))
        self.assertIn("not in a git repo", out)


if __name__ == "__main__":
    unittest.main()


class Squash(Repo):
    """Quick edits of one agent fold into one commit (l17 26.12: склеивать за 5 минут)."""

    def setUp(self):
        super().setUp()
        cli("new", "alpha", "--description", "d")
        self.base = self.count()

    def test_quick_edits_of_one_agent_fold_into_one_commit(self):
        cli("set", "alpha", "state=off")
        cli("set", "alpha", "plugins.p@x=off")
        cli("set", "alpha", "model=sonnet")
        self.assertEqual(self.count(), self.base + 1)
        s = self.subject()
        self.assertTrue(s.startswith("chore(agent): alpha ") and s.endswith("(cli)"), s)
        for part in ("state off", "plugins p@x off", "model sonnet"):
            self.assertIn(part, s)
        self.assertEqual(self.mf("alpha")["model"], "sonnet")

    def test_an_old_edit_is_not_folded(self):
        cli("set", "alpha", "state=off")
        with mock.patch.object(agent_write, "SQUASH_SECONDS", 0):
            cli("set", "alpha", "model=sonnet")
        self.assertEqual(self.count(), self.base + 2)

    def test_a_pushed_edit_is_not_rewritten(self):
        cli("set", "alpha", "state=off")
        sha = git(self.dir1, "rev-parse", "HEAD")
        git(self.dir1, "update-ref", "refs/remotes/origin/main", sha)
        cli("set", "alpha", "model=sonnet")
        self.assertEqual(self.count(), self.base + 2)
        self.assertEqual(git(self.dir1, "rev-parse", "HEAD~1"), sha)

    def test_another_agent_or_a_lifecycle_step_is_not_folded(self):
        cli("set", "alpha", "state=off")
        cli("new", "beta", "--description", "d")
        cli("set", "beta", "state=off")
        self.assertEqual(self.count(), self.base + 3)
