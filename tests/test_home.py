"""home spec — the pin, the default home `<repo>/.work/<session name>/`, `.work/` out of git, worktrees."""

import io
import os
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated, SID

from aia import cli_home, config, home


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = cli_home.main(argv)
    return rc, out.getvalue(), err.getvalue()


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd] + list(args), check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t"))


class Home(Isolated):
    def setUp(self):
        super().setUp()
        self._cwd = os.getcwd()
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.repo = os.path.realpath(os.path.join(self.tmp, "repo"))
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "init")

    def tearDown(self):
        os.chdir(self._cwd)
        super().tearDown()

    def test_pin_means_the_same_from_any_project_dir(self):
        """Regression: a pin looked up under one project root was invisible from another (CLAUDE_PROJECT_DIR empty or
        different) — the freshness check of self-compact silently did nothing."""
        self.assertEqual(run(["set", os.path.join(self.repo, "notes")])[0], 0)
        os.environ["CLAUDE_PROJECT_DIR"] = os.path.join(self.tmp, "elsewhere")
        os.makedirs(os.environ["CLAUDE_PROJECT_DIR"])
        self.assertEqual(home.home_of(config.load(), SID), os.path.join(self.repo, "notes"))
        self.assertFalse(os.path.exists(os.path.join(self.project, ".claude", "sessions")))

    def test_relative_dir_is_pinned_absolute(self):
        self.assertEqual(run(["set", "notes"])[0], 0)
        self.assertEqual(self.read(self.pins(SID)), os.path.join(self.project, "notes") + "\n")
        os.environ["CLAUDE_PROJECT_DIR"] = self.repo
        self.assertEqual(home.home_of(config.load(), SID), os.path.join(self.project, "notes"))

    def test_pin_is_not_in_the_runtime_dir(self):
        """Pins must survive a reboot: the runtime dir (tmpfs) is for requests only."""
        os.environ.pop("AIA_DATA_DIR")
        os.environ["XDG_RUNTIME_DIR"] = os.path.join(self.tmp, "run")
        os.environ["XDG_STATE_HOME"] = os.path.join(self.tmp, "xdg-state")
        os.makedirs(os.environ["XDG_RUNTIME_DIR"])
        pin = home.pin_path(config.load(), SID)
        self.assertTrue(pin.startswith(os.path.join(self.tmp, "xdg-state", "ai-most-agents", "pins")), pin)

    def test_default_home_is_repo_work_session_name(self):
        self.named(SID, "billing-fix")
        os.makedirs(os.path.join(self.repo, "src"))
        os.chdir(os.path.join(self.repo, "src"))
        rc, out, err = run(["set"])
        self.assertEqual(rc, 0, err)
        h = os.path.join(self.repo, ".work", "billing-fix")
        self.assertTrue(os.path.isdir(h))
        self.assertIn("work home: " + h, out)
        self.assertEqual(home.home_of(config.load(), SID), h)
        self.assertEqual(self.read(home.pin_path(config.load(), SID)).strip(), h)

    def test_work_dir_stays_out_of_git(self):
        self.named(SID, "billing-fix")
        os.chdir(self.repo)
        run(["set"])
        self.write(os.path.join(self.repo, ".work", "billing-fix", "context.md"), "state")
        self.assertEqual(self.read(os.path.join(self.repo, ".work", ".gitignore")), "*\n")
        status = subprocess.run(["git", "-C", self.repo, "status", "--porcelain"], capture_output=True,
                                text=True).stdout
        self.assertEqual(status, "")

    def test_existing_work_gitignore_is_kept(self):
        self.write(os.path.join(self.repo, ".work", ".gitignore"), "mine\n")
        self.named(SID, "x")
        os.chdir(self.repo)
        run(["set"])
        self.assertEqual(self.read(os.path.join(self.repo, ".work", ".gitignore")), "mine\n")

    def test_from_a_linked_worktree_the_home_goes_to_the_main_copy(self):
        wt = os.path.join(self.tmp, "wt")
        git(self.repo, "worktree", "add", "-q", wt)
        self.named(SID, "billing-fix")
        os.chdir(wt)
        rc, _, err = run(["set"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(home.home_of(config.load(), SID), os.path.join(self.repo, ".work", "billing-fix"))
        self.assertFalse(os.path.exists(os.path.join(wt, ".work")))

    def test_explicit_home_in_a_linked_worktree_warns(self):
        wt = os.path.join(self.tmp, "wt")
        git(self.repo, "worktree", "add", "-q", wt)
        rc, _, err = run(["set", os.path.join(wt, ".work", "x")])
        self.assertEqual(rc, 0)
        self.assertIn("linked git worktree", err)

    def test_main_copy_does_not_warn(self):
        rc, _, err = run(["set", os.path.join(self.repo, ".work", "x")])
        self.assertEqual((rc, err), (0, ""))

    def test_unnamed_session_refused(self):
        os.chdir(self.repo)
        rc, _, err = run(["set"])
        self.assertEqual(rc, 2)
        self.assertIn("/rename", err)
        self.assertFalse(os.path.exists(home.pin_path(config.load(), SID)))

    def test_outside_git_refused(self):
        self.named(SID, "x")
        os.chdir(self.project)
        rc, _, err = run(["set"])
        self.assertEqual(rc, 2)
        self.assertIn("not in a git repository", err)

    def test_session_name_with_slash_is_one_folder(self):
        self.named(SID, "ops/db 2")
        os.chdir(self.repo)
        run(["set"])
        self.assertTrue(os.path.isdir(os.path.join(self.repo, ".work", "ops-db-2")))

    def test_project_pin_template_keeps_relative_paths(self):
        """A project's own pin (inside the project) still gets a project-relative path."""
        self.config({"home": {"pin": "temp/agent-state/session-folder-{session_id}"}})
        self.assertEqual(run(["set", "temp/billing"])[0], 0)
        pin = os.path.join(self.project, "temp", "agent-state", "session-folder-" + SID)
        self.assertEqual(self.read(pin), "temp/billing\n")
        self.assertFalse(os.path.exists(self.pins(SID)))


if __name__ == "__main__":
    unittest.main()
