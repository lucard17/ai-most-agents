"""proxy_failover — the local Anthropic-compatible proxy in front of a provider (`go-a`, `go-b`, `go-c`, `go-tess`).

When the primary provider keeps failing (HTTP 429/5xx or a connection that does not answer before the response
starts), the proxy sends the requests to a fallback API provider (`deepseek`) on the fly — no session restart — and
goes back to the primary after a quiet cool-down (`cool` seconds, then one probe). Every answer served by the fallback
is counted from its own usage events (tokens -> USD by `usage.prices` and the peak rule) into a ledger; when today's
(UTC) fallback spend reaches `daily_usd`, the failover stops and the primary's error goes to the client.

The primary's key is never read here: the client's own Authorization header is forwarded to the primary. The fallback's
key comes from the provider folder / config (`provider_spec.key_of`) and is never logged or printed.

Rule and tests: docs/proxy-failover.md, tests/test_proxy_failover.py. `aia proxy serve` runs it; `aia proxy status`
prints what it sees (via GET /__status). `provider_spec.spec` points a listed provider's base_url at
`http://<listen>/<provider>` when `proxy_failover.enabled` is true.
"""

from __future__ import annotations

import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Dict, Iterator, List, Optional, Tuple
from urllib.parse import urlsplit

from . import config, provider_spec, providers, state
from .usage.pricing import Pricing

FAIL_CODES = (429, 500, 502, 503, 504, 529)   # the primary's answers that count as failures
HOP = {"connection", "keep-alive", "proxy-connection", "transfer-encoding", "content-length", "host",
       "accept-encoding", "te", "trailer", "upgrade"}
_UUID_TAIL = re.compile(r"-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


class TransportError(Exception):
    """The upstream did not answer before a status and headers (refused, reset, timed out)."""


def settings(cfg: dict) -> dict:
    """`proxy_failover` of the config over its defaults."""
    d = dict(config.DEFAULTS["proxy_failover"])
    raw = cfg.get("proxy_failover")
    if isinstance(raw, dict):
        d.update(raw)
    return d


def parse_listen(spec: str) -> Tuple[str, int]:
    s = str(spec or "127.0.0.1:8788")
    host, _, port = s.rpartition(":")
    if not host or not port.isdigit():
        raise ValueError("listen must be HOST:PORT (not %r)" % spec)
    return host, int(port)


def utc_day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts))


def role_from_headers(headers: dict) -> str:
    """The session's role name from the `x-opencode-session: <role>-<uuid>` header claude-compat sets ('' — none)."""
    v = ""
    for k, val in (headers or {}).items():
        if k.lower() == "x-opencode-session":
            v = str(val or "").strip()
            break
    return _UUID_TAIL.sub("", v) if v else ""


def model_of(body: bytes) -> str:
    try:
        d = json.loads(body)
    except (ValueError, TypeError):
        return ""
    return str(d.get("model") or "") if isinstance(d, dict) else ""


def remap_body(body: bytes, model: str) -> bytes:
    """The request body with its `model` replaced by `model` (the rest unchanged)."""
    try:
        d = json.loads(body)
    except (ValueError, TypeError):
        return body
    if not isinstance(d, dict) or not model:
        return body
    d["model"] = model
    return json.dumps(d).encode("utf-8")


class UsageTap:
    """Collects the usage of one Anthropic answer while its bytes pass through: from SSE events (`message_start`,
    `message_delta`) or from the JSON body of a non-streaming answer."""

    def __init__(self) -> None:
        self.buf = b""
        self.json_body = b""
        self.sse = False
        self.usage = {"input": 0, "output": 0, "cache_read": 0, "cache_creation": 0}

    def feed(self, chunk: bytes, content_type: str = "") -> None:
        if "text/event-stream" in (content_type or "").lower():
            self.sse = True
        if self.sse:
            self.buf += chunk
            while b"\n" in self.buf:
                line, self.buf = self.buf.split(b"\n", 1)
                self._line(line)
        elif len(self.json_body) < 8_000_000:
            self.json_body += chunk

    def _set(self, u: dict) -> None:
        for src, dst in (("input_tokens", "input"), ("output_tokens", "output"),
                         ("cache_read_input_tokens", "cache_read"), ("cache_creation_input_tokens", "cache_creation")):
            if u.get(src) is not None:
                try:
                    self.usage[dst] = int(u[src] or 0)
                except (TypeError, ValueError):
                    pass

    def _line(self, line: bytes) -> None:
        line = line.strip()
        if not line.startswith(b"data:"):
            return
        raw = line[5:].strip()
        if not raw or raw == b"[DONE]":
            return
        try:
            d = json.loads(raw)
        except ValueError:
            return
        if not isinstance(d, dict):
            return
        if d.get("type") == "message_start":
            self._set(((d.get("message") or {}).get("usage")) or {})
        elif d.get("type") == "message_delta":
            self._set(d.get("usage") or {})

    def finish(self) -> dict:
        if not self.sse and self.json_body:
            try:
                d = json.loads(self.json_body)
            except ValueError:
                d = None
            if isinstance(d, dict) and isinstance(d.get("usage"), dict):
                self._set(d["usage"])
        return dict(self.usage)


class Circuit:
    """Per primary account: closed (try the primary) -> open (go to the fallback) after `errors` failures within
    `window` seconds -> half-open after `cool` seconds (one probe of the primary) -> closed on success, open again on
    failure."""

    def __init__(self, errors: int, window: float, cool: float, now: Callable[[], float] = time.time) -> None:
        self.errors, self.window, self.cool, self.now = max(1, int(errors)), float(window), float(cool), now
        self._lock = threading.Lock()
        self._st: Dict[str, dict] = {}

    def _one(self, account: str) -> dict:
        return self._st.setdefault(account, {"state": "closed", "fails": [], "opened": 0.0})

    def peek(self, account: str) -> str:
        """'try' — send this request to the primary; 'fallback' — go to the fallback without trying the primary."""
        with self._lock:
            s, now = self._one(account), self.now()
            if s["state"] == "closed":
                return "try"
            if s["state"] == "open" and now - s["opened"] >= self.cool:
                s["state"] = "half"
                return "try"
            return "fallback"

    def ok(self, account: str) -> str:
        """The primary answered well. Returns the event: 'closed' (was half-open) or ''."""
        with self._lock:
            s = self._one(account)
            was = s["state"]
            s["state"], s["fails"], s["opened"] = "closed", [], 0.0
            return "closed" if was == "half" else ""

    def fail(self, account: str) -> Tuple[str, str]:
        """The primary failed. -> (state after, event: 'opened' | 'reopened' | 'fail' | '')"""
        with self._lock:
            s, now = self._one(account), self.now()
            if s["state"] == "half":
                s["state"], s["opened"] = "open", now
                return "open", "reopened"
            if s["state"] == "open":
                return "open", "fail"
            s["fails"] = [t for t in s["fails"] if now - t <= self.window] + [now]
            if len(s["fails"]) >= self.errors:
                s["state"], s["opened"] = "open", now
                return "open", "opened"
            return "closed", "fail"

    def snapshot(self, now: Optional[float] = None) -> Dict[str, dict]:
        with self._lock:
            return {k: dict(v) for k, v in self._st.items()}


class Ledger:
    """The fallback's usage ledger: one JSON line per fallback answer, plus today's (UTC) USD total."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._day = utc_day(time.time())
        self._usd = 0.0
        self._load()

    def _load(self) -> None:
        day = self._day
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(e, dict) and "cost_usd" in e and e.get("t") is not None:
                        if utc_day(float(e["t"])) == day:
                            self._usd += float(e.get("cost_usd") or 0.0)
        except OSError:
            pass

    def today(self, now: Optional[float] = None) -> float:
        now = time.time() if now is None else now
        with self._lock:
            d = utc_day(now)
            if d != self._day:
                self._day, self._usd = d, 0.0
            return self._usd

    def add(self, entry: dict) -> None:
        with self._lock:
            d = utc_day(float(entry.get("t") or time.time()))
            if d != self._day:
                self._day, self._usd = d, 0.0
            self._usd += float(entry.get("cost_usd") or 0.0)
            try:
                os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError:
                pass


def _urllib_transport(url, method, headers, body, proxy, timeout):
    req = urllib.request.Request(url, data=body if method in ("POST", "PUT", "PATCH") else None,
                                 headers=headers, method=method)
    handler = urllib.request.ProxyHandler({"http": proxy, "https": proxy} if proxy else {})
    opener = urllib.request.build_opener(handler)
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        return e   # an answer with a status too (4xx, 5xx): read like a response
    except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
        raise TransportError(str(e)) from e


class Answer:
    """What the proxy answers to the client: status, a few headers, the body iterator; `close` finishes a counted
    stream when the client stops early."""

    def __init__(self, status: int, headers: Optional[dict] = None, body: Optional[Iterator[bytes]] = None,
                 close: Optional[Callable[[], None]] = None, served: str = "") -> None:
        self.status, self.headers, self.body, self._close, self.served = status, headers or {}, body, close, served

    def close(self) -> None:
        if self._close:
            try:
                self._close()
            except Exception:
                pass
            self._close = None


def _status_of(resp) -> int:
    return int(getattr(resp, "status", None) or getattr(resp, "code", None) or 0)


class Proxy:
    """The routing core: one request from the client -> the primary, or the fallback when the primary's circuit is
    open (or the failure that opens it just happened). Works with any transport (tests pass a fake one)."""

    def __init__(self, cfg: dict, transport=None, now: Callable[[], float] = time.time,
                 ledger_path: Optional[str] = None, pricing: Optional[Pricing] = None) -> None:
        self.cfg, self.s = cfg, settings(cfg)
        self.transport = transport or _urllib_transport
        self.now = now
        self.circuit = Circuit(self.s.get("errors", 3), self.s.get("window", 180), self.s.get("cool", 300), now)
        self.ledger = Ledger(ledger_path or os.path.join(state.data_dir(), "proxy-failover.jsonl"))
        self.pricing = pricing or Pricing(cfg)
        self._log_lock = threading.Lock()
        self._said: Dict[str, float] = {}

    # -- helpers ---------------------------------------------------------------------------------------------------
    def log(self, msg: str) -> None:
        state.log("proxy-failover", msg)

    def _once(self, key: str, msg: str, every: float = 600.0) -> None:
        """Log a repeating condition at most once in `every` seconds."""
        now = time.time()
        with self._log_lock:
            if now - self._said.get(key, -every) < every:
                return
            self._said[key] = now
        self.log(msg)

    def _timeout(self) -> float:
        try:
            return float(self.s.get("timeout") or 600)
        except (TypeError, ValueError):
            return 600.0

    def _forward_headers(self, headers: dict, drop_auth: bool = False, replace_auth: str = "",
                         drop_session: bool = False) -> dict:
        out = {}
        for k, v in (headers or {}).items():
            lk = k.lower()
            if lk in HOP:
                continue
            if drop_session and lk == "x-opencode-session":
                continue
            if drop_auth and lk in ("authorization", "x-api-key"):
                continue
            out[k] = v
        if replace_auth:
            out["Authorization"] = replace_auth
        return out

    def _primary_call(self, account: str, method: str, path: str, headers: dict, body: bytes, role: str):
        sp = provider_spec.spec(self.cfg, account, role, direct=True)
        base = str(sp.get("base_url") or "").rstrip("/")
        if not base:
            raise TransportError("provider %s has no base_url" % account)
        return self.transport(base + path, method, self._forward_headers(headers), body, sp.get("proxy") or "",
                              self._timeout())

    def _fallback_call(self, name: str, method: str, path: str, headers: dict, body: bytes, role: str):
        sp = provider_spec.spec(self.cfg, name, role, direct=True)
        base = str(sp.get("base_url") or "").rstrip("/")
        if not base:
            raise TransportError("fallback %s has no base_url" % name)
        key, _src = provider_spec.key_of(self.cfg, name, role)
        if not key:
            raise TransportError("no key for fallback %s" % name)
        h = self._forward_headers(headers, drop_auth=True, replace_auth="Bearer " + key, drop_session=True)
        return self.transport(base + path, method, h, body, sp.get("proxy") or "", self._timeout())

    def _read_error(self, resp) -> Tuple[int, dict, bytes]:
        status = _status_of(resp)
        headers = {}
        try:
            ct = resp.headers.get("content-type") if resp.headers else None
            if ct:
                headers["Content-Type"] = ct
        except Exception:
            pass
        try:
            data = resp.read(1_000_000)
        except Exception:
            data = b""
        try:
            resp.close()
        except Exception:
            pass
        return status, headers, data or b""

    def _synth_error(self, msg: str) -> Tuple[int, dict, bytes]:
        body = json.dumps({"type": "error", "error": {"type": "api_error", "message": msg}}).encode("utf-8")
        return 502, {"Content-Type": "application/json"}, body

    def _failover(self, account: str, method: str, path: str, headers: dict, body: bytes, role: str,
                  primary_err: Tuple[int, dict, bytes], err_text: str) -> Answer:
        fb = str(self.s.get("fallback") or "")
        now = self.now()
        cap = float(self.s.get("daily_usd") or 0)
        if cap > 0 and self.ledger.today(now) >= cap:
            self._once("cap:" + fb, "daily cap $%.2f reached for %s: failover paused" % (cap, fb))
            return Answer(primary_err[0], primary_err[1], iter([primary_err[2]]), served="primary-error")
        if not fb:
            return Answer(primary_err[0], primary_err[1], iter([primary_err[2]]), served="primary-error")
        model = model_of(body)
        mapping = self.s.get("map") if isinstance(self.s.get("map"), dict) else {}
        if model and model not in mapping:
            self._once("unmapped:" + model, "no fallback model for %r: failover skipped" % model)
            return Answer(primary_err[0], primary_err[1], iter([primary_err[2]]), served="primary-error")
        new_model = str(mapping.get(model) or "") if model else ""
        out_body = remap_body(body, new_model) if new_model else body
        try:
            resp = self._fallback_call(fb, method, path, headers, out_body, role)
        except TransportError as e:
            self.log("fallback %s unreachable for %s: %s (primary error kept)" % (fb, account, e))
            return Answer(primary_err[0], primary_err[1], iter([primary_err[2]]), served="primary-error")
        status = _status_of(resp)
        ct = ""
        try:
            ct = str(resp.headers.get("content-type") or "") if resp.headers else ""
        except Exception:
            pass
        if status in FAIL_CODES or status >= 500:
            s2, h2, b2 = self._read_error(resp)
            self.log("fallback %s answered %s for %s (primary error kept)" % (fb, s2, account))
            return Answer(primary_err[0], primary_err[1], iter([primary_err[2]]), served="primary-error")
        self.log("failover %s -> %s (%s, status %s, model %s)" % (account, fb, err_text, status, new_model or model))
        tap = UsageTap()
        answer = Answer(status, {"Content-Type": ct} if ct else {}, served="fallback")
        started, began = self.now(), time.time()

        def done(usage: dict) -> None:
            key = self.pricing.key(new_model or model)
            cost = self.pricing.cost(key, inp=usage["input"], out=usage["output"], cr=usage["cache_read"],
                                     cw=usage["cache_creation"], ts=started) if key else 0.0
            entry = {"t": started, "account": account, "role": role, "from": account, "to": fb,
                     "model": new_model or model, "usage": usage, "cost_usd": round(cost, 8),
                     "status": status, "ms": int((time.time() - began) * 1000)}
            self.ledger.add(entry)
            self.log("fallback %s %s usage in=%d out=%d cache_read=%d cache_creation=%d $%.6f"
                     % (fb, role or "-", usage["input"], usage["output"], usage["cache_read"],
                        usage["cache_creation"], cost))

        def chunks() -> Iterator[bytes]:
            try:
                while True:
                    try:
                        chunk = resp.read(16384)
                    except Exception:
                        break
                    if not chunk:
                        break
                    tap.feed(chunk, ct)
                    yield chunk
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
                if status < 400:
                    done(tap.finish())

        gen = chunks()
        answer.body = gen
        answer._close = gen.close
        return answer

    def _on_primary_fail(self, account: str, method: str, path: str, headers: dict, body: bytes, role: str,
                         resp, err: Optional[Exception]) -> Answer:
        if resp is not None:
            perr = self._read_error(resp)
            err_text = "status %s" % perr[0]
        else:
            perr = self._synth_error("proxy_failover: primary %s unreachable: %s" % (account, err))
            err_text = "unreachable: %s" % err
        if err is None and perr[0] not in FAIL_CODES:
            return Answer(perr[0], perr[1], iter([perr[2]]), served="primary-error")
        state_after, ev = self.circuit.fail(account)
        if ev in ("opened", "reopened"):
            self.log("circuit %s: %s after %s (%s) — failover to %s" % (account, ev, err_text,
                                                                        "probe failed" if ev == "reopened" else "errors",
                                                                        self.s.get("fallback")))
        if state_after != "open":
            return Answer(perr[0], perr[1], iter([perr[2]]), served="primary-error")
        return self._failover(account, method, path, headers, body, role, perr, err_text)

    def handle(self, account: str, method: str, path: str, headers: dict, body: bytes = b"") -> Answer:
        """One client request for `account` -> the Answer."""
        role = role_from_headers(headers)
        route = self.circuit.peek(account)
        if route == "fallback":
            perr = self._synth_error("proxy_failover: %s circuit is open" % account)
            return self._failover(account, method, path, headers, body, role, perr, "circuit open")
        try:
            resp = self._primary_call(account, method, path, headers, body, role)
        except TransportError as e:
            return self._on_primary_fail(account, method, path, headers, body, role, None, e)
        status = _status_of(resp)
        if status in FAIL_CODES:
            return self._on_primary_fail(account, method, path, headers, body, role, resp, None)
        ev = self.circuit.ok(account)
        if ev == "closed":
            self.log("circuit %s: closed — the primary answers again" % account)
        ct = ""
        try:
            ct = str(resp.headers.get("content-type") or "") if resp.headers else ""
        except Exception:
            pass

        def chunks() -> Iterator[bytes]:
            try:
                while True:
                    try:
                        chunk = resp.read(16384)
                    except Exception:
                        break
                    if not chunk:
                        break
                    yield chunk
            finally:
                try:
                    resp.close()
                except Exception:
                    pass

        return Answer(status, {"Content-Type": ct} if ct else {}, chunks(), served="primary")

    def status(self, now: Optional[float] = None) -> dict:
        now = self.now() if now is None else now
        snap = self.circuit.snapshot()
        providers_out = {}
        for name in (self.s.get("providers") or []):
            st = snap.get(name) or {"state": "closed", "fails": [], "opened": 0.0}
            cur = st["state"]
            if cur == "open" and now - float(st.get("opened") or 0) >= float(self.s.get("cool") or 0):
                cur = "half (probe due)"
            providers_out[name] = {
                "state": cur,
                "fails_in_window": len([t for t in (st.get("fails") or []) if now - t <= float(self.s.get("window") or 0)]),
                "open_for": int(now - st["opened"]) if st.get("opened") else 0,
            }
        fb = str(self.s.get("fallback") or "")
        key = ""
        if fb:
            try:
                key, _src = provider_spec.key_of(self.cfg, fb)
            except Exception:
                key = ""
        today = self.ledger.today(now)
        cap = float(self.s.get("daily_usd") or 0)
        return {"listen": self.s.get("listen"), "enabled": bool(self.s.get("enabled")),
                "providers": providers_out, "fallback": fb,
                "key": "found" if key else "missing",
                "today_usd": round(today, 6), "daily_usd": cap,
                "paused": bool(cap > 0 and today >= cap)}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):   # no per-request lines on stderr
        pass

    def _json(self, status: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _serve(self) -> None:
        proxy: Proxy = self.server.proxy     # type: ignore[attr-defined]
        u = urlsplit(self.path)
        path = u.path
        if path == "/__status":
            self._json(200, proxy.status())
            return
        parts = path.lstrip("/").split("/", 1)
        account = parts[0] if parts else ""
        rest = "/" + (parts[1] if len(parts) > 1 else "")
        if not account or account not in (proxy.s.get("providers") or []):
            self._json(404, {"type": "error", "error": {"type": "not_found_error",
                                                        "message": "proxy_failover: %r is not a proxy provider" % account}})
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length > 0 else b""
        headers = {k: v for k, v in self.headers.items()}
        try:
            ans = proxy.handle(account, self.command, rest + ("?" + u.query if u.query else ""), headers, body)
        except Exception as e:   # never leave the client hanging: a 502 with a line in the log
            proxy.log("handler error for %s %s: %r" % (account, path, e))
            self._json(502, {"type": "error", "error": {"type": "api_error", "message": "proxy_failover: %s" % e}})
            return
        sent = False
        try:
            self.send_response(ans.status)
            for k, v in (ans.headers or {}).items():
                self.send_header(k, v)
            self.send_header("Connection", "close")
            self.end_headers()
            sent = True
            if ans.body is not None:
                for chunk in ans.body:
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            ans.close()
            self.close_connection = True
            if not sent:
                try:
                    self._json(502, {"type": "error", "error": {"type": "api_error", "message": "proxy_failover"}})
                except Exception:
                    pass

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _serve


def make_server(cfg: Optional[dict] = None, listen: Optional[str] = None) -> ThreadingHTTPServer:
    cfg = cfg if cfg is not None else config.load()
    s = settings(cfg)
    host, port = parse_listen(listen or s.get("listen") or "127.0.0.1:8788")
    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    srv.proxy = Proxy(cfg)     # type: ignore[attr-defined]
    return srv


def fetch_status(listen: str, timeout: float = 5.0) -> Optional[dict]:
    host, port = parse_listen(listen)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open("http://%s:%d/__status" % (host, port), timeout=timeout) as r:
            d = json.loads(r.read().decode("utf-8"))
            return d if isinstance(d, dict) else None
    except (OSError, ValueError, urllib.error.URLError):
        return None


def _format_status(st: dict) -> str:
    lines = []
    state_word = {"closed": "primary", "open": "fallback (open)", "half": "probe due"}
    for name, v in (st.get("providers") or {}).items():
        w = state_word.get(v.get("state"), v.get("state"))
        tail = " (open %ds)" % v.get("open_for", 0) if v.get("open_for") else ""
        lines.append("%s: %s, %d failure(s) in window%s" % (name, w, v.get("fails_in_window", 0), tail))
    cap = st.get("daily_usd") or 0
    lines.append("fallback %s: key %s; today $%.4f%s" % (
        st.get("fallback") or "-", st.get("key"), st.get("today_usd") or 0.0,
        " of $%g — paused" % cap if st.get("paused") else (" of $%g" % cap if cap else "")))
    return "\n".join(lines)


def main(argv: List[str]) -> int:
    """aia proxy serve [--listen HOST:PORT] | status [--json] [--listen HOST:PORT]"""
    if not argv or argv[0] not in ("serve", "status"):
        print("usage: aia proxy serve [--listen HOST:PORT] | aia proxy status [--json] [--listen HOST:PORT]",
              file=sys.stderr)
        return 2
    cmd, rest = argv[0], argv[1:]
    listen, as_json, i = None, False, 0
    while i < len(rest):
        if rest[i] == "--listen" and i + 1 < len(rest):
            listen = rest[i + 1]
            i += 1
        elif rest[i] == "--json":
            as_json = True
        else:
            print("aia proxy: unknown option %r" % rest[i], file=sys.stderr)
            return 2
        i += 1
    cfg = config.load()
    s = settings(cfg)
    if cmd == "serve":
        try:
            srv = make_server(cfg, listen or s.get("listen"))
        except (OSError, ValueError) as e:
            print("aia proxy: cannot listen on %s (%s)" % (listen or s.get("listen"), e), file=sys.stderr)
            return 1
        host, port = srv.server_address[:2]
        print("proxy_failover: http://%s:%d/  (providers: %s; Ctrl-C to stop)"
              % (host, port, ", ".join(s.get("providers") or []) or "none"), flush=True)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            srv.server_close()
        return 0
    st = fetch_status(listen or s.get("listen") or "127.0.0.1:8788")
    if st is None:
        if as_json:
            print(json.dumps({"running": False, "listen": listen or s.get("listen")}, ensure_ascii=False))
        else:
            print("aia proxy: not running at %s" % (listen or s.get("listen")), file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(st, ensure_ascii=False))
    else:
        print(_format_status(st))
    return 0


if __name__ == "__main__":   # pragma: no cover
    sys.exit(main(sys.argv[1:]))
