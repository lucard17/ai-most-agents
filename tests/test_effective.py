"""`aia.effective` — a session's window, thresholds and ping settings are computed in ONE place, and the hook, idle,
stats, the launch builder and every show agree on value and source word (docs/session-settings.md)."""

from __future__ import annotations

import io
import json
import os
import unittest
from contextlib import redirect_stdout

from helpers import SID, Isolated
from test_session_window import answer, run_budget

from aia import config, effective, idle, launch, recipe, session_config, session_edit, session_settings, stats

RESTART = "takes effect in Claude Code after a restart: aia restart run probe"


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.named(SID, "probe")

    def cfg(self, **extra):
        self.config(dict({"context": {"tiers": [["probe", 10, 20, 30, 500000]]}}, **extra))
        return config.load(self.project)

    def recipe(self, kind="interactive", **settings):
        recipe._write({"name": "probe", "session_id": SID, "cwd": self.project, "agent": None, "kind": kind,
                       "args": [], "user_set": [], "settings": settings})


class TiersOrder(Base):
    def test_session_beats_role_beats_process_beats_config(self):
        cfg = self.cfg()
        cfg["context"]["default_tiers"] = [60, 75]
        self.assertEqual(effective.tiers(cfg, "nobody"), ([60, 75, 0], "config"))
        os.environ["AIA_CONTEXT_TIERS"] = "1 2 3"
        self.assertEqual(effective.tiers(cfg, "nobody"), ([1, 2, 3], "process"))
        self.assertEqual(effective.tiers(cfg, "probe"), ([10, 20, 30], "role"))
        self.recipe(tiers=[20, 35, 50])
        self.assertEqual(effective.tiers(cfg, "probe"), ([20, 35, 50], "session"))
        self.assertEqual(effective.tiers(cfg, SID), ([20, 35, 50], "session"), "a session id finds its recipe")

    def test_no_fallback_and_no_env(self):
        cfg = self.cfg()
        cfg["context"]["default_tiers"] = [60, 75, 90]
        os.environ["AIA_CONTEXT_TIERS"] = "1 2 3"
        self.assertEqual(effective.tiers(cfg, "nobody", fallback=False), (None, effective.NONE_WORD))
        self.assertEqual(effective.tiers(cfg, "nobody", env=False), ([60, 75, 90], "config"))
        del cfg["context"]["default_tiers"]
        os.environ.pop("AIA_CONTEXT_TIERS")
        self.assertEqual(effective.tiers(cfg, "nobody"), (None, "Claude Code default"))

    def test_the_describe_line_is_the_same_for_every_show(self):
        cfg = self.cfg()
        self.assertEqual(effective.describe_tiers(cfg, "probe"), "10/20/30 % (role)")
        self.recipe(tiers=[20, 35, 50])
        self.assertEqual(effective.describe_tiers(cfg, "probe"), "20/35/50 % (session)")
        self.assertEqual(session_config._tiers_show(cfg, "probe"), "20/35/50 % (session)")
        self.assertEqual(effective.describe_tiers(cfg, "nobody"), "Claude Code default")


class AllCallersAgree(Base):
    """One config + one session setting -> the hook, idle, stats, the launch builder and `session show` say the same."""

    def world_row(self):
        self.transcript(SID, [{"type": "custom-title", "customTitle": "probe"}, answer(300000)])
        self.world["agents"] = [{"kind": "background", "name": "probe", "status": "idle", "sessionId": SID}]
        self.save_world()

    def stats_row(self):
        out = io.StringIO()
        with redirect_stdout(out):
            stats.main(["--since", "2026-11-27", "--json", "--all"])
        return json.loads(out.getvalue())[0]

    def test_session_settings(self):
        cfg = self.cfg()
        self.recipe(kind="background", tiers=[20, 35, 50], window=600000)
        self.world_row()
        # the hook: 300000 of 600000 = 50 % >= the session's require tier 35
        self.assertIn("Context 50 % (threshold 35 %)", run_budget())
        # idle and stats
        self.assertEqual(idle.usage(cfg, SID, None)["window"], 600000)
        row = self.stats_row()
        self.assertEqual((row["window"], row["window_source"], row["tiers"], row["autocompact_pct"]),
                         (600000, "session", "20 35", 50))
        # the launch builder
        b = launch.build(cfg, "probe", "claude", settings=session_settings.of("probe"))
        layers = {l["key"]: (l["value"], l["layer"]) for l in b.layers}
        self.assertEqual(layers["thresholds"], ("20 35 50", "session"))
        self.assertEqual(layers["window"], ("600000", "session"))
        # `aia session show`
        keys = session_edit.show("probe")["keys"]
        self.assertEqual((keys["tiers"]["value"], keys["tiers"]["source"]), ([20, 35, 50], "session"))
        self.assertEqual((keys["window"]["value"], keys["window"]["source"]), (600000, "session"))
        self.assertEqual(effective.tiers(cfg, SID), ([20, 35, 50], "session"))

    def test_role_row(self):
        cfg = self.cfg()
        self.recipe(kind="background")
        self.world_row()
        # the hook has no AIA_CONTEXT_TIERS here: the role row answers all the same (200000 window: 150 % of 30)
        self.assertIn("(threshold 20 %)", run_budget())
        row = self.stats_row()
        self.assertEqual((row["tiers"], row["autocompact_pct"]), ("10 20", 30))
        layers = {l["key"]: (l["value"], l["layer"]) for l in
                  launch.build(cfg, "probe", "claude", settings=session_settings.of("probe")).layers}
        self.assertEqual(layers["thresholds"], ("10 20 30", "tiers"))
        keys = session_edit.show("probe")["keys"]
        self.assertEqual((keys["tiers"]["value"], keys["tiers"]["source"]), ([10, 20, 30], "role"))
        self.assertEqual(effective.tiers(cfg, SID), ([10, 20, 30], "role"))


class Ping(Base):
    def test_the_defaults_live_in_one_place(self):
        old = config.DEFAULTS["idle"]["lead"]
        config.DEFAULTS["idle"]["lead"] = 123
        self.addCleanup(config.DEFAULTS["idle"].__setitem__, "lead", old)
        cfg = config.load(self.project)
        self.recipe(ping={"pct": 55})
        pg = effective.ping(cfg, "probe")
        self.assertEqual((pg["pct"], pg["lead"], pg["sources"]["pct"], pg["sources"]["lead"]),
                         (55, 123, "session", "config"))
        self.assertIn("lead=123 (config)", session_config._ping_show(cfg, "probe", SID))
        self.assertIn("pct=55 (session)", session_config._ping_show(cfg, "probe", SID))
        keys = session_edit.show("probe")["keys"]
        self.assertEqual((keys["ping.lead"]["value"], keys["ping.pct"]["value"]), (123, 55))

    def test_tokens_default_is_a_share_of_the_window(self):
        cfg = config.load(self.project)
        pg = effective.ping(cfg, "probe")
        self.assertEqual((pg["tokens"], pg["tokens_pct"]), (None, 50))
        self.assertIn("tokens=50% window (config)", session_config._ping_show(cfg, "probe", SID))
        self.assertEqual(idle._token_threshold(pg, 1_000_000, None), 500000)
        self.assertEqual(idle._token_threshold(pg, 1_000_000, 70000), 70000)


class RestartNote(Base):
    """Bug 4: `window` and `tiers` reach the hooks at once but Claude Code only at its next start — the reply says so."""

    def say(self, prompt):
        return session_config.handle({"session_id": SID, "prompt": prompt, "cwd": self.project})

    def test_session_config_says_a_restart_is_needed(self):
        self.recipe()
        for prompt in ("/session-config window 700000", "/session-config tiers 20 35 50",
                       "/session-config window default", "/session-config tiers default"):
            self.assertIn(RESTART, self.say(prompt), prompt)
        self.assertNotIn("restart", self.say("/session-config ping pct 60"))

    def test_session_set_says_it_too(self):
        self.recipe()
        out, err = io.StringIO(), io.StringIO()
        from contextlib import redirect_stderr
        with redirect_stdout(out), redirect_stderr(err):
            rc = session_edit.main(["set", "probe", "window=700000"])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertIn(RESTART, out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            session_edit.main(["set", "probe", "ping.pct=60"])
        self.assertNotIn("aia restart run", out.getvalue())


if __name__ == "__main__":
    unittest.main()
