"""SSE событий панели: шина, сторож подписей, маршрут /api/events (text/event-stream), сброс кэшей по темам."""
import json, os, socket, sys, threading, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))
from collectors import events as E


class BusT(unittest.TestCase):
    def test_publish_delivers_deduped_topics_to_subscribers(self):
        b = E.Bus(); q = b.subscribe(); q2 = b.subscribe()
        self.assertEqual(b.count(), 2)
        m = b.publish(["tree", "limits", "tree"], now=100.0)
        self.assertEqual(m, {"topics": ["tree", "limits"], "ts": 100.0})
        self.assertEqual(q.get_nowait(), m)
        self.assertEqual(q2.get_nowait(), m)
        b.unsubscribe(q)
        self.assertEqual(b.count(), 1)
        b.publish(["mode"], now=101.0)
        self.assertTrue(q.empty())
        self.assertEqual(q2.get_nowait()["topics"], ["mode"])

    def test_a_slow_subscriber_keeps_the_freshest_event(self):
        b = E.Bus(); q = b.subscribe()
        for i in range(20):
            b.publish(["t%d" % i], now=i)
        self.assertEqual(q.qsize(), 16)
        got = [q.get_nowait()["topics"][0] for _ in range(16)]
        self.assertEqual(got[-1], "t19")
        self.assertNotIn("t0", got)


class WatchT(unittest.TestCase):
    def test_first_reading_is_baseline_only_changed_topics_fire(self):
        b = E.Bus(); q = b.subscribe(); seen = []
        vals = [{"tree": "a", "limits": "l1"}, {"tree": "a", "limits": "l1"}, {"tree": "b", "limits": "l1"}, {"tree": "b", "limits": "l2"}]
        w = E.Watcher(lambda: vals.pop(0), b, on_change=seen.append, interval=0.01, idle=0.01)
        self.assertEqual(w.step(), [])
        self.assertTrue(q.empty())
        self.assertEqual(w.step(), [])
        self.assertEqual(w.step(), ["tree"])
        self.assertEqual(seen[-1], ["tree"])
        self.assertEqual(q.get_nowait()["topics"], ["tree"])
        self.assertEqual(w.step(), ["limits"])
        self.assertEqual(seen[-1], ["limits"])
        self.assertEqual(q.get_nowait()["topics"], ["limits"])

    def test_a_failing_change_callback_still_publishes(self):
        b = E.Bus(); q = b.subscribe()
        w = E.Watcher(lambda: {"tree": str(time.time_ns())}, b, on_change=lambda t: 1 / 0)
        w.step(); w.step()
        self.assertEqual(q.get_nowait()["topics"], ["tree"])

    def test_no_probe_without_subscribers(self):
        n = [0]; b = E.Bus()
        w = E.Watcher(lambda: {"tree": n.__setitem__(0, n[0] + 1) or n[0]}, b, interval=0.03, idle=0.02)
        w.start()
        try:
            time.sleep(0.12)
            self.assertEqual(n[0], 0)                     # nobody is watching — the panel spends nothing
            b.subscribe()
            deadline = time.time() + 2
            while n[0] == 0 and time.time() < deadline:
                time.sleep(0.01)
            self.assertGreater(n[0], 0)
        finally:
            w.stop(); w.join(1)


class RoutesT(unittest.TestCase):
    def setUp(self):
        import server
        self.server = server
        self.old_hb = E.HEARTBEAT_S
        E.HEARTBEAT_S = 0.2
        self.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.port = self.httpd.server_address[1]

    def tearDown(self):
        self.httpd.shutdown(); self.httpd.server_close()
        E.HEARTBEAT_S = self.old_hb
        self.server._cache.clear()

    def _open_sse(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        s.sendall(b"GET /api/events HTTP/1.0\r\nHost: localhost\r\n\r\n")
        f = s.makefile("rb")
        status = f.readline()
        headers = b""
        while True:
            ln = f.readline()
            if ln in (b"\r\n", b"\n", b""):
                break
            headers += ln
        return s, f, status, headers

    def test_events_route_streams_sse_and_unsubscribes_on_close(self):
        s, f, status, headers = self._open_sse()
        self.assertIn(b"200", status)
        self.assertIn(b"text/event-stream", headers)
        self.assertIn(b"X-Accel-Buffering: no", headers)
        self.assertEqual(f.readline().strip(), b"retry: 2000")
        self.assertEqual(f.readline().strip(), b"")
        self.server.EVENTS.publish(["tree", "limits"], now=123.0)
        self.assertEqual(f.readline().strip(), b"event: change")
        payload = json.loads(f.readline().decode().split("data: ", 1)[1])
        self.assertEqual(payload, {"topics": ["tree", "limits"], "ts": 123.0})
        self.assertEqual(f.readline().strip(), b"")
        f.close(); s.close()
        deadline = time.time() + 2
        while self.server.EVENTS.count() and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.server.EVENTS.count(), 0)

    def test_session_mode_post_publishes_mode_and_tree_and_drops_caches(self):
        srv = self.server
        old = srv.csessionmode.set_value
        srv.csessionmode.set_value = lambda v: {"ok": True, "value": v, "state": {"value": v}}
        srv._cache["session-mode"] = (time.time(), "{}"); srv._cache["tree"] = (time.time(), {})
        q = srv.EVENTS.subscribe()
        try:
            s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            body = b'{"value":"chat"}'
            s.sendall(b"POST /api/session-mode HTTP/1.0\r\nHost: localhost\r\nOrigin: http://localhost\r\nContent-Type: application/json\r\n"
                      b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
            resp = s.recv(4096); s.close()
            self.assertTrue(resp.startswith(b"HTTP/1.0 200") or b" 200 " in resp.split(b"\r\n", 1)[0], resp[:80])
            self.assertNotIn("session-mode", srv._cache); self.assertNotIn("tree", srv._cache)
            self.assertEqual(q.get_nowait()["topics"], ["mode", "tree"])
        finally:
            srv.csessionmode.set_value = old; srv.EVENTS.unsubscribe(q)

    def test_on_change_drops_only_the_caches_of_the_topic(self):
        srv = self.server
        srv._cache.update({"tree": (0, 1), "limits": (0, 1), "ds": (0, 1), ("role", "a", 3): (0, 1), ("cfg", "a"): (0, 1), ("other", "x"): (0, 1)})
        srv.on_change(["tree"])
        self.assertNotIn("tree", srv._cache); self.assertNotIn(("cfg", "a"), srv._cache)
        self.assertIn("limits", srv._cache); self.assertIn(("other", "x"), srv._cache)
        srv.on_change(["usage"])
        self.assertNotIn("ds", srv._cache); self.assertNotIn(("role", "a", 3), srv._cache)
        self.assertIn("limits", srv._cache)

    def test_tree_signature_ignores_ticks_and_sees_a_status_change(self):
        t1 = {"groups": [{"name": "g", "items": [{"name": "a", "status": "idle", "idle": 5, "ts": 1}]}], "nodes": [{"name": "n", "age": 3}], "ts": 1}
        t2 = {"groups": [{"name": "g", "items": [{"name": "a", "status": "idle", "idle": 9, "ts": 2}]}], "nodes": [{"name": "n", "age": 4}], "ts": 2}
        t3 = {"groups": [{"name": "g", "items": [{"name": "a", "status": "working", "idle": 9, "ts": 2}]}], "nodes": [{"name": "n", "age": 4}], "ts": 2}
        self.assertEqual(self.server._tree_sig(t1), self.server._tree_sig(t2))
        self.assertNotEqual(self.server._tree_sig(t1), self.server._tree_sig(t3))

    def test_routes_are_tables_and_cover_every_endpoint(self):
        self.assertEqual(sorted(self.server.GET_ROUTES), sorted("/api/" + n for n in (
            "events tree role deepseek proxy limits session-mode usage-providers usage-provider usage-roles models providers provider-sessions identities "
            "identity-check provider-models provider-defaults roles doc actions agents groups attention asks ask agent agent/view job session-config layouts").split()))
        self.assertEqual(sorted(self.server.POST_ROUTES), ["/api/action", "/api/agent/adopt", "/api/agent/create", "/api/agent/new", "/api/agent/set", "/api/ask/answer", "/api/groups", "/api/layouts", "/api/open", "/api/session-mode"])


if __name__ == "__main__":
    unittest.main()
