"""proxy_failover: a local Anthropic proxy in front of go-* — the primary is used while healthy, repeated failures
(429/5xx/connection) open the circuit and the same and following requests go to the fallback (deepseek) on the fly with
the model mapped and the key from the provider folder; a probe after `cool` returns to the primary; fallback usage is
counted from SSE/JSON usage into the ledger with USD and a daily cap; unmapped model / missing key / cap keep the
primary error. Fake upstreams on localhost; no real provider is called."""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from helpers import Isolated

from aia import config, provider_spec, proxy_failover as pf
from aia.usage.pricing import Pricing

SSE = (b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":100,'
       b'"cache_read_input_tokens":1000,"cache_creation_input_tokens":20,"output_tokens":1}}}\n\n'
       b'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":50}}\n\n')
JSON_DS = (b'{"id":"m1","model":"deepseek-flash","content":[{"type":"text","text":"hi"}],'
           b'"usage":{"input_tokens":10,"output_tokens":5}}')
JSON_GO = b'{"id":"g1","content":[{"type":"text","text":"from go"}],"usage":{"input_tokens":7,"output_tokens":3}}'


class Upstream:
    def __init__(self):
        self.calls = []
        self.script = []
        self.default = (200, JSON_GO, "application/json")
        outer = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def _do(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                outer.calls.append({"method": self.command, "path": self.path,
                                    "headers": {k: v for k, v in self.headers.items()}, "body": body})
                item = outer.script.pop(0) if outer.script else outer.default
                status, data, ctype = item
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(data)
                self.close_connection = True

            do_GET = do_POST = _do

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()


POS = "/go-tess/v1/messages"
BODY = {"model": "deepseek-v4.1-flash", "max_tokens": 100, "messages": [{"role": "user", "content": "hi"}],
        "stream": True}
HEADERS = {"Content-Type": "application/json", "Authorization": "Bearer go-key",
           "x-opencode-session": "dt-1-12345678-1234-1234-1234-123456789abc", "anthropic-version": "2023-06-01"}


def read_answer(ans):
    data = b"".join(ans.body) if ans.body is not None else b""
    ans.close()
    return ans.status, ans.headers, data


class Base(Isolated):
    def setUp(self):
        super().setUp()
        self.go, self.ds = Upstream(), Upstream()
        self.addCleanup(self.go.stop)
        self.addCleanup(self.ds.stop)
        self.ds.default = (200, JSON_DS, "application/json")
        self.clock = [1_800_000_000.0]
        self.key_path = os.path.join(os.environ["AIA_PROVIDERS_DIR"], "deepseek", "key")
        os.makedirs(os.path.dirname(self.key_path), exist_ok=True)
        with open(self.key_path, "w") as f:
            f.write("sk-test\n")
        self.config({
            "providers": {"go-tess": "claude-go-tess", "go-c": "claude-go-c", "deepseek": "claude-deepseek"},
            "go-tess": {"preset": "go"}, "go-c": {"preset": "go"},
            "go": {"base_url": "http://127.0.0.1:%d" % self.go.port, "model": "deepseek-v4.1-flash"},
            "deepseek": {"base_url": "http://127.0.0.1:%d" % self.ds.port, "model": "deepseek-flash"},
            "proxy_failover": {"enabled": True, "providers": ["go-tess"], "listen": "127.0.0.1:0",
                               "fallback": "deepseek", "errors": 2, "window": 600, "cool": 300, "daily_usd": 5,
                               "map": {"deepseek-v4.1-flash": "deepseek-flash"}, "timeout": 10},
        }, user=True)

    def proxy(self):
        return pf.Proxy(config.load(), now=lambda: self.clock[0])

    def ledger(self):
        p = os.path.join(os.environ["AIA_DATA_DIR"], "proxy-failover.jsonl")
        if not os.path.exists(p):
            return []
        with open(p) as f:
            return [json.loads(ln) for ln in f if ln.strip()]

    def open_circuit(self, p):
        self.go.script = [(503, b'{"error":"busy"}', "application/json")] * 2
        self.assertEqual(p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode()).status, 503)
        a = p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        st, _h, _b = read_answer(a)
        self.assertEqual(st, 200)
        self.assertEqual(len(self.ds.calls), 1)


class Routing(Base):
    def test_a_healthy_primary_answers_and_the_fallback_is_never_touched(self):
        p = self.proxy()
        ans = p.handle("go-tess", "POST", "/v1/messages?beta=true", HEADERS, json.dumps(BODY).encode())
        st, h, data = read_answer(ans)
        self.assertEqual((st, ans.served), (200, "primary"))
        self.assertEqual(data, JSON_GO)
        self.assertEqual("application/json", h.get("Content-Type"))
        self.assertEqual(self.ds.calls, [])
        self.assertEqual(self.ledger(), [])
        call = self.go.calls[0]
        goth = {k.lower(): v for k, v in call["headers"].items()}
        self.assertEqual((call["path"], goth.get("authorization")), ("/v1/messages?beta=true", "Bearer go-key"))
        self.assertEqual(json.loads(call["body"]), BODY)
        self.assertEqual(goth.get("x-opencode-session"), HEADERS["x-opencode-session"])

    def test_errors_open_the_circuit_and_the_same_request_is_served_by_the_fallback(self):
        p = self.proxy()
        self.open_circuit(p)
        self.assertEqual(len(self.go.calls), 2)
        ds = self.ds.calls[0]
        dsh = {k.lower(): v for k, v in ds["headers"].items()}
        self.assertEqual(ds["path"], "/v1/messages")
        self.assertEqual(dsh.get("authorization"), "Bearer sk-test")
        self.assertEqual(dsh.get("anthropic-version"), "2023-06-01")
        self.assertNotIn("x-opencode-session", dsh)
        self.assertEqual(json.loads(ds["body"])["model"], "deepseek-flash")
        led = self.ledger()
        self.assertEqual(len(led), 1)
        e = led[0]
        self.assertEqual((e["account"], e["role"], e["from"], e["to"], e["model"], e["status"]),
                         ("go-tess", "dt-1", "go-tess", "deepseek", "deepseek-flash", 200))
        self.assertEqual(e["usage"], {"input": 10, "output": 5, "cache_read": 0, "cache_creation": 0})
        want = Pricing(config.load()).cost("deepseek-flash", inp=10, out=5, ts=e["t"])
        self.assertAlmostEqual(e["cost_usd"], round(want, 8), places=8)
        # the next request goes straight to the fallback, the primary is not called again
        a = p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        self.assertEqual(read_answer(a)[0], 200)
        self.assertEqual(len(self.go.calls), 2)
        self.assertEqual(len(self.ds.calls), 2)
        st = p.status()
        self.assertEqual(st["providers"]["go-tess"]["state"], "open")
        self.assertEqual(st["key"], "found")
        self.assertGreater(st["today_usd"], 0)

    def test_a_client_error_passes_through_and_is_not_counted(self):
        p = self.proxy()
        self.go.script = [(400, b'{"type":"error","error":{"type":"invalid_request_error"}}', "application/json")]
        a = p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        st, _h, data = read_answer(a)
        self.assertEqual((st, a.served), (400, "primary"))
        self.assertIn(b"invalid_request_error", data)
        self.assertEqual(p.status()["providers"].get("go-tess", {}).get("fails_in_window", 0), 0)
        self.assertEqual(self.ds.calls, [])

    def test_after_cool_a_successful_probe_returns_to_the_primary(self):
        p = self.proxy()
        self.open_circuit(p)
        self.clock[0] += 301
        self.go.default = (200, JSON_GO, "application/json")
        a = p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        st, _h, data = read_answer(a)
        self.assertEqual((st, a.served, data), (200, "primary", JSON_GO))
        self.assertEqual(len(self.go.calls), 3)
        self.assertEqual(len(self.ds.calls), 1)
        self.assertEqual(p.status()["providers"]["go-tess"]["state"], "closed")

    def test_a_failed_probe_reopens_the_circuit_and_retries_the_fallback(self):
        p = self.proxy()
        self.open_circuit(p)
        self.clock[0] += 301
        self.go.script = [(429, b'{"error":"rate"}', "application/json")]
        a = p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        st, _h, _d = read_answer(a)
        self.assertEqual((st, a.served), (200, "fallback"))
        self.assertEqual(len(self.go.calls), 3)
        self.assertEqual(len(self.ds.calls), 2)
        self.assertEqual(p.status()["providers"]["go-tess"]["state"], "open")

    def test_unreachable_primary_counts_as_a_failure_too(self):
        def fake(url, method, headers, body, proxy, timeout):
            if str(self.go.port) in url:
                raise pf.TransportError("connection refused")
            return pf._urllib_transport(url, method, headers, body, proxy, timeout)
        bad = pf.Proxy(config.load(), now=lambda: self.clock[0], transport=fake)
        ans = bad.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        st, _h, data = read_answer(ans)
        self.assertEqual(st, 502)
        self.assertIn(b"unreachable", data)
        ans2 = bad.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        self.assertEqual((read_answer(ans2)[0], ans2.served), (200, "fallback"))

    def test_streaming_passthrough_and_usage_from_sse(self):
        p = self.proxy()
        self.ds.default = (200, SSE, "text/event-stream")
        self.open_circuit(p)
        a = p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        st, h, data = read_answer(a)
        self.assertEqual((st, h.get("Content-Type"), data), (200, "text/event-stream", SSE))
        e = self.ledger()[0]
        self.assertEqual(e["usage"], {"input": 100, "output": 50, "cache_read": 1000, "cache_creation": 20})
        want = Pricing(config.load()).cost("deepseek-flash", inp=100, out=50, cr=1000, cw=20, ts=e["t"])
        self.assertAlmostEqual(e["cost_usd"], round(want, 8), places=8)

    def test_daily_cap_stops_the_failover(self):
        self.config({"proxy_failover": {"daily_usd": 0.00000001}}, user=True)
        p = self.proxy()
        self.open_circuit(p)
        a = p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        st, _h, _d = read_answer(a)
        self.assertEqual(st, 502)
        self.assertEqual(len(self.ds.calls), 1)
        self.assertTrue(p.status()["paused"])
        self.assertIn("daily cap", self.read(os.path.join(os.environ["AIA_STATE_DIR"], "proxy-failover.log")))

    def test_an_unmapped_model_is_not_failed_over(self):
        body = dict(BODY, model="claude-sonnet-5-5")
        p = self.proxy()
        self.go.script = [(503, b'{"error":"busy"}', "application/json")] * 2
        self.assertEqual(p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(body).encode()).status, 503)
        a = p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(body).encode())
        st, _h, _d = read_answer(a)
        self.assertEqual(st, 503)
        self.assertEqual(self.ds.calls, [])

    def test_a_missing_fallback_key_keeps_the_primary_error_and_shows_in_status(self):
        os.remove(self.key_path)
        p = self.proxy()
        self.assertEqual(p.status()["key"], "missing")
        self.go.script = [(503, b'{"error":"busy"}', "application/json")] * 2
        p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        a = p.handle("go-tess", "POST", "/v1/messages", HEADERS, json.dumps(BODY).encode())
        st, _h, _d = read_answer(a)
        self.assertEqual(st, 503)
        self.assertEqual(self.ds.calls, [])


class OverHttp(Base):
    def _serve(self):
        srv = pf.make_server(config.load())
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return srv.server_address[1]

    def _post(self, port, path, body, headers=None):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        h = {"Content-Type": "application/json", "Authorization": "Bearer go-key"}
        h.update(headers or {})
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=json.dumps(body).encode(),
                                     headers=h, method="POST")
        try:
            r = opener.open(req, timeout=10)
            return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            try:
                data = e.read()
            finally:
                e.close()
            return e.code, dict(e.headers), data

    def test_proxy_serves_primary_then_fallback_over_http_and_counts_the_stream(self):
        self.ds.default = (200, SSE, "text/event-stream")
        self.go.script = [(503, b"{}", "application/json")] * 2
        port = self._serve()
        self.assertEqual(self._post(port, POS, BODY)[0], 503)
        st, h, data = self._post(port, POS, BODY)
        self.assertEqual((st, data), (200, SSE))
        self.assertIn("text/event-stream", h.get("Content-Type", ""))
        self.assertEqual(len(self.ledger()), 1)

    def test_status_endpoint_and_unknown_provider(self):
        port = self._serve()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open("http://127.0.0.1:%d/__status" % port, timeout=5) as r:
            st = json.loads(r.read())
        self.assertEqual(st["fallback"], "deepseek")
        self.assertIn("go-tess", st["providers"])
        self.assertEqual(st["key"], "found")
        code, _h, body = self._post(port, "/go-c/v1/messages", BODY)
        self.assertEqual(code, 404)


class Spec(Base):
    def test_a_listed_provider_goes_through_the_proxy_only_when_enabled(self):
        cfg = config.load()
        self.assertEqual(provider_spec.spec(cfg, "go-tess")["base_url"], "http://127.0.0.1:0/go-tess")
        self.assertEqual(provider_spec.spec(cfg, "go-c")["base_url"], "http://127.0.0.1:%d" % self.go.port)
        self.config({"proxy_failover": {"enabled": False}}, user=True)
        cfg = config.load()
        self.assertEqual(provider_spec.spec(cfg, "go-tess")["base_url"], "http://127.0.0.1:%d" % self.go.port)

    def test_the_provider_env_override_beats_the_proxy(self):
        cfg = config.load()
        os.environ["GO_TESS_BASE_URL"] = "https://direct.example/x"
        self.addCleanup(os.environ.pop, "GO_TESS_BASE_URL", None)
        self.assertEqual(provider_spec.spec(cfg, "go-tess")["base_url"], "https://direct.example/x")

    def test_helpers(self):
        self.assertEqual(pf.role_from_headers({"X-OpenCode-Session": "mp-janitor-12345678-1234-1234-1234-123456789abc"}),
                         "mp-janitor")
        self.assertEqual(pf.role_from_headers({}), "")
        self.assertEqual(pf.model_of(b'{"model":"m1"}'), "m1")
        self.assertEqual(pf.model_of(b"not json"), "")
        self.assertEqual(json.loads(pf.remap_body(b'{"model":"a","x":1}', "b")), {"model": "b", "x": 1})


if __name__ == "__main__":
    unittest.main()
