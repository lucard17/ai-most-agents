"""Self-compaction (compact spec): `aia compact request|fire|type`.

request — from the session (Bash): check the home's context.md, find the session's own pane, write the request.
          With no argument the focus is read from the home's `focus.md` (the first file of the home: focus → context
          → log); an explicit argument still wins. Claude Code sessions and Codex roles (the mapped session of the
          role) both file a request; mcode prints the manual lines (no Stop hook there).
fire    — from the Stop hook: the request of this session, once, not stale → a detached child runs `type` after a delay.
type    — check the pane again, wait for an empty input, type `/compact <focus>`⏎ and `/wake-up <focus>`⏎; a background
          session is stopped and resumed with `/compact <focus>`, then with `/wake-up <focus>`. On a Codex role the
          input is Codex's composer: the bare `/compact` is picked from the slash-command popup with a Ctrl+Enter key
          event (a trailing focus would be sent as an ordinary message), then the wake-up waits for Codex's compaction event
          (`{"type":"compacted"}` in the rollout) before typing the wake-up skill mention with the focus. The focus of the last request is also kept in
          `compact/last-focus.json` — the brief for waking up must not live only in the summary.
Exit codes of request: 0 accepted; 2 usage; 3 nothing can type — the `/compact …` (or `/clear`) line is printed;
4 stale context.md.

action=clear (`aia clear request`, config compact.action or a session's ping.action): the same pipeline, but type types
`/clear`, waits for the new session id in the recipe (SessionStart:clear rewrites it and moves the home pin), then types
`/wake-up <focus>`; a background session is stopped and started fresh (no --resume) with `/wake-up <focus>`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time

from . import claude, codex, config, home, locks, opencode, procs, quiet, session_settings, state, terminal

C = "compact"


def _dir() -> str:
    return state.state_dir("compact")


def _log(msg: str) -> None:
    state.log(C, msg)


def _manual(why: str, focus: str, wake: bool = True, wake_word: str = "/wake-up ",
            action: str = "compact") -> int:
    print("aia compact: %s — run it yourself:" % why)
    if action == "clear":
        print("/clear")  # a fresh conversation; the focus goes on the wake-up line
    else:
        print("/compact" if wake_word.startswith("$") else "/compact " + focus)  # Codex TUI: bare /compact, no inline focus
    if wake:
        print(wake_word + focus)  # paste it after the compaction is done
    return 3


def _keep_focus(sid: str, title: str, focus: str) -> None:
    """The last focus passed, kept next to the log: the wake-up brief survives the request file and does not live
    only in the summary."""
    path = os.path.join(_dir(), "last-focus.json")
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"at": state.now(), "sid": sid, "title": title, "focus": focus}, f)
        os.replace(path + ".tmp", path)
    except OSError:
        pass  # a record, not a request: losing it must not fail the request


def _write(sid: str, req: dict) -> None:
    req.setdefault("at", state.now())
    path = os.path.join(_dir(), sid + ".json")
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(req, f)
    os.replace(path + ".tmp", path)
    try:
        os.unlink(os.path.join(_dir(), sid + BUSY))  # a new request supersedes a request left busy
    except OSError:
        pass
    quiet.open_window(sid, str(req.get("title") or ""), str(req.get("action") or "compact"))


def _home_focus(cfg: dict, sid: str) -> str:
    h = home.home_of(cfg, sid) if sid else None
    return home.focus_text(h) if h else ""


def _empty_focus() -> int:
    print("aia compact: empty focus — write focus.md in the work home (`aia home show`) or pass it: "
          "aia compact request \"<focus>\"", file=sys.stderr)
    return 2


def request(argv: list, action=None) -> int:
    wake = True
    if argv and argv[0] == "--no-wake":
        wake, argv = False, argv[1:]
    focus = " ".join(" ".join(argv).split())
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    cfg = None
    harness = ""
    title = ""
    if not sid:
        from . import mcode
        cfg = config.load()
        mrole = mcode.calling_role(cfg)
        if mrole and mcode.session_id(mrole):
            focus = focus or _home_focus(cfg, mcode.session_id(mrole) or "")
            if not focus:
                return _empty_focus()
            return _manual("mcode: no Stop hook in this harness — type /compact yourself after this turn (then /wake-up)",
                           focus, wake)
        crole = codex.calling_role(cfg)
        if crole and codex.session_id(crole):
            sid, harness, title = codex.session_id(crole) or "", "codex", crole
            focus = focus or _home_focus(cfg, sid)
        else:
            orole = opencode.calling_role(cfg)
            if orole and opencode.session_id(orole):
                sid, harness, title = opencode.session_id(orole) or "", "opencode", orole
                focus = focus or _home_focus(cfg, sid)
            else:
                if not focus:
                    return _empty_focus()
                return _manual("no CLAUDE_CODE_SESSION_ID (not called from a Claude Code session)", focus, wake,
                               action=action or "compact")
    if not focus:
        cfg = cfg or config.load()
        focus = _home_focus(cfg, sid)
    if not focus:
        return _empty_focus()
    codex_harness = harness == "codex"
    opencode_harness = harness == "opencode"
    wake_word = (codex.WAKE_SKILL + " ") if codex_harness else ("/wake-up " if not opencode_harness else "")
    cfg = cfg or config.load()
    cc = cfg["compact"]
    if codex_harness or opencode_harness:
        action = "compact"                 # Codex and OpenCode V2 have no /clear; the reset stays a compaction
    else:
        if not action:                     # a session's own ping.action wins over the config's compact.action
            from . import session_settings
            t0 = title or claude.session_title(sid)
            action = session_settings.ping_of(t0).get("action") if t0 else None
        action = action or cc.get("action") or "compact"
        if action not in ("compact", "clear"):
            action = "compact"
    bg = not codex_harness and not opencode_harness and (os.environ.get("AIA_FORCE_BG") == "1" or procs.in_background())
    cpid = procs.claude_ancestor()
    adapter_name = terminal.detect(dict(os.environ), cfg["terminal"].get("adapter", ""), cpid or os.getpid())
    if not bg and not adapter_name and not opencode_harness:
        return _manual("the session is not in tmux", focus, wake, wake_word, action)
    stale = home.context_stale(cfg, sid, repeat=True)
    if stale:
        print("aia compact: " + stale, file=sys.stderr)
        return 4
    title = title or claude.session_title(sid)
    if not title:
        return _manual("the session has no name (/rename) — its pane cannot be identified", focus, wake, wake_word,
                       action)
    _keep_focus(sid, title, focus)
    if bg:
        from . import recipe, restart
        try:  # in the turn: the session's own environment goes to the recipe, and a resume that would be refused is too
            recipe.refresh(cfg, sid, force=True)
            restart.return_program(cfg, procs.claude_ancestor(), recipe.read(title), title)
        except restart.Refused as e:
            print("aia compact: not accepted — the background resume would be refused. %s" % e, file=sys.stderr)
            return 1
        row = claude.by_sid(sid) or {}
        cwd = row.get("cwd") or cfg["_root"]
        req_bg = {"sid": sid, "bg": True, "cwd": cwd, "title": title, "focus": focus, "wake": wake}
        if action == "clear":
            req_bg["action"] = "clear"
        _write(sid, req_bg)
        _log("request %s bg cwd=%s title=%s wake=%s%s" % (sid, cwd, title, wake,
                                                          " action=clear" if action == "clear" else ""))
        if action == "clear":
            print("aia compact: request accepted — background session %r: after this turn it will be stopped and "
                  "started fresh (new conversation), then /wake-up." % title)
        else:
            print("aia compact: request accepted — background session %r: after this turn it will be stopped and resumed "
                  "with /compact%s." % (title, ", then /wake-up" if wake else ""))
        return 0
    if opencode_harness:
        req = {"sid": sid, "harness": "opencode", "title": title, "focus": focus, "wake": wake}
        _write(sid, req)
        _log("request %s opencode title=%s wake=%s" % (sid, title, wake))
        fire(sid)  # no Stop hook in OpenCode V2: the detached run waits for the session to be idle and uses the API
        print("aia compact: request accepted — opencode session %r; the compaction goes through the V2 API after this "
              "turn%s." % (title, ", then the wake-up skill" if wake else ""))
        return 0
    adapter = terminal.get(adapter_name, cfg, terminal.server_of(adapter_name, dict(os.environ)))
    pane = terminal.pane_of(adapter_name, dict(os.environ))
    patterns = cfg["terminal"].get("launcher_patterns") or []
    addr = terminal.find(adapter, pane, title, dict(os.environ), sid, patterns)
    if not addr:
        cand = []
        for s in adapter.live_sessions():
            t = adapter.pane_title(s, pane)
            if t is not None:
                cand.append("%s: %r" % (s, t))
        return _manual("pane %s %r is not found unambiguously in any %s session (panes with this id: %s)"
                       % (pane, title, adapter_name, "; ".join(cand) or "none"), focus, wake, wake_word, action)
    env_key = "TMUX_PANE"
    pid = procs.claude_ancestor(need_env={env_key: pane})
    req = dict(addr, sid=sid, title=title, focus=focus, wake=wake, pid=str(pid or ""),
               start=procs.start(pid) if pid else "")
    if codex_harness:
        req["harness"] = "codex"
    if action == "clear":
        req["action"] = "clear"
    _write(sid, req)
    _log("request %s %s=%s pane=%s title=%s pid=%s wake=%s%s%s" % (
        sid, adapter_name, addr["session"], pane, title, pid or "?", wake, " codex" if codex_harness else "",
        " action=clear" if action == "clear" else ""))
    if action == "clear":
        print("aia compact: request accepted — %s %s, pane %s %r; /clear will come by itself after this turn%s."
              % (adapter_name, addr["session"], pane, title, (", then " + wake_word.strip()) if wake else ""))
    else:
        print("aia compact: request accepted — %s %s, pane %s %r; /compact will come by itself after this turn%s."
              % (adapter_name, addr["session"], pane, title, (", then " + wake_word.strip()) if wake else ""))
    return 0


def fire(sid: str) -> int:
    """Stop hook. Never blocks, never fails."""
    if not sid:
        return 0
    req = os.path.join(_dir(), sid + ".json")
    if not os.path.isfile(req):
        return 0
    cfg = config.load()
    ttl = cfg["compact"]["ttl"]
    try:
        age = state.now() - os.stat(req).st_mtime
    except OSError:
        return 0
    if age > ttl:
        os.replace(req, req + ".stale")
        quiet.close(sid=sid)
        _log("fire %s: request older than %d s — not executed" % (sid, ttl))
        return 0
    try:
        os.replace(req, req + ".fired")  # one request — one run, even if Stop comes twice
    except OSError:
        return 0
    delay = cfg["compact"]["delay"]
    if _spawn_type(sid, delay):
        _log("fire %s: in %s s" % (sid, delay))
    return 0


def _spawn_type(sid: str, delay: float) -> bool:
    """Run the typing step: in this process in tests (`AIA_SYNC=1`), else a detached child. False — it did not start."""
    if os.environ.get("AIA_SYNC") == "1":  # tests: run in place
        type_(sid, delay)
        return True
    try:
        subprocess.Popen([sys.executable, "-m", "aia", "compact", "type", sid, "--delay", str(delay)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, close_fds=True,
                         env=dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p)))
    except OSError as e:
        _log("fire %s: cannot start the typing process: %s" % (sid, e))
        return False
    return True


BUSY = ".json.busy"


def _notify(cfg: dict, text: str) -> None:
    """Tell the role that receives engine alerts (`limits.notify_role`) through its ai-most inbox."""
    from . import deliver
    role = str((cfg.get("limits") or {}).get("notify_role") or "").strip()
    if role:
        deliver.inbox_put(role, text, sender="aia-compact")


def _orphaned_fired(d: str, now: float, ttl: float) -> list:
    """`<sid>.json.fired` files older than `ttl` without a newer `<sid>.json`: no live typing takes that long."""
    out = []
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for name in names:
        if not name.endswith(".json.fired"):
            continue
        try:
            if now - os.stat(os.path.join(d, name)).st_mtime > ttl:
                out.append(name)
        except OSError:
            pass
    return out


def _typing_alive(fired: str) -> bool:
    """A typing run holds its session's lock from typing /compact until /wake-up (it may wait minutes for the
    compaction): a held lock means the `.fired` request is in flight, not orphaned, however old its file is."""
    try:
        with open(fired, encoding="utf-8") as f:
            title = str(json.load(f).get("title") or "")
    except (OSError, ValueError):
        return False
    if not title:
        return False
    from . import locks
    try:
        with locks.session(title, wait=0, what="orphan check"):
            return False
    except locks.Busy:
        return True


def _person_wrote_after(sid: str, since: float) -> bool:
    """A person's prompt to the session later than `since` (the UserPromptSubmit hook keeps `{state}/prompt/<sid>`)."""
    try:
        with open(os.path.join(state.state_dir("prompt"), sid), encoding="utf-8") as f:
            return float(f.read().strip()) > since
    except (OSError, ValueError):
        return False


def retry_busy(cfg=None, rows=None, dry: bool = False) -> int:
    """Retry the requests left in `.busy`: the pane input held text when /compact had to be typed, so nothing was
    typed over. Called by the idle pass: while the request is younger than `compact.busy_ttl` (900 s) and its session
    is idle, typing is tried again; past that the request becomes `.expired` and `limits.notify_role` is told through
    the ai-most inbox. Returns how many were acted on (with dry: would be)."""
    cfg = cfg if cfg is not None else config.load()
    try:
        ttl = float(cfg["compact"].get("busy_ttl", 900))
    except (TypeError, ValueError):
        ttl = 900.0
    now = state.now()
    acted = 0
    d = _dir()
    for name in _orphaned_fired(d, now, ttl):  # a typing run that died: its request is `.busy` again
        if dry or _typing_alive(os.path.join(d, name)):
            continue
        try:
            os.replace(os.path.join(d, name), os.path.join(d, name[:-len(".fired")] + ".busy"))
            quiet.close(sid=name[:-len(".json.fired")])
            _log("retry %s: typing run left no result for over %d s — request back to .busy" % (name, int(ttl)))
        except OSError:
            pass
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return 0
    for name in names:
        if not name.endswith(BUSY):
            continue
        sid = name[:-len(BUSY)]
        path = os.path.join(d, name)
        if not sid or os.path.exists(os.path.join(d, sid + ".json.fired")):
            continue  # a typing run of this session is already in flight
        if os.path.exists(os.path.join(d, sid + ".json")):
            if not dry:
                try:
                    os.unlink(path)  # a newer request of the same session supersedes this one
                except OSError:
                    pass
            continue
        try:
            age = now - os.stat(path).st_mtime
            with open(path, encoding="utf-8") as f:
                req = json.load(f)
        except (OSError, ValueError):
            continue
        title = str(req.get("title") or sid)
        if age > ttl:
            if dry:
                print("%s: busy request expired" % title)
                acted += 1
                continue
            try:
                os.replace(path, path[:-len(".busy")] + ".expired")
            except OSError:
                continue
            quiet.close(sid=sid)
            _log("retry %s: input busy for %d s — request expired, /compact not typed" % (sid, int(age)))
            _notify(cfg, "Сжатие не запустилось: %s — /compact не напечатан (строка ввода в панели занята %d мин, "
                         "заявка истекла). Освободи ввод в панели или попроси /self-compact заново."
                         % (title, int(age // 60)))
            acted += 1
            continue
        try:
            filed = float(req.get("at"))
        except (TypeError, ValueError):
            filed = os.stat(path).st_mtime
        if _person_wrote_after(sid, filed):  # the request was decided before that talk: typing it now is stale
            if dry:
                print("%s: a person wrote after the request — superseded" % title)
                acted += 1
                continue
            try:
                os.replace(path, path[:-len(".busy")] + ".superseded")
            except OSError:
                continue
            quiet.close(sid=sid)
            _log("retry %s: a person wrote to the session after the request — superseded, /compact not typed" % sid)
            from . import deliver
            deliver.inbox_put(title, "Сжатие отложено: после заявки на /self-compact был разговор. Сожмись сама "
                                     "(/self-compact), когда закончишь текущее.", sender="aia-compact")
            acted += 1
            continue
        row = next((r for r in (rows or []) if r.get("sessionId") == sid), None)
        if row is not None and row.get("superseded_in"):
            if not dry:
                try:
                    os.replace(path, path[:-len(BUSY)] + ".superseded")
                except OSError:
                    pass
                quiet.close(sid=sid, title=str(req.get("title") or ""))
                _log("retry %s: continued in %s — old session superseded, request dropped"
                     % (sid, row["superseded_in"]))
            continue
        if row is not None and not claude.is_idle(row):
            continue  # a turn is running — try on the next pass
        if dry:
            print("%s: would type /compact again" % title)
            acted += 1
            continue
        fired = path[:-len(".busy")] + ".fired"
        try:
            os.replace(path, fired)
        except OSError:
            continue
        _log("retry %s: trying again (input was busy %d s ago)" % (sid, int(age)))
        quiet.open_window(sid, str(req.get("title") or ""), str(req.get("action") or "compact"))
        if not _spawn_type(sid, 0):
            try:
                os.replace(fired, path)
            except OSError:
                pass
            quiet.close(sid=sid)
            continue
        acted += 1
    return acted


def _compacted_mark(line: bytes) -> str:
    """What one rollout line after the typed /compact says: "compacted" — Codex's compaction event (a top-level
    `{"type":"compacted",…}` record, or an event_msg payload named `context_compacted` for older harnesses/fakes);
    "started" — the compaction turn began; "interrupted" — that turn was aborted (`turn_aborted`: a person stopped it —
    nothing will come); "ended" — it completed (`task_complete`) without a compaction event; anything else — "".
    A tool output that merely mentions the event's name is none of these."""
    try:
        o = json.loads(line)
    except ValueError:
        return ""
    t = o.get("type")
    if t == "compacted":
        return "compacted"
    if t == "event_msg":
        pt = (o.get("payload") or {}).get("type")
        if pt in ("compacted", "context_compacted"):
            return "compacted"
        if pt == "task_started":
            return "started"
        if pt == "turn_aborted":
            return "interrupted"
        if pt == "task_complete":
            return "ended"
    return ""


def _is_compacted_line(line: bytes) -> bool:
    return _compacted_mark(line) == "compacted"


def _wait_compacted(sid: str, offset: int, cc: dict, log) -> str:
    """Wait for Codex's compaction event after `offset` (the size before /compact). -> "compacted"; "interrupted" —
    the compaction turn was aborted after it started (a person stopped it; no event will come — do not hold the
    session's lock for the whole timeout); "ended" — that turn completed with no compaction event; "timeout"."""
    end = time.time() + float(cc.get("codex_compact_timeout", 600))
    poll = max(0.01, float(cc.get("poll") or 1))
    while True:
        p = codex.find_rollout(sid)
        if p:
            try:
                with open(p, "rb") as f:
                    f.seek(offset)
                    started = False   # every scan reads from `offset`: an ending before the turn's own start is an old turn's
                    for ln in f.read().splitlines():
                        mark = _compacted_mark(ln)
                        if mark == "compacted":
                            return "compacted"
                        if mark == "started":
                            started = True
                        elif mark in ("interrupted", "ended") and started:
                            return mark
            except OSError:
                pass
        left = end - time.time()
        if left <= 0:
            log("compacted event not seen in %s s" % cc.get("codex_compact_timeout", 600))
            return "timeout"
        time.sleep(min(poll, left))


CODEX_REFUSAL = "is disabled while a task is in progress"


def _codex_compact_refused(adapter, req: dict, before: str = "", tries: int = 3, pause: float = 0.4) -> bool:
    """A /compact that arrives while a Codex turn runs is refused: `'/compact' is disabled while a task is in
    progress.` (a fresh inbox event started the turn right after the Stop hook). Only a NEW refusal line counts — an
    older one left in the scrollback is not this refusal. No compaction event would come — the request goes back to
    .busy, where the idle pass retries it when the composer is free."""
    was = (before or "").count(CODEX_REFUSAL)
    for i in range(tries):
        try:
            scr = adapter.screen(req["session"], req["pane"]) or ""
        except Exception:
            scr = ""
        if scr.count(CODEX_REFUSAL) > was:
            return True
        if i + 1 < tries:
            time.sleep(pause)
    return False


def _type_codex(cfg: dict, req: dict, adapter, sid: str, cc: dict) -> str:
    """Type /compact into the Codex TUI, wait for the compaction event, then type the wake-up skill mention."""
    from . import deliver
    lg = lambda m: _log("type %s: %s (codex /compact)" % (sid, m))
    rollout = codex.find_rollout(sid)
    offset = 0
    if rollout:
        try:
            offset = os.path.getsize(rollout)
        except OSError:
            offset = 0
    try:
        before = adapter.screen(req["session"], req["pane"]) or ""
    except Exception:
        before = ""
    why = deliver.type_one(cfg, req, "/compact", lg, "codex", command=True)
    if why == "busy":
        _log("type %s: codex input busy — /compact not typed" % sid)
        return "busy"
    if why:
        _log("type %s: %s did not type (codex)" % (sid, req["adapter"]))
        return "failed"
    _log("type %s: typed /compact into %s %s (codex)" % (sid, req["session"], req["pane"]))
    if _codex_compact_refused(adapter, req, before):
        _log("type %s: codex refused /compact (a task is in progress) — request back to .busy" % sid)
        return "busy"
    if not req.get("wake"):
        return ""
    res = _wait_compacted(sid, offset, cc, _log)
    if res != "compacted":
        if res == "interrupted":
            _log("type %s: the compaction turn was interrupted — request back to .busy" % sid)
            return "busy"
        if res == "ended":
            _log("type %s: the compaction turn ended without a compaction event — request back to .busy" % sid)
            return "busy"
        _log("type %s: wake-up not typed (codex, no compaction event)" % sid)
        return "failed"
    time.sleep(float(cc.get("wake_delay") or 0))
    lg = lambda m: _log("type %s: %s (codex wake-up)" % (sid, m))
    if not deliver.type_one(cfg, req, codex.WAKE_SKILL + " " + req["focus"], lg, "codex"):
        _log("type %s: wake-up queued (codex)" % sid)
    else:
        _log("type %s: wake-up not typed (codex)" % sid)
    return ""


def _type_opencode(cfg: dict, req: dict, sid: str, cc: dict) -> str:
    """OpenCode V2: wait until the session is idle, request compaction through the service API, wait for it to finish
    (`compactionCount` grows in the context usage), then send the wake-up skill with the brief through the prompt API."""
    title = req.get("title") or ""
    poll = max(0.05, float(cc.get("poll") or 1))
    end = time.time() + float(cc.get("opencode_wait_timeout", 120))
    while True:
        st, why = opencode.status(cfg, title)
        if st == "idle":
            break
        if st == "unknown":
            _log("type %s: opencode status unknown (%s) — trying to compact anyway" % (sid, why))
            break
        if time.time() >= end:
            _log("type %s: opencode session stayed %s (%s) — compaction not requested" % (sid, st, why))
            return "busy"
        time.sleep(poll)
    base = opencode.session_usage(cfg, sid)
    base_count = 0
    base_compacted = False
    if isinstance(base, dict):
        if isinstance(base.get("compactionCount"), int):
            base_count = base["compactionCount"]
        base_compacted = bool(base.get("compacted"))
    code, _ = opencode.session_compact(cfg, sid, "queue")
    if not (200 <= code < 300):
        _log("type %s: opencode compact not accepted (HTTP %s)" % (sid, code))
        return "failed"
    _log("type %s: opencode compaction requested" % sid)
    end = time.time() + float(cc.get("opencode_compact_timeout", 600))
    while True:
        u = opencode.session_usage(cfg, sid)
        if isinstance(u, dict):
            cnt = u.get("compactionCount")
            if isinstance(cnt, int) and cnt > base_count:
                break
            if base_count == 0 and not base_compacted and u.get("compacted") is True:
                break
        if time.time() >= end:
            _log("type %s: opencode compaction not seen in %s s" % (sid, cc.get("opencode_compact_timeout", 600)))
            return "failed"
        time.sleep(poll)
    _log("type %s: opencode compacted" % sid)
    if not req.get("wake"):
        return ""
    time.sleep(float(cc.get("wake_delay") or 0))
    code, _ = opencode.wake_prompt(cfg, sid, req.get("focus") or "")
    if 200 <= code < 300:
        _log("type %s: opencode wake-up queued" % sid)
        return ""
    _log("type %s: opencode wake-up not queued (HTTP %s)" % (sid, code))
    return "failed"


def type_(sid: str, delay: float = 0) -> int:
    """The typing step. An exception in it must not leave `<sid>.json.fired` behind (the detached child's stderr goes
    nowhere): it is logged and the request goes back to `.busy`, where the idle pass retries it or lets it expire."""
    try:
        return _type_run(sid, delay)
    except Exception as e:
        _log("type %s: failed with %s: %s — request back to .busy" % (sid, type(e).__name__, e))
        fired = os.path.join(_dir(), sid + ".json.fired")
        try:
            os.replace(fired, fired[:-len(".fired")] + ".busy")
        except OSError:
            pass
        quiet.close(sid=sid)
        return 1


def _type_run(sid: str, delay: float = 0) -> int:
    if delay:
        time.sleep(float(delay))
    path = os.path.join(_dir(), sid + ".json.fired")
    try:
        with open(path, encoding="utf-8") as f:
            req = json.load(f)
    except (OSError, ValueError):
        _log("type %s: no request" % sid)
        return 0
    cfg = config.load(req.get("cwd") or None) if req.get("bg") else config.load()
    cc = cfg["compact"]

    def done(suffix: str = "", keep: bool = False) -> int:
        if not keep:
            quiet.close(sid=sid, title=str(req.get("title") or ""))
        if suffix:
            os.replace(path, path.replace(".fired", "." + suffix))
        else:
            os.unlink(path)
        return 0

    row = claude.by_sid(sid)
    if row and row.get("superseded_in"):
        _log("type %s: superseded — continued in %s; not typing into the old one" % (sid, row["superseded_in"]))
        return done("superseded")
    name = req.get("title") or sid
    wait = float(cc["busy_tries"]) * float(cc["busy_pause"])
    try:
        with locks.session(name, wait, "compact typing into " + name):
            if req.get("bg"):
                return done(_type_bg(cfg, req))
            if req.get("harness") == "opencode":
                return done(_type_opencode(cfg, req, sid, cc))
            adapter = terminal.get(req["adapter"], cfg, req.get("server", ""))
            patterns = cfg["terminal"].get("launcher_patterns") or []
            if not terminal.still_same(adapter, req, req["title"], req.get("pid", ""), req.get("start", ""), sid, patterns):
                _log("type %s: pane %s %r in %s is no longer the same — not typing" % (sid, req["pane"], req["title"],
                                                                                       req["session"]))
                return done("failed")
            if req.get("harness") == "codex":
                return done(_type_codex(cfg, req, adapter, sid, cc))
            if (req.get("action") or "compact") == "clear":
                return done(_type_clear(cfg, req, adapter, sid, cc))
            from . import deliver
            lg = lambda m: _log("type %s: %s (/compact)" % (sid, m))
            why = deliver.type_one(cfg, req, "/compact " + req["focus"], lg)
            if why == "busy":
                _log("type %s: input busy — /compact not typed" % sid)
                return done("busy")
            if why:
                _log("type %s: %s did not type" % (sid, req["adapter"]))
                return done("failed")
            _log("type %s: typed into %s %s" % (sid, req["session"], req["pane"]))
            if req.get("wake"):
                time.sleep(cc["wake_delay"])  # /compact must leave the input line first, or the two glue together
                lg = lambda m: _log("type %s: %s (/wake-up)" % (sid, m))
                if not deliver.type_one(cfg, req, "/wake-up " + req["focus"], lg):
                    _log("type %s: /wake-up queued" % sid)
                else:
                    _log("type %s: /wake-up not typed" % sid)
            # the typed /wake-up waits in the input while the compaction runs: the quiet window stays open until the
            # session's own start after the compaction (or its next prompt) closes it
            return done(keep=bool(req.get("wake")))
    except locks.Busy as e:
        _log("type %s: session %s is busy (%s) — request to .busy" % (sid, name, e))
        return done("busy")


def _type_clear(cfg: dict, req: dict, adapter, sid: str, cc: dict) -> str:
    """Type /clear into the pane, wait for the new session id (recipe rewritten by SessionStart:clear), type /wake-up."""
    from . import deliver
    lg = lambda m: _log("type %s: %s (/clear)" % (sid, m))
    why = deliver.type_one(cfg, req, "/clear", lg)
    if why == "busy":
        _log("type %s: input busy — /clear not typed" % sid)
        return "busy"
    if why:
        _log("type %s: %s did not type (/clear)" % (sid, req["adapter"]))
        return "failed"
    _log("type %s: typed /clear into %s %s" % (sid, req["session"], req["pane"]))
    if not req.get("wake"):
        return ""
    from . import launch_plan
    new = launch_plan.wait_sid(req.get("title") or "", after=sid, seconds=float(cc.get("clear_timeout", 60)),
                               poll=max(0.05, float(cc.get("poll") or 1)),
                               log=lambda m: _log("type %s: %s" % (sid, m)))
    if not new:
        _log("type %s: /wake-up not typed (no new session id)" % sid)
        return "failed"
    _log("type %s: new session id %s" % (sid, new))
    time.sleep(float(cc.get("wake_delay") or 0))
    lg = lambda m: _log("type %s: %s (/wake-up)" % (sid, m))
    if not deliver.type_one(cfg, req, "/wake-up " + req["focus"], lg):
        _log("type %s: /wake-up queued" % sid)
        return ""
    _log("type %s: /wake-up not typed" % sid)
    return "failed"


def _bg_state(sid: str):
    row = claude.by_sid(sid)
    if not row or row.get("status") is None:
        return None, "gone"
    return row, row.get("status")


def _bg_wait(sid: str, want: str, seconds: float, poll: float) -> bool:
    end = time.time() + seconds
    while True:
        _, st = _bg_state(sid)
        if st == want:
            return True
        if time.time() >= end:
            return False
        time.sleep(poll)


def relaunch_bg(cfg: dict, sid: str, cwd: str, name: str, prompt: str, log, model: str = "", force: bool = False,
                fresh: bool = False) -> str:
    """Stop an idle background session after its turn and resume it with `prompt`. Returns the NEW session id ("" on
    failure); the home pin follows it. `force`: do not wait for idle — stop it even mid-turn (blocked, working).
    `fresh`: do not resume the conversation — start a new one with `prompt` (the /clear of a background session)."""
    cc = cfg["compact"]
    orig = sid
    row0 = claude.by_sid(sid)
    if row0 and row0.get("superseded_in"):
        log("refused: session %s was continued in %s — the old one is superseded, not resumed"
            % (sid, row0["superseded_in"]))
        return ""
    from . import launch_plan, recipe, restart, session_move
    try:  # the program of the return is decided once, from the live process, before it is stopped
        pid0 = (claude.by_sid(sid) or {}).get("pid")
        program = launch_plan.return_program(cfg, pid0, recipe.read(name), name)
        identity = launch_plan.return_identity(cfg, pid0, recipe.read(name), name)
    except launch_plan.Refused as e:
        log("refused: %s" % e)
        restart.tell_person(cfg, name, sid, str(e))
        return ""
    try:  # desired vs actual before the old session is stopped: a newer/equal target copy refuses here
        session_move.reconcile(cfg, name, program, False, log, sid=sid, cwd=cwd, files=False,
                               reset_model=not model)
    except session_move.MoveError as e:
        log("refused: %s" % e)
        restart.tell_person(cfg, name, sid, str(e))
        return ""
    for attempt in (1, 2):
        row, st0 = _bg_state(sid)
        if st0 != "gone":                  # a closed session (no live row) is simply resumed
            if not force and not _bg_wait(sid, "idle", cc["bg_idle_timeout"], cc["poll"]):
                log("background session did not become idle — not touching it")
                return ""
            row, _ = _bg_state(sid)
            try:
                claude.stop(row or sid[:8])
            except (OSError, subprocess.SubprocessError):
                pass
            if not _bg_wait(sid, "gone", 60, cc["poll"]):
                log("claude stop did not stop the session")
                return ""
        from . import transcript
        arch = transcript.trim(sid, known_dead=True)
        if arch:
            log("archived the prefix of the transcript before its last compaction: %s" % arch)
        try:  # the old process is gone: the files follow the target provider now
            session_move.reconcile(cfg, name, program, False, log, sid=sid, cwd=cwd, files=True, warn=False,
                                   reset_model=not model)
        except session_move.MoveError as e:
            log("refused: %s" % e)
            return ""
        # what to run is decided in launch_plan, as `aia tab bg` and the return of a restart decide it: the role of the
        # recipe (`--agent`; a fresh start has no transcript to carry it), `-n`, the person's extras, the one `--settings`
        built_plan = launch_plan.bg_plan(cfg, name, recipe.read(name), program=program, identity=identity, cwd=cwd,
                                         prompt=prompt, resume="" if fresh else sid, model=model)
        built = built_plan.built
        if built.errors:
            log("launch refused: %s" % "; ".join(built.errors))
            return ""
        for w in built.warnings:
            log(w)
        args = built_plan.argv
        try:
            env = None
            if cfg.get("restart", {}).get("fresh_env", True):
                from . import freshenv
                env = freshenv.build(cfg, {"PATH": os.environ.get("PATH", "")}, dict(os.environ))
                for k in ("AIA_CLAUDE", "AIA_TEST_DIR", "AIA_PROC"):  # the plugin's own overrides (tests, opt-in)
                    if k in os.environ:
                        env[k] = os.environ[k]
            if program == "claude" and not identity:  # plain claude must not inherit the provider of whoever runs this
                from . import freshenv
                env = freshenv.without_provider(env if env is not None else freshenv.without_markers(dict(os.environ)))
            ok = claude.run(args, timeout=60, cwd=cwd, env=env, env_add=built_plan.env_add or None,
                            program=built_plan.program).returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False
        if ok:
            new = launch_plan.wait_sid(name, tries=int(os.environ.get("AIA_SPAWN_TRIES") or 20), poll=cc["poll"])
            if new and (not fresh or new != orig):
                moved = home.rebind(cfg, orig, new)
                log("id %s → %s%s" % (orig, new, ", pin: " + moved if moved else ""))
                return new
            log("after %s there is no session %r" % ("--resume" if not fresh else "fresh start", name))
            return ""
        log("%s %r refused (attempt %d)" % ("fresh start" if fresh else "--resume", prompt.split(" ")[0], attempt))
        other = launch_plan.wait_sid(name, tries=1, poll=0)  # someone else resumed it meanwhile — continue with that one
        if other:
            sid = other
    return ""


def _type_bg(cfg: dict, req: dict) -> str:
    sid, cc = req["sid"], cfg["compact"]
    log = lambda m: _log("type %s: %s" % (sid, m))
    if (req.get("action") or "compact") == "clear":
        log("background — clearing: stopping and starting a fresh session")
        new = relaunch_bg(cfg, sid, req["cwd"], req["title"], "/wake-up " + req["focus"], log, fresh=True)
        log("background — fresh session, id %s" % new if new else "background clear failed")
        return "" if new else "failed"
    n0 = claude.boundaries(sid)
    cur = relaunch_bg(cfg, sid, req["cwd"], req["title"], "/compact " + req["focus"], log)
    if not cur:
        return "failed"
    log("background — resumed with /compact, new id %s" % cur)
    end = time.time() + cc["bg_compact_timeout"]
    while claude.boundaries(cur) <= n0:  # the new transcript is a copy: old boundaries are already in it
        if time.time() >= end:
            log("no compaction boundary in the transcript — /wake-up not sent")
            return "failed"
        time.sleep(cc["poll"])
    log("background — compacted")
    if req.get("wake"):
        new = relaunch_bg(cfg, cur, req["cwd"], req["title"], "/wake-up " + req["focus"], log)
        log("/wake-up queued, id %s" % new if new else "/wake-up not sent")
    return ""


def clear_main(argv: list) -> int:
    """`aia clear request [...]` — a self-compaction request with action=clear (/clear instead of /compact)."""
    if argv and argv[0] == "request":
        return request(argv[1:], action="clear")
    print(__doc__)
    return 2


def main(argv: list) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd == "request":
        return request(rest)
    if cmd == "fire":
        return fire(rest[0] if rest else "")
    if cmd == "type":
        delay = 0.0
        if "--delay" in rest:
            i = rest.index("--delay")
            delay = float(rest[i + 1])
            rest = rest[:i] + rest[i + 2:]
        return type_(rest[0] if rest else "", delay)
    print(__doc__)
    return 2
