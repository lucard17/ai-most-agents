"""OpenCode V2 roles (wake-list entries with adapter = "opencode"): args, launch line, session map, service API, status."""

from __future__ import annotations

import base64
import json
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from helpers import Isolated

from aia import config, opencode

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
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(st)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_PATCH = do_DELETE = _do

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.url = "http://127.0.0.1:%d" % self.srv.server_address[1]

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class Service(Base):
    def setUp(self):
        super().setUp()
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


if __name__ == "__main__":
    unittest.main()
