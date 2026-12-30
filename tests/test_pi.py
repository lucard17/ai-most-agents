"""pi roles (wake-list entries with adapter = "pi"): adapter table, roles and launch line, models.json without a key,
the supervisor (`aia pi serve`) against a fake RPC child and a fake inbox, provider errors into the fallback journal,
the state file, compaction request, stats rows. No real pi, no network (docs/pi.md)."""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import time
import unittest
from unittest import mock

from helpers import Isolated

from aia import bash_lint, config, fallback, harness, pi, pi_serve, stats

SECRET = "sk-test-SECRET-value-0123456789"


class FakeChild:
    """What `pi --mode rpc` looks like from the supervisor: JSON records out, commands in. Responses are queued at send."""

    def __init__(self, streaming=False, refuse=None, die_on=None):
        self.q = queue.Queue()
        self.sent = []
        self.pid = 4242
        self.streaming = streaming
        self.refuse = refuse or set()
        self.die_on = die_on
        self.dead = False
        self.stopped = False

    def send(self, cmd):
        if self.dead:
            raise pi_serve.ChildDead("closed")
        self.sent.append(cmd)
        t = cmd["type"]
        if t == self.die_on:
            self.dead = True
            self.q.put(None)
            return
        if t in self.refuse:
            self.q.put({"id": cmd["id"], "type": "response", "command": t, "success": False, "error": "busy"})
            return
        data = {}
        if t == "get_state":
            data = {"isStreaming": self.streaming, "isCompacting": False, "sessionFile": "/x/s.jsonl",
                    "model": {"id": "m-flash"}}
        elif t == "get_session_stats":
            data = {"contextUsage": {"tokens": 500, "contextWindow": 1000, "percent": 50}}
        elif t == "prompt":
            data = {"disposition": "started"}
        elif t == "follow_up":
            data = {"disposition": "queued"}
        elif t == "compact":
            data = {"tokensBefore": 900, "estimatedTokensAfter": 100}
        self.q.put({"id": cmd["id"], "type": "response", "command": t, "success": True, "data": data})

    def alive(self):
        return not self.dead

    def stop(self, wait=0):
        self.stopped = True

    def kinds(self):
        return [c["type"] for c in self.sent if c["type"] not in ("get_state", "get_session_stats")]


class FakeInbox:
    """Numbered events; `read(ack=False)` does not move the cursor, `read(ack=True)` does. `arrive` — events that
    appear between the read and the ack (the race the supervisor must not lose)."""

    def __init__(self, events=(), fail_ack=False):
        self.events = [(i + 1, "· #%d 10:00 peer [message]: %s" % (i + 1, t)) for i, t in enumerate(events)]
        self.cursor = 0
        self.acks = 0
        self.arrive_on_ack = []
        self.fail_ack = fail_ack

    def count(self):
        return len([e for e in self.events if e[0] > self.cursor])

    def read(self, ack=False):
        got = [b for n, b in self.events if n > self.cursor]
        if ack:
            if self.fail_ack:
                return None
            self.acks += 1
            self.cursor = max([n for n, _ in self.events] or [0])
        if not ack and self.arrive_on_ack:
            for t in self.arrive_on_ack:
                n = len(self.events) + 1
                self.events.append((n, "· #%d 10:01 peer [message]: %s" % (n, t)))
            self.arrive_on_ack = []
        return got


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "pi-role")
        self.write(os.environ["AIA_PI_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "pi-role"\nadapter = "pi"\nrelaunch = "on"\n'
                   'args = ["--cwd", "%s", "--provider", "sub-a", "--model", "m-flash", "--home", "%s", '
                   '"--tools", "bash"]\n' % (self.home, self.home))
        self.config({"sub-a": {"base_url": "https://api.example/anthropic", "model": "m-flash", "window": 400000,
                               "models": ["m-flash", "m-pro"]},
                     "pi": {"home": os.path.join(self.tmp, "pi-home"), "poll": 1}}, user=True)
        keydir = os.path.join(self.tmp, "providers-dir", "sub-a")
        os.makedirs(keydir)
        with open(os.path.join(keydir, "key"), "w") as f:
            f.write(SECRET + "\n")
        self.cfg = config.load()

    def sup(self, child=None, inbox=None, **kw):
        child = child or FakeChild()
        s = pi_serve.Supervisor(self.cfg, "pi-role", spawn=lambda: child, inbox=inbox or FakeInbox(),
                                sleep=lambda _s: None, **kw)
        return s, child


class Table(Base):
    def test_adapter_is_registered_and_picked_for_a_pi_role(self):
        self.assertIn("pi", harness.REGISTRY)
        self.assertIn("pi", harness.SUPERVISED)
        self.assertEqual(harness.of(self.cfg, "pi-role").name, "pi")
        self.assertEqual(harness.role(self.cfg, "pi-role"), "pi")
        self.assertEqual(harness.of(self.cfg, "nobody").name, "claude")

    def test_pi_is_not_a_window_harness(self):
        self.assertNotIn("pi", harness.ADAPTERS)       # the panel's table is the tmux harnesses'

    def test_caps_and_unsupported_operations(self):
        h = harness.get("pi")
        self.assertTrue(h.supports("stats") and h.supports("compact"))
        self.assertFalse(h.supports("idle") or h.supports("sleep") or h.supports("hooks") or h.supports("settings"))
        err, _ = h.open_tab(self.cfg, "pi-role", [], "/")
        self.assertIn("not supported", err)

    def test_status_is_unknown_without_a_supervisor_and_never_idle(self):
        st, why = harness.get("pi").status(self.cfg, "pi-role")
        self.assertEqual(st, "unknown")
        self.assertIn("no supervisor", why)

    def test_status_reads_the_state_file_of_a_live_supervisor(self):
        pi.write_state("pi-role", {"pid": os.getpid(), "status": "idle"})
        self.assertEqual(harness.get("pi").status(self.cfg, "pi-role")[0], "idle")
        pi.write_state("pi-role", {"pid": os.getpid(), "status": "compacting"})
        self.assertEqual(harness.get("pi").status(self.cfg, "pi-role")[0], "busy")
        pi.write_state("pi-role", {"pid": 2 ** 22 + 12345, "status": "idle"})     # a dead supervisor
        self.assertEqual(harness.get("pi").status(self.cfg, "pi-role")[0], "unknown")
        self.assertEqual(harness.live(self.cfg, "pi-role"), "")


class Roles(Base):
    def test_entry_args_are_read_and_the_rest_goes_to_pi(self):
        r = pi.role(self.cfg, "pi-role")
        self.assertEqual((r["cwd"], r["provider"], r["model"], r["home"]), (self.home, "sub-a", "m-flash", self.home))
        self.assertEqual(r["pi_args"], ["--tools", "bash"])

    def test_launch_line_is_rpc_with_a_stable_session_id_and_no_key(self):
        a = pi.launch_argv(self.cfg, "pi-role")
        self.assertEqual(a[1:3], ["--mode", "rpc"])
        self.assertEqual(a[a.index("--session-id") + 1], pi.session_id("pi-role"))
        self.assertEqual(pi.launch_argv(self.cfg, "pi-role"), a)           # the same line, the same conversation
        self.assertEqual(a[a.index("--provider") + 1], "sub-a")
        self.assertIn(pi.guard_extension(), a)
        self.assertNotIn(SECRET, " ".join(a))
        self.assertTrue(os.path.isfile(pi.guard_extension()))

    def test_session_id_is_derived_from_the_name_only(self):
        self.assertEqual(pi.session_id("a"), pi.session_id("a"))
        self.assertNotEqual(pi.session_id("a"), pi.session_id("b"))
        self.assertIsNone(pi.session_id("bad name"))

    def test_pi_config_dir_is_not_the_users(self):
        self.assertEqual(pi.agent_dir(self.cfg), os.path.join(self.tmp, "pi-home"))
        self.assertNotIn(".pi", pi.agent_dir(self.cfg).split(os.sep))


class Models(Base):
    def test_models_json_names_the_key_variable_and_holds_no_value(self):
        p = pi.write_models(self.cfg)
        with open(p) as f:
            text = f.read()
        self.assertNotIn(SECRET, text)
        d = json.loads(text)
        prov = d["providers"]["sub-a"]
        self.assertEqual(prov["baseUrl"], "https://api.example/anthropic")
        self.assertEqual(prov["api"], "anthropic-messages")
        self.assertEqual(prov["apiKey"], "$AIA_PI_API_KEY")
        self.assertEqual([m["id"] for m in prov["models"]], ["m-flash", "m-pro"])
        self.assertEqual(prov["models"][0]["contextWindow"], 400000)
        self.assertEqual(oct(os.stat(p).st_mode & 0o777), "0o600")

    def test_the_key_goes_only_into_the_child_environment(self):
        env = pi.child_env(self.cfg, "sub-a", "pi-role", base={"PATH": "/bin", "ANTHROPIC_API_KEY": "x", "CLAUDE_X": "y"})
        self.assertEqual(env[pi.KEY_VAR], SECRET)
        self.assertEqual(env["PI_OFFLINE"], "1")
        self.assertEqual(env["PI_CODING_AGENT_DIR"], pi.agent_dir(self.cfg))
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertNotIn("CLAUDE_X", env)
        self.assertEqual([k for k, v in env.items() if v == SECRET], [pi.KEY_VAR])


class Serve(Base):
    def test_idle_pi_gets_ONE_prompt_for_all_events_and_the_ack_follows_acceptance(self):
        inbox = FakeInbox(["one", "two", "three"])
        s, child = self.sup(inbox=inbox)
        s.start_child()
        s.deliver()
        self.assertEqual(child.kinds(), ["prompt"])
        msg = [c for c in child.sent if c["type"] == "prompt"][0]["message"]
        self.assertTrue(msg.startswith("3 new in inbox:"))
        for t in ("one", "two", "three"):
            self.assertIn(t, msg)
        self.assertEqual((inbox.acks, inbox.count()), (1, 0))

    def test_busy_pi_gets_a_follow_up(self):
        inbox = FakeInbox(["later"])
        s, child = self.sup(child=FakeChild(streaming=True), inbox=inbox)
        s.start_child()
        s.deliver()
        self.assertEqual(child.kinds(), ["follow_up"])
        self.assertEqual(inbox.count(), 0)

    def test_a_refused_send_never_acks(self):
        inbox = FakeInbox(["keep me"])
        s, child = self.sup(child=FakeChild(refuse={"prompt"}), inbox=inbox)
        s.start_child()
        s.deliver()
        self.assertEqual((inbox.acks, inbox.count()), (0, 1))

    def test_a_dead_pi_during_the_send_never_acks(self):
        inbox = FakeInbox(["keep me"])
        s, child = self.sup(child=FakeChild(die_on="prompt"), inbox=inbox)
        s.start_child()
        with self.assertRaises(pi_serve.ChildDead):
            s.deliver()
        self.assertEqual((inbox.acks, inbox.count()), (0, 1))

    def test_an_event_that_arrives_between_read_and_ack_is_sent_next_not_lost(self):
        inbox = FakeInbox(["first"])
        inbox.arrive_on_ack = ["late one"]
        s, child = self.sup(inbox=inbox)
        s.start_child()
        s.deliver()
        self.assertEqual(child.kinds(), ["prompt"])
        s.deliver()
        self.assertEqual(child.kinds(), ["prompt", "prompt"])
        late = [c for c in child.sent if c["type"] in ("prompt", "follow_up")][1]["message"]
        self.assertIn("late one", late)
        self.assertEqual(s.late, [])

    def test_an_empty_inbox_sends_nothing(self):
        s, child = self.sup()
        s.start_child()
        s.deliver()
        self.assertEqual(child.kinds(), [])

    def test_state_file_has_pid_session_status_context_and_last_event(self):
        s, child = self.sup()
        s.start_child()
        s.handle({"type": "agent_start"})
        st = pi.read_state("pi-role")
        self.assertEqual((st["pid"], st["status"], st["session_id"]), (os.getpid(), "busy", pi.session_id("pi-role")))
        self.assertEqual(st["last_event"]["type"], "agent_start")
        s.handle({"type": "agent_settled"})
        self.assertEqual(pi.read_state("pi-role")["status"], "idle")
        s.refresh()
        st = pi.read_state("pi-role")
        self.assertEqual(st["context"], {"tokens": 500, "window": 1000, "percent": 50})
        self.assertEqual(st["model"], "m-flash")
        self.assertEqual(st["session_file"], "/x/s.jsonl")

    def test_pi_dying_is_restarted_with_a_growing_pause(self):
        children = [FakeChild(), FakeChild(), FakeChild()]
        pauses = []
        s = pi_serve.Supervisor(self.cfg, "pi-role", spawn=lambda: children.pop(0), inbox=FakeInbox(),
                                sleep=lambda x: pauses.append(x))
        s.start_child()
        first = s.child
        first.dead = True
        first.q.put(None)
        with self.assertRaises(pi_serve.ChildDead):
            s.step()
        s.on_dead("x")
        self.assertTrue(first.stopped)
        s.start_child()
        s.child.dead = True
        s.child.q.put(None)
        with self.assertRaises(pi_serve.ChildDead):
            s.step()
        s.on_dead("x")
        self.assertEqual(pauses, [1, 2])
        self.assertEqual(s.restarts, 2)
        self.assertEqual(pi.read_state("pi-role")["status"], "restarting")

    def test_a_long_life_resets_the_pause(self):
        t = [1000.0]
        s = pi_serve.Supervisor(self.cfg, "pi-role", spawn=lambda: FakeChild(), inbox=FakeInbox(),
                                clock=lambda: t[0], sleep=lambda _x: None)
        s.start_child()
        s.pause = 5
        t[0] += pi_serve.STABLE + 1
        s.on_dead("x")
        self.assertEqual(s.pause, 0)

    def test_run_loop_survives_a_crash_and_stops_on_demand(self):
        kids = [FakeChild(die_on="get_state"), FakeChild()]
        s = pi_serve.Supervisor(self.cfg, "pi-role", spawn=lambda: kids.pop(0), inbox=FakeInbox(["x"]),
                                sleep=lambda _x: None)
        s.run(ticks=6)
        self.assertEqual(s.restarts, 1)
        self.assertEqual(pi.read_state("pi-role")["status"], "stopped")

    def test_provider_error_goes_to_the_fallback_journal_like_the_stop_failure_hook(self):
        s, _child = self.sup()
        s.start_child()
        s.handle({"type": "message_end", "message": {"role": "assistant", "stopReason": "error",
                                                     "errorMessage": "529 overloaded_error"}})
        s.handle({"type": "auto_retry_end", "success": False, "finalError": "429 rate limit exceeded"})
        s.handle({"type": "message_end", "message": {"role": "assistant", "stopReason": "error",
                                                     "errorMessage": "invalid api key"}})   # not a provider class
        rows = fallback.read_failures("pi-role")
        self.assertEqual([r["class"] for r in rows], ["overloaded", "rate_limit"])
        self.assertEqual(rows[0]["launcher"], "pi-sub-a")
        self.assertEqual(pi.read_state("pi-role")["errors"], 3)

    def test_compact_request_runs_when_idle_and_answers(self):
        s, child = self.sup()
        s.start_child()
        with open(pi.ctl_path("pi-role"), "w") as f:
            json.dump({"cmd": "compact", "focus": "keep pointers"}, f)
        s.control()
        c = [c for c in child.sent if c["type"] == "compact"]
        self.assertEqual(c[0]["customInstructions"], "keep pointers")
        with open(pi.ctl_path("pi-role") + ".done") as f:
            done = json.load(f)
        self.assertTrue(done["ok"])
        self.assertFalse(os.path.exists(pi.ctl_path("pi-role")))

    def test_compact_request_waits_while_pi_works(self):
        s, child = self.sup(child=FakeChild(streaming=True))
        s.start_child()
        with open(pi.ctl_path("pi-role"), "w") as f:
            json.dump({"cmd": "compact"}, f)
        s.control()
        self.assertEqual(child.kinds(), [])
        self.assertTrue(os.path.exists(pi.ctl_path("pi-role")))

    def test_harness_compact_without_a_supervisor_says_so(self):
        r = harness.get("pi").compact(self.cfg, "pi-role", "")
        self.assertFalse(r.ok)
        self.assertIn("no supervisor", r.text)


class Transcript(Base):
    def test_stats_rows_read_pi_session_file(self):
        f = os.path.join(self.tmp, "s.jsonl")
        lines = [{"type": "session", "id": "x"},
                 {"type": "message", "timestamp": "2026-12-26T10:00:00.000Z",
                  "message": {"role": "assistant", "model": "m-flash", "stopReason": "stop",
                              "usage": {"totalTokens": 1200, "cost": {"total": 0.5}}}},
                 {"type": "compaction", "timestamp": "2026-12-26T10:05:00.000Z", "tokensBefore": 1200},
                 {"type": "message", "timestamp": "2026-12-26T10:06:00.000Z",
                  "message": {"role": "assistant", "model": "m-flash", "stopReason": "error",
                              "usage": {"totalTokens": 300}}}]
        with open(f, "w") as fh:
            fh.write("\n".join(json.dumps(x) for x in lines) + "\nnot json\n")
        r = pi.scan_session(f, since=0)
        self.assertEqual((r["tokens"], r["compactions"], r["errors"], r["model"]), (300, 1, 1, "m-flash"))
        pi.write_state("pi-role", {"pid": os.getpid(), "status": "idle", "session_file": f,
                                   "context": {"tokens": 300, "window": 1000, "percent": 30}})
        rows = harness.get("pi").stats_rows(self.cfg, 0, False, None, set())
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["name"], rows[0]["harness"], rows[0]["tokens"], rows[0]["window"], rows[0]["pct"]),
                         ("pi-role", "pi", 300, 1000, 30))
        self.assertEqual(rows[0]["compacts_total"], {"auto": 1, "manual": 0})
        self.assertIn(rows[0]["name"], [x["name"] for x in stats.collect(self.cfg, 0, False)])


@unittest.skipUnless(shutil.which("node"), "node is needed for the guard table")
class Guard(unittest.TestCase):
    """aia-guard.ts is run by node (type stripping) over the same table the Claude bash-lint hook is tested with."""
    CLI = os.path.join(os.path.dirname(__file__), "..", "pi", "extensions", "lint-cli.mjs")

    @classmethod
    def table(cls, cmds):
        r = subprocess.run(["node", cls.CLI], input=json.dumps(cmds), capture_output=True, text=True, timeout=60)
        assert r.returncode == 0, r.stderr
        return json.loads(r.stdout)

    def test_the_brace_rule_matches_bash_lint_on_its_whole_table(self):
        import test_bash_lint as tb
        cmds = tb.BLOCK + tb.BLOCK_BT + tb.PASS + ['echo "a ' + '$' + '{x}"', 'echo "x $(echo "' + '$' + '{y}")"', 'echo "unterminated ' + '$' + '{x']
        got = self.table(cmds)
        for c, g in zip(cmds, got):
            self.assertEqual(g["brace"], bash_lint.has_brace_in_double_quotes(c), c)
            self.assertEqual(g["backtick"], bash_lint.has_backtick_in_double_quotes(c), c)
            self.assertEqual(g["lint"] is not None, g["brace"] or g["backtick"] or g["rm"] or g["pkill"], c)
        self.assertTrue(any(g["brace"] for g in got) and not all(g["brace"] for g in got))

    def test_rm_and_pkill_rules(self):
        cmds = ["rm foo", "rm -rf build/x", "ls && rm a/b", "rm -rf /tmp/x", "rm /tmp/a /tmp/b", "echo rm foo",
                "pkill -f server", "pkill -9f x", "pkill --full x", "pkill server", "kill 123", "ls -f"]
        want = [("rm", True), ("rm", True), ("rm", True), ("rm", False), ("rm", False), ("rm", False),
                ("pkill", True), ("pkill", True), ("pkill", True), ("pkill", False), ("pkill", False), ("pkill", False)]
        got = self.table(cmds)
        for c, g, (k, v) in zip(cmds, got, want):
            self.assertEqual(g[k], v, c)


if __name__ == "__main__":
    unittest.main()
