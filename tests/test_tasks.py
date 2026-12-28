"""aia tasks: the session's open obligations (ai-plan stages, hanging rows, home control dates), the digest signature,
the dispatcher's `tasks` step and `aia tasks show` (docs/tasks.md). The ai-plan server is a local HTTP fake."""

from __future__ import annotations

import datetime
import http.server
import io
import json
import os
import sys
import textwrap
import threading
import time
import unittest
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout

from helpers import Isolated

from aia import config, dispatch, idle, limits, sleep, tasks

FAKE_AIMOST = textwrap.dedent('''\
    #!/usr/bin/env python3
    import json, os, sys
    T = os.environ["AIA_TEST_DIR"]
    with open(os.path.join(T, "calls"), "a") as f:
        f.write(json.dumps(["aimost"] + sys.argv[1:]) + "\\n")
    w = os.path.join(T, "world.json")
    sys.exit(json.load(open(w)).get("aimost_rc", 0) if os.path.exists(w) else 0)
''')

SID = "s-1"
NAME = "ai-most-agents"
AGENT = "ag"
KEY = "acc.ag"


def at(y, mo, d, hh=0, mi=0) -> float:
    return datetime.datetime(y, mo, d, hh, mi).timestamp()


NOW = at(2026, 12, 28, 18, 0)


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = tasks.main(list(argv))
    return rc, out.getvalue(), err.getvalue()


class MockPlan:
    """A local fake of the ai-plan server: /api/plans/<plan>/rows and /api/hanging."""

    def __init__(self, token: str):
        self.token = token
        self.plan = "myplan"
        self.rows = []
        self.hanging = []
        self.agent_key = KEY
        self.fail = 0
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if outer.fail:
                    self.send_response(outer.fail)
                    self.end_headers()
                    return
                if self.headers.get("Authorization") != "Bearer " + outer.token:
                    self.send_response(401)
                    self.end_headers()
                    return
                u = urllib.parse.urlparse(self.path)
                if u.path == "/api/plans/%s/rows" % outer.plan:
                    body = {"name": outer.plan, "rows": outer.rows}
                elif u.path == "/api/hanging":
                    q = urllib.parse.parse_qs(u.query)
                    body = {"kind": "hanging", "agent": outer.agent_key if q.get("agent") == [AGENT] else "",
                            "rows": outer.hanging}
                else:
                    self.send_response(404)
                    self.end_headers()
                    return
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.server = MockPlan("tok-secret")
        self.addCleanup(self.server.close)
        self.env_file = os.path.join(self.tmp, "aiplan.env")
        self.write(self.env_file, "PLAN_URL=http://127.0.0.1:%d\nPLAN_TOKEN=tok-secret\n"
                                  "PLAN_PUBLIC_URL=https://plans.example/plan\n" % self.server.port)
        self.config({"tasks": {"sessions": {NAME: {"plan": "myplan", "agent": AGENT, "env_file": self.env_file}}}},
                    user=True)
        self.cfg = config.load()
        aimost = os.path.join(self.tmp, "aimost")
        self.write(aimost, FAKE_AIMOST)
        os.chmod(aimost, 0o755)
        os.environ["AIA_AIMOST"] = aimost
        os.environ["AIA_NOW"] = str(NOW)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.write(os.path.join(self.tmp, "data", "pins", SID), self.home + "\n")
        self.agents("idle")
        self.rows()

    def agents(self, status="idle"):
        self.load_world()
        self.world["agents"] = [{"kind": "interactive", "name": NAME, "status": status, "sessionId": SID}]
        self.save_world()

    def rows(self, *extra):
        self.server.rows = [
            {"key": "s1", "title": "First stage", "status": "progress", "track": "t", "start": "2026-12-20",
             "end": "2026-12-29", "waitingOwner": False, "waitingExternal": False, "mr": [],
             "now": {"text": "doing the thing"}, "agent": {"key": KEY, "name": AGENT}},
            {"key": "s2", "title": "Done stage", "status": "done", "track": "t", "start": "2026-12-19",
             "end": "2026-12-19", "waitingOwner": False, "waitingExternal": False, "mr": [],
             "agent": {"key": KEY, "name": AGENT}},
            {"key": "s3", "title": "Someone else's", "status": "plan", "track": "t", "start": "2026-12-20",
             "end": "2026-12-30", "waitingOwner": False, "waitingExternal": False, "mr": [],
             "agent": {"key": "acc.other", "name": "other"}},
            {"key": "s4", "title": "Waits for the owner", "status": "plan", "track": "t", "start": "2026-12-27",
             "end": "2026-12-31", "waitingOwner": True, "waitingExternal": False, "mr": ["repo!7"],
             "agent": {"key": KEY, "name": AGENT}},
        ] + list(extra)
        self.server.hanging = [
            {"plan": "myplan", "key": "s1", "title": "First stage", "status": "progress", "kind": "stale",
             "since": "2026-12-21", "why": "no events for 5 working days", "agent": {"key": KEY, "name": AGENT}},
            {"plan": "myplan", "key": "nobody", "title": "Nobody's", "status": "plan", "kind": "late",
             "since": "2026-12-01", "why": "baseline old"},
            {"plan": "myplan", "key": "other", "title": "Other's", "status": "plan", "kind": "external",
             "since": "2026-12-02", "why": "waits", "agent": {"key": "acc.other", "name": "other"}},
        ]

    def aimost_puts(self):
        return [c for c in self.calls("aimost") if c[1:3] == ["inbox", "put"]]

    def state(self, name=NAME):
        p = os.path.join(self.tmp, "data", "tasks", name + ".json")
        return json.loads(self.read(p)) if os.path.exists(p) else None

    def focus(self, text):
        self.write(os.path.join(self.home, "focus.md"), text)


class Collect(Base):
    def test_digest_takes_only_the_agents_open_stages_and_own_hanging_rows(self):
        d = tasks.digest(self.cfg, NAME, tasks.entries(self.cfg)[NAME], NOW, SID)
        self.assertEqual([s["key"] for s in d["stages"]], ["s1", "s4"])
        self.assertEqual([h["key"] for h in d["hanging"]], ["s1"])
        self.assertEqual(d["agent_key"], KEY)
        self.assertEqual(d["link"], "https://plans.example/plan/p/myplan")
        self.assertEqual(d["stages"][0]["now"], "doing the thing")
        self.assertEqual(d["stages"][1]["mr"], ["repo!7"])
        self.assertTrue(d["stages"][1]["waitingOwner"])

    def test_control_dates_come_from_focus_and_the_head_of_context(self):
        self.focus("brief\n\nПроверить: 2026-12-29 10:00 — ждём ответ\nCheck: 30.12 09:00 — second\n")
        self.write(os.path.join(self.home, "context.md"),
                   "## Сейчас\nконтроль: 2026-12-28 18:00 — тест\n" + "x" * 9000 + "\nПроверить: 2027-01-05 — далеко\n")
        checks = tasks.control_dates(self.home, NOW)
        self.assertEqual([(c["due"], c["due_now"], c["what"]) for c in checks], [
            ("2026-12-28 18:00", True, "тест"),
            ("2026-12-29 10:00", False, "ждём ответ"),
            ("2026-12-30 09:00", False, "second"),
        ])

    def test_a_date_only_control_is_due_from_the_start_of_its_day(self):
        self.focus("Проверить: 2026-12-28 — сегодня\n")
        self.assertTrue(tasks.control_dates(self.home, NOW)[0]["due_now"])
        self.assertFalse(tasks.control_dates(self.home, at(2026, 12, 27, 23, 59))[0]["due_now"])

    def test_control_dates_are_read_in_the_sessions_timezone(self):
        from zoneinfo import ZoneInfo
        self.focus("Проверить: 2026-12-28 19:00 — вечер\n")
        now = datetime.datetime(2026, 12, 28, 17, 0, tzinfo=datetime.timezone.utc).timestamp()
        berlin = tasks.control_dates(self.home, now, "Europe/Berlin")[0]
        moscow = tasks.control_dates(self.home, now, "Europe/Moscow")[0]
        self.assertEqual(berlin["ts"], int(datetime.datetime(2026, 12, 28, 19, 0,
                                                             tzinfo=ZoneInfo("Europe/Berlin")).timestamp()))
        self.assertEqual(berlin["due"], "2026-12-28 19:00")
        self.assertEqual(moscow["due"], "2026-12-28 19:00")
        self.assertNotEqual(berlin["ts"], moscow["ts"])
        self.assertFalse(berlin["due_now"])       # 18:00 in Berlin
        self.assertTrue(moscow["due_now"])        # 20:00 in Moscow

    def test_the_sessions_timezone_comes_from_its_process(self):
        self.proc(150, 1, ["claude"], {"TZ": "Europe/Berlin"})
        self.assertEqual(tasks._row_tz({"pid": 150}), "Europe/Berlin")
        self.assertEqual(tasks._row_tz({"pid": 151}), "")
        self.assertEqual(tasks._row_tz({}), "")

    def test_show_prints_the_facts_and_the_anchor_and_json_the_same(self):
        self.focus("СЕЙЧАС: делаю этап s1\n")
        o = os.environ.get("CLAUDE_CODE_SESSION_ID")
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.named(SID, NAME)
        try:
            rc, out, err = run("show")
            self.assertEqual(rc, 0, err)
            self.assertIn("plan myplan · agent ag (acc.ag)", out)
            self.assertIn("https://plans.example/plan/p/myplan", out)
            self.assertIn("- s1 · progress · 2026-12-20..2026-12-29 · First stage", out)
            self.assertIn("    now: doing the thing", out)
            self.assertIn("- stale myplan/s1", out)
            self.assertNotIn("nobody", out)
            self.assertNotIn("Done stage", out)
            self.assertIn("Anchor (focus.md): СЕЙЧАС: делаю этап s1", out)
            rc, out, err = run("show", "--json")
            self.assertEqual(rc, 0, err)
            d = json.loads(out)
            self.assertEqual([s["key"] for s in d["stages"]], ["s1", "s4"])
            self.assertEqual(d["session"], NAME)
        finally:
            if o is None:
                os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
            else:
                os.environ["CLAUDE_CODE_SESSION_ID"] = o

    def test_show_of_an_unswitched_calling_session_is_silent_and_an_unknown_name_is_an_error(self):
        os.environ["CLAUDE_CODE_SESSION_ID"] = SID
        self.named(SID, "some-other-session")
        rc, out, err = run("show")
        self.assertEqual((rc, out, err), (0, "", ""))
        rc, out, err = run("show", "no-such-session")
        self.assertEqual(rc, 1)
        self.assertIn("has no tasks entry", err)

    def test_the_error_is_a_digest_of_its_own_not_an_empty_list(self):
        self.server.fail = 503
        with self.assertRaises(tasks.TasksError) as cm:
            tasks.digest(self.cfg, NAME, tasks.entries(self.cfg)[NAME], NOW, SID)
        self.assertEqual(str(cm.exception), "server did not answer (HTTP 503)")
        self.assertEqual(tasks.signature({"error": str(cm.exception)}), "error:server did not answer (HTTP 503)")

    def test_no_connection_file_is_a_clear_error_without_secrets(self):
        os.unlink(self.env_file)
        with self.assertRaises(tasks.TasksError) as cm:
            tasks.digest(self.cfg, NAME, tasks.entries(self.cfg)[NAME], NOW, SID)
        self.assertIn("no aiplan connection", str(cm.exception))
        self.assertNotIn("tok-secret", str(cm.exception))

    def test_entries_default_the_agent_and_the_env_file(self):
        cfg = {"tasks": {"sessions": {"r1": {"plan": "p"}, "bad": {}, "r2": {"plan": "p", "agent": "a",
                                                                           "env_file": "/x.env"}}}}
        self.assertEqual(tasks.entries(cfg), {
            "r1": {"plan": "p", "agent": "r1", "env_file": "~/.config/aiplan/env"},
            "r2": {"plan": "p", "agent": "a", "env_file": "/x.env"},
        })


class Pass(Base):
    def test_a_changed_digest_is_delivered_once_and_an_unchanged_one_is_silent(self):
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 1})
        puts = self.aimost_puts()
        self.assertEqual(len(puts), 1)
        self.assertEqual(puts[0][3], NAME)
        text = puts[0][4]
        self.assertIn("aia tasks → ai-most-agents: your open obligations changed (plan myplan, agent ag).", text)
        self.assertIn("- s1 · progress · 2026-12-20..2026-12-29 · First stage", text)
        self.assertIn("[waits for a decision]", text)
        self.assertIn("- stale myplan/s1: no events for 5 working days", text)
        self.assertIn("--from", puts[0])
        self.assertIn("aia-tasks", puts[0])
        self.assertIsNotNone(self.state()["sig"])
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 0})
        self.assertEqual(len(self.aimost_puts()), 1)
        self.assertEqual(self.log("tasks").count("deliver ai-most-agents via aimost"), 1)

    def test_a_status_change_gives_a_new_digest(self):
        tasks.pass_once(self.cfg)
        self.server.rows[0]["status"] = "done"
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 1})
        text = self.aimost_puts()[-1][4]
        self.assertIn("Open stages (1):", text)
        self.assertNotIn("· s1 ·", text)

    def test_closing_everything_leaves_the_digest_and_cleans_the_state(self):
        tasks.pass_once(self.cfg)
        self.server.rows = [r for r in self.server.rows if r["status"] == "done"]
        self.server.hanging = []
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 0})
        self.assertEqual(len(self.aimost_puts()), 1)
        self.assertIsNone(self.state())
        self.assertIn("clear ai-most-agents: no open obligations", self.log("tasks"))

    def test_a_busy_session_gets_the_digest_once_at_the_next_free_pass(self):
        self.agents("busy")
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 0})
        self.assertEqual(self.aimost_puts(), [])
        self.assertIsNone(self.state())
        self.agents("idle")
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 1})
        self.assertEqual(len(self.aimost_puts()), 1)
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 0})
        self.assertEqual(len(self.aimost_puts()), 1)

    def test_a_control_date_gives_one_signal_when_its_time_comes(self):
        due = at(2026, 12, 28, 19, 0)
        self.focus("Проверить: %s — ждём ответ ai-playbooks\n" % time.strftime("%Y-%m-%d %H:%M", time.localtime(due)))
        self.assertEqual(tasks.pass_once(self.cfg, now=due - 60), {"count": 1})
        first = self.aimost_puts()[-1][4]
        self.assertIn("control date 2026-12-28 19:00: ждём ответ ai-playbooks", first)
        self.assertNotIn("DUE NOW", first)
        self.assertEqual(tasks.pass_once(self.cfg, now=due - 30), {"count": 0})   # before due: unchanged
        self.assertEqual(tasks.pass_once(self.cfg, now=due + 60), {"count": 1})   # due: one signal
        due_text = self.aimost_puts()[-1][4]
        self.assertIn("DUE NOW 2026-12-28 19:00: ждём ответ ai-playbooks", due_text)
        self.assertEqual(tasks.pass_once(self.cfg, now=due + 600), {"count": 0})  # still due: silent
        self.assertEqual(tasks.pass_once(self.cfg, now=due + 3600), {"count": 0})
        self.assertEqual(len(self.aimost_puts()), 2)

    def test_editing_the_anchor_text_alone_is_not_a_new_signal(self):
        self.focus("СЕЙЧАС: одно\n")
        tasks.pass_once(self.cfg)
        self.focus("СЕЙЧАС: другое\n")
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 0})
        self.assertEqual(len(self.aimost_puts()), 1)

    def test_the_server_error_is_delivered_and_logged_once_and_the_digest_comes_when_it_answers(self):
        self.server.fail = 503
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 1})
        err = self.aimost_puts()[-1][4]
        self.assertIn("aia tasks → ai-most-agents: server did not answer (HTTP 503)", err)
        self.assertIn("NOT checked", err)
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 0})
        self.assertEqual(len(self.aimost_puts()), 1)
        self.assertEqual(self.log("tasks").count("error: server did not answer (HTTP 503)"), 1)
        self.server.fail = 0
        self.assertEqual(tasks.pass_once(self.cfg), {"count": 1})
        self.assertIn("your open obligations changed", self.aimost_puts()[-1][4])

    def test_dry_run_reads_and_prints_but_writes_and_sends_nothing(self):
        rc, out, err = run("once", "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertIn("ai-most-agents: would deliver", out)
        self.assertEqual(self.aimost_puts(), [])
        self.assertIsNone(self.state())

    def test_the_dispatcher_pass_runs_the_tasks_step(self):
        import unittest.mock
        with unittest.mock.patch.object(limits, "collect", return_value=[]), \
             unittest.mock.patch.object(idle, "_pass", return_value=0), \
             unittest.mock.patch.object(sleep, "_pass", return_value=0):
            res = dispatch.once(self.cfg, now=NOW)
        self.assertEqual(res["steps"]["tasks"], {"count": 1})
        self.assertIn(", tasks 1", self.log("dispatch").splitlines()[-1])
        self.assertEqual(len(self.aimost_puts()), 1)


class Skills(unittest.TestCase):
    def test_every_wake_up_skill_names_the_tasks_step(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for rel in ("skills/wake-up/SKILL.md", "mcode/skills/wake-up/SKILL.md", "opencode/skills/wake-up/SKILL.md"):
            with open(os.path.join(root, rel), encoding="utf-8") as f:
                text = f.read()
            self.assertIn("aia tasks show", text, rel)
            self.assertIn("Проверить:", text, rel)


if __name__ == "__main__":
    unittest.main()
