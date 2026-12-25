"""The agent manifest's `session` dict is a real layer (session > agent > role > provider/config) and the plugin switches
`plugins` (provider <- manifest <- session) reach the one `--settings` of a launch (docs/agent.md, docs/session-settings.md)."""

from __future__ import annotations

import json
import os
import unittest

from helpers import SID, Isolated

from aia import agent, claude, cli_agent, config, effective, idle, launch, recipe, session_edit, session_settings

from test_agent import Base as AgentBase, cli


class Base(AgentBase):
    def setUp(self):
        super().setUp()
        self.config({"providers": {"claude": "claude", "go": "claude-go"}}, user=True)
        self.provider("go")

    def plugins_of_provider(self, enabled):
        pdir = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "go", "claude")
        self.write(os.path.join(pdir, "settings.json"), json.dumps({"enabledPlugins": enabled}))

    def recipe(self, settings=None, launcher=None):
        rec = {"name": "alpha", "session_id": SID, "cwd": self.project, "agent": None, "kind": "interactive",
               "args": [], "user_set": []}
        if launcher:
            rec["launcher"] = launcher
        if settings:
            rec["settings"] = settings
        recipe._write(rec)

    def build(self, settings=None, **kw):
        return launch.build(self.cfg(), "alpha", "claude-go", settings=settings, **kw)

    def layer(self, built, key):
        return next((l for l in built.layers if l["key"] == key), None)


class Precedence(Base):
    def test_the_manifest_tiers_beat_the_role_row_and_the_config_default(self):
        self.config({"context": {"tiers": [["alpha", 10, 20, 30]], "default_tiers": [5, 6, 7]}}, user=True)
        self.manifest("alpha", {"version": 1, "session": {"tiers": [20, 35, 50]}})
        self.assertEqual(effective.tiers(self.cfg(), "alpha"), ([20, 35, 50], "agent"))
        b = self.build()
        self.assertEqual(self.layer(b, "thresholds"), {"key": "thresholds", "value": "20 35 50", "layer": "agent"})
        self.assertEqual(json.loads(b.settings)["env"]["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"], "50")

    def test_the_session_tiers_beat_the_manifest(self):
        self.manifest("alpha", {"version": 1, "session": {"tiers": [20, 35, 50]}})
        st = {"tiers": [30, 40, 60]}
        self.assertEqual(effective.tiers(self.cfg(), "alpha", settings=st), ([30, 40, 60], "session"))
        self.assertEqual(self.layer(self.build(st), "thresholds")["layer"], "session")

    def test_the_manifest_window_and_model_are_in_the_launch_and_the_session_beats_them(self):
        self.manifest("alpha", {"version": 1, "session": {"window": 500000, "model": "m-small"}})
        b = self.build()
        self.assertEqual(self.layer(b, "window"), {"key": "window", "value": "500000", "layer": "agent"})
        self.assertEqual(self.layer(b, "model")["layer"], "agent")
        self.assertEqual(b.args[b.args.index("--model") + 1], "m-small")
        s = self.build({"window": 300000, "model": "m-flash"})
        self.assertEqual(self.layer(s, "window")["layer"], "session")
        self.assertEqual(s.args[s.args.index("--model") + 1], "m-flash")

    def test_the_manifest_ping_is_a_default_the_session_overrides_key_by_key(self):
        self.manifest("alpha", {"version": 1, "session": {"ping": {"pct": 70, "mode": "force"}, "ping.growth": 1234}})
        self.recipe({"ping": {"pct": 55}})
        p = effective.ping(self.cfg(), "alpha")
        self.assertEqual((p["pct"], p["sources"]["pct"]), (55, "session"))
        self.assertEqual((p["growth"], p["sources"]["growth"]), (1234, "agent"))
        self.assertEqual(p["sources"]["lead"], "config")
        self.assertEqual(idle.mode_of(self.cfg(), {"name": "alpha"}, {}), ("force", "agent"))
        self.recipe({"ping": {"mode": "off"}})
        self.assertEqual(idle.mode_of(self.cfg(), {"name": "alpha"}, {}), ("off", "session"))

    def test_session_show_and_the_window_of_a_session_name_the_agent(self):
        self.manifest("alpha", {"version": 1, "session": {"window": 500000, "tiers": [20, 35, 50]}})
        self.recipe()
        data = session_edit.show("alpha")
        self.assertEqual(data["keys"]["window"]["source"], "agent")
        self.assertEqual(data["keys"]["tiers"]["source"], "agent")
        self.assertIsNone(data["keys"]["window"]["own"])
        self.assertEqual(claude.session_window(self.cfg(), SID, None, 0, "m-flash")[1], "agent")
        self.assertEqual(session_settings.window_of("alpha"), 500000)

    def test_an_invalid_manifest_value_is_skipped_with_a_warning_and_the_launch_goes_on(self):
        self.config({"context": {"tiers": [["alpha", 10, 20, 30]]}}, user=True)
        self.manifest("alpha", {"version": 1, "session": {"tiers": [50, 20, 10], "window": "big", "colour": "red",
                                                          "ping": {"mode": "loud"}}})
        b = self.build()
        self.assertEqual(self.layer(b, "thresholds")["layer"], "tiers")   # the role row, not the bad manifest value
        text = "\n".join(b.warnings)
        for needle in ("session tiers skipped", "session window skipped", "'colour' is not applied",
                       "session ping.mode skipped"):
            self.assertIn(needle, text)
        self.assertEqual(b.errors, [])
        self.recipe()
        self.assertTrue([p for p in agent.view(self.cfg(), "alpha")["problems"] if "tiers skipped" in p])

    def test_no_manifest_changes_nothing(self):
        self.assertEqual(session_settings.agent_layer("alpha", self.cfg()), ({}, []))
        self.assertEqual(effective.tiers(self.cfg(), "alpha", fallback=False)[1], effective.NONE_WORD)


class Plugins(Base):
    def test_the_difference_from_the_providers_map_goes_into_the_one_settings(self):
        self.plugins_of_provider({"a@m": True, "b@m": True, "c@m": False})
        self.manifest("alpha", {"version": 1, "plugins": {"a@m": False, "b@m": True, "c@m": True, "d@m": False}})
        b = self.build({"plugins": {"c@m": False, "e@m": True}})
        data = json.loads(b.settings)
        self.assertEqual(data["enabledPlugins"], {"a@m": False, "e@m": True})   # b: same; c: back to the provider's; d: off = absent
        self.assertEqual(b.args.count("--settings"), 1)
        self.assertEqual([(l["value"], l["layer"]) for l in b.layers if l["key"] == "plugin"],
                         [("a@m=off", "agent"), ("e@m=on", "session")])

    def test_no_difference_leaves_the_launch_unchanged(self):
        self.plugins_of_provider({"a@m": True})
        old = self.build(extra_args=["--effort", "high"])
        self.manifest("alpha", {"version": 1, "plugins": {"a@m": True}})
        new = self.build({"plugins": {"a@m": True}}, extra_args=["--effort", "high"])
        self.assertEqual((new.args, new.settings, new.layers), (old.args, old.settings, old.layers))
        self.assertNotIn("enabledPlugins", new.settings)

    def test_session_set_plugins_on_off_and_dash(self):
        self.plugins_of_provider({"a@m": True})
        self.manifest("alpha", {"version": 1, "plugins": {"a@m": False}})
        self.recipe()
        res = session_edit.apply("alpha", {"plugins.a@m": "on", "plugins.z@m": "off"})
        self.assertEqual(res["errors"], {})
        self.assertEqual(sorted(res["restart"]), ["plugins.a@m", "plugins.z@m"])
        self.assertEqual(session_settings.of("alpha")["plugins"], {"a@m": True, "z@m": False})
        self.assertNotIn("enabledPlugins", self.build(session_settings.of("alpha")).settings or "")   # a on = provider's: no diff
        res = session_edit.apply("alpha", {"plugins.a@m": "-"})
        self.assertEqual(session_settings.of("alpha")["plugins"], {"z@m": False})
        # the value is back to the agent's (off), not the provider's
        self.assertEqual(json.loads(self.build(session_settings.of("alpha")).settings)["enabledPlugins"], {"a@m": False})
        session_edit.apply("alpha", {"plugins.z@m": "-"})
        self.assertNotIn("plugins", session_settings.of("alpha"))

    def test_session_set_refuses_a_bad_plugin_name_or_word_and_writes_nothing(self):
        self.recipe()
        res = session_edit.apply("alpha", {"plugins.nomarket": "on", "plugins.a@m": "maybe", "window": "500000"})
        self.assertEqual(sorted(res["errors"]), ["plugins.a@m", "plugins.nomarket"])
        self.assertEqual(session_settings.of("alpha"), {})

    def test_show_lines_name_the_sources(self):
        self.plugins_of_provider({"a@m": True, "b@m": True})
        self.manifest("alpha", {"version": 1, "plugins": {"a@m": False}})
        self.recipe({"plugins": {"b@m": False}}, launcher="claude-go")
        text = session_edit.render(session_edit.show("alpha"))
        self.assertIn("plugins.a", text)
        self.assertRegex(text, r"plugins\.a\s+off\s+\(agent\)")
        self.assertRegex(text, r"plugins\.b\s+off\s+\(session, own off\)")
        d = agent.view(self.cfg(), "alpha")
        self.assertEqual(d["plugins"]["effective"]["a@m"], {"value": False, "source": "agent", "base": True})
        self.assertEqual(d["plugins"]["effective"]["b@m"], {"value": False, "source": "session", "base": True})
        rc, out, _ = cli("show", "alpha")
        self.assertRegex(out, r"a@m\s+off\s+\(agent\)")
        self.assertRegex(out, r"b@m\s+off\s+\(session\)")

    def test_show_lists_no_difference_when_the_agent_repeats_the_provider(self):
        self.plugins_of_provider({"a@m": False})
        self.manifest("alpha", {"version": 1, "plugins": {"a@m": False}})
        self.recipe(launcher="claude-go")
        rc, out, _ = cli("show", "alpha")
        self.assertIn("a@m", out)
        self.assertNotIn("effective differences", out)

    def test_a_returning_line_does_not_keep_the_old_plugin_switches(self):
        self.plugins_of_provider({"a@m": True})
        self.manifest("alpha", {"version": 1, "plugins": {"a@m": False}})
        old = self.build().settings
        self.assertTrue(launch.generated_settings(old, "claude-go"))
        self.assertIsNone(launch.person_settings(old, ["claude-go"], "", [json.loads(old).get("env") or {}], self.cfg()))


if __name__ == "__main__":
    unittest.main()
