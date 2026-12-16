"""launch builder — one builder of the `claude` launch: layers (provider profile < tiers row < recipe < explicit flags),
a model's window ceiling from the profile, static checks. Regression of 188f7a5: a second `--settings` replaces the first."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest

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

    def test_requested_window_beats_the_tiers_row(self):
        self.profile()
        b = launch.build(self.cfg([["big", 15, 25, 35, 500000]]), "big", "claude-go", requested_window=300000)
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "300000")
        self.assertEqual({l["key"]: l["layer"] for l in b.layers}["window"], "recipe")

    def test_extra_args_ride_after_settings_and_a_second_settings_is_refused(self):
        self.profile()
        b = launch.build(self.cfg([["big", 1, 2, 3]]), "big", "claude-go", extra_args=["--resume", "S1"])
        self.assertEqual(b.args[0], "--settings")
        self.assertEqual(b.args[2:], ["--resume", "S1"])
        c = launch.build(self.cfg([["big", 1, 2, 3]]), "big", "claude-go", extra_args=["--settings", "{}"])
        self.assertEqual(c.args.count("--settings"), 1)
        self.assertTrue(c.warnings)


class Ceiling(Base):
    def test_above_the_ceiling_is_clamped_with_a_warning(self):
        self.profile()
        b = launch.build(self.cfg([["x", 1, 2, 3, 2000000]]), "x", "claude-go")
        self.assertEqual(self.env(b)["CLAUDE_CODE_MAX_CONTEXT_TOKENS"], "1000000")
        self.assertTrue(any("2000000" in w and "1000000" in w and "m-flash" in w for w in b.warnings), b.warnings)

    def test_below_the_ceiling_is_kept(self):
        self.profile()
        b = launch.build(self.cfg([["x", 1, 2, 3, 300000]]), "x", "claude-go")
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


class StaticChecks(Base):
    def test_a_known_provider_without_a_profile_is_an_error(self):
        b = launch.build(self.cfg(), "x", "claude-go")
        self.assertTrue(any("claude-go" in e for e in b.errors), b.errors)

    def test_an_unlisted_wrapper_is_not_checked(self):
        b = launch.build(self.cfg(), "x", "claude-mybot")
        self.assertEqual(b.errors, [])

    def test_bypass_is_added_once(self):
        self.profile()
        b = launch.build(self.cfg(), "x", "claude-go", bypass=True)
        self.assertEqual(b.args.count(BYPASS), 1)
        c = launch.build(self.cfg(), "x", "claude-go", bypass=True, extra_args=[BYPASS])
        self.assertEqual(c.args.count(BYPASS), 1)

    def test_a_provider_launcher_forbidden_the_bypass_is_an_error(self):
        self.profile()
        b = launch.build(self.cfg(), "x", "claude-go", bypass=False)
        self.assertTrue(any("bypass" in e or BYPASS in e for e in b.errors), b.errors)

    def test_wrapper_adds_satisfies_it_for_the_shell_claude(self):
        cfg = self.cfg(restart={"wrapper_adds": [BYPASS]})
        self.assertNotIn(BYPASS, launch.build(cfg, "x", "claude", bypass=True).args)
        self.assertEqual(launch.build(cfg, "x", "claude", bypass=False).errors, [])

    def test_wrapper_adds_does_not_stand_for_a_provider_launcher(self):
        """restart.py: claude-deepseek adds the flag itself, claude-go does not — the shell wrapper is for `claude` only."""
        self.profile()
        cfg = self.cfg(restart={"wrapper_adds": [BYPASS]})
        self.assertIn(BYPASS, launch.build(cfg, "x", "claude-go", bypass=True).args)
        self.assertTrue(launch.build(cfg, "x", "claude-go", bypass=False).errors)

    def test_anthropic_claude_needs_no_bypass_check(self):
        self.assertEqual(launch.build(self.cfg(), "x", "claude", bypass=False).errors, [])
