"""aia tasks — a session's open obligations: the ai-plan stages of its agent, hanging items and the home anchor.

  aia tasks show [<name>] [--json]   the obligations of a session (the calling one by default) with the facts to check
  aia tasks once [--dry-run]         one pass of the dispatcher step (`aia dispatch once`): deliver a changed digest

Config `tasks.sessions.<name>` switches a session on: {"plan": "<aiplan plan>", "agent": "<agent name>", "env_file":
"<aiplan env file>"} — `agent` defaults to the session name, `env_file` to `~/.config/aiplan/env`; `tasks.timeout` (15 s)
is one request's limit. The dispatcher's `tasks` step runs every 5 minutes independently of the idle-compaction
thresholds and reads, for each switched-on live session:
  * `GET /api/plans/<plan>/rows` of the ai-plan server named by the env file (PLAN_URL, PLAN_TOKEN, PLAN_PUBLIC_URL) —
    stages not done whose `agent` is the session's agent;
  * `GET /api/hanging?agent=<agent>` — the agent's own rows (overdue, stale, waits, pilots); nobody's stages and other
    agents' rows are left out;
  * the home anchor: `focus.md` (the brief) and the head of `context.md` — a control date is a line
    `Проверить: YYYY-MM-DD HH:MM — what` (also `Check:`; DD.MM without a year is this year, or the next one when long
    past).
The digest is a message with a signature (sha1 of the open stages, the hanging rows and the control dates with their
phase). It is delivered — the same channel as the idle remind: the ai-most inbox, else the harness's prompt API or the
pane — only when the signature changed and the session is free; a busy session gets it at the next free pass, once.
A control date turns from `wait` to `due` when its time comes: the phase is in the signature, so «пора проверить»
gives one signal by itself, and the overdue wording is fixed (no growing counter that would re-sign every pass). A
closed stage leaves the digest; nothing open, nothing hanging, no control date — the state is dropped and nothing is
sent. A server that does not answer — or is not configured — is not an empty list: its error is a digest of its own,
delivered and logged once until the server answers again. State: `{data}/tasks/<session>.json` (`sig` delivered,
`logged`, `warned`); log: `tasks.log`. `--dry-run` reads (GET only), prints what it would deliver, writes and sends
nothing.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional
from zoneinfo import ZoneInfo

from . import claude, config, deliver, home, locks, procs, state

C = "tasks"
SENDER = "aia-tasks"
DEFAULT_ENV_FILE = "~/.config/aiplan/env"
ANCHOR_HEAD = 8000      # characters of context.md read for control dates
MAX_LINES = 25          # stages / hanging rows listed in a digest message
FOCUS_CAP = 500         # characters of focus.md shown in a digest message
NOW_CAP = 140
USAGE = "usage: aia tasks show [<name>] [--json] | aia tasks once [--dry-run]"

CHECK_RE = re.compile(
    r"^\s*(?:[-*+]\s*)?(?:срок\s+контроля|контроль|проверить|проверка|next\s+check|check)\s*[:—–-]\s*(.+)$", re.I)
ISO_RE = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?:[ T]+(\d{2}):(\d{2}))?(?!\d)")
DMY_RE = re.compile(r"(?<!\d)(\d{2})\.(\d{2})(?:\.(\d{4}))?(?:[ T]+(\d{2}):(\d{2}))?(?!\d)")


class TasksError(Exception):
    """A reason the obligations could not be read; the text is the digest's error (never a secret)."""


def _log(msg: str) -> None:
    state.log(C, msg)


def conf(cfg: dict) -> dict:
    raw = cfg.get("tasks") if isinstance(cfg.get("tasks"), dict) else {}
    t = raw.get("timeout")
    return {"timeout": float(t) if isinstance(t, (int, float)) and not isinstance(t, bool) and t > 0 else 15.0}


def entries(cfg: dict) -> dict:
    """The switched-on sessions: {name: {plan, agent, env_file}} (an entry without a plan is ignored)."""
    raw = cfg.get("tasks") if isinstance(cfg.get("tasks"), dict) else {}
    sessions = raw.get("sessions") if isinstance(raw.get("sessions"), dict) else {}
    out = {}
    for name, e in sessions.items():
        if not isinstance(name, str) or not name or not isinstance(e, dict):
            continue
        plan = e.get("plan") if isinstance(e.get("plan"), str) else ""
        agent = e.get("agent") if isinstance(e.get("agent"), str) and e.get("agent").strip() else name
        env_file = e.get("env_file") if isinstance(e.get("env_file"), str) and e.get("env_file").strip() else DEFAULT_ENV_FILE
        if not plan.strip():
            continue
        out[name] = {"plan": plan.strip(), "agent": agent.strip(), "env_file": env_file.strip()}
    return out


# --- the ai-plan server -----------------------------------------------------------------------------------------------

def read_env_file(path: str) -> dict:
    """KEY=VALUE lines of an aiplan connection file (not executed as shell); {} when absent."""
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]
                out[k.strip()] = v
    except OSError:
        pass
    return out


def connection(cfg: dict, entry: dict) -> dict:
    path = config.expand(entry["env_file"], cfg["_root"])
    env = read_env_file(path)
    url = str(env.get("PLAN_URL") or "").strip().rstrip("/")
    token = str(env.get("PLAN_TOKEN") or "").strip()
    if not url or not token:
        raise TasksError("no aiplan connection in %s (PLAN_URL and PLAN_TOKEN)" % path)
    return {"url": url, "token": token, "public": str(env.get("PLAN_PUBLIC_URL") or "").strip().rstrip("/"),
            "timeout": conf(cfg)["timeout"]}


def _get(conn: dict, path: str):
    req = urllib.request.Request(conn["url"] + path, headers={
        "Authorization": "Bearer " + conn["token"], "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=conn["timeout"]) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        raise TasksError("server did not answer (HTTP %d)" % e.code)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, TimeoutError) or isinstance(e, TimeoutError) or "timed out" in str(reason):
            raise TasksError("server did not answer (timeout)")
        raise TasksError("server did not answer (connection)")
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise TasksError("server answered with something that is not JSON")


# --- the home anchor -------------------------------------------------------------------------------------------------

def _tz_of(name: str):
    """A zone by its IANA name (the session's `TZ`), or None — the machine's local time."""
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except Exception:
        return None


def _row_tz(row) -> str:
    """The timezone a live session works in: `TZ` of its process (the provider launcher sets it); "" — unknown."""
    pid = (row or {}).get("pid")
    if not pid:
        return ""
    try:
        return str(procs.environ(int(pid)).get("TZ") or "")
    except Exception:
        return ""


def _mk(y: int, mo: int, d: int, hh: Optional[str], mm: Optional[str], tz=None) -> Optional[float]:
    try:
        dt = datetime.datetime(y, mo, d, int(hh) if hh else 0, int(mm) if mm else 0, tzinfo=tz)
    except (ValueError, OverflowError):
        return None
    return dt.timestamp()


def _date_of(text: str, now: float, tz=None) -> Optional[tuple]:
    """(timestamp, has_time) of the first date in `text` (in zone `tz`, None — the machine's local time), or None."""
    m = ISO_RE.search(text)
    if m:
        y, mo, d, hh, mm = m.groups()
        ts = _mk(int(y), int(mo), int(d), hh, mm, tz)
        return (ts, bool(hh)) if ts is not None else None
    m = DMY_RE.search(text)
    if not m:
        return None
    d, mo, y, hh, mm = m.groups()
    if y:
        ts = _mk(int(y), int(mo), int(d), hh, mm, tz)
        return (ts, bool(hh)) if ts is not None else None
    year = datetime.datetime.fromtimestamp(now, tz).year if tz is not None else time.localtime(now).tm_year
    ts = _mk(year, int(mo), int(d), hh, mm, tz)
    if ts is None:
        return None
    if ts < now - 180 * 86400:       # "01.01" said in December is next year's
        ts = _mk(year + 1, int(mo), int(d), hh, mm, tz)
        if ts is None:
            return None
    return ts, bool(hh)


def _due_text(ts: float, has_time: bool, tz=None) -> str:
    fmt = "%Y-%m-%d %H:%M" if has_time else "%Y-%m-%d"
    if tz is not None:
        return datetime.datetime.fromtimestamp(ts, tz).strftime(fmt)
    return time.strftime(fmt, time.localtime(ts))


def control_dates(home_dir: str, now: float, tz: str = "") -> list:
    """Control dates of the home anchor: `Проверить: YYYY-MM-DD HH:MM — what` in focus.md and the head of context.md.
    Dates are read in the session's timezone `tz` (its process's `TZ`; "" — the machine's local time).
    -> [{"ts", "due" (canonical text in that zone), "what", "due_now"}] ordered by ts."""
    if not home_dir:
        return []
    zone = _tz_of(tz)
    texts = []
    try:
        with open(os.path.join(home_dir, "focus.md"), encoding="utf-8", errors="replace") as f:
            texts.append(f.read())
    except OSError:
        pass
    try:
        with open(os.path.join(home_dir, "context.md"), encoding="utf-8", errors="replace") as f:
            texts.append(f.read(ANCHOR_HEAD))
    except OSError:
        pass
    out, seen = [], set()
    for text in texts:
        for line in text.splitlines():
            m = CHECK_RE.match(line)
            if not m:
                continue
            rest = m.group(1).strip()
            got = _date_of(rest, now, zone)
            if not got:
                continue
            ts, has_time = got
            dm = ISO_RE.search(rest) or DMY_RE.search(rest)
            what = (rest[:dm.start()] + rest[dm.end():]).strip(" \t—–-:,;").strip() if dm else ""
            due = _due_text(ts, has_time, zone)
            key = (int(ts), what)
            if key in seen:
                continue
            seen.add(key)
            out.append({"ts": int(ts), "due": due, "what": what, "due_now": now >= ts})
    out.sort(key=lambda c: (c["ts"], c["what"]))
    return out


# --- the digest ------------------------------------------------------------------------------------------------------

def _short(s: str, n: int) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def _now_text(v) -> str:
    if isinstance(v, dict):
        return str(v.get("text") or "")
    return str(v) if isinstance(v, str) else ""


def digest(cfg: dict, session: str, entry: dict, now: float, sid: str = "", tz: str = "") -> dict:
    """The session's obligations now. Raises TasksError when the server or its connection is not usable."""
    conn = connection(cfg, entry)
    plan, agent = entry["plan"], entry["agent"]
    rows = _get(conn, "/api/plans/%s/rows" % urllib.parse.quote(plan, safe=""))
    if not isinstance(rows, dict) or not isinstance(rows.get("rows"), list):
        raise TasksError("server answered with an unexpected plan page")
    hang = _get(conn, "/api/hanging?agent=%s" % urllib.parse.quote(agent, safe=""))
    if not isinstance(hang, dict) or not isinstance(hang.get("rows"), list):
        raise TasksError("server answered with an unexpected hanging page")
    key = hang.get("agent") if isinstance(hang.get("agent"), str) else ""
    stages = []
    for r in rows["rows"]:
        if not isinstance(r, dict) or r.get("status") == "done":
            continue
        a = r.get("agent") if isinstance(r.get("agent"), dict) else {}
        if not ((key and a.get("key") == key) or a.get("name") == agent or a.get("key") == agent):
            continue
        mr = r.get("mr")
        stages.append({
            "key": str(r.get("key") or ""), "title": str(r.get("title") or ""),
            "status": str(r.get("status") or ""), "track": str(r.get("track") or ""),
            "start": str(r.get("start") or ""), "end": str(r.get("end") or ""),
            "now": _now_text(r.get("now")), "waitingOwner": bool(r.get("waitingOwner")),
            "waitingExternal": bool(r.get("waitingExternal")),
            "mr": [str(m) for m in mr] if isinstance(mr, list) else [],
        })
    stages.sort(key=lambda s: (s["end"] or "9999-12-31", s["key"]))
    hanging = []
    for r in hang["rows"]:
        if not isinstance(r, dict):
            continue
        a = r.get("agent") if isinstance(r.get("agent"), dict) else {}
        mine = (a.get("key") == key) if key else (a.get("name") == agent or a.get("key") == agent)
        if not mine:
            continue
        hanging.append({
            "kind": str(r.get("kind") or ""), "plan": str(r.get("plan") or ""), "key": str(r.get("key") or ""),
            "title": str(r.get("title") or ""), "status": str(r.get("status") or ""),
            "since": str(r.get("since") or ""), "why": str(r.get("why") or ""),
        })
    hanging.sort(key=lambda h: (h["kind"], h["plan"], h["key"], h["why"]))
    home_dir = home.home_of(cfg, sid) if sid else ""
    checks = control_dates(home_dir, now, tz)
    public = conn["public"]
    return {
        "session": session, "plan": plan, "agent": agent, "agent_key": key,
        "link": ("%s/p/%s" % (public, urllib.parse.quote(plan))) if public else "",
        "at": int(now), "stages": stages, "hanging": hanging, "checks": checks,
        "home": home_dir or "", "focus": home.focus_text(home_dir) if home_dir else "",
    }


def signature(d: dict) -> str:
    """The digest's fingerprint: "" when there is nothing to report; `error:…` for a failed read."""
    if d.get("error"):
        return "error:" + str(d["error"])
    stages, hanging, checks = d.get("stages") or [], d.get("hanging") or [], d.get("checks") or []
    if not stages and not hanging and not checks:
        return ""
    canon = {
        "stages": [[s["key"], s["status"], s["end"], s["now"], s["waitingOwner"], s["waitingExternal"], s["mr"]]
                   for s in stages],
        "hanging": [[h["kind"], h["plan"], h["key"], h["status"], h["since"], h["why"]] for h in hanging],
        "checks": [[c["ts"], c["due"], "due" if c["due_now"] else "wait"] for c in checks],
    }
    return hashlib.sha1(json.dumps(canon, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def render(d: dict, session: str) -> str:
    """The message delivered to the session (the digest with the facts to check)."""
    if d.get("error"):
        return ("aia tasks → %s: %s. Your open obligations were NOT checked — this is not an empty list. The pass "
                "retries by itself; the digest will come when the server answers." % (session, d["error"]))
    stages, hanging, checks = d.get("stages") or [], d.get("hanging") or [], d.get("checks") or []
    lines = ["aia tasks → %s: your open obligations changed (plan %s, agent %s)."
             % (session, d.get("plan") or "?", d.get("agent") or "?")]
    lines.append("Check them against the facts and bring the state up to date: aiplan now/wait/mr/done, context.md "
                 "(next step, waiting for, control date), focus.md. Full list: aia tasks show.")
    if stages:
        lines.append("")
        lines.append("Open stages (%d):" % len(stages))
        for s in stages[:MAX_LINES]:
            flags = []
            if s["waitingOwner"]:
                flags.append("waits for a decision")
            if s["waitingExternal"]:
                flags.append("waits for something external")
            span = "%s..%s" % (s["start"], s["end"]) if s["start"] and s["end"] else (s["end"] or s["start"] or "")
            lines.append("- %s · %s%s · %s%s" % (
                s["key"], s["status"], (" · " + span) if span else "", _short(s["title"], 80),
                (" [" + "; ".join(flags) + "]") if flags else ""))
            if s["now"]:
                lines.append("    now: " + _short(s["now"], NOW_CAP))
        if len(stages) > MAX_LINES:
            lines.append("… and %d more — aia tasks show" % (len(stages) - MAX_LINES))
    if hanging:
        lines.append("")
        lines.append("Hanging (%d):" % len(hanging))
        for h in hanging[:MAX_LINES]:
            addr = "%s/%s" % (h["plan"], h["key"]) if h["key"] else h["plan"]
            lines.append("- %s %s: %s" % (h["kind"], addr, _short(h["why"], 160)))
        if len(hanging) > MAX_LINES:
            lines.append("… and %d more — aia tasks show" % (len(hanging) - MAX_LINES))
    if checks:
        lines.append("")
        for c in checks:
            tag = "DUE NOW" if c["due_now"] else "control date"
            lines.append("%s %s%s" % (tag, c["due"], (": " + _short(c["what"], 160)) if c["what"] else ""))
    if d.get("focus"):
        lines.append("")
        lines.append("Home anchor (focus.md): " + _short(d["focus"], FOCUS_CAP))
    return "\n".join(lines)


# --- the pass (the dispatcher's `tasks` step) ------------------------------------------------------------------------

def _state_path(name: str) -> str:
    return os.path.join(state.data_dir(C), name + ".json")


def _load(name: str) -> dict:
    try:
        with open(_state_path(name), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(name: str, d: dict) -> None:
    locks.atomic_write(_state_path(name), json.dumps(d, indent=1, sort_keys=True))


def _drop(name: str) -> None:
    try:
        os.unlink(_state_path(name))
    except OSError:
        pass


def _live(cfg: dict) -> dict:
    """Live sessions by name (the idle rows of every harness that has them); a superseded one is left out."""
    from . import idle
    out = {}
    for r in idle._rows(cfg):
        n = r.get("name") or ""
        if n and not r.get("superseded_in") and n not in out:
            out[n] = r
    return out


def pass_once(cfg: dict, dry: bool = False, now: Optional[float] = None) -> dict:
    """The dispatcher step `tasks`: for each switched-on live session, deliver its digest when the signature changed
    and the session is free; a busy session waits for the next free pass, once. -> {"count": delivered (dry: would)}."""
    from . import idle
    now = state.now() if now is None else now
    ents = entries(cfg)
    if not ents:
        return {"count": 0}
    lives = _live(cfg)
    count = 0
    for name in sorted(ents):
        row = lives.get(name)
        if not row:
            continue
        entry = ents[name]
        try:
            d = digest(cfg, name, entry, now, row.get("sessionId") or "", _row_tz(row))
        except TasksError as e:
            d = {"session": name, "plan": entry["plan"], "agent": entry["agent"], "error": str(e)}
        except Exception as e:      # one session's surprise never stops the next
            d = {"session": name, "plan": entry["plan"], "agent": entry["agent"],
                 "error": "internal error (%s: %s)" % (type(e).__name__, e)}
        sig = signature(d)
        st = _load(name)
        if not sig:                 # nothing open, nothing hanging, no control date: silence; the state goes
            if st or os.path.exists(_state_path(name)):
                if not dry:
                    _drop(name)
                    _log("clear %s: no open obligations" % name)
            continue
        if st.get("sig") == sig:
            continue
        if dry:
            print("%s: would deliver%s" % (name, " (error)" if d.get("error") else ""))
            count += 1
            continue
        if not claude.is_idle(row):     # busy: the next free pass delivers it, once — nothing written meanwhile
            continue
        if st.get("logged") != sig:
            _log("%s: %s" % (name, ("error: " + d["error"]) if d.get("error") else
                             "%d stages, %d hanging, %d control dates (sig %s)" % (
                                 len(d["stages"]), len(d["hanging"]), len(d["checks"]), sig[:12])))
            st["logged"] = sig
            _save(name, st)
        text = render(d, name)
        log = lambda m, n=name: _log("%s: %s" % (n, m))
        try:
            with locks.session(name, 0, "tasks pass over " + name):
                how = deliver.deliver(cfg, row, text, log, sender=SENDER)
        except locks.Busy as e:
            _log("skip %s: session busy this pass (%s)" % (name, e))
            continue
        if not how:
            if st.get("warned") != sig:
                _log("deliver %s: nowhere to deliver (sig %s)" % (name, sig[:12]))
                st["warned"] = sig
                _save(name, st)
            continue
        st.update({"sig": sig, "at": int(now)})
        st.pop("warned", None)
        _save(name, st)
        _log("deliver %s via %s (%s)" % (name, how, "error" if d.get("error") else "sig " + sig[:12]))
        print("%s: delivered via %s" % (name, how))
        count += 1
    return {"count": count}


def once(cfg: dict, dry: bool = False) -> int:
    """`aia tasks once` — the same pass under the dispatcher lock; exit 0 (a timer's code)."""
    try:
        with locks.held("dispatch", 0, "aia tasks once"):
            pass_once(cfg, dry, None)
    except locks.Busy as e:
        print("aia tasks: another pass is running (%s)" % e)
        _log("once: another pass is running (%s)" % e)
    return 0


# --- CLI -------------------------------------------------------------------------------------------------------------

def _calling(cfg: dict) -> tuple:
    """(session name, session id) of the session this command runs in (either may be "")."""
    return home.calling_session(cfg)


def render_show(d: dict, session: str) -> str:
    """`aia tasks show` in words: the same facts as the digest, with the file of the anchor."""
    stages, hanging, checks = d.get("stages") or [], d.get("hanging") or [], d.get("checks") or []
    head = "session %s · plan %s · agent %s%s%s" % (
        session, d.get("plan") or "?", d.get("agent") or "?",
        (" (%s)" % d["agent_key"]) if d.get("agent_key") else "", (" · " + d["link"]) if d.get("link") else "")
    lines = [head]
    if stages:
        lines.append("")
        lines.append("Open stages (%d):" % len(stages))
        for s in stages:
            span = "%s..%s" % (s["start"], s["end"]) if s["start"] and s["end"] else (s["end"] or s["start"] or "")
            flags = []
            if s["waitingOwner"]:
                flags.append("waits for a decision")
            if s["waitingExternal"]:
                flags.append("waits for something external")
            lines.append("- %s · %s%s · %s%s" % (
                s["key"], s["status"], (" · " + span) if span else "", s["title"],
                (" [" + "; ".join(flags) + "]") if flags else ""))
            if s["now"]:
                lines.append("    now: " + s["now"])
            if s["mr"]:
                lines.append("    mr: " + " ".join(s["mr"]))
    else:
        lines.append("")
        lines.append("Open stages: none")
    if hanging:
        lines.append("")
        lines.append("Hanging (%d):" % len(hanging))
        for h in hanging:
            addr = "%s/%s" % (h["plan"], h["key"]) if h["key"] else h["plan"]
            lines.append("- %s %s (%s, since %s): %s" % (
                h["kind"], addr, h["status"] or "?", h["since"] or "?", h["why"]))
    if checks:
        lines.append("")
        lines.append("Control dates:")
        for c in checks:
            lines.append("- %s %s%s" % ("DUE NOW" if c["due_now"] else "wait", c["due"],
                                        (": " + c["what"]) if c["what"] else ""))
    if d.get("home"):
        lines.append("")
        lines.append("Home: " + d["home"])
    if d.get("focus"):
        lines.append("Anchor (focus.md): " + d["focus"])
    lines.append("")
    lines.append("Actualize after checking the facts: `aiplan now <plan>/<stage> \"<what remains>\" --by D` (wait / mr / "
                 "done --effect), context.md (next step, waiting for, control date), focus.md (line `Проверить: "
                 "YYYY-MM-DD HH:MM — what` gives the one due signal).")
    return "\n".join(lines)


def show(cfg: dict, args: list) -> int:
    as_json = "--json" in args
    rest = [a for a in args if a != "--json"]
    if len(rest) > 1:
        print(USAGE, file=sys.stderr)
        return 2
    cname, csid = _calling(cfg)
    name = rest[0] if rest else cname
    if not name:
        print("aia tasks show <name>: no session name here — name the session", file=sys.stderr)
        return 2
    ents = entries(cfg)
    entry = ents.get(name)
    if not entry:
        if rest:        # an explicit name that is not switched on: say so; the calling session stays silent
            print("aia tasks: session %r has no tasks entry (config tasks.sessions; switched on: %s)"
                  % (name, ", ".join(sorted(ents)) or "none"), file=sys.stderr)
            return 1
        return 0
    sid = csid if name == cname else ""
    row = _live(cfg).get(name) or {}
    if not sid:
        sid = row.get("sessionId") or ""
    now = state.now()
    try:
        d = digest(cfg, name, entry, now, sid, _row_tz(row))
    except TasksError as e:
        if as_json:
            print(json.dumps({"session": name, "plan": entry["plan"], "agent": entry["agent"], "error": str(e)},
                             ensure_ascii=False))
        else:
            print("aia tasks: %s" % e, file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(d, ensure_ascii=False, indent=1))
    else:
        print(render_show(d, name))
    return 0


def main(argv: list) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd in ("-h", "--help", "help") and not rest:
        print(__doc__.strip())
        return 0
    if cmd not in ("show", "once"):
        print(__doc__.strip(), file=sys.stderr if cmd else sys.stdout)
        return 0 if not cmd else 2
    cfg = config.load()
    if cmd == "show":
        return show(cfg, rest)
    dry = False
    for a in rest:
        if a == "--dry-run":
            dry = True
        else:
            print(USAGE, file=sys.stderr)
            return 2
    return once(cfg, dry)
