"""provider_spec: the one provider resolution. The equality matrix runs `bin/claude-compat --aia-show` and compares every
field with `provider_spec.spec()`; the launcher takes its values from the spec, so the two cannot drift apart."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from aia import provider_spec, providers  # noqa: E402

LAUNCHER = os.path.join(ROOT, "bin", "claude-compat")
STRIP_PREFIXES = ("GO_B_", "DEEPSEEK_", "MINIMAX_", "ACME_", "MINI_", "AIMOST_ROLE", "CLAUDE_", "ANTHROPIC_", "AIA_", "SUB_")
STRIP_EXACT = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "TZ", "CLAUDE_CONFIG_DIR")


class Matrix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aia-ps-")
        self.addCleanup(lambda: shutil.rmtree(self.tmp, ignore_errors=True))
        self.home = os.path.join(self.tmp, "home")
        self.xdg = os.path.join(self.tmp, "xdg")
        self.bin = os.path.join(self.tmp, "bin")
        for d in (self.home, self.bin, os.path.join(self.xdg, "ai-most-agents")):
            os.makedirs(d)
        stub = os.path.join(self.bin, "claude-capped")
        with open(stub, "w") as f:
            f.write("#!/bin/sh\necho ok\n")
        os.chmod(stub, 0o755)
        self.old = {k: os.environ.get(k) for k in ("XDG_CONFIG_HOME", "HOME", "AIA_PROVIDERS_DIR", "AIA_CONFIG_HOME")}
        os.environ.update(XDG_CONFIG_HOME=self.xdg, HOME=self.home)
        os.environ.pop("AIA_PROVIDERS_DIR", None)
        os.environ.pop("AIA_CONFIG_HOME", None)
        self.addCleanup(self._restore)

    def _restore(self):
        for k, v in self.old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def put(self, rel, text):
        p = os.path.join(self.xdg, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def env(self, **extra):
        e = {k: v for k, v in os.environ.items() if not k.startswith(STRIP_PREFIXES) and k not in STRIP_EXACT}
        e.update(PATH=self.bin + ":" + os.environ.get("PATH", ""), HOME=self.home, XDG_CONFIG_HOME=self.xdg)
        e.update(extra)
        return e

    def show(self, provider, role, **extra):
        link = os.path.join(self.bin, "claude-" + provider)
        if not os.path.islink(link):
            os.symlink(LAUNCHER, link)
        args = ["--aia-show"] + (["-n", role] if role else [])
        p = subprocess.run([link] + args, capture_output=True, text=True, env=self.env(**extra))
        self.assertEqual(p.returncode, 0, p.stderr)
        return dict(re.findall(r"(\w+)=(\S*)", p.stdout)), p.stdout

    def check(self, cfg, provider, role="", **extra):
        with open(os.path.join(self.xdg, "ai-most-agents", "config.json"), "w") as f:
            json.dump(cfg, f)
        got, line = self.show(provider, role, **extra)
        env = self.env(**extra)
        sp = provider_spec.spec(cfg, provider, role, env)
        none = lambda v: v or "none"  # noqa: E731
        self.assertEqual(got["provider"], sp["provider"])
        self.assertEqual(got["preset"], sp["preset"])
        self.assertEqual(got["agent"], role or "?")
        self.assertEqual(got["model"], sp["model"])
        self.assertEqual(got["subagent"], sp["subagent_model"])
        self.assertEqual(got["base"], sp["base_url"])
        self.assertEqual(got["window"], none(sp["window"]))
        self.assertEqual(got["proxy"], none(sp["proxy"]))
        self.assertEqual(got["tz"], none(sp["tz"]))
        self.assertEqual(got["claude_dir"], none(sp["claude_dir"]))
        self.assertEqual(got["oauth"], "yes" if sp["oauth"] else "no")
        self.assertEqual(got["token"], "present" if sp["token_present"] else "absent")
        key, source = provider_spec.key_of(cfg, provider, role, env)
        if sp["oauth"]:
            self.assertEqual(got["key"], "n/a")
        elif key:
            shown = got["key"]
            expect = os.path.join(self.xdg, "providers", provider, "key") if source == "folder" else source
            self.assertEqual(shown, "found(%s)" % expect)
        else:
            self.assertEqual(got["key"], "missing")
        self.assertNotIn(key or "\0", repr(sp))
        self.assertEqual(sp["family"], providers.family_of(cfg, provider))
        return sp

    def test_oauth_provider(self):
        pd = os.path.join(self.xdg, "providers", "sub", "claude")
        os.makedirs(pd)
        self.put("providers/sub/token", " tok-123\n")
        self.put("providers/sub/proxy", "  http://127.0.0.1:1080  \nsecond\n")
        self.put("providers/sub/tz", "Europe/Amsterdam\n")
        sp = self.check({"sub": {"preset": "claude", "oauth": True, "model": "opus", "window": 1000000}}, "sub")
        self.assertTrue(sp["oauth"])
        self.assertEqual(sp["family"], "claude")
        self.assertEqual(sp["claude_dir"], pd)

    def test_preset_families_and_defaults(self):
        self.put("keys.env", "export MINIMAX_SUB_KEY_B='sk-b-fake'\nMINIMAX_SUB_KEY=sk-a-fake # c\n")
        cfg = {"minimax": {"key_file": os.path.join(self.xdg, "keys.env"), "key_var": "MINIMAX_SUB_KEY", "window": 400000},
               "minimax-b": {"preset": "minimax", "key_var": "MINIMAX_SUB_KEY_B"},
               "deepseek": {"key_env": "DEEPSEEK_TEST_KEY"}}
        a = self.check(cfg, "minimax")
        self.assertEqual(a["model"], "DeepSeek-Flash")
        b = self.check(cfg, "minimax-b")
        self.assertEqual(b["window"], "400000")
        self.assertEqual(b["base_url"], "https://api.minimax.io/anthropic")
        d = self.check(cfg, "deepseek", DEEPSEEK_TEST_KEY="sk-ds-fake")
        self.assertEqual(d["base_url"], "https://api.deepseek.com/anthropic")
        self.check(cfg, "deepseek")   # no key anywhere: missing
        self.check({}, "nothing")

    def test_role_override_and_env_overrides(self):
        cfg = {"deepseek": {"model": "m-base"}, "agents": {"alice": {"deepseek": {"model": "m-alice", "subagent_model": "s-alice", "window": 5}}}}
        self.put("providers/deepseek/key", "sk-fake\n")
        self.assertEqual(self.check(cfg, "deepseek")["model"], "m-base")
        sp = self.check(cfg, "deepseek", "alice")
        self.assertEqual((sp["model"], sp["subagent_model"], sp["window"]), ("m-alice", "s-alice", "5"))
        sp = self.check(cfg, "deepseek", "alice", DEEPSEEK_MODEL="m-env", DEEPSEEK_WINDOW="77", DEEPSEEK_BASE_URL="https://x.example/a",
                        DEEPSEEK_SUBAGENT_MODEL="s-env")
        self.assertEqual((sp["model"], sp["subagent_model"], sp["window"], sp["base_url"]), ("m-env", "s-env", "77", "https://x.example/a"))

    def test_folder_files_and_env(self):
        pd = os.path.join(self.xdg, "providers", "acme-x")
        os.makedirs(os.path.join(pd, "claude"))
        self.put("providers/acme-x/key", " sk\n fake \n")
        self.put("providers/acme-x/proxy", "http://p:1\n")
        self.put("providers/acme-x/tz", "UTC\n")
        cfg = {"acme-x": {"base_url": "https://a.example", "model": "m", "proxy": "http://cfg:2", "tz": "Asia/X", "claude_dir": "/tmp/cfgdir"}}
        sp = self.check(cfg, "acme-x")
        self.assertEqual((sp["proxy"], sp["tz"], sp["claude_dir"]), ("http://p:1", "UTC", os.path.join(pd, "claude")))
        sp = self.check(cfg, "acme-x", ACME_X_PROXY="http://env:3", ACME_X_TZ="Etc/Y", ACME_X_CLAUDE_CONFIG_DIR="/tmp/envdir")
        self.assertEqual((sp["proxy"], sp["tz"], sp["claude_dir"]), ("http://env:3", "Etc/Y", "/tmp/envdir"))
        shutil.rmtree(pd)
        sp = self.check(cfg, "acme-x", ACME_X_API_KEY="sk-env-fake")
        self.assertEqual((sp["proxy"], sp["tz"], sp["claude_dir"]), ("http://cfg:2", "Asia/X", "/tmp/cfgdir"))

    def test_key_file_variants(self):
        self.put("keys.env", "DEEPSEEK_KEY_ALICE=sk-alice-fake\nDEEPSEEK_KEY=sk-shared-fake\n")
        self.put("whole.key", "  sk-whole\n")
        kf = os.path.join(self.xdg, "keys.env")
        cfg = {"ds1": {"preset": "deepseek", "key_file": kf, "key_var_template": "DEEPSEEK_KEY_{AGENT}", "key_var": "DEEPSEEK_KEY"},
               "ds2": {"preset": "deepseek", "key_file": os.path.join(self.xdg, "whole.key")}}
        self.check(cfg, "ds1", "alice")
        self.check(cfg, "ds1", "bob")      # no per-agent line: key_var
        self.check(cfg, "ds1")             # no role: key_var
        self.check(cfg, "ds2")


class ProfileFromSpec(Matrix):
    def test_role_own_model_reaches_the_python_profile_and_the_builder(self):
        from aia import launch
        cfg = {"go": {"base_url": "https://gw.example/a", "model": "m-base", "window": 200000},
               "go-b": {"preset": "go"},
               "agents": {"alice": {"go-b": {"model": "m-alice"}}}}
        self.assertEqual(providers.compat_profile(cfg, "go-b")["model"], "m-base")
        prof = providers.compat_profile(cfg, "go-b", "alice")
        self.assertEqual(prof["model"], "m-alice")
        self.assertEqual(prof["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"], "m-alice")
        self.assertEqual(providers.profile_for("claude-go-b", cfg, "alice")["model"], "m-alice")
        built = launch.build(cfg, "alice", "claude-go-b")
        self.assertEqual(json.loads(built.settings).get("model"), "m-alice")
        self.assertEqual(json.loads(launch.build(cfg, "bob", "claude-go-b").settings).get("model"), "m-base")

    def test_env_override_and_family_default_reach_the_profile(self):
        cfg = {"minimax-b": {"preset": "minimax"}}
        self.assertEqual(providers.compat_profile(cfg, "minimax-b")["env"]["ANTHROPIC_BASE_URL"], "https://api.minimax.io/anthropic")
        os.environ["MINIMAX_B_MODEL"] = "m-env"
        self.addCleanup(lambda: os.environ.pop("MINIMAX_B_MODEL", None))
        self.assertEqual(providers.compat_profile(cfg, "minimax-b")["model"], "m-env")


if __name__ == "__main__":
    unittest.main()
