"""aia.limits — cache file, history file (compaction, status) and the limits.* options that size them."""

from __future__ import annotations

import datetime
import json
import os
from .. import locks, state
from .base import _limits_cfg, _num
from .subs import subscriptions


HISTORY_MAX_BYTES = 4 * 1024 * 1024
HISTORY_COMPACT_BYTES = 256 * 1024   # past this the history is compacted: older repeats of one state are dropped


HISTORY_FULL_HOURS = 48              # the recent part keeps every sample
CACHE_NAME = "limits-cache.json"


HISTORY_NAME = "limits-history.jsonl"
ALERT_AFTER = 3        # consecutive failed polls of one subscription before Attention shows it (limits.alert_after)


def cache_path() -> str:
    return os.path.join(state.data_dir(), CACHE_NAME)


def history_path() -> str:
    return os.path.join(state.data_dir(), HISTORY_NAME)


def max_age(cfg: dict) -> float:
    v = _num(_limits_cfg(cfg).get("max_age", 120))
    return v if v is not None and v >= 0 else 120.0


def history_days(cfg: dict) -> int:
    v = _num(_limits_cfg(cfg).get("history_days", 30))
    return int(v) if v is not None and v >= 0 else 30


def alert_after(cfg: dict) -> int:
    """Consecutive failed polls of one subscription before the panel's Attention shows it (`limits.alert_after`)."""
    v = _num(_limits_cfg(cfg).get("alert_after", ALERT_AFTER))
    return int(v) if v is not None and v >= 1 else ALERT_AFTER


def _anchor_ts(v):
    """The anchor date of a subscription (`limits.providers.<alias>.anchor`): a unix second, an ISO date/time
    ("2026-12-16T04:44:19Z", a naive one is this machine's local time) or a date ("2026-12-16", local midnight);
    None for anything else."""
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
        return int(v)
    if not isinstance(v, str) or not v.strip():
        return None
    txt = v.strip()
    try:
        if len(txt) == 10:
            d = datetime.datetime.strptime(txt, "%Y-%m-%d")
        else:
            d = datetime.datetime.fromisoformat(txt.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.astimezone()
    return int(d.timestamp())


def _cost_month(v):
    n = _num(v)
    return float(n) if n is not None and n > 0 else None


def _read_cache():
    try:
        with open(cache_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or _num(d.get("at")) is None or not isinstance(d.get("subscriptions"), list):
        return None
    return d


def _write_cache(rows: list, now: float) -> None:
    try:
        locks.atomic_write(cache_path(), json.dumps({"at": int(now), "subscriptions": rows}, ensure_ascii=False))
    except OSError:
        pass


def anchors(cfg: dict) -> dict:
    """{alias: unix} of the configured subscription anchors (`limits.providers.<alias>.anchor`); a new subscription
    period after a pause gets a new anchor."""
    out = {}
    try:
        subs = subscriptions(cfg)
    except Exception:
        subs = []
    for sub in subs:
        opts = sub.get("options") if isinstance(sub.get("options"), dict) else {}
        an = _anchor_ts(opts.get("anchor"))
        if an is not None and isinstance(sub.get("alias"), str):
            out[sub["alias"]] = an
    return out


def costs(cfg: dict) -> dict:
    """{alias: USD per month} of the configured subscription prices (`limits.providers.<alias>.cost_usd_month`)."""
    out = {}
    try:
        subs = subscriptions(cfg)
    except Exception:
        subs = []
    for sub in subs:
        opts = sub.get("options") if isinstance(sub.get("options"), dict) else {}
        cm = _cost_month(opts.get("cost_usd_month"))
        if cm is not None and isinstance(sub.get("alias"), str):
            out[sub["alias"]] = cm
    return out


def _hist_line(row: dict, now: float) -> str:
    h = {"at": int(now), "alias": row["alias"], "family": row["family"], "status": row["status"]}
    if row.get("status") == "error":
        if row.get("error"):
            h["e"] = str(row["error"])[:120]
        if row.get("error_count"):
            h["ec"] = int(row["error_count"])
        if row.get("last_ok"):
            h["lo"] = int(row["last_ok"])
    if row.get("windows"):
        h["w"] = {w["key"]: w["used_percent"] for w in row["windows"]}
        wr = {w["key"]: int(w["resets_at"]) for w in row["windows"] if _num(w.get("resets_at")) is not None}
        if wr:
            h["wr"] = wr
    if row.get("balances"):
        h["b"] = {b["currency"]: b["amount"] for b in row["balances"]}
    if "capacity" in row:
        h["c"] = row["capacity"]
    if row.get("anchor"):
        h["an"] = int(row["anchor"])
    if row.get("cost_usd_month"):
        h["cm"] = row["cost_usd_month"]
    return json.dumps(h, ensure_ascii=False, separators=(",", ":"))


def _trim_history(path: str, cutoff: float) -> None:
    kept = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                try:
                    r = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(r, dict) and _num(r.get("at")) is not None and r["at"] >= cutoff:
                    kept.append(raw if raw.endswith("\n") else raw + "\n")
    except OSError:
        return
    try:
        locks.atomic_write(path, "".join(kept))
    except OSError:
        pass


def _compact_history(path: str, now: float, full_hours: int = HISTORY_FULL_HOURS) -> None:
    """Compaction of the history: the samples younger than `full_hours` stay as they are; for an older alias a line is
    kept only when its state changed (status, windows and their resets, balances, slots, anchor), so the change points
    that `correlate` joins survive while the repeats are dropped."""
    cutoff = now - full_hours * 3600
    kept, seen, dropped = [], {}, False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                try:
                    r = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(r, dict) or _num(r.get("at")) is None:
                    continue
                if r["at"] < cutoff:
                    alias = r.get("alias")
                    state = (r.get("status"), r.get("w"), r.get("wr"), r.get("b"), r.get("c"), r.get("an"))
                    key = json.dumps(state, sort_keys=True, ensure_ascii=False)
                    if seen.get(alias) == key:
                        dropped = True
                        continue
                    seen[alias] = key
                kept.append(raw if raw.endswith("\n") else raw + "\n")
    except OSError:
        return
    if not dropped:
        return
    try:
        locks.atomic_write(path, "".join(kept))
    except OSError:
        pass


def _append_history(rows: list, now: float, days: int) -> None:
    if not rows:
        return
    path = history_path()
    try:
        with open(path, "a", encoding="utf-8") as f:
            for r in rows:
                f.write(_hist_line(r, now) + "\n")
        if os.path.getsize(path) > HISTORY_COMPACT_BYTES:
            _compact_history(path, now)
        if days and os.path.getsize(path) > HISTORY_MAX_BYTES:
            _trim_history(path, now - days * 86400)
    except OSError:
        pass


def _history_status() -> dict:
    """{alias: {"last_ok", "errors", "error_since"[, "w", "wr", "w_at", "b", "b_at", "c"]}} from the history, scanned
    newest first: the trailing run of `error` lines, the last `ok` time of each subscription and — when an ok line
    carried them — its last known windows (`w`, `wr`, `w_at`), balances (`b`, `b_at`) and capacity (`c`)."""
    out = {}
    try:
        with open(history_path(), encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return out
    for raw in reversed(lines):
        try:
            h = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(h, dict):
            continue
        a, st, at = h.get("alias"), h.get("status"), _num(h.get("at"))
        if not isinstance(a, str) or at is None:
            continue
        cur = out.setdefault(a, {"last_ok": None, "errors": 0, "error_since": None, "open": True})
        if st == "ok":
            if cur["last_ok"] is None:
                cur["last_ok"] = int(at)
            cur["open"] = False
            if isinstance(h.get("w"), dict) and h["w"] and "w" not in cur:
                cur["w"] = h["w"]
                cur["wr"] = h["wr"] if isinstance(h.get("wr"), dict) else {}
                cur["w_at"] = int(at)
            if isinstance(h.get("b"), dict) and h["b"] and "b" not in cur:
                cur["b"] = h["b"]
                cur["b_at"] = int(at)
            if "c" in h and "c" not in cur:
                cur["c"] = h["c"]
        elif st == "error":
            if cur["open"]:
                cur["errors"] += 1
                cur["error_since"] = int(at)
        else:
            cur["open"] = False
    return out
