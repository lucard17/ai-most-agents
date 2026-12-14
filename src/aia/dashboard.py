"""aia dashboard — a local page with the usage numbers (usage spec).

  aia dashboard [--port N] [--tz ZONE] [--no-update] [--allow-host NAME ...]

Listens on 127.0.0.1 only and never opens a browser. A request is answered only if its Host is 127.0.0.1, localhost or
[::1] with the port of the server, or exactly one of the names given by --allow-host / `usage.hosts` of the config (any
port: a reverse proxy on the same machine sends `Host: NAME`). No wildcard; X-Forwarded-* is never read. The update (`aia usage update`) runs in a background thread: at start, and when a page is opened (at most
once per UPDATE_EVERY seconds, never two at a time). A request waits for it at most UPDATE_WAIT seconds (1.5) and then answers with the
numbers the database holds and a label "updating"; the page asks again every 5 seconds (at most 5 minutes) until it is done.
The page is one HTML document with inline CSS, JS and SVG — no external request of any kind — and carries metadata
only: role names, counts, token numbers, model and tool names; no message text and no transcript path.
A click on a role opens its page (`#/role/<name>` of the same document); its data comes from `GET /api/role?name=…&days=…
&offset=…[&cause=…][&cold=1][&wake=1][&part=feed]` (JSON, the same Host/Origin checks). A database of an older schema is
rebuilt in the background and the page says so meanwhile.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer  # noqa: F401  (HTTPServer: tests patch it)
from urllib.parse import parse_qs, urlsplit

from . import config, usage

DEFAULT_PORT = 8765
UPDATE_EVERY = 10   # seconds: opening the page starts an update at most this often
UPDATE_WAIT = 1.5   # seconds: a request waits this long for a running update (computing the numbers takes about as long again), then answers with what the database holds
SNAP_TTL = 60       # seconds: while an update runs (it slows the arithmetic down), the numbers computed last are reused this long
POLL_MAX = 300      # seconds: the home page asks for fresh data while an update runs, but not longer than this
CSP = ("default-src 'none'; connect-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; base-uri 'none'; "
       "form-action 'none'; frame-ancestors 'none'")


LOOPBACK = ("127.0.0.1", "localhost", "[::1]")
_NAME = re.compile(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?\Z")


def normalize_hosts(names) -> frozenset:
    """Extra host names, lower-cased; ValueError for anything that is not a plain exact name (no wildcard, port or address)."""
    out = set()
    for n in names or ():
        h = n.strip().lower() if isinstance(n, str) else ""
        if not _NAME.match(h) or ".." in h:
            raise ValueError("not a plain host name: %r (exact names only, no wildcard, no port)" % (n,))
        out.add(h)
    return frozenset(out)


def split_host(value: str):
    """`name[:port]` of a Host header -> (name, port or None); None when it is not that shape."""
    m = re.match(r"(\[[0-9a-f:]+\]|[^\s:/@\[\]]+)(?::([0-9]{1,5}))?\Z", value.strip().lower())
    return (m.group(1), m.group(2)) if m else None


REBUILD_NOTE = "the database is of an unknown version: it is being rebuilt from the transcripts, reload in a minute"
_rebuild = {"lock": threading.Lock(), "thread": None, "error": ""}
_progress = {"done": 0, "total": 0}     # files read of files to read, of the update or rebuild running now


def _set_progress(done: int, total: int) -> None:
    _progress["done"], _progress["total"] = done, total


class Refresher:
    """The one background update of this server: at most one at a time (a flag under a lock; the file lock of the database
    guards against other processes), started at once and never waited for longer than a request is willing to."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._idle = threading.Event()
        self._idle.set()
        self.error = ""
        self.finished = None
        self.thread = None

    def running(self) -> bool:
        return not self._idle.is_set()

    def start(self) -> bool:
        with self._lock:
            if not self._idle.is_set():
                return False
            self._idle.clear()
            _set_progress(0, 0)
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()
            return True

    def _run(self) -> None:
        try:
            usage.update(wait=False, progress=_set_progress)
            self.error = ""
            self.finished = time.time()
        except usage.Busy:
            pass                       # another process is updating: the database holds what it has
        except Exception as e:         # no details beyond the safe text: they could carry a path
            self.error = usage.safe_error(e)[:120] or "error"
        finally:
            self._idle.set()

    def wait(self, timeout: float) -> bool:
        return self._idle.wait(timeout)

    def status(self) -> dict:
        updated = self.finished
        if updated is None:
            try:
                updated = os.path.getmtime(usage.db_path())
            except OSError:
                pass
        state = "updating" if self.running() else "failed" if self.error else "idle"
        return {"state": state, "done": _progress["done"], "total": _progress["total"], "updated": updated,
                "error": self.error}


def rebuilding() -> bool:
    return _rebuild["lock"].locked()


def _rebuild_run() -> None:
    try:
        usage.update(rebuild=True, only_if_stale=True, progress=_set_progress)
        _rebuild["error"] = ""
    except Exception as e:             # no details beyond the safe text: they could carry a path
        _rebuild["error"] = usage.safe_error(e)[:120] or "error"
    finally:
        _rebuild["lock"].release()


def check_schema(allow: bool = True) -> str:
    """'' when the database can be read; else the note to show. The previous schema is migrated in place (quick, keeps the
    history); an unknown one starts one rebuild in the background (one at a time, never again after it failed) and the page
    says so instead of failing. With `allow` false (--no-update) nothing is written: the note says what to run."""
    if rebuilding():
        return REBUILD_NOTE
    st = usage.db_state()
    if st in ("ok", "missing"):
        _rebuild["error"] = ""
        return ""
    if not allow:
        return "the database is of another version: run aia usage %s" % ("update" if st == "old" else "rebuild")
    if st == "old":
        try:
            with usage.locked(False):
                usage.connect().close()
        except usage.Busy:
            return "the database is being updated, reload in a minute"
        except Exception as e:
            return "migration failed: %s, see aia usage update" % usage.safe_error(e)
        return ""
    if _rebuild["error"]:
        return "rebuild failed: %s, see aia usage rebuild" % _rebuild["error"]
    if _rebuild["lock"].acquire(blocking=False):
        t = threading.Thread(target=_rebuild_run, daemon=True)
        _rebuild["thread"] = t
        t.start()
    return REBUILD_NOTE


def snapshot(tz_spec: str | None, update: bool = True, allow: bool = True) -> dict:
    """The data of the page for every period; `update` first reads what is new. Never raises on a bad database."""
    cfg = config.load()
    spec = tz_spec if tz_spec is not None else (cfg.get("usage", {}).get("tz") or "")
    tz = usage.parse_tz(spec)
    note = check_schema(allow)
    if note:
        return {"note": note, "rebuilding": rebuilding(), "periods": {}}
    if usage.db_state() == "missing" and not update:
        return {"note": "no data yet - run aia usage update", "periods": {}}
    if update:
        try:
            usage.update(wait=False)
        except usage.Busy:
            pass                       # another update is running: show what the database holds
        except Exception as e:         # never a transcript path in the note
            note = "update failed: %s" % usage.safe_error(e)
    out = {"note": note, "periods": {}}
    try:
        con = sqlite3.connect(usage.db_path())
        try:
            for d in usage.PERIODS:
                out["periods"][str(d)] = usage.compute(con, d, tz, spec)
        finally:
            con.close()
    except sqlite3.Error as e:
        out["note"] = out["note"] or "database: %s" % usage.safe_error(e)
    return out


def role_data(name: str, days: int, offset: int, cause, cold: bool, wake: bool, part: str, tz_spec: str | None,
              update: bool, allow: bool = True) -> dict:
    """The JSON of one role page. A database being rebuilt gives {"rebuilding": true, "note": …}, not an error."""
    cfg = config.load()
    spec = tz_spec if tz_spec is not None else (cfg.get("usage", {}).get("tz") or "")
    tz = usage.parse_tz(spec)
    note = check_schema(allow)
    if note:
        return {"rebuilding": rebuilding(), "note": note}
    if update:
        try:
            usage.update(wait=False)
        except usage.Busy:
            pass
        except Exception:
            pass                       # the numbers of the last update are still good
    if usage.db_state() == "missing":
        return {"note": "no data yet - run aia usage update", "role": name}
    con = sqlite3.connect("file:%s?mode=ro" % usage.db_path().replace("%", "%25").replace("?", "%3f").replace("#", "%23"),
                          uri=True, timeout=usage.BUSY_TIMEOUT)
    try:
        return usage.role_view(con, name, days, offset, cause, cold, wake, part, tz, spec)
    finally:
        con.close()


def render(data: dict) -> str:
    # "</" and "<!--" must not appear in the embedded JSON: a role name is data, not markup
    blob = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return PAGE.replace("__POLLMAX__", str(POLL_MAX)).replace("__DATA__", blob)


def annotate(d: dict, refresh: Refresher, has_data: bool) -> dict:
    """Put the state of the background update on an answer: the label of the page, and the note when there is nothing else."""
    st = refresh.status()
    d["update"] = st
    d["updating"] = st["state"] == "updating"
    if d["updating"] and not has_data and not d.get("rebuilding"):
        n = "%d of %d files" % (st["done"], st["total"]) if st["total"] else "starting"
        d["note"] = "the database is being built (%s): reload in a minute" % n
    elif st["state"] == "failed" and not d.get("note"):
        d["note"] = "update failed: %s, see aia usage update" % st["error"]
    return d


class Handler(BaseHTTPRequestHandler):
    server_version = "aia-dashboard"

    def _snapshot(self) -> dict:
        srv = self.server
        c = srv.snap_cache
        if c is not None and srv.refresh.running() and time.monotonic() - c[0] < SNAP_TTL:
            return dict(c[1])
        data = snapshot(srv.tz_spec, False, srv.update_on_open)
        if data["periods"]:
            srv.snap_cache = (time.monotonic(), data)
        return dict(data)

    def _refresh(self) -> None:
        """Start the update (when due) and give it a moment: a quick one is done before the answer, a long one is not waited for."""
        srv = self.server
        if srv.update_on_open and not check_schema(True) and srv.should_update():
            srv.refresh.start()
        srv.refresh.wait(srv.wait_for)

    def _json(self, code: int, obj) -> None:
        # no "<" even inside a string: whatever sniffs this as markup finds none (\u003c is the same text in JSON)
        body = json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
        self._send(code, body.encode("utf-8"), "application/json; charset=utf-8")

    def _api_role(self) -> None:
        try:
            q = parse_qs(urlsplit(self.path).query, keep_blank_values=True, max_num_fields=20)
        except ValueError:
            self._json(400, {"error": "too many parameters"})
            return

        def one(key, default=None):
            v = q.get(key)
            return v[-1] if v else default
        name = one("name")
        if not name or len(name) > 200 or "\x00" in name:
            self._json(400, {"error": "name is required"})
            return
        try:
            days = int(one("days", "14"))
            offset = int(one("offset", "0"))
        except ValueError:
            self._json(400, {"error": "days and offset are numbers"})
            return
        if not 1 <= days <= 366 or not 0 <= offset <= 10 ** 9:
            self._json(400, {"error": "days 1-366, offset 0 or more"})
            return
        cause = one("cause") or None
        part = one("part", "all")
        if (cause is not None and len(cause) > 40) or part not in ("all", "feed"):
            self._json(400, {"error": "bad cause or part"})
            return
        flag = lambda k: one(k) in ("1", "true")
        try:
            self._refresh()
            d = role_data(name, days, offset, cause, flag("cold"), flag("wake"), part, self.server.tz_spec,
                          False, self.server.update_on_open)
            self._json(200, annotate(d, self.server.refresh, "feed" in d))
        except ValueError as e:
            self._json(500, {"error": "bad time zone: %s" % e})
        except Exception:              # no details: they could carry a path
            self._json(500, {"error": "internal error"})

    def _send(self, code: int, body: bytes, ctype: str = "text/plain; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass                       # the browser or the proxy gave up waiting: nothing to answer to

    def _host_ok(self, value: str) -> bool:
        parts = split_host(value)
        if parts is None:
            return False
        name, port = parts
        if name in self.server.allow_hosts:
            return True                # behind a proxy on this machine: any port, or none
        return name in LOOPBACK and port == str(self.server.server_address[1])

    def _origin_ok(self, origin: str) -> bool:
        try:
            name = urlsplit(origin).hostname or ""
        except ValueError:
            return False
        return name in ("127.0.0.1", "localhost", "::1") or name in self.server.allow_hosts

    def do_GET(self) -> None:
        # a page on the internet that points a name at 127.0.0.1 would arrive with its own Host: refuse it
        if not self._host_ok(self.headers.get("Host", "")):
            self._send(403, b"forbidden host\n")
            return
        route = self.path.split("?")[0]
        if route not in ("/", "/index.html", "/api/role", "/api/data"):
            self._send(404, b"not found\n")
            return
        # a page of another site must not make this one read transcripts: refuse before any work
        site = self.headers.get("Sec-Fetch-Site")
        origin = self.headers.get("Origin")
        # opening the page — typing the address, a link from the home page of the local proxy, from a chat or a
        # terminal — is a navigation to a document: the browser says so in headers a page cannot forge, whatever the
        # site it comes from; it reads nothing the site could take, and an update is rate-limited. Everything else
        # (an image, a fetch, a frame, a request of a script) must be of this very origin. Never for /api/*:
        # that is read by the page itself, same-origin, and by nobody's link.
        navigation = (not route.startswith("/api/") and self.headers.get("Sec-Fetch-Mode") == "navigate"
                      and self.headers.get("Sec-Fetch-Dest") == "document")
        if not navigation and ((site is not None and site not in ("same-origin", "none")) or (
                origin is not None and not self._origin_ok(origin))):
            why = "Sec-Fetch-Site=%s Mode=%s Dest=%s Origin=%s" % tuple(
                (self.headers.get(h) or "-")[:60] for h in ("Sec-Fetch-Site", "Sec-Fetch-Mode", "Sec-Fetch-Dest", "Origin"))
            self._send(403, ("forbidden origin (%s)\n" % why).encode("ascii", "replace"))
            return
        if route == "/api/role":
            self._api_role()
            return
        try:
            self._refresh()
            data = self._snapshot()
            annotate(data, self.server.refresh, bool(data["periods"]))
            if route == "/api/data":
                self._json(200, data)
                return
            html = render(data)
        except ValueError as e:
            self._send(500, ("bad time zone: %s\n" % e).encode())
            return
        except Exception:              # no details: they could carry a path
            self._send(500, b"internal error\n")
            return
        self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

    def log_message(self, *a) -> None:   # the default logs every request to stderr
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    tz_spec = None
    wait_for = UPDATE_WAIT
    snap_cache = None
    allow_hosts = frozenset()
    update_on_open = True
    update_every = UPDATE_EVERY
    _last_update = None

    def __init__(self, *a, **k) -> None:
        super().__init__(*a, **k)
        self.refresh = Refresher()
        self._due = threading.Lock()

    def should_update(self) -> bool:
        """Opening the page updates, but at most once per `update_every` seconds (the answer of the last one is reused)."""
        if not self.update_on_open:
            return False
        with self._due:
            now = time.monotonic()
            if self._last_update is not None and now - self._last_update < self.update_every:
                return False
            self._last_update = now
            return True


def make_server(port: int = DEFAULT_PORT, tz_spec: str | None = None, update_on_open: bool = True,
                update_every: float = UPDATE_EVERY, allow_hosts=None, wait_for: float = UPDATE_WAIT) -> Server:
    cfg = config.load().get("usage", {})
    usage.parse_tz(tz_spec if tz_spec is not None else (cfg.get("tz") or ""))  # fail early
    names = cfg.get("hosts") or []
    if not isinstance(names, list):
        raise ValueError("usage.hosts must be a list of names")
    hosts = normalize_hosts(list(names) + list(allow_hosts or []))
    srv = Server(("127.0.0.1", port), Handler)
    srv.tz_spec = tz_spec
    srv.allow_hosts = hosts
    srv.update_on_open = update_on_open
    srv.update_every = update_every
    srv.wait_for = wait_for
    return srv


def main(argv: list) -> int:
    port, tz, upd, hosts, i = DEFAULT_PORT, None, True, [], 0
    try:
        while i < len(argv):
            if argv[i] == "--port" and i + 1 < len(argv):
                port = int(argv[i + 1])
                i += 1
            elif argv[i] == "--tz" and i + 1 < len(argv):
                tz = argv[i + 1]
                i += 1
            elif argv[i] == "--allow-host" and i + 1 < len(argv):
                hosts.append(argv[i + 1])
                i += 1
            elif argv[i] == "--no-update":
                upd = False
            else:
                raise ValueError(argv[i])
            i += 1
        srv = make_server(port, tz, upd, allow_hosts=hosts)
    except ValueError as e:
        print("aia dashboard: %s\n\n%s" % (e, __doc__.strip()), file=sys.stderr)
        return 2
    except OSError as e:
        print("aia dashboard: cannot listen on 127.0.0.1:%d (%s)" % (port, e), file=sys.stderr)
        return 1
    print("dashboard: http://127.0.0.1:%d/  (Ctrl-C to stop)" % srv.server_address[1], flush=True)
    if upd and not check_schema(True) and srv.should_update():
        srv.refresh.start()            # at once, not at the first request: the first visitor finds the database ready
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Agent usage</title>
<style>
:root{--acc2:#d97706;--s3:#059669;--s4:#9333ea;--s5:#dc2626;--s6:#0891b2;--bg:#fafaf9;--fg:#1c1917;--mute:#78716c;--line:#e7e5e4;--card:#fff;--acc:#2563eb;--accbg:#dbeafe;--heat:37,99,235}
@media (prefers-color-scheme:dark){:root{--bg:#171717;--fg:#e7e5e4;--mute:#a8a29e;--line:#2e2e2e;--card:#1f1f1f;--acc:#60a5fa;--accbg:#1e3a5f;--heat:96,165,250}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,sans-serif}
main{max-width:1100px;margin:0 auto;padding:20px 16px 60px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:0 0 10px}
.sub{color:var(--mute);font-size:12px}
.bar{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin:12px 0 18px}
.seg button,.chip{font:inherit;border:1px solid var(--line);background:var(--card);color:var(--fg);padding:5px 12px;cursor:pointer}
.seg button:first-child{border-radius:6px 0 0 6px}.seg button:last-child{border-radius:0 6px 6px 0}
.seg button[aria-pressed=true]{background:var(--accbg);border-color:var(--acc);color:var(--acc)}
.chip{border-radius:14px;padding:2px 10px;font-size:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px;margin-bottom:16px}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media (max-width:800px){.grid{grid-template-columns:1fr}}
table{border-collapse:collapse;width:100%}th,td{padding:4px 8px;text-align:right;border-bottom:1px solid var(--line);white-space:nowrap}
th:first-child,td:first-child{text-align:left;max-width:260px;overflow:hidden;text-overflow:ellipsis}
tbody tr{cursor:pointer}tbody tr:hover{background:var(--accbg)}tr.sel{background:var(--accbg)}
.scroll{max-height:420px;overflow:auto}
.tight{max-height:none;overflow-x:auto}.tight table{font-size:12px}.tight th,.tight td{white-space:normal;padding:3px 6px;vertical-align:top}.tight th{font-weight:600}
.meter{display:inline-block;height:8px;background:var(--acc);border-radius:2px;vertical-align:middle;margin-right:6px;min-width:1px}
.row{display:grid;grid-template-columns:110px 1fr 120px;gap:8px;align-items:center;margin:5px 0}
.row .track{background:var(--line);height:12px;border-radius:3px;overflow:hidden}.row .fill{background:var(--acc);height:100%}
.row .n{text-align:right;color:var(--mute);font-size:12px}
svg text{fill:var(--mute);font-size:10px}
.note{color:#b91c1c;font-size:12px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:16px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.tile b{display:block;font-size:20px}.tile span{color:var(--mute);font-size:12px}
.back{font:inherit;border:1px solid var(--line);background:var(--card);color:var(--fg);padding:5px 12px;border-radius:6px;cursor:pointer}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--mute);margin-top:6px}
.sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:middle}
.feedbar{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:8px}
.feedbar select,.feedbar button{font:inherit;border:1px solid var(--line);background:var(--card);color:var(--fg);padding:3px 8px;border-radius:6px}
.cold{color:#b45309;font-weight:600}
#rolepage tbody tr{cursor:default}#rolepage tbody tr:hover{background:none}
</style></head><body><main>
<h1>Agent usage</h1>
<div class="sub" id="meta"></div>
<div class="bar"><span class="seg" id="seg"></span><span id="filter"></span></div>
<div class="note" id="note"></div>
<div id="home">
<div class="card"><h2>Roles</h2><div class="scroll"><table id="roles"><thead><tr>
<th>role</th><th>share of limit</th><th>wake-ups</th><th>&ge;1 h</th><th>cold rewrites</th><th>median idle</th></tr></thead><tbody></tbody></table></div>
<div class="sub">Click a row to open the page of that role. Share = <span id="wnote"></span> of all sessions in the period, sub-agents counted with their parent. These are estimated weights, not a bill; they can be changed in the config (usage.weights).
Wake-up = an answer after at least 5 minutes idle. Cold rewrite = the prompt cache written again after an idle hour or more, or at a session start.</div></div>
<div class="card"><h2>Wake-ups by hour and weekday <span class="sub" id="tzlabel"></span></h2><div id="heat"></div></div>
<div class="grid">
<div class="card"><h2>What woke the session</h2><div id="causes"></div></div>
<div class="card"><h2>Cold rewrites by idle length</h2><div id="cold"></div></div>
</div>
</div>
<div id="rolepage" hidden></div>
</main>
<script>
"use strict";
var DATA = __DATA__;
var state = {pollStart: 0, days: "14", role: null, offset: 0, cause: "", cold: false, wake: true, causes: [], seq: 0, timer: null, shown: null};
/*URLSTATE*/
var PERIODS = ["7","14","30"];
function parseHash(h){
  var s={role:null,days:"14",offset:0,cause:"",cold:false,wake:true};
  var m=/^#\/(role\/([^?]*))?(?:\?(.*))?$/.exec(h||"");
  if(!m)return s;
  if(m[1]!==undefined){try{var n=decodeURIComponent(m[2]);if(n&&Array.from(n).length<=200&&n.indexOf("\u0000")<0)s.role=n}catch(e){}}
  (m[3]||"").split("&").forEach(function(kv){
    var i=kv.indexOf("="),k=i<0?kv:kv.slice(0,i),v=i<0?"":kv.slice(i+1);
    try{v=decodeURIComponent(v)}catch(e){return}
    if(k==="days"&&PERIODS.indexOf(v)>=0)s.days=v;
    else if(k==="offset"&&/^[0-9]{1,9}$/.test(v))s.offset=parseInt(v,10);
    else if(k==="cause"&&/^[a-z0-9-]{1,40}$/.test(v))s.cause=v;
    else if(k==="cold")s.cold=v==="1";
    else if(k==="wake")s.wake=v!=="0"});
  if(s.role===null){s.offset=0;s.cause="";s.cold=false;s.wake=true}
  return s}
function buildHash(s){
  var q=["days="+s.days];
  if(s.role!==null){if(s.offset>0)q.push("offset="+s.offset);if(s.cause)q.push("cause="+encodeURIComponent(s.cause));
    if(s.cold)q.push("cold=1");if(!s.wake)q.push("wake=0")}
  return "#/"+(s.role!==null?"role/"+encodeURIComponent(s.role):"")+"?"+q.join("&")}
/*END-URLSTATE*/
function go(){var h=buildHash(state);if(location.hash===h)route();else location.hash=h}
var DAYS = ["Mon","Tue","Wed","Thu","Fri","Sat","Sun"];
function el(tag, props, kids){var e=document.createElement(tag);for(var k in (props||{}))e[k]=props[k];
  (kids||[]).forEach(function(c){e.appendChild(typeof c==="string"?document.createTextNode(c):c)});return e}
function svg(tag, attrs){var e=document.createElementNS("http://www.w3.org/2000/svg",tag);
  for(var k in (attrs||{}))e.setAttribute(k,attrs[k]);return e}
function dur(s){if(s==null)return "-";return s>=3600?(s/3600).toFixed(1)+" h":Math.round(s/60)+" min"}
function mil(n){return n>=1e6?(n/1e6).toFixed(1)+"M":n>=1e3?(n/1e3).toFixed(0)+"k":String(n)}
function cur(){return DATA.periods[state.days]}
function focus(){var p=cur();return {heat:p.total.heat,causes:p.total.causes,cold:p.total.cold,wakes:p.total.wakes}}
function segment(){
  var seg=document.getElementById("seg");seg.textContent="";
  PERIODS.forEach(function(d){
    var b=el("button",{type:"button",textContent:d+" days"});b.setAttribute("aria-pressed",String(d===state.days));
    b.onclick=function(){state.days=d;state.offset=0;go()};seg.appendChild(b)})}
var POLL_MAX=__POLLMAX__*1000;
function hhmm(t){var d=new Date(t*1000);return ("0"+d.getHours()).slice(-2)+":"+("0"+d.getMinutes()).slice(-2)}
function label(){
  var u=DATA.update||{};
  if(u.state==="updating")return "updating"+(u.total?" ("+u.done+" of "+u.total+" files)":"")+"…"+(u.updated?", data updated "+hhmm(u.updated):"");
  return u.updated?"data updated "+hhmm(u.updated):""}
function poll(){
  clearTimeout(state.timer);
  var u=DATA.update||{};
  if(state.role!==null||u.state!=="updating"){state.pollStart=0;return}
  if(!state.pollStart)state.pollStart=Date.now();
  if(Date.now()-state.pollStart>POLL_MAX)return;
  state.timer=setTimeout(function(){
    fetch("/api/data",{credentials:"same-origin",cache:"no-store"}).then(function(r){
      if(!r.ok)throw new Error("HTTP "+r.status);return r.json()}).then(function(d){
      if(state.role!==null)return;DATA=d;draw()}).catch(function(e){
      document.getElementById("note").textContent="request failed: "+e.message})},5000)}
function draw(){
  var p=cur();
  document.getElementById("note").textContent=DATA.note||"";
  if(!p){segment();document.getElementById("meta").textContent=DATA.rebuilding?"rebuilding the database":DATA.updating?label():"no data yet - run aia usage update";poll();return}
  document.getElementById("meta").textContent="last "+p.days+" days, zone "+p.tz+(label()?", "+label():"");poll();
  document.getElementById("tzlabel").textContent="("+p.tz+")";
  segment();
  var tb=document.querySelector("#roles tbody");tb.textContent="";
  var max=Math.max.apply(null,p.roles.map(function(r){return r.share_pct}).concat([1]));
  p.roles.forEach(function(r){
    var tr=el("tr",{});
    tr.appendChild(el("td",{title:r.role,textContent:r.role}));
    var m=el("span",{className:"meter"});m.style.width=(70*r.share_pct/max)+"px";
    tr.appendChild(el("td",{},[m,r.share_pct.toFixed(1)+" %"]));
    tr.appendChild(el("td",{textContent:String(r.wakes)}));
    tr.appendChild(el("td",{textContent:String(r.wakes_1h)}));
    tr.appendChild(el("td",{textContent:r.cold_n+" ("+r.cold_share_pct.toFixed(1)+" %)"}));
    tr.appendChild(el("td",{textContent:dur(r.median_idle)}));
    tr.onclick=function(){state.role=r.role;state.offset=0;state.cause="";state.cold=false;state.wake=true;go()};
    tb.appendChild(tr)});
  var w=p.weights;
  document.getElementById("wnote").textContent="weighted tokens (cache read x"+w.cr+", cache write 1 h x"+w.cw1h+", cache write 5 min x"+w.cw5m+", input x"+w.inp+", output x"+w.out+")";
  var fo=focus();heat(fo.heat);bars("causes",fo.causes,"wake-ups");coldBars(fo.cold)}
function heat(cells){
  var host=document.getElementById("heat");host.textContent="";
  var w=36,h=22,L=40,T=16,max=Math.max.apply(null,cells.concat([1]));
  var s=svg("svg",{viewBox:"0 0 "+(L+24*w)+" "+(T+7*h+4),width:"100%",role:"img","aria-label":"wake-ups by hour and weekday"});
  for(var x=0;x<24;x++){var t=svg("text",{x:L+x*w+w/2,y:11,"text-anchor":"middle"});t.textContent=String(x);s.appendChild(t)}
  for(var d=0;d<7;d++){var t2=svg("text",{x:L-6,y:T+d*h+h/2+3,"text-anchor":"end"});t2.textContent=DAYS[d];s.appendChild(t2);
    for(var x2=0;x2<24;x2++){var n=cells[d*24+x2];
      var r=svg("rect",{x:L+x2*w+1,y:T+d*h+1,width:w-2,height:h-2,rx:3,fill:"rgb(var(--heat))","fill-opacity":n?(0.12+0.88*n/max).toFixed(2):"0.05"});
      var tt=svg("title");tt.textContent=DAYS[d]+" "+x2+":00 - "+n+" wake-ups";r.appendChild(tt);s.appendChild(r)}}
  host.appendChild(s)}
function bars(id,obj,unit){
  var host=document.getElementById(id);host.textContent="";
  var keys=Object.keys(obj).sort(function(a,b){return obj[b]-obj[a]});
  var tot=keys.reduce(function(a,k){return a+obj[k]},0)||1;
  if(!keys.length)host.textContent="nothing in this period";
  keys.forEach(function(k){var fill=el("div",{className:"fill"});fill.style.width=(100*obj[k]/tot)+"%";
    host.appendChild(el("div",{className:"row"},[k,el("div",{className:"track"},[fill]),
      el("span",{className:"n",textContent:obj[k]+" ("+(100*obj[k]/tot).toFixed(0)+" %)"})]))})}
function coldBars(cold){
  var host=document.getElementById("cold");host.textContent="";
  var names={"1-6h":"idle 1-6 h","6-24h":"idle 6-24 h",">=24h":"idle 24 h+","new-session":"new session"};
  var tot=Object.keys(cold).reduce(function(a,k){return a+cold[k].cache_write},0);
  Object.keys(names).forEach(function(k){var v=cold[k]||{n:0,cache_write:0};
    var fill=el("div",{className:"fill"});fill.style.width=(tot?100*v.cache_write/tot:0)+"%";
    host.appendChild(el("div",{className:"row"},[names[k],el("div",{className:"track"},[fill]),
      el("span",{className:"n",textContent:v.n+" x, "+mil(v.cache_write)+" tok"})]))});
  host.appendChild(el("div",{className:"sub",textContent:"Bar = share of tokens written to the cache by cold rewrites."}))}
function tile(label,value){return el("div",{className:"tile"},[el("b",{textContent:value}),el("span",{textContent:label})])}
function card(title,kids){return el("div",{className:"card"},[el("h2",{textContent:title})].concat(kids))}
function table(head,rows){
  var th=el("tr",{});head.forEach(function(h){th.appendChild(el("th",{textContent:h}))});
  var tb=el("tbody",{});rows.forEach(function(r){var tr=el("tr",{});
    r.forEach(function(c){tr.appendChild(el("td",{textContent:String(c)}))});tb.appendChild(tr)});
  return el("div",{className:"scroll tight"},[el("table",{},[el("thead",{},[th]),tb])])}
var SERIES=["var(--acc)","var(--acc2)","var(--s3)","var(--s4)","var(--s5)","var(--s6)"];
function legend(items){return el("div",{className:"legend"},items.map(function(it){
  var sw=el("span",{className:"sw"});sw.style.background=it[1];return el("span",{},[sw,it[0]])}))}
function columns(items,label){
  var W=720,H=150,L=44,B=18,T=6,n=items.length||1,max=1;
  items.forEach(function(i){max=Math.max(max,i.a+i.b)});
  var s=svg("svg",{viewBox:"0 0 "+W+" "+(H+B+T),width:"100%",role:"img","aria-label":label});
  var bw=(W-L)/n;
  var ty=svg("text",{x:L-4,y:T+8,"text-anchor":"end"});ty.textContent=mil(Math.round(max));s.appendChild(ty);
  var t0=svg("text",{x:L-4,y:T+H,"text-anchor":"end"});t0.textContent="0";s.appendChild(t0);
  s.appendChild(svg("line",{x1:L,x2:W,y1:T+H,y2:T+H,stroke:"var(--line)"}));
  var every=Math.max(1,Math.ceil(n/12));
  items.forEach(function(it,k){
    var ha=H*it.a/max,hb=H*it.b/max,x=L+k*bw+1;
    var ra=svg("rect",{x:x,y:T+H-ha,width:Math.max(1,bw-2),height:ha,fill:"var(--acc)"});
    var tt=svg("title");tt.textContent=it.name+": "+mil(Math.round(it.a))+" + "+mil(Math.round(it.b))+" sub-agents, "+it.n+" answers";ra.appendChild(tt);s.appendChild(ra);
    if(hb>0){var rb=svg("rect",{x:x,y:T+H-ha-hb,width:Math.max(1,bw-2),height:hb,fill:"var(--acc2)"});
      var t2=svg("title");t2.textContent=tt.textContent;rb.appendChild(t2);s.appendChild(rb)}
    if(k%every===0){var tx=svg("text",{x:x+bw/2,y:T+H+12,"text-anchor":"middle"});tx.textContent=it.tick;s.appendChild(tx)}});
  return s}
function ctxChart(ctx,compacts,span){
  var W=720,H=170,L=44,B=18,T=6,t0=Infinity,t1=-Infinity,max=1;
  ctx.forEach(function(c){c.points.forEach(function(p){t0=Math.min(t0,p[0]);t1=Math.max(t1,p[0]);max=Math.max(max,p[1])})});
  if(!isFinite(t0))return el("div",{className:"sub",textContent:"nothing in this period"});
  if(t1===t0)t1=t0+1;
  var s=svg("svg",{viewBox:"0 0 "+W+" "+(H+B+T),width:"100%",role:"img","aria-label":"context size over each session"});
  var X=function(t){return L+(W-L-4)*(t-t0)/(t1-t0)},Y=function(v){return T+H-H*v/max};
  var ty=svg("text",{x:L-4,y:T+8,"text-anchor":"end"});ty.textContent=mil(max);s.appendChild(ty);
  s.appendChild(svg("line",{x1:L,x2:W,y1:T+H,y2:T+H,stroke:"var(--line)"}));
  [t0,t1].forEach(function(t,i){var tx=svg("text",{x:i?W-4:L,y:T+H+12,"text-anchor":i?"end":"start"});tx.textContent=span?span[i]:"";s.appendChild(tx)});
  compacts.forEach(function(c){if(c.t>=t0&&c.t<=t1){
    var ln=svg("line",{x1:X(c.t),x2:X(c.t),y1:T,y2:T+H,stroke:"var(--s5)","stroke-dasharray":"3 3","stroke-opacity":"0.6"});
    var tt=svg("title");tt.textContent="compact ("+(c.how||"?")+") "+c.at+": "+mil(c.before)+" to "+mil(c.after);ln.appendChild(tt);s.appendChild(ln)}});
  ctx.forEach(function(c,i){
    s.appendChild(svg("polyline",{points:c.points.map(function(p){return X(p[0]).toFixed(1)+","+Y(p[1]).toFixed(1)}).join(" "),
      fill:"none",stroke:SERIES[i%6],"stroke-width":"1.5"}))});
  return s}
function toks(t){return [mil(t.input),mil(t.output),mil(t.cache_read),mil(t.cache_write_1h),mil(t.cache_write_5m)]}
var TOKHEAD=["input","output","cache read","cache write 1 h","cache write 5 min"];
var TOKSHORT=["in","out","cache read","write 1h","write 5m"];
function roleBody(d){
  var host=document.getElementById("rolepage"),s=d.summary,tk=s.tokens;
  var tiles=el("div",{className:"tiles"},[tile("answers",String(s.requests)),tile("sessions",String(s.sessions)),
    tile("sub-agent answers",String(s.subagent_requests)),tile("weighted tokens (estimate)",mil(Math.round(s.eq+s.eq_subagents))),
    tile("of it by sub-agents",mil(Math.round(s.eq_subagents))),tile("compactions",String(d.compacts_total))]);
  host.appendChild(tiles);
  var days=d.daily.map(function(x){return {name:x.day,tick:x.day.slice(5),a:x.eq,b:x.eq_subagents,n:x.requests}});
  host.appendChild(card("Spend by day ("+d.tz+")",[columns(days,"weighted tokens by day"),legend([["the role's own answers","var(--acc)"],["its sub-agents","var(--acc2)"]])]));
  var hours=d.hourly.map(function(x){return {name:x.hour+":00",tick:String(x.hour),a:x.eq,b:x.eq_subagents,n:x.requests}});
  host.appendChild(card("Spend by hour of the day ("+d.tz+")",[columns(hours,"weighted tokens by hour of the day")]));
  var lg=d.context.map(function(c,i){var sw=el("span",{className:"sw"});sw.style.background=SERIES[i%6];return el("span",{},[sw,c.session])});
  host.appendChild(card("Context size over each session (newest "+d.context.length+" of "+d.sessions_total+"; dashed = compaction)",
    [ctxChart(d.context,d.compacts,d.context_span),el("div",{className:"legend"},lg)]));
  var g=el("div",{className:"grid"},[]);
  var cs=el("div",{className:"card"},[el("h2",{textContent:"What woke the session"}),el("div",{id:"rcauses"})]);
  var tl=el("div",{className:"card"},[el("h2",{textContent:"Tool calls by kind"}),el("div",{id:"rtools"})]);
  g.appendChild(cs);g.appendChild(tl);host.appendChild(g);
  bars("rcauses",d.causes,"wake-ups");
  cs.appendChild(el("div",{className:"sub",textContent:d.continuations+" more answers went on without a wake-up (after a tool result or a pause under 5 minutes)"}));
  var tobj={};d.tools.forEach(function(x){tobj[x.name]=x.calls});bars("rtools",tobj,"calls");
  host.appendChild(card("Tokens in the period",[table(TOKHEAD,[toks(tk)]),
    el("div",{className:"sub",textContent:"Models: "+(d.models.map(function(m){return m.model+" ("+m.requests+")"}).join(", ")||"-")})]));
  host.appendChild(card("Sessions ("+d.sessions.length+" of "+d.sessions_total+")",[table(["session","first","last","answers","max context","model"].concat(TOKSHORT).concat(["sub-agents (est.)"]),
    d.sessions.map(function(x){return [x.session,x.first_at,x.last_at,x.requests,mil(x.max_ctx),x.models.join(", ")].concat(toks(x.tokens)).concat([mil(Math.round(x.eq_subagents))])}))]));
  host.appendChild(card("Sub-agents ("+d.subagents.length+" of "+d.subagents_total+", the costliest first)",[table(["sub-agent","first","last","answers"].concat(TOKSHORT),
    d.subagents.map(function(x){return [x.agent,x.first_at,x.last_at,x.requests].concat(toks(x.tokens))}))]));
  host.appendChild(card("Compactions ("+d.compacts.length+" of "+d.compacts_total+")",[table(["time","session","how","context before","context after"],
    d.compacts.map(function(x){return [x.at,x.session,x.how||"-",mil(x.before),mil(x.after)]}))]));
  var fc=el("div",{className:"card"},[el("h2",{textContent:"Events"}),el("div",{className:"feedbar",id:"feedbar"}),el("div",{id:"feed"})]);
  host.appendChild(fc)}
function feedBar(d){
  var bar=document.getElementById("feedbar");bar.textContent="";
  var sel=el("select",{});sel.appendChild(el("option",{value:"",textContent:"any cause"}));
  var known=state.causes.slice();if(state.cause&&known.indexOf(state.cause)<0)known.push(state.cause);
  known.forEach(function(c){var o=el("option",{value:c,textContent:c});if(c===state.cause)o.selected=true;sel.appendChild(o)});
  sel.onchange=function(){state.cause=sel.value;state.offset=0;if(state.cause==="new-session"||state.cause==="tool-wait")state.wake=false;go()};
  var cold=el("input",{type:"checkbox",checked:state.cold});cold.onchange=function(){state.cold=cold.checked;state.offset=0;go()};
  var all=el("input",{type:"checkbox",checked:!state.wake});all.onchange=function(){state.wake=!all.checked;state.offset=0;go()};
  var f=d.feed,from=f.total?f.offset+1:0,to=f.offset+f.rows.length;
  var prev=el("button",{type:"button",textContent:"newer",disabled:f.offset<=0});prev.onclick=function(){state.offset=Math.max(0,f.offset-f.limit);go()};
  var next=el("button",{type:"button",textContent:"older",disabled:to>=f.total});next.onclick=function(){state.offset=f.offset+f.limit;go()};
  [sel,el("label",{},[cold," cold writes only"]),el("label",{},[all," all turns (not only wake-ups, idle 5 min or more)"]),prev,next,
    el("span",{className:"sub",textContent:from+"-"+to+" of "+f.total})].forEach(function(x){bar.appendChild(x)})}
function feedRows(d){
  var host=document.getElementById("feed");host.textContent="";
  var rows=d.feed.rows.map(function(r){var t=r.tokens;
    return [r.at,r.cause,r.idle==null?"-":dur(r.idle),r.cold||"-",r.model||"-",mil(r.ctx),mil(t.input),mil(t.output),mil(t.cache_read),mil(t.cache_write_1h),mil(t.cache_write_5m),r.session]});
  var tb=table(["time","cause","idle before","cold write","model","context"].concat(TOKSHORT).concat(["session"]),rows);
  tb.querySelectorAll("tbody tr").forEach(function(tr,i){if(d.feed.rows[i].cold)tr.children[3].className="cold"});
  host.appendChild(tb)}
function loadRole(full){
  var mine=++state.seq,page=document.getElementById("rolepage");
  clearTimeout(state.timer);
  var q="/api/role?name="+encodeURIComponent(state.role)+"&days="+state.days+"&offset="+state.offset+
    (state.cause?"&cause="+encodeURIComponent(state.cause):"")+(state.cold?"&cold=1":"")+(state.wake?"&wake=1":"")+(full?"":"&part=feed");
  var note=document.getElementById("note");
  fetch(q,{credentials:"same-origin",cache:"no-store"}).then(function(r){
    if(!r.ok)throw new Error("HTTP "+r.status);return r.json()}).then(function(d){
    if(mine!==state.seq)return;
    if(d.rebuilding||!d.feed){note.textContent=d.note||"no data yet";
      if(d.rebuilding||d.updating)state.timer=setTimeout(function(){if(state.role)loadRole(full)},5000);return}
    note.textContent="";
    if(full){page.textContent="";
      var head=el("div",{className:"bar"},[el("button",{type:"button",className:"back",textContent:"← all roles"}),
        el("h1",{textContent:d.role}),el("span",{className:"sub",textContent:"last "+d.days+" days, updated "+d.generated_at+(d.updating?", updating…":"")})]);
      head.firstChild.onclick=function(){state.role=null;go()};
      page.appendChild(head);roleBody(d);state.causes=Object.keys(d.causes).sort()}
    feedBar(d);feedRows(d);
    if(d.updating){if(!state.pollStart)state.pollStart=Date.now();
      if(Date.now()-state.pollStart<POLL_MAX)state.timer=setTimeout(function(){if(state.role)loadRole(false)},5000)}
    else state.pollStart=0}).catch(function(e){if(mine===state.seq)note.textContent="request failed: "+e.message})}
function route(){
  var n=parseHash(location.hash),prev=state.shown;
  ["role","days","offset","cause","cold","wake"].forEach(function(k){state[k]=n[k]});
  var home=document.getElementById("home"),page=document.getElementById("rolepage");
  state.seq++;clearTimeout(state.timer);document.getElementById("note").textContent="";
  if(state.role===null){state.shown=null;page.hidden=true;home.hidden=false;document.title="Agent usage";draw();return}
  home.hidden=true;page.hidden=false;document.title=state.role+" - agent usage";segment();
  if(prev&&prev.role===state.role&&prev.days===state.days&&document.getElementById("feed")){loadRole(false);return}
  state.shown={role:state.role,days:state.days};page.textContent="";
  document.getElementById("meta").textContent="role page";loadRole(true)}
window.addEventListener("hashchange",route);
route();
</script></body></html>
"""
