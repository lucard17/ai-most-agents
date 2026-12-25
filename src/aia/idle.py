"""Idle compaction (idle spec): compact idle sessions a few minutes before their prompt cache expires.

  aia idle set <name> off|remind|force   mark a session (beats the role default)
  aia idle unset <name>                  drop the mark: role default, else remind
  aia idle ls                            live sessions: mode (source), context %, cache expiry, status
  aia idle once [--dry-run]              one pass (a timer runs it every 5 minutes)
  aia idle check [--tokens <N>] [--dry-run]  the same pass with a token threshold; exit 10 when any session acted

Modes: off — leave alone; remind — ask the session to /self-compact at a step boundary (it moves its state itself and may
say "not now"); force — type `/compact <focus>` and `/wake-up` into its empty input line. A background session has nothing
to type into: force acts as remind there. Role default: `idle-compact: off|remind|force` in the role file's frontmatter.

A pass acts on a session only when it is idle (interactive — status idle; background — its turn is done), this answer was
not handled before, and one trigger holds:
  * cache window — context >= idle.pct % of the window, the last answer's cache is the 1-hour kind, expires within
    idle.lead seconds and has not expired yet;
  * token threshold — outside that window, the last answer's context >= idle.compact_pct % of the session's window
    (50; the old 100000 on a 200000 window). idle.compact_tokens is an explicit absolute threshold instead (0 turns
    it off), and a session's own ping.tokens beats both.
  * growth — whatever the trigger, a session is not asked again until its context has grown idle.min_growth (50000) tokens past
    the smallest context seen since the last ask: a session that has just compacted sits at its baseline (instructions,
    memory, tools: often ~100k) and compacting there gains nothing.
    It catches big idle sessions the cache window misses: a 5-minute cache, far from expiry, or already expired.
`once` is the scheduled pass (the threshold from the config); `check [--tokens <N>]` is the same pass for an external
timer with its own threshold — exit 0 when no session crossed it, 10 when at least one acted (or would act, --dry-run),
2 on a usage error or no threshold at all. Sessions the pass acted on, and busy ones in a window, are logged.

A session's recipe `settings` overrides its mode and ping options (`pct`, `tokens`, `lead`, `growth`, `period`); `period`
is the minimal gap between two actions of one session (`last.json` in the persistent dir, written on a real action only).
Marks, the once-per-answer and cooldown memories are persistent (they must survive a reboot): $AIA_STATE_DIR/idle, else
$XDG_STATE_HOME/ai-most-agents/idle (default ~/.local/state/...). The log is `idle.log` in the plugin state dir.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Optional, Tuple

from . import claude, codex, config, deliver, locks, opencode, procs, session_settings, state

C = "idle"
MODES = ("off", "remind", "force")
FOCUS = ("Idle compaction (aia idle force). State lives in the session's work home (its context.md) and in files; "
         "do not retell command output, diffs or logs — they are in files.")


def persistent_dir() -> str:
    base = os.environ.get("AIA_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "ai-most-agents")
    path = os.path.join(base, "idle")
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _load(name: str) -> dict:
    try:
        with open(os.path.join(persistent_dir(), name), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(name: str, data: dict) -> None:
    path = os.path.join(persistent_dir(), name)
    locks.atomic_write(path, json.dumps(data, indent=1, sort_keys=True))


def _drop(d: dict, key: str) -> None:
    d.pop(key, None)


def _update(name: str, fn) -> None:
    """Read-modify-write of a state file under the `idle-state` lock; `fn(data)` returns the new dict or None."""
    with locks.held("idle-state", 10, "update " + name):
        d = _load(name)
        r = fn(d)
        _save(name, d if r is None else r)


def _log(msg: str) -> None:
    state.log(C, msg)


# mode ---------------------------------------------------------------------------------------------------------------

def frontmatter_mode(path: str) -> Optional[str]:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"^idle-compact:\s*(off|remind|force)\s*$", line)
        if m:
            return m.group(1)
    return None


def role_candidates(row: dict) -> list:
    """`--agent <role>` of the session's process, then the session name, then the name without a `-<N>` copy suffix."""
    out = []
    pid = row.get("pid")
    if pid:
        args = procs.cmdline(int(pid))
        if "--agent" in args[:-1]:
            out.append(args[args.index("--agent") + 1])
    if row.get("agent"):
        out.append(row["agent"])
    name = row.get("name") or ""
    out.append(name)
    m = re.match(r"^(.+)-\d+$", name)
    if m:
        out.append(m.group(1))
    seen, uniq = set(), []
    for r in out:
        if r and "/" not in r and r not in seen:
            seen.add(r)
            uniq.append(r)
    return uniq


def role_default(cfg: dict, row: dict) -> Tuple[Optional[str], str]:
    dirs = [config.expand(d, cfg["_root"]) for d in cfg["tab"].get("agent_dirs") or []]
    for role in role_candidates(row):
        for d in dirs:
            path = os.path.join(d, role + ".md")
            if os.path.isfile(path):
                mode = frontmatter_mode(path)
                if mode:
                    return mode, role
    return None, ""


def clear_mark(name: str) -> None:
    """Drop a legacy compaction mark of the session (the recipe's ping mode is the current source)."""
    if name in _load("marks.json"):
        _update("marks.json", lambda d: _drop(d, name))


def set_mode(name: str, mode: Optional[str]) -> None:
    """Set (None — remove) the session's compaction mode: a Codex role's `ping.mode` in its codex-settings file;
    otherwise the recipe's ping.mode when the recipe exists, else a mark."""
    from . import recipe
    if codex.role(config.load(), name) is not None:
        session_settings.codex_set_value(name, "ping.mode", mode)
        clear_mark(name)
        return
    if opencode.role(config.load(), name) is not None:
        session_settings.opencode_set_value(name, "ping.mode", mode)
        clear_mark(name)
        return
    if recipe.read(name):
        session_settings.set_value(name, "ping.mode", mode)
        clear_mark(name)
    else:
        _update("marks.json", lambda d: _drop(d, name) if mode is None else d.update({name: mode}))


def mode_of(cfg: dict, row: dict, marks: dict) -> Tuple[str, str]:
    """(mode, source): the session's recipe (or Codex role) ping mode wins, then a mark, then the role default,
    else remind."""
    name = row.get("name") or ""
    if row.get("harness") == "codex":
        p = session_settings.ping_in(session_settings.codex_of(name))
    elif row.get("harness") == "opencode":
        p = session_settings.ping_in(session_settings.opencode_of(name))
    else:
        p = session_settings.ping_of(name)
    if p.get("mode") in MODES:
        return p["mode"], "session"
    m = marks.get(row.get("name") or "")
    if m in MODES:
        return m, "mark"
    m, role = role_default(cfg, row)
    if m:
        return m, "role " + role
    return "remind", "default"


# usage --------------------------------------------------------------------------------------------------------------

def usage(cfg: dict, sid: str, pid=None, row: Optional[dict] = None) -> Optional[dict]:
    """tokens, window, pct, ts (last answer), ttl, exp (cache expiry); None — no transcript or no usage.
    A Codex role has no transcript: its last `token_count` in the session rollout gives tokens and window (the cache
    kind is not in the rollout: ttl 0 means only the percentage-of-window trigger can fire)."""
    if row and row.get("harness") == "codex":
        p = codex.find_rollout(sid)
        if not p:
            return None
        st = codex.rollout_status(p)
        tok, win = st.get("tokens"), st.get("window")
        if not isinstance(tok, int) or tok <= 0 or not isinstance(win, int) or win <= 0:
            return None
        try:
            ts = int(os.path.getmtime(p))
        except OSError:
            ts = int(time.time())
        return {"tokens": tok, "window": win, "window_source": "rollout", "pct": tok * 100 // win,
                "ts": ts, "ttl": 0, "exp": 0, "model": st.get("model") or ""}
    if row and row.get("harness") == "opencode":
        u = opencode.session_usage(cfg, sid)
        if not isinstance(u, dict):
            return None
        w = u.get("window") or {}
        tok, win = w.get("measured"), w.get("limit")
        if not isinstance(tok, int) or not isinstance(win, int) or tok <= 0 or win <= 0:
            return None
        over = session_settings.window_in(session_settings.opencode_of(row.get("name") or ""))
        if isinstance(over, int) and over > 0:
            win, src = over, "session"
        else:
            src = "usage"
        info = opencode.session_info(cfg, sid) or {}
        upd = ((info.get("time") or {}).get("updated") or 0)
        ts = int(upd / 1000) if isinstance(upd, (int, float)) and upd > 0 else int(time.time())
        m = w.get("model") or {}
        model = ("%s/%s" % (m.get("providerID"), m.get("id"))) if isinstance(m, dict) and m.get("id") else ""
        return {"tokens": tok, "window": win, "window_source": src, "pct": tok * 100 // win,
                "ts": ts, "ttl": 0, "exp": 0, "model": model}
    path = claude.transcript(sid)
    if not path:
        return None
    u = claude.last_usage(path)
    if not u["tokens"]:
        return None
    win, src = claude.session_window(cfg, sid, pid, u["tokens"], u["model"])
    return dict(u, window=win, window_source=src, pct=u["tokens"] * 100 // win, exp=u["ts"] + u["ttl"])


def hhmm(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def remind_text(name: str, pct: int, until: str, tokens: int = 0, action: str = "compact") -> str:
    """The reminder: the cache window names the expiry, the token threshold names the context size."""
    head = ("you are idle, context %d %%, prompt cache expires at %s — do it while the cache is warm" % (pct, until)
            if not tokens else
            "you are idle with %dk tokens in context, over the idle threshold" % (tokens // 1000))
    do = "/self-clear" if action == "clear" else "/self-compact"
    return ("aia idle → %s: %s. Do %s now, at a step boundary. If now is a bad moment (something in flight, "
            "waiting for an answer), say so in one line \"not now: <why>\" and go on. To opt out: aia idle set %s off."
            % (name, head, do, name))


# commands -----------------------------------------------------------------------------------------------------------

def _codex_rows(cfg: dict) -> list:
    """Live Codex roles (wake-list entries with adapter = codex) as idle rows."""
    out = []
    for name in sorted(codex.roles(cfg)):
        sid = codex.session_id(name)
        if not sid:
            continue
        wins = codex.windows(cfg, name)
        if not wins:
            continue
        st, _ = codex.status(name)
        out.append({"name": name, "sessionId": sid, "agent": name, "pid": wins[0].get("pid"),
                    "kind": "codex", "status": st if st in ("idle", "busy") else "unknown", "harness": "codex"})
    return out


def _opencode_rows(cfg: dict) -> list:
    """Live OpenCode roles (wake-list entries with adapter = opencode) as idle rows."""
    out = []
    for name in sorted(opencode.roles(cfg)):
        sid = opencode.session_id(name)
        if not sid:
            continue
        wins = opencode.windows(cfg, name)
        if not wins:
            continue
        st, _ = opencode.status(cfg, name)
        out.append({"name": name, "sessionId": sid, "agent": name, "pid": wins[0].get("pid"),
                    "kind": "opencode", "status": st if st in ("idle", "busy") else "unknown",
                    "harness": "opencode"})
    return out


def _rows(cfg: Optional[dict] = None) -> list:
    rows = [r for r in claude.live() if r.get("name") and r.get("sessionId")]
    cfg = cfg if cfg is not None else config.load()
    try:
        rows += _codex_rows(cfg)
    except Exception:
        pass
    try:
        rows += _opencode_rows(cfg)
    except Exception:
        pass
    return rows


def ls(cfg: dict) -> int:
    marks = _load("marks.json")
    for row in _rows(cfg):
        mode, src = mode_of(cfg, row, marks)
        u = usage(cfg, row["sessionId"], row.get("pid"), row)
        pct = "%3d" % u["pct"] if u else "  ?"  # ? — no transcript: the pass cannot see this session
        until = hhmm(u["exp"]) if u and u.get("exp") else "—"
        status = row.get("status") or ""
        if row.get("kind") == "background":
            status = "background %s/%s" % (status, row.get("state") or "?")
        print("%-26s %-7s (%s)  %s %%  cache until %s  %s" % (row["name"], mode, src, pct, until, status))
    from . import restart
    for name, text in restart.pending_refusals(cfg):
        print("! %s: not resumed — %s" % (name, text))
    return 0


def _force(cfg: dict, row: dict, log, action: str = "compact") -> bool:
    """/compact <focus> then /wake-up into the empty input line (or /clear, wait for the new id, then /wake-up).
    False — no pane or busy input (nothing typed)."""
    if row.get("harness") == "codex":
        return _force_codex(cfg, row, log)
    if row.get("harness") == "opencode":
        return _force_opencode(cfg, row, log)
    if action == "clear":
        from . import compact
        if not deliver.type_into(cfg, row, ["/clear"], log):
            return False
        new = compact._wait_new_sid(row.get("name") or "", row.get("sessionId") or "", cfg["compact"],
                                    lambda m: log("clear: " + m))
        if not new:
            log("/wake-up not typed (no new session id)")
            return True
        if not deliver.type_into(cfg, row, ["/wake-up"], log):
            log("/wake-up not typed")
        return True
    if not deliver.type_into(cfg, row, ["/compact " + FOCUS], log):
        return False
    time.sleep(cfg["compact"]["wake_delay"])  # /compact must leave the input line first
    if not deliver.type_into(cfg, row, ["/wake-up"], log):
        log("/wake-up not typed")
    return True


def _force_codex(cfg: dict, row: dict, log) -> bool:
    from . import compact, terminal
    sid = row["sessionId"]
    offset = 0
    p = codex.find_rollout(sid)
    if p:
        try:
            offset = os.path.getsize(p)
        except OSError:
            offset = 0
    addr = deliver.locate(cfg, row)
    if not addr:
        return False
    adapter = terminal.get(addr["adapter"], cfg, addr.get("server", ""))
    cc = cfg["compact"]
    if not terminal.input_free_codex(adapter, addr, cc["busy_tries"], cc["busy_pause"], log) or \
            not terminal.type_codex_command(adapter, addr, "/compact"):
        return False
    if not compact._wait_compacted(sid, offset, cfg["compact"], log):
        log("wake-up not typed (codex, no compaction event)")
        return True
    time.sleep(cfg["compact"]["wake_delay"])
    if not deliver.type_into(cfg, row, [codex.WAKE_SKILL], log):
        log("wake-up not typed (codex)")
    return True


def _force_opencode(cfg: dict, row: dict, log) -> bool:
    """Compact an idle OpenCode session through the V2 API, wait for it, then send the wake-up skill with FOCUS."""
    sid = row["sessionId"]
    u = opencode.session_usage(cfg, sid)
    base = u.get("compactionCount") if isinstance(u, dict) and isinstance(u.get("compactionCount"), int) else 0
    code, _ = opencode.session_compact(cfg, sid, "queue")
    if not (200 <= code < 300):
        log("opencode compact not accepted (HTTP %s)" % code)
        return False
    end = time.time() + float(cfg["compact"].get("opencode_compact_timeout", 600))
    poll = max(0.05, float(cfg["compact"].get("poll") or 1))
    while True:
        u = opencode.session_usage(cfg, sid)
        if isinstance(u, dict) and isinstance(u.get("compactionCount"), int) and u["compactionCount"] > base:
            break
        if time.time() >= end:
            log("opencode compaction not seen")
            return True
        time.sleep(poll)
    code, _ = opencode.wake_prompt(cfg, sid, FOCUS)
    if not (200 <= code < 300):
        log("wake-up not queued (opencode, HTTP %s)" % code)
    return True


def once(cfg: dict, dry: bool) -> int:
    """The scheduled pass, the threshold from the config or the session; a timer's exit code is 0."""
    try:
        with locks.held("dispatch", 0, "aia idle once"):
            _pass(cfg, dry, None)
    except locks.Busy as e:
        print("aia idle: another pass is running (%s)" % e)
        _log("once: another pass is running (%s)" % e)
    return 0


def _session_threshold(cfg: Optional[dict] = None) -> bool:
    """Whether a live session's recipe sets a positive token threshold of its own."""
    return any(session_settings.ping_of(row.get("name") or "").get("tokens", 0) > 0 for row in _rows(cfg))


def _token_threshold(ic: dict, ping: dict, window: int, override: Optional[int]) -> int:
    """The session's token threshold: its own ping.tokens, else an explicit absolute threshold (CLI --tokens or config
    idle.compact_tokens; 0 turns the trigger off), else idle.compact_pct % (50) of the session's window — the old 100000
    on a 200000 window, now following 1M and 400k windows instead of firing at 10 % of them."""
    if "tokens" in ping:
        return ping["tokens"]  # the session's setting beats the CLI and the config
    if override is not None:
        return override
    ct = ic.get("compact_tokens")
    if ct is not None:
        return int(ct)
    try:
        pct = int(ic.get("compact_pct", 50))
    except (TypeError, ValueError):
        pct = 50
    return int(window) * pct // 100 if window and pct > 0 else 0


def _threshold_available(cfg: dict) -> bool:
    ic = cfg.get("idle") or {}
    ct = ic.get("compact_tokens")
    if ct is not None:
        return int(ct) > 0 if isinstance(ct, (int, float)) else False
    try:
        return int(ic.get("compact_pct", 50)) > 0
    except (TypeError, ValueError):
        return False


def check(cfg: dict, dry: bool, tokens: Optional[int]) -> int:
    """The same pass for an external timer, with its own token threshold (default: the config — idle.compact_pct % of
    the window, or idle.compact_tokens when set; --tokens 0 — the cache window alone; a session's own ping.tokens is its
    threshold too). Exit: 0 — no session crossed it; 10 — at least one acted (dry-run: would); 2 — no threshold
    configured, given or set by a session."""
    if tokens is None and not _threshold_available(cfg) and not _session_threshold(cfg):
        print("aia idle check: no threshold — pass --tokens <N> or set idle.compact_pct / idle.compact_tokens",
              file=sys.stderr)
        return 2
    try:
        with locks.held("dispatch", 0, "aia idle check"):
            return 10 if _pass(cfg, dry, tokens) else 0
    except locks.Busy as e:
        print("aia idle: another pass is running (%s)" % e)
        _log("check: another pass is running (%s)" % e)
        return 0


def _row(cfg: dict, row: dict, dry: bool, thr: Optional[int], ic: dict, marks: dict, done: dict, base: dict, last: dict,
         now: float) -> int:
    """One session of the pass: 1 — acted on it (with dry: would), 0 — not."""
    name, sid = row["name"], row["sessionId"]
    harness = row.get("harness") or ""
    is_codex = harness == "codex"
    no_cache = is_codex or harness == "opencode"   # no cache kind in their state: trigger by % of the window
    mode, _ = mode_of(cfg, row, marks)
    if mode == "off":
        return 0
    if is_codex:
        ping = session_settings.ping_in(session_settings.codex_of(name))
    elif harness == "opencode":
        ping = session_settings.ping_in(session_settings.opencode_of(name))
    else:
        ping = session_settings.ping_of(name)
    pct = ping.get("pct", ic.get("pct", 70))
    lead = ping.get("lead", ic.get("lead", 600))
    grow = ping.get("growth", ic.get("min_growth", 50000))
    period = ping.get("period", 0)
    if period > 0 and name in last and now - last[name] < period:
        return 0
    u = usage(cfg, sid, row.get("pid"), row)
    # first the triggers (silently: nearly every session, every pass), then busyness (logged)
    if not u:
        return 0
    tok = _token_threshold(ic, ping, u.get("window") or 0, thr)
    b = base.get(name)
    if b is not None and u["tokens"] < b:   # it compacted (or shrank): the new, smaller context is the floor
        b = base[name] = u["tokens"]
        if not dry:
            _update("base.json", lambda d: d.update({name: b}))
    if b is not None and u["tokens"] < b + grow:
        return 0
    if no_cache:  # no cache kind in a Codex rollout / OpenCode state: trigger by the share of the window
        if u["pct"] < pct:
            return 0
        in_win = False
    else:
        in_win = u["ttl"] == 3600 and now < u["exp"] and u["exp"] - now <= lead
        if in_win:
            if u["pct"] < pct:
                return 0
        elif not (tok and u["tokens"] >= tok):
            return 0
    if done.get(name) == u["ts"]:
        return 0
    until = hhmm(u["exp"]) if u.get("exp") else "—"
    if no_cache:
        what = "context %d %% (window %d)" % (u["pct"], u["window"])
    else:
        what = ("context %d %%, cache until %s" % (u["pct"], until)) if in_win else (
            "context %d %%, %dk tokens over the threshold" % (u["pct"], u["tokens"] // 1000))
    bg = row.get("kind") == "background"
    if not claude.is_idle(row):
        if not dry:
            _log("skip %s: %s (%s)" % (name, "background not done (%s/%s)" % (row.get("status"), row.get(
                "state") or "?") if bg else "busy (%s)" % row.get("status"), what))
        return 0
    act = "remind" if mode == "force" and bg else mode
    action = "compact" if no_cache else (ping.get("action") or (cfg.get("compact") or {}).get("action")
                                         or "compact")
    if action not in ("compact", "clear"):
        action = "compact"
    if dry:
        print("%s: %s (%s)" % (name, act, what))
        return 1
    log = lambda m, n=name: _log("%s: %s" % (n, m))
    if act == "force":
        if _force(cfg, row, log, action):
            _log("force %s: %s typed (%s)" % (name, "/clear" if action == "clear" else "/compact", what))
        else:
            act = "remind"
            _log("force %s: no pane or busy input — remind" % name)
    if act == "remind":
        how = deliver.deliver(cfg, row, remind_text(name, u["pct"], until, 0 if in_win else u["tokens"], action),
                              log, sender="aia-idle")
        if how:
            _log("remind %s via %s (%s)" % (name, how, what))
        elif bg:
            # a refused or failed background wake: not done, not an action — tried again at every tick, logged once
            # per answer
            tried = _load("retry.json")
            if tried.get(name) != u["ts"]:
                _log("remind %s: the background wake did not go through — retried at every tick (%s)" % (name, what))
                tried[name] = u["ts"]
                _update("retry.json", lambda d: d.update({name: u["ts"]}))
            return 0
        else:
            _log("remind %s: nowhere to deliver — not retried for this answer (%s)" % (name, what))
    done[name] = u["ts"]  # once per answer, delivered or not
    _update("done.json", lambda d: d.update({name: u["ts"]}))
    base[name] = u["tokens"]
    _update("base.json", lambda d: d.update({name: u["tokens"]}))
    last[name] = now
    _update("last.json", lambda d: d.update({name: now}))
    print("%s: %s" % (name, act))
    return 1


def _pass(cfg: dict, dry: bool, thr: Optional[int]) -> int:
    """One pass over the live sessions; thr — an explicit token threshold (CLI --tokens), None — the config's rule.
    Returns how many sessions were acted on (with dry: would be)."""
    ic = cfg["idle"]
    marks, done, base, last = (_load("marks.json"), _load("done.json"), _load("base.json"), _load("last.json"))
    now = state.now()
    acted = 0
    rows = _rows(cfg)
    from . import compact
    try:
        compact.retry_busy(cfg, rows, dry)  # /compact could not be typed into a busy input line: try again
    except Exception as e:      # its failure never hides the sessions below
        _log("error retry_busy: %s: %s" % (type(e).__name__, e))
    for row in rows:
        name = row.get("name") or "?"
        try:      # decide and type under the session's lock; never wait (the pass comes again in 5 minutes)
            with locks.session(name, 0, "idle pass over " + name):
                acted += _row(cfg, row, dry, thr, ic, marks, done, base, last, now)
        except locks.Busy as e:
            _log("skip %s: session busy this pass (%s)" % (name, e))
        except Exception as e:      # one session's surprise never stops the others
            _log("error %s: %s: %s — skipped this pass" % (name, type(e).__name__, e))
    return acted


def main(argv: list) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "set":
        if len(rest) != 2 or rest[1] not in MODES:
            print("aia idle: set <name> off|remind|force", file=sys.stderr)
            return 2
        set_mode(rest[0], rest[1])
        _log("set %s %s" % (rest[0], rest[1]))
        print("%s: %s" % (rest[0], rest[1]))
        return 0
    if cmd == "unset":
        if len(rest) != 1:
            print("aia idle: unset <name>", file=sys.stderr)
            return 2
        set_mode(rest[0], None)
        _log("unset %s" % rest[0])
        print("%s: mark removed" % rest[0])
        return 0
    if cmd == "ls" and not rest:
        return ls(config.load())
    if cmd == "once" and rest in ([], ["--dry-run"]):
        return once(config.load(), bool(rest))
    if cmd == "check":
        dry, tokens = False, None
        while rest:
            a = rest.pop(0)
            if a == "--dry-run":
                dry = True
            elif a == "--tokens" and rest and rest[0].isdigit():
                tokens = int(rest.pop(0))
            else:
                print("aia idle: check [--tokens <N>] [--dry-run]", file=sys.stderr)
                return 2
        return check(config.load(), dry, tokens)
    print(__doc__.strip(), file=sys.stdout if not cmd else sys.stderr)
    return 0 if cmd in ("-h", "--help", "help") else 2
