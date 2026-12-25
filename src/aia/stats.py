"""aia stats [--since YYYY-MM-DD] [--all] [--json] — do sessions compact? Read-only (context spec).

One row per live session: name, inbox mode (only with ai-most installed), autocompact % and tiers of its process, context
of the last answer (tokens, % of the window), compactions since --since (default: local midnight) and in total — auto /
manual — time of the last one, and ⚠ when an answer above the autocompact threshold (the Claude Code formula, below) was
followed by another request without a compaction. /self-compact and a manual /compact are both `trigger: manual` in the
transcript — not told apart. No known threshold — no ⚠. "50~" — a background session's threshold taken from the tiers
table, not confirmed by its process.

Sources. Sessions — `claude agents --json` (live — with a pid; --all adds those without a pid whose transcript changed
since --since). Transcript — compact_boundary.compactMetadata.trigger and the usage of each answer (input + cache read +
cache creation; window as in idle). Thresholds: `claude --settings '<json>'` puts them into the process, not into
/proc/<pid>/environ — so first the --settings argument in /proc/<pid>/cmdline, then environ.
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
from typing import Optional

from . import claude, codex, config, deliver, effective, harness, opencode, procs, session_settings, state, tiers

KEYS = ("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", tiers.ENV)
FROM_PROCESS, FROM_TABLE, FROM_NONE = "process", "table", "none"


def _ts(value) -> Optional[float]:
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def proc_env(pid: int) -> dict:
    """Thresholds and the context window of a process (see procs.proc_env)."""
    return procs.proc_env(pid, KEYS)


def thresholds(cfg: dict, row: dict) -> tuple:
    """→ (env, source). Interactive: its process (absent there — absent, a fact). Background: its process, then its
    direct children (a shell or hook during a turn sees the env Claude Code set), else the tiers table, marked `~`."""
    pid, kind = row.get("pid"), row.get("kind")
    if pid:
        env = proc_env(int(pid))
        if env or kind != "background":
            return env, FROM_PROCESS
        for c in procs.children_map().get(int(pid), []):
            env = proc_env(c)
            if env:
                return env, FROM_PROCESS
    if kind == "background":
        name = row.get("name") or ""
        t, _ = effective.tiers(cfg, name, fallback=False)
        if t:
            return {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": str(t[2]), tiers.ENV: "%d %d %d" % tuple(t)}, FROM_TABLE
    return {}, FROM_NONE


def scan(path: str, since: float) -> dict:
    r = {"tokens": None, "model": "", "today": {"auto": 0, "manual": 0}, "total": {"auto": 0, "manual": 0},
         "last": None, "since_cb": []}
    with open(path, "rb") as f:
        for raw in f:
            if b'"compact_boundary"' in raw:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(d, dict) or d.get("subtype") != "compact_boundary":
                    continue
                trig = "auto" if (d.get("compactMetadata") or {}).get("trigger") == "auto" else "manual"
                r["total"][trig] += 1
                t = _ts(d.get("timestamp") or "")
                if t is not None and t >= since:
                    r["today"][trig] += 1
                r["last"] = d.get("timestamp") or r["last"]
                r["since_cb"] = []
            elif b'"usage"' in raw and b'"assistant"' in raw:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(d, dict) or d.get("isSidechain") or d.get("type") != "assistant":
                    continue
                m = d.get("message") or {}
                u = m.get("usage") or {}
                if not u:
                    continue
                r["tokens"] = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (
                    u.get("cache_creation_input_tokens") or 0)
                r["model"] = m.get("model") or r["model"]
                r["since_cb"].append(r["tokens"])
    return r


def autocompact_threshold(window: int, pct: Optional[int]) -> Optional[int]:
    """The Claude Code formula: E = window − min(maxOutputTokens, 20000); threshold = min(floor(E × pct / 100), E − 13000).
    The check runs before each request to the model — so ⚠ only when another request followed an answer above it
    without a compaction; a session idle above it compacts on its next turn. Claude Code's "put-off" exception (a summary
    without a prompt under the threshold postpones compaction to the whole window) is not told apart here."""
    eff = window - 20000
    return min(int(eff * pct / 100), eff - 13000) if pct else None


def mode_of(bridge: str, name: str) -> str:
    """`aimost inbox mode <name>` prints e.g. "chat (own bot)" — the first word is the mode."""
    try:
        out = subprocess.run([bridge, "inbox", "mode", name], capture_output=True, text=True, timeout=10).stdout
        return (out.split() or ["?"])[0]
    except (OSError, subprocess.SubprocessError):
        return "?"


def scan_codex(path: str, since: float) -> dict:
    """A Codex rollout: the last `token_count` (`total_tokens`, else input + output — input includes cached), its
    `model_context_window`, the model of the last `turn_context`/`token_usage_record`, and top-level `compacted`
    records. A compaction of a manual `/compact` turn follows a `task_started` without `turn_attribution`; Codex's own
    automatic compaction happens inside a turn that has one — the event itself carries no trigger."""
    r = {"tokens": None, "model": "", "window": None, "today": {"auto": 0, "manual": 0},
         "total": {"auto": 0, "manual": 0}, "last": None}
    compact_turn = False
    with open(path, "rb") as f:
        for raw in f:
            if b'"token_count"' in raw:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(d, dict) or d.get("type") != "event_msg":
                    continue
                p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
                if p.get("type") != "token_count":
                    continue
                info = p.get("info") if isinstance(p.get("info"), dict) else {}
                w = info.get("model_context_window")
                if isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0:
                    r["window"] = int(w)
                u = info.get("last_token_usage") if isinstance(info.get("last_token_usage"), dict) else {}
                tot = u.get("total_tokens")
                if isinstance(tot, (int, float)) and not isinstance(tot, bool) and tot >= 0:
                    r["tokens"] = int(tot)
                else:
                    nums = [u.get(k) for k in ("input_tokens", "output_tokens")]
                    nums = [v for v in nums if isinstance(v, (int, float)) and not isinstance(v, bool)]
                    if nums:
                        r["tokens"] = int(sum(nums))
            elif b'"task_started"' in raw:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
                if isinstance(d, dict) and d.get("type") == "event_msg" and p.get("type") == "task_started":
                    compact_turn = "turn_attribution" not in p
            elif b'"compacted"' in raw:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(d, dict) or d.get("type") != "compacted":
                    continue
                trig = "manual" if compact_turn else "auto"
                compact_turn = False
                r["total"][trig] += 1
                t = _ts(d.get("timestamp") or "")
                if t is not None and t >= since:
                    r["today"][trig] += 1
                r["last"] = d.get("timestamp") or r["last"]
            elif b'"turn_context"' in raw or b'"token_usage_record"' in raw:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("type") in ("turn_context", "token_usage_record"):
                    p = d.get("payload") if isinstance(d.get("payload"), dict) else {}
                    m = p.get("model")
                    if isinstance(m, str) and m:
                        r["model"] = m
    return r


def _codex_rows(cfg: dict, since: float, show_all: bool, bridge: Optional[str], seen: set) -> list:
    rows = []
    for name in codex.roles(cfg):
        sid = codex.session_id(name)
        if not sid or sid in seen:
            continue
        path = codex.find_rollout(sid)
        if not path:
            continue
        live = bool(codex.windows(cfg, name))
        if not live and not (show_all and os.path.getmtime(path) >= since):
            continue
        seen.add(sid)
        r = scan_codex(path, since)
        t, _ = effective.tiers(cfg, name, harness="codex", fallback=False)
        tok, window = r["tokens"], r["window"]
        pct = round(100 * tok / window) if tok is not None and window else None
        row = {"name": name, "harness": "codex", "session_id": sid, "alive": live, "autocompact_pct": None,
               "tiers": " ".join(str(x) for x in t[:2]) if t else None, "thresholds_from": FROM_NONE,
               "tokens": tok, "window": window, "window_source": "rollout", "pct": pct,
               "threshold_tokens": None, "compacts_today": r["today"], "compacts_total": r["total"],
               "last_compact": r["last"], "warn": False}
        if bridge:
            row["mode"] = mode_of(bridge, name)
        rows.append(row)
    return rows


def scan_opencode(cfg: dict, sid: str, since: float) -> dict:
    """An OpenCode V2 session in `opencode.db`: the last assistant message's prompt tokens (input + cache read +
    cache write), its model (`providerID/id`), and the completed compaction messages (`reason` auto/manual)."""
    r = {"tokens": None, "model": "", "today": {"auto": 0, "manual": 0}, "total": {"auto": 0, "manual": 0},
         "last": None}
    for m in opencode.db_messages(cfg, sid) or []:
        d = m.get("data") if isinstance(m.get("data"), dict) else {}
        if m.get("type") == "assistant":
            t = d.get("tokens")
            if not isinstance(t, dict):
                continue
            c = t.get("cache") if isinstance(t.get("cache"), dict) else {}
            nums = [t.get("input"), c.get("read"), c.get("write")]
            nums = [x for x in nums if isinstance(x, (int, float)) and not isinstance(x, bool) and x >= 0]
            if nums:
                r["tokens"] = int(sum(nums))
            mo = d.get("model") if isinstance(d.get("model"), dict) else {}
            if isinstance(mo.get("id"), str) and mo.get("id"):
                r["model"] = ("%s/%s" % (mo.get("providerID"), mo.get("id"))) if mo.get("providerID") else mo.get("id")
        elif m.get("type") == "compaction":
            if d.get("status") not in (None, "completed"):
                continue
            trig = "auto" if d.get("reason") == "auto" else "manual"
            r["total"][trig] += 1
            tm = d.get("time") if isinstance(d.get("time"), dict) else {}
            tms = tm.get("created") if isinstance(tm.get("created"), (int, float)) else m.get("time_created")
            if isinstance(tms, (int, float)) and not isinstance(tms, bool) and tms > 0:
                ts = float(tms) / 1000.0
                if ts >= since:
                    r["today"][trig] += 1
                r["last"] = datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return r


def _opencode_rows(cfg: dict, since: float, show_all: bool, bridge: Optional[str], seen: set) -> list:
    rows = []
    for name in opencode.roles(cfg):
        sid = opencode.session_id(name)
        if not sid or sid in seen:
            continue
        srow = opencode.db_session(cfg, sid)
        if not srow:
            continue
        live = bool(opencode.windows(cfg, name))
        upd = srow.get("time_updated") or 0
        updated = float(upd) / 1000.0 if isinstance(upd, (int, float)) and not isinstance(upd, bool) and upd > 0 else 0.0
        if not live and not (show_all and updated >= since):
            continue
        seen.add(sid)
        r = scan_opencode(cfg, sid, since)
        st = session_settings.opencode_of(name)
        t, _ = effective.tiers(cfg, name, settings=st, harness="opencode", fallback=False)
        win = session_settings.window_in(st)
        wsrc = "session" if win else "none"
        if not win:
            u = opencode.session_usage(cfg, sid)
            lim = ((u or {}).get("window") or {}).get("limit") if isinstance(u, dict) else None
            if isinstance(lim, (int, float)) and not isinstance(lim, bool) and lim > 0:
                win, wsrc = int(lim), "usage"
        tok = r["tokens"]
        pct = round(100 * tok / win) if tok is not None and win else None
        row = {"name": name, "harness": "opencode", "session_id": sid, "alive": live, "autocompact_pct": None,
               "tiers": " ".join(str(x) for x in t[:2]) if t else None, "thresholds_from": FROM_NONE,
               "tokens": tok, "window": win, "window_source": wsrc, "pct": pct, "threshold_tokens": None,
               "compacts_today": r["today"], "compacts_total": r["total"], "last_compact": r["last"], "warn": False}
        if bridge:
            row["mode"] = mode_of(bridge, name)
        rows.append(row)
    return rows


def _claude_rows(cfg: dict, since: float, show_all: bool, bridge: Optional[str], seen: set) -> list:
    rows = []
    for s in claude.agents():
        if not isinstance(s, dict):
            continue
        sid, pid = s.get("sessionId"), s.get("pid")
        name = s.get("name") or (sid or "")[:8]
        if not sid or sid in seen:
            continue
        path = claude.transcript(sid)
        if not path:
            continue
        if not pid and not (show_all and os.path.getmtime(path) >= since):
            continue
        seen.add(sid)
        r = scan(path, since)
        env, src = thresholds(cfg, s)
        try:
            ac = int(float(env["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"]))
        except (KeyError, ValueError):
            ac = None
        tok = r["tokens"]
        window, wsrc = effective.window(cfg, sid, pid, tok or 0, r["model"])
        pct = round(100 * tok / window) if tok is not None else None
        thr = autocompact_threshold(window, ac)
        warn = bool(thr and any(t >= thr for t in r["since_cb"][:-1]))
        tl = (env.get(tiers.ENV) or "").split()
        row = {"name": name, "session_id": sid, "alive": bool(pid), "autocompact_pct": ac,
               "tiers": " ".join(tl[:2]) or None, "thresholds_from": src, "tokens": tok, "window": window,
               "window_source": wsrc, "pct": pct,
               "threshold_tokens": thr, "compacts_today": r["today"], "compacts_total": r["total"],
               "last_compact": r["last"], "warn": warn}
        if bridge:
            row["mode"] = mode_of(bridge, name)
        rows.append(row)
    return rows


def collect(cfg: dict, since: float, show_all: bool) -> list:
    """Every harness's sessions (`REGISTRY` with the `stats` capability, in order — a session seen by an earlier one is
    not listed again), the biggest context first."""
    bridge = deliver.aimost()
    rows, seen = [], set()
    for h in harness.REGISTRY.values():
        if h.supports("stats"):
            rows += h.stats_rows(cfg, since, show_all, bridge, seen)
    rows.sort(key=lambda x: -(x["tokens"] or 0))
    return rows


def table(rows: list, since: float) -> str:
    def hm(value):
        t = _ts(value or "")
        if t is None:
            return "-"
        return datetime.datetime.fromtimestamp(t).strftime("%H:%M" if t >= since else "%d.%m %H:%M")

    with_mode = any("mode" in x for x in rows)
    w = max([len(x["name"]) for x in rows] + [7])
    out = ["%-*s %s%5s %-8s %-14s %-9s %-11s %-9s %s" % (
        w, "session", "mode  " if with_mode else "", "auto%", "tiers", "context", "window", "today a/m", "total a/m",
        "last")]
    for x in rows:
        ac = x["autocompact_pct"]
        ac_s = "-" if ac is None else str(ac) + ("~" if x["thresholds_from"] == FROM_TABLE else "")
        ctx = "%dk %d%%" % ((x["tokens"] or 0) // 1000, x["pct"]) if x["pct"] is not None else "-"
        today = "%d/%d" % (x["compacts_today"]["auto"], x["compacts_today"]["manual"])
        total = "%d/%d" % (x["compacts_total"]["auto"], x["compacts_total"]["manual"])
        mode = "%-5s " % x.get("mode", "?") if with_mode else ""
        out.append("%-*s %s%5s %-8s %-14s %-9s %-11s %-9s %s%s%s" % (
            w, x["name"], mode, ac_s, x["tiers"] or "-", ctx, x["window_source"], today, total, hm(x["last_compact"]),
            "  ⚠ turn above the threshold without compaction" if x["warn"] else "",
            "" if x["alive"] else "  (ended)"))
    ta = sum(x["compacts_today"]["auto"] for x in rows)
    tm = sum(x["compacts_today"]["manual"] for x in rows)
    out.append("sessions %d · with ⚠ %d · compactions today: auto %d, manual %d"
               % (len(rows), sum(x["warn"] for x in rows), ta, tm))
    return "\n".join(out)


def main(argv: list) -> int:
    args = list(argv)
    since_s, as_json, show_all = None, False, False
    while args:
        a = args.pop(0)
        if a == "--since" and args:
            since_s = args.pop(0)
        elif a == "--json":
            as_json = True
        elif a == "--all":
            show_all = True
        else:
            print("aia stats: unexpected %r\n\n%s" % (a, __doc__.split("\n")[0]), file=sys.stderr)
            return 2
    if since_s:
        try:
            since = datetime.datetime.strptime(since_s, "%Y-%m-%d").timestamp()
        except ValueError:
            print("aia stats: --since YYYY-MM-DD", file=sys.stderr)
            return 2
    else:
        since = datetime.datetime.fromtimestamp(state.now()).replace(
            hour=0, minute=0, second=0, microsecond=0).timestamp()
    rows = collect(config.load(), since, show_all)
    print(json.dumps(rows, ensure_ascii=False, indent=1) if as_json else table(rows, since))
    if not as_json:
        from . import reply_shape
        line = reply_shape.stats_line(since)
        if line:
            print(line)
    return 0
