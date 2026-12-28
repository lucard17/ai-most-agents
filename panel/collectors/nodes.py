"""Remote nodes (read-only): the panel polls `aia node tree --json` on another machine through a command from the user's config.

Config (`~/.config/ai-most-agents/config.json`, or `$AIA_CONFIG_HOME/config.json`):
    "nodes": {"<name>": {"cmd": ["ssh", "-o", "BatchMode=yes", "<host>", "aia", "node", "tree", "--json"], "interval": 15}}
`cmd` is an argument list run without a shell, stdin closed; the panel adds nothing to it. A hard timeout and an output
cap bound every poll. Polling runs in the background (one thread per node); /api/tree only reads the last answer, so a
dead node never blocks the page. A bad answer, a failed command or a timeout make the node "unavailable"; the rest lives on.

Optional, per node, only when the operator writes them (without them the node stays read-only):
    "attach": ["ssh", "-t", "<host>", "docker", "exec", "-it", "<container>", "tmux", "attach", "-t", "agents:{window}"]
    "actions": {"restart": ["ssh", "<host>", "docker", "restart", "<container>"], "close": ["ssh", "<host>", "docker", "exec", "<container>", "tmux", "kill-window", "-t", "{window}"]}
    "doc": ["ssh", "-o", "BatchMode=yes", "<host>", "docker", "exec", "<container>", "aia", "node", "read", "{path}"]
`attach` (a live terminal), `actions` (`restart`, `close`) and `doc` (a text document of that node for the file viewer) are argument
lists like `cmd`: no shell. `attach`/`actions` substitute only `{agent}` (the agent's name on the node) and `{window}` (its tmux
window id from the node's own answer); `doc` substitutes only `{path}` (an absolute path, validated), and the command prints the
same JSON as `/api/doc`. The panel invents no command of its own.
"""
import json, os, re, select, subprocess, threading, time

from . import status as sts

NAME = re.compile(r"^[A-Za-z0-9._-]{1,40}\Z")
AGENT = re.compile(r"^[A-Za-z0-9._-]{1,60}\Z")
MARKS = {"\U0001F528", "✋", "\U0001F4A4", "⏳"}
MAX_ITEMS = 200
MAX_BYTES = 512 * 1024
DEFAULT_INTERVAL, MIN_INTERVAL, MAX_INTERVAL = 15, 5, 3600
DEFAULT_TIMEOUT, MAX_TIMEOUT = 10, 30
STALE_AFTER = 3          # intervals
WINDOW = re.compile(r"^@[0-9]{1,9}\Z")
PLACEHOLDERS = {"{agent}", "{window}"}
DOC_PATH = re.compile(r"^/[^\x00-\x1f\x7f]{1,999}\Z")
REMOTE_ACTIONS = ("restart", "close")


def config_path():
    home = os.environ.get("AIA_CONFIG_HOME") or os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "ai-most-agents")
    return os.path.join(home, "config.json")


def _num(v, lo, hi, default):
    return min(max(v, lo), hi) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


def _argv(v, placeholders=PLACEHOLDERS):
    """A valid argument list (no shell) whose only `{...}` are the allowed placeholders, else None."""
    if not isinstance(v, list) or not 0 < len(v) <= 40 or any(not isinstance(a, str) or not a or len(a) > 500 or "\0" in a for a in v):
        return None
    if any(set(re.findall(r"\{[^{}]*\}", a)) - placeholders or a.count("{") != a.count("}") for a in v):
        return None
    return v


def load_config(path=None):
    """-> {name: {"cmd": [...], "interval": s, "timeout": s, "attach": [...]|None, "actions": {restart|close: [...]}}}; entries that are not valid are dropped
    (a bad `attach` or action is dropped alone: the node stays, with less). Missing file — {}."""
    try:
        with open(path or config_path(), encoding="utf-8") as f:
            raw = (json.load(f) or {}).get("nodes")
    except (OSError, ValueError, AttributeError):
        return {}
    out = {}
    for name, spec in (raw.items() if isinstance(raw, dict) else ()):
        cmd = spec.get("cmd") if isinstance(spec, dict) else None
        if not NAME.match(str(name)) or not isinstance(cmd, list) or not 0 < len(cmd) <= 40 \
                or any(not isinstance(a, str) or not a or len(a) > 500 or "\0" in a for a in cmd):
            continue
        interval = _num(spec.get("interval"), MIN_INTERVAL, MAX_INTERVAL, DEFAULT_INTERVAL)
        acts = spec.get("actions") if isinstance(spec.get("actions"), dict) else {}
        out[name] = {"cmd": cmd, "interval": interval, "timeout": _num(spec.get("timeout"), 2, MAX_TIMEOUT, min(DEFAULT_TIMEOUT, interval)),
                     "attach": _argv(spec.get("attach")), "actions": {k: _argv(acts[k]) for k in REMOTE_ACTIONS if _argv(acts.get(k))},
                     "doc": _argv(spec.get("doc"), {"{path}"})}
    return out


def expand(template, agent, window=""):
    """The argv of a node command for one agent: `{agent}` / `{window}` replaced inside the arguments (never through a shell).
    ValueError when the name or window id is not valid or the template needs a window the node did not report."""
    if not isinstance(agent, str) or not AGENT.match(agent):
        raise ValueError("bad agent name")
    uses_window = any("{window}" in a for a in template)
    if uses_window and not (isinstance(window, str) and WINDOW.match(window)):
        raise ValueError("the node did not report a window for this agent")
    return [a.replace("{agent}", agent).replace("{window}", window if uses_window else "") for a in template]


def expand_doc(template, path):
    """The argv of a node's `doc` command for one absolute file path: only `{path}` is substituted (never through a shell).
    ValueError when the path is not an absolute printable path or the template has other placeholders."""
    if not isinstance(template, list) or not any("{path}" in a for a in template):
        raise ValueError("the doc command has no {path}")
    if any("{agent}" in a or "{window}" in a for a in template):
        raise ValueError("the doc command has a foreign placeholder")
    if not isinstance(path, str) or not DOC_PATH.match(path) or ".." in path.split("/"):
        raise ValueError("bad path")
    return [a.replace("{path}", path) for a in template]


def _run(cmd, timeout, limit=MAX_BYTES):
    """stdout of the command (bytes). Raises RuntimeError on a failed start, nonzero exit, timeout or output over `limit`."""
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError:
        raise RuntimeError("command did not start")
    end, buf = time.monotonic() + timeout, b""
    try:
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise RuntimeError("timeout")
            if select.select([p.stdout], [], [], min(left, 0.5))[0]:
                chunk = os.read(p.stdout.fileno(), 65536)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > limit:
                    raise RuntimeError("output too large")
        p.wait(timeout=max(0.1, end - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise RuntimeError("timeout")
    finally:
        if p.poll() is None:
            try:
                os.killpg(p.pid, 9)
            except OSError:
                p.kill()
            p.wait()
        p.stdout.close()
    if p.returncode != 0:
        raise RuntimeError("exit code %s" % p.returncode)
    return buf


def _str(v, n):
    return v[:n] if isinstance(v, str) else ""


def _int(v, lo, hi):
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi else None


def parse(data):
    """JSON bytes from a node -> list of clean items. Raises ValueError for anything that is not the expected shape."""
    j = json.loads(data.decode("utf-8", "replace"))
    if not isinstance(j, dict) or not isinstance(j.get("items"), list):
        raise ValueError("no items")
    items, seen = [], set()
    for r in j["items"][:MAX_ITEMS]:
        if not isinstance(r, dict) or not isinstance(r.get("name"), str) or not AGENT.match(r["name"]) or r["name"] in seen:
            continue
        seen.add(r["name"])
        mark = r.get("mark") if r.get("mark") in MARKS else ""
        items.append({"name": r["name"], "mark": mark, "status": sts.from_node(r.get("status")), "model": _str(r.get("model"), 24),
                      "ctx": _int(r.get("ctx"), 0, 999), "idle": _int(r.get("idle"), 0, 10**9), "unread": _int(r.get("unread"), 0, 10**6) or 0,
                      "cwd": _str(r.get("cwd"), 200), "window": r["window"] if isinstance(r.get("window"), str) and WINDOW.match(r["window"]) else "", "launcher": _str(r.get("launcher"), 40)})
    return items


START_GAP = 0.3     # s between the first polls of the nodes
WATCH_EVERY = 5     # s between looks at the config file


class Poller:
    """Last answer of every configured node. `poll_once` is one synchronous poll (tests); `start` runs a thread per node.
    With `path` the config file is watched: a node added, changed or removed there takes effect without a restart."""

    def __init__(self, nodes, clock=time.time, path=None):
        self.nodes, self.clock, self.lock = nodes, clock, threading.Lock()
        self.state = {n: self._fresh() for n in nodes}
        self.path, self.stamp = path, self._stamp(path)

    @staticmethod
    def _fresh():
        return {"ok": False, "error": "not polled yet", "ts": None, "items": []}

    @staticmethod
    def _stamp(path):
        try:
            st = os.stat(path) if path else None
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size, st.st_ino) if st else None

    def reload(self):
        """Take the config file again if it changed; -> names whose polling has to start. A missing or half-written file changes nothing."""
        stamp = self._stamp(self.path)
        if stamp is None or stamp == self.stamp:
            return []
        try:
            with open(self.path, encoding="utf-8") as f:
                if not isinstance(json.load(f), dict):
                    return []
        except (OSError, ValueError):
            return []
        new = load_config(self.path)
        with self.lock:
            old, self.stamp = self.nodes, stamp
            begin = [n for n in new if new[n] != old.get(n)]
            # an unchanged node keeps its spec object: its thread runs on while `nodes[name]` is that object
            self.nodes = {n: new[n] if n in begin else old[n] for n in new}
            self.state = {n: self.state.get(n) or self._fresh() for n in new}
        return begin

    def poll_once(self, name):
        spec = self.nodes.get(name)
        if spec is None:
            return
        try:
            items = parse(_run(spec["cmd"], spec["timeout"]))
            res = {"ok": True, "error": "", "ts": self.clock(), "items": items}
        except Exception as e:                     # any failure (and a poll never takes the thread down): unavailable
            msg = str(e)[:80] if isinstance(e, (RuntimeError, ValueError)) else type(e).__name__
            with self.lock:                        # the last good answer stays (marked stale by its age); none yet — no items
                old = self.state.get(name) or self._fresh()
                res = {"ok": False, "error": msg, "ts": old["ts"], "items": old["items"]}
        with self.lock:
            if self.nodes.get(name) is spec:       # removed or changed meanwhile: not this answer
                self.state[name] = res

    def start(self):
        self._begin(self.nodes)
        if self.path:
            threading.Thread(target=self._watch, daemon=True).start()

    def _begin(self, names):
        # one after another: many nodes on one host would open their ssh at the same moment and sshd (MaxStartups) drops a part of them
        for i, name in enumerate(names):
            threading.Thread(target=self._loop, args=(name, self.nodes[name], i * START_GAP), daemon=True).start()

    def _watch(self):
        while True:
            time.sleep(WATCH_EVERY)
            try:
                self._begin(self.reload())
            except Exception:                      # the watch never dies; the next pass tries again
                pass

    def _loop(self, name, spec, delay=0):
        time.sleep(delay)
        while self.nodes.get(name) is spec:
            self.poll_once(name)
            time.sleep(spec["interval"])

    def snapshot(self):
        """[{name, ok, stale, error, age, items}] in name order; stale = the last SUCCESSFUL answer is older than 3 intervals (a failed poll keeps it)."""
        now, out = self.clock(), []
        with self.lock:
            for name in sorted(self.nodes):
                s = self.state[name]
                age = int(now - s["ts"]) if s["ts"] else None
                out.append({"name": name, "ok": s["ok"], "error": s["error"], "age": age,
                            "stale": bool(age is not None and age > STALE_AFTER * self.nodes[name]["interval"]), "items": list(s["items"]),
                            "term": bool(self.nodes[name].get("attach")), "ops": sorted(self.nodes[name].get("actions") or {})})
        return out


def merge(snapshot, taken):
    """Remote cards for the tree and node statuses. A remote agent is ALWAYS `name@node` (no clash with a local agent or another node's);
    `taken` — names already used locally (a card never replaces one). A node whose last poll failed keeps its last good cards (`down`)."""
    items, nodes, used = [], [], set(taken)
    for s in snapshot:
        nodes.append({"name": s["name"], "ok": s["ok"], "stale": s["stale"], "error": s["error"], "age": s["age"], "count": len(s["items"])})
        for r in s["items"]:
            name = "%s@%s" % (r["name"], s["name"])
            if name in used:
                continue
            used.add(name)
            it = dict(r)
            it.update(name=name, remote_name=r["name"], node=s["name"], remote=True, stale=s["stale"], down=not s["ok"], live=True, mux="node:" + s["name"], kind="node",
                      term=bool(s.get("term")), ops=list(s.get("ops") or []))
            items.append(it)
    return items, nodes
