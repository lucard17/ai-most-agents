"""bin/claude-compat: the provider folder (key, proxy, tz, claude/), CLAUDE_CONFIG_DIR and --settings for proxy/TZ."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LAUNCHER = os.path.join(ROOT, "bin", "claude-compat")

STRIP_PREFIXES = ("GO_B_", "DEEPSEEK_", "MINIMAX_", "ACME_", "MINI_", "AIMOST_ROLE", "CLAUDE_", "ANTHROPIC_", "AIA_")
STRIP_EXACT = ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY", "TZ", "CLAUDE_CONFIG_DIR")


class Base(unittest.TestCase):
    PROVIDER = "go-b"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="aia-cc-")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.home = os.path.join(self.tmp, "home")
        self.xdg = os.path.join(self.tmp, "xdg")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(os.path.join(self.xdg, "ai-most-agents"))
        os.makedirs(self.home)
        os.makedirs(self.bin)
        self.stub = os.path.join(self.bin, "claude-capped")
        with open(self.stub, "w") as f:
            f.write('#!/bin/sh\n'
                    'echo "ARGS: $*"\n'
                    'echo "ENV: HTTPS_PROXY=${HTTPS_PROXY:-none} HTTP_PROXY=${HTTP_PROXY:-none} ALL_PROXY=${ALL_PROXY:-none} '
                    'NO_PROXY=${NO_PROXY:-none} TZ=${TZ:-none} CLAUDE_CONFIG_DIR=${CLAUDE_CONFIG_DIR:-none} '
                    'AUTHORITY=${ANTHROPIC_AUTH_TOKEN:+yes} L=${AIA_LAUNCHER:-none} '
                    'OAUTH=${CLAUDE_CODE_OAUTH_TOKEN:-none} SESS=${CLAUDECODE:-none} SID=${CLAUDE_CODE_SESSION_ID:-none} '
                    'BASE=${ANTHROPIC_BASE_URL:-none} MODEL=${ANTHROPIC_MODEL:-none} APIKEY=${ANTHROPIC_API_KEY:-none} '
                    'SUBMODEL=${CLAUDE_CODE_SUBAGENT_MODEL:-none} "\n')
        os.chmod(self.stub, 0o755)
        self.launcher = os.path.join(self.bin, "claude-" + self.PROVIDER)
        os.symlink(LAUNCHER, self.launcher)
        self.pdir = os.path.join(self.xdg, "providers", self.PROVIDER)
        self.config({"go": {"base_url": "https://opencode.ai/inference/go/anthropic", "model": "deepseek-v4.1-flash",
                            "subagent_model": "deepseek-v4.1-flash", "window": 200000},
                     "go-b": {"preset": "go"}})

    def config(self, c):
        with open(os.path.join(self.xdg, "ai-most-agents", "config.json"), "w") as f:
            json.dump(c, f)

    def put(self, rel, text, base=None, mode=0o644):
        p = os.path.join(base or self.pdir, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, mode)
        return p

    def env(self, **extra):
        e = {k: v for k, v in os.environ.items()
             if not k.startswith(STRIP_PREFIXES) and k not in STRIP_EXACT}
        e.update(PATH=self.bin + ":" + os.environ.get("PATH", ""), HOME=self.home, XDG_CONFIG_HOME=self.xdg)
        e.update(extra)
        return e

    def show(self, *args, **extra_env):
        p = subprocess.run([self.launcher, "--aia-show"] + list(args), capture_output=True, text=True, env=self.env(**extra_env))
        return p.returncode, p.stdout.strip(), p.stderr

    def run_launcher(self, *args, **extra_env):
        p = subprocess.run([self.launcher] + list(args), capture_output=True, text=True, env=self.env(**extra_env))
        return p.returncode, p.stdout, p.stderr


class ProviderFolder(Base):
    def test_key_comes_from_the_folder_whole_file_and_never_leaks(self):
        self.put("key", "  sk-go-b-secret-key\n")
        rc, out, _ = self.show("-n", "alice")
        self.assertEqual(rc, 0)
        self.assertIn("key=found(%s)" % os.path.join(self.pdir, "key"), out)
        self.assertNotIn("secret", out)
        p = subprocess.run([self.launcher, "--aia-key"], capture_output=True, text=True, env=self.env())
        self.assertEqual((p.returncode, p.stdout), (0, "sk-go-b-secret-key\n"))
        self.assertFalse(os.path.exists(os.path.join(self.pdir, "claude-settings.json")))

    def test_key_file_alone_is_the_whole_key(self):
        self.put("key", "")
        kf = os.path.join(self.tmp, "acme.key")
        with open(kf, "w") as f:
            f.write("  sk-acme-whole\n")
        self.config({"acme": {"key_file": kf, "base_url": "https://acme.example/anthropic", "model": "acme-1"}})
        os.symlink(LAUNCHER, os.path.join(self.bin, "claude-acme"))
        e = self.env()
        _, out, _ = (lambda p: (p.returncode, p.stdout, p.stderr))(subprocess.run(
            [os.path.join(self.bin, "claude-acme"), "--aia-show"], capture_output=True, text=True, env=e))
        self.assertIn("key=found(%s)" % kf, out)
        p = subprocess.run([os.path.join(self.bin, "claude-acme"), "--aia-key"], capture_output=True, text=True, env=e)
        self.assertEqual((p.returncode, p.stdout), (0, "sk-acme-whole\n"))

    def test_proxy_tz_and_claude_dir_in_show_with_precedence(self):
        self.put("key", "sk-go-b-secret\n")
        self.put("proxy", "http://127.0.0.1:1108\n")
        self.put("tz", "Europe/Belgrade\n")
        rc, out, _ = self.show()
        self.assertEqual(rc, 0)
        self.assertIn("proxy=http://127.0.0.1:1108 tz=Europe/Belgrade", out)
        self.assertIn("claude_dir=none", out)
        os.makedirs(os.path.join(self.pdir, "claude"))
        _, out, _ = self.show()
        self.assertIn("claude_dir=%s" % os.path.join(self.pdir, "claude"), out)
        _, out, _ = self.show(GO_B_PROXY="http://127.0.0.1:9999", GO_B_TZ="UTC", GO_B_CLAUDE_CONFIG_DIR="/tmp/cc-env")
        self.assertIn("proxy=http://127.0.0.1:9999 tz=UTC claude_dir=/tmp/cc-env", out)

    def test_config_fields_fill_in_when_the_folder_has_none(self):
        self.put("key", "sk-go-b-secret\n")
        self.config({"go": {"base_url": "https://opencode.ai/inference/go/anthropic", "model": "m"},
                     "go-b": {"preset": "go", "proxy": "http://127.0.0.1:1108", "tz": "Europe/Belgrade", "claude_dir": "/tmp/cc-cfg"}})
        _, out, _ = self.show()
        self.assertIn("proxy=http://127.0.0.1:1108 tz=Europe/Belgrade claude_dir=/tmp/cc-cfg", out)

    def test_env_key_still_works_without_a_key_file(self):
        _, out, _ = self.show(GO_B_API_KEY="sk-env")
        self.assertIn("key=found(env)", out)


class ProxyAndSettings(Base):
    def test_proxy_and_tz_go_to_the_settings_file_and_exported_env(self):
        self.put("key", "sk-go-b-secret\n")
        self.put("proxy", "http://127.0.0.1:1108")
        self.put("tz", "Europe/Belgrade")
        rc, out, err = self.run_launcher("-n", "alice")
        self.assertEqual(rc, 0, err)
        sf = os.path.join(self.pdir, "claude-settings.json")
        self.assertTrue(out.startswith("ARGS: --dangerously-skip-permissions --settings %s -n alice" % sf), out)
        with open(sf) as f:
            self.assertEqual(json.load(f), {"env": {"HTTPS_PROXY": "http://127.0.0.1:1108", "HTTP_PROXY": "http://127.0.0.1:1108",
                                                     "ALL_PROXY": "http://127.0.0.1:1108", "TZ": "Europe/Belgrade"}})
        self.assertEqual(stat.S_IMODE(os.stat(sf).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.pdir).st_mode), 0o700)
        self.assertIn("ENV: HTTPS_PROXY=http://127.0.0.1:1108 HTTP_PROXY=http://127.0.0.1:1108 ALL_PROXY=http://127.0.0.1:1108 "
                      "NO_PROXY=localhost,127.0.0.1,::1,192.168.0.0/16,10.0.0.0/8 TZ=Europe/Belgrade", out)
        self.assertNotIn("secret", out)

    def test_existing_settings_arg_skips_the_provider_one(self):
        self.put("key", "sk-go-b-secret\n")
        self.put("proxy", "http://127.0.0.1:1108")
        _, out, _ = self.run_launcher("--settings", "/tmp/mine.json")
        self.assertIn("ARGS: --dangerously-skip-permissions --settings /tmp/mine.json", out)
        self.assertNotIn("claude-settings.json", out)
        _, out, _ = self.run_launcher("--settings=/tmp/mine.json")
        self.assertNotIn("claude-settings.json", out)
        self.assertIn("--settings=/tmp/mine.json", out)

    def test_no_proxy_or_tz_means_no_settings_file_and_no_flag(self):
        self.put("key", "sk-go-b-secret\n")
        rc, out, _ = self.run_launcher("-n", "alice")
        self.assertEqual(rc, 0)
        self.assertEqual(out.splitlines()[0], "ARGS: --dangerously-skip-permissions -n alice")
        self.assertFalse(os.path.exists(os.path.join(self.pdir, "claude-settings.json")))
        self.assertIn("AUTHORITY=yes", out)

    def test_a_settings_api_key_helper_is_the_only_auth_source(self):
        self.put("key", "sk-go-b-secret\n")
        inline = json.dumps({"apiKeyHelper": "/x/claude-go-b --aia-key", "env": {"ANTHROPIC_BASE_URL": "https://x"}})
        _, out, _ = self.run_launcher("--settings", inline)
        self.assertIn("AUTHORITY= L=", out)
        self.assertIn("BASE=https://opencode.ai/inference/go/anthropic", out)
        self.assertNotIn("sk-go-b-secret", out)
        sf = os.path.join(self.tmp, "merged.json")
        with open(sf, "w") as f:
            f.write(inline)
        _, out, _ = self.run_launcher("--settings=" + sf)
        self.assertIn("AUTHORITY= L=", out)
        # the effective (last) --settings wins: an earlier helper setting is replaced by one without it
        _, out, _ = self.run_launcher("--settings", inline, "--settings", json.dumps({"model": "m"}))
        self.assertIn("AUTHORITY=yes", out)
        # and without any helper the token env stays
        _, out, _ = self.run_launcher("--settings", json.dumps({"model": "m"}))
        self.assertIn("AUTHORITY=yes", out)

    def test_no_proxy_keeps_a_given_no_proxy(self):
        self.put("key", "sk-go-b-secret\n")
        self.put("proxy", "http://127.0.0.1:1108")
        _, out, _ = self.run_launcher("-n", "alice", NO_PROXY="10.0.0.0/8")
        self.assertIn("NO_PROXY=10.0.0.0/8 TZ=none", out)

    def test_the_calling_sessions_identity_does_not_leak(self):
        self.put("key", "sk-go-b-secret\n")
        rc, out, _ = self.run_launcher("-n", "alice", CLAUDE_CODE_OAUTH_TOKEN="old-oauth-token",
                                       CLAUDECODE="1", CLAUDE_CODE_SESSION_ID="old-session")
        self.assertEqual(rc, 0)
        self.assertIn("OAUTH=none SESS=none SID=none", out)
        self.assertNotIn("old-oauth-token", out)

    def test_opencode_endpoint_gets_a_session_header_and_bypass_once(self):
        self.put("key", "sk-go-b-secret\n")
        self.put("proxy", "http://127.0.0.1:1108")
        _, out, _ = self.run_launcher("-n", "alice", "--dangerously-skip-permissions")
        self.assertEqual(out.splitlines()[0], "ARGS: --settings %s -n alice --dangerously-skip-permissions"
                         % os.path.join(self.pdir, "claude-settings.json"))
        self.assertIn("AUTHORITY=yes", out)
        self.assertIn('L=claude-go-b', out)


class OAuthProvider(Base):
    PROVIDER = "sub"

    def setUp(self):
        super().setUp()
        self.config({"sub": {"preset": "claude", "oauth": True}})
        self.cdir = os.path.join(self.pdir, "claude")
        os.makedirs(self.cdir)
        os.chmod(self.cdir, 0o700)

    def test_an_oauth_provider_needs_no_key_and_cleans_a_gateway_env(self):
        rc, out, err = self.run_launcher("-n", "alice", ANTHROPIC_BASE_URL="https://evil.example",
                                         ANTHROPIC_API_KEY="sk-evil", ANTHROPIC_AUTH_TOKEN="tok-old",
                                         CLAUDE_CODE_OAUTH_TOKEN="old-oauth-token")
        self.assertEqual(rc, 0, err)
        self.assertTrue(out.startswith("ARGS: --dangerously-skip-permissions -n alice"), out)
        self.assertIn("CLAUDE_CONFIG_DIR=%s" % self.cdir, out)
        self.assertNotIn("AUTHORITY=yes", out)
        for piece in ("OAUTH=none", "BASE=none", "MODEL=none", "APIKEY=none", "L=claude-sub"):
            self.assertIn(piece, out)
        for leak in ("evil.example", "sk-evil", "tok-old", "old-oauth-token"):
            self.assertNotIn(leak, out)

    def test_an_oauth_provider_without_a_claude_dir_is_refused_with_the_init_hint(self):
        os.rmdir(self.cdir)
        rc, _, err = self.run_launcher("-n", "alice")
        self.assertEqual(rc, 2)
        self.assertIn("aia providers init sub", err)

    def test_show_reports_oauth_and_no_key_and_aia_key_is_refused(self):
        rc, out, _ = self.show()
        self.assertEqual(rc, 0)
        self.assertIn("oauth=yes", out)
        self.assertIn("key=n/a (oauth)", out)
        self.assertIn("token=absent", out)
        self.assertIn("claude_dir=%s" % self.cdir, out)
        p = subprocess.run([self.launcher, "--aia-key"], capture_output=True, text=True, env=self.env())
        self.assertEqual(p.returncode, 2)
        self.assertIn("no key", p.stderr)

    def test_a_token_file_is_exported_for_launches_but_not_for_login_commands(self):
        self.put("token", "sk-ant-oat01-long-lived\n")
        rc, out, _ = self.run_launcher("-n", "alice")
        self.assertEqual(rc, 0)
        self.assertIn("OAUTH=sk-ant-oat01-long-lived", out)
        rc, out, _ = self.show()
        self.assertIn("token=present", out)
        self.assertNotIn("long-lived", out)
        for args in (("auth", "login"), ("setup-token",)):
            rc, out, _ = self.run_launcher(*args)
            self.assertEqual(rc, 0)
            self.assertIn("OAUTH=none", out)
            self.assertEqual(out.splitlines()[0], "ARGS: " + " ".join(args))
        rc, out, _ = self.run_launcher("auth", "status")
        self.assertEqual(rc, 0)
        self.assertIn("OAUTH=sk-ant-oat01-long-lived", out)   # auth status sees the token file

    def test_login_and_setup_token_pass_plain_with_the_provider_proxy_and_dir(self):
        self.put("proxy", "http://127.0.0.1:1108")
        for args in (("auth", "login"), ("setup-token",)):
            rc, out, err = self.run_launcher(*args)
            self.assertEqual(rc, 0, err)
            self.assertEqual(out.splitlines()[0], "ARGS: " + " ".join(args))
            self.assertIn("provider sub (OAuth subscription)", err)
            self.assertIn("HTTPS_PROXY=http://127.0.0.1:1108", out)
            self.assertIn("CLAUDE_CONFIG_DIR=%s" % self.cdir, out)
            self.assertNotIn("claude-settings.json", out)


class ClaudeConfigDir(Base):
    def setUp(self):
        super().setUp()
        self.put("key", "sk-go-b-secret\n")
        self.cdir = os.path.join(self.pdir, "claude")
        self.main = os.path.join(self.home, ".claude")
        self.main_settings = {
            "env": {"CLAUDE_CODE_OAUTH_TOKEN": "sk-old-oauth-secret", "HTTPS_PROXY": "http://127.0.0.1:1108",
                    "HTTP_PROXY": "http://127.0.0.1:1108", "NO_PROXY": "localhost", "TZ": "Europe/Amsterdam",
                    "ANTHROPIC_API_KEY": "sk-old-api", "ANTHROPIC_BASE_URL": "https://old.example",
                    "KEEP_ME": "1", "DISABLE_TELEMETRY": "1",
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"},
            "apiKeyHelper": "/old/helper", "permissions": {"allow": ["Bash(ls)"]}, "hooks": {"PreToolUse": []},
            "model": "old-model", "weirdUnknown": {"x": 1}}
        for n in ("CLAUDE.md", "plugins", "agents", "flow"):
            p = os.path.join(self.main, n)
            if n in ("plugins", "agents", "flow"):
                os.makedirs(p)
            else:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as f:
                    f.write("main\n")
        with open(os.path.join(self.main, "settings.json"), "w") as f:
            json.dump(self.main_settings, f)
        with open(os.path.join(self.home, ".claude.json"), "w") as f:
            json.dump({"oauthAccount": {"accountUuid": "old-account", "emailAddress": "old@example"},
                       "userID": "old-user-id", "machineID": "old-machine-id", "cachedFeatureFlags": {"x": 1},
                       "projects": {
                           "/trusted": {"hasTrustDialogAccepted": True, "allowedTools": ["Bash"],
                                        "hasClaudeMdExternalIncludesApproved": True},
                           "/untrusted": {"hasTrustDialogAccepted": False}}}, f)

    def test_no_claude_folder_means_no_config_dir(self):
        _, out, _ = self.run_launcher("-n", "alice")
        self.assertIn("CLAUDE_CONFIG_DIR=none", out)

    def test_claude_folder_is_exported_and_prepared(self):
        os.makedirs(self.cdir)
        rc, out, err = self.run_launcher("-n", "alice", AIA_STATE_DIR=self.tmp)
        self.assertEqual(rc, 0, err)
        self.assertIn("CLAUDE_CONFIG_DIR=%s" % self.cdir, out)
        self.assertNotIn("old-oauth-secret", out)
        self.assertEqual(stat.S_IMODE(os.stat(self.cdir).st_mode), 0o700)
        for n in ("CLAUDE.md", "plugins", "agents", "flow"):
            link = os.path.join(self.cdir, n)
            self.assertTrue(os.path.islink(link), n)
            self.assertEqual(os.readlink(link), os.path.join(self.main, n))
        settings = os.path.join(self.cdir, "settings.json")
        self.assertFalse(os.path.islink(settings))
        self.assertEqual(stat.S_IMODE(os.stat(settings).st_mode), 0o600)
        with open(settings) as f:
            raw = f.read()
        self.assertNotIn("old-oauth-secret", raw)
        self.assertNotIn("old-api", raw)
        self.assertNotIn("/old/helper", raw)
        s = json.loads(raw)
        self.assertEqual(s, {"env": {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1", "DISABLE_TELEMETRY": "1"},
                             "permissions": {"allow": ["Bash(ls)"]}, "hooks": {"PreToolUse": []}, "model": "old-model"})
        with open(os.path.join(self.tmp, "provider-dir.log")) as f:
            log = f.read()
        self.assertIn("weirdUnknown", log)
        self.assertIn("KEEP_ME", log)
        self.assertNotIn("old-oauth-secret", log)
        self.assertFalse(os.path.lexists(os.path.join(self.cdir, "providers")))  # absent in main: not created
        with open(os.path.join(self.cdir, ".claude.json")) as f:
            seed = json.load(f)
        self.assertEqual(seed, {"hasCompletedOnboarding": True, "lastOnboardingVersion": "2.1.329",
                                "projects": {"/trusted": {"hasTrustDialogAccepted": True,
                                                          "hasClaudeMdExternalIncludesApproved": True}}})
        for k in ("userID", "machineID", "oauthAccount", "cachedFeatureFlags"):
            self.assertNotIn(k, seed)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.cdir, ".claude.json")).st_mode), 0o600)

    def test_the_sanitized_settings_follow_the_main_until_edited(self):
        os.makedirs(self.cdir)
        self.run_launcher("-n", "alice")
        self.main_settings["model"] = "new-model"
        with open(os.path.join(self.main, "settings.json"), "w") as f:
            json.dump(self.main_settings, f)
        self.run_launcher("-n", "alice")
        target = os.path.join(self.cdir, "settings.json")
        with open(target) as f:
            self.assertEqual(json.load(f)["model"], "new-model")
        with open(target, "w") as f:
            f.write('{"mine": true}\n')                 # the person edited the provider's copy: left alone
        self.main_settings["model"] = "third-model"
        with open(os.path.join(self.main, "settings.json"), "w") as f:
            json.dump(self.main_settings, f)
        self.run_launcher("-n", "alice")
        with open(target) as f:
            self.assertEqual(f.read(), '{"mine": true}\n')

    def test_an_old_symlink_to_the_main_settings_is_replaced_by_the_sanitized_copy(self):
        os.makedirs(self.cdir)
        os.symlink(os.path.join(self.main, "settings.json"), os.path.join(self.cdir, "settings.json"))
        self.run_launcher("-n", "alice")
        target = os.path.join(self.cdir, "settings.json")
        self.assertFalse(os.path.islink(target))
        with open(target) as f:
            self.assertNotIn("sk-old-oauth-secret", f.read())

    def test_a_corrupted_generated_settings_is_backed_up_and_rebuilt(self):
        os.makedirs(self.cdir)
        self.run_launcher("-n", "alice")
        target = os.path.join(self.cdir, "settings.json")
        with open(target, "w") as f:
            f.write("{broken")
        self.run_launcher("-n", "alice")
        with open(target) as f:
            self.assertEqual(json.load(f)["model"], "old-model")
        backups = [n for n in os.listdir(self.cdir) if n.startswith("settings.json.corrupt-")]
        self.assertEqual(len(backups), 1)

    def test_the_main_config_dir_is_never_prepared_as_a_provider_dir(self):
        self.config({"go": {"base_url": "https://x/anthropic", "model": "m"}, "go-b": {"preset": "go", "claude_dir": self.main}})
        self.run_launcher("-n", "alice", AIA_STATE_DIR=self.tmp)
        self.assertFalse(os.path.exists(os.path.join(self.main, "settings.json.tmp")))
        with open(os.path.join(self.main, "settings.json")) as f:
            self.assertIn("sk-old-oauth-secret", f.read())                 # the main settings stay as they were
        self.assertFalse(os.path.islink(os.path.join(self.main, "CLAUDE.md")))

    def test_prepare_is_idempotent_and_keeps_existing_entries(self):
        os.makedirs(self.cdir)
        with open(os.path.join(self.cdir, "settings.json"), "w") as f:
            f.write("own\n")
        os.makedirs(os.path.join(self.cdir, "agents"))
        with open(os.path.join(self.cdir, ".claude.json"), "w") as f:
            f.write('{"mine": true}')
        self.run_launcher("-n", "alice")
        rc, out, err = self.run_launcher("-n", "alice")
        self.assertEqual(rc, 0, err)
        with open(os.path.join(self.cdir, "settings.json")) as f:
            self.assertEqual(f.read(), "own\n")
        self.assertFalse(os.path.islink(os.path.join(self.cdir, "settings.json")))
        self.assertFalse(os.path.islink(os.path.join(self.cdir, "agents")))
        self.assertTrue(os.path.islink(os.path.join(self.cdir, "CLAUDE.md")))
        with open(os.path.join(self.cdir, ".claude.json")) as f:
            self.assertEqual(f.read(), '{"mine": true}')
        self.assertEqual(len([n for n in os.listdir(self.cdir) if n == "CLAUDE.md"]), 1)

    def test_claude_dir_from_config_also_works(self):
        c = os.path.join(self.tmp, "cc-cfg")
        self.config({"go": {"base_url": "https://opencode.ai/inference/go/anthropic", "model": "m"},
                     "go-b": {"preset": "go", "claude_dir": c}})
        _, out, _ = self.run_launcher("-n", "alice")
        self.assertIn("CLAUDE_CONFIG_DIR=%s" % c, out)
        self.assertTrue(os.path.isfile(os.path.join(c, "settings.json")))
        self.assertFalse(os.path.islink(os.path.join(c, "settings.json")))
        self.assertTrue(os.path.islink(os.path.join(c, "CLAUDE.md")))


if __name__ == "__main__":
    unittest.main()
