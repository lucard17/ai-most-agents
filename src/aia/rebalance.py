"""aia rebalance — periodically move sessions between interchangeable subscriptions to keep their quotas balanced.

  aia rebalance plan [--json]              what a pass would do now (read-only; `ls` is the same)
  aia rebalance once [--dry-run] [--json]  one pass: `rebalance.mode` off | report | apply

Rules — docs/rebalance.md. A pool is a group of interchangeable providers (`rebalance.pools`, e.g.
{"go": ["go-a", "go-b", "go-c", "go-tess"]}); `rebalance.spill` adds providers outside a pool as last targets
({"go": ["minimax"]}). A subscription is hot when any window is at `used_max` (85) % or its projection to the reset
(used% x period / elapsed) reaches 100% x `pace_max` (1.0), and cold when every window is below `target_used` (70) %
and its projection below 100% x `target_pace` (0.8). From the hottest provider the live session that burnt most on it
(usage database over `window_days`) moves to the coldest provider whose context window fits the session (`fit_pct` %
of the window) — when idle, not in `skip`, not moved within `cooldown_h` and not in a fallback move. Unlike fallback
(a temporary move away, with a way back), a rebalance move is a permanent reassignment: the recipe names the new
launcher, the conversation is the same.
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Optional

from . import config, locks, state

C = "rebalance"
DEFAULTS = config.DEFAULTS["rebalance"]
SENDER = "aia-rebalance"
PERIOD = {"5h": 300 * 60, "week": 10080 * 60, "month": 43200 * 60}     # the limit window lengths (limits.adapters)


def _log(msg: str) -> None:
    state.log(C, msg)


def conf(cfg: dict) -> dict:
    """`rebalance.*` over its defaults; a value of the wrong kind keeps the default."""
    raw = cfg.get("rebalance") if isinstance(cfg.get("rebalance"), dict) else {}
    out = dict(DEFAULTS)
    for k, dflt in DEFAULTS.items():
        v = raw.get(k)
        if isinstance(dflt, bool):
            ok = isinstance(v, bool)
        elif isinstance(dflt, (int, float)):
            ok = isinstance(v, (int, float)) and not isinstance(v, bool)
        elif isinstance(dflt, dict):
            ok = isinstance(v, dict)
        elif isinstance(dflt, list):
            ok = isinstance(v, list)
        else:
            ok = isinstance(v, type(dflt))
        if ok:
            out[k] = v
    return out


# --- the move record (also the cooldown) ------------------------------------------------------------------------------

def _dir() -> str:
    return state.state_dir(C)


def move_path(name: str) -> str:
    return os.path.join(_dir(), name + ".json")


def read_move(name: str) -> Optional[dict]:
    try:
        with open(move_path(name), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("from") and d.get("to") else None
    except (OSError, ValueError):
        return None


def _write_move(name: str, rec: dict) -> None:
    locks.atomic_write_json(move_path(name), rec)


# --- the world: tiny seams the tests replace --------------------------------------------------------------------------

def _live_rows(cfg: dict) -> list:
    """Live Claude sessions that are not superseded."""
    from . import claude
    return [r for r in claude.live() if r.get("name") and r.get("sessionId") and not r.get("superseded_in")]


def _current(cfg: dict, name: str) -> tuple:
    """(alias, launcher) the session's recipe says it runs on."""
    from . import recipe, session_edit
    rec = recipe.read(name) or {}
    launcher = str(rec.get("launcher") or "")
    return session_edit._alias_of(cfg, launcher or "claude"), launcher


def _limits(cfg: dict) -> dict:
    """{alias: row} of `aia limits` (cached for limits.max_age)."""
    from . import limits
    return {r.get("alias"): r for r in limits.collect(cfg) if isinstance(r, dict)}


def _usage(cfg: dict, now: float) -> dict:
    """{role: {provider: eq}} — weighted tokens per role and provider over `window_days` (usage database)."""
    import sqlite3
    from . import usage
    from .usage import db, views
    if not os.path.exists(db.db_path()):
        return {}
    con = sqlite3.connect(db.db_path(), timeout=usage.BUSY_TIMEOUT)
    try:
        rep = views.compute(con, int(conf(cfg)["window_days"]), cfg=cfg, now=now)
    finally:
        con.close()
    out = {}
    for r in rep.get("roles") or []:
        name = r.get("role")
        for p in r.get("providers") or []:
            out.setdefault(name, {})[p.get("provider")] = float(p.get("eq") or 0.0)
    return out


def _ctx_tokens(row: dict) -> int:
    """Context tokens of the live session (its last answer: input + cache); 0 when the transcript is not found."""
    from . import claude
    sid = row.get("sessionId") if isinstance(row, dict) else ""
    path = claude.transcript(sid) if sid else None
    if not path:
        return 0
    try:
        return int(claude.last_usage(path).get("tokens") or 0)
    except Exception:
        return 0


def _window_of(cfg: dict, alias: str) -> int:
    """The context window (tokens) a provider gives a session; 0 when unknown."""
    from . import provider_spec
    try:
        w = int(provider_spec.spec(cfg, alias).get("window") or 0)
    except Exception:
        w = 0
    return w if w > 0 else 0


def _fallback_moved(name: str) -> bool:
    """A session now living on a fallback provider is left to fallback (it will go back home by itself)."""
    from . import fallback
    return fallback.read_move(name) is not None


def _is_idle(cfg: dict, name: str) -> tuple:
    from . import claude
    rows = claude.by_name(name)
    row = rows[0] if rows else None
    if not row:
        return False, "no live session"
    if claude.is_idle(row):
        return True, ""
    return False, claude.busy_why(row)


def _move(cfg: dict, name: str, to: str, then: str) -> int:
    """The same code as `aia restart run <name> --provider <to> --then …`."""
    from . import restart
    return restart._run_with_provider(name, False, 0.0, then, to, False)


def _notify(cfg: dict, text: str) -> None:
    from . import deliver, limits
    role = conf(cfg)["notify_role"] or limits.notify_role(cfg)
    if role:
        deliver.inbox_put(role, text, sender=SENDER, timeout=8)


# --- the metrics: a subscription is hot or cold by its limit windows and the projection to the reset ----------------

def window_state(w, now: float) -> Optional[dict]:
    """{"key", "used", "projected", "resets_at"} of one limits window; None when there is no usable percentage."""
    if not isinstance(w, dict):
        return None
    used = w.get("used_percent")
    if not isinstance(used, (int, float)) or isinstance(used, bool):
        return None
    key = w.get("key")
    resets = w.get("resets_at")
    period = PERIOD.get(key)
    proj = None
    if period and isinstance(resets, (int, float)) and not isinstance(resets, bool):
        elapsed = period - (float(resets) - now)
        if 0 < elapsed <= period:
            proj = float(used) * period / elapsed           # % at the reset if the pace stays
    return {"key": key, "used": float(used), "projected": proj, "resets_at": resets}


def state_of(row, now: float, c: dict) -> Optional[dict]:
    """The state of one subscription row: fullest, projected (the max over windows), hot, cold; None when unknown."""
    if not isinstance(row, dict) or row.get("status") == "error":
        return None
    ws = [w for w in (window_state(x, now) for x in row.get("windows") or []) if w]
    if not ws:
        return None
    fullest = max(w["used"] for w in ws)
    projs = [w["projected"] for w in ws if w["projected"] is not None]
    projected = max(projs) if projs else None
    hot = fullest >= c["used_max"] or (projected is not None and projected >= 100.0 * c["pace_max"])
    cold = fullest < c["target_used"] and (projected is None or projected < 100.0 * c["target_pace"])
    return {"fullest": fullest, "projected": projected, "hot": bool(hot), "cold": bool(cold), "windows": ws}


def _cold_key(st: Optional[dict]) -> float:
    if not st:
        return 1e9
    return st["projected"] if st["projected"] is not None else st["fullest"]


def _hot_key(st: Optional[dict]) -> float:
    if not st:
        return -1.0
    return st["projected"] if st["projected"] is not None else st["fullest"]


def _why(st: dict) -> str:
    """One line about the windows: "month 79% (projected 187%); week 17%"."""
    parts = []
    for w in st.get("windows") or []:
        p = w.get("projected")
        parts.append("%s %.0f%%%s" % (w.get("key"), w.get("used") or 0.0,
                                      " (projected %.0f%%)" % p if p is not None else ""))
    return "; ".join(parts)


# --- the plan: what a pass would move now, without touching anything -------------------------------------------------

def plan_pass(cfg: dict, now: Optional[float] = None, rows: Optional[dict] = None,
              usage: Optional[dict] = None, live: Optional[list] = None) -> dict:
    """The whole decision of a pass: the state of every pool provider and the moves it would make (at most max_moves)."""
    t = state.now() if now is None else now
    c = conf(cfg)
    rows = _limits(cfg) if rows is None else rows
    usage = _usage(cfg, t) if usage is None else usage
    live = _live_rows(cfg) if live is None else live
    out = {"at": int(t), "mode": c["mode"], "pools": {}, "moves": [], "notes": []}
    pools = {k: [a for a in v if isinstance(a, str) and a] for k, v in (c["pools"] or {}).items() if isinstance(v, list)}
    spill = {k: [a for a in v if isinstance(a, str) and a] for k, v in (c["spill"] or {}).items() if isinstance(v, list)}
    skipped = set(a for a in (c["skip"] or []) if isinstance(a, str))
    by_prov: dict = {}
    for r in live:
        name = r.get("name")
        if not name or name in skipped:
            continue
        alias, _launcher = _current(cfg, name)
        by_prov.setdefault(alias, []).append(r)
    states: dict = {}

    def stt(alias: str) -> Optional[dict]:
        if alias not in states:
            states[alias] = state_of(rows.get(alias), t, c)
        return states[alias]

    done = 0
    for pname, members in pools.items():
        for a in members:
            stt(a)
        out["pools"][pname] = {a: states.get(a) for a in members}
        tried: set = set()
        taken_targets: set = set()
        moved_sessions: set = set()
        while done < c["max_moves"]:
            hot = [a for a in members if a not in tried and stt(a) and states[a]["hot"]]
            if not hot:
                break
            hot.sort(key=lambda a: -_hot_key(states[a]))
            src = hot[0]
            tried.add(src)
            cands = []
            for r in by_prov.get(src, []):
                name = r["name"]
                if name in moved_sessions:
                    continue
                last = read_move(name)
                if last and t - float(last.get("at") or 0) < c["cooldown_h"] * 3600:
                    continue
                if _fallback_moved(name):
                    continue
                burn = float((usage.get(name) or {}).get(src) or 0.0)
                cands.append((burn, name, r))
            cands.sort(key=lambda x: (-x[0], x[1]))
            pool_targets = [a for a in members if a != src and a not in taken_targets and stt(a) and states[a]["cold"]]
            extra_targets = [a for a in spill.get(pname, []) if a not in members and a not in taken_targets
                             and stt(a) and states[a]["cold"]]
            targets = (sorted(pool_targets, key=lambda a: (_cold_key(states[a]), a))
                       + sorted(extra_targets, key=lambda a: (_cold_key(states[a]), a)))    # spill only when no pool target fits
            chosen = None
            for burn, name, r in cands:
                ctx = _ctx_tokens(r)
                for a in targets:
                    win = _window_of(cfg, a)
                    if win <= 0 or ctx > win * c["fit_pct"] / 100.0:
                        continue
                    chosen = {"name": name, "from": src, "to": a, "burn": burn, "ctx": ctx, "window": win,
                              "why": _why(states[src])}
                    break
                if chosen:
                    break
            if not chosen:
                out["notes"].append("%s is hot (%s) but no session fits a cold target" % (src, _why(states[src])))
                continue
            out["moves"].append(chosen)
            done += 1
            if len(out["moves"]) >= 20:        # a runaway config guard, not a limit of the policy
                break
            taken_targets.add(chosen["to"])
            moved_sessions.add(chosen["name"])
            tried.discard(src)                 # the source may still be hot for a further move within max_moves
        if done >= c["max_moves"]:
            break
    return out


# --- the pass ---------------------------------------------------------------------------------------------------------

def once(cfg: dict, dry: bool = False, now: Optional[float] = None) -> dict:
    """One pass: -> {"count": moves made (with dry or report mode: would make), "mode": ...}."""
    t = state.now() if now is None else now
    c = conf(cfg)
    if c["mode"] == "off":
        return {"count": 0, "mode": "off"}
    apply = c["mode"] == "apply" and not dry
    try:
        with locks.held(C, 0, "aia rebalance once"):
            plan = plan_pass(cfg, t)
    except locks.Busy as e:
        print("rebalance: pass skipped (%s)" % e)
        return {"count": 0, "mode": c["mode"], "skipped": True}
    count = moved = 0
    for mv in plan["moves"]:
        what = "move %s -> %s (%s is hot: %s)" % (mv["from"], mv["to"], mv["from"], mv["why"])
        if not apply:
            tail = "" if dry else " (rebalance.mode = report)"
            print("%s: would %s%s" % (mv["name"], what, tail))
            _log("%s: would %s%s" % (mv["name"], what, tail))
            count += 1
            continue
        if moved >= c["max_moves"]:
            print("%s: would %s — over rebalance.max_moves (%d), next pass" % (mv["name"], what, c["max_moves"]))
            continue
        idle, why = _is_idle(cfg, mv["name"])
        if not idle:
            print("%s: %s wanted, the session is busy (%s) — next pass" % (mv["name"], what, why))
            continue
        if _apply(cfg, mv, t):
            moved += 1
            count += 1
    return {"count": count, "mode": c["mode"]}


def _apply(cfg: dict, mv: dict, t: float) -> bool:
    then = ("/wake-up aia rebalance moved this session from provider %s to %s because %s is hot (%s) and %s is colder. "
            "The conversation is the same." % (mv["from"], mv["to"], mv["from"], mv["why"], mv["to"]))
    try:
        with locks.session(mv["name"], 0, "rebalance move of " + mv["name"]):
            rc = _move(cfg, mv["name"], mv["to"], then)
    except locks.Busy as e:
        print("%s: busy this pass (%s)" % (mv["name"], e))
        return False
    except Exception as e:
        rc = "%s: %s" % (type(e).__name__, e)
    what = "move %s -> %s (%s is hot: %s)" % (mv["from"], mv["to"], mv["from"], mv["why"])
    if rc == 0:
        _write_move(mv["name"], {"from": mv["from"], "to": mv["to"], "why": mv["why"], "at": int(t)})
        print("%s: %s" % (mv["name"], what))
        _log("%s: %s" % (mv["name"], what))
        _notify(cfg, "%s: %s — %s is hot; %s is colder. The conversation is the same."
                % (mv["name"], what, mv["from"], mv["to"]))
        return True
    print("%s: %s FAILED (%s)" % (mv["name"], what, rc))
    _log("%s: %s FAILED (%s)" % (mv["name"], what, rc))
    _notify(cfg, "%s: %s FAILED (%s)." % (mv["name"], what, rc))
    return False


# --- views ------------------------------------------------------------------------------------------------------------

def ls(cfg: dict, as_json: bool, now: Optional[float] = None) -> int:
    t = state.now() if now is None else now
    c = conf(cfg)
    plan = plan_pass(cfg, t)
    if as_json:
        print(json.dumps(plan, ensure_ascii=False, indent=1))
        return 0
    print("mode %s; hot at %s%% of a window or projection >= %sx; cold < %s%% and < %sx; fit %s%%; "
          "max_moves %s; cooldown %sh; skip %s"
          % (c["mode"], c["used_max"], c["pace_max"], c["target_used"], c["target_pace"], c["fit_pct"],
             c["max_moves"], c["cooldown_h"], ",".join(c["skip"] or []) or "-"))
    if not plan["pools"]:
        print("no pools configured: set rebalance.pools (e.g. {\"go\": [\"go-a\", \"go-b\", \"go-c\", \"go-tess\"]})")
    for pname, provs in plan["pools"].items():
        print("pool %s:" % pname)
        for a, st in provs.items():
            if not st:
                print("  %-12s no limits data" % a)
                continue
            tag = "HOT" if st["hot"] else ("cold" if st["cold"] else "warm")
            proj = "%.0f%%" % st["projected"] if st["projected"] is not None else "-"
            print("  %-12s %-4s fullest %.0f%%  projected %s  (%s)" % (a, tag, st["fullest"], proj, _why(st)))
    for mv in plan["moves"]:
        print("would move %s: %s -> %s (burn %.0f, ctx %d of %d)"
              % (mv["name"], mv["from"], mv["to"], mv["burn"], mv["ctx"], mv["window"]))
    for n in plan["notes"]:
        print("note: %s" % n)
    if not plan["moves"]:
        print("nothing to move")
    return 0


def main(argv: list) -> int:
    if not argv:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    cmd, rest = argv[0], argv[1:]
    as_json = "--json" in rest
    if cmd in ("-h", "--help", "help"):
        print(__doc__.strip())
        return 0
    if cmd in ("plan", "ls") and all(a == "--json" for a in rest):
        return ls(config.load(), as_json)
    if cmd == "once" and all(a in ("--dry-run", "--json") for a in rest):
        out = once(config.load(), dry="--dry-run" in rest)
        if as_json:
            print(json.dumps(out, ensure_ascii=False))
        return 0
    print(__doc__.strip(), file=sys.stderr)
    return 2
