"""launch builder — one builder of the `claude` launch: layers (provider profile < tiers row < recipe < explicit flags),
a model's window ceiling from the profile, static checks. Regression of 188f7a5: a second `--settings` replaces the first."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from aia import launch

BYPASS = "--dangerously-skip-permissions"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="aia-prov-")
        self._old = os.environ.get("AI_DELEGATE_PROVIDERS_DIR")
        os.environ["AI_DELEGATE_PROVIDERS_DIR"] = self.dir

    def tearDown(self):
        if self._old is None:
            os.environ.pop("AI_DELEGATE_PROVIDERS_DIR", None)
        else:
            os.environ["AI_DELEGATE_PROVIDERS_DIR"] = self._old
        shutil.rmtree(self.dir, ignore_errors=True)

    def profile(self, name="go", **over):
        data = {"apiKeyHelper": "helper go", "model": "m-flash",
                "env": {"ANTHROPIC_BASE_URL": "https://p.example/x", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000"},
                "aia": {"max_context": {"m-flash": 1000000, "m-small": 128000}}}
        data.update(over)
        with open(os.path.join(self.dir, name + ".json"), "w") as f:
            json.dump(data, f)

    def cfg(self, rows=None, **more):
        c = {"context": {"tiers": rows or []}, "tab": {"bg_args": [BYPASS]}, "restart": {"wrapper_adds": []},
             "providers": {"claude": "claude", "go": "claude-go"}}
        c.update(more)
        return c

    @staticmethod
    def env(launch_):
        return json.loads(launch_.settings)["env"]


class Layers(Base):
    def test_second_layer_never_replaces_the_first(self):
        self.profile()
        b = launch.build(self.cfg([["big", 15, 25, 35, 500000]]), "big", "claude-go")
        s = json.loads(b.settings)
        self.assertEqual((s["apiKeyHelper"], s["model"]), ("helper go", "m-flash"))
        self.assertEqual(s["env"]["ANTHROPIC_BASE_URL"], "https://p.example/x")
        self.assertEqual(s["env"]["AIA_CONTEXT_TIERS"], "15 25 35")
        self.assertEqual(s["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "500000")
        self.assertEqual(b.args.count("--settings"), 1)

    def test_the_aia_block_never_reaches_settings(self):
        self.profile()
        b = launch.build(self.cfg([["big", 15, 25, 35]]), "big", "claude-go")
        self.assertNotIn("aia", json.loads(b.settings))
        self.assertNotIn("max_context", b.settings)

    def test_plain_claude_without_tiers_has_no_settings(self):
        b = launch.build(self.cfg(), "x", "claude")
        self.assertEqual((b.settings, b.args, b.errors, b.warnings), ("", [], [], []))

    def test_layers_say_who_set_what(self):
        self.profile()
        b = launch.build(self.cfg([["big", 15, 25, 35, 500000]]), "big", "claude-go")
        got = {l["key"]: (l["value"], l["layer"]) for l in b.layers}
        self.assertEqual(got["provider"], ("claude-go", "provider"))
        self.assertEqual(got["model"], ("m-flash", "provider"))
        self.assertEqual(got["window"], ("500000", "tiers"))
        self.assertEqual(got["thresholds"], ("15 25 35", "tiers"))

    def test_extra_args_ride_after_settings(self):
        self.profile()
        b = launch.build(self.cfg([["big", 1, 2, 3]]), "big", "claude-go", extra_args=["--resume", "S1"])
        self.assertEqual(b.args[0], "--settings")
        self.assertEqual(b.args[2:], ["--resume", "S1"])

    def test_an_explicit_inline_settings_is_merged_and_wins(self):
        self.profile()
        explicit = json.dumps({"env": {"AIA_CONTEXT_TIERS": "1 2 3", "MINE": "1"}, "outputStyle": "x"})
        b = launch.build(self.cfg([["big", 15, 25, 35]]), "big", "claude-go", extra_args=["--settings", explicit, "--resume", "S"])
        self.assertEqual(b.args.count("--settings"), 1)
        s = json.loads(b.settings)
        self.assertEqual(s["env"]["AIA_CONTEXT_TIERS"], "1 2 3")           # the explicit layer wins
        self.assertEqual(s["env"]["MINE"], "1")
        self.assertEqual(s["env"]["ANTHROPIC_BASE_URL"], "https://p.example/x")  # deep merge: the profile's keys stay
        self.assertEqual((s["apiKeyHelper"], s["outputStyle"]), ("helper go", "x"))
        self.assertEqual(b.args[-2:], ["--resume", "S"])

    def test_an_explicit_settings_file_and_the_equals_form(self):
        path = os.path.join(self.dir, "s.json")
        with open(path, "w") as f:
            json.dump({"env": {"MINE": "2"}}, f)
        for given in (["--settings", path], ["--settings=" + path]):
            b = launch.build(self.cfg([["big", 15, 25, 35]]), "big", "claude", extra_args=given)
            self.assertEqual(b.args.count("--settings") + sum(a.startswith("--settings=") for a in b.args), 1, b.args)
            self.assertEqual(self.env(b)["MINE"], "2")
            self.assertEqual(self.env(b)["AIA_CONTEXT_TIERS"], "15 25 35")

    def test_a_lone_explicit_settings_stays_as_given(self):
        b = launch.build(self.cfg(), "x", "claude", extra_args=["--settings", '{"a":1}'])
        self.assertEqual(b.args, ["--settings", '{"a":1}'])
        self.assertEqual(b.errors, [])

    def test_an_unreadable_explicit_settings_is_an_error(self):
        for bad in ("/no/such/file.json", "{not json"):
            b = launch.build(self.cfg(), "x", "claude", extra_args=["--settings", bad])
            self.assertTrue(b.errors, bad)

    def test_an_aia_block_alone_does_not_make_us_emit_settings(self):
        """A wrapper that reads the profile itself keeps its own proxy settings: nothing to add, nothing emitted — and the
        warning says the raw profile (with the aia block) goes through."""
        self.profile(aia={"note": "x"}, apiKeyHelper="")
        b = launch.build(self.cfg(), "x", "claude-go", bypass=True)
        self.assertEqual(b.settings, "")
        self.assertTrue(any("raw profile with the aia block" in w for w in b.warnings), b.warnings)

    def test_a_provider_key_helper_blanks_the_account_token(self):
        """The user settings' account token would only warn next to the provider key: the builder blanks it (and the
        recorder does not take that blank for a personal flag)."""
        self.profile()
        b = launch.build(self.cfg(), "x", "claude-go", bypass=True)
        self.assertEqual(json.loads(b.settings)["env"]["CLAUDE_CODE_OAUTH_TOKEN"], "")
        self.assertEqual(json.loads(b.settings)["apiKeyHelper"], "helper go")

    def test_the_aia_block_is_cut_whenever_we_do_emit(self):
        self.profile(aia={"max_context": {"m-flash": 500000}})
        b = launch.build(self.cfg([["x", 1, 2, 3]]), "x", "claude-go", bypass=True)
        self.assertNotIn("aia", json.loads(b.settings))
        self.assertFalse(any("raw profile" in w for w in b.warnings))

    def test_the_aia_block_of_an_explicit_settings_is_cut_too(self):
        self.profile()
        explicit = json.dumps({"env": {"M": "1"}, "aia": {"max_context": {"z": 1}}})
        for args in (["--settings", explicit], ["--settings", explicit, "--settings", '{"a":1}']):
            b = launch.build(self.cfg(), "x", "claude", extra_args=args)
            self.assertNotIn("aia", b.args[b.args.index("--settings") + 1], b.args)
            self.assertEqual(b.args.count("--settings"), 1)

    def test_ceilings_come_from_the_aia_file_first_then_the_block(self):
        self.profile(aia={"max_context": {"m-flash": 111111}})
        b = launch.build(self.cfg([["x", 1, 2, 3, 900000]]), "x", "claude-go", bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "111111")           # the block: the fallback
        with open(os.path.join(self.dir, "go.aia.json"), "w") as f:
            json.dump({"max_context": {"m-flash": 222222}}, f)
        b = launch.build(self.cfg([["x", 1, 2, 3, 900000]]), "x", "claude-go", bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "222222")           # the file wins
        self.assertFalse(any("raw profile" in w for w in b.warnings))

    def test_a_relative_settings_file_is_looked_up_from_the_session_cwd(self):
        sub = os.path.join(self.dir, "wd")
        os.makedirs(sub)
        with open(os.path.join(sub, "rel.json"), "w") as f:
            json.dump({"env": {"REL": "1"}}, f)
        b = launch.build(self.cfg([["x", 1, 2, 3]]), "x", "claude", extra_args=["--settings", "rel.json"], cwd=sub)
        self.assertEqual(self.env(b)["REL"], "1")
        self.assertTrue(launch.build(self.cfg(), "x", "claude", extra_args=["--settings", "rel.json"]).errors)

    def test_a_broken_inline_json_error_does_not_print_the_value(self):
        b = launch.build(self.cfg(), "x", "claude", extra_args=["--settings", '{"token":"sk-SECRET-VALUE" oops}'])
        self.assertTrue(b.errors)
        self.assertNotIn("SECRET", " ".join(b.errors))
        self.assertNotIn("oops", " ".join(b.errors))
        self.assertIn("position", " ".join(b.errors))

    def test_a_model_flag_in_have_picks_the_ceiling(self):
        self.profile(aia={"max_context": {"m1": 500000, "m2": 100000}})
        b = launch.build(self.cfg([["x", 1, 2, 3]]), "x", "claude-go", have=["--model", "m2"], bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "100000")


class OwnProfile(Base):
    def test_the_launchers_proxy_settings_file_is_not_carried_into_a_recipe(self):
        """claude-compat passes its own <providers>/<p>/claude-settings.json (proxy, TZ) as `--settings`; recorded in a recipe it
        outlived a renamed provider folder, and a launcher that sees a `--settings` adds none: no proxy after the return."""
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}):
            own = os.path.join(d, "providers", "old", "claude-settings.json")          # the folder is already gone
            for form in (["--settings", own], ["--settings=" + own]):
                self.assertEqual(launch.carried(form + ["--plugin-dir", "/opt/p"], ("claude-old",)), ["--plugin-dir", "/opt/p"])
            mine = os.path.join(d, "mine", "claude-settings.json")                     # the person's own file stays
            self.assertEqual(launch.carried(["--settings", mine], ("claude-old",)), ["--settings", mine])

    def test_the_launchers_own_profile_as_an_explicit_settings_is_not_a_layer(self):
        self.profile(env={"ANTHROPIC_DEFAULT_SONNET_MODEL": "m-flash",
                          "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000"})
        path = os.path.join(self.dir, "go.json")
        b = launch.build(self.cfg(), "x", "claude-go", extra_args=["--settings", path, "--model", "sonnet"], bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertEqual(b.args.count("--settings"), 1)

    def test_the_own_profile_path_is_recognised_in_the_equals_form_and_relative_to_cwd(self):
        self.profile(env={"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000"})
        b = launch.build(self.cfg([["x", 1, 2, 3, 500000]]), "x", "claude-go", extra_args=["--settings=go.json"],
                         cwd=self.dir, bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "500000")

    def test_a_profile_of_another_provider_still_merges_as_explicit(self):
        self.profile(env={"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000"})
        other = os.path.join(self.dir, "tesla.json")
        with open(other, "w") as f:
            json.dump({"env": {"X": "1"}}, f)
        b = launch.build(self.cfg([["x", 1, 2, 3, 500000]]), "x", "claude-go", extra_args=["--settings", other],
                         bypass=True)
        self.assertEqual(self.env(b)["X"], "1")
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "500000")


class Ceiling(Base):
    def test_above_the_ceiling_is_clamped_with_a_warning(self):
        self.profile()
        b = launch.build(self.cfg([["x", 1, 2, 3, 2000000]]), "x", "claude-go")
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertTrue(any("2000000" in w and "1000000" in w and "m-flash" in w for w in b.warnings), b.warnings)

    def test_below_the_ceiling_is_kept(self):
        self.profile()
        b = launch.build(self.cfg([["x", 1, 2, 3, 300000]]), "x", "claude-go", bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "300000")
        self.assertEqual(b.warnings, [])

    def test_no_ceiling_keeps_the_request_and_says_so(self):
        self.profile(aia={})
        b = launch.build(self.cfg([["x", 1, 2, 3, 2000000]]), "x", "claude-go")
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "2000000")
        self.assertTrue(any("no known ceiling" in w for w in b.warnings), b.warnings)

    def test_no_tiers_window_means_the_ceiling(self):
        self.profile()
        b = launch.build(self.cfg([["x", 1, 2, 3]]), "x", "claude-go")
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")

    def test_no_tiers_row_still_applies_the_ceiling_default(self):
        self.profile()
        b = launch.build(self.cfg(), "x", "claude-go")
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertNotIn("AIA_CONTEXT_TIERS", self.env(b))

    def test_no_ceiling_and_no_window_leaves_the_profiles_own(self):
        self.profile(aia={})
        b = launch.build(self.cfg([["x", 1, 2, 3]]), "x", "claude-go")
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "200000")


class ClaudeRules(Base):
    """An OAuth subscription and plain Claude Code have no ceiling table of their own: the ceiling comes from the
    rules `claude.session_window` knows (a `[1m]` suffix, `context.windows`, the model name rule). A key gateway keeps
    its profile's table — the name rule is not applied there."""

    def setUp(self):
        super().setUp()
        self._prov = os.environ.get("AIA_PROVIDERS_DIR")
        os.environ["AIA_PROVIDERS_DIR"] = os.path.join(self.dir, "none")
        self._path = os.environ.get("PATH", "")
        binp = os.path.join(self.dir, "bin")
        os.makedirs(binp, exist_ok=True)
        p = os.path.join(binp, "claude-claude-ams2")
        with open(p, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(p, 0o755)
        os.environ["PATH"] = binp + os.pathsep + self._path

    def tearDown(self):
        if self._prov is None:
            os.environ.pop("AIA_PROVIDERS_DIR", None)
        else:
            os.environ["AIA_PROVIDERS_DIR"] = self._prov
        os.environ["PATH"] = self._path
        super().tearDown()

    def oauth(self):
        c = self.cfg(providers={"claude": "claude", "claude-ams2": "claude-claude-ams2"},
                     **{"claude-ams2": {"preset": "claude", "oauth": True}})
        c["context"]["windows"] = [["claude-haiku*", 200000], ["claude-sonnet-5*", 1000000]]
        return c

    def test_an_oauth_opus_1m_window_is_kept_without_a_warning(self):
        b = launch.build(self.oauth(), "x", "claude-claude-ams2",
                         settings={"model": "opus[1m]", "window": 1000000}, bypass=True)
        self.assertEqual(b.warnings, [])
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        lay = {l["key"]: (l["value"], l["layer"]) for l in b.layers}
        self.assertEqual(lay["ceiling"], ("1000000", "rule"))
        self.assertEqual(lay["window"], ("1000000", "session"))

    def test_an_oauth_haiku_window_is_clamped_to_200k_with_a_warning(self):
        b = launch.build(self.oauth(), "x", "claude-claude-ams2",
                         settings={"model": "haiku", "window": 1000000}, bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "200000")
        self.assertTrue(any("1000000" in w and "200000" in w and "haiku" in w for w in b.warnings), b.warnings)
        b = launch.build(self.oauth(), "x", "claude-claude-ams2",
                         settings={"model": "claude-haiku-5", "window": 1000000}, bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "200000")

    def test_an_oauth_opus_without_a_window_gets_the_rule_ceiling_and_does_not_warn(self):
        b = launch.build(self.oauth(), "x", "claude-claude-ams2", settings={"model": "opus"}, bypass=True)
        self.assertEqual(b.warnings, [])
        self.assertEqual(b.settings, "")  # Claude Code knows its own window: the builder sets nothing
        lay = {l["key"]: (l["value"], l["layer"]) for l in b.layers}
        self.assertEqual(lay["ceiling"], ("1000000", "rule"))
        self.assertEqual(lay["window"], ("Claude Code", "rule"))

    def test_an_oauth_sonnet_alias_is_unknown_statically_and_is_not_clamped(self):
        b = launch.build(self.oauth(), "x", "claude-claude-ams2",
                         settings={"model": "sonnet", "window": 1000000}, bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertTrue(any("no known ceiling" in w for w in b.warnings), b.warnings)
        b = launch.build(self.oauth(), "x", "claude-claude-ams2", settings={"model": "sonnet"}, bypass=True)
        self.assertEqual(b.warnings, [])
        lay = {l["key"]: (l["value"], l["layer"]) for l in b.layers}
        self.assertNotIn("ceiling", lay)
        self.assertEqual(lay["window"], ("Claude Code", "default"))

    def test_plain_claude_uses_the_same_rules(self):
        c = self.oauth()
        b = launch.build(c, "x", "claude", settings={"model": "opus"}, bypass=True)
        self.assertEqual(b.warnings, [])
        self.assertEqual(b.settings, "")
        lay = {l["key"]: (l["value"], l["layer"]) for l in b.layers}
        self.assertEqual(lay["ceiling"], ("1000000", "rule"))
        self.assertEqual(lay["window"], ("Claude Code", "rule"))
        b = launch.build(c, "x", "claude", settings={"model": "haiku", "window": 1000000}, bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "200000")
        self.assertTrue(any("ceiling of haiku" in w for w in b.warnings), b.warnings)

    def test_the_rule_agrees_with_the_session_window_rules(self):
        from aia import claude
        cfg = self.oauth()
        for m in ("opus", "opus[1m]", "fable", "haiku", "claude-haiku-5", "claude-sonnet-5"):
            self.assertEqual(launch.rule_ceiling(cfg, m), claude.session_window(cfg, "", None, 0, m)[0], m)
            self.assertEqual(claude.session_window(cfg, "", None, 0, m)[1] in ("config", "model"), True, m)
        self.assertIsNone(launch.rule_ceiling(cfg, "sonnet"))

    def test_a_key_provider_keeps_its_table_and_no_name_rule(self):
        self.profile(aia={"max_context": {"m-flash": 1000000}}, model="m-opus",
                     env={"ANTHROPIC_BASE_URL": "https://p.example/x"})
        b = launch.build(self.cfg(), "x", "claude-go", bypass=True)
        self.assertEqual(b.warnings, [])
        lay = {l["key"]: (l["value"], l["layer"]) for l in b.layers}
        self.assertNotIn("ceiling", lay)
        self.assertEqual(lay["window"], ("Claude Code", "default"))

    def test_a_key_provider_warns_about_an_unknown_model_only_when_a_window_is_set(self):
        self.profile(aia={"max_context": {"m-flash": 1000000}}, model="m-other",
                     env={"ANTHROPIC_BASE_URL": "https://p.example/x"})
        b = launch.build(self.cfg([["x", 1, 2, 3, 500000]]), "x", "claude-go", bypass=True)
        self.assertTrue(any("no known ceiling" in w for w in b.warnings), b.warnings)
        b = launch.build(self.cfg(), "x", "claude-go", bypass=True)
        self.assertEqual(b.warnings, [])
        lay = {l["key"]: (l["value"], l["layer"]) for l in b.layers}
        self.assertEqual(lay["window"], ("Claude Code", "default"))

    def test_launch_show_writes_the_source_of_the_ceiling(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from unittest import mock
        from aia import cli_launch, config
        out = io.StringIO()
        with mock.patch.object(config, "load", return_value=self.oauth()), \
                mock.patch("aia.recipe.read", return_value={"launcher": "claude-claude-ams2",
                                                             "settings": {"model": "opus[1m]", "window": 1000000}}), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            rc = cli_launch.main(["show", "x"])
        self.assertEqual(rc, 0)
        self.assertIn("ceiling", out.getvalue())
        self.assertIn("(rule)", out.getvalue())
        self.assertNotIn("warning", out.getvalue())


class ModelFlag(Base):
    def test_the_ceiling_is_the_ceiling_of_the_model_flag(self):
        self.profile()
        b = launch.build(self.cfg([["x", 1, 2, 3, 500000]]), "x", "claude-go", extra_args=["--model", "m-small", "p"])
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "128000")
        self.assertTrue(any("m-small" in w for w in b.warnings), b.warnings)

    def test_a_model_alias_resolves_to_the_profiles_model_and_keeps_its_ceiling(self):
        self.profile(env={"ANTHROPIC_DEFAULT_SONNET_MODEL": "m-flash",
                          "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000"})
        b = launch.build(self.cfg(), "x", "claude-go", extra_args=["--model", "sonnet"], bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertEqual([l["value"] for l in b.layers if l["key"] == "model"], ["m-flash"])
        self.assertEqual(b.warnings, [])

    def test_an_alias_the_profile_does_not_map_stays_and_is_not_checked(self):
        self.profile()
        b = launch.build(self.cfg(), "x", "claude-go", extra_args=["--model", "sonnet"], bypass=True)
        self.assertEqual(json.loads(b.settings)["env"]["CLAUDE_CODE_OAUTH_TOKEN"], "")
        self.assertTrue(any("sonnet" in w and "no known ceiling" in w for w in b.warnings), b.warnings)


class StaticChecks(Base):
    def test_a_listed_provider_without_a_profile_is_a_warning_not_an_error(self):
        b = launch.build(self.cfg(), "x", "claude-go")
        self.assertEqual(b.errors, [])
        self.assertTrue(any("claude-go" in w for w in b.warnings), b.warnings)

    def test_wrappers_without_a_profile_start(self):
        for prog in ("claude-flash", "claude-local", "claude-deepseek", "/opt/bin/claude-mybot"):
            cfg = self.cfg(providers={"claude": "claude", "flash": "claude-flash", "local": "claude-local",
                                      "deepseek": "claude-deepseek"})
            self.assertEqual(launch.build(cfg, "x", prog, bypass=True).errors, [], prog)

    def test_bypass_is_added_once(self):
        self.profile()
        b = launch.build(self.cfg(), "x", "claude-go", bypass=True)
        self.assertEqual(b.args.count(BYPASS), 1)
        c = launch.build(self.cfg(), "x", "claude-go", bypass=True, extra_args=[BYPASS])
        self.assertEqual(c.args.count(BYPASS), 1)

    def test_a_provider_launcher_without_the_flag_is_a_warning_and_strict_makes_it_an_error(self):
        self.profile()
        b = launch.build(self.cfg(), "x", "claude-go")
        self.assertEqual(b.errors, [])
        self.assertTrue(any(BYPASS in w for w in b.warnings), b.warnings)
        s = launch.build(self.cfg(), "x", "claude-go", strict=True)
        self.assertTrue(any(BYPASS in e for e in s.errors), s.errors)
        self.assertEqual(launch.build(self.cfg(), "x", "claude-go", strict=True, extra_args=[BYPASS]).errors, [])
        self.assertEqual(launch.build(self.cfg(), "x", "claude-go", strict=True, bypass=True).errors, [])

    def test_a_missing_flag_that_the_live_command_had_is_the_strict_case(self):
        self.profile()
        self.assertTrue(launch.build(self.cfg(), "x", "claude-go", strict=True).errors)
        self.assertEqual(launch.build(self.cfg(), "x", "claude-go", strict=False).errors, [])

    def test_no_complaint_where_the_config_does_not_want_bypass_or_there_is_no_profile(self):
        self.profile()
        cfg = self.cfg()
        cfg["tab"]["bg_args"] = []
        self.assertEqual(launch.build(cfg, "x", "claude-go", strict=True).errors, [])
        self.assertEqual(launch.build(self.cfg(), "x", "claude-deepseek", strict=True).errors, [])

    def test_the_shell_wrapper_covers_plain_claude_only_when_typed_in_a_shell(self):
        cfg = self.cfg(restart={"wrapper_adds": [BYPASS]})
        self.assertIn(BYPASS, launch.build(cfg, "x", "claude", bypass=True).args)                    # a binary started directly
        self.assertNotIn(BYPASS, launch.build(cfg, "x", "claude", bypass=True, via_shell=True).args)  # the shell's `claude` adds it
        self.profile()
        self.assertIn(BYPASS, launch.build(cfg, "x", "claude-go", bypass=True, via_shell=True).args)  # claude-go does not


class CompatProvider(Base):
    """A config-driven provider launcher (claude-minimax → bin/claude-compat) has no profile file: the builder makes
    its profile from the config object — the gateway env, the model, the window ceiling and an apiKeyHelper."""

    def setUp(self):
        super().setUp()
        binp = os.path.join(self.dir, "bin")
        os.makedirs(binp, exist_ok=True)
        p = os.path.join(binp, "claude-minimax")
        with open(p, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(p, 0o755)
        self._path = os.environ.get("PATH", "")
        os.environ["PATH"] = binp + os.pathsep + self._path

    def tearDown(self):
        os.environ["PATH"] = self._path
        super().tearDown()

    def mini(self):
        return self.cfg(providers={"claude": "claude", "minimax": "claude-minimax"},
                        minimax={"key_file": "/x/key.env", "key_var": "MINIMAX_SUB_KEY",
                                 "base_url": "https://api.minimax.io/anthropic", "model": "DeepSeek-Flash",
                                 "window": 400000, "models": ["DeepSeek-Flash", "MiniMax-M4"]})

    def test_a_config_driven_provider_gets_a_profile_layer_no_warning_and_its_ceiling(self):
        b = launch.build(self.mini(), "x", "claude-minimax", bypass=True)
        self.assertEqual((b.errors, b.warnings), ([], []))
        s = json.loads(b.settings)
        self.assertEqual(s["model"], "DeepSeek-Flash")
        self.assertTrue(s["apiKeyHelper"].endswith("claude-minimax --aia-key"), s["apiKeyHelper"])
        self.assertEqual(s["env"]["ANTHROPIC_BASE_URL"], "https://api.minimax.io/anthropic")
        self.assertEqual(s["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"], "DeepSeek-Flash")
        self.assertEqual(s["env"]["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"], "1")
        self.assertEqual(s["env"]["CLAUDE_CODE_OAUTH_TOKEN"], "")      # the provider's key wins over an account token
        self.assertEqual(s["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "400000")
        self.assertNotIn("aia", s)                                       # ceilings never reach the settings

    def test_a_bigger_requested_window_is_clamped_to_the_objects_ceiling(self):
        b = launch.build(self.mini(), "big", "claude-minimax", settings={"window": 1000000}, bypass=True)
        self.assertTrue(any("ceiling of DeepSeek-Flash" in w for w in b.warnings), b.warnings)
        self.assertEqual(json.loads(b.settings)["env"]["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "400000")

    def test_the_synthesized_snapshot_is_not_taken_as_the_persons_settings(self):
        cfg = self.mini()
        snap = launch.build(cfg, "x", "claude-minimax", bypass=True).settings
        got = launch.person_settings(snap, ["claude-minimax", "claude"], "", {"AIA_CONTEXT_TIERS": "1 2 3"}, cfg=cfg)
        self.assertNotIn("ANTHROPIC_BASE_URL", got or "")
        self.assertNotIn("apiKeyHelper", got or "")
        self.assertNotIn("DeepSeek-Flash", got or "")


class SessionSettings(Base):
    def test_session_tiers_override_the_role_row(self):
        self.profile()
        b = launch.build(self.cfg([["big", 15, 25, 35]]), "big", "claude-go",
                         settings={"tiers": [20, 40, 60]}, bypass=True)
        self.assertEqual(self.env(b)["AIA_CONTEXT_TIERS"], "20 40 60")
        self.assertEqual(self.env(b)["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"], "60")
        layers = {l["key"]: (l["value"], l["layer"]) for l in b.layers}
        self.assertEqual(layers["thresholds"], ("20 40 60", "session"))

    def test_invalid_session_tiers_fall_back_to_the_role_row(self):
        self.profile()
        b = launch.build(self.cfg([["big", 15, 25, 35]]), "big", "claude-go",
                         settings={"tiers": [50, 20, 30]}, bypass=True)
        self.assertEqual(self.env(b)["AIA_CONTEXT_TIERS"], "15 25 35")
        self.assertEqual({l["key"]: l["layer"] for l in b.layers}["thresholds"], "tiers")

    def test_session_window_overrides_the_tiers_window(self):
        self.profile()
        b = launch.build(self.cfg([["big", 15, 25, 35, 500000]]), "big", "claude-go",
                         settings={"window": 800000}, bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "800000")
        self.assertEqual({l["key"]: (l["value"], l["layer"]) for l in b.layers}["window"], ("800000", "session"))

    def test_session_window_above_the_ceiling_is_clamped_with_a_warning(self):
        self.profile()
        b = launch.build(self.cfg([["big", 15, 25, 35, 500000]]), "big", "claude-go",
                         settings={"window": 2000000}, bypass=True)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertTrue(any("2000000" in w and "1000000" in w and "m-flash" in w for w in b.warnings), b.warnings)

    def test_explicit_settings_still_come_last(self):
        self.profile()
        explicit = json.dumps({"env": {"AIA_CONTEXT_TIERS": "1 2 3"}})
        b = launch.build(self.cfg([["big", 15, 25, 35]]), "big", "claude-go",
                         settings={"tiers": [20, 40, 60], "window": 800000},
                         extra_args=["--settings", explicit], bypass=True)
        self.assertEqual(self.env(b)["AIA_CONTEXT_TIERS"], "1 2 3")
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "800000")


class Cli(Base):
    def run_cli(self, mod, argv, **kw):
        import io
        from contextlib import redirect_stderr, redirect_stdout
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = mod.main(argv, **kw)
        return rc, out.getvalue(), err.getvalue()

    def test_launch_show_prints_layers_and_warnings_without_secrets(self):
        from unittest import mock
        from aia import cli_launch, config
        self.profile()
        cfg = self.cfg([["big", 15, 25, 35, 2000000]])
        with mock.patch.object(config, "load", return_value=cfg), \
                mock.patch("aia.recipe.read", return_value={"launcher": "claude-go"}):
            rc, out, _ = self.run_cli(cli_launch, ["show", "big"])
        self.assertEqual(rc, 0)
        self.assertIn("window", out)
        self.assertIn("1000000", out)
        self.assertIn("ceiling of m-flash", out)
        self.assertNotIn("helper go", out)

    def test_launch_show_of_a_launcher_without_a_profile_warns(self):
        from unittest import mock
        from aia import cli_launch, config
        with mock.patch.object(config, "load", return_value=self.cfg()), \
                mock.patch("aia.recipe.read", return_value={"launcher": "claude-go"}):
            rc, out, _ = self.run_cli(cli_launch, ["show", "x"])
        self.assertEqual(rc, 0)
        self.assertIn("no provider profile", out)

    def test_providers_limits_prints_a_diff_and_writes_nothing(self):
        from aia import cli_providers
        self.profile()
        before = open(os.path.join(self.dir, "go.json")).read()
        remote = {"data": [{"id": "m-flash", "limit": {"context": 1000000}}, {"id": "m-small", "limit": {"context": 131072}},
                           {"id": "m-new", "limit": {"context": 64000}}]}
        rc, out, _ = self.run_cli(cli_providers, ["limits", "go"], cfg=self.cfg(), fetch=lambda url, key: (remote, None))
        self.assertEqual(rc, 0)
        lines = {l.split()[0]: l for l in out.splitlines() if l.split()}
        self.assertIn("same", lines["m-flash"])
        self.assertIn("differs", lines["m-small"])
        self.assertIn("131072", lines["m-small"])
        self.assertIn("missing", lines["m-new"])
        self.assertEqual(open(os.path.join(self.dir, "go.json")).read(), before)

    def test_providers_limits_asks_the_models_url_of_the_profile(self):
        from aia import cli_providers
        self.profile()
        asked = []
        self.run_cli(cli_providers, ["limits", "go"], cfg=self.cfg(), fetch=lambda url, key: asked.append(url) or ({"data": []}, None))
        self.assertEqual(asked, ["https://p.example/x/v1/models"])

    def test_providers_limits_unknown_provider_and_fetch_error(self):
        from aia import cli_providers
        self.assertEqual(self.run_cli(cli_providers, ["limits", "nosuch"], cfg=self.cfg())[0], 2)
        self.profile()
        rc, _, err = self.run_cli(cli_providers, ["limits", "go"], cfg=self.cfg(), fetch=lambda u, k: (None, "timeout"))
        self.assertEqual(rc, 1)
        self.assertIn("timeout", err)

    def test_the_models_address_of_go_has_no_anthropic_suffix(self):
        from aia import cli_providers
        self.profile(env={"ANTHROPIC_BASE_URL": "https://opencode.ai/inference/go/anthropic"})
        asked = []
        self.run_cli(cli_providers, ["limits", "go"], cfg=self.cfg(), fetch=lambda url, key: asked.append(url) or ({"data": []}, None))
        self.assertEqual(asked, ["https://opencode.ai/inference/go/v1/models"])
        self.profile(env={"ANTHROPIC_BASE_URL": "https://h.example/x/v1/anthropic"})
        asked.clear()
        self.run_cli(cli_providers, ["limits", "go"], cfg=self.cfg(), fetch=lambda url, key: asked.append(url) or ({"data": []}, None))
        self.assertEqual(asked, ["https://h.example/x/v1/models"])

    def test_limits_hints_at_the_aia_file_and_reads_it(self):
        from aia import cli_providers
        self.profile()
        remote = {"data": [{"id": "m-flash", "limit": {"context": 1000000}}]}
        rc, out, _ = self.run_cli(cli_providers, ["limits", "go"], cfg=self.cfg(), fetch=lambda u, k: (remote, None))
        self.assertIn("go.aia.json", out)
        with open(os.path.join(self.dir, "go.aia.json"), "w") as f:
            json.dump({"max_context": {"m-flash": 7}}, f)
        rc, out, _ = self.run_cli(cli_providers, ["limits", "go"], cfg=self.cfg(), fetch=lambda u, k: (remote, None))
        self.assertIn("differs", out)

    def test_an_explicit_models_url_in_the_profile_wins(self):
        from aia import cli_providers
        self.profile(aia={"models_url": "https://m.example/list"})
        asked = []
        self.run_cli(cli_providers, ["limits", "go"], cfg=self.cfg(), fetch=lambda url, key: asked.append(url) or ({"data": []}, None))
        self.assertEqual(asked, ["https://m.example/list"])

    def test_a_non_numeric_ceiling_does_not_crash(self):
        from aia import cli_providers
        self.profile(aia={"max_context": {"m-flash": "lots"}})
        rc, out, _ = self.run_cli(cli_providers, ["limits", "go"], cfg=self.cfg(),
                                  fetch=lambda u, k: ({"data": [{"id": "m-flash", "limit": {"context": 5}}]}, None))
        self.assertEqual(rc, 0)
        self.assertIn("differs", out)

    def test_launch_show_has_the_bypass_row(self):
        from unittest import mock
        from aia import cli_launch, config
        self.profile()
        with mock.patch.object(config, "load", return_value=self.cfg()), \
                mock.patch("aia.recipe.read", return_value={"launcher": "claude-go", "args": [BYPASS]}):
            rc, out, _ = self.run_cli(cli_launch, ["show", "x"])
        self.assertIn("bypass", out)
        self.assertEqual(rc, 0)


class SessionModel(Base):
    """The session's own `model` setting: a layer between the provider's model and an explicit `--model`."""

    def layer(self, b, key="model"):
        return [(l["value"], l["layer"]) for l in b.layers if l["key"] == key]

    def test_the_session_model_is_a_layer_and_the_builder_adds_the_flag_once(self):
        self.profile()
        b = launch.build(self.cfg(), "x", "claude-go", settings={"model": "m-small"}, bypass=True)
        self.assertEqual(self.layer(b), [("m-small", "session")])
        self.assertEqual(b.args.count("--model"), 1)
        self.assertEqual(b.args[b.args.index("--model") + 1], "m-small")

    def test_its_ceiling_is_the_window_ceiling(self):
        self.profile()
        b = launch.build(self.cfg([["x", 1, 2, 3, 500000]]), "x", "claude-go", settings={"model": "m-small"})
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "128000")
        self.assertTrue(any("m-small" in w for w in b.warnings), b.warnings)

    def test_an_explicit_model_flag_wins_and_is_not_doubled(self):
        self.profile()
        b = launch.build(self.cfg(), "x", "claude-go", settings={"model": "m-small"},
                         extra_args=["--model", "m-flash", "p"])
        self.assertEqual(self.layer(b), [("m-flash", "flag")])
        self.assertEqual(b.args.count("--model"), 1)
        self.assertEqual(b.args[b.args.index("--model") + 1], "m-flash")
        b = launch.build(self.cfg(), "x", "claude-go", settings={"model": "m-small"}, have=["--model", "m-flash"])
        self.assertEqual(self.layer(b), [("m-flash", "flag")])
        self.assertNotIn("--model", b.args)

    def test_an_alias_resolves_for_the_ceiling_but_the_flag_keeps_the_alias(self):
        self.profile(env={"ANTHROPIC_DEFAULT_SONNET_MODEL": "m-small", "CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000"})
        b = launch.build(self.cfg(), "x", "claude-go", settings={"model": "sonnet"})
        self.assertEqual(self.layer(b), [("m-small", "session")])
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "128000")
        self.assertEqual(b.args[b.args.index("--model") + 1], "sonnet")

    def test_no_session_model_nothing_added_and_a_bad_one_is_ignored(self):
        self.profile()
        for s in (None, {}, {"model": "bad model"}, {"model": 5}):
            b = launch.build(self.cfg(), "x", "claude-go", settings=s)
            self.assertNotIn("--model", b.args, s)
            self.assertEqual(self.layer(b), [("m-flash", "provider")])


class Carried(Base):
    """What a live command line hands to the next launch: all but the OWNED set (the constant in `launch`)."""

    def test_the_owned_set_is_named_in_one_place(self):
        self.assertEqual(launch.OWNED, launch.ALWAYS_REBUILT | launch.REBUILT_IF_DERIVED | launch.IDENTITY)
        self.assertEqual(launch.ALWAYS_REBUILT, {"--session-id", "--resume", "-r", "--continue", "-c"})
        self.assertEqual(launch.REBUILT_IF_DERIVED, {"--settings", "--model"})
        self.assertEqual(launch.IDENTITY, {"-n", "--name", "--agent"})

    def test_the_conversation_flags_and_the_prompt_are_never_carried(self):
        got = launch.carried(["-c", "--continue", "-r", "R1", "--resume=R2", "--session-id", "X", "--session-id=Y",
                              "--add-dir", "/a b", "--verbose", "prompt"])
        self.assertEqual(got, ["--add-dir", "/a b", "--verbose"])

    def test_a_bare_resume_does_not_eat_the_next_flag(self):
        self.assertEqual(launch.carried(["--resume", "--verbose"]), ["--verbose"])

    def test_an_unknown_flag_is_kept_and_a_bare_flag_once(self):
        self.assertEqual(launch.carried(["--brand-new", "--brand-new", "-n", "x"]), ["--brand-new", "-n", "x"])

    def test_the_model_is_carried_unless_it_is_declared_elsewhere(self):
        self.assertEqual(launch.carried(["--model", "a", "--verbose"]), ["--model", "a", "--verbose"])
        self.assertEqual(launch.carried(["--model", "a", "--model=b", "--verbose"], drop_model=True), ["--verbose"])

    def test_only_a_derived_settings_is_dropped(self):
        self.profile("go")
        prof = os.path.join(self.dir, "go.json")
        mine = '{"permissions":{"allow":["Bash(ls)"]}}'
        got = launch.carried(["--settings", prof, "--settings", mine, "--settings=" + prof, "--settings=" + mine])
        self.assertEqual(got, ["--settings", mine, "--settings=" + mine])

    def test_wrapper_flags_are_left_to_the_wrapper(self):
        self.assertEqual(launch.carried(["--dangerously-skip-permissions", "--x"], wrapper={"--dangerously-skip-permissions"}),
                         ["--x"])

    def test_the_value_flags_of_claude_help_are_known(self):
        for f in ("--allowedTools", "--allowed-tools", "--disallowedTools", "--disallowed-tools", "--tools", "--effort",
                  "--agents", "--debug-file", "--json-schema", "--max-budget-usd", "--file", "--plugin-url",
                  "--permission-mode", "--permissionMode", "--append-system-prompt", "--appendSystemPrompt", "--add-dir",
                  "--addDir", "--mcp-config", "--mcpConfig"):
            self.assertIn(f, launch.TAKES, f)
        self.assertLessEqual({"--add-dir", "--tools", "--file", "--allowedTools"}, launch.TAKES_MANY)

    def test_a_flag_with_several_values_takes_them_all_and_stops_at_a_flag(self):
        self.assertEqual(launch.carried(["--add-dir", "/a", "/b", "--verbose", "--effort", "high", "x"]),
                         ["--add-dir", "/a", "/b", "--verbose", "--effort", "high"])

    def test_a_value_flag_before_a_flag_or_at_the_end_is_skipped_and_reported(self):
        skipped = []
        self.assertEqual(launch.carried(["--effort", "--verbose", "--model"], skipped=skipped), ["--verbose"])
        self.assertEqual(skipped, ["--effort", "--model"])

    def test_an_optional_value_flag_keeps_its_value_and_alone_it_is_bare(self):
        self.assertEqual(launch.carried(["-d", "api", "--debug", "--verbose", "--worktree", "wt-x", "--from-pr", "123", "prompt"]),
                         ["-d", "api", "--debug", "--verbose", "--worktree", "wt-x", "--from-pr", "123"])
        self.assertEqual(launch.carried(["--worktree"]), ["--worktree"])

    def test_the_optional_value_flags_of_claude_help_are_known(self):
        for f in ("-d", "--debug", "--cloud", "--from-pr", "--prompt-suggestions", "--promptSuggestions",
                  "--remote-control", "--remoteControl", "--teleport", "-w", "--worktree"):
            self.assertIn(f, launch.OPTIONAL, f)
        self.assertNotIn("--resume", launch.OPTIONAL)       # rebuilt from the session id, not carried
        self.assertNotIn("-r", launch.OPTIONAL)

    def test_the_persons_part_of_an_inline_settings(self):
        self.profile("go")
        merged = json.dumps({"apiKeyHelper": "helper go", "model": "m-flash", "env": {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "200000",
                             "ANTHROPIC_BASE_URL": "https://p.example/x", "MINE": "1", "AIA_CONTEXT_TIERS": "1 2 3"},
                             "permissions": {"a": 1}})
        got = launch.person_settings(merged, ["claude-go", "claude"], "", {"AIA_CONTEXT_TIERS": "1 2 3"})
        self.assertEqual(json.loads(got), {"env": {"MINE": "1"}, "permissions": {"a": 1}})
        # a value other than the builder's / the profile's is the person's, a key the builder would not set too
        got = launch.person_settings(merged, ["claude-go"], "", {"AIA_CONTEXT_TIERS": "9 9 9"})
        self.assertEqual(json.loads(got)["env"], {"MINE": "1", "AIA_CONTEXT_TIERS": "1 2 3"})
        snap = '{"env":{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE":"50"}}'
        self.assertIsNone(launch.person_settings(snap, ["claude"], "", [{"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "50"}]))
        self.assertEqual(launch.person_settings(snap, ["claude"], "", {}), snap)
        self.assertEqual(launch.person_settings("/p/mine.json", ["claude"]), "/p/mine.json")
