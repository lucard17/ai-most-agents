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


class Minimax(unittest.TestCase):
    """`claude-minimax` is the same launcher called by another name: its preset is the "minimax" object, MINIMAX_* win."""

    LAUNCHER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin", "claude-minimax")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aia-mm-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.keys = os.path.join(self.tmp, "key.env")
        with open(self.keys, "w") as f:
            f.write('MINIMAX_SUB_KEY="sk-mm-secret"\n')
        os.makedirs(os.path.join(self.tmp, "ai-most-agents"))

    def config(self, c):
        with open(os.path.join(self.tmp, "ai-most-agents", "config.json"), "w") as f:
            json.dump(c, f)

    def env(self, **extra):
        e = {k: v for k, v in os.environ.items() if not k.startswith(("DEEPSEEK_", "MINIMAX_", "AIMOST_ROLE"))}
        e.update(XDG_CONFIG_HOME=self.tmp, HOME=self.tmp, **extra)
        return e

    def show(self, *args, **extra_env):
        p = subprocess.run([self.LAUNCHER, "--aia-show"] + list(args), capture_output=True, text=True, env=self.env(**extra_env))
        return p.returncode, p.stdout.strip(), p.stderr

    def test_the_minimax_object_is_its_preset(self):
        self.config({"minimax": {"key_file": self.keys, "key_var": "MINIMAX_SUB_KEY", "window": 400000}})
        rc, out, _ = self.show("-n", "alice")
        self.assertEqual(rc, 0)
        self.assertIn("model=DeepSeek-Flash subagent=DeepSeek-Flash base=https://api.minimax.io/anthropic window=400000", out)
        self.assertIn("key=found(%s:MINIMAX_SUB_KEY)" % self.keys, out)
        self.assertNotIn("secret", out)

    def test_aia_key_prints_the_key_for_the_builders_api_key_helper(self):
        self.config({"minimax": {"key_file": self.keys, "key_var": "MINIMAX_SUB_KEY", "window": 400000}})
        p = subprocess.run([self.LAUNCHER, "--aia-key"], capture_output=True, text=True, env=self.env())
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "sk-mm-secret\n", ""))

    def test_an_agent_overrides_and_the_environment_wins(self):
        self.config({"minimax": {"key_file": self.keys, "key_var": "MINIMAX_SUB_KEY", "window": 400000},
                     "agents": {"bob": {"minimax": {"model": "MiniMax-M3.1-Flash", "subagent_model": "MiniMax-M3.1-Flash",
                                                    "window": 1000000}}}})
        _, out, _ = self.show("-n", "bob")
        self.assertIn("model=MiniMax-M3.1-Flash subagent=MiniMax-M3.1-Flash", out)
        self.assertIn("window=1000000", out)
        _, out, _ = self.show("-n", "alice", MINIMAX_API_KEY="k", MINIMAX_MODEL="MiniMax-M4", MINIMAX_WINDOW="1000000")
        self.assertIn("model=MiniMax-M4", out)
        self.assertIn("window=1000000", out)
        self.assertIn("key=found(env)", out)

    def test_the_launch_exports_the_endpoint_model_and_window(self):
        self.config({"minimax": {"key_file": self.keys, "key_var": "MINIMAX_SUB_KEY", "window": 400000}})
        os.makedirs(os.path.join(self.tmp, "b"))
        stub = os.path.join(self.tmp, "b", "claude-capped")
        with open(stub, "w") as f:
            f.write('#!/bin/sh\necho "B=${ANTHROPIC_BASE_URL} M=${ANTHROPIC_MODEL} H=${ANTHROPIC_DEFAULT_HAIKU_MODEL} '
                    'W=${CLAUDE_CODE_MAX_CONTEXT_TOKENS} T=${ANTHROPIC_AUTH_TOKEN:+yes} L=${AIA_LAUNCHER} A: $*"\n')
        os.chmod(stub, 0o755)
        e = self.env(PATH=os.path.join(self.tmp, "b") + ":" + os.environ["PATH"])
        out = subprocess.run([self.LAUNCHER, "-n", "alice"], capture_output=True, text=True, env=e).stdout.strip()
        self.assertEqual(out, "B=https://api.minimax.io/anthropic M=DeepSeek-Flash H=DeepSeek-Flash W=400000 T=yes "
                              "L=claude-minimax A: --dangerously-skip-permissions -n alice")
        e["MINIMAX_NO_BYPASS"] = "1"
        out = subprocess.run([self.LAUNCHER, "-n", "alice"], capture_output=True, text=True, env=e).stdout.strip()
        self.assertTrue(out.endswith("A: -n alice"))


class MoreProviders(unittest.TestCase):
    """A provider is the symlink name: a second subscription names only its key (`"preset"` inherits the family)."""

    LAUNCHER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin", "claude-compat")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aia-mp-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.keys = os.path.join(self.tmp, "key.env")
        with open(self.keys, "w") as f:
            f.write('MINIMAX_SUB_KEY="sk-mm-a"\nMINIMAX_SUB_KEY_B=sk-mm-b\n')
        os.makedirs(os.path.join(self.tmp, "ai-most-agents"))
        self.config({"minimax": {"key_file": self.keys, "key_var": "MINIMAX_SUB_KEY", "base_url": "https://api.minimax.io/anthropic",
                                 "model": "DeepSeek-Flash", "subagent_model": "DeepSeek-Flash", "window": 400000},
                     "minimax-b": {"preset": "minimax", "key_var": "MINIMAX_SUB_KEY_B"},
                     "acme": {"key_file": self.keys, "key_var": "ACME_KEY", "base_url": "https://acme.example/anthropic", "model": "acme-1"},
                     "agents": {"bob": {"minimax-b": {"key_var": "MINIMAX_SUB_KEY"}}}})
        for n in ("claude-minimax-b", "claude-acme"):
            os.symlink(self.LAUNCHER, os.path.join(self.tmp, n))

    def config(self, c):
        with open(os.path.join(self.tmp, "ai-most-agents", "config.json"), "w") as f:
            json.dump(c, f)

    def env(self, **extra):
        e = {k: v for k, v in os.environ.items() if not k.startswith(("MINIMAX_", "ACME_", "AIMOST_ROLE"))}
        e.update(XDG_CONFIG_HOME=self.tmp, HOME=self.tmp, **extra)
        return e

    def show(self, provider, *args, **extra_env):
        p = subprocess.run([os.path.join(self.tmp, provider), "--aia-show"] + list(args), capture_output=True, text=True, env=self.env(**extra_env))
        return p.returncode, p.stdout.strip(), p.stderr

    def test_any_name_is_a_provider_and_the_preset_inherits_the_family_object(self):
        rc, out, _ = self.show("claude-minimax-b", "-n", "alice")
        self.assertEqual(rc, 0)
        self.assertIn("provider=minimax-b preset=minimax agent=alice model=DeepSeek-Flash subagent=DeepSeek-Flash "
                      "base=https://api.minimax.io/anthropic window=400000", out)
        self.assertIn("key=found(%s:MINIMAX_SUB_KEY_B)" % self.keys, out)
        self.assertNotIn("sk-mm", out)
        _, out, _ = self.show("claude-minimax-b", "-n", "bob")            # per-agent override of this provider
        self.assertIn("key=found(%s:MINIMAX_SUB_KEY)" % self.keys, out)
        _, out, _ = self.show("claude-minimax-b", "-n", "alice", MINIMAX_B_MODEL="MiniMax-M4", MINIMAX_B_WINDOW="1000000")
        self.assertIn("model=MiniMax-M4", out)
        self.assertIn("window=1000000", out)

    def test_a_provider_of_no_known_family_names_its_address_and_model(self):
        _, out, _ = self.show("claude-acme", "-n", "alice")
        self.assertIn("provider=acme preset=acme agent=alice model=acme-1 subagent=acme-1 base=https://acme.example/anthropic", out)
        self.assertIn("key=missing", out)
        p = subprocess.run([os.path.join(self.tmp, "claude-acme")], capture_output=True, text=True, env=self.env())
        self.assertEqual(p.returncode, 2)
        self.assertIn("no key", p.stderr)

    def test_a_provider_without_base_url_is_refused_with_a_hint(self):
        self.config({"else": {"key_file": self.keys, "key_var": "MINIMAX_SUB_KEY", "model": "m"}})
        os.symlink(self.LAUNCHER, os.path.join(self.tmp, "claude-else"))
        p = subprocess.run([os.path.join(self.tmp, "claude-else")], capture_output=True, text=True, env=self.env())
        self.assertEqual(p.returncode, 2)
        self.assertIn("no base_url", p.stderr)
        self.assertIn('"preset": "minimax"', p.stderr)


if __name__ == "__main__":
    unittest.main()
