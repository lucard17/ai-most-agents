"""Where the bridge comes from (deliver.aimost): deliver, tell_person; and what left with the playbooks (the stub)."""

from __future__ import annotations

import io
import json
import os
import stat
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated, SID

from aia import cli, config, deliver, hooks, restart

MOVED = ("aia playbook moved to ai-playbooks: install the ai-playbooks plugin and use `aipb playbook …` "
         "(github.com/lucard17/ai-playbooks)")


class Bridge(Isolated):
    def fake_aimost(self, code=0):
        path = os.path.join(self.tmp, "aimost")
        with open(path, "w") as f:
            f.write("#!/bin/sh\necho \"$@\" >> %s/aimost.calls\nexit %d\n" % (self.tmp, code))
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
        os.environ["AIA_AIMOST"] = path

    def calls(self):
        p = os.path.join(self.tmp, "aimost.calls")
        return open(p).read().splitlines() if os.path.exists(p) else []

    def test_deliver_puts_into_the_inbox_through_the_bridge(self):
        self.fake_aimost()
        got = deliver.deliver(config.load(), {"name": "devops"}, "hi", lambda *a: None)
        self.assertEqual(got, "aimost")
        self.assertEqual(self.calls(), ["inbox put devops hi --from aia --kind message"])

    def test_deliver_without_use_bridge_never_calls_it(self):
        self.fake_aimost()
        deliver.deliver(config.load(), {"name": "devops", "kind": "background", "status": "busy"}, "hi",
                        lambda *a: None, use_bridge=False)
        self.assertEqual(self.calls(), [])

    def test_tell_person_posts_to_the_dm_once_per_session(self):
        self.fake_aimost()
        restart.tell_person(config.load(), "devops", "s1", "refused")
        restart.tell_person(config.load(), "devops", "s1", "refused")
        self.assertEqual(self.calls(), ["post --channel dm aia: session devops was not resumed. refused"])

    def test_tell_person_without_a_bridge_posts_nothing_and_keeps_the_entry(self):
        restart.tell_person(config.load(), "devops", "s2", "refused")  # AIA_AIMOST=-
        entry = os.path.join(restart._refused_dir(), "s2.json")
        self.assertTrue(os.path.exists(entry))
        self.assertFalse(os.path.exists(os.path.join(restart._refused_dir(), "s2.told")))

    def test_tell_person_ignores_an_old_playbook_bridge_key(self):
        self.fake_aimost()
        self.config({"playbook": {"bridge": False}}, user=True)
        restart.tell_person(config.load(), "devops", "s3", "refused")
        self.assertEqual(len(self.calls()), 1)


class Moved(Isolated):
    def run_cli(self, *argv):
        err = io.StringIO()
        with redirect_stderr(err), redirect_stdout(io.StringIO()):
            code = cli.main(list(argv))
        return code, err.getvalue()

    def test_playbook_and_plan_print_one_line_and_exit_3(self):
        for word in ("playbook", "plan"):
            code, err = self.run_cli(word, "ls")
            self.assertEqual(code, 3)
            self.assertEqual(err, MOVED + "\n")

    def test_an_old_playbook_config_key_is_ignored(self):
        self.config({"playbook": {"people": ["x"]}, "plan": {"bridge": False}}, user=True)
        cfg = config.load()
        self.assertEqual(cfg["_root"], self.project)

    def prompt_hook(self, text):
        old, out = sys.stdin, io.StringIO()
        sys.stdin = io.StringIO(json.dumps({"session_id": SID, "prompt": text, "cwd": self.project}))
        try:
            with redirect_stdout(out):
                hooks.main(["prompt"])
        finally:
            sys.stdin = old
        return out.getvalue()

    def test_the_prompt_hook_does_not_react_to_playbook_prompts(self):
        for text in ("/playbook agree x", "/agree x", "/playbook autorun x"):
            self.assertEqual(self.prompt_hook(text), "")


if __name__ == "__main__":
    unittest.main()
