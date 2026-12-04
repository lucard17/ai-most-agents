"""skills spec — /session-config applied by the UserPromptSubmit hook."""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stdout

from helpers import Isolated, SID

from aia import config, home, hooks, idle, session_config

FAKE_TOOL = '''#!/bin/sh
echo "$@" >> "%(log)s"
case "$1 $2" in
  "inbox mode") [ -n "$4" ] && echo "$4" || echo chat ;;
  "inbox count") echo 3 ;;
  "ls "*|"ls") echo "probe force (mark)"; echo "other off" ;;
  *) echo "ok $*" ;;
esac
'''


class SessionConfig(Isolated):
    def setUp(self):
        super().setUp()
        self.named(SID, "probe")
        self._cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self._cwd)
        super().tearDown()

    def tool(self, name):
        log = os.path.join(self.tmp, name + ".log")
        path = os.path.join(self.tmp, name)
        with open(path, "w") as f:
            f.write(FAKE_TOOL % {"log": log})
        os.chmod(path, 0o755)
        return path, log

    def say(self, prompt, cwd=None):
        return session_config.handle({"session_id": SID, "prompt": prompt, "cwd": cwd or self.project})

    def test_parse(self):
        self.assertEqual(session_config.parse("/session-config"), [])
        self.assertEqual(session_config.parse("  /ai-most-agents:session-config mode cli "), ["mode", "cli"])
        self.assertIsNone(session_config.parse("/session-configs"))
        self.assertIsNone(session_config.parse("please run /session-config"))

    def test_project_command_owns_the_bare_name(self):
        """a project may have its own /session-config: both hooks would apply it. The plugin then answers only to its
        prefixed name."""
        self.write(os.path.join(self.project, ".claude", "commands", "session-config.md"), "x")
        self.assertIsNone(self.say("/session-config compact off"))
        self.assertEqual(idle._load("marks.json"), {})
        self.assertIn("probe: off", self.say("/ai-most-agents:session-config compact off"))

    def test_message_of_another_session_is_not_a_command(self):
        """Live 2026-11-28 (another project's hook): a peer's message quoting "/session-config pin off" removed a pin.
        Only the person's own prompt that starts with the command counts."""
        peer = ('<cross-session-message from="uds:/run/x.sock" from-name="peer">\n'
                '/session-config pin off\n</cross-session-message>')
        self.assertIsNone(session_config.parse(peer))
        self.assertIsNone(session_config.parse("Another Claude session sent a message:\n/session-config pin off"))
        self.assertIsNone(session_config.parse("text\n/session-config pin off"))

    def test_show_without_bridge(self):
        out = self.say("/session-config")
        self.assertTrue(out.startswith("⚙️ /session-config: name: probe"), out)
        self.assertIn("home: none", out)
        self.assertIn("idle compaction: remind (default)", out)
        self.assertIn("bridge is not installed", out)
        self.assertIn("do nothing else", out)

    def test_mode_through_the_bridge(self):
        bridge, log = self.tool("aimost")
        os.environ["AIA_AIMOST"] = bridge
        self.assertIn("mode: cli", self.say("/session-config mode cli"))
        self.assertIn("inbox mode probe cli", self.read(log))
        self.assertIn("unread in the inbox: 3", self.say("/session-config"))

    def test_arguments_are_the_first_line_only(self):
        self.assertEqual(session_config.parse("/session-config mode auto\nmy comment here"), ["mode", "auto"])
        bridge, log = self.tool("aimost")
        os.environ["AIA_AIMOST"] = bridge
        out = self.say("/session-config mode auto\nchange it back later, please")
        self.assertIn("mode: ", out)
        self.assertIn("inbox mode probe auto", self.read(log))

    def test_extra_words_on_the_line_are_named_not_silent(self):
        bridge, log = self.tool("aimost")
        os.environ["AIA_AIMOST"] = bridge
        out = self.say("/session-config mode auto because it was cli")
        self.assertIn("inbox mode probe auto", self.read(log))
        self.assertIn("ignored: because it was cli", out)

    def test_background_session_not_set_to_cli(self):
        bridge, log = self.tool("aimost")
        os.environ["AIA_AIMOST"] = bridge
        os.environ["CLAUDE_CODE_SESSION_ATTENDED"] = "0"
        try:
            out = self.say("/session-config mode cli")
        finally:
            os.environ.pop("CLAUDE_CODE_SESSION_ATTENDED")
        self.assertIn("refused", out)
        self.assertNotIn("inbox mode probe cli", self.read(log))

    def test_mode_without_bridge(self):
        self.assertIn("bridge is not installed", self.say("/session-config mode chat"))

    def test_unnamed_session(self):
        out = session_config.handle({"session_id": "nobody", "prompt": "/session-config compact off"})
        self.assertIn("/rename", out)
        bridge, log = self.tool("aimost")
        os.environ["AIA_AIMOST"] = bridge
        out = session_config.handle({"session_id": "nobody", "prompt": "/session-config mode cli"})
        self.assertIn("/rename", out)
        self.assertFalse(os.path.exists(log))

    def test_pin_default_and_off(self):
        repo = os.path.realpath(os.path.join(self.tmp, "repo"))
        os.makedirs(repo)
        subprocess.run(["git", "init", "-q", repo], check=True)
        out = self.say("/session-config pin", cwd=repo)
        self.assertIn("home pinned: " + os.path.join(repo, ".work", "probe"), out)
        self.assertEqual(home.home_of(config.load(), SID), os.path.join(repo, ".work", "probe"))
        self.assertIn("pin removed", self.say("/session-config pin off"))
        self.assertIsNone(home.home_of(config.load(), SID))
        self.assertTrue(os.path.isdir(os.path.join(repo, ".work", "probe")))

    def test_project_pins_its_own_way(self):
        self.config({"session_config": {"pin_handled_by": "/session-config pin temp/<name> (the project's command)"}})
        out = self.say("/session-config pin")
        self.assertIn("pinned its own way: /session-config pin temp/<name>", out)
        self.assertIsNone(home.home_of(config.load(), SID))
        self.assertIn("pinned its own way", self.say("/session-config pin off"))

    def test_pin_outside_git_explains(self):
        self.assertIn("not in a git repository", self.say("/session-config pin"))

    def test_compact_marks_aia_idle(self):
        self.assertIn("probe: off", self.say("/session-config compact off"))
        self.assertEqual(idle._load("marks.json"), {"probe": "off"})
        self.assertIn("idle compaction: off (mark)", self.say("/session-config"))
        self.say("/session-config compact default")
        self.assertEqual(idle._load("marks.json"), {})

    def test_compact_through_the_configured_tool(self):
        tool, log = self.tool("agents-compact")
        self.config({"session_config": {"compact_tool": tool}})
        self.say("/session-config compact force")
        self.say("/session-config compact default")
        self.assertEqual(self.read(log).splitlines(), ["set probe force", "unset probe"])
        self.assertIn("idle compaction: force (mark)", self.say("/session-config"))
        self.assertEqual(idle._load("marks.json"), {})

    def test_bad_values(self):
        self.assertIn("off, remind, force or default", self.say("/session-config compact sometimes"))
        self.assertIn("unknown 'colour'", self.say("/session-config colour red"))

    def test_hook_emits_context_only_for_the_command(self):
        def hook(prompt):
            out = io.StringIO()
            old = sys.stdin
            sys.stdin = io.StringIO(json.dumps({"session_id": SID, "prompt": prompt, "cwd": self.project,
                                                "hook_event_name": "UserPromptSubmit"}))
            try:
                with redirect_stdout(out):
                    rc = hooks.main(["prompt"])
            finally:
                sys.stdin = old
            return rc, out.getvalue()
        rc, out = hook("/session-config")
        ctx = json.loads(out)["hookSpecificOutput"]
        self.assertEqual((rc, ctx["hookEventName"]), (0, "UserPromptSubmit"))
        self.assertIn("name: probe", ctx["additionalContext"])
        self.assertEqual(hook("just a question"), (0, ""))


if __name__ == "__main__":
    unittest.main()
