"""usage spec — the dashboard: a local page, metadata only, nothing external."""

from __future__ import annotations

import http.client
import json
import os
import re
import sqlite3
import threading
import time
import unittest
from unittest import mock

from test_usage import T0, Usage, ans, user

from aia import config, dashboard, usage


class Served(Usage):
    def serve(self, **kw):
        kw.setdefault("wait_for", 30)   # a loaded machine must not turn the 1.5 s wait into a flaky test; the wait itself is tested with its own value
        srv = dashboard.make_server(0, **kw)
        th = threading.Thread(target=lambda: srv.serve_forever(poll_interval=0.01), daemon=True)
        th.start()

        def threads_done():
            # the refresher and the rebuild thread resolve the state dir when they RUN: a slow one must end before the next
            # test changes AIA_STATE_DIR (otherwise it writes into that test's database — flaky `db_state` checks)
            srv.refresh.wait(20)
            for t in (getattr(srv.refresh, "thread", None), dashboard._rebuild["thread"]):
                if t is not None and t.is_alive():
                    t.join()
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close(), th.join(5), threads_done()))
        return srv

    def get(self, srv, path="/", host=None, headers=None):
        port = srv.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.putrequest("GET", path, skip_host=True)
        c.putheader("Host", host or "127.0.0.1:%d" % port)
        for k, v in (headers or {}).items():
            c.putheader(k, v)
        c.endheaders()
        r = c.getresponse()
        body = r.read().decode("utf-8")
        c.close()
        return r.status, dict(r.getheaders()), body

    def data(self, html):
        return json.loads(re.search(r"var DATA = (.*?);\nvar state", html, re.S).group(1))


class Page(Served):
    def test_listens_on_loopback_only(self):
        self.assertEqual(self.serve().server_address[0], "127.0.0.1")

    def test_the_page_is_one_document_with_nothing_external(self):
        self.put("s", [{"type": "custom-title", "customTitle": "role-a"}, user("peer"), ans(T0, "a", out=2), ans(T0 + 900, "b")])
        status, headers, html = self.get(self.serve())
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("default-src 'none'", headers["Content-Security-Policy"])
        self.assertEqual(headers["Cache-Control"], "no-store")
        # the one URL allowed is the SVG namespace name, which the browser never fetches
        self.assertNotRegex(html.replace("http://www.w3.org/2000/svg", ""), r"""(?i)(src|href)\s*=|@import|url\(|https?://""")
        self.assertEqual(sorted(self.data(html)["periods"]), ["14", "30", "7"])
        self.assertEqual(self.data(html)["periods"]["7"]["roles"][0]["role"], "role-a")

    def test_opening_the_page_reads_what_is_new(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a")])
        srv = self.serve(update_every=0)
        self.assertEqual(self.data(self.get(srv)[2])["periods"]["7"]["roles"][0]["requests"], 1)
        self.put("s", [ans(T0 + 60, "b")])
        self.assertEqual(self.data(self.get(srv)[2])["periods"]["7"]["roles"][0]["requests"], 2)

    def test_no_update_leaves_the_database_alone(self):
        self.put("s", [ans(T0, "a")])
        self.assertEqual(self.data(self.get(self.serve(update_on_open=False))[2])["periods"], {})

    def test_no_text_and_no_path_on_the_page(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, user("peer"), ans(T0, "a"), user("human"), ans(T0 + 900, "b")])
        html = self.get(self.serve())[2]
        self.assertNotIn("SECRET", html)

    def test_a_role_name_cannot_break_out_of_the_page(self):
        evil = "</script><img src=x onerror=alert(1)>"
        self.put("s", [{"type": "custom-title", "customTitle": evil}, ans(T0, "a")])
        html = self.get(self.serve())[2]
        self.assertEqual(html.count("</script>"), 1)
        self.assertNotIn("<img", html)
        self.assertEqual(self.data(html)["periods"]["7"]["roles"][0]["role"], evil)

    def test_a_foreign_host_name_is_refused(self):
        # DNS rebinding: another site's name pointing at 127.0.0.1 must not read the page
        srv = self.serve()
        self.assertEqual(self.get(srv, host="evil.example")[0], 403)
        self.assertEqual(self.get(srv, host="localhost:%d" % srv.server_address[1])[0], 200)

    def test_loopback_names_need_the_port_of_the_server(self):
        srv = self.serve()
        port = srv.server_address[1]
        for h in ("127.0.0.1", "localhost", "[::1]", "[::1]:%d" % (port + 1), "localhost:%d" % (port + 1)):
            self.assertEqual(self.get(srv, host=h)[0], 403, h)
        self.assertEqual(self.get(srv, host="[::1]:%d" % port)[0], 200)

    def test_an_allowed_host_name_is_answered(self):
        srv = self.serve(allow_hosts=["usage.localhost"])
        for h in ("usage.localhost", "usage.localhost:80", "USAGE.localhost:8080", "usage.localhost:%d" % srv.server_address[1]):
            self.assertEqual(self.get(srv, host=h)[0], 200, h)
        self.assertEqual(self.get(srv, host="evil.example")[0], 403)
        self.assertEqual(self.get(srv)[0], 200)   # the loopback names still work

    def test_an_allowed_host_name_is_an_exact_match(self):
        srv = self.serve(allow_hosts=["usage.localhost"])
        for h in ("evil.usage.localhost", "usage.localhost.evil", "usage.localhost.", "xusage.localhost", "localhost.usage.localhost",
                  "usage.localhost:", "usage.localhost:x", "usage.localhost:80:80", "usage.localhost evil", "usage.localhost@evil",
                  "user:pw" "@usage.localhost"):
            self.assertEqual(self.get(srv, host=h)[0], 403, h)

    def test_no_allowed_name_means_only_loopback(self):
        self.assertEqual(self.get(self.serve(allow_hosts=[]), host="usage.localhost")[0], 403)

    def test_a_name_with_a_wildcard_is_not_accepted(self):
        for bad in ("*.localhost", ".localhost", "usage.*", "", "a..b", "a b", "a/b", "a:80", "-a", "[::1]", "a@b", 5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                dashboard.make_server(0, allow_hosts=[bad])

    def test_the_names_of_the_config_are_allowed_too(self):
        with mock.patch.object(config, "load", return_value={"usage": {"hosts": ["usage.localhost"]}}):
            srv = self.serve()
            self.assertEqual(self.get(srv, host="usage.localhost")[0], 200)
            self.assertEqual(self.get(srv, host="other.localhost")[0], 403)
            srv = self.serve(allow_hosts=["other.localhost"])
            self.assertEqual(self.get(srv, host="usage.localhost")[0], 200)
            self.assertEqual(self.get(srv, host="other.localhost")[0], 200)

    def test_a_bad_name_in_the_config_fails_before_listening(self):
        with mock.patch.object(config, "load", return_value={"usage": {"hosts": ["*.localhost"]}}):
            with self.assertRaises(ValueError):
                dashboard.make_server(0)

    def test_the_origin_of_an_allowed_host_is_same_origin(self):
        srv = self.serve(allow_hosts=["usage.localhost"])
        for h in ({"Origin": "http://usage.localhost"}, {"Origin": "http://usage.localhost:8080"},
                  {"Origin": "https://usage.localhost", "Sec-Fetch-Site": "same-origin"}):
            self.assertEqual(self.get(srv, host="usage.localhost", headers=h)[0], 200, h)
        for h in ({"Origin": "http://evil.usage.localhost"}, {"Origin": "http://usage.localhost.evil"},
                  {"Origin": "null"}, {"Origin": "http://usage.localhost:80" "@other.example"},
                  {"Origin": "http://usage.localhost", "Sec-Fetch-Site": "cross-site"}):
            self.assertEqual(self.get(srv, host="usage.localhost", headers=h)[0], 403, h)
        # without the name allowed its Origin is foreign
        srv = self.serve()
        self.assertEqual(self.get(srv, headers={"Origin": "http://usage.localhost"})[0], 403)

    def test_a_forwarded_header_changes_nothing(self):
        srv = self.serve(allow_hosts=["usage.localhost"])
        for h in ({"X-Forwarded-Host": "usage.localhost"}, {"Forwarded": "host=usage.localhost"}, {"X-Forwarded-For": "127.0.0.1"}):
            self.assertEqual(self.get(srv, host="evil.example", headers=h)[0], 403, h)
        self.assertEqual(self.get(srv, host="usage.localhost", headers={"X-Forwarded-Host": "evil.example"})[0], 200)

    def test_the_command_line_takes_the_names(self):
        made, real = {}, dashboard.make_server
        with mock.patch.object(dashboard, "make_server", side_effect=lambda *a, **k: made.update(a=a, k=k) or real(0)):
            with mock.patch.object(dashboard.HTTPServer, "serve_forever", side_effect=KeyboardInterrupt):
                dashboard.main(["--port", "0", "--allow-host", "a.localhost", "--allow-host", "b.localhost"])
        self.assertEqual(made["k"]["allow_hosts"], ["a.localhost", "b.localhost"])
        with mock.patch("sys.stderr"), mock.patch.object(dashboard.HTTPServer, "serve_forever", side_effect=KeyboardInterrupt), \
                mock.patch("sys.stdout"):
            self.assertEqual(dashboard.main(["--port", "0", "--allow-host"]), 2)
            self.assertEqual(dashboard.main(["--port", "0", "--allow-host", "*.x"]), 2)

    def test_the_dashboard_never_opens_a_browser(self):
        import webbrowser
        with mock.patch.object(webbrowser, "open") as op, mock.patch.object(dashboard.HTTPServer, "serve_forever", side_effect=KeyboardInterrupt):
            with mock.patch("sys.stdout"):
                dashboard.main(["--port", "0"])
        op.assert_not_called()

    def test_a_cross_site_request_is_refused_before_any_update(self):
        srv = self.serve()
        with mock.patch.object(usage, "update") as upd:
            for h in ({"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"Origin": "https://evil.example"},
                      {"Origin": "http://localhost.evil.example:1"}):
                self.assertEqual(self.get(srv, headers=h)[0], 403, h)
            upd.assert_not_called()
            for h in ({"Sec-Fetch-Site": "none"}, {"Sec-Fetch-Site": "same-origin"}, {"Origin": "http://localhost:5"}, {}):
                self.assertEqual(self.get(srv, headers=h)[0], 200, h)

    def test_a_link_click_from_the_same_site_is_let_in_but_a_page_request_is_not(self):
        srv = self.serve()
        nav = {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
        self.assertEqual(self.get(srv, headers=nav)[0], 200)
        for h in ({"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"},
                  {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"},
                  {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "iframe"},
                  {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "image"}):
            self.assertEqual(self.get(srv, headers=h)[0], 403, h)
        for site in ("cross-site", "same-site", "none"):          # a link from anywhere opens the page
            self.assertEqual(self.get(srv, headers={"Sec-Fetch-Site": site, "Sec-Fetch-Mode": "navigate",
                                                    "Sec-Fetch-Dest": "document"})[0], 200, site)

    def test_the_update_runs_at_most_once_per_interval(self):
        self.put("s", [ans(T0, "a")])
        srv = self.serve()
        with mock.patch.object(usage, "update", wraps=usage.update) as upd:
            self.get(srv)
            self.get(srv)
            self.assertEqual(upd.call_count, 1)
        srv = self.serve(update_every=0)
        with mock.patch.object(usage, "update", wraps=usage.update) as upd:
            self.get(srv)
            self.get(srv)
            self.assertEqual(upd.call_count, 2)

    def test_a_busy_database_still_gives_a_page(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a")])
        usage.update()
        with usage.locked():
            t0 = time.monotonic()
            status, _, html = self.get(self.serve(update_every=0, wait_for=5))
            took = time.monotonic() - t0
        self.assertEqual(status, 200)
        self.assertEqual(self.data(html)["periods"]["7"]["roles"][0]["requests"], 1)
        self.assertLess(took, 4)                                    # another process holds the lock: not waited for
        self.assertEqual(self.data(html)["update"]["state"], "idle")

    def test_a_failure_gives_a_plain_500_and_no_details(self):
        srv = self.serve()
        with mock.patch.object(dashboard, "snapshot", side_effect=RuntimeError("SECRET /x/y.jsonl")):
            status, _, body = self.get(srv)
        self.assertEqual(status, 500)
        self.assertNotIn("SECRET", body)
        self.assertEqual(self.get(srv)[0], 200)

    def test_an_update_error_leaves_no_path_in_the_note(self):
        err = FileNotFoundError(2, "No such file or directory", "/home/someone/SECRET-DIR/x.jsonl")
        with mock.patch.object(usage, "update", side_effect=err):
            note = dashboard.snapshot("UTC")["note"]
        self.assertTrue(note)
        self.assertNotIn("SECRET", note)

    def test_the_page_says_the_weights_are_estimates(self):
        self.config({"usage": {"weights": {"cache_read": 0.1}}}, user=True)
        self.put("s", [ans(T0, "a")])
        html = self.get(self.serve())[2]
        self.assertEqual(self.data(html)["periods"]["7"]["weights"]["cr"], 0.1)
        self.assertIn("estimated weights", html)
        self.assertIn("usage.weights", html)

    def test_other_paths_and_the_zone(self):
        srv = self.serve(tz_spec="+03:00")
        self.assertEqual(self.get(srv, "/etc/passwd")[0], 404)
        self.put("s", [ans(T0, "a")])
        self.assertEqual(self.data(self.get(srv)[2])["periods"]["14"]["tz"], "+03:00")

    def test_a_bad_zone_fails_before_listening(self):
        with self.assertRaises(ValueError):
            dashboard.make_server(0, tz_spec="Nowhere/Land")

    def test_the_page_script_parses(self):
        # the inline script is the one thing no Python test runs: at least keep it free of the template marker
        self.assertEqual(dashboard.PAGE.count("__DATA__"), 1)
        self.assertEqual(usage.PERIODS, (7, 14, 30))


class Background(Served):
    """The update runs in the background: a request never waits for it longer than a moment (usage spec, dashboard)."""

    def slow_update(self, gate, calls):
        real = usage.update

        def slow(*a, **k):
            calls.append(1)
            gate.wait(20)
            return real(*a, **k)
        return mock.patch.object(usage, "update", side_effect=slow)

    def finish(self, srv, gate):
        gate.set()
        self.assertTrue(srv.refresh.wait(20))

    def test_the_first_request_during_a_long_update_answers_fast_with_a_label(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a")])
        gate, calls = threading.Event(), []
        with self.slow_update(gate, calls):
            srv = self.serve(update_every=0, wait_for=0.3)
            t0 = time.monotonic()
            status, _, html = self.get(srv)
            self.assertLess(time.monotonic() - t0, 3)
            self.assertEqual(status, 200)
            d = self.data(html)
            self.assertEqual(d["update"]["state"], "updating")
            self.assertEqual(d["periods"], {})                      # no database yet
            self.assertIn("being built", d["note"])
            self.finish(srv, gate)
        d = self.data(self.get(srv)[2])
        self.assertEqual(d["update"]["state"], "idle")
        self.assertEqual(d["periods"]["7"]["roles"][0]["requests"], 1)

    def test_during_an_update_the_page_shows_what_the_database_holds_then_the_fresh_data(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a")])
        usage.update()
        self.put("s", [ans(T0 + 60, "b")])
        gate, calls = threading.Event(), []
        with self.slow_update(gate, calls):
            srv = self.serve(update_every=0, wait_for=0.3)
            d = self.data(self.get(srv)[2])
            self.assertTrue(d["updating"])
            self.assertEqual(d["periods"]["7"]["roles"][0]["requests"], 1)   # the old numbers
            self.finish(srv, gate)
        d = self.data(self.get(srv)[2])
        self.assertFalse(d["updating"])
        self.assertEqual(d["periods"]["7"]["roles"][0]["requests"], 2)

    def test_the_data_endpoint_gives_the_same_answer_as_json(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a")])
        usage.update()
        srv = self.serve(update_every=0)
        status, h, body = self.get(srv, "/api/data")
        self.assertEqual(status, 200)
        self.assertEqual(h["Content-Type"].split(";")[0], "application/json")
        d = json.loads(body)
        self.assertEqual(d["periods"]["7"]["roles"][0]["role"], "r")
        self.assertEqual(d["update"]["state"], "idle")
        self.assertEqual(self.get(srv, "/api/data", host="evil.example")[0], 403)
        self.assertEqual(self.get(srv, "/api/data", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        # a link from a page of the same site is a navigation to a document: the API is not that
        nav = {"Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
        self.assertEqual(self.get(srv, "/api/data", headers=nav)[0], 403)

    def test_requests_during_an_update_do_not_start_a_second_one(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a")])
        gate, calls = threading.Event(), []
        with self.slow_update(gate, calls):
            srv = self.serve(update_every=0, wait_for=0.2)
            out = []
            ths = [threading.Thread(target=lambda: out.append(self.get(srv)[0])) for _ in range(2)]
            for t in ths:
                t.start()
            for t in ths:
                t.join(10)
            self.get(srv)
            self.assertEqual(out, [200, 200])
            self.assertEqual(len(calls), 1)
            self.finish(srv, gate)
        self.assertEqual(len(calls), 1)

    def test_a_failed_update_is_a_note_not_a_500(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a")])
        usage.update()
        err = OSError(5, "Input/output error", "/home/x/SECRET-DIR/y.jsonl")
        with mock.patch.object(usage, "update", side_effect=err):
            srv = self.serve(update_every=0)
            status, _, html = self.get(srv)
            status2, _, html2 = self.get(srv)
        for st, h in ((status, html), (status2, html2)):
            self.assertEqual(st, 200)
            d = self.data(h)
            self.assertIn("update failed: Input/output error", d["note"])
            self.assertNotIn("SECRET", h)
            self.assertEqual(d["update"]["state"], "failed")
            self.assertEqual(d["periods"]["7"]["roles"][0]["requests"], 1)   # the old numbers stay

    def test_while_an_update_runs_the_numbers_are_not_computed_again_for_every_request(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a")])
        usage.update()
        gate, calls = threading.Event(), []
        with self.slow_update(gate, calls), mock.patch.object(dashboard, "snapshot", wraps=dashboard.snapshot) as snap:
            srv = self.serve(update_every=0, wait_for=0.1)
            first = self.data(self.get(srv)[2])
            second = self.data(self.get(srv)[2])
            self.assertEqual(snap.call_count, 1)
            self.assertEqual(second["periods"], first["periods"])
            self.assertTrue(second["updating"])
            self.finish(srv, gate)
            self.get(srv)
            self.assertEqual(snap.call_count, 2)                    # done: fresh numbers again

    def test_a_good_update_after_a_failed_one_clears_the_note(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a")])
        usage.update()
        srv = self.serve(update_every=0)
        with mock.patch.object(usage, "update", side_effect=OSError(5, "Input/output error")):
            self.assertEqual(self.data(self.get(srv)[2])["update"]["state"], "failed")
        d = self.data(self.get(srv)[2])
        self.assertEqual(d["update"]["state"], "idle")
        self.assertEqual(d["update"]["error"], "")
        self.assertNotIn("failed", d["note"])

    def test_the_role_api_does_not_wait_either(self):
        self.put("s", [{"type": "custom-title", "customTitle": "r"}, ans(T0, "a")])
        usage.update()
        gate, calls = threading.Event(), []
        with self.slow_update(gate, calls):
            srv = self.serve(update_every=0, wait_for=0.3)
            t0 = time.monotonic()
            status, _, body = self.get(srv, "/api/role?name=r&days=14")
            self.assertLess(time.monotonic() - t0, 3)
            d = json.loads(body)
            self.assertEqual(status, 200)
            self.assertTrue(d["updating"])
            self.assertEqual(d["feed"]["total"], 1)
            self.finish(srv, gate)

    def test_the_server_updates_at_start_without_a_request(self):
        for argv, started in (([], 1), (["--no-update"], 0)):
            with mock.patch.object(dashboard.Refresher, "start") as st, \
                    mock.patch.object(dashboard.HTTPServer, "serve_forever", side_effect=KeyboardInterrupt), \
                    mock.patch.object(dashboard, "make_server", side_effect=lambda *a, real=dashboard.make_server, **k: real(0, *a[1:], **k)):
                self.assertEqual(dashboard.main(argv), 0)
            self.assertEqual(st.call_count, started, argv)

    def test_a_reader_is_not_blocked_by_a_writer_and_numbers_appear_while_it_runs(self):
        for i in range(5):
            self.put("s%d" % i, [{"type": "custom-title", "customTitle": "r%d" % i}, ans(T0 + i, "a%d" % i)])
        seen = []
        with mock.patch.object(usage, "COMMIT_EVERY", 2):
            def look(done, total):
                if done == 4:                                   # two commits in: a reader sees the rows of the first four
                    con = sqlite3.connect("file:%s?mode=ro" % usage.db_path(), uri=True, timeout=0.2)
                    try:
                        seen.append(con.execute("SELECT COUNT(*) FROM events").fetchone()[0])
                        seen.append(con.execute("PRAGMA journal_mode").fetchone()[0])
                    finally:
                        con.close()
            usage.update(progress=look)
        self.assertEqual(seen, [4, "wal"])

    def test_the_update_reports_its_progress_in_files(self):
        self.put("a", [ans(T0, "a")])
        self.put("b", [ans(T0, "b")])
        seen = []
        usage.update(progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen, [(0, 2), (1, 2), (2, 2)])

    def test_a_browser_that_went_away_is_not_an_error(self):
        h = object.__new__(dashboard.Handler)
        h.send_response = h.send_header = h.end_headers = lambda *a: None
        h.wfile = mock.Mock()
        for exc in (BrokenPipeError, ConnectionResetError):
            h.wfile.write.side_effect = exc
            h._send(200, b"x")                                      # must not raise

    def test_the_home_page_polls_while_updating_for_five_minutes_at_most(self):
        html = self.get(self.serve())[2]
        self.assertIn('"/api/data"', html)
        self.assertIn("var POLL_MAX=300*1000;", html)
        self.assertIn("5000", html)


if __name__ == "__main__":
    unittest.main()
