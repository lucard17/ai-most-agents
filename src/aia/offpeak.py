"""Off-peak planning — is it peak or off-peak now, and when does the next window change (spec: off-peak).

The schedule is the same rule the priced models' money uses (`usage.peak_utc` in the config): peak = `[from, to)` UTC
hours on the given weekdays (0 = Monday), all other time is off-peak. Autonomous, non-interactive work is planned for
off-peak; interactive and short work goes as it comes.

  aia offpeak [--json] [--at EPOCH]   the state now (or at EPOCH) and the next change
"""

from __future__ import annotations

import json
import sys
import time

from . import config, state, usage

DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def describe(pr: usage.Pricing) -> str:
    """The schedule in words: weekdays and UTC hours, or 'always off-peak' when no peak hours are set."""
    if not pr.hours or not pr.weekdays:
        return "always off-peak"
    ws = sorted(d for d in pr.weekdays if 0 <= d <= 6)
    runs = []
    start = prev = ws[0]
    for d in ws[1:]:
        if d == prev + 1:
            prev = d
        else:
            runs.append((start, prev))
            start = prev = d
    runs.append((start, prev))
    ds = ", ".join(DAYS[a] if a == b else ("%s-%s" % (DAYS[a], DAYS[b])) for a, b in runs)
    hs = ", ".join("%02d-%02d" % (a % 24, b % 24) for a, b in pr.hours)
    return "weekdays %s, UTC hours %s" % (ds, hs)


def next_change(now: float, pr: usage.Pricing):
    """The epoch of the first hour boundary after `now` where the peak state flips, None when it never does."""
    cur = pr.peak(now)
    t = int(now) - int(now) % 3600 + 3600
    for _ in range(24 * 15):
        if pr.peak(t) != cur:
            return t
        t += 3600
    return None


def _local(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def _dur(sec) -> str:
    sec = max(0, int(sec))
    if sec >= 3600:
        h, m = divmod(sec, 3600)
        return "%dh %dm" % (h, m // 60)
    if sec >= 60:
        return "%dm" % (sec // 60)
    return "%ds" % sec


def status(now: float | None = None, cfg: dict | None = None, pr: usage.Pricing | None = None) -> dict:
    """The peak state at `now`, the schedule and the next change; `next_offpeak` is the next moment off-peak starts."""
    now = state.now() if now is None else float(now)
    pr = pr or usage.Pricing(cfg)
    cur = bool(pr.peak(now))
    nxt = next_change(now, pr)
    off_ts = now if not cur else nxt
    out = {
        "now": int(now),
        "local": _local(now),
        "peak": cur,
        "schedule": {"hours_utc": [[int(a), int(b)] for a, b in pr.hours], "weekdays": sorted(pr.weekdays),
                     "off_peak_factor": pr.factor, "text": describe(pr)},
        "next_change": None if nxt is None else {
            "ts": int(nxt), "peak": bool(pr.peak(nxt)), "in_sec": max(0, int(nxt - now)), "local": _local(nxt)},
        "next_offpeak": None if off_ts is None else {
            "ts": int(off_ts), "in_sec": max(0, int(off_ts - now)), "local": _local(off_ts),
            "remind_at": _local(off_ts)},
    }
    return out


def text(st: dict) -> str:
    head = "now: peak" if st["peak"] else "now: off-peak"
    parts = [head, "schedule: %s (usage.peak_utc)" % st["schedule"]["text"]]
    nc = st["next_change"]
    if nc:
        what = "peak starts" if nc["peak"] else "off-peak starts"
        parts.append("%s %s %s (in %s)" % (what, nc["local"], time.strftime("%Z", time.localtime(nc["ts"])),
                                           _dur(nc["in_sec"])))
    lines = ["; ".join(parts)]
    no = st.get("next_offpeak")
    if st["peak"] and no:
        lines.append("off-peak from %s — schedule: aimost remind add \"%s\" \"<what to do>\"" % (
            no["local"], no["remind_at"]))
    return "\n".join(lines)


def main(argv: list) -> int:
    as_json, at, i = False, None, 0
    try:
        while i < len(argv):
            if argv[i] == "--json":
                as_json = True
            elif argv[i] == "--at" and i + 1 < len(argv):
                at = float(argv[i + 1])
                i += 1
            else:
                raise ValueError(argv[i])
            i += 1
    except ValueError as e:
        print("aia offpeak: bad argument %s" % e, file=sys.stderr)
        return 2
    st = status(now=at, cfg=config.load())
    print(json.dumps(st, indent=1) if as_json else text(st))
    return 0
