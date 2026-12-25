"""Text output of the usage views."""

from __future__ import annotations

import datetime as dt

from .common import parse_tz


def _tz_from_config(cfg: dict, flag: str | None):
    spec = flag if flag is not None else (cfg.get("usage", {}).get("tz") or "")
    return spec, parse_tz(spec)


def _fmt_dur(sec) -> str:
    if sec is None:
        return "-"
    sec = int(sec)
    if sec >= 3600:
        return "%.1fh" % (sec / 3600)
    return "%dm" % (sec // 60)


def _text(rep: dict, top: int) -> str:
    lines = ["usage, last %d days (zone: %s). share = ESTIMATED weighted tokens of all sessions (weights: usage.weights); wakes = answers after >= 5 min idle;"
             " cold = cache written after >= 1 h idle or at a session start; cost_usd = money of priced models (parents + sub-agents);"
             " off%% = off-peak share by weighted tokens (`usage.peak_utc`)" % (rep["days"], rep["tz"]), ""]
    lines.append("%-30s %7s %6s %6s %6s %9s %10s %9s %6s" % ("role", "share%", "wakes", ">=1h", ">=6h", "cold n", "med.idle", "cost_usd", "off%"))
    for r in rep["roles"][:top]:
        cost = None
        if "cost_usd" in r or "cost_usd_subagents" in r:
            cost = r.get("cost_usd", 0.0) + r.get("cost_usd_subagents", 0.0)
        lines.append("%-30s %7.1f %6d %6d %6d %9d %10s %9s %6.1f" % (
            r["role"][:30], r["share_pct"], r["wakes"], r["wakes_1h"], r["wakes_6h"], r["cold_n"],
            _fmt_dur(r["median_idle"]), ("%.4f" % cost) if cost is not None else "-", r["offpeak_share_pct"]))
    lines += ["", "by role and provider:", "%-28s %-16s %7s %7s %12s %8s %9s %6s %-18s" % (
        "role", "provider", "reqs", "subs", "tokens", "share%", "cost_usd", "off%", "limit%")]
    for r in rep["roles"][:top]:
        for p in r.get("providers") or []:
            toks = sum(p["tokens"].values()) + sum(p["subagent_tokens"].values())
            lp = p.get("limit_pct") or {}
            lpt = " ".join("%s:%.2f" % (k, v) for k, v in lp.items()) or "-"
            lines.append("%-28s %-16s %7d %7d %12d %8.1f %9s %6.1f %-18s" % (
                r["role"][:28], p["provider"][:16], p["requests"], p["subagent_requests"], toks, p["share_pct"],
                ("%.4f" % p["cost_usd"]) if "cost_usd" in p else "-", p["offpeak_share_pct"], lpt))
    t = rep["total"]
    lines += ["", "wake causes: " + ", ".join("%s %d" % kv for kv in sorted(t["causes"].items(), key=lambda kv: -kv[1])),
              "cold writes: " + ", ".join("%s %d (%.1f%% of limit)" % (k, v["n"], v["share_pct"])
                                          for k, v in t["cold"].items()),
              "peak/off-peak answers: %d / %d, sub-agents: %d / %d (%.1f%% off-peak by weighted tokens)" % (
                  t["peak_requests"], t["offpeak_requests"], t["peak_subagent_requests"],
                  t["offpeak_subagent_requests"], t["offpeak_share_pct"])]
    if "cost_usd" in t or "cost_usd_subagents" in t:
        lines.append("money: USD %.4f (sub-agents %.4f)" % (t.get("cost_usd", 0.0), t.get("cost_usd_subagents", 0.0)))
    return "\n".join(lines)


def _providers_text(rep: dict) -> str:
    lines = ["usage by provider, last %d days. share = ESTIMATED weighted tokens of all sessions (weights: usage.weights);"
             " subagents count in the provider's share and in a separate column; off%% = off-peak share (`usage.peak_utc`)" % rep["days"], "",
             "%-20s %-14s %7s %8s %9s %8s %9s %6s" % ("provider", "family", "share%", "requests", "subagents", "sessions", "cost_usd", "off%")]
    for r in rep["providers"]:
        lines.append("%-20s %-14s %7.1f %8d %9d %8d %9s %6.1f" % (
            r["provider"][:20], r["family"][:14], r["share_pct"], r["requests"], r["subagent_requests"], r["sessions"],
            ("%.4f" % r["cost_usd"]) if "cost_usd" in r else "-", r["offpeak_share_pct"]))
    t = rep["total"]
    lines += ["", "total: %d requests, %d subagents, %d sessions%s" % (
        t["requests"], t["subagent_requests"], t["sessions"],
        (", USD %.4f" % t["cost_usd"]) if "cost_usd" in t else ""),
        "peak/off-peak answers: %d / %d, sub-agents: %d / %d (%.1f%% off-peak by weighted tokens)" % (
            t["peak_requests"], t["offpeak_requests"], t["peak_subagent_requests"],
            t["offpeak_subagent_requests"], t["offpeak_share_pct"])]
    if rep["families"]:
        lines.append("families: " + ", ".join("%s %.1f%%" % (f["family"], f["share_pct"]) for f in rep["families"]))
    return "\n".join(lines)


def _provider_text(rep: dict) -> str:
    lines = ["provider %s (family %s), last %d days: %d answers (+%d sub-agents), %d sessions, share %.1f%%%s" % (
        rep["provider"], rep["family"], rep["days"], rep["requests"], rep["subagent_requests"], rep["sessions"],
        rep["share_pct"], (", USD %.4f" % rep["cost_usd"]) if "cost_usd" in rep else "")]
    if "cost_usd" in rep:
        lines.append("  peak: %d answers, USD %.4f; off-peak: %d answers, USD %.4f (%.1f%% off-peak)" % (
            rep["peak_requests"] + rep["peak_subagent_requests"], rep["peak_cost_usd"],
            rep["offpeak_requests"] + rep["offpeak_subagent_requests"], rep["offpeak_cost_usd"],
            rep["offpeak_share_pct"]))
    else:
        lines.append("  peak: %d answers; off-peak: %d answers (%.1f%% off-peak by weighted tokens)" % (
            rep["peak_requests"] + rep["peak_subagent_requests"],
            rep["offpeak_requests"] + rep["offpeak_subagent_requests"], rep["offpeak_share_pct"]))
    lines += ["", "%-28s %8s %8s %9s %9s %9s" % ("model", "answers", "subagents", "cost_usd", "peak_usd", "off_usd")]
    for m in rep["models"]:
        lines.append("%-28s %8d %8d %9s %9s %9s" % (
            m["model"][:28], m["requests"], m["subagent_requests"],
            ("%.4f" % m["cost_usd"]) if "cost_usd" in m else "-",
            ("%.4f" % m["peak_cost_usd"]) if "cost_usd" in m else "-",
            ("%.4f" % m["offpeak_cost_usd"]) if "cost_usd" in m else "-"))
    if rep["by_day"]:
        lines += ["", "%-12s %8s %8s %8s %9s" % ("day (UTC)", "answers", "subagents", "sessions", "cost_usd")]
        for d in rep["by_day"]:
            day = dt.datetime.fromtimestamp(d["day"], dt.timezone.utc).strftime("%Y-%m-%d")
            lines.append("%-12s %8d %8d %8d %9s" % (
                day, d["requests"], d["subagent_requests"], d["sessions"],
                ("%.4f" % d["cost_usd"]) if "cost_usd" in d else "-"))
    return "\n".join(lines)


def _compare_text(rep: dict) -> str:
    lines = ["priced models by subscription, last %d days: USD at the model's peak price, off-peak x factor (`usage.peak_utc`)" % rep["days"], "",
             "%-14s %-22s %7s %6s %11s %9s %9s %9s %9s %9s" % (
                 "provider", "model", "answers", "subs", "tokens", "USD", "USD peak", "USD off", "$/answer", "$/1k tok")]
    for p in rep["providers"]:
        for m in p["models"]:
            toks = sum(m["tokens"].values())
            lines.append("%-14s %-22s %7d %6d %11d %9.4f %9.4f %9.4f %9.5f %9.6f" % (
                p["provider"][:14], m["model"][:22], m["requests"], m["subagent_requests"], toks, m["cost_usd"],
                m["peak"]["cost_usd"], m["offpeak"]["cost_usd"], m["cost_per_request"], m["cost_per_1k_tokens"]))
    t = rep["total"]
    lines += ["", "total: %d answers (+%d sub-agents), USD %.4f (peak %.4f, off-peak %.4f)" % (
        t["requests"], t["subagent_requests"], t["cost_usd"], t["peak"]["cost_usd"], t["offpeak"]["cost_usd"])]
    return "\n".join(lines)
