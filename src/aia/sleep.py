"""Nightly sleep pass (stage sleep-timer): roles with a persistent work home run /sleep inside the night window.

  aia sleep once [--dry-run]   one pass (a timer runs it every 5 minutes; outside the window it does nothing)
  aia sleep ls                 the roles with a persistent home: live/closed, tonight's mark, the home

The window is config `sleep.window` ("HH:MM-HH:MM", local time, may cross midnight). One run per role per night: the mark
lives in the durable data dir (`sleep/done.json`). A role has a persistent home when its session id has a pin
(`aia home`, the pin file `{data}/pins/{session_id}`); an mcode role can also name it with `--home <dir>` in its wake-list
entry. A live role is nudged only while idle — through the ai-most dispatcher (`aimost inbox put`), else its pane; a closed
Claude role is resumed in the background with `--resume <id> /ai-most-agents:sleep` when its wake-list entry has
`relaunch = "on"` (as a wake raises a closed role); a closed mcode role runs `mcode exec … --session <id> /sleep`
detached, also only with `relaunch = "on"`. A Codex role (`adapter = "codex"`, wake list `-C <dir>` and flags) is
nudged through the dispatcher with the skill mention `$ai-most-agents:sleep` while live and idle, and a closed one with
`relaunch = "on"` runs `codex exec resume <id> $ai-most-agents:sleep` detached in its cwd with `AIMOST_ROLE` (the TUI's
`-C`/`--no-daemon` are dropped; `-c`, `-m` and the bypass flag are kept). An OpenCode role (`adapter = "opencode"`) is
nudged through the dispatcher (else through the V2 prompt API with the `sleep` skill attached) while live and idle, and
a closed one with `relaunch = "on"` is woken through the V2 prompt API with the `sleep` skill. Busy and non-idle roles
are skipped and tried again at the next tick inside the window.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from typing import Optional

from . import claude, codex, compact, config, deliver, home, locks, mcode, opencode, recipe, state

C = "sleep"
CLAUDE_SKILL = "/ai-most-agents:sleep"
MCODE_SKILL = "/sleep"
CODEX_SKILL = "$ai-most-agents:sleep"
CODEX_EXEC_VALUE = {"-c", "--config", "-m", "--model", "--enable", "--disable"}
CODEX_EXEC_FLAGS = {"--dangerously-bypass-approvals-and-sandbox", "--skip-git-repo-check",
                    "--dangerously-bypass-hook-trust"}
WINDOW_RE = re.compile(r"^\s*([01]?\d|2[0-3]):([0-5]\d)\s*-\s*([01]?\d|2[0-3]):([0-5]\d)\s*$")


def _dir() -> str:
    return state.data_dir(C)


def _load(name: str) -> dict:
    try:
        with open(os.path.join(_dir(), name), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(name: str, data: dict) -> None:
    path = os.path.join(_dir(), name)
    locks.atomic_write(path, json.dumps(data, indent=1, sort_keys=True))


def _update(name: str, fn) -> None:
    """Read-modify-write of a state file under the `sleep-state` lock; `fn(data)` returns the new dict or None."""
    with locks.held("sleep-state", 10, "update " + name):
        d = _load(name)
        r = fn(d)
        _save(name, d if r is None else r)


def _log(msg: str) -> None:
    state.log(C, msg)


def parse_window(text) -> tuple:
    """(start, end) in minutes from midnight; raises ValueError on a bad or empty window."""
    m = WINDOW_RE.match(str(text or ""))
    if not m:
        raise ValueError("sleep.window must be HH:MM-HH:MM, got %r" % (text,))
    a = int(m.group(1)) * 60 + int(m.group(2))
    b = int(m.group(3)) * 60 + int(m.group(4))
    if a == b:
        raise ValueError("sleep.window is empty (%r)" % (text,))
    return a, b


def _minutes(now: float) -> int:
    lt = time.localtime(now)
    return lt.tm_hour * 60 + lt.tm_min


def in_window(now: float, win: tuple) -> bool:
    a, b = win
    cur = _minutes(now)
    return a <= cur < b if a < b else (cur >= a or cur < b)


def night_key(now: float, win: tuple) -> str:
    """The date of the night a moment belongs to (a window crossing midnight keeps its start date)."""
    a, b = win
    ts = now - 86400 if (a > b and _minutes(now) < b) else now
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def _arg_value(args: list, flag: str) -> str:
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            return str(args[i + 1])
        if a.startswith(flag + "="):
            return a[len(flag) + 1:]
    return ""


def _wake_entries_path(path: str) -> dict:
    """{role: {"adapter", "relaunch"}} of a wake list file."""
    try:
        import tomllib
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except (OSError, ValueError, ImportError):
        return {}
    out = {}
    for e in data.get("entry") if isinstance(data, dict) else []:
        if isinstance(e, dict) and isinstance(e.get("name"), str) and e["name"] not in out:
            out[e["name"]] = {"adapter": str(e.get("adapter") or "claude"), "relaunch": str(e.get("relaunch") or "")}
    return out


def _wake_entries(cfg: dict) -> dict:
    """{role: {"adapter", "relaunch"}} of the ai-most wake list — the registry's rule for raising a closed role."""
    return _wake_entries_path(mcode.wake_list_path(cfg))


def roles(cfg: dict) -> list:
    """Roles with a persistent home: [{name, kind: claude|mcode|codex, sid, cwd, home, live?, live_mcode?,
    live_codex?, entry?, recipe?, wake?}]. A wake-list entry with `adapter = "codex"` or `"mcode"` decides the role's kind:
    a stale Claude recipe of the same name (a role moved from Claude to Codex) does not shadow it."""
    out, seen = [], set()
    live = claude.live()
    wake = _wake_entries(cfg)
    creg = codex.roles(cfg)
    oreg = opencode.roles(cfg)
    mreg = mcode.roles(cfg)
    codex_wake = _wake_entries_path(codex.wake_list_path(cfg))
    try:
        names = sorted(n[:-5] for n in os.listdir(state.data_dir("recipes")) if n.endswith(".json"))
    except OSError:
        names = []
    for name in names:
        if name in creg or name in oreg or name in mreg:
            continue
        rec = recipe.read(name)
        if not rec:
            continue
        row = next((r for r in live if r.get("name") == name), None)
        sid = str((row or {}).get("sessionId") or rec.get("session_id") or "")
        home_path = home.home_of(cfg, sid) if sid else None
        if not home_path and rec.get("session_id"):
            home_path = home.home_of(cfg, str(rec["session_id"]))
        if not home_path:
            continue
        out.append({"name": name, "kind": "claude", "sid": sid,
                    "cwd": rec.get("cwd") or (row or {}).get("cwd") or cfg["_root"], "home": home_path,
                    "live": row, "recipe": rec, "wake": wake.get(name) or {}})
        seen.add(name)
    for row in live:                                   # a live pinned session with no recipe file yet
        name = row.get("name") or ""
        if not name or name in seen or name in creg or name in oreg or name in mreg:
            continue
        sid = str(row.get("sessionId") or "")
        home_path = home.home_of(cfg, sid) if sid else None
        if not home_path:
            continue
        out.append({"name": name, "kind": "claude", "sid": sid, "cwd": row.get("cwd") or cfg["_root"],
                    "home": home_path, "live": row, "recipe": recipe.read(name), "wake": wake.get(name) or {}})
        seen.add(name)
    for name, entry in sorted(mcode.roles(cfg).items()):
        if name in seen or name in creg or name in oreg:
            continue
        sid = mcode.session_id(name) or ""
        home_path = home.home_of(cfg, sid) if sid else None
        if not home_path:
            raw = _arg_value(entry.get("args") or [], "--home")
            home_path = os.path.expanduser(raw) if raw else None
        if not home_path:
            continue
        out.append({"name": name, "kind": "mcode", "sid": sid, "cwd": entry.get("cwd") or cfg["_root"],
                    "home": home_path, "live_mcode": bool(mcode.windows(cfg, name)), "entry": entry})
        seen.add(name)
    for name, entry in sorted(creg.items()):
        if name in seen:
            continue
        sid = codex.session_id(name) or ""
        home_path = home.home_of(cfg, sid) if sid else None
        if not home_path:
            continue
        out.append({"name": name, "kind": "codex", "sid": sid, "cwd": entry.get("cwd") or cfg["_root"],
                    "home": home_path, "live_codex": bool(codex.windows(cfg, name)), "entry": entry,
                    "wake": codex_wake.get(name) or {}})
        seen.add(name)
    for name, entry in sorted(oreg.items()):
        if name in seen:
            continue
        sid = opencode.session_id(name) or ""
        home_path = home.home_of(cfg, sid) if sid else None
        if not home_path:
            continue
        out.append({"name": name, "kind": "opencode", "sid": sid, "cwd": entry.get("cwd") or cfg["_root"],
                    "home": home_path, "live_opencode": bool(opencode.windows(cfg, name)), "entry": entry})
        seen.add(name)
    return out


def _say(name: str, kind: str) -> str:
    skill = {"mcode": MCODE_SKILL, "codex": CODEX_SKILL, "opencode": "/sleep"}.get(kind, CLAUDE_SKILL)
    return ("aia sleep → %s: ночная уборка — выполни sleep (skill sleep: дом и память роли); итог — «## Sleep <дата>» "
            "в context.md." % name if kind == "opencode" else
            "aia sleep → %s: ночная уборка — выполни %s (дом и память роли); итог — «## Sleep <дата>» в context.md."
            % (name, skill))


def _mcode_exec(cfg: dict, r: dict, log) -> tuple:
    name, entry = r["name"], r["entry"]
    argv = ["mcode", "exec"] + [str(a) for a in (entry.get("args") or [])] + ["--session", r["sid"], MCODE_SKILL]
    out_path = os.path.join(state.state_dir(), "sleep-mcode-%s.log" % name)
    try:
        with open(out_path, "ab") as out:
            p = subprocess.Popen(argv, cwd=r["cwd"], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                 start_new_session=True, close_fds=True)
    except OSError as e:
        return False, "mcode exec did not start (%s)" % e
    log("mcode exec started, pid %d" % p.pid)
    return True, "mcode exec (pid %d)" % p.pid


def _codex_exec_argv(entry: dict, sid: str, prompt: str) -> list:
    """`codex exec resume` takes no `-C`/`--cd` or `--no-daemon` (the cwd comes from the child's working directory):
    keep only the flags it accepts, plus the session id and the skill mention."""
    args = [str(a) for a in (entry.get("args") or [])]
    kept: list = []
    i = 0
    while i < len(args):
        a = args[i]
        flag = a.split("=", 1)[0] if a.startswith("--") and "=" in a else a
        if flag in CODEX_EXEC_VALUE:
            if a.startswith("--") and "=" in a:
                kept.append(a)
                i += 1
            elif i + 1 < len(args):
                kept += [a, args[i + 1]]
                i += 2
            else:
                i += 1
            continue
        if a in CODEX_EXEC_FLAGS:
            kept.append(a)
        i += 1
    return ["codex", "exec", "resume"] + kept + [sid, prompt]


def _codex_exec(r: dict, log) -> tuple:
    name, entry = r["name"], r["entry"]
    argv = _codex_exec_argv(entry, r["sid"], CODEX_SKILL)
    out_path = os.path.join(state.state_dir(), "sleep-codex-%s.log" % name)
    env = dict(os.environ, AIMOST_ROLE=name)
    try:
        with open(out_path, "ab") as out:
            p = subprocess.Popen(argv, cwd=r["cwd"], env=env, stdin=subprocess.DEVNULL, stdout=out,
                                 stderr=subprocess.STDOUT, start_new_session=True, close_fds=True)
    except OSError as e:
        return False, "codex exec did not start (%s)" % e
    log("codex exec started, pid %d" % p.pid)
    return True, "codex exec (pid %d)" % p.pid


def _act(cfg: dict, r: dict, dry: bool, log) -> tuple:
    """(True/False/None, what): acted / failed / skipped (not idle or nothing to raise)."""
    name, kind = r["name"], r["kind"]
    if kind == "claude":
        if (r.get("wake") or {}).get("adapter") == "codex":
            return None, "wake list adapter is codex, not a Claude role — skipped"
        row = r.get("live")
        if row:
            if not claude.is_idle(row):
                return None, "busy (%s)" % claude.busy_why(row)
            if dry:
                return True, "nudge"
            how = deliver.deliver(cfg, row, _say(name, "claude"), log, sender="aia-sleep")
            return (True, "nudge via %s" % how) if how else (False, "nowhere to deliver")
        if (r.get("wake") or {}).get("relaunch") != "on" or (r.get("wake") or {}).get("adapter") == "mcode":
            return None, "closed, wake list relaunch is not on"
        if not r.get("sid"):
            return None, "closed, no session id"
        if dry:
            return True, "resume"
        new = compact.relaunch_bg(cfg, r["sid"], r["cwd"], name, CLAUDE_SKILL, log)
        return (True, "resumed (id %s)" % new) if new else (False, "resume failed — see the log")
    # codex
    if kind == "codex":
        if r.get("live_codex"):
            st, why = codex.status(name)
            if st != "idle":
                return None, "not idle (%s)" % why
            if dry:
                return True, "nudge"
            bridge = deliver.aimost()
            if not bridge:
                return False, "no ai-most bridge — nowhere to deliver"
            try:
                rc = subprocess.run([bridge, "inbox", "put", name, _say(name, "codex"), "--from", "aia-sleep",
                                     "--kind", "message"], stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=20).returncode
            except (OSError, subprocess.SubprocessError):
                rc = 1
            return (True, "nudge via aimost") if rc == 0 else (False, "aimost inbox put failed")
        if (r.get("wake") or {}).get("relaunch") != "on":
            return None, "closed, wake list relaunch is not on"
        if not r.get("sid"):
            return None, "closed, no session id"
        if dry:
            return True, "codex exec"
        return _codex_exec(r, log)
    if kind == "opencode":
        if r.get("live_opencode"):
            st, why = opencode.status(cfg, name)
            if st != "idle":
                return None, "not idle (%s)" % why
            if dry:
                return True, "nudge"
            bridge = deliver.aimost()
            if bridge:
                try:
                    rc = subprocess.run([bridge, "inbox", "put", name, _say(name, "opencode"), "--from", "aia-sleep",
                                         "--kind", "message"], stdin=subprocess.DEVNULL, capture_output=True,
                                        timeout=20).returncode
                except (OSError, subprocess.SubprocessError):
                    rc = 1
                if rc == 0:
                    return True, "nudge via aimost"
            code, _ = opencode.skill_prompt(cfg, r["sid"], "sleep", _say(name, "opencode"), source="sleep")
            return (True, "nudge via api") if 200 <= code < 300 else (False, "nowhere to deliver")
        if (r["entry"].get("relaunch") or "") != "on":
            return None, "closed, wake list relaunch is not on"
        if not r.get("sid"):
            return None, "closed, no session id"
        if dry:
            return True, "api sleep"
        if not opencode.ensure_service(cfg):
            return False, "V2 service did not come up"
        code, _ = opencode.skill_prompt(cfg, r["sid"], "sleep", _say(name, "opencode"), source="sleep")
        return (True, "woken via api") if 200 <= code < 300 else (False, "prompt API refused (HTTP %s)" % code)
    # mcode
    if r.get("live_mcode"):
        st, why = mcode.status(name)
        if st != "idle":
            return None, "not idle (%s)" % why
        if dry:
            return True, "nudge"
        bridge = deliver.aimost()
        if not bridge:
            return False, "no ai-most bridge — nowhere to deliver"
        try:
            rc = subprocess.run([bridge, "inbox", "put", name, _say(name, "mcode"), "--from", "aia-sleep",
                                 "--kind", "message"], stdin=subprocess.DEVNULL, capture_output=True, timeout=20).returncode
        except (OSError, subprocess.SubprocessError):
            rc = 1
        return (True, "nudge via aimost") if rc == 0 else (False, "aimost inbox put failed")
    if (r["entry"].get("relaunch") or "") != "on":
        return None, "closed, wake list relaunch is not on"
    if not r.get("sid"):
        return None, "closed, no session id"
    if dry:
        return True, "mcode exec"
    return _mcode_exec(cfg, r, log)


def _pass(cfg: dict, dry: bool) -> int:
    try:
        win = parse_window((cfg.get(C) or {}).get("window"))
    except ValueError as e:
        print("aia sleep: %s" % e)
        return -1
    now = state.now()
    if not in_window(now, win):
        return 0
    night = night_key(now, win)
    done, seen = _load("done.json"), _load("seen.json")
    acted = 0
    for r in roles(cfg):
        name = r["name"]
        if done.get(name) == night:
            continue
        log = lambda m, n=name: _log("%s: %s" % (n, m))
        try:      # one session at a time: not while it restarts, compacts or is typed into; one role's error is its own
            with locks.session(name, 0, "sleep of " + name):
                ok, what = _act(cfg, r, dry, log)
        except locks.Busy as e:
            _log("skip %s: session busy this pass (%s)" % (name, e))
            continue
        except Exception as e:
            _log("error %s: %s: %s — skipped this pass" % (name, type(e).__name__, e))
            continue
        if ok is None:
            key = night + "|" + what
            if seen.get(name) != key:
                if dry:
                    print("%s: skip — %s" % (name, what))
                else:
                    _log("skip %s: %s" % (name, what))
                    seen[name] = key
                    _update("seen.json", lambda d, n=name, k=key: d.update({n: k}) or
                            {a: v for a, v in d.items() if v.startswith(night + "|")})
            continue
        if not ok:
            key = night + "|fail|" + what
            if not dry and seen.get(name) == key:
                continue
            _log("fail %s: %s" % (name, what))
            if dry:
                print("%s: fail — %s" % (name, what))
            else:
                seen[name] = key
                _update("seen.json", lambda d, n=name, k=key: d.update({n: k}) or
                        {a: v for a, v in d.items() if v.startswith(night + "|")})
            continue
        if dry:
            print("%s: would %s (%s)" % (name, what, r["home"]))
            acted += 1
            continue
        log(what)
        done[name] = night
        _update("done.json", lambda d, n=name: d.update({n: night}) or {a: v for a, v in d.items() if v == night})
        print("%s: %s" % (name, what))
        acted += 1
    return acted


def ls(cfg: dict, now: Optional[float] = None) -> int:
    try:
        win = parse_window((cfg.get(C) or {}).get("window"))
    except ValueError as e:
        print("aia sleep: %s" % e)
        return 2
    now = state.now() if now is None else now
    done = _load("done.json")
    night = night_key(now, win) if win else ""
    for r in roles(cfg):
        if r["kind"] == "claude":
            row = r.get("live")
            what = "live, " + ("idle" if claude.is_idle(row) else claude.busy_why(row)) if row else "closed"
        elif r["kind"] == "mcode":
            what = ("live, " + mcode.status(r["name"])[0]) if r.get("live_mcode") else (
                "closed" if (r["entry"].get("relaunch") or "") == "on" else "closed (relaunch off)")
        elif r["kind"] == "opencode":
            what = ("live, " + opencode.status(cfg, r["name"])[0]) if r.get("live_opencode") else (
                "closed" if (r["entry"].get("relaunch") or "") == "on" else "closed (relaunch off)")
        else:
            what = ("live, " + codex.status(r["name"])[0]) if r.get("live_codex") else (
                "closed" if (r.get("wake") or {}).get("relaunch") == "on" else "closed (relaunch off)")
        mark = "  slept %s" % done[r["name"]] if done.get(r["name"]) == night else ""
        print("%-26s %-6s %-24s %s%s" % (r["name"], r["kind"], what, r["home"], mark))
    return 0


def main(argv: list) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "once" and rest in ([], ["--dry-run"]):
        try:
            with locks.held("dispatch", 0, "aia sleep once"):
                rc = _pass(config.load(), bool(rest))
        except locks.Busy as e:
            print("aia sleep: another pass is running (%s)" % e)
            _log("once: another pass is running (%s)" % e)
            return 0
        return 0 if rc >= 0 else 2
    if cmd == "ls" and not rest:
        return ls(config.load())
    print(__doc__.strip(), file=sys.stdout if not cmd else sys.stderr)
    return 0 if cmd in ("-h", "--help", "help") else 2
