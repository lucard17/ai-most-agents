"""OpenCode V2 (`opencode2`) roles: entries of the ai-most wake list with `adapter = "opencode"`.

An `opencode` role is not a Claude session: no Claude transcript, no `claude agents --json` row. Its launch line is
the wake-list entry's args — `--cwd <dir>` (the directory the role runs in), `-m/--model <provider/model>`,
`--agent <id>` and the flags the TUI takes (`--auto`, `--standalone`, …). The engine reads `--cwd`, `-m` and `--agent`
out: the main TUI knows only `--session <id>` (the agent and model of a session are set when the session is created
through the API), and resumes the role's session id from the bridge session map with `opencode2 --session <id>` in
the role's directory. A role without a mapped session gets one created through the V2 service (`POST /api/session`
with title = role, agent, model, location and metadata `{"role": <role>}`) and written into the same map (a role
already mapped is never overwritten).

State comes from the V2 background service: the discovery file `<state>/opencode/service.json` (`url`, `password`;
Basic auth user `opencode`), `GET /api/session/active` (only `{type: "running"}`), `GET /api/session/{id}/permission`
and `/form` (a pending permission request or open question is `waiting`), `GET /api/session/{id}` (tokens, cost,
time), `GET /api/experimental/session/{id}/context/usage` (`window.measured`/`limit`, `compacted`,
`compactionCount`), `POST /api/session/{id}/compact` and `POST /api/session/{id}/prompt`. A service that does not
answer is `None`/`unknown`, never `idle` or `none`.

Sources: wake list `~/.config/aimost/wake.list` (env `AIA_OPENCODE_WAKE_LIST`, config `opencode.wake_list`), session
map `~/.local/state/aimost/adapters/opencode-sessions.json` (env `AIA_OPENCODE_SESSIONS`, `AIMOST_STATE_DIR`),
service file `<state>/opencode/service.json` (env `AIA_OPENCODE_SERVICE`), database `<data>/opencode/opencode.db`
(env `AIA_OPENCODE_DB`). Read-only on the service; nothing here raises for a missing source.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shlex
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import List, Optional, Tuple

from . import config, terminal

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
DEFAULT_COMMAND = "opencode2"
DEFAULT_WAKE_LIST = "~/.config/aimost/wake.list"
TAIL = 64 * 1024
TAIL_CAP = 1024 * 1024
# args read out of a wake-list entry for the engine (not passed to the TUI): `--cwd <dir>`, `-m/--model`, `--agent`
READ_VALUE = {"--cwd", "-m", "--model", "--agent"}


def wake_list_path(cfg: Optional[dict] = None) -> str:
    env = os.environ.get("AIA_OPENCODE_WAKE_LIST")
    if env:
        return os.path.expanduser(env)
    c = cfg if cfg is not None else config.load()
    raw = str((c.get("opencode") or {}).get("wake_list") or DEFAULT_WAKE_LIST)
    return config.expand(raw, c.get("_root") or os.getcwd())


def map_path(cfg: Optional[dict] = None) -> str:
    env = os.environ.get("AIA_OPENCODE_SESSIONS")
    if env:
        return os.path.expanduser(env)
    c = cfg if cfg is not None else config.load()
    raw = (c.get("opencode") or {}).get("sessions_map")
    if raw:
        return config.expand(str(raw), c.get("_root") or os.getcwd())
    base = os.environ.get("AIMOST_STATE_DIR")
    state = os.path.expanduser(base) if base else os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "aimost")
    return os.path.join(state, "adapters", "opencode-sessions.json")


def service_path(cfg: Optional[dict] = None) -> str:
    env = os.environ.get("AIA_OPENCODE_SERVICE")
    if env:
        return os.path.expanduser(env)
    c = cfg if cfg is not None else config.load()
    raw = str((c.get("opencode") or {}).get("service_json") or "")
    if raw:
        return config.expand(raw, c.get("_root") or os.getcwd())
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(state, "opencode", "service.json")


def db_path(cfg: Optional[dict] = None) -> str:
    env = os.environ.get("AIA_OPENCODE_DB")
    if env:
        return os.path.expanduser(env)
    c = cfg if cfg is not None else config.load()
    raw = str((c.get("opencode") or {}).get("db") or "")
    if raw:
        return config.expand(raw, c.get("_root") or os.getcwd())
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(data, "opencode", "opencode.db")


def command(cfg: Optional[dict] = None) -> str:
    env = os.environ.get("AIMOST_OPENCODE_BIN")
    if env:
        return env
    c = cfg if cfg is not None else config.load()
    return str((c.get("opencode") or {}).get("command") or DEFAULT_COMMAND)


# V2 database (read-only: tokens/cost/compactions for usage and stats) -----------------------------------------------

def db_connect(cfg: Optional[dict] = None) -> Optional[sqlite3.Connection]:
    """A read-only connection to the V2 database (`db_path`); None — no database or sqlite cannot open it. The
    service keeps the database in WAL mode: a read-only connection reads it (and the -wal file) as it is."""
    p = db_path(cfg)
    if not os.path.exists(p):
        return None
    try:
        return sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(p, safe="/"), uri=True, timeout=5.0)
    except sqlite3.Error:
        return None


def db_session(cfg: Optional[dict], sid: str) -> Optional[dict]:
    """The `session_v2` row of `sid` as a dict (None — no database, no row, error)."""
    con = db_connect(cfg)
    if con is None:
        return None
    try:
        con.row_factory = sqlite3.Row
        row = con.execute(
            "SELECT id,title,metadata,directory,agent,model,cost,tokens_input,tokens_output,tokens_reasoning,"
            "tokens_cache_read,tokens_cache_write,time_created,time_updated,idle_outcome FROM session_v2 "
            "WHERE id=?", (sid,)).fetchone()
        return dict(row) if row else None
    except sqlite3.Error:
        return None
    finally:
        con.close()


def db_messages(cfg: Optional[dict], sid: str, types=("assistant", "compaction")) -> Optional[list]:
    """`session_message` rows of `sid` of the given `types`, ordered by `seq`: [{id, type, seq, time_created, data}]
    with `data` parsed from its JSON (None — no database or error)."""
    con = db_connect(cfg)
    if con is None:
        return None
    try:
        con.row_factory = sqlite3.Row
        marks = ",".join("?" for _ in types)
        rows = con.execute(
            "SELECT id,type,seq,time_created,data FROM session_message WHERE session_id=? AND type IN (%s) "
            "ORDER BY seq" % marks, (sid,) + tuple(types)).fetchall()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["data"] = json.loads(d.get("data") or "null")
        except ValueError:
            d["data"] = None
        out.append(d)
    return out


def _split_args(args: List[str]) -> Tuple[str, str, str, List[str]]:
    """(cwd, model, agent, TUI flags) of an entry's args: `--cwd`, `-m/--model` and `--agent` are read out."""
    cwd = model = agent = ""
    tui: List[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        flag, val, has = a, None, False
        if a.startswith("--") and "=" in a:
            flag, val = a.split("=", 1)
            has = True
        if flag in READ_VALUE:
            if not has:
                if i + 1 >= len(args):
                    i += 1
                    continue
                val, i = args[i + 1], i + 2
            else:
                i += 1
            if flag == "--cwd":
                cwd = val or ""
            elif flag in ("-m", "--model"):
                model = val or ""
            else:
                agent = val or ""
            continue
        tui.append(a)
        i += 1
    return cwd, model, agent, tui


def roles(cfg: Optional[dict] = None) -> dict:
    """{role: {"cwd", "model", "agent", "args", "tui", "relaunch"}} for the wake-list entries with
    `adapter = "opencode"` ({} — unreadable)."""
    try:
        import tomllib
        with open(wake_list_path(cfg), "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError, ImportError):
        return {}
    entries = data.get("entry") if isinstance(data, dict) else None
    out = {}
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict) or e.get("adapter") != "opencode":
            continue
        name = e.get("name")
        if not isinstance(name, str) or not NAME.match(name):
            continue
        raw = e.get("args")
        args = [str(a) for a in raw if isinstance(a, (str, int, float))] if isinstance(raw, list) else []
        cwd, model, agent, tui = _split_args(args)
        out.setdefault(name, {"cwd": cwd, "model": model, "agent": agent, "args": args, "tui": tui,
                              "relaunch": str(e.get("relaunch") or "")})
    return out


def role(cfg: Optional[dict], name: str) -> Optional[dict]:
    return roles(cfg).get(name)


def session_map(path: Optional[str] = None) -> dict:
    """{role: session id} written by the bridge (and by this engine when it creates a role's session)."""
    try:
        with open(path or map_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if isinstance(k, str) and isinstance(v, str) and v} if isinstance(d, dict) else {}


def session_id(name: str, path: Optional[str] = None) -> Optional[str]:
    return session_map(path).get(name) or None


def role_of_session(sid: str, path: Optional[str] = None) -> str:
    """The opencode role mapped to session id `sid` ("" — none)."""
    if not sid:
        return ""
    for r, s in session_map(path).items():
        if s == sid:
            return r
    return ""


def note_session(name: str, sid: str, path: Optional[str] = None) -> Optional[str]:
    """Write `name -> sid` into the bridge session map unless the role is already mapped (first wins) or another
    role owns `sid`. Returns the id mapped for `name` afterwards (None — not written, file unreadable)."""
    p = path or map_path()
    cur = session_map(p)
    if cur.get(name):
        return cur[name]
    if any(v == sid for v in cur.values()):
        return None
    new = dict(cur)
    new[name] = sid
    try:
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        tmp = "%s.tmp-%d" % (p, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(new, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)
    except OSError:
        return None
    return sid


def calling_role(cfg: Optional[dict] = None) -> str:
    """The role of an OpenCode shell: the wake-list opencode entry whose `--cwd` is the cwd or the nearest directory
    above it (V2's shared service does not pass a role variable into its shells; "" — no role owns the directory)."""
    try:
        cwd = os.path.realpath(os.getcwd())
    except OSError:
        return ""
    best, found = "", ""
    for name, e in roles(cfg).items():
        d = e.get("cwd") or ""
        if not d:
            continue
        d = os.path.realpath(os.path.expanduser(d))
        if (cwd == d or cwd.startswith(d.rstrip(os.sep) + os.sep)) and len(d) > len(best):
            best, found = d, name
    return found


def calling_session_id(cfg: Optional[dict] = None) -> str:
    """The session id of the calling session for aia commands: `CLAUDE_CODE_SESSION_ID`, or in an OpenCode role
    shell the session mapped to the role of the cwd ("" — neither)."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if sid:
        return sid
    r = calling_role(cfg)
    return (session_id(r) or "") if r else ""


def parse_model(model: str) -> Optional[dict]:
    """`provider/model[#variant]` -> the V2 Model.Ref `{id, providerID, variant?}` (None — not a provider/model)."""
    m = (model or "").strip()
    if "/" not in m:
        return None
    prov, rest = m.split("/", 1)
    variant = ""
    if "#" in rest:
        rest, variant = rest.split("#", 1)
    if not prov or not rest:
        return None
    ref = {"id": rest, "providerID": prov}
    if variant:
        ref["variant"] = variant
    return ref


def launch_argv(cfg: Optional[dict], name: str, entry: Optional[dict] = None, extra=()) -> List[str]:
    """`opencode2 [--session <id>] <TUI flags> <extra>`: the TUI in the role's directory resuming its mapped session.
    Model and agent are not TUI flags: they are set when the session is created through the API."""
    entry = entry if entry is not None else (role(cfg, name) or {})
    argv = [command(cfg)]
    sid = session_id(name)
    if sid:
        argv += ["--session", sid]
    return argv + list(entry.get("tui") or []) + list(extra or ())


def _command_names(cmd: str) -> set:
    """Names tmux may report for a pane running `cmd` (the command itself, its real target, the npm binary name)."""
    out = {os.path.basename(cmd), cmd}
    try:
        out.add(os.path.basename(os.path.realpath(cmd)))
    except OSError:
        pass
    if os.path.basename(cmd).startswith("opencode"):
        out.add("opencode.exe")
    return out


def windows(cfg: dict, name: str) -> List[dict]:
    """Live tmux windows named `name` whose pane runs opencode: [{tsession, wid, pid}] (browser views skipped)."""
    adapter = terminal.get("tmux", cfg)
    cmds = _command_names(command(cfg))
    out = adapter.run(["list-windows", "-a", "-F",
                       "#{session_name}\t#{window_id}\t#{window_name}\t#{pane_pid}\t#{pane_current_command}"]) or ""
    out_list = []
    for ln in out.splitlines():
        p = (ln.split("\t") + ["", "", "", "", ""])[:5]
        if p[0].startswith("view-") or p[2] != name or p[4] not in cmds:
            continue
        try:
            pid = int(p[3])
        except ValueError:
            pid = 0
        out_list.append({"tsession": p[0], "wid": p[1], "pid": pid})
    return out_list


def open_tab(cfg: dict, name: str, argv: List[str], wd: str) -> Tuple[Optional[str], str]:
    """(error, tmux target): a new window named `name` in the role's tmux session, in `wd`, running `argv`."""
    from . import tab
    adapter = tab.pick_adapter(cfg)
    target = tab.mux_session(cfg, name)
    cmd = "cd %s && exec %s" % (shlex.quote(wd), shlex.join([str(a) for a in argv]))
    err = adapter.open_tab(target, name, wd, cmd)
    return (err or None), target


def wait_live(cfg: dict, name: str, timeout: float) -> Optional[str]:
    """Wait for the role's window to appear; None — there, else the message for the person."""
    end = time.time() + timeout
    while True:
        if windows(cfg, name):
            return None
        if time.time() >= end:
            return ("opencode did not appear in a tmux window within %d s — look at the tab (launch error? the "
                    "service did not start?)" % timeout)
        time.sleep(min(1.0, max(timeout, 0.02)))


# V2 background service ------------------------------------------------------------------------------------------------

def service(cfg: Optional[dict] = None) -> Optional[dict]:
    """{url, password} from the service discovery file; None — absent/unreadable or missing fields."""
    try:
        with open(service_path(cfg), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    url, pw = d.get("url"), d.get("password")
    if not isinstance(url, str) or not url or not isinstance(pw, str) or not pw:
        return None
    return {"url": url.rstrip("/"), "password": pw}


def ensure_service(cfg: Optional[dict] = None, timeout: float = 25.0) -> Optional[dict]:
    """The service discovery: the existing one, or start the background service (`<command> service start`) and wait
    for its discovery file. None — still no service."""
    svc = service(cfg)
    if svc:
        return svc
    import subprocess
    try:
        subprocess.run([command(cfg), "service", "start"], capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        pass
    end = time.time() + min(timeout, 15.0)
    while True:
        svc = service(cfg)
        if svc:
            return svc
        if time.time() >= end:
            return None
        time.sleep(0.2)


def api(cfg: Optional[dict], method: str, path: str, body=None, timeout: float = 5.0,
        svc: Optional[dict] = None) -> Tuple[int, object]:
    """(HTTP status, decoded JSON); (0, None) — the service is not reachable or the reply is not JSON."""
    svc = svc if svc is not None else service(cfg)
    if not svc:
        return 0, None
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(svc["url"] + path, data=data, method=method)
    tok = base64.b64encode(("opencode:" + svc["password"]).encode("utf-8")).decode("ascii")
    req.add_header("Authorization", "Basic " + tok)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            raw = e.read()
        except Exception:
            raw = b""
        finally:
            e.close()
    except (OSError, urllib.error.URLError, ValueError):
        return 0, None
    try:
        val = json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        val = None
    return status, val


def _data(val):
    """The `data` of a V2 envelope, or the value itself when there is no envelope."""
    if isinstance(val, dict) and "data" in val:
        return val.get("data")
    return val


def _ok(status: int) -> bool:
    return 200 <= status < 300


def _q(sid: str) -> str:
    return urllib.parse.quote(sid, safe="")


def active(cfg: Optional[dict]) -> Optional[set]:
    """Session ids with a running turn (`GET /api/session/active`); None — the service is not reachable."""
    st, val = api(cfg, "GET", "/api/session/active")
    if not _ok(st) or not isinstance(val, dict):
        return None
    d = _data(val)
    return {k for k in d} if isinstance(d, dict) else None


def session_info(cfg: Optional[dict], sid: str) -> Optional[dict]:
    """`GET /api/session/{id}` (tokens, cost, time, title, metadata, agent, model); None — no answer / not found."""
    st, val = api(cfg, "GET", "/api/session/" + _q(sid))
    if not _ok(st):
        return None
    d = _data(val)
    return d if isinstance(d, dict) else None


def session_permission(cfg: Optional[dict], sid: str) -> Optional[list]:
    """Pending permission requests of the session; None — the service did not answer."""
    st, val = api(cfg, "GET", "/api/session/%s/permission" % _q(sid))
    if not _ok(st):
        return None
    d = _data(val)
    return d if isinstance(d, list) else None


def session_forms(cfg: Optional[dict], sid: str) -> Optional[list]:
    """Open forms (questions to the person) of the session; None — the service did not answer."""
    st, val = api(cfg, "GET", "/api/session/%s/form" % _q(sid))
    if not _ok(st):
        return None
    d = _data(val)
    return d if isinstance(d, list) else None


def session_usage(cfg: Optional[dict], sid: str) -> Optional[dict]:
    """`GET /api/experimental/session/{id}/context/usage` (window.measured/limit, compacted, compactionCount…)."""
    st, val = api(cfg, "GET", "/api/experimental/session/%s/context/usage" % _q(sid))
    if not _ok(st):
        return None
    d = _data(val)
    return d if isinstance(d, dict) else None


def session_create(cfg: Optional[dict], title: str, cwd: str, agent: str = "", model: str = "",
                   metadata: Optional[dict] = None) -> Optional[str]:
    """Create a session through the API (`title`, `agent`, `model`, `location`, `metadata` incl. role) -> its id.
    None — the service did not answer or refused (e.g. a model string without provider/model, unknown agent)."""
    body = {"title": title, "location": {"directory": os.path.abspath(cwd)},
            "metadata": dict(metadata or {}, role=title)}
    if agent:
        body["agent"] = agent
    if model:
        ref = parse_model(model)
        if not ref:
            return None
        body["model"] = ref
    st, val = api(cfg, "POST", "/api/session", body)
    if not _ok(st):
        return None
    d = _data(val)
    sid = d.get("id") if isinstance(d, dict) else None
    return sid if isinstance(sid, str) and sid else None


def session_set_agent(cfg: Optional[dict], sid: str, agent: str) -> bool:
    if not agent:
        return False
    st, _ = api(cfg, "POST", "/api/session/%s/agent" % _q(sid), {"agent": agent})
    return _ok(st)


def session_set_model(cfg: Optional[dict], sid: str, model: str) -> bool:
    ref = parse_model(model)
    if not ref:
        return False
    st, _ = api(cfg, "POST", "/api/session/%s/model" % _q(sid), {"model": ref})
    return _ok(st)


def session_prompt(cfg: Optional[dict], sid: str, text: str, delivery: str = "queue",
                   metadata: Optional[dict] = None, resume: Optional[bool] = None) -> Tuple[int, object]:
    body = {"text": text, "delivery": delivery}
    if metadata is not None:
        body["metadata"] = metadata
    if resume is not None:
        body["resume"] = resume
    return api(cfg, "POST", "/api/session/%s/prompt" % _q(sid), body)


def session_compact(cfg: Optional[dict], sid: str, delivery: str = "queue") -> Tuple[int, object]:
    return api(cfg, "POST", "/api/session/%s/compact" % _q(sid), {"delivery": delivery})


def skill_prompt(cfg: Optional[dict], sid: str, skill: str, text: str = "",
                 source: str = "wake") -> Tuple[int, object]:
    """Send a skill (attached as `skills: [{id}]`) with the prompt text `text` to the session through the prompt API."""
    body = {"text": text or skill, "delivery": "queue", "skills": [{"id": skill}], "metadata": {"source": source}}
    return api(cfg, "POST", "/api/session/%s/prompt" % _q(sid), body)


def wake_prompt(cfg: Optional[dict], sid: str, focus: str, skill: str = "wake-up") -> Tuple[int, object]:
    """Send the wake-up skill with the brief `focus` to the session through the prompt API (`skills` attachment)."""
    return skill_prompt(cfg, sid, skill, focus or skill)


def permission_reply(cfg: Optional[dict], sid: str, request_id: str, decision: str = "once") -> bool:
    st, _ = api(cfg, "POST", "/api/session/%s/permission/%s/reply" % (_q(sid), _q(request_id)),
                {"decision": decision})
    return _ok(st)


def status(cfg: Optional[dict], name: str) -> Tuple[str, str]:
    """("idle"|"busy"|"waiting"|"unknown", why): the V2 service's view of the role's mapped session.
    `waiting` — a pending permission request or open form; `busy` — the session is in `active` (a turn is running);
    `idle` — the session exists and is neither; `unknown` — no mapped id, the service is down or the session is gone."""
    sid = session_id(name)
    if not sid:
        return "unknown", "opencode: no session id mapped for this role"
    if not service(cfg):
        return "unknown", "opencode: service discovery file is missing or unreadable (%s)" % service_path(cfg)
    st, val = api(cfg, "GET", "/api/session/" + _q(sid))
    if st == 0:
        return "unknown", "opencode: service did not answer"
    if st == 404:
        return "unknown", "opencode: session %s is not in the service" % sid[:14]
    if not _ok(st) or not isinstance(_data(val), dict):
        return "unknown", "opencode: unexpected reply from the service (%s)" % st
    perms = session_permission(cfg, sid)
    if perms:
        p = perms[0] if isinstance(perms[0], dict) else {}
        what = " ".join([str(p.get("action") or "")] + [str(r) for r in (p.get("resources") or [])]).strip()
        return "waiting", "opencode: waiting for permission (%s)" % (what or "request")
    forms = session_forms(cfg, sid)
    if forms:
        return "waiting", "opencode: waiting for an answer to a question"
    act = active(cfg)
    if act is None:
        return "unknown", "opencode: service did not answer (active)"
    if sid in act:
        return "busy", "opencode: turn in progress"
    return "idle", "opencode: idle"
