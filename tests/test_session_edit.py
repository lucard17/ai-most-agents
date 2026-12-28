"""`aia session show|set` and `session_edit` — the one place that validates and writes a session's configuration."""

from __future__ import annotations

import io
import json
import os
import stat
import unittest
from contextlib import redirect_stderr, redirect_stdout

from helpers import SID, Isolated

from aia import config, home, recipe, reply_shape, session_edit, session_settings
from aia import session_config as session_config_mod

BRIDGE = """#!/bin/sh
echo "$@" >> "%(log)s"
if [ "$1 $2" = "inbox mode" ]; then
  if [ -n "$4" ]; then echo "$4" > "%(state)s"; echo "$4"; else cat "%(state)s" 2>/dev/null || echo chat; fi
  exit 0
fi
echo "ok $*"
"""


def cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = session_edit.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, "pbin")
        os.makedirs(self.bin)
        for n in ("claude-go", "claude-bot-x"):
            p = os.path.join(self.bin, n)
            self.write(p, "#!/bin/sh\nexit 0\n")
            os.chmod(p, stat.S_IRWXU)
        old = os.environ["PATH"]
        os.environ["PATH"] = self.bin + os.pathsep + old
        self.addCleanup(os.environ.__setitem__, "PATH", old)
        self.config({"providers": {"claude": "claude", "go": "claude-go"},
                     "protected_launcher_prefixes": ["claude-bot-"]}, user=True)
        self.provider("go", model="m-flash", aia={"max_context": {"m-flash": 1000000, "m-small": 128000}})
        self.bridge_log = os.path.join(self.tmp, "bridge.log")
        self.bridge_state = os.path.join(self.tmp, "bridge.mode")
        path = os.path.join(self.tmp, "aimost")
        self.write(path, BRIDGE % {"log": self.bridge_log, "state": self.bridge_state})
        os.chmod(path, 0o755)
        os.environ["AIA_AIMOST"] = path
        self.rec("probe")

    def rec(self, name, **more):
        data = {"name": name, "session_id": SID, "cwd": self.project, "agent": None, "kind": "interactive",
                "args": [], "user_set": []}
        data.update(more)
        recipe._write(data)

    def live(self, name="probe", argv=None, env=None, kind="interactive", pid=100, cwd=None):
        self.proc(pid, 1, argv or ["claude", "-n", name], env or {})
        self.load_world()
        self.world.setdefault("agents", []).append({"id": SID[:8], "sessionId": SID, "name": name, "kind": kind,
                                                     "status": "idle", "pid": pid, "cwd": cwd or self.project})
        self.save_world()

    def own(self, name="probe"):
        return recipe.read(name)

    def bridge_calls(self):
        return self.read(self.bridge_log).splitlines() if os.path.exists(self.bridge_log) else []


class Show(Base):
    def test_every_editable_key_with_the_documented_fields(self):
        d = session_edit.show("probe")
        json.dumps(d)  # JSON-able
        self.assertEqual(list(d["keys"]), list(session_edit.KEYS))
        self.assertEqual((d["name"], d["live"], d["kind"]), ("probe", False, "interactive"))
        for k, e in d["keys"].items():
            self.assertEqual(set(e), {"value", "own", "source", "choices", "range", "when", "pending", "live", "detail"}, k)
            self.assertEqual(e["when"], "restart" if k in ("provider", "identity", "model", "window", "tiers", "cwd", "args") else "now", k)
            self.assertFalse(e["pending"], k)  # not live: nothing pending
        self.assertEqual(d["providers"], ["claude", "go"])
        self.assertEqual(d["models"], {"claude": ["opus", "sonnet", "haiku"], "go": ["m-flash", "m-small"]})
        self.assertEqual(d["keys"]["ping.pct"]["range"], [1, 100])
        self.assertEqual(d["keys"]["window"]["range"], [1000, 10_000_000])
        self.assertEqual(d["keys"]["tiers"]["range"], [1, 100])
        self.assertEqual(d["keys"]["ping.mode"]["choices"], ["off", "remind", "force"])
        self.assertEqual(d["keys"]["inbox_mode"]["choices"], ["cli", "chat", "auto"])
        self.assertEqual(d["keys"]["reply_shape"]["choices"], ["off", "remind", "block"])

    def test_args_are_shown_as_one_shell_line(self):
        self.rec("probe", args=["--add-dir", "/a b", "--mcp-config", "/m.json"], args_observed=True, user_set=["args"])
        e = session_edit.show("probe")["keys"]["args"]
        self.assertEqual((e["value"], e["own"], e["source"], e["when"]),
                         ("--add-dir '/a b' --mcp-config /m.json", "--add-dir '/a b' --mcp-config /m.json", "recipe", "restart"))
        self.assertIsNone(e["live"])
        self.assertFalse(e["pending"])
        self.assertEqual(session_edit.show("probe")["keys"]["args"]["value"], "--add-dir '/a b' --mcp-config /m.json")
        self.rec("probe")
        self.assertEqual((session_edit.show("probe")["keys"]["args"]["value"], session_edit.show("probe")["keys"]["args"]["source"]),
                         (None, "default"))

    def test_no_secret_and_no_env_in_the_answer(self):
        text = json.dumps(session_edit.show("probe"))
        for secret in ("helper go", "p.example", "apiKeyHelper", "ANTHROPIC_BASE_URL"):
            self.assertNotIn(secret, text)

    def test_sources_follow_who_decided(self):
        d = session_edit.show("probe")["keys"]
        self.assertEqual((d["model"]["value"], d["model"]["source"], d["model"]["own"]), (None, "default", None))
        self.assertEqual((d["ping.pct"]["value"], d["ping.pct"]["source"]), (70, "config"))
        self.assertEqual((d["ping.period"]["value"], d["ping.period"]["source"]), (0, "default"))
        self.assertEqual(d["tiers"]["source"], "default")
        self.assertEqual(d["cwd"]["value"], self.project)
        self.config({"context": {"tiers": [["probe", 20, 35, 50]]}})
        self.assertEqual(session_edit.show("probe")["keys"]["tiers"]["value"], [20, 35, 50])
        self.assertEqual(session_edit.show("probe")["keys"]["tiers"]["source"], "role")
        self.rec("probe", settings={"model": "m-small", "tiers": [40, 60, 80], "window": 500000,
                                    "ping": {"pct": 55, "mode": "force"}})
        d = session_edit.show("probe")["keys"]
        self.assertEqual((d["model"]["value"], d["model"]["own"], d["model"]["source"]), ("m-small", "m-small", "session"))
        self.assertEqual((d["tiers"]["value"], d["tiers"]["own"], d["tiers"]["source"]), ([40, 60, 80], [40, 60, 80], "session"))
        self.assertEqual((d["window"]["value"], d["window"]["source"]), (500000, "session"))
        self.assertEqual((d["ping.pct"]["value"], d["ping.pct"]["own"], d["ping.pct"]["source"]), (55, 55, "session"))
        self.assertEqual((d["ping.mode"]["value"], d["ping.mode"]["source"]), ("force", "session"))

    def test_the_provider_model_and_window_come_from_the_profile(self):
        self.rec("probe", launcher="claude-go", user_set=["launcher"])
        d = session_edit.show("probe")["keys"]
        self.assertEqual((d["provider"]["value"], d["provider"]["source"]), ("go", "recipe"))
        self.assertEqual((d["model"]["value"], d["model"]["source"]), ("m-flash", "provider"))
        self.assertEqual((d["window"]["value"], d["window"]["source"]), (1000000, "provider"))
        self.assertEqual(session_edit.show("probe")["keys"]["model"]["choices"], ["m-flash", "m-small"])

    def test_inbox_home_and_reply_shape(self):
        self.write(self.bridge_state, "auto\n")
        self.write(self.pins(SID), self.project + "\n")
        d = session_edit.show("probe")["keys"]
        self.assertEqual((d["inbox_mode"]["value"], d["inbox_mode"]["source"]), ("auto", "session"))
        self.assertEqual((d["home"]["value"], d["home"]["source"]), (self.project, "session"))
        self.assertEqual((d["reply_shape"]["value"], d["reply_shape"]["own"], d["reply_shape"]["source"]),
                         ("remind", None, "config"))
        reply_shape.set_mode(SID, "block")
        d = session_edit.show("probe")["keys"]
        self.assertEqual((d["reply_shape"]["value"], d["reply_shape"]["own"], d["reply_shape"]["source"]),
                         ("block", "block", "session"))

    def test_the_inbox_mode_is_the_bare_word_and_the_detail_never_carries_ids_times_or_names(self):
        self.write(self.bridge_state, "auto → chat (wake list; questions where the owner spoke last: thread t-9f3a by alice at 10:42)\n")
        e = session_edit.show("probe")["keys"]["inbox_mode"]
        self.assertEqual((e["value"], e["own"]), ("auto", "auto"))
        self.assertEqual(e["detail"], "auto, answered in chat")
        for leak in ("t-9f3a", "alice", "10:42", "thread"):
            self.assertNotIn(leak, json.dumps(e))
        self.write(self.bridge_state, "cli\n")
        e = session_edit.show("probe")["keys"]["inbox_mode"]
        self.assertEqual((e["value"], e["detail"]), ("cli", None))
        self.write(self.bridge_state, "something odd with thread t-1\n")
        e = session_edit.show("probe")["keys"]["inbox_mode"]
        self.assertEqual((e["value"], e["detail"]), (None, None))
        for m in ("cli", "chat", "auto"):
            self.assertEqual(session_edit.apply("probe", {"inbox_mode": m})["errors"], {})

    def test_tiers_value_is_three_numbers_or_null(self):
        self.config({"context": {"default_tiers": [60, 75]}})
        e = session_edit.show("probe")["keys"]["tiers"]
        self.assertIsNone(e["value"])
        self.assertIn("60/75", e["detail"])
        self.config({"context": {"default_tiers": [60, 75, 90]}})
        e = session_edit.show("probe")["keys"]["tiers"]
        self.assertEqual((e["value"], e["source"], e["detail"]), ([60, 75, 90], "config", None))
        self.config({"context": {"default_tiers": None}})
        e = session_edit.show("probe")["keys"]["tiers"]
        self.assertEqual((e["value"], e["detail"], e["source"]), (None, None, "default"))
        self.rec("probe", settings={"tiers": [40, 60, 80]})
        e = session_edit.show("probe")["keys"]["tiers"]
        self.assertEqual((e["value"], e["detail"]), ([40, 60, 80], None))

    def test_every_key_has_live_and_detail_and_live_is_none_when_not_live(self):
        for k, e in session_edit.show("probe")["keys"].items():
            self.assertIn("live", e, k)
            self.assertIn("detail", e, k)
            self.assertIsNone(e["live"], k)

    def test_no_bridge_is_a_warning_not_a_failure(self):
        os.environ["AIA_AIMOST"] = "-"
        d = session_edit.show("probe")
        self.assertIsNone(d["keys"]["inbox_mode"]["value"])
        self.assertTrue(any("bridge" in w for w in d["warnings"]), d["warnings"])

    def test_no_recipe_is_refused(self):
        with self.assertRaises(session_edit.NoSession):
            session_edit.show("nobody")
        with self.assertRaises(session_edit.NoSession):
            session_edit.apply("nobody", {"model": "x"})


class Pending(Base):
    """`pending`: a launch-time key whose recipe value differs from what the live process runs on."""

    OLD = json.dumps({"env": {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "400000", "AIA_CONTEXT_TIERS": "20 35 50"}})

    def test_each_launch_time_key_against_the_live_process(self):
        other = os.path.join(self.tmp, "elsewhere")
        os.makedirs(other)
        self.rec("probe", launcher="claude-go", user_set=["launcher", "cwd"], cwd=other,
                 settings={"model": "m-new", "window": 500000, "tiers": [40, 60, 80]})
        self.live(argv=["claude-go", "--model", "m-old", "--settings", self.OLD, "-n", "probe"],
                  env={"AIA_LAUNCHER": "claude"}, cwd=self.project)
        d = session_edit.show("probe")
        self.assertTrue(d["live"])
        pend = {k for k, e in d["keys"].items() if e["pending"]}
        self.assertEqual(pend, {"provider", "model", "window", "tiers", "cwd", "args"})   # the live --settings / --model are not the recipe's extras

    def test_live_exposes_what_the_process_runs_on(self):
        self.rec("probe", launcher="claude-go", user_set=["launcher"], settings={"model": "m-new"})
        self.live(argv=["claude-go", "--model", "m-old", "--settings", self.OLD, "-n", "probe"],
                  env={"AIA_LAUNCHER": "claude-go"})
        k = session_edit.show("probe")["keys"]
        self.assertEqual((k["provider"]["live"], k["model"]["live"], k["window"]["live"], k["tiers"]["live"],
                          k["cwd"]["live"]), ("claude-go", "m-old", 400000, [20, 35, 50], self.project))
        for key in ("ping.mode", "inbox_mode", "home", "reply_shape"):
            self.assertIsNone(k[key]["live"], key)

    def test_nothing_pending_when_the_process_runs_on_the_recipe(self):
        cur = json.dumps({"env": {"CLAUDE_CODE_MAX_CONTEXT_TOKENS": "500000", "AIA_CONTEXT_TIERS": "40 60 80"}})
        self.rec("probe", launcher="claude-go", user_set=["launcher"],
                 settings={"model": "m-new", "window": 500000, "tiers": [40, 60, 80]})
        self.live(argv=["claude-go", "--model", "m-new", "--settings", cur, "-n", "probe"],
                  env={"AIA_LAUNCHER": "claude-go"})
        d = session_edit.show("probe")
        self.assertEqual({k for k, e in d["keys"].items() if e["pending"]}, set())

    def test_args_pending_when_the_live_line_has_other_extras(self):
        self.rec("probe", args=["--add-dir", "/new"], args_observed=True, user_set=["args"])
        self.live(argv=["claude", "--add-dir", "/old", "-n", "probe"])
        e = session_edit.show("probe")["keys"]["args"]
        self.assertTrue(e["pending"])
        self.assertEqual(e["live"], "--add-dir /old")

    def test_args_are_not_pending_when_the_live_line_carries_the_recipe_extras(self):
        self.rec("probe", args=["--add-dir", "/new"], args_observed=True, user_set=["args"])
        self.live(argv=["claude", "--add-dir", "/new", "-n", "probe"])
        e = session_edit.show("probe")["keys"]["args"]
        self.assertFalse(e["pending"])
        self.assertEqual(e["live"], "--add-dir /new")

    def test_a_live_model_the_setting_does_not_cover_is_a_warning(self):
        self.live(argv=["claude", "--model", "m-old", "-n", "probe"])
        d = session_edit.show("probe")
        self.assertTrue(any("m-old" in w for w in d["warnings"]), d["warnings"])

    def test_a_background_session_has_no_pending(self):
        self.rec("probe", settings={"model": "m-new"})
        self.live(argv=["claude", "bg-spare"], kind="background")
        self.assertFalse(session_edit.show("probe")["keys"]["model"]["pending"])

    def test_a_rule_ceiling_is_not_an_explicit_window_of_the_editor(self):
        self.rec("probe", settings={"model": "opus"})
        d = session_edit.show("probe")
        self.assertIsNone(d["keys"]["window"]["value"])
        self.assertEqual(d["keys"]["window"]["source"], "default")


class Apply(Base):
    def test_every_settings_key_is_written_and_clearable(self):
        r = session_edit.apply("probe", {"model": "m-small", "window": 500000, "tiers": [40, 60, 80],
                                          "ping.mode": "force", "ping.pct": 60, "ping.tokens": 90000,
                                          "ping.lead": 300, "ping.growth": 20000, "ping.period": 120})
        self.assertEqual(r["errors"], {})
        self.assertEqual(self.own()["settings"], {"model": "m-small", "window": 500000, "tiers": [40, 60, 80],
                                                  "ping": {"mode": "force", "pct": 60, "tokens": 90000, "lead": 300,
                                                           "growth": 20000, "period": 120}})
        self.assertEqual(r["restart"], ["model", "window", "tiers"])
        self.assertEqual(r["now"], ["ping.mode", "ping.pct", "ping.tokens", "ping.lead", "ping.growth", "ping.period"])
        self.assertEqual(r["applied"]["tiers"], [40, 60, 80])
        r = session_edit.apply("probe", {k: "default" for k in r["applied"]})
        self.assertEqual(r["errors"], {})
        self.assertIsNone(self.own().get("settings"))
        self.assertIsNone(r["applied"]["model"])

    def test_text_values_from_the_command_line(self):
        session_edit.apply("probe", {"window": "500000", "tiers": "20,35,50", "ping.pct": "60"})
        self.assertEqual(self.own()["settings"], {"window": 500000, "tiers": [20, 35, 50], "ping": {"pct": 60}})
        session_edit.apply("probe", {"tiers": "20 35 90"})
        self.assertEqual(self.own()["settings"]["tiers"], [20, 35, 90])
        session_edit.apply("probe", {"window": None})
        self.assertNotIn("window", self.own()["settings"])

    def test_all_or_nothing(self):
        session_edit.apply("probe", {"window": 500000})
        before = self.own()
        r = session_edit.apply("probe", {"model": "m-small", "ping.pct": 101, "tiers": [50, 20, 30],
                                          "window": 999, "ping.mode": "loud", "nope": 1})
        self.assertEqual(set(r["errors"]), {"ping.pct", "tiers", "window", "ping.mode", "nope"})
        self.assertEqual(r["applied"], {})
        self.assertEqual(self.own()["settings"], before["settings"])
        self.assertEqual(self.bridge_calls(), [])

    def test_a_bad_value_in_one_key_stops_the_others_that_would_be_fine(self):
        d = os.path.join(self.tmp, "newhome")
        r = session_edit.apply("probe", {"home": d, "inbox_mode": "auto", "ping.pct": 0})
        self.assertEqual(list(r["errors"]), ["ping.pct"])
        self.assertFalse(os.path.exists(d))
        self.assertFalse(os.path.exists(self.pins(SID)))
        self.assertEqual(self.bridge_calls(), [])

    def test_dry_validates_and_reports_but_writes_nothing(self):
        d = os.path.join(self.tmp, "newhome")
        r = session_edit.apply("probe", {"model": "m-small", "inbox_mode": "auto", "home": d, "reply_shape": "block",
                                          "provider": "go"}, dry=True)
        self.assertEqual(r["errors"], {})
        self.assertEqual(set(r["applied"]), {"model", "inbox_mode", "home", "reply_shape", "provider"})
        self.assertIsNone(self.own().get("settings"))
        self.assertFalse(os.path.exists(d))
        self.assertEqual(self.bridge_calls(), [])
        self.assertIsNone(self.own().get("launcher"))
        self.assertEqual(reply_shape.own_mode(SID), "")
        bad = session_edit.apply("probe", {"model": "a b"}, dry=True)
        self.assertIn("model", bad["errors"])

    def test_provider_is_recorded_and_cannot_be_cleared(self):
        r = session_edit.apply("probe", {"provider": "go"})
        self.assertEqual((r["errors"], r["restart"], r["applied"]), ({}, ["provider"], {"provider": "go"}))
        self.assertEqual(self.own()["launcher"], "claude-go")
        self.assertIn("launcher", self.own()["user_set"])
        for v in (None, "default"):
            r = session_edit.apply("probe", {"provider": v})
            self.assertIn("provider", r["errors"])
        self.assertEqual(self.own()["launcher"], "claude-go")
        self.assertIn("provider", session_edit.apply("probe", {"provider": "nope"})["errors"])

    def test_a_provider_change_keeps_the_identity(self):
        self.rec("probe", launcher="claude-bot-x", user_set=["launcher"])  # the old shape: the wrapper was the launcher
        r = session_edit.apply("probe", {"provider": "go", "model": "m-small"})
        self.assertEqual((r["errors"], r["restart"]), ({}, ["provider", "model"]))
        self.assertEqual((self.own()["launcher"], self.own()["identity"]), ("claude-go", "claude-bot-x"))
        self.assertEqual(self.own()["settings"]["model"], "m-small")

    def test_a_provider_that_is_an_identity_wrapper_is_refused(self):
        self.config({"providers": {"claude": "claude", "go": "claude-go", "bot": "claude-bot-x"}}, user=True)
        r = session_edit.apply("probe", {"provider": "bot"})
        self.assertIn("identity wrapper", r["errors"]["provider"])
        self.assertIsNone(self.own().get("launcher"))

    def test_a_launcher_that_is_not_on_the_path_is_refused(self):
        self.config({"providers": {"ghost": "claude-ghost"}}, user=True)
        r = session_edit.apply("probe", {"provider": "ghost"})
        self.assertIn("provider", r["errors"])
        self.assertIsNone(self.own().get("launcher"))

    def test_cwd_must_exist_and_cannot_be_cleared(self):
        d = os.path.join(self.tmp, "other")
        os.makedirs(d)
        r = session_edit.apply("probe", {"cwd": d})
        self.assertEqual((r["errors"], r["restart"]), ({}, ["cwd"]))
        self.assertEqual(self.own()["cwd"], d)
        self.assertIn("cwd", self.own()["user_set"])
        self.assertIn("cwd", session_edit.apply("probe", {"cwd": os.path.join(self.tmp, "missing")})["errors"])
        self.assertIn("cwd", session_edit.apply("probe", {"cwd": None})["errors"])
        self.assertEqual(self.own()["cwd"], d)

    def test_args_are_shell_split_and_cleared_by_default(self):
        r = session_edit.apply("probe", {"args": "--add-dir '/a b' --mcp-config /m.json"})
        self.assertEqual((r["errors"], r["restart"], r["applied"]["args"]),
                         ({}, ["args"], "--add-dir '/a b' --mcp-config /m.json"))
        rec = self.own()
        self.assertEqual(rec["args"], ["--add-dir", "/a b", "--mcp-config", "/m.json"])
        self.assertTrue(rec["args_observed"])
        self.assertIn("args", rec["user_set"])
        self.assertEqual(session_edit.show("probe")["keys"]["args"]["own"], "--add-dir '/a b' --mcp-config /m.json")
        r = session_edit.apply("probe", {"args": "default"})
        self.assertEqual((r["errors"], r["applied"]["args"], r["restart"]), ({}, None, ["args"]))
        self.assertEqual(self.own()["args"], [])
        session_edit.apply("probe", {"args": "--add-dir /x"})
        r = session_edit.apply("probe", {"args": "   "})           # an empty line is a clear too
        self.assertEqual((r["errors"], self.own()["args"]), ({}, []))

    def test_args_refuses_an_unbalanced_quote_and_writes_nothing(self):
        r = session_edit.apply("probe", {"args": "--add-dir 'oops", "model": "m-small"})
        self.assertEqual(list(r["errors"]), ["args"])
        self.assertEqual(self.own()["args"], [])
        self.assertIsNone(self.own().get("settings"))

    def test_home_is_pinned_created_and_unpinned(self):
        d = os.path.join(self.tmp, "work", "home-x")
        r = session_edit.apply("probe", {"home": d})
        self.assertEqual((r["errors"], r["now"]), ({}, ["home"]))
        self.assertTrue(os.path.isdir(d))
        self.assertEqual(home.home_of(config.load(), SID), d)
        r = session_edit.apply("probe", {"home": "off"})
        self.assertEqual((r["errors"], r["applied"]), ({}, {"home": None}))
        self.assertIsNone(home.home_of(config.load(), SID))
        self.assertTrue(os.path.isdir(d))  # the folder itself is kept
        file_ = os.path.join(self.tmp, "afile")
        self.write(file_, "x")
        self.assertIn("home", session_edit.apply("probe", {"home": file_})["errors"])

    def test_a_dead_session_uses_the_recipes_session_id_and_a_live_one_its_own(self):
        session_edit.apply("probe", {"reply_shape": "block"})
        self.assertEqual(reply_shape.own_mode(SID), "block")
        other = "99999999-2222-3333-4444-555555555555"
        self.rec("probe", session_id=other)
        self.live()  # the live row says SID
        session_edit.apply("probe", {"reply_shape": "off"})
        self.assertEqual(reply_shape.own_mode(SID), "off")
        self.assertEqual(reply_shape.own_mode(other), "")

    def test_reply_shape_values_and_default(self):
        for v in ("off", "remind", "block"):
            self.assertEqual(session_edit.apply("probe", {"reply_shape": v})["errors"], {})
            self.assertEqual(reply_shape.own_mode(SID), v)
        session_edit.apply("probe", {"reply_shape": "default"})
        self.assertEqual(reply_shape.own_mode(SID), "")
        self.assertIn("reply_shape", session_edit.apply("probe", {"reply_shape": "loud"})["errors"])

    def test_inbox_mode_goes_through_the_bridge(self):
        r = session_edit.apply("probe", {"inbox_mode": "auto"})
        self.assertEqual((r["errors"], r["now"]), ({}, ["inbox_mode"]))
        self.assertIn("inbox mode probe auto", self.bridge_calls())
        for bad in ("loud", None, "default"):
            self.assertIn("inbox_mode", session_edit.apply("probe", {"inbox_mode": bad})["errors"])
        os.environ["AIA_AIMOST"] = "-"
        self.assertIn("inbox_mode", session_edit.apply("probe", {"inbox_mode": "chat"})["errors"])

    def test_cli_mode_is_refused_on_a_background_session(self):
        self.live(kind="background", argv=["claude", "--bg", "-n", "probe"])
        r = session_edit.apply("probe", {"inbox_mode": "cli", "model": "m-small"})
        self.assertIn("background", r["errors"]["inbox_mode"])
        self.assertIsNone(self.own().get("settings"))
        self.assertEqual(session_edit.apply("probe", {"inbox_mode": "chat"})["errors"], {})

    def test_the_bridge_failing_writes_nothing_else(self):
        fail = os.path.join(self.tmp, "failing")
        self.write(fail, "#!/bin/sh\necho no >&2\nexit 3\n")
        os.chmod(fail, 0o755)
        os.environ["AIA_AIMOST"] = fail
        r = session_edit.apply("probe", {"inbox_mode": "auto", "model": "m-small"})
        self.assertIn("inbox_mode", r["errors"])
        self.assertIsNone(self.own().get("settings"))

    def test_session_config_still_writes_the_same_values(self):
        """`/session-config` and the editor share the writers: what one sets the other reads."""
        from aia import session_config
        self.named(SID, "probe")
        session_config.handle({"session_id": SID, "prompt": "/session-config tiers 30 40 50", "cwd": self.project})
        self.assertEqual(session_edit.show("probe")["keys"]["tiers"]["own"], [30, 40, 50])
        session_edit.apply("probe", {"ping.pct": 65})
        out = session_config.handle({"session_id": SID, "prompt": "/session-config ping", "cwd": self.project})
        self.assertIn("pct=65 (session)", out)


class WriteFailures(Base):
    """A write that fails after validation: nothing escapes, `written` tells what was done, the state is as reported."""

    def check(self, r, key, written):
        self.assertIn(key, r["errors"])
        self.assertEqual(r["written"], written)
        self.assertEqual(r["applied"], {})
        self.assertEqual((r["restart"], r["now"]), ([], []))

    def test_a_clean_validation_failure_wrote_nothing(self):
        r = session_edit.apply("probe", {"model": "m-small", "ping.pct": 0})
        self.assertEqual((list(r["errors"]), r["written"]), (["ping.pct"], []))

    def test_an_uncreatable_home_is_refused_before_anything_is_written(self):
        r = session_edit.apply("probe", {"model": "m-small", "home": "/proc/nope/x"})
        self.check(r, "home", [])
        self.assertIsNone(self.own().get("settings"))

    def test_a_failing_home_write_reports_what_was_written(self):
        from unittest import mock
        with mock.patch.object(session_config_mod, "pin", side_effect=OSError("disk")):
            r = session_edit.apply("probe", {"model": "m-small", "home": os.path.join(self.tmp, "h1")})
        self.check(r, "home", ["model"])
        self.assertEqual(self.own()["settings"], {"model": "m-small"})
        self.assertNotIn("disk", json.dumps(r))

    def test_a_failing_provider_write(self):
        from unittest import mock
        from aia import providers
        with mock.patch.object(providers, "apply", side_effect=[0, 1]):
            r = session_edit.apply("probe", {"model": "m-small", "provider": "go", "cwd": self.tmp})
        self.check(r, "provider", ["model"])
        self.assertEqual(self.own()["cwd"], self.project)

    def test_a_failing_provider_write_names_the_reason_it_printed(self):
        from unittest import mock
        from aia import providers

        def refuse(cfg, name, alias, dry, say):
            say("cannot move session probe: target already has /x/e3e8.jsonl")
            return 1

        with mock.patch.object(providers, "apply", side_effect=refuse):
            r = session_edit.apply("probe", {"provider": "go"})
        self.assertIn("target already has", r["errors"]["provider"])
        self.assertNotEqual(r["errors"]["provider"], "provider not changed")
        self.assertNotIn("provider", r["written"])

    def test_a_failing_cwd_write(self):
        from unittest import mock
        with mock.patch.object(recipe, "set_field", side_effect=OSError("ro")):
            r = session_edit.apply("probe", {"window": 500000, "cwd": self.tmp, "home": os.path.join(self.tmp, "h2")})
        self.check(r, "cwd", ["window"])
        self.assertFalse(os.path.exists(self.pins(SID)))

    def test_a_failing_bridge_writes_nothing_and_does_not_echo_its_text(self):
        fail = os.path.join(self.tmp, "failing")
        self.write(fail, "#!/bin/sh\necho 'secret thread t-77 by alice' >&2\nexit 3\n")
        os.chmod(fail, 0o755)
        os.environ["AIA_AIMOST"] = fail
        r = session_edit.apply("probe", {"inbox_mode": "auto", "model": "m-small"})
        self.check(r, "inbox_mode", [])
        self.assertIsNone(self.own().get("settings"))
        for leak in ("t-77", "alice", "secret"):
            self.assertNotIn(leak, json.dumps(r))

    def test_a_success_lists_what_was_written(self):
        r = session_edit.apply("probe", {"model": "m-small", "ping.pct": 60, "reply_shape": "block"})
        self.assertEqual(r["written"], ["model", "ping.pct", "reply_shape"])
        self.assertEqual(session_edit.apply("probe", {"model": "x"}, dry=True)["written"], [])

    def test_the_cli_prints_written_and_exits_1(self):
        from unittest import mock
        with mock.patch.object(session_config_mod, "pin", side_effect=OSError("disk")):
            rc, out, err = cli("set", "probe", "model=m-small", "home=" + os.path.join(self.tmp, "h3"))
        self.assertEqual(rc, 1)
        self.assertIn("written before the failure: model", err)


class Paths(Base):
    def test_a_relative_cwd_is_refused(self):
        r = session_edit.apply("probe", {"cwd": "some/dir"})
        self.assertIn("absolute", r["errors"]["cwd"])
        self.assertEqual(r["written"], [])

    def test_a_tilde_cwd_is_expanded(self):
        h = os.path.join(self.tmp, "homedir")
        os.makedirs(os.path.join(h, "w"))
        old = os.environ.get("HOME")
        os.environ["HOME"] = h
        self.addCleanup(lambda: os.environ.__setitem__("HOME", old) if old else os.environ.pop("HOME", None))
        self.assertEqual(session_edit.apply("probe", {"cwd": "~/w"})["errors"], {})
        self.assertEqual(self.own()["cwd"], os.path.join(h, "w"))

    def test_a_relative_home_is_resolved_against_the_sessions_project_not_the_callers_directory(self):
        proj = os.path.join(self.tmp, "proj2")
        os.makedirs(os.path.join(proj, ".claude"))
        self.write(os.path.join(proj, ".claude", "ai-most-agents.json"), "{}")
        self.rec("probe", cwd=proj)
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        here = os.getcwd()
        os.chdir(elsewhere)
        self.addCleanup(os.chdir, here)
        r = session_edit.apply("probe", {"home": "work/h"})
        self.assertEqual(r["errors"], {})
        got = home.home_of(config.load(proj), SID)
        self.assertTrue(got.startswith(proj), got)
        self.assertFalse(os.path.exists(os.path.join(elsewhere, "work")))

    def test_the_sessions_own_project_config_decides_providers(self):
        proj = os.path.join(self.tmp, "proj3")
        os.makedirs(os.path.join(proj, ".claude"))
        self.write(os.path.join(proj, ".claude", "ai-most-agents.json"), json.dumps({"providers": {"mine": "claude-go"}}))
        self.rec("probe", cwd=proj)
        self.assertIn("mine", session_edit.show("probe")["providers"])
        self.assertEqual(session_edit.apply("probe", {"provider": "mine"})["errors"], {})


class ClearModel(Base):
    """A cleared session model: the next start must not carry the `--model` the editor put there."""

    def setUp(self):
        super().setUp()
        self.config({"context": {"tiers": []}})
        self.rec("probe", launcher="claude-go", user_set=["launcher"])
        session_edit.apply("probe", {"model": "m-small"})
        self.live(argv=["claude-go", "--model", "m-small", "-n", "probe"], env={"AIA_LAUNCHER": "claude-go"})

    def cmd(self):
        from aia import restart
        return restart.return_command(config.load(), 100, SID, "probe", program="claude-go")

    def test_still_set_the_restart_carries_it_once(self):
        got = self.cmd()
        self.assertEqual(got.count("--model"), 1)
        self.assertEqual(got[got.index("--model") + 1], "m-small")

    def test_cleared_the_restart_drops_the_flag_and_the_window_follows_the_default_model(self):
        session_edit.apply("probe", {"model": "default"})
        got = self.cmd()
        self.assertNotIn("--model", got)
        env = json.loads(got[got.index("--settings") + 1])["env"] if "--settings" in got else {}
        self.assertNotEqual(env.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS"), "128000")

    def test_show_tells_the_truth_meanwhile(self):
        session_edit.apply("probe", {"model": "default"})
        e = session_edit.show("probe")["keys"]["model"]
        self.assertEqual((e["value"], e["source"], e["live"], e["pending"]), ("m-flash", "provider", "m-small", True))
        self.assertFalse(any("keeps it" in w for w in session_edit.show("probe")["warnings"]))

    def test_a_flag_nobody_set_through_the_editor_survives(self):
        self.live(argv=["claude-go", "--model", "m-hand", "-n", "probe"], env={"AIA_LAUNCHER": "claude-go"}, pid=101)
        from aia import recipe, restart
        recipe.record(config.load(), SID, self.project, 101, "interactive", {"AIA_LAUNCHER": "claude-go"})  # the hook records what ran
        session_edit.apply("probe", {"model": "default"})
        got = restart.return_command(config.load(), 101, SID, "probe", program="claude-go")
        self.assertEqual(got[got.index("--model") + 1], "m-hand")
        e = session_edit.show("probe")["keys"]["model"]
        self.assertTrue(any("m-hand" in w for w in session_edit.show("probe")["warnings"]) or e["live"] != "m-hand")

    def test_the_recorder_forgets_the_applied_model_once_the_session_runs_without_it(self):
        session_edit.apply("probe", {"model": "default"})
        self.assertEqual(self.own()["applied_model"], "m-small")
        self.proc(100, 1, ["claude-go", "-n", "probe"], {"AIA_LAUNCHER": "claude-go"})
        recipe.record(config.load(), SID, self.project, 100, "interactive")
        self.assertNotIn("applied_model", recipe.read("probe"))

    def test_up_from_the_recipe_does_not_revive_the_cleared_model(self):
        from aia import sessions
        self.rec("plain", args=["--model", "m-small"], settings={"model": "m-small"})
        session_edit.apply("plain", {"model": "default"})
        self.assertNotIn("--model", sessions.no_role_args("plain", []))


class Nits(Base):
    def test_cli_mode_is_refused_for_a_background_session_that_is_not_running(self):
        self.rec("probe", kind="background")
        r = session_edit.apply("probe", {"inbox_mode": "cli"})
        self.assertIn("background", r["errors"]["inbox_mode"])

    def test_the_refusal_keeps_only_the_bare_mode_word(self):
        self.rec("probe", kind="background")
        self.write(self.bridge_state, "auto → chat (thread t-5 by alice at 09:00)\n")
        r = session_edit.apply("probe", {"inbox_mode": "cli"})
        self.assertIn("unchanged: auto", r["errors"]["inbox_mode"])
        for leak in ("t-5", "alice", "09:00"):
            self.assertNotIn(leak, r["errors"]["inbox_mode"])

    def test_plain_claude_lists_its_model_aliases(self):
        from aia import providers
        got = providers.models(config.load())
        self.assertEqual(got["claude"], ["opus", "sonnet", "haiku"])
        self.assertEqual(got["go"], ["m-flash", "m-small"])
        self.assertEqual(session_edit.show("probe")["models"]["claude"], ["opus", "sonnet", "haiku"])


class Cli(Base):
    def test_show_json_is_the_show_dict(self):
        rc, out, err = cli("show", "probe", "--json")
        self.assertEqual((rc, err), (0, ""))
        self.assertEqual(json.loads(out), json.loads(json.dumps(session_edit.show("probe"))))

    def test_show_text(self):
        rc, out, _ = cli("show", "probe")
        self.assertEqual(rc, 0)
        self.assertIn("probe: not live", out)
        self.assertIn("model", out)
        self.assertIn("[restart]", out)

    def test_set_writes_clears_and_reports_what_needs_a_restart(self):
        rc, out, err = cli("set", "probe", "model=m-small", "tiers=20,35,50", "ping.pct=60")
        self.assertEqual((rc, err), (0, ""), out)
        self.assertEqual(self.own()["settings"], {"model": "m-small", "tiers": [20, 35, 50], "ping": {"pct": 60}})
        self.assertIn("restart to apply: model tiers", out)
        rc, out, _ = cli("set", "probe", "model=default", "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["applied"], {"model": None})
        self.assertNotIn("model", self.own()["settings"])

    def test_dry_writes_nothing(self):
        rc, out, _ = cli("set", "probe", "model=m-small", "--dry")
        self.assertEqual(rc, 0)
        self.assertIn("(dry)", out)
        self.assertIsNone(self.own().get("settings"))

    def test_exit_codes(self):
        self.assertEqual(cli("set", "probe", "window=999")[0], 1)
        rc, out, err = cli("set", "probe", "window=999", "--json")
        self.assertEqual(rc, 1)
        self.assertIn("window", json.loads(out)["errors"])
        self.assertEqual(cli("show", "nobody")[0], 1)
        self.assertEqual(cli("set", "nobody", "model=x")[0], 1)
        for argv in ([], ["show"], ["bogus", "probe"], ["set", "probe"], ["set", "probe", "model"],
                     ["set", "probe", "model="], ["show", "probe", "extra"], ["set", "--dry", "model=x"]):
            self.assertEqual(cli(*argv)[0], 2, argv)
        self.assertIsNone(self.own().get("settings"))

    def test_registered_in_the_main_cli(self):
        from aia import cli as main_cli
        self.assertEqual(main_cli.MODULES["session"], "session")   # the domain module routes `aia session …`
        rc, out = 0, io.StringIO()
        with redirect_stdout(out):
            rc = main_cli.main(["session", "show", "probe", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["name"], "probe")


class ProviderModels(Base):
    def test_models_come_from_the_profiles_and_a_missing_one_is_silent(self):
        from aia import providers
        got = providers.models(config.load())
        self.assertEqual(got, {"claude": ["opus", "sonnet", "haiku"], "go": ["m-flash", "m-small"]})
        self.config({"providers": {"ghost": "claude-ghost"}}, user=True)
        self.assertNotIn("ghost", providers.models(config.load()))

    def test_a_config_driven_launcher_names_its_models_in_its_provider_object(self):
        from aia import providers
        self.config({"providers": {"claude": "claude", "go": "claude-go", "minimax": "claude-minimax",
                                   "minimax-b": "claude-minimax-b"},
                     "minimax": {"model": "DeepSeek-Flash", "models": ["MiniMax-M4", "MiniMax-M3.1-Flash", "DeepSeek-Flash"]},
                     "minimax-b": {"preset": "minimax", "key_var": "MINIMAX_SUB_KEY_B"}},
                    user=True)
        got = providers.models(config.load())
        self.assertEqual(got["minimax"], ["MiniMax-M4", "MiniMax-M3.1-Flash", "DeepSeek-Flash"])
        self.assertEqual(got["minimax-b"], got["minimax"])   # a second subscription inherits the family's models


if __name__ == "__main__":
    unittest.main()
