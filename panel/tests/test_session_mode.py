"""The global inbox mode of ai-most in the panel: collector over `aimost inbox global-mode [value] --json` and the
/api/session-mode route (GET current, POST set). No aimost or an old aimost that lacks the command is ok=false with
an error, never an exception; a bad value is a 400 and never reaches aimost."""
import json, os, sys, threading, unittest, urllib.error, urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from collectors import session_mode as S

T = 1_800_000_000


class Collector(unittest.TestCase):
    def setUp(self):
        self.saved = S._aimost, S._run

    def tearDown(self):
        S._aimost, S._run = self.saved

    def test_build_argv_needs_aimost(self):
        S._aimost = lambda: ""
        self.assertIsNone(S.build("chat"))
        S._aimost = lambda: "/x/aimost"
        self.assertEqual(S.build(), ["/x/aimost", "inbox", "global-mode"])
        self.assertEqual(S.build("chat"), ["/x/aimost", "inbox", "global-mode", "chat"])
        self.assertEqual(S.build(json_out=True), ["/x/aimost", "inbox", "global-mode", "--json"])
        self.assertEqual(S.build("auto", True), ["/x/aimost", "inbox", "global-mode", "auto", "--json"])
        self.assertEqual(S.build("off"), ["/x/aimost", "inbox", "global-mode", "off"])

    def test_state_reads_the_json_and_formats_since(self):
        seen = []
        S._aimost = lambda: "/x/aimost"
        S._run = lambda argv: (seen.append(argv), (json.dumps({"value": "chat", "at": T}), ""))[1]
        v = S.state()
        self.assertEqual(seen, [["/x/aimost", "inbox", "global-mode", "--json"]])
        self.assertEqual((v["ok"], v["value"], v["at"]), (True, "chat", T))
        self.assertRegex(v["since"], r"^\d\d\.\d\d \d\d:\d\d$")
        S._run = lambda argv: (json.dumps({"value": "auto", "at": None}), "")
        v = S.state()
        self.assertEqual((v["ok"], v["value"], v["since"], v["error"]), (True, "auto", "", ""))
        S._run = lambda argv: (json.dumps({"value": "off", "at": None}), "")
        v = S.state()
        self.assertEqual((v["ok"], v["value"], v["since"], v["error"]), (True, "off", "", ""))

    def test_state_failures_are_ok_false_with_a_reason(self):
        S._aimost = lambda: ""
        v = S.state()
        self.assertFalse(v["ok"])
        self.assertIn("aimost не найден", v["error"])
        S._aimost = lambda: "/x/aimost"
        S._run = lambda argv: (None, "error: invalid choice: 'global-mode'")
        v = S.state()
        self.assertEqual((v["ok"], v["value"]), (False, None))
        self.assertIn("invalid choice", v["error"])
        for bad in ("not json", json.dumps({"value": "on", "at": None}), json.dumps({"value": "chat", "at": "x"}), "[]"):
            S._run = lambda argv, b=bad: (b, "")
            self.assertFalse(S.state()["ok"], bad)

    def test_an_old_aimost_without_the_command_gets_a_clear_error(self):
        import subprocess, types
        saved = S.subprocess
        try:
            S._aimost = lambda: "/x/aimost"
            S.subprocess = types.SimpleNamespace(
                TimeoutExpired=subprocess.TimeoutExpired,
                run=lambda *a, **k: types.SimpleNamespace(
                    returncode=2, stdout="", stderr="usage: aimost inbox ... error: argument cmd: invalid choice: 'global-mode' (choose f"))
            v = S.state()
        finally:
            S.subprocess = saved
        self.assertFalse(v["ok"])
        self.assertEqual(v["error"], "aimost не знает команду global-mode — нужна версия моста ai-most с ней")

    def test_an_old_aimost_without_off_gets_a_clear_error(self):
        import subprocess, types
        saved = S.subprocess
        try:
            S._aimost = lambda: "/x/aimost"
            S.subprocess = types.SimpleNamespace(
                TimeoutExpired=subprocess.TimeoutExpired,
                run=lambda *a, **k: types.SimpleNamespace(
                    returncode=2, stdout="",
                    stderr="usage: aimost inbox ... error: argument value: invalid choice: 'off' "
                           "(choose from 'auto', 'chat', 'cli')"))
            r = S.set_value("off")
        finally:
            S.subprocess = saved
        self.assertEqual(r["rc"], 1)
        self.assertEqual(r["out"], "aimost не знает режим off — нужна версия моста ai-most с ним")

    def test_set_value_runs_the_command_and_reads_the_state_back(self):
        seen = []
        S._aimost = lambda: "/x/aimost"
        S._run = lambda argv: (seen.append(argv), (json.dumps({"value": "auto", "at": None}) if argv[-1] == "--json"
                                                    else "cli (since 20.12 10:05; every session in cli)", ""))[1]
        r = S.set_value("cli")
        self.assertEqual(r["rc"], 0)
        self.assertIn("every session in cli", r["out"])
        self.assertEqual(r["state"]["value"], "auto", "state is read back after the write")
        self.assertEqual(seen, [["/x/aimost", "inbox", "global-mode", "cli"], ["/x/aimost", "inbox", "global-mode", "--json"]])
        S._run = lambda argv: (seen.append(argv), ((json.dumps({"value": "off", "at": None}), "")
                                                   if argv[-1] == "--json"
                                                   else ("off (no global mode — each role uses its own mode)", "")))[1]
        r = S.set_value("off")
        self.assertEqual(r["rc"], 0)
        self.assertIn("no global mode", r["out"])
        self.assertEqual((r["state"]["value"], r["state"]["at"]), ("off", None))
        self.assertEqual(seen[-2:], [["/x/aimost", "inbox", "global-mode", "off"],
                                     ["/x/aimost", "inbox", "global-mode", "--json"]])
        S._run = lambda argv: (None, "bad value")
        r = S.set_value("chat")
        self.assertEqual(r["rc"], 1)
        self.assertEqual(r["out"], "bad value")
        with self.assertRaises(ValueError):
            S.set_value("on")


class Routes(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.saved = (server.cached, server.csessionmode.state, server.csessionmode.set_value)
        server.cached = lambda key, ttl, fn: fn()
        self.sets = []
        self.state = {"ok": True, "value": "off", "at": None, "since": "", "error": ""}
        server.csessionmode.state = lambda: dict(self.state)
        server.csessionmode.set_value = lambda v: (self.sets.append(v) or {
            "rc": 0, "out": "ok", "state": dict(self.state, value=v, at=T, since="20.12 10:05")})
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.server.cached, self.server.csessionmode.state, self.server.csessionmode.set_value = self.saved

    def get(self):
        req = urllib.request.Request("http://127.0.0.1:%d/api/session-mode" % self.port, headers={"Host": "localhost"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read().decode()

    def post(self, body):
        req = urllib.request.Request("http://127.0.0.1:%d/api/session-mode" % self.port, data=json.dumps(body).encode(),
                                     headers={"Host": "localhost", "Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_get_returns_the_global_mode(self):
        st, body = self.get()
        self.assertEqual(st, 200)
        self.assertEqual(body, {"ok": True, "value": "off", "at": None, "since": "", "error": ""})
        self.state = {"ok": False, "value": None, "at": None, "since": "", "error": "aimost не найден"}
        st, body = self.get()
        self.assertEqual((st, body["ok"], body["error"]), (200, False, "aimost не найден"))

    def test_post_sets_the_value_and_returns_the_new_state(self):
        st, body = self.post({"value": "chat"})
        self.assertEqual(st, 200)
        self.assertEqual(self.sets, ["chat"])
        self.assertEqual((body["rc"], body["state"]["value"]), (0, "chat"))
        self.assertEqual(body["state"]["since"], "20.12 10:05")
        st, body = self.post({"value": "off"})
        self.assertEqual((st, self.sets), (200, ["chat", "off"]))

    def test_post_bad_value_is_400_and_does_not_reach_aimost(self):
        for v in ("", "on", "chat cli", None):
            st, body = self.post({"value": v})
            self.assertEqual(st, 400, v)
            self.assertIn("error", body)
        self.assertEqual(self.sets, [])


if __name__ == "__main__":
    unittest.main()
