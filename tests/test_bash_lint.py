"""PreToolUse/Bash lint: `${` or a backtick inside double quotes is refused with a hint; everything else passes silently."""

import io
import json
import sys
import unittest
from contextlib import redirect_stdout

from aia import hooks

BLOCK = [
    'echo "a ${NAME} b"',
    'aimost inbox put x "Syntax ${…} here <x>"',
    'git worktree remove /t/wt && git branch -d b && git push --delete origin b; aimost put x "t ${NAME} t"',
    'aimost put x "line one\nSyntax ${NAME} and <dir>\nline three"',
]
PASS = [
    'git worktree remove /t/wt && git branch -q -d b && git push -q origin --delete b 2>&1 | tail -1',
    "echo '${X}'",
    'echo "\\${X}"',
    'echo "$HOME/x"',
    'aimost put x "$(cat /tmp/file)"',
    'aimost put x "text <dir> {\\"W\\": \\"x\\"} [..]"',
    'echo ${HOME}',
    "aimost put x \"$(cat <<'EOT'\nSyntax ${NAME} and <x>\nEOT\n)\"",
    "aimost put x '… ответить ни `yes`, ни `no` …'",
    'echo "\\`yes\\`"',
    'echo `date`',
    'echo "today is $(date)"',
    "cat <<'EOF'\nни `yes`, ни ${NAME}\nEOF\n",
    "python3 - <<'EOF'\ns = \"text `yes` and ${NAME}\"\nEOF\n",
    'cat <<\\EOF\nни `yes`\nEOF\n',
]
# a backtick inside double quotes runs the text between backticks as a command: prosе with `yes` hung a session for 17
# minutes with an endless substitution (infra, 30.12)
BLOCK_BT = [
    'aimost inbox put infra-lead --from infra "… нельзя ответить ни `yes`, ни `no`. …"',
    'echo "today is `date`"',
    'aimost post "text `id` more"',
]


def run(command, tool="Bash"):
    old, out = sys.stdin, io.StringIO()
    sys.stdin = io.StringIO(json.dumps({"tool_name": tool, "tool_input": {"command": command}}))
    try:
        with redirect_stdout(out):
            rc = hooks.main(["bash-lint"])
    finally:
        sys.stdin = old
    assert rc == 0
    return json.loads(out.getvalue()) if out.getvalue().strip() else None


class BashLint(unittest.TestCase):
    def test_brace_in_double_quotes_is_denied_with_a_hint(self):
        for cmd in BLOCK:
            got = run(cmd)
            self.assertIsNotNone(got, cmd)
            self.assertEqual(got["hookSpecificOutput"]["permissionDecision"], "deny", cmd)
            self.assertIn("single quotes", got["hookSpecificOutput"]["permissionDecisionReason"])

    def test_safe_shapes_pass_silently(self):
        for cmd in PASS:
            self.assertIsNone(run(cmd), cmd)

    def test_backtick_in_double_quotes_is_denied_with_a_hint(self):
        for cmd in BLOCK_BT:
            got = run(cmd)
            self.assertIsNotNone(got, cmd)
            self.assertEqual(got["hookSpecificOutput"]["permissionDecision"], "deny", cmd)
            self.assertIn("single quotes", got["hookSpecificOutput"]["permissionDecisionReason"])

    def test_codex_pre_tool_use_payload_uses_the_same_normalised_tool_name(self):
        old, out = sys.stdin, io.StringIO()
        command = 'echo "$' + '{NAME}"'
        data = {"session_id": "s", "turn_id": "t1", "hook_event_name": "PreToolUse", "cwd": "/tmp",
                "tool_name": "Bash", "tool_use_id": "u1", "transcript_path": "/tmp/r.jsonl",
                "tool_input": {"command": command}}
        sys.stdin = io.StringIO(json.dumps(data))
        try:
            with redirect_stdout(out):
                rc = hooks.main(["bash-lint"])
        finally:
            sys.stdin = old
        self.assertEqual(rc, 0)
        got = json.loads(out.getvalue())
        self.assertEqual(got["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        self.assertEqual(got["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_a_session_cannot_call_the_panels_answer_endpoint(self):
        for cmd in ["curl -s -X POST http://agents.localhost/api/ask/answer -d '{\"q\":\"ask-1\",\"option\":1}'",
                    "wget -qO- --post-data='{}' http://127.0.0.1:8767/api/ask/answer",
                    "python3 -c 'import urllib.request as u; u.urlopen(\"http://agents.localhost/api/ask/answer\")'",
                    "cd /tmp && curl http://agents.localhost/api/ask/answer"]:
            got = run(cmd)
            self.assertIsNotNone(got, cmd)
            self.assertEqual(got["hookSpecificOutput"]["permissionDecision"], "deny", cmd)
            self.assertIn("/api/ask/answer", got["hookSpecificOutput"]["permissionDecisionReason"])
        for cmd in ["curl -s http://agents.localhost/api/asks", "curl http://agents.localhost/api/attention",
                    "grep -rn ask/answer /tmp/notes.md", "cat docs/ask.md"]:
            self.assertIsNone(run(cmd), cmd)

    def test_other_tools_and_bad_input_are_silent(self):
        self.assertIsNone(run('echo "${X}"', tool="Read"))
        old = sys.stdin
        sys.stdin = io.StringIO("not json")
        try:
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(hooks.main(["bash-lint"]), 0)
        finally:
            sys.stdin = old
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
