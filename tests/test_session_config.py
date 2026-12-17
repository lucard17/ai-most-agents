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
        self.recipe_for("probe")
        self._cwd = os.getcwd()

    def recipe_for(self, name, sid=SID):
        from aia import recipe
        recipe._write({"name": name, "session_id": sid, "cwd": self.project, "agent": None,
                       "kind": "interactive", "args": [], "user_set": []})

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
        out = self.say("/ai-most-agents:session-config compact off")
        self.assertIn("idle compaction: off (session)", out)
        self.assertEqual(idle._load("marks.json"), {})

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

    def test_compact_writes_ping_mode_in_the_recipe(self):
        from aia import session_settings
        self.assertIn("idle compaction: off (session)", self.say("/session-config compact off"))
        self.assertEqual(session_settings.of("probe")["ping"], {"mode": "off"})
        self.assertEqual(idle._load("marks.json"), {})
        self.assertIn("idle compaction: off (session)", self.say("/session-config"))
        self.assertIn("idle compaction: remind (default)", self.say("/session-config compact default"))
        self.assertNotIn("ping", session_settings.of("probe"))

    def test_compact_default_and_mode_set_clear_an_old_mark(self):
        from aia import session_settings
        idle._save("marks.json", {"probe": "off"})
        self.assertIn("idle compaction: off (mark)", self.say("/session-config"))
        out = self.say("/session-config compact default")
        self.assertIn("idle compaction: remind (default)", out)
        self.assertEqual(idle._load("marks.json"), {})
        self.assertNotIn("ping", session_settings.of("probe"))
        idle._save("marks.json", {"probe": "off"})
        self.assertIn("idle compaction: force (session)", self.say("/session-config compact force"))
        self.assertEqual(idle._load("marks.json"), {})
        idle._save("marks.json", {"probe": "off"})
        self.assertIn("idle compaction: remind (default)", self.say("/session-config ping default"))
        self.assertEqual(idle._load("marks.json"), {})

    def test_compact_tool_is_ignored(self):
        from aia import session_settings
        tool, log = self.tool("agents-compact")
        self.config({"session_config": {"compact_tool": tool}})
        self.assertIn("idle compaction: force (session)", self.say("/session-config compact force"))
        self.assertIn("idle compaction: remind (default)", self.say("/session-config compact default"))
        self.assertFalse(os.path.exists(log))
        self.assertEqual(idle._load("marks.json"), {})
        self.assertNotIn("ping", session_settings.of("probe"))

    def test_window_writes_the_recipe_and_no_recipe_explains(self):
        from aia import recipe, session_settings
        self.assertIn("context window: 1000000 (from session)", self.say("/session-config window 1000000"))
        self.assertEqual(session_settings.of("probe")["window"], 1000000)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "state", "window", SID)))
        recipe.remove("probe")
        self.assertIn("no recipe", self.say("/session-config window 500000"))
        self.assertEqual(session_settings.of("probe"), {})
        out = session_config.handle({"session_id": "22222222-2222-3333-4444-555555555555",
                                     "prompt": "/session-config window 500000", "cwd": self.project})
        self.assertIn("/rename", out)

    def test_tiers_set_show_and_default(self):
        from aia import session_settings
        self.config({"context": {"tiers": [["probe*", 20, 35, 50]]}})
        self.assertIn("context thresholds: 20/35/50 %", self.say("/session-config"))
        out = self.say("/session-config tiers 10 20 30")
        self.assertIn("context thresholds: 10/20/30 % (session)", out)
        self.assertEqual(session_settings.of("probe")["tiers"], [10, 20, 30])
        self.assertIn("context thresholds: 10/20/30 % (session)", self.say("/session-config"))
        out = self.say("/session-config tiers default")
        self.assertIn("context thresholds: 20/35/50 %", out)
        self.assertNotIn("tiers", session_settings.of("probe"))

    def test_tiers_invalid_says_range_and_current(self):
        from aia import session_settings
        self.say("/session-config tiers 10 20 30")
        for bad in ("tiers 30 20 10", "tiers 0 10 20", "tiers 10 20 101", "tiers 10 20", "tiers a b c"):
            out = self.say("/session-config " + bad)
            self.assertIn("1 to 100", out, bad)
            self.assertIn("10/20/30", out, bad)
            self.assertEqual(session_settings.of("probe")["tiers"], [10, 20, 30], bad)

    def test_ping_mode_and_keys(self):
        from aia import session_settings
        self.assertIn("mode=remind", self.say("/session-config ping"))
        out = self.say("/session-config ping off")
        self.assertIn("idle compaction: off (session)", out)
        self.assertEqual(session_settings.of("probe")["ping"], {"mode": "off"})
        out = self.say("/session-config ping pct 60")
        self.assertIn("pct=60 (session)", out)
        self.assertEqual(session_settings.of("probe")["ping"], {"mode": "off", "pct": 60})
        out = self.say("/session-config ping")
        self.assertIn("pct=60 (session)", out)
        self.assertIn("mode=off (session)", out)
        show = self.say("/session-config")
        self.assertIn("idle compaction: off (session)", show)
        self.assertIn("ping:", show)
        self.assertIn("pct=60", show)
        self.say("/session-config ping default")
        self.assertEqual(session_settings.of("probe")["ping"], {"pct": 60})
        self.say("/session-config ping pct default")
        self.assertNotIn("ping", session_settings.of("probe"))
        for k, v in (("tokens", 0), ("lead", 300), ("growth", 1000), ("period", 120)):
            self.say("/session-config ping %s %d" % (k, v))
            self.assertEqual(session_settings.of("probe")["ping"][k], v)
        self.assertIn("period=120 (session)", self.say("/session-config ping"))
        self.say("/session-config ping force")
        self.assertIn("idle compaction: force (session)", self.say("/session-config"))

    def test_ping_invalid_values_say_range_and_keep_current(self):
        from aia import session_settings
        self.say("/session-config ping pct 60")
        for bad, text in (("ping pct 0", "1 to 100"), ("ping pct 101", "1 to 100"),
                          ("ping tokens -1", "0 to 10000000"), ("ping lead 86401", "0 to 86400"),
                          ("ping growth x", "0 to 10000000"), ("ping period 86401", "0 to 86400"),
                          ("ping sometimes", "off, remind, force"), ("ping colour 1", "pct")):
            out = self.say("/session-config " + bad)
            self.assertIn(text, out, bad)
            self.assertIn("pct=60 (session)", out, bad)
            self.assertEqual(session_settings.of("probe")["ping"], {"pct": 60}, bad)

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
