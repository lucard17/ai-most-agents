"""bin/claude-deepseek: the per-agent settings it resolves (`--aia-show`: what would run, never the key)."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest

LAUNCHER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin", "claude-deepseek")


class Show(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aia-ds-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.keys = os.path.join(self.tmp, "keys.env")
        with open(self.keys, "w") as f:
            f.write('# keys\nexport MAIN_KEY="sk-main-secret"\nOTHER_KEY=sk-other-secret # note\n')
        os.makedirs(os.path.join(self.tmp, "ai-most-agents"))

    def config(self, c):
        with open(os.path.join(self.tmp, "ai-most-agents", "config.json"), "w") as f:
            json.dump(c, f)

    def show(self, *args, env=None):
        e = {k: v for k, v in os.environ.items() if not k.startswith(("DEEPSEEK_", "AIMOST_ROLE"))}
        e.update(XDG_CONFIG_HOME=self.tmp, HOME=self.tmp, **(env or {}))
        p = subprocess.run([LAUNCHER, "--aia-show"] + list(args), capture_output=True, text=True, env=e)
        return p.returncode, p.stdout.strip(), p.stderr

    def test_the_default_comes_from_the_deepseek_object(self):
        self.config({"deepseek": {"key_file": self.keys, "key_var": "MAIN_KEY"}})
        rc, out, _ = self.show("-n", "alice")
        self.assertEqual(rc, 0)
        self.assertIn("agent=alice model=deepseek-flash subagent=deepseek-flash", out)
        self.assertIn("key=found(%s:MAIN_KEY)" % self.keys, out)
        self.assertNotIn("secret", out)

    def test_an_agent_overrides_model_and_key_source(self):
        self.config({"deepseek": {"key_file": self.keys, "key_var": "MAIN_KEY"},
                     "agents": {"bob": {"deepseek": {"model": "deepseek-v4-pro", "key_var": "OTHER_KEY"}}}})
        _, out, _ = self.show("-n", "bob")
        self.assertIn("model=deepseek-v4-pro", out)
        self.assertIn("OTHER_KEY", out)
        _, other, _ = self.show("-n", "alice")           # another agent keeps the default
        self.assertIn("model=deepseek-flash", other)
        self.assertIn("MAIN_KEY", other)

    def test_the_environment_wins_and_a_missing_key_is_said(self):
        self.config({"deepseek": {"model": "deepseek-v4-pro"}})
        _, out, _ = self.show("-n", "alice")
        self.assertIn("key=missing", out)
        _, out, _ = self.show("-n", "alice", env={"DEEPSEEK_API_KEY": "x", "DEEPSEEK_MODEL": "deepseek-flash"})
        self.assertIn("key=found(env)", out)
        self.assertIn("model=deepseek-flash", out)
        self.assertNotIn("model=deepseek-v4-pro", out)

    def test_one_key_per_agent_by_name(self):
        with open(self.keys, "a") as f:
            f.write("DEEPSEEK_KEY_CHAT_STEWARD=sk-cs\n")
        self.config({"deepseek": {"key_file": self.keys, "key_var_template": "DEEPSEEK_KEY_{AGENT}"}})
        _, out, _ = self.show("-n", "chat-steward")
        self.assertIn("key=found(%s:DEEPSEEK_KEY_CHAT_STEWARD)" % self.keys, out)
        _, other, _ = self.show("-n", "someone-else")      # no key of its own, no default: none
        self.assertIn("key=missing", other)

    def test_a_key_in_a_named_environment_variable(self):
        self.config({"agents": {"carol": {"deepseek": {"key_env": "CAROL_KEY"}}}})
        _, out, _ = self.show("-n", "carol", env={"CAROL_KEY": "sk-x"})
        self.assertIn("key=found(env)", out)


class Bypass(unittest.TestCase):
    """The sessions the launcher replaces ran in bypass mode: it keeps that, once, unless a mode is given or it is turned off."""

    def run_with(self, args, extra_env=None):
        tmp = tempfile.mkdtemp(prefix="aia-ds-")
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        os.makedirs(os.path.join(tmp, "b"))
        stub = os.path.join(tmp, "b", "claude-capped")
        with open(stub, "w") as f:
            f.write('#!/bin/sh\necho "ARGS: $*"\n')
        os.chmod(stub, 0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith("DEEPSEEK_")}
        env.update(PATH=os.path.join(tmp, "b") + ":" + env["PATH"], DEEPSEEK_API_KEY="k", HOME=tmp, XDG_CONFIG_HOME=tmp, **(extra_env or {}))
        return subprocess.run([LAUNCHER] + args, capture_output=True, text=True, env=env).stdout.strip()

    def test_bypass_is_added_once(self):
        self.assertEqual(self.run_with(["-n", "x"]), "ARGS: --dangerously-skip-permissions -n x")
        self.assertEqual(self.run_with(["--dangerously-skip-permissions", "-n", "x"]), "ARGS: --dangerously-skip-permissions -n x")

    def test_a_given_mode_or_the_switch_keeps_it_out(self):
        self.assertEqual(self.run_with(["--permission-mode", "plan"]), "ARGS: --permission-mode plan")
        self.assertEqual(self.run_with(["-n", "x"], {"DEEPSEEK_NO_BYPASS": "1"}), "ARGS: -n x")

    def test_a_go_endpoint_gets_a_session_header_and_others_do_not(self):
        stub_env = 'echo "H: ${ANTHROPIC_CUSTOM_HEADERS:-none}"\n'
        def run(base):
            tmp = tempfile.mkdtemp(prefix="aia-ds-")
            self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
            os.makedirs(os.path.join(tmp, "b"))
            stub = os.path.join(tmp, "b", "claude-capped")
            with open(stub, "w") as f:
                f.write("#!/bin/sh\n" + stub_env)
            os.chmod(stub, 0o755)
            env = {k: v for k, v in os.environ.items() if not k.startswith(("DEEPSEEK_", "ANTHROPIC_"))}
            env.update(PATH=os.path.join(tmp, "b") + ":" + env["PATH"], DEEPSEEK_API_KEY="k", DEEPSEEK_BASE_URL=base, HOME=tmp, XDG_CONFIG_HOME=tmp)
            return subprocess.run([LAUNCHER, "-n", "alice"], capture_output=True, text=True, env=env).stdout.strip()
        self.assertRegex(run("https://opencode.ai/inference/go/anthropic"), r"^H: x-opencode-session: alice-[0-9a-f-]{36}$")
        self.assertEqual(run("https://api.deepseek.com/anthropic"), "H: none")


if __name__ == "__main__":
    unittest.main()
