"""aia fallback — a session moves along its provider chain on repeated API errors or a full subscription, and back.

  aia fallback ls [--json]   per live session: provider, chain, failures in the window, limits headroom, the decision

The rules are in docs/fallback.md. In short: the StopFailure hook only appends the failure (`record_failure`); the
dispatcher pass's `fallback` step (`once`) decides for every live Claude session that HAS a chain (manifest `fallback`,
else config `fallback.chain`) — stay | move | back | blocked — and moves with the same code as
`aia restart run <name> --provider <to>`. The chain changes the provider only: the conversation is the same.
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Optional

from . import config, locks, state

C = "fallback"
DEFAULTS = config.DEFAULTS["fallback"]
SPAN = 14 * 86400       # failures older than this are dropped from a session's file
FILE_MAX = 64 * 1024    # bytes; a bigger file is cut to its newest half
NOTE_AGAIN = 6 * 3600   # a blocked session with the same reason is reported again after this many seconds
SENDER = "aia-fallback"


def _log(msg: str) -> None:
    state.log(C, msg)


def conf(cfg: dict) -> dict:
    """`fallback.*` over its defaults; a value of the wrong kind keeps the default."""
    raw = cfg.get("fallback") if isinstance(cfg.get("fallback"), dict) else {}
    out = dict(DEFAULTS)
    for k, dflt in DEFAULTS.items():
        v = raw.get(k)
        if isinstance(dflt, (int, float)) and not isinstance(dflt, bool):
            ok = isinstance(v, (int, float)) and not isinstance(v, bool)
        else:
            ok = isinstance(v, type(dflt))
        if ok:
            out[k] = v
    return out


# --- failures (written by the StopFailure hook) -----------------------------------------------------------------------

def _dir() -> str:
    return state.state_dir(C)


def failures_path(name: str) -> str:
    return os.path.join(_dir(), name + ".jsonl")


def record_failure(name: str, launcher: str, cls: str, now: float) -> None:
    """Append one failure {t, launcher, class} to the session's file (one small O_APPEND write: atomic)."""
    path = failures_path(name)
    line = json.dumps({"t": int(now), "launcher": os.path.basename(launcher or ""), "class": cls}) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
        size = os.fstat(fd).st_size
    finally:
        os.close(fd)
    if size > FILE_MAX:
        rows = [r for r in read_failures(name) if now - r["t"] < SPAN]
        rows = rows[len(rows) // 2:]
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows))
        os.replace(tmp, path)


def read_failures(name: str) -> list:
    rows = []
    try:
        with open(failures_path(name), encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and isinstance(r.get("t"), (int, float)):
                    rows.append(r)
    except OSError:
        pass
    return rows


# --- the move record, backoff, notice marks ---------------------------------------------------------------------------

def _rec_path(name: str) -> str:
    return os.path.join(_dir(), name + ".json")


def read_move(name: str) -> Optional[dict]:
    try:
        with open(_rec_path(name), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and d.get("from") and d.get("to") else None
    except (OSError, ValueError):
        return None


def _write_move(name: str, rec: Optional[dict]) -> None:
    path = _rec_path(name)
    if rec is None:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    locks.atomic_write_json(path, rec)


def _marks(kind: str) -> str:
    return os.path.join(_dir(), kind + ".json")


def _get_mark(kind: str, name: str) -> dict:
    try:
        with open(_marks(kind), encoding="utf-8") as f:
            d = json.load(f)
        v = d.get(name) if isinstance(d, dict) else None
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _set_mark(kind: str, name: str, value: Optional[dict]) -> None:
    def fn(d):
        if value is None:
            d.pop(name, None)
        else:
            d[name] = value
    locks.update_json(_marks(kind), fn, "fallback-" + kind, 5)


# --- the world: tiny seams the tests replace --------------------------------------------------------------------------

def chain_of(cfg: dict, name: str) -> tuple:
    """(chain, source): the manifest's `fallback` (source manifest) over `fallback.chain` (config); source none when empty."""
    from . import agent
    man, _p = agent.load_manifest(cfg, name)
    own = (man or {}).get("fallback")
    if isinstance(own, list) and own and all(isinstance(x, str) for x in own):
        return list(own), "manifest"
    c = conf(cfg)["chain"]
    if isinstance(c, list) and c and all(isinstance(x, str) for x in c):
        return list(c), "config"
    return [], "none"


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


def _spend(cfg: dict, alias: str, now: float) -> float:
    """USD the provider spent over the last 24 hours (priced events of the usage database); 0 when there is no data."""
    import sqlite3
    from . import usage
    from .usage import db, views
    if not os.path.exists(db.db_path()):
        return 0.0
    con = sqlite3.connect(db.db_path(), timeout=usage.BUSY_TIMEOUT)
    try:
        rep = views.providers_view(con, 1, now, pr=usage.Pricing(cfg))
    finally:
        con.close()
    for r in rep.get("providers") or []:
        if r.get("provider") == alias:
            return float(r.get("cost_usd") or 0.0)
    return 0.0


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
    role = limits.notify_role(cfg)
    if role:
        deliver.inbox_put(role, text, sender=SENDER, timeout=8)


# --- limits and money -------------------------------------------------------------------------------------------------

def fullness(row: Optional[dict]) -> Optional[float]:
    """The fullest window of a subscription row, percent; None when the row is missing or failed (unknown)."""
    if not isinstance(row, dict) or row.get("status") == "error":
        return None
    pcts = [w.get("used_percent") for w in row.get("windows") or [] if isinstance(w, dict)
            and isinstance(w.get("used_percent"), (int, float))]
    return float(max(pcts)) if pcts else 0.0


def money_based(row: Optional[dict]) -> bool:
    """A provider paid by use: its row has money (balances / spend) and no quota windows."""
    return bool(isinstance(row, dict) and not row.get("windows") and (row.get("balances") or row.get("spend")))


# --- the decision -----------------------------------------------------------------------------------------------------

def failures_in(cfg: dict, name: str, launcher: str, since: float) -> list:
    classes = set(conf(cfg)["classes"])
    base = os.path.basename(launcher or "")
    return [r for r in read_failures(name) if r["t"] >= since and r.get("class") in classes
            and os.path.basename(str(r.get("launcher") or "")) == base]


def pick(cfg: dict, cands: list, rows: dict, now: float) -> tuple:
    """(alias, "") of the first candidate with headroom, else (None, why): each skipped one with its reason."""
    c = conf(cfg)
    from . import providers
    why = []
    for a in cands:
        if providers.resolve(cfg, a) is None:
            why.append("%s unknown provider" % a)
            continue
        row = rows.get(a)
        full = fullness(row)
        if row is None or full is None:
            why.append("%s no limits data" % a)
            continue
        if full >= c["headroom_pct"]:
            why.append("%s %d%% full" % (a, round(full)))
            continue
        if money_based(row):
            spent = max(_spend(cfg, a, now), float(((row.get("spend") or {}).get("today") or {}).get("amount") or 0.0))
            if spent >= c["daily_usd"]:
                why.append("%s spent $%.2f of $%s today" % (a, spent, c["daily_usd"]))
                continue
        return a, ""
    return None, "; ".join(why) or "chain is empty"


def decide(cfg: dict, name: str, now: float, rows: Optional[dict] = None) -> dict:
    """{"action": stay|move|back|blocked|none, "to", "why", "detail", "errors", "chain"} for one live session."""
    chain, source = chain_of(cfg, name)
    cur, launcher = _current(cfg, name)
    out = {"name": name, "provider": cur, "chain": chain, "source": source, "action": "none", "to": None, "why": "",
           "detail": "", "errors": 0}
    if not chain:
        return out
    c = conf(cfg)
    rec = read_move(name)
    if rec and rec.get("to") != cur:       # moved by hand since: the record no longer describes the session
        rec = None
    own = rec["from"] if rec else cur
    out["own"] = own
    rows = _limits(cfg) if rows is None else rows
    since = now - c["window"]
    if rec:
        since = max(since, float(rec.get("at") or 0))
    fails = failures_in(cfg, name, launcher, since)
    out["errors"] = len(fails)
    own_full = fullness(rows.get(own))
    out["own_percent"] = own_full
    cands = [a for a in chain if a not in (own, cur)]
    want = ""
    if len(fails) >= c["errors"]:
        want = "errors"
    elif not rec and own_full is not None and own_full >= c["move_pct"]:
        want = "limit"
    if want:
        to, why = pick(cfg, cands, rows, now)
        if to:
            out.update(action="move", to=to, why=want)
        else:
            out.update(action="blocked", why=want, detail=why)
        return out
    if rec:
        last = max([float(rec.get("at") or 0)] + [r["t"] for r in read_failures(name)
                                                  if r.get("class") in set(c["classes"])])
        if own_full is not None and own_full < c["back_pct"] and now - last >= c["quiet"]:
            out.update(action="back", to=own, why="recovered")
        else:
            out.update(action="stay", detail="moved from %s, waiting for %s below %s%% and %ss quiet"
                       % (own, own, c["back_pct"], c["quiet"]))
        return out
    out["action"] = "stay"
    return out


# --- the pass ---------------------------------------------------------------------------------------------------------

def once(cfg: dict, dry: bool = False, now: Optional[float] = None) -> dict:
    """The `fallback` step of the dispatcher pass. -> {"count": moves made (with dry or report mode: would make)}.
    Report mode (`fallback.mode`) and `--dry-run` only log and print; apply mode moves sessions that are idle and
    not locked, at most `fallback.max_moves` per pass, a session whose move failed is left for `fallback.backoff`."""
    t = state.now() if now is None else now
    c = conf(cfg)
    apply = c["mode"] == "apply" and not dry
    try:
        live = _live_rows(cfg)
    except Exception:
        live = []
    count = moved = 0
    rows: Optional[dict] = None
    for row in live:
        name = row["name"]
        if not chain_of(cfg, name)[0]:
            continue
        try:
            if rows is None:
                rows = _limits(cfg)
            d = decide(cfg, name, t, rows)
        except Exception as e:
            print("%s: fallback decision failed (%s: %s)" % (name, type(e).__name__, e))
            continue
        if d["action"] == "blocked":
            _blocked(cfg, name, d, apply, t)
            continue
        if d["action"] not in ("move", "back"):
            continue
        until = float(_get_mark("backoff", name).get("until") or 0)
        if until > t:
            print("%s: %s %s wanted — backoff until %s" % (name, d["action"], d["to"], time.strftime("%H:%M:%S", time.localtime(until))))
            continue
        what = "%s %s -> %s (%s)" % (d["action"], d["provider"], d["to"], d["why"])
        if not apply:
            print("%s: would %s%s" % (name, what, "" if dry else " (fallback.mode = report)"))
            _log("%s: would %s%s" % (name, what, "" if dry else " (report mode)"))
            count += 1
            continue
        if moved >= c["max_moves"]:
            print("%s: would %s — over fallback.max_moves (%d), next pass" % (name, what, c["max_moves"]))
            continue
        idle, why = _is_idle(cfg, name)
        if not idle:
            print("%s: %s wanted, the session is busy (%s) — next pass" % (name, d["action"], why))
            continue
        res = _do_move(cfg, name, d, what, t)
        if res == "busy":
            continue
        moved += 1
        count += 1
    return {"count": count}


def _do_move(cfg: dict, name: str, d: dict, what: str, t: float) -> str:
    c = conf(cfg)
    cause = {"errors": "repeated API errors", "limit": "its subscription is nearly full", "recovered": "its own provider is healthy again"}[d["why"]]
    then = "/wake-up aia moved this session from provider %s to %s because %s. The conversation is the same." % (
        d["provider"], d["to"], cause)
    try:
        with locks.session(name, 0, "fallback move of " + name):
            rc = _move(cfg, name, d["to"], then)
    except locks.Busy as e:
        print("%s: busy this pass (%s)" % (name, e))
        return "busy"
    except Exception as e:
        rc = "%s: %s" % (type(e).__name__, e)
    if rc == 0:
        if d["action"] == "back":
            _write_move(name, None)
        else:
            _write_move(name, {"from": d.get("own") or d["provider"], "to": d["to"], "why": d["why"], "at": int(t)})
        _set_mark("backoff", name, None)
        _set_mark("blocked", name, None)
        print("%s: %s" % (name, what))
        _log("%s: %s" % (name, what))
        _notify(cfg, "%s: %s — %s. The conversation is the same." % (name, what, cause))
    else:
        _set_mark("backoff", name, {"until": int(t + c["backoff"]), "rc": str(rc)})
        print("%s: %s failed (%s) — not again for %d s" % (name, what, rc, c["backoff"]))
        _log("%s: %s FAILED (%s)" % (name, what, rc))
        _notify(cfg, "%s: %s FAILED (%s); not tried again for %d s." % (name, what, rc, c["backoff"]))
    return "ok" if rc == 0 else "failed"


def _blocked(cfg: dict, name: str, d: dict, apply: bool, t: float) -> None:
    reason = "%s: %s" % (d["why"], d["detail"])
    print("%s: blocked (%s)" % (name, reason))
    if not apply:
        _log("%s: blocked (%s)" % (name, reason))
        return
    last = _get_mark("blocked", name)
    if last.get("reason") == reason and t - float(last.get("at") or 0) < NOTE_AGAIN:
        return
    _set_mark("blocked", name, {"reason": reason, "at": int(t)})
    _log("%s: blocked (%s)" % (name, reason))
    _notify(cfg, "%s on %s needs to move (%s) but no provider of its chain can take it: %s" % (
        name, d["provider"], {"errors": "repeated API errors", "limit": "subscription nearly full"}.get(d["why"], d["why"]),
        d["detail"]))


# --- views ------------------------------------------------------------------------------------------------------------

def view(cfg: dict, name: str) -> dict:
    """The agent view's `fallback`: the chain, where it comes from, and the move now (None when the session is on its own)."""
    chain, source = chain_of(cfg, name)
    rec = read_move(name)
    return {"chain": chain, "source": source,
            "moved": ({"from": rec["from"], "to": rec["to"], "why": rec.get("why"), "at": rec.get("at")} if rec else None)}


def ls(cfg: dict, as_json: bool) -> int:
    t = state.now()
    c = conf(cfg)
    rows: Optional[dict] = None
    out = []
    for r in _live_rows(cfg):
        name = r["name"]
        if rows is None and chain_of(cfg, name)[0]:
            rows = _limits(cfg)      # only a session with a chain needs the limits (and may cost a poll)
        d = decide(cfg, name, t, rows)
        d["headroom"] = {a: fullness((rows or {}).get(a)) for a in d["chain"]}
        out.append(d)
    if as_json:
        print(json.dumps({"mode": c["mode"], "sessions": out}, ensure_ascii=False, indent=1))
        return 0
    print("mode %s; move after %d failures in %ds, at %s%%; back below %s%% after %ss quiet; ceiling $%s/24h"
          % (c["mode"], c["errors"], c["window"], c["move_pct"], c["back_pct"], c["quiet"], c["daily_usd"]))
    print("%-24s %-12s %-28s %-7s %s" % ("session", "provider", "chain", "errors", "decision"))
    for d in out:
        dec = d["action"] if d["action"] != "none" else "-"
        if d["to"]:
            dec += " -> " + d["to"]
        if d["why"]:
            dec += " (%s)" % d["why"]
        if d["detail"]:
            dec += " " + d["detail"]
        print("%-24s %-12s %-28s %-7d %s" % (d["name"], d["provider"], ",".join(d["chain"]) or "-", d["errors"], dec))
    print("set a chain: aia agent set <name> fallback=<p1>,<p2>   (`-` removes it); default for all: config fallback.chain")
    return 0


def main(argv: list) -> int:
    if argv and argv[0] == "ls" and all(a == "--json" for a in argv[1:]):
        return ls(config.load(), "--json" in argv)
    print(__doc__.strip(), file=sys.stderr)
    return 0 if argv and argv[0] in ("-h", "--help", "help") else 2
