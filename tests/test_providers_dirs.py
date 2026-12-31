"""The provider folder and the Claude Code config dirs of providers: values, dirs, profile env (proxy/TZ)."""

from __future__ import annotations

import io
import json
import os
import stat
import unittest
from contextlib import redirect_stdout

from helpers import Isolated

from aia import providers


class ProviderFolder(Isolated):
    def setUp(self):
        super().setUp()
        self.root = os.environ["AIA_PROVIDERS_DIR"]
        self.pdir = os.path.join(self.root, "go-b")
        os.makedirs(self.pdir)

    def put(self, name, text):
        with open(os.path.join(self.pdir, name), "w") as f:
            f.write(text)

    def test_folder_and_trimmed_values(self):
        self.assertEqual(providers.provider_folder("go-b"), self.pdir)
        self.put("proxy", "  http://127.0.0.1:1108 \n")
        self.put("tz", "\n Europe/Belgrade \n")
        self.put("key", "  sk-test-key \n")
        self.assertEqual(providers.provider_value("go-b", "proxy"), "http://127.0.0.1:1108")
        self.assertEqual(providers.provider_value("go-b", "tz"), "Europe/Belgrade")
        self.assertEqual(providers.provider_value("go-b", "key"), "sk-test-key")
        self.assertEqual(providers.provider_value("go-b", "missing"), "")
        self.assertEqual(providers.provider_value("nope", "proxy"), "")

    def test_root_follows_xdg_config_home_without_the_override(self):
        saved = {k: os.environ.pop(k) for k in ("AIA_PROVIDERS_DIR", "XDG_CONFIG_HOME") if k in os.environ}
        self.addCleanup(os.environ.update, saved)
        os.environ["XDG_CONFIG_HOME"] = self.tmp
        self.assertEqual(providers.provider_folder("go"), os.path.join(self.tmp, "providers", "go"))


class ClaudeDirs(Isolated):
    def test_main_first_then_provider_claude_dirs_and_config_claude_dir(self):
        os.environ.pop("AIA_CLAUDE_CONFIG_DIRS", None)
        root = os.environ["AIA_PROVIDERS_DIR"]
        main = os.path.expanduser("~/.claude")
        for p in ("go-b", "other", "empty"):
            os.makedirs(os.path.join(root, p))
        os.makedirs(os.path.join(root, "go-b", "claude"))
        os.makedirs(os.path.join(root, "other", "claude"))
        cfg = os.path.join(self.tmp, "cfg-claude")
        dirs = providers.claude_dirs({"providers": {"go-b": "claude-go-b", "other": "claude-other"},
                                      "go-b": {"preset": "go"}, "go": {"claude_dir": cfg}})
        self.assertEqual(dirs, [main, os.path.join(root, "go-b", "claude"), os.path.join(root, "other", "claude"), cfg])
        self.assertEqual(len(dirs), len(set(dirs)))

    def test_env_list_replaces_the_dirs(self):
        os.environ["AIA_CLAUDE_CONFIG_DIRS"] = "%s%s%s" % (os.path.join(self.tmp, "a"), os.pathsep, os.path.join(self.tmp, "b"))
        self.assertEqual(providers.claude_dirs({}), [os.path.join(self.tmp, "a"), os.path.join(self.tmp, "b")])

    def test_claude_dir_for_a_launcher(self):
        root = os.environ["AIA_PROVIDERS_DIR"]
        folder_claude = os.path.join(root, "go-b", "claude")
        os.makedirs(folder_claude)
        cfg_dir = os.path.join(self.tmp, "elsewhere")
        cfg = {"providers": {"go-b": "claude-go-b", "x": "claude-x"},
               "x": {"claude_dir": cfg_dir}}
        self.assertEqual(providers.claude_dir_for(cfg, "claude-go-b"), folder_claude)
        self.assertEqual(providers.claude_dir_for(cfg, "/bin/claude-go-b"), folder_claude)
        self.assertEqual(providers.claude_dir_for(cfg, "claude-x"), cfg_dir)
        self.assertEqual(providers.claude_dir_for(cfg, "claude"), "")
        self.assertEqual(providers.claude_dir_for(cfg, "claude-unknown"), "")


class CompatProfile(Isolated):
    def test_preset_inherits_and_carries_proxy_tz_from_the_folder(self):
        root = os.environ["AIA_PROVIDERS_DIR"]
        pdir = os.path.join(root, "go-b")
        os.makedirs(pdir)
        with open(os.path.join(pdir, "proxy"), "w") as f:
            f.write("http://127.0.0.1:1108\n")
        with open(os.path.join(pdir, "tz"), "w") as f:
            f.write("Europe/Belgrade\n")
        cfg = {"providers": {"go-b": "claude-go-b"},
               "go": {"base_url": "https://opencode.ai/inference/go/anthropic", "model": "deepseek-v4.1-flash",
                      "subagent_model": "deepseek-v4.1-flash", "window": 200000},
               "go-b": {"preset": "go"}}
        prof = providers.compat_profile(cfg, "go-b")
        env = prof["env"]
        self.assertEqual(env["ANTHROPIC_BASE_URL"], "https://opencode.ai/inference/go/anthropic")
        self.assertEqual(env["HTTPS_PROXY"], "http://127.0.0.1:1108")
        self.assertEqual(env["HTTP_PROXY"], "http://127.0.0.1:1108")
        self.assertEqual(env["ALL_PROXY"], "http://127.0.0.1:1108")
        self.assertEqual(env["TZ"], "Europe/Belgrade")
        self.assertEqual(prof["model"], "deepseek-v4.1-flash")
        self.assertTrue(prof["apiKeyHelper"].endswith("claude-go-b --aia-key"))

    def test_config_fields_fill_in_when_the_folder_has_no_proxy(self):
        cfg = {"providers": {"go-b": "claude-go-b"},
               "go": {"base_url": "https://x.example/anthropic", "model": "m"},
               "go-b": {"preset": "go", "proxy": "http://127.0.0.1:1108", "tz": "Europe/Belgrade"}}
        env = providers.compat_profile(cfg, "go-b")["env"]
        self.assertEqual((env["HTTPS_PROXY"], env["TZ"]), ("http://127.0.0.1:1108", "Europe/Belgrade"))


class OAuthCompatProfile(Isolated):
    def setUp(self):
        super().setUp()
        pdir = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "sub")
        os.makedirs(pdir)
        with open(os.path.join(pdir, "proxy"), "w") as f:
            f.write("http://127.0.0.1:1108\n")
        with open(os.path.join(pdir, "tz"), "w") as f:
            f.write("Europe/Belgrade\n")

    def test_an_oauth_profile_has_no_key_helper_or_base_url_and_plain_model_aliases(self):
        cfg = {"providers": {"sub": "claude-sub"}, "sub": {"preset": "claude", "oauth": True}}
        prof = providers.compat_profile(cfg, "sub")
        self.assertNotIn("apiKeyHelper", prof)
        env = prof["env"]
        self.assertNotIn("ANTHROPIC_BASE_URL", env)
        self.assertEqual((env["HTTPS_PROXY"], env["TZ"]), ("http://127.0.0.1:1108", "Europe/Belgrade"))
        self.assertEqual(providers.models(cfg)["sub"], ["opus", "sonnet", "haiku"])

    def test_an_oauth_profile_with_a_model_uses_anthropic_model_and_window(self):
        cfg = {"providers": {"sub": "claude-sub"},
               "sub": {"preset": "claude", "oauth": True, "model": "sonnet", "window": 200000, "models": ["sonnet"]}}
        prof = providers.compat_profile(cfg, "sub")
        self.assertEqual(prof["model"], "sonnet")
        self.assertEqual(prof["env"]["ANTHROPIC_MODEL"], "sonnet")
        self.assertEqual(prof["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "200000")
        self.assertEqual(prof["aia"]["max_context"]["sonnet"], 200000)
        self.assertNotIn("apiKeyHelper", prof)


class ProvidersInit(Isolated):
    def test_init_creates_the_folder_claude_dir_and_values_and_keeps_existing_files(self):
        from aia import cli_providers
        main = os.environ["AIA_MAIN_CLAUDE_DIR"]
        os.makedirs(main)
        with open(os.path.join(main, "CLAUDE.md"), "w") as f:
            f.write("rules\n")
        with open(os.path.join(main, "settings.json"), "w") as f:
            json.dump({"env": {"CLAUDE_CODE_OAUTH_TOKEN": "sk-old-secret", "KEEP": "1", "DISABLE_TELEMETRY": "1"},
                       "model": "m"}, f)
        with open(os.environ["AIA_MAIN_CLAUDE_JSON"], "w") as f:
            json.dump({"userID": "old-user-id", "machineID": "old-machine-id",
                       "oauthAccount": {"accountUuid": "old-account"},
                       "projects": {"/p": {"hasTrustDialogAccepted": True}}}, f)
        rc = cli_providers.main(["init", "go-b", "--proxy", "http://127.0.0.1:1108", "--tz", "Europe/Belgrade"])
        self.assertEqual(rc, 0)
        folder = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "go-b")
        claude = os.path.join(folder, "claude")
        self.assertEqual(stat.S_IMODE(os.stat(folder).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(claude).st_mode), 0o700)
        self.assertEqual(providers.provider_value("go-b", "proxy"), "http://127.0.0.1:1108")
        self.assertEqual(providers.provider_value("go-b", "tz"), "Europe/Belgrade")
        key_file = os.path.join(folder, "key")
        self.assertTrue(os.path.isfile(key_file))
        self.assertEqual(os.path.getsize(key_file), 0)
        self.assertEqual(stat.S_IMODE(os.stat(key_file).st_mode), 0o600)
        self.assertEqual(providers.provider_value("go-b", "key"), "")
        with open(key_file, "w") as f:
            f.write("sk-test-key\n")
        self.assertEqual(cli_providers.main(["init", "go-b"]), 0)
        self.assertEqual(providers.provider_value("go-b", "key"), "sk-test-key")  # an existing key is kept
        with open(os.path.join(claude, "settings.json")) as f:
            s = json.load(f)
        self.assertEqual(s, {"env": {"DISABLE_TELEMETRY": "1"}, "model": "m"})
        with open(os.path.join(claude, ".claude.json")) as f:
            seed = json.load(f)
        self.assertEqual(seed, {"hasCompletedOnboarding": True, "lastOnboardingVersion": "2.1.329",
                                "projects": {"/p": {"hasTrustDialogAccepted": True}}})
        for k in ("userID", "machineID", "oauthAccount"):
            self.assertNotIn(k, seed)
        self.assertTrue(os.path.islink(os.path.join(claude, "CLAUDE.md")))
        with open(os.path.join(folder, "proxy"), "w") as f:
            f.write("http://127.0.0.1:9999\n")
        self.assertEqual(cli_providers.main(["init", "go-b", "--proxy", "http://127.0.0.1:1108"]), 0)
        self.assertEqual(providers.provider_value("go-b", "proxy"), "http://127.0.0.1:9999")

    def test_bad_provider_name_and_usage_are_refused(self):
        from aia import cli_providers
        self.assertEqual(cli_providers.main(["init", "../evil"]), 2)
        self.assertEqual(cli_providers.main(["init"]), 2)
        self.assertEqual(cli_providers.main(["what", "go"]), 2)


class ProvidersAuth(Isolated):
    def test_sign_in_commands_name_the_provider_from_the_list_and_call_its_launcher(self):
        from aia import cli_providers
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        log = os.path.join(self.tmp, "calls.log")
        launcher = os.path.join(bindir, "claude-sub")
        with open(launcher, "w") as f:
            f.write('#!/bin/sh\necho "$(basename "$0") $*" >> "%s"\n' % log)
        os.chmod(launcher, 0o755)
        saved = os.environ.get("PATH", "")
        os.environ["PATH"] = bindir + os.pathsep + saved
        self.addCleanup(os.environ.__setitem__, "PATH", saved)
        cfg = {"providers": {"claude": "claude", "sub": "claude-sub"}}
        self.assertEqual(cli_providers.main(["setup-token", "--provider", "sub"], cfg=cfg), 0)
        self.assertEqual(cli_providers.main(["login", "sub"], cfg=cfg), 0)
        self.assertEqual(cli_providers.main(["auth-status", "--provider", "sub"], cfg=cfg), 0)
        with open(log) as f:
            lines = f.read().splitlines()
        self.assertEqual(lines, ["claude-sub setup-token", "claude-sub auth login", "claude-sub auth status"])
        self.assertEqual(cli_providers.main(["setup-token", "--provider", "nope"], cfg=cfg), 2)
        self.assertEqual(cli_providers.main(["setup-token"], cfg=cfg), 2)


class ProvidersList(Isolated):
    """`aia providers ls` — the config `providers` table as rows: alias, program and what the spec resolves."""

    def setUp(self):
        super().setUp()
        self.cfg = {"providers": {"claude": "claude", "aa": "claude-aa", "sub": "claude-sub"},
                    "aa": {"base_url": "https://aa.example/anthropic", "model": "m-aa", "window": 500000}}

    def test_ls_prints_every_alias_with_its_program_and_model(self):
        from aia import cli_providers
        out = io.StringIO()
        with redirect_stdout(out):
            rc = cli_providers.main(["ls"], cfg=self.cfg)
        self.assertEqual(rc, 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0].split()[:3], ["alias", "program", "preset"])
        rows = {l.split()[0]: l for l in lines[1:]}
        self.assertEqual(sorted(rows), ["aa", "claude", "sub"])
        self.assertIn("claude-aa", rows["aa"])
        self.assertIn("m-aa", rows["aa"])
        self.assertIn("https://aa.example/anthropic", rows["aa"])
        self.assertIn("500000", rows["aa"])
        self.assertIn("claude", rows["claude"])

    def test_ls_json_is_the_rows(self):
        from aia import cli_providers
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli_providers.main(["ls", "--json"], cfg=self.cfg), 0)
        rows = {r["alias"]: r for r in json.loads(out.getvalue())}
        self.assertEqual(rows["aa"]["program"], "claude-aa")
        self.assertEqual(rows["aa"]["model"], "m-aa")
        self.assertEqual(rows["aa"]["window"], "500000")
        self.assertIn("sub", rows)

    def test_ls_refuses_an_extra_argument(self):
        from aia import cli_providers
        self.assertEqual(cli_providers.main(["ls", "extra"], cfg=self.cfg), 2)


if __name__ == "__main__":
    unittest.main()
