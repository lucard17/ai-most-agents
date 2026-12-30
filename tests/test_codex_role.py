"""Codex SessionStart role hook (docs/hooks-and-work-home.md): the role's agent file as developer context.

The Codex counterpart of Claude Code's `--agent` role: the body of the role's .md (the YAML frontmatter dropped) goes
into `hookSpecificOutput.additionalContext` of SessionStart — for a Codex wake-list role named by `AIMOST_ROLE` only.
No role, a role of another adapter, or no role file — nothing (a missing file names itself on stderr). The hook caps
the text itself (`ROLE_MAX_CHARS`): the handler is installed with `additionalContextLimit` 0 so Codex does not cut the
middle of a long role.
"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from helpers import Isolated

from aia import hooks

WAKE = 'version = 1\n\n[[entry]]\nname = "cx-role"\nadapter = "codex"\nargs = ["-C", "%s"]\n\n' \
       '[[entry]]\nname = "cl-role"\nargs = ["-C", "%s"]\n'


def hook(name, stdin):
    old = sys.stdin
    sys.stdin = io.StringIO(json.dumps(stdin))
    try:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = hooks.main([name])
        return rc, out.getvalue(), err.getvalue()
    finally:
        sys.stdin = old


def context_of(out: str) -> str:
    if not out.strip():
        return ""
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


class RoleHook(Isolated):
    def setUp(self):
        super().setUp()
        self.dir = os.path.join(self.project, ".claude", "agents")
        os.makedirs(self.dir)
        self.write(os.environ["AIA_CODEX_WAKE_LIST"], WAKE % (self.project, self.project))

    def role_file(self, name, body, front="name: %s\ndescription: test role\n"):
        p = os.path.join(self.dir, name + ".md")
        self.write(p, "---\n" + (front % name if "%s" in front else front) + "---\n\n" + body)
        return p

    def start(self, source="startup"):
        return hook("role", {"cwd": self.project, "hook_event_name": "SessionStart", "source": source})

    def test_the_body_only_is_injected_as_the_session_start_context(self):
        self.role_file("cx-role", "# Роль\n\nТы — `cx-role`, маркер СЕРЕДИНА.\n")
        os.environ["AIMOST_ROLE"] = "cx-role"
        rc, out, err = self.start()
        self.assertEqual((rc, err), (0, ""))
        got = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(got["hookEventName"], "SessionStart")
        self.assertEqual(got["additionalContext"], "# Роль\n\nТы — `cx-role`, маркер СЕРЕДИНА.")
        self.assertNotIn("description", got["additionalContext"])

    def test_resume_and_compact_get_the_same_whole_role(self):
        body = "Ты — роль. " + ("x" * 5000) + "\nКОНЕЦ"
        self.role_file("cx-role", body)
        os.environ["AIMOST_ROLE"] = "cx-role"
        for source in ("resume", "clear", "compact", "fork"):
            rc, out, _ = self.start(source)
            self.assertEqual(rc, 0)
            self.assertEqual(context_of(out), body, source)

    def test_no_role_in_the_environment_adds_nothing(self):
        self.role_file("cx-role", "тело")
        os.environ.pop("AIMOST_ROLE", None)
        self.assertEqual(self.start(), (0, "", ""))

    def test_a_claude_or_unknown_role_adds_nothing(self):
        self.role_file("cl-role", "тело")
        os.environ["AIMOST_ROLE"] = "cl-role"        # a wake-list role, but not a Codex one
        self.assertEqual(self.start(), (0, "", ""))
        os.environ["AIMOST_ROLE"] = "no-such-role"
        self.assertEqual(self.start(), (0, "", ""))

    def test_a_missing_role_file_is_named_on_stderr_and_nothing_is_injected(self):
        os.environ["AIMOST_ROLE"] = "cx-role"
        rc, out, err = self.start()
        self.assertEqual((rc, out), (0, ""))
        self.assertIn("no role file for 'cx-role'", err)

    def test_a_symlinked_role_file_is_followed(self):
        real = os.path.join(self.tmp, "real-role.md")
        self.write(real, "---\nname: cx-role\n---\n\nиз симлинка")
        os.symlink(real, os.path.join(self.dir, "cx-role.md"))
        os.environ["AIMOST_ROLE"] = "cx-role"
        self.assertEqual(context_of(self.start()[1]), "из симлинка")

    def test_a_long_role_is_cut_at_the_hooks_own_limit_with_a_pointer_to_the_file(self):
        path = self.role_file("cx-role", "НАЧАЛО " + ("a" * 500) + " КОНЕЦ")
        os.environ["AIMOST_ROLE"] = "cx-role"
        with mock.patch.object(hooks, "ROLE_MAX_CHARS", 50):
            rc, out, _ = self.start()
        self.assertEqual(rc, 0)
        text = context_of(out)
        self.assertTrue(text.startswith("НАЧАЛО "))
        self.assertNotIn("КОНЕЦ", text)
        self.assertIn("файл роли обрезан: 50 из", text)
        self.assertIn(path, text)

    def test_role_body_drops_the_frontmatter_only_at_the_top(self):
        self.assertEqual(hooks.role_body("---\nname: x\n---\n\n# Body\n\n---\n\nmore"), "# Body\n\n---\n\nmore")
        self.assertEqual(hooks.role_body("# No frontmatter\n---\n"), "# No frontmatter\n---")
        self.assertEqual(hooks.role_body("---\nname: x\n---\n"), "")


if __name__ == "__main__":
    unittest.main()
