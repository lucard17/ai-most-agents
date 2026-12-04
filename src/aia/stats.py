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

from . import claude, config, deliver, procs, state, tiers

KEYS = ("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", tiers.ENV, "CLAUDE_CODE_MAX_CONTEXT_TOKENS")
FROM_PROCESS, FROM_TABLE, FROM_NONE = "process", "table", "none"


def _ts(value) -> Optional[float]:
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def proc_env(pid: int) -> dict:
    """Thresholds and the context window of a process: --settings in its cmdline first (that is how tiers are
    passed), then its environ."""
    found = {}
    argv = procs.cmdline(pid)
    for i, a in enumerate(argv):
        v = argv[i + 1] if a == "--settings" and i + 1 < len(argv) else a[11:] if a.startswith("--settings=") else None
        if not v:
            continue
        try:
            env = (json.loads(v) or {}).get("env") or {}
        except (ValueError, AttributeError):
            try:  # --settings <file>
                with open(v, encoding="utf-8") as f:
                    env = (json.load(f) or {}).get("env") or {}
            except Exception:
                env = {}
        if not isinstance(env, dict):
            continue
        for k in KEYS:
            if k in env and k not in found:
                found[k] = str(env[k])
    for k, v in procs.environ(pid).items():
        if k in KEYS and k not in found:
            found[k] = v
    return found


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
        t = tiers.get(cfg, row.get("name") or "")
        if t:
            return {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": str(t[2]), tiers.ENV: "%d %d %d" % t}, FROM_TABLE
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


def collect(cfg: dict, since: float, show_all: bool) -> list:
    bridge = deliver.aimost()
    override = int((cfg.get("idle") or {}).get("window") or 0)
    rows, seen = [], set()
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
        try:
            slot = int(env.get("CLAUDE_CODE_MAX_CONTEXT_TOKENS") or 0)
        except ValueError:
            slot = 0
        window = claude.window(tok or 0, r["model"], slot or override)
        pct = round(100 * tok / window) if tok is not None else None
        thr = autocompact_threshold(window, ac)
        warn = bool(thr and any(t >= thr for t in r["since_cb"][:-1]))
        tl = (env.get(tiers.ENV) or "").split()
        row = {"name": name, "session_id": sid, "alive": bool(pid), "autocompact_pct": ac,
               "tiers": " ".join(tl[:2]) or None, "thresholds_from": src, "tokens": tok, "window": window, "pct": pct,
               "threshold_tokens": thr, "compacts_today": r["today"], "compacts_total": r["total"],
               "last_compact": r["last"], "warn": warn}
        if bridge:
            row["mode"] = mode_of(bridge, name)
        rows.append(row)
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
    out = ["%-*s %s%5s %-8s %-14s %-11s %-9s %s" % (w, "session", "mode  " if with_mode else "", "auto%", "tiers",
                                                    "context", "today a/m", "total a/m", "last")]
    for x in rows:
        ac = x["autocompact_pct"]
        ac_s = "-" if ac is None else str(ac) + ("~" if x["thresholds_from"] == FROM_TABLE else "")
        ctx = "%dk %d%%" % ((x["tokens"] or 0) // 1000, x["pct"]) if x["pct"] is not None else "-"
        today = "%d/%d" % (x["compacts_today"]["auto"], x["compacts_today"]["manual"])
        total = "%d/%d" % (x["compacts_total"]["auto"], x["compacts_total"]["manual"])
        mode = "%-5s " % x.get("mode", "?") if with_mode else ""
        out.append("%-*s %s%5s %-8s %-14s %-11s %-9s %s%s%s" % (
            w, x["name"], mode, ac_s, x["tiers"] or "-", ctx, today, total, hm(x["last_compact"]),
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
