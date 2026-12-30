"""The engine's hooks in Codex's hooks.json: install, remove, status, check and trust."""

from __future__ import annotations

import contextlib
import glob
import io
import json
import os
import shutil
import tempfile
import unittest

from aia import cli, codex_hooks


class CodexHooks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self._saved = {k: os.environ.get(k) for k in
                       ("CODEX_HOME", "AIA_CODEX_CONFIG", "AIA_CODEX_HOOKS", "AIA_CODEX_HOOK_BIN")}
        os.environ["CODEX_HOME"] = self.tmp
        os.environ["AIA_CODEX_HOOK_BIN"] = "/opt/aia/bin/aia"
        for k in ("AIA_CODEX_CONFIG", "AIA_CODEX_HOOKS"):
            os.environ.pop(k, None)
        self.hooks = os.path.join(self.tmp, "hooks.json")
        self.cfg = os.path.join(self.tmp, "config.toml")

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def read_text(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def doc(self):
        return json.loads(self.read_text(self.hooks))

    def backups(self):
        return sorted(glob.glob(self.hooks + ".aia-*.bak"))

    def call(self, fn):
        log = []
        rc = fn(log.append)
        return rc, "\n".join(log)

    def bridge_group(self, event):
        return {"hooks": [{"type": "command", "command": "/bridge/codex/aimost-hook inbox --harness codex",
                           "timeout": 30, "statusMessage": "aimost: inbox"}]}

    def owner_group(self, event):
        return {"hooks": [{"type": "command", "command": "/owner/check.sh", "timeout": 5}]}

    def test_install_writes_both_groups_and_is_idempotent(self):
        rc, out = self.call(codex_hooks.install)
        self.assertEqual(rc, 0, out)
        self.assertIn("trust them in Codex", out)
        d = self.doc()
        self.assertEqual(list(d["hooks"]), ["Stop", "PostToolUse", "PreToolUse", "UserPromptSubmit", "SessionStart"])
        stop = d["hooks"]["Stop"][0]["hooks"][0]
        self.assertEqual(stop, {"type": "command", "command": "/opt/aia/bin/aia hook stop", "timeout": 30,
                                "statusMessage": "aia: self-compact"})
        post = d["hooks"]["PostToolUse"][0]
        self.assertEqual(post["matcher"], ".*")
        self.assertEqual(post["hooks"][0], {"type": "command", "command": "/opt/aia/bin/aia hook budget",
                                            "timeout": 10, "statusMessage": "aia: context budget"})
        pre = d["hooks"]["PreToolUse"][0]
        self.assertEqual(pre["matcher"], "^Bash$")
        self.assertEqual(pre["hooks"][0], {"type": "command", "command": "/opt/aia/bin/aia hook bash-lint",
                                          "timeout": 10, "statusMessage": "aia: bash-lint"})
        prompt = d["hooks"]["UserPromptSubmit"][0]["hooks"][0]
        self.assertEqual(prompt, {"type": "command", "command": "/opt/aia/bin/aia hook prompt",
                                  "timeout": 10, "statusMessage": "aia: reply-shape"})
        start = d["hooks"]["SessionStart"][0]
        self.assertEqual(start["matcher"], "^(startup|resume|clear|compact|fork)$")
        self.assertEqual(start["hooks"][0], {"type": "command", "command": "/opt/aia/bin/aia hook role",
                                             "timeout": 10, "statusMessage": "aia: role",
                                             "additionalContextLimit": 0})
        self.assertEqual(self.backups(), [])
        before = self.read_text(self.hooks)
        rc, out = self.call(codex_hooks.install)
        self.assertEqual(rc, 0)
        self.assertIn("nothing written", out)
        self.assertEqual(self.read_text(self.hooks), before)
        self.assertEqual(self.backups(), [])

    def test_existing_groups_stay_before_the_engine_groups(self):
        bridge_pre = {"matcher": "^Bash$", "hooks": [
            {"type": "command", "command": "/bridge/codex/aimost-hook confirm-guard --harness codex",
             "timeout": 30, "statusMessage": "aimost: confirmation guard"}]}
        doc = {"hooks": {"Stop": [self.bridge_group("Stop")],
                         "PostToolUse": [self.bridge_group("PostToolUse")],
                         "PreToolUse": [bridge_pre],
                         "UserPromptSubmit": [self.bridge_group("UserPromptSubmit")]}}
        self.write(self.hooks, json.dumps(doc))
        rc, out = self.call(codex_hooks.install)
        self.assertEqual(rc, 0, out)
        d = self.doc()
        for ev in ("Stop", "PostToolUse", "PreToolUse", "UserPromptSubmit"):
            self.assertEqual(d["hooks"][ev][0], doc["hooks"][ev][0], ev)
            self.assertTrue(codex_hooks.is_ours(d["hooks"][ev][1]["hooks"][0], ev), ev)
        self.assertTrue(codex_hooks.is_ours(d["hooks"]["SessionStart"][0]["hooks"][0], "SessionStart"))
        self.assertEqual(len(self.backups()), 1)
        self.assertEqual(json.loads(self.read_text(self.backups()[0])), doc)
        # trust keys are the positions after the existing groups (SessionStart was new: its group is 0)
        self.write(self.cfg, ''.join('[hooks.state."%s:%s:%d:0"]\ntrusted_hash = "h%d"\n'
                                     % (self.hooks, ev, gi, i) for i, (ev, gi) in enumerate(
                                         (("stop", 1), ("post_tool_use", 1), ("pre_tool_use", 1),
                                          ("user_prompt_submit", 1), ("session_start", 0)))))
        rc, out = self.call(codex_hooks.check)
        self.assertEqual(rc, 0, out)
        self.assertIn("trusted (5 of 5)", out)

    def test_stale_engine_group_is_rewritten_in_place(self):
        stale = {"hooks": [{"type": "command", "command": "/opt/aia/bin/aia hook stop", "timeout": 99,
                            "statusMessage": "old"}]}
        doc = {"hooks": {"Stop": [self.bridge_group("Stop"), stale, self.owner_group("Stop")]}}
        self.write(self.hooks, json.dumps(doc))
        rc, out = self.call(codex_hooks.install)
        self.assertEqual(rc, 0, out)
        d = self.doc()
        self.assertEqual(len(d["hooks"]["Stop"]), 3)
        self.assertTrue(codex_hooks.is_ours(d["hooks"]["Stop"][1]["hooks"][0], "Stop"))
        self.assertEqual(d["hooks"]["Stop"][1]["hooks"][0]["timeout"], 30)
        self.assertEqual(d["hooks"]["Stop"][2], doc["hooks"]["Stop"][2])
        self.assertNotIn("shifted", out)
        self.assertEqual(len(self.backups()), 1)

    def test_invalid_json_is_refused_without_writing(self):
        self.write(self.hooks, "{not json")
        rc, out = self.call(codex_hooks.install)
        self.assertEqual(rc, 1)
        self.assertIn("not valid JSON", out)
        self.assertEqual(self.read_text(self.hooks), "{not json")
        self.assertEqual(self.backups(), [])
        self.write(self.hooks, "[]")
        rc, out = self.call(codex_hooks.install)
        self.assertEqual(rc, 1)
        self.assertIn("not a hooks file", out)
        self.assertEqual(self.read_text(self.hooks), "[]")

    def test_remove_drops_only_the_engine_handlers(self):
        orig = {"hooks": {"Stop": [self.bridge_group("Stop")],
                          "PostToolUse": [self.bridge_group("PostToolUse")]}}
        self.write(self.hooks, json.dumps(orig))
        self.assertEqual(self.call(codex_hooks.install)[0], 0)
        rc, out = self.call(codex_hooks.remove)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.doc(), orig)
        self.assertEqual(len(self.backups()), 2)
        rc, out = self.call(codex_hooks.remove)
        self.assertEqual(rc, 0)
        self.assertIn("nothing written", out)

    def test_remove_names_groups_that_move_up(self):
        doc = {"hooks": {"Stop": [codex_hooks.block()["Stop"][0], self.owner_group("Stop")]}}
        self.write(self.hooks, json.dumps(doc))
        rc, out = self.call(codex_hooks.remove)
        self.assertEqual(rc, 0, out)
        self.assertIn("Stop group 2 → 1", out)
        self.assertEqual(self.doc(), {"hooks": {"Stop": [self.owner_group("Stop")]}})

    def test_remove_keeps_the_rest_of_a_mixed_group(self):
        mixed = {"hooks": [self.owner_group("Stop")["hooks"][0],
                           codex_hooks.block()["Stop"][0]["hooks"][0]]}
        self.write(self.hooks, json.dumps({"hooks": {"Stop": [mixed]}}))
        rc, out = self.call(codex_hooks.remove)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.doc()["hooks"]["Stop"], [self.owner_group("Stop")])

    def test_trust_is_read_from_codex_config_state(self):
        self.assertEqual(self.call(codex_hooks.install)[0], 0)
        rc, out = self.call(codex_hooks.check)
        self.assertEqual(rc, 1)
        self.assertIn("5 of 5 engine handlers are not trusted", out)
        self.write(self.cfg, ''.join('[hooks.state."%s:%s:0:0"]\ntrusted_hash = "h%d"\n'
                                     % (self.hooks, ev, i) for i, ev in enumerate(
                                         ("stop", "post_tool_use", "pre_tool_use", "user_prompt_submit",
                                          "session_start"))))
        rc, out = self.call(codex_hooks.check)
        self.assertEqual(rc, 0, out)
        self.assertIn("trusted (5 of 5)", out)
        rc, out = self.call(codex_hooks.status)
        self.assertEqual(rc, 0)
        for ev in ("SessionStart", "Stop", "PostToolUse", "PreToolUse", "UserPromptSubmit"):
            self.assertIn(ev, out)
            self.assertIn("current", out)
        self.assertIn("5 of 5 trusted", out)
        # no hash — not trusted
        self.write(self.cfg, '[hooks.state."%s:stop:0:0"]\ntrusted_hash = "h1"\n' % self.hooks)
        rc, out = self.call(codex_hooks.check)
        self.assertEqual(rc, 1)
        self.assertIn("4 of 5 engine handlers are not trusted", out)
        # only trust state in config is not inline hooks
        self.assertFalse(codex_hooks.inline_hooks())

    def test_inline_hooks_in_config_toml_refuse_and_print_the_block(self):
        self.write(self.cfg, "[[hooks.Stop]]\n")
        rc, out = self.call(codex_hooks.install)
        self.assertEqual(rc, 1)
        self.assertIn("inline", out)
        self.assertIn("[[hooks.Stop.hooks]]", out)
        self.assertIn('command = "/opt/aia/bin/aia hook stop"', out)
        self.assertFalse(os.path.exists(self.hooks))
        rc, out = self.call(codex_hooks.check)
        self.assertEqual(rc, 1)
        self.assertIn("inline", out)

    def test_cli_wiring(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["codex-hooks", "status"])
        self.assertEqual(rc, 0)
        self.assertIn("hooks file:", buf.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["codex-hooks", "bogus"]), 2)


if __name__ == "__main__":
    unittest.main()
