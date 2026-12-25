"""OpenCode V2 roles (wake-list entries with adapter = "opencode"): args, launch line, session map, service API, status."""

from __future__ import annotations

import base64
import io
import json
import os
import signal
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from helpers import Isolated

from aia import config, harness, opencode, restart, sessions


def out_of(fn, *a):
    o, e = io.StringIO(), io.StringIO()
    with redirect_stdout(o), redirect_stderr(e):
        rc = fn(*a)
    return rc, o.getvalue() + e.getvalue()

SID = "ses_abc123"


class Base(Isolated):
    KEYS = ("AIA_OPENCODE_WAKE_LIST", "AIA_OPENCODE_SESSIONS", "AIA_OPENCODE_SERVICE", "AIA_OPENCODE_DB",
            "AIMOST_OPENCODE_BIN", "AIMOST_STATE_DIR", "CLAUDE_CODE_SESSION_ID", "AIMOST_ROLE")

    def setUp(self):
        super().setUp()
        self._saved = {k: os.environ.get(k) for k in self.KEYS}
        for k in self.KEYS:
            os.environ.pop(k, None)
        os.environ["AIA_OPENCODE_WAKE_LIST"] = os.path.join(self.tmp, "wake.list")
        os.environ["AIA_OPENCODE_SESSIONS"] = os.path.join(self.tmp, "opencode-sessions.json")
        os.environ["AIA_OPENCODE_SERVICE"] = os.path.join(self.tmp, "service.json")
        os.environ["AIA_OPENCODE_DB"] = os.path.join(self.tmp, "opencode.db")
        self.write(os.environ["AIA_OPENCODE_WAKE_LIST"],
                   'version = 1\n\n[[entry]]\nname = "cx-role"\nadapter = "codex"\nargs = ["-C", "%s"]\n\n'
                   '[[entry]]\nname = "oc-role"\nadapter = "opencode"\nrelaunch = "warn"\n'
                   'args = ["--cwd", "%s", "-m", "opencode/big-pickle", "--agent", "oc-role", "--auto"]\n'
                   % (self.project, self.project))
        self.write(os.environ["AIA_OPENCODE_SESSIONS"], json.dumps({"oc-role": SID}))
        self.cfg = config.load()

    def tearDown(self):
        for k, v in self._saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        super().tearDown()


class Roles(Base):
    def test_roles_read_only_the_opencode_entries_and_split_args(self):
        r = opencode.roles(self.cfg)
        self.assertEqual(sorted(r), ["oc-role"])
        e = r["oc-role"]
        self.assertEqual((e["cwd"], e["model"], e["agent"]), (self.project, "opencode/big-pickle", "oc-role"))
        self.assertEqual(e["tui"], ["--auto"])
        self.assertEqual(e["relaunch"], "warn")

    def test_missing_or_broken_list_is_no_roles(self):
        os.unlink(os.environ["AIA_OPENCODE_WAKE_LIST"])
        self.assertEqual(opencode.roles(self.cfg), {})
        self.write(os.environ["AIA_OPENCODE_WAKE_LIST"], "[[entry]\nname = ")
        self.assertEqual(opencode.roles(self.cfg), {})

    def test_launch_line_new_and_resume(self):
        e = opencode.role(self.cfg, "oc-role")
        self.assertEqual(opencode.launch_argv(self.cfg, "oc-role", e),
                         ["opencode2", "--session", SID, "--auto"])
        os.unlink(os.environ["AIA_OPENCODE_SESSIONS"])
        self.assertEqual(opencode.launch_argv(self.cfg, "oc-role", e), ["opencode2", "--auto"])
        os.environ["AIMOST_OPENCODE_BIN"] = "/opt/oc/opencode2"
        self.assertEqual(opencode.launch_argv(self.cfg, "oc-role", e, extra=["--standalone"]),
                         ["/opt/oc/opencode2", "--auto", "--standalone"])

    def test_note_session_is_first_wins_and_keeps_other_roles(self):
        self.assertEqual(opencode.note_session("oc-role", "ses_other"), SID)
        self.assertEqual(opencode.note_session("oc-new", "ses_new"), "ses_new")
        self.assertEqual(opencode.session_map(), {"oc-role": SID, "oc-new": "ses_new"})
        self.assertIsNone(opencode.note_session("oc-third", SID))  # another role already owns this id
        self.assertEqual(opencode.session_map(), {"oc-role": SID, "oc-new": "ses_new"})

    def test_calling_role_and_session_by_cwd_of_role(self):
        sub = os.path.join(self.project, "sub", "dir")
        os.makedirs(sub)
        old = os.getcwd()
        try:
            os.chdir(sub)
            self.assertEqual(opencode.calling_role(self.cfg), "oc-role")
            self.assertEqual(opencode.calling_session_id(self.cfg), SID)
            os.environ["CLAUDE_CODE_SESSION_ID"] = "claude-sid"
            self.assertEqual(opencode.calling_session_id(self.cfg), "claude-sid")
            os.chdir(self.tmp)
            self.assertEqual(opencode.calling_role(self.cfg), "")
            self.assertEqual(opencode.calling_session_id(self.cfg), "claude-sid")
        finally:
            os.chdir(old)

    def test_parse_model(self):
        self.assertEqual(opencode.parse_model("opencode/big-pickle"),
                         {"id": "big-pickle", "providerID": "opencode"})
        self.assertEqual(opencode.parse_model("go/deepseek-v4.1-flash#high"),
                         {"id": "deepseek-v4.1-flash", "providerID": "go", "variant": "high"})
        self.assertIsNone(opencode.parse_model("big-pickle"))
        self.assertIsNone(opencode.parse_model("/x"))
        self.assertIsNone(opencode.parse_model(""))


class FakeV2:
    """A minimal V2 service: routes {(method, path): (status, payload)}; records requests and checks Basic auth."""

    def __init__(self, password="secret"):
        self.password = password
        self.routes = {}
        self.requests = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else None
                outer.requests.append({"method": self.command, "path": self.path, "body": body,
                                       "auth": self.headers.get("Authorization")})
                key = (self.command, self.path)
                if key not in outer.routes:
                    self.send_response(404)
                    self.end_headers()
                    self.wfile.write(b'{"error":"not found"}')
                    return
                st, payload = outer.routes[key]
                if callable(payload):
                    payload = payload(body)
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(st)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_PATCH = do_DELETE = _do

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.thread = threading.Thread(target=lambda: self.srv.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Service(Base):
    def setUp(self):
        super().setUp()
        self.config({"providers": {"go": "claude-go"}}, user=True)
        self.v2 = FakeV2()
        self.addCleanup(self.v2.close)
        self.write(os.environ["AIA_OPENCODE_SERVICE"],
                   json.dumps({"id": "x", "version": "2.6.6", "url": self.v2.url, "pid": 1, "password": "secret"}))
        self.v2.routes[("GET", "/api/session/" + SID)] = (200, {"data": {"id": SID, "title": "oc-role"}})
        self.v2.routes[("GET", "/api/session/%s/permission" % SID)] = (200, {"data": []})
        self.v2.routes[("GET", "/api/session/%s/form" % SID)] = (200, {"data": []})
        self.v2.routes[("GET", "/api/session/active")] = (200, {"data": {}})

    def test_service_reads_url_and_password(self):
        self.assertEqual(opencode.service(self.cfg), {"url": self.v2.url, "password": "secret"})
        self.write(os.environ["AIA_OPENCODE_SERVICE"], json.dumps({"url": self.v2.url}))
        self.assertIsNone(opencode.service(self.cfg))
        os.unlink(os.environ["AIA_OPENCODE_SERVICE"])
        self.assertIsNone(opencode.service(self.cfg))

    def test_status_idle_busy_waiting(self):
        self.assertEqual(opencode.status(self.cfg, "oc-role"), ("idle", "opencode: idle"))
        self.v2.routes[("GET", "/api/session/active")] = (200, {"data": {SID: {"type": "running"}}})
        self.assertEqual(opencode.status(self.cfg, "oc-role")[0], "busy")
        self.v2.routes[("GET", "/api/session/%s/permission" % SID)] = (
            200, {"data": [{"id": "per_1", "action": "read", "resources": ["secret.env"]}]})
        st, why = opencode.status(self.cfg, "oc-role")
        self.assertEqual(st, "waiting")
        self.assertIn("read secret.env", why)
        self.v2.routes[("GET", "/api/session/%s/permission" % SID)] = (200, {"data": []})
        self.v2.routes[("GET", "/api/session/%s/form" % SID)] = (200, {"data": [{"id": "f1"}]})
        self.assertEqual(opencode.status(self.cfg, "oc-role")[0], "waiting")

    def test_status_unknown_cases(self):
        self.assertEqual(opencode.status(self.cfg, "nobody")[0], "unknown")
        os.unlink(os.environ["AIA_OPENCODE_SERVICE"])
        self.assertEqual(opencode.status(self.cfg, "oc-role")[0], "unknown")
        self.write(os.environ["AIA_OPENCODE_SERVICE"],
                   json.dumps({"url": self.v2.url, "password": "secret"}))
        self.v2.routes[("GET", "/api/session/" + SID)] = (404, {"error": "not found"})
        self.assertEqual(opencode.status(self.cfg, "oc-role")[0], "unknown")

    def test_status_unknown_when_service_is_down(self):
        self.v2.close()
        self.assertEqual(opencode.status(self.cfg, "oc-role")[0], "unknown")
        self.assertEqual(opencode.api(self.cfg, "GET", "/api/session/active"), (0, None))

    def test_requests_carry_basic_auth(self):
        opencode.status(self.cfg, "oc-role")
        tok = base64.b64encode(b"opencode:secret").decode()
        self.assertTrue(self.v2.requests)
        for r in self.v2.requests:
            self.assertEqual(r["auth"], "Basic " + tok)

    def test_session_create_sends_title_agent_model_location_metadata(self):
        self.v2.routes[("POST", "/api/session")] = (200, {"data": {"id": "ses_new", "title": "oc-role"}})
        sid = opencode.session_create(self.cfg, "oc-role", self.project, agent="oc-role", model="opencode/big-pickle")
        self.assertEqual(sid, "ses_new")
        req = self.v2.requests[-1]
        self.assertEqual(req["method"], "POST")
        self.assertEqual(req["body"]["title"], "oc-role")
        self.assertEqual(req["body"]["agent"], "oc-role")
        self.assertEqual(req["body"]["model"], {"id": "big-pickle", "providerID": "opencode"})
        self.assertEqual(req["body"]["location"], {"directory": os.path.abspath(self.project)})
        self.assertEqual(req["body"]["metadata"], {"role": "oc-role"})
        self.assertIsNone(opencode.session_create(self.cfg, "oc-role", self.project, model="big-pickle"))

    def test_usage_prompt_compact_and_permission_reply(self):
        self.v2.routes[("GET", "/api/experimental/session/%s/context/usage" % SID)] = (
            200, {"data": {"compacted": True, "compactionCount": 1,
                           "window": {"measured": 9122, "limit": 160000}}})
        u = opencode.session_usage(self.cfg, SID)
        self.assertEqual((u["window"]["measured"], u["window"]["limit"], u["compacted"]), (9122, 160000, True))
        self.v2.routes[("POST", "/api/session/%s/prompt" % SID)] = (200, {"data": {"id": "msg_1", "type": "user"}})
        st, val = opencode.session_prompt(self.cfg, SID, "/wake-up focus", metadata={"source": "wake"})
        self.assertEqual(st, 200)
        self.assertEqual(self.v2.requests[-1]["body"],
                         {"text": "/wake-up focus", "delivery": "queue", "metadata": {"source": "wake"}})
        self.v2.routes[("POST", "/api/session/%s/compact" % SID)] = (200, {"data": {"id": "msg_2", "type": "compaction"}})
        st, _ = opencode.session_compact(self.cfg, SID)
        self.assertEqual(st, 200)
        self.assertEqual(self.v2.requests[-1]["body"], {"delivery": "queue"})
        self.v2.routes[("POST", "/api/session/%s/permission/per_1/reply" % SID)] = (200, {"data": {}})
        self.assertTrue(opencode.permission_reply(self.cfg, SID, "per_1", "once"))
        self.assertEqual(self.v2.requests[-1]["body"], {"decision": "once"})


class V2Base(Base):
    """Base with a fake V2 service answering the discovery file and the idle session `SID`."""

    def setUp(self):
        super().setUp()
        self.config({"providers": {"go": "claude-go"}}, user=True)
        self.v2 = FakeV2()
        self.addCleanup(self.v2.close)
        self.write(os.environ["AIA_OPENCODE_SERVICE"],
                   json.dumps({"url": self.v2.url, "password": "secret"}))
        self.v2.routes[("GET", "/api/session/" + SID)] = (200, {"data": {"id": SID, "title": "oc-role"}})
        self.v2.routes[("GET", "/api/session/%s/permission" % SID)] = (200, {"data": []})
        self.v2.routes[("GET", "/api/session/%s/form" % SID)] = (200, {"data": []})
        self.v2.routes[("GET", "/api/session/active")] = (200, {"data": {}})


class Compact(V2Base):
    """`aia compact request` from an OpenCode role shell: the request goes through the V2 service API."""

    def setUp(self):
        super().setUp()
        from aia import home
        self.home_dir = os.path.join(self.tmp, "home")
        os.makedirs(self.home_dir)
        self.write(os.path.join(self.home_dir, "context.md"), "state\n")
        home.set_home(self.cfg, SID, self.home_dir)
        self.config({"compact": {"poll": 0.05, "opencode_wait_timeout": 5, "opencode_compact_timeout": 5}}, user=True)
        self.old = os.getcwd()
        os.chdir(self.project)
        self.addCleanup(os.chdir, self.old)

    def usage_route(self, counts):
        calls = {"n": 0}

        def fn(body):
            i = min(calls["n"], len(counts) - 1)
            calls["n"] += 1
            n = counts[i]
            return {"data": {"compacted": n > 0, "compactionCount": n,
                             "window": {"measured": 0, "limit": 160000}}}

        self.v2.routes[("GET", "/api/experimental/session/%s/context/usage" % SID)] = (200, fn)

    def test_request_compacts_through_the_api_then_sends_the_wake_up_skill(self):
        from aia import compact, state
        self.usage_route([0, 1])
        self.v2.routes[("POST", "/api/session/%s/compact" % SID)] = (
            200, {"data": {"id": "msg_c", "type": "compaction"}})
        self.v2.routes[("POST", "/api/session/%s/prompt" % SID)] = (200, {"data": {"id": "msg_w", "type": "user"}})
        rc = compact.request(["brief for opencode"])
        self.assertEqual(rc, 0)
        compact_calls = [r for r in self.v2.requests
                         if r["method"] == "POST" and r["path"] == "/api/session/%s/compact" % SID]
        self.assertEqual(len(compact_calls), 1)
        self.assertEqual(compact_calls[0]["body"], {"delivery": "queue"})
        prompt_calls = [r for r in self.v2.requests
                        if r["method"] == "POST" and r["path"] == "/api/session/%s/prompt" % SID]
        self.assertEqual(len(prompt_calls), 1)
        self.assertEqual(prompt_calls[0]["body"],
                         {"text": "brief for opencode", "delivery": "queue", "skills": [{"id": "wake-up"}],
                          "metadata": {"source": "wake"}})
        req = os.path.join(state.state_dir("compact"), SID + ".json.fired")
        self.assertFalse(os.path.exists(req))

    def test_no_wake_compacts_without_a_prompt(self):
        from aia import compact
        self.usage_route([0, 1])
        self.v2.routes[("POST", "/api/session/%s/compact" % SID)] = (
            200, {"data": {"id": "msg_c", "type": "compaction"}})
        rc = compact.request(["--no-wake", "brief"])
        self.assertEqual(rc, 0)
        self.assertFalse([r for r in self.v2.requests if r["path"].endswith("/prompt")])

    def test_a_refused_compact_leaves_the_request_failed(self):
        from aia import compact, state
        self.usage_route([0, 0])
        self.v2.routes[("POST", "/api/session/%s/compact" % SID)] = (500, {"error": "boom"})
        rc = compact.request(["brief"])
        self.assertEqual(rc, 0)  # the request itself was accepted; the detached run records the failure
        p = os.path.join(state.state_dir("compact"), SID + ".json.failed")
        self.assertTrue(os.path.exists(p))


class Up(V2Base):
    def test_dry_prints_the_launch_and_starts_nothing(self):
        rc, out = out_of(sessions.up, ["oc-role", "--dry"])
        self.assertEqual(rc, 0, out)
        self.assertIn("(dry) opencode2 --session " + SID + " --auto", out)
        self.assertIn(self.project, out)

    def test_provider_is_refused(self):
        rc, out = out_of(sessions.up, ["oc-role", "--provider", "go", "--dry"])
        self.assertEqual(rc, 2)
        self.assertIn("--provider is for Claude sessions", out)

    def test_live_window_is_refused(self):
        with mock.patch.object(opencode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 77}]):
            rc, out = out_of(sessions.up, ["oc-role", "--dry"])
        self.assertEqual(rc, 1)
        self.assertIn("already live (pid 77)", out)

    def test_no_cwd_is_refused(self):
        self.write(os.environ["AIA_OPENCODE_WAKE_LIST"],
                   '[[entry]]\nname = "oc-bare"\nadapter = "opencode"\n')
        rc, out = out_of(sessions.up, ["oc-bare", "--dry"])
        self.assertEqual(rc, 1)
        self.assertIn("--cwd", out)

    def test_up_opens_the_window_and_verifies(self):
        win = [{"tsession": "agents", "wid": "@9", "pid": 77}]
        seq = [[], win]
        with mock.patch.object(opencode, "windows", side_effect=lambda cfg, n: seq.pop(0) if seq else win), \
                mock.patch.object(opencode, "open_tab", return_value=(None, "agents")) as op:
            rc, out = out_of(sessions.up, ["oc-role"])
        self.assertEqual(rc, 0, out)
        self.assertIn("tab oc-role (tmux:agents), session " + SID, out)
        self.assertIn("is up, pid 77 (opencode)", out)
        self.assertEqual(op.call_args[0][1], "oc-role")
        self.assertEqual(op.call_args[0][2], ["opencode2", "--session", SID, "--auto"])
        self.assertEqual(op.call_args[0][3], self.project)

    def test_a_role_without_a_session_gets_one_created_and_mapped(self):
        os.unlink(os.environ["AIA_OPENCODE_SESSIONS"])
        self.v2.routes[("POST", "/api/session")] = (200, {"data": {"id": "ses_new", "title": "oc-role"}})
        win = [{"tsession": "agents", "wid": "@9", "pid": 77}]
        seq = [[], win]
        with mock.patch.object(opencode, "windows", side_effect=lambda cfg, n: seq.pop(0) if seq else win), \
                mock.patch.object(opencode, "open_tab", return_value=(None, "agents")) as op:
            rc, out = out_of(sessions.up, ["oc-role"])
        self.assertEqual(rc, 0, out)
        req = [r for r in self.v2.requests if r["method"] == "POST" and r["path"] == "/api/session"][0]
        self.assertEqual(req["body"], {
            "title": "oc-role", "agent": "oc-role", "model": {"id": "big-pickle", "providerID": "opencode"},
            "location": {"directory": os.path.abspath(self.project)}, "metadata": {"role": "oc-role"}})
        self.assertEqual(opencode.session_map(), {"oc-role": "ses_new"})
        self.assertEqual(op.call_args[0][2], ["opencode2", "--session", "ses_new", "--auto"])
        self.assertIn("session ses_new", out)

    def test_session_model_setting_is_applied_at_up(self):
        from aia import session_settings
        session_settings.opencode_set_value("oc-role", "model", "go/deepseek-v4.1-flash")
        self.v2.routes[("POST", "/api/session/%s/model" % SID)] = (200, {"data": {"id": SID}})
        win = [{"tsession": "agents", "wid": "@9", "pid": 77}]
        seq = [[], win]
        with mock.patch.object(opencode, "windows", side_effect=lambda cfg, n: seq.pop(0) if seq else win), \
                mock.patch.object(opencode, "open_tab", return_value=(None, "agents")):
            rc, out = out_of(sessions.up, ["oc-role"])
        self.assertEqual(rc, 0, out)
        req = [r for r in self.v2.requests if r["method"] == "POST" and r["path"].endswith("/model")][0]
        self.assertEqual(req["body"], {"model": {"id": "deepseek-v4.1-flash", "providerID": "go"}})

    def test_service_down_with_no_mapped_session_is_refused(self):
        os.unlink(os.environ["AIA_OPENCODE_SESSIONS"])
        with mock.patch.object(opencode, "windows", return_value=[]), \
                mock.patch.object(opencode, "ensure_service", return_value=None):
            rc, out = out_of(sessions.up, ["oc-role"])
        self.assertEqual(rc, 1)
        self.assertIn("V2 service did not come up", out)


class Close(V2Base):
    def window(self):
        return [{"tsession": "agents", "wid": "@9", "pid": 4442}]

    def test_not_live(self):
        with mock.patch.object(opencode, "windows", return_value=[]):
            rc, out = out_of(sessions.close, ["oc-role", "--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("is not live", out)

    def test_busy_is_refused_unless_forced(self):
        self.v2.routes[("GET", "/api/session/active")] = (200, {"data": {SID: {"type": "running"}}})
        with mock.patch.object(opencode, "windows", return_value=self.window()), mock.patch("os.kill") as k:
            rc, out = out_of(sessions.close, ["oc-role", "--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("not idle", out)
        self.assertFalse(k.called)

    def test_waiting_is_refused_unless_forced(self):
        self.v2.routes[("GET", "/api/session/%s/permission" % SID)] = (
            200, {"data": [{"id": "per_1", "action": "read", "resources": ["secret.env"]}]})
        with mock.patch.object(opencode, "windows", return_value=self.window()), mock.patch("os.kill") as k:
            rc, out = out_of(sessions.close, ["oc-role", "--yes"])
        self.assertEqual(rc, 1)
        self.assertIn("not idle", out)
        self.assertFalse(k.called)

    def test_show_only_prints_the_plan(self):
        with mock.patch.object(opencode, "windows", return_value=self.window()), mock.patch("os.kill") as k:
            rc, out = out_of(sessions.close, ["oc-role"])
        self.assertEqual(rc, 0)
        self.assertIn("show only", out)
        self.assertIn("pid 4442", out)
        self.assertFalse(k.called)

    def test_idle_window_is_stopped_and_removed(self):
        alive = [self.window()[:]]
        killed = []

        def kill(pid, sig):
            killed.append((pid, sig))
            alive.clear()
        with mock.patch.object(opencode, "windows", side_effect=lambda cfg, n: alive[0] if alive else []), \
                mock.patch("os.kill", side_effect=kill):
            rc, out = out_of(sessions.close, ["oc-role", "--yes"])
        self.assertEqual(rc, 0, out)
        self.assertEqual(killed, [(4442, signal.SIGTERM)])
        self.assertIn("stopped", out)


class Restart(V2Base):
    def test_dry_idle_role(self):
        with mock.patch.object(opencode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 1}]):
            rc, out = out_of(restart.main, ["run", "oc-role", "--dry"])
        self.assertEqual(rc, 0, out)
        self.assertIn("(dry) would restart oc-role (opencode)", out)

    def test_dry_busy_refused_with_force_hint(self):
        self.v2.routes[("GET", "/api/session/active")] = (200, {"data": {SID: {"type": "running"}}})
        with mock.patch.object(opencode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 1}]):
            rc, out = out_of(restart.main, ["run", "oc-role", "--dry"])
        self.assertEqual(rc, 1)
        self.assertIn("not idle", out)
        self.assertIn("--force restarts anyway", out)

    def test_provider_and_then_are_refused(self):
        with mock.patch.object(opencode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 1}]):
            rc, out = out_of(restart.main, ["run", "oc-role", "--provider", "go"])
            self.assertEqual(rc, 2)
            self.assertIn("--provider is for Claude sessions", out)
            rc, out = out_of(restart.main, ["run", "oc-role", "--then", "/wake-up"])
            self.assertEqual(rc, 2)
            self.assertIn("--then is not supported", out)

    def test_run_closes_and_reopens_with_model_override(self):
        with mock.patch.object(opencode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 1}]), \
                mock.patch.object(harness.get("opencode"), "close", return_value=0) as cl, \
                mock.patch.object(harness.get("opencode"), "up", return_value=0) as op:
            rc, out = out_of(restart.main, ["run", "oc-role", "--model", "opencode/big-pickle"])
        self.assertEqual(rc, 0, out)
        self.assertIn("'oc-role' restarted (opencode)", out)
        self.assertEqual(cl.call_args[0][1:3], ("oc-role", True))
        self.assertEqual(op.call_args[0][4], "opencode/big-pickle")


class Settings(V2Base):
    def setUp(self):
        super().setUp()
        self.v2.routes[("GET", "/api/experimental/session/%s/context/usage" % SID)] = (
            200, {"data": {"compacted": False, "compactionCount": 0,
                           "window": {"measured": 9000, "limit": 160000,
                                      "model": {"id": "big-pickle", "providerID": "opencode"}}}})
        self.v2.routes[("GET", "/api/session/" + SID)] = (
            200, {"data": {"id": SID, "title": "oc-role", "model": {"id": "big-pickle", "providerID": "opencode"},
                           "time": {"updated": 1797870000000}}})

    def test_opencode_settings_file_and_validation(self):
        from aia import session_settings
        session_settings.opencode_set_values("oc-role", {"tiers": [10, 20, 30], "ping.mode": "off", "ping.pct": 60})
        self.assertEqual(session_settings.opencode_of("oc-role"),
                         {"tiers": [10, 20, 30], "ping": {"mode": "off", "pct": 60}})
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "data", "opencode-settings", "oc-role.json")))
        with self.assertRaises(ValueError):
            session_settings.opencode_set_value("oc-role", "ping.pct", 0)
        with self.assertRaises(KeyError):
            session_settings.opencode_set_value("nope", "tiers", [10, 20, 30])

    def test_idle_rows_and_usage_from_the_v2_api(self):
        from aia import idle
        with mock.patch.object(opencode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 5}]):
            rows = idle._rows(self.cfg)
        row = [r for r in rows if r["name"] == "oc-role"][0]
        self.assertEqual((row["kind"], row["status"], row["harness"]), ("opencode", "idle", "opencode"))
        u = idle.usage(self.cfg, SID, row["pid"], row)
        self.assertEqual((u["tokens"], u["window"], u["pct"], u["model"]), (9000, 160000, 5, "opencode/big-pickle"))

    def test_idle_force_compacts_through_the_api_and_wakes_up(self):
        from aia import idle
        calls = {"n": 0}

        def usage(body):
            n = 0 if calls["n"] == 0 else 1
            calls["n"] += 1
            return {"data": {"compacted": n > 0, "compactionCount": n,
                             "window": {"measured": 9000, "limit": 160000}}}
        self.v2.routes[("GET", "/api/experimental/session/%s/context/usage" % SID)] = (200, usage)
        self.v2.routes[("POST", "/api/session/%s/compact" % SID)] = (200, {"data": {"id": "m1", "type": "compaction"}})
        self.v2.routes[("POST", "/api/session/%s/prompt" % SID)] = (200, {"data": {"id": "m2", "type": "user"}})
        logs = []
        row = {"name": "oc-role", "harness": "opencode", "sessionId": SID, "kind": "opencode", "status": "idle"}
        self.assertTrue(idle._force(self.cfg, row, logs.append))
        body = [r for r in self.v2.requests if r["path"].endswith("/prompt")][0]["body"]
        self.assertEqual(body["skills"], [{"id": "wake-up"}])
        self.assertIn("Idle compaction", body["text"])
        self.assertEqual([r["path"] for r in self.v2.requests if r["method"] == "POST"],
                         ["/api/session/%s/compact" % SID, "/api/session/%s/prompt" % SID])

    def test_deliver_uses_the_prompt_api_for_an_opencode_row(self):
        from aia import deliver
        self.v2.routes[("POST", "/api/session/%s/prompt" % SID)] = (200, {"data": {"id": "m1", "type": "user"}})
        row = {"name": "oc-role", "harness": "opencode", "sessionId": SID, "kind": "opencode", "status": "idle"}
        self.assertEqual(deliver.deliver(self.cfg, row, "hello", lambda m: None), "api")
        self.assertEqual(self.v2.requests[-1]["body"], {"text": "hello", "delivery": "queue"})

    def test_sleep_lists_and_nudges_an_opencode_role_through_the_api(self):
        from aia import home, sleep
        h = os.path.join(self.tmp, "home")
        os.makedirs(h)
        home.set_home(self.cfg, SID, h)
        with mock.patch.object(opencode, "windows", return_value=[{"tsession": "agents", "wid": "@9", "pid": 5}]):
            roles = sleep.roles(self.cfg)
        r = [x for x in roles if x["name"] == "oc-role"][0]
        self.assertEqual((r["kind"], r["sid"], r["live_opencode"]), ("opencode", SID, True))
        self.v2.routes[("POST", "/api/session/%s/prompt" % SID)] = (200, {"data": {"id": "m1", "type": "user"}})
        ok, what = sleep._act(self.cfg, r, False, lambda m: None)
        self.assertEqual((ok, what), (True, "nudge via api"))
        body = [x for x in self.v2.requests if x["path"].endswith("/prompt")][-1]["body"]
        self.assertEqual(body["skills"], [{"id": "sleep"}])

    def test_session_config_for_an_opencode_role(self):
        from aia import session_config, session_settings
        out = session_config.handle({"session_id": SID, "prompt": "/session-config", "cwd": self.project})
        self.assertTrue(out.startswith("⚙️ /session-config: name: oc-role"), out)
        self.assertIn("context window: 160000 (context/usage)", out)
        self.assertIn("model: opencode/big-pickle (current)", out)
        out = session_config.handle({"session_id": SID, "prompt": "/session-config tiers 10 20 30",
                                     "cwd": self.project})
        self.assertIn("context thresholds: 10/20/30 % (session)", out)
        self.assertEqual(session_settings.opencode_of("oc-role")["tiers"], [10, 20, 30])
        out = session_config.handle({"session_id": SID, "prompt": "/session-config model x/y", "cwd": self.project})
        self.assertIn("model: x/y (session, restart to apply; current opencode/big-pickle)", out)
        out = session_config.handle({"session_id": SID, "prompt": "/session-config compact off", "cwd": self.project})
        self.assertIn("idle compaction: off (session)", out)

    def test_session_show_refuses_an_opencode_role_with_a_hint(self):
        from aia import session_edit, session_settings
        with self.assertRaises(session_edit.NoSession) as cm:
            session_edit.show("oc-role")
        msg = str(cm.exception)
        self.assertIn("opencode role", msg)
        self.assertIn(session_settings.opencode_path("oc-role"), msg)
        self.assertIn("aia session-config", msg)


if __name__ == "__main__":
    unittest.main()
