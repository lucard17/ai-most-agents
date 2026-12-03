"""hygiene spec (own-folder-rm) — a plain `rm` inside the session's own home is allowed without asking;
everywhere else the PreToolUse hook is silent."""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout

from helpers import Isolated, SID

from aia import config, home, hooks


def git(cwd, *args):
    subprocess.run(["git", "-C", cwd] + list(args), check=True, capture_output=True,
                   env=dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                            GIT_COMMITTER_EMAIL="t@t"))


class RmHome(Isolated):
    def setUp(self):
        super().setUp()
        self.home_dir = os.path.join(self.tmp, "work", "my-task")
        os.makedirs(os.path.join(self.home_dir, "sub"))
        self.write(os.path.join(self.home_dir, "notes.md"), "x")
        self.write(os.path.join(self.home_dir, "my notes.md"), "x")
        self.write(os.path.join(self.home_dir, "x.tmp"), "x")
        self.write(os.path.join(self.home_dir, "sub", "old.log"), "x")
        self.outside = os.path.join(self.tmp, "elsewhere")
        os.makedirs(self.outside, exist_ok=True)
        self.write(os.path.join(self.outside, "secret"), "x")

    def pin_home(self):
        home.set_home(config.load(self.project), SID, self.home_dir)

    def run_hook(self, command, tool="Bash", **extra):
        data = dict({"session_id": SID, "hook_event_name": "PreToolUse", "cwd": self.project,
                     "tool_name": tool, "tool_input": {"command": command}}, **extra)
        old, out = sys.stdin, io.StringIO()
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            with redirect_stdout(out):
                rc = hooks.main(["rm-home"])
        finally:
            sys.stdin = old
        self.assertEqual(rc, 0)
        return json.loads(out.getvalue()) if out.getvalue().strip() else None

    def allow(self, command, **extra):
        got = self.run_hook(command, **extra)
        self.assertIsNotNone(got, command)
        self.assertEqual(got["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        self.assertEqual(got["hookSpecificOutput"]["permissionDecision"], "allow", command)

    def silent(self, command, **extra):
        self.assertIsNone(self.run_hook(command, **extra), command)

    # --- inside the own home: allow

    def test_plain_rm_in_home_allows(self):
        self.pin_home()
        self.allow("rm %s/notes.md" % self.home_dir)

    def test_any_flags_allow(self):
        self.pin_home()
        for cmd in ["rm -f %s/notes.md" % self.home_dir, "rm -rf %s/sub" % self.home_dir,
                    "rm -R -v %s/notes.md" % self.home_dir, "rm -f -- %s/notes.md" % self.home_dir,
                    "rm %s/notes.md %s/sub/old.log" % (self.home_dir, self.home_dir)]:
            self.allow(cmd)

    def test_glob_in_home_allows(self):
        self.pin_home()
        self.allow("rm %s/*.tmp" % self.home_dir)
        self.allow("rm -f %s/sub/*" % self.home_dir)

    def test_quoted_path_with_space_allows(self):
        self.pin_home()
        self.allow("rm '%s/my notes.md'" % self.home_dir)

    def test_relative_path_from_the_home_allows(self):
        self.pin_home()
        self.allow("rm notes.md", cwd=self.home_dir)

    def test_rm_home_itself_needs_recursive(self):
        self.pin_home()
        self.allow("rm -r %s" % self.home_dir)
        self.silent("rm %s" % self.home_dir)

    def test_scratch_path_carrying_the_session_id_allows(self):
        self.pin_home()
        self.allow("rm %s" % os.path.join(self.tmp, "scratch", SID, "draft.md"))

    def test_launcher_env_pin_allows(self):
        os.environ["AIA_HOME_PIN"] = self.home_dir
        self.allow("rm %s/notes.md" % self.home_dir)

    def test_default_home_allows(self):
        repo = os.path.realpath(os.path.join(self.tmp, "repo"))
        os.makedirs(repo)
        git(repo, "init", "-q")
        self.named(SID, "billing-fix")
        d = os.path.join(repo, ".work", "billing-fix")
        self.write(os.path.join(d, "scratch.txt"), "x")
        self.allow("rm %s" % os.path.join(d, "scratch.txt"), cwd=repo)

    # --- everywhere else: silence

    def test_path_outside_is_silent(self):
        self.pin_home()
        self.silent("rm %s/secret" % self.outside)
        self.silent("rm %s/notes.md %s/secret" % (self.home_dir, self.outside))  # every target must be inside

    def test_relative_path_outside_is_silent(self):
        self.pin_home()
        self.silent("rm notes.md", cwd=self.outside)

    def test_parent_escape_is_silent(self):
        self.pin_home()
        self.silent("rm %s/../elsewhere/secret" % self.home_dir)
        self.silent("rm %s/sub/../../elsewhere/secret" % self.home_dir)

    def test_command_substitution_is_silent(self):
        self.pin_home()
        self.silent("rm $(echo %s/notes.md)" % self.home_dir)
        self.silent("rm `echo %s/notes.md`" % self.home_dir)
        self.silent("rm ${HOME}/notes.md")

    def test_chaining_is_silent(self):
        self.pin_home()
        for sep in ["; ", " && ", " || ", " | ", " & "]:
            self.silent("rm %s/notes.md%s ls" % (self.home_dir, sep))
        self.silent("echo hi > %s/notes.md" % self.home_dir)

    def test_not_a_plain_rm_is_silent(self):
        self.pin_home()
        for cmd in ["ls %s/notes.md" % self.home_dir, "git rm %s/notes.md" % self.home_dir,
                    "sudo rm %s/notes.md" % self.home_dir, "rm", "rm -rf"]:
            self.silent(cmd)

    def test_option_with_a_value_is_silent(self):
        self.pin_home()
        self.silent("rm --sparse=always %s/notes.md" % self.home_dir)
        self.silent("rm --bogus-flag %s/notes.md" % self.home_dir)

    def test_glob_escaping_the_home_is_silent(self):
        self.pin_home()
        self.silent("rm %s/../*" % self.home_dir)
        self.silent("rm %s/elsewhere/*" % self.tmp)

    def test_no_home_to_resolve_is_silent(self):
        # no pin file, no launcher env; the default needs a session name and a git repo — the project has neither
        self.silent("rm %s/secret" % self.outside)
        self.silent("rm %s" % os.path.join(self.tmp, "scratch", SID, "draft.md"))

    def test_other_tool_is_silent(self):
        self.pin_home()
        self.silent("rm %s/notes.md" % self.home_dir, tool="Read")


if __name__ == "__main__":
    unittest.main()
