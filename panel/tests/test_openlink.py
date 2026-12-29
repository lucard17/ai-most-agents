"""Открытие http(s)-ссылки, по которой кликнули в панели: `POST /api/open` зовёт команду открытия (config `link.open`,
по умолчанию `xdg-open` — системный обработчик https, у l17 browser-router) с URL последним аргументом, без шелла и не
дожидаясь процесса; только http/https с хостом; плохой URL — 400, чужой Origin — 403."""
import json, os, shutil, sys, tempfile, threading, unittest, urllib.error, urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from collectors import openlink as O
import server


class Collector(unittest.TestCase):
    def setUp(self):
        self.saved_spawn = O.SPAWN
        self.saved_home = os.environ.get("AIA_CONFIG_HOME")
        self.seen = []
        O.SPAWN = lambda cmd, **kw: (self.seen.append((cmd, kw)), None)[1]
        self.tmp = tempfile.mkdtemp()
        os.environ["AIA_CONFIG_HOME"] = self.tmp

    def tearDown(self):
        O.SPAWN = self.saved_spawn
        if self.saved_home is None:
            os.environ.pop("AIA_CONFIG_HOME", None)
        else:
            os.environ["AIA_CONFIG_HOME"] = self.saved_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_cfg(self, d):
        with open(os.path.join(self.tmp, "config.json"), "w", encoding="utf-8") as f:
            json.dump(d, f)

    def test_default_opener_is_xdg_open_and_the_url_goes_last_detached(self):
        r = O.open_url("https://gitlab.btlz-api.ru/wb/x/-/merge_requests/1/diffs")
        self.assertEqual(r, {"ok": True})
        self.assertEqual(self.seen[0][0], ["xdg-open", "https://gitlab.btlz-api.ru/wb/x/-/merge_requests/1/diffs"])
        self.assertTrue(self.seen[0][1].get("start_new_session"))

    def test_config_link_open_gives_the_command_argv_without_shell(self):
        self.write_cfg({"link": {"open": ["google-chrome-stable", "--new-tab"]}})
        r = O.open_url("http://example.com/a%20b?x=1")
        self.assertEqual(r, {"ok": True})
        self.assertEqual(self.seen[0][0], ["google-chrome-stable", "--new-tab", "http://example.com/a%20b?x=1"])
        for bad in ({"link": {"open": "xdg-open"}}, {"link": {"open": []}}, {"link": {"open": [""]}},
                    {"link": {"open": ["x", 1]}}, {"link": "x"}, {}, []):
            self.write_cfg(bad)
            self.assertEqual(O.command(), ["xdg-open"], bad)

    def test_only_http_and_https_with_a_host_are_opened(self):
        for bad in ("", None, 42, "file:///etc/passwd", "javascript:alert(1)", "ftp://x/y", "https://", "http:///x",
                    "https://a b/c", "https://x/a\nb", "https://" + "a" * 5000):
            r = O.open_url(bad)
            self.assertFalse(r["ok"], bad)
            self.assertTrue(r["error"])
        self.assertEqual(self.seen, [])

    def test_a_failed_spawn_is_ok_false_with_a_reason(self):
        def boom(cmd, **kw):
            raise FileNotFoundError(cmd[0])
        O.SPAWN = boom
        r = O.open_url("https://example.com/")
        self.assertFalse(r["ok"])
        self.assertIn("не запустилась", r["error"])


class Api(unittest.TestCase):
    def setUp(self):
        self.saved_spawn = O.SPAWN
        self.saved_home = os.environ.get("AIA_CONFIG_HOME")
        self.tmp = tempfile.mkdtemp()
        os.environ["AIA_CONFIG_HOME"] = self.tmp
        self.seen = []
        O.SPAWN = lambda cmd, **kw: (self.seen.append(cmd), None)[1]
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        O.SPAWN = self.saved_spawn
        if self.saved_home is None:
            os.environ.pop("AIA_CONFIG_HOME", None)
        else:
            os.environ["AIA_CONFIG_HOME"] = self.saved_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post(self, body, headers=None):
        h = {"Host": "localhost", "Content-Type": "application/json"}
        h.update(headers or {})
        req = urllib.request.Request("http://127.0.0.1:%d/api/open" % self.port, data=json.dumps(body).encode(), headers=h, method="POST")
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                raw = e.read()
                try:
                    return e.code, json.loads(raw)
                except ValueError:
                    return e.code, raw.decode("utf-8", "replace")

    def test_post_api_open_runs_the_opener_for_an_http_url(self):
        u = "https://gitlab.btlz-api.ru/wb/mp-workspace/-/merge_requests/1049/diffs"
        st, r = self.post({"url": u})
        self.assertEqual((st, r), (200, {"ok": True}))
        self.assertEqual(self.seen, [["xdg-open", u]])

    def test_post_api_open_refuses_a_non_http_url_a_bad_body_and_a_foreign_origin(self):
        st, r = self.post({"url": "javascript:alert(1)"})
        self.assertEqual(st, 400)
        self.assertFalse(r["ok"])
        st, r = self.post({"url": "https://example.com/"}, {"Origin": "http://evil.example"})
        self.assertEqual(st, 403)
        self.assertEqual(self.seen, [])
        req = urllib.request.Request("http://127.0.0.1:%d/api/open" % self.port, data=b"not json",
                                     headers={"Host": "localhost", "Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(req)
            self.fail("bad json accepted")
        except urllib.error.HTTPError as e:
            with e:
                self.assertEqual(e.code, 400)
        self.assertEqual(self.seen, [])


if __name__ == "__main__":
    unittest.main()
