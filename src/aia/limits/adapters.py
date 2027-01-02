"""aia.limits — source adapters, one per family (claude, minimax, deepseek, go, kodik, tesla, local, jev, codex)."""

from __future__ import annotations

import datetime
import json
import os
import re
import shlex
import subprocess
from . import http
from .. import codex, deepseek, providers
from .base import _fail, _iso_float, _iso_ts, _ms_reset, _num, _ok, _used_from_remaining
from .keys import _config_key, _profile_key
from .subs import _so


MINIMAX_URL = "https://api.minimax.io/v1/token_plan/remains"
DEEPSEEK_URL = deepseek.BALANCE_URL


GO_URL = "https://opencode.ai/inference/go/v1/usage"
KODIK_URL = "https://api.kodikrouter.ru/v1/me"


TESLA_CMD = ("tesla-slot", "status")
CLAUDE_STALE = 2 * 3600


GO_WINDOWS = (("5h", "rolling"), ("week", "weekly"), ("month", "monthly"))


def _claude(cfg: dict, sub: dict, now: float) -> dict:
    opts = _so(cfg, sub, "claude")
    d = opts.get("dir") or os.environ.get("XDG_RUNTIME_DIR") or ""
    if not d:
        return _fail("statusline", "no snapshot directory (XDG_RUNTIME_DIR or limits.claude.dir)")
    launcher = os.path.basename(sub["launcher"] or "") or "claude"
    name = "claude-usage.json" if launcher == "claude" else "claude-usage-%s.json" % launcher
    try:
        with open(os.path.join(os.path.expanduser(str(d)), name), encoding="utf-8") as f:
            snap = json.load(f)
    except FileNotFoundError:
        return _fail("statusline", "no snapshot %s — the status line of a live Claude session writes it" % name)
    except (OSError, ValueError) as e:
        return _fail("statusline", "snapshot %s is not readable (%s)" % (name, type(e).__name__))
    if not isinstance(snap, dict) or _num(snap.get("at")) is None:
        return _fail("statusline", "snapshot %s has no time" % name)
    if isinstance(snap.get("launcher"), str) and snap["launcher"] and snap["launcher"] != launcher:
        return _fail("statusline", "snapshot %s belongs to launcher %s" % (name, snap["launcher"]))
    windows = []
    for wkey, sname in (("5h", "five_hour"), ("week", "seven_day")):
        w = snap.get(sname)
        if not isinstance(w, dict):
            continue
        pct = _num(w.get("used_percentage"))
        if pct is None:
            continue
        resets = _num(w.get("resets_at"))
        windows.append({"key": wkey, "used_percent": round(pct, 1),
                        "resets_at": int(resets) if resets is not None else None})
    at = int(snap["at"])
    notes = [] if windows else ["no windows in the snapshot"]
    stale = now - at > CLAUDE_STALE
    if stale:
        notes.append("snapshot %d min old" % ((now - at) // 60))
    part = _ok("statusline", windows=windows, notes=notes, at=at)
    if stale:
        part["stale"] = True
    return part


def _minimax(cfg: dict, sub: dict, now: float) -> dict:
    obj = providers.provider_object(cfg, sub["provider"])
    key = _config_key(cfg, sub)
    if not key:
        where = str(obj.get("key_var") or "key")
        if obj.get("key_file"):
            where += " in " + str(obj["key_file"])
        return _fail("quota", "no key: " + where)
    url = _so(cfg, sub, "minimax").get("url") or obj.get("limits_url") or MINIMAX_URL
    proxy = _so(cfg, sub, "minimax").get("proxy") or providers.provider_value(sub["provider"], "proxy")
    data, err = http._get_json(str(url), key, proxy=str(proxy or "").strip())
    if err:
        return _fail("quota", err)
    models = data.get("model_remains") if isinstance(data, dict) else None
    items = [m for m in models if isinstance(m, dict)] if isinstance(models, list) else []
    if not items:
        base = data.get("base_resp") if isinstance(data, dict) else None
        msg = base.get("status_msg") if isinstance(base, dict) else ""
        return _fail("quota", str(msg) if msg else "no model_remains in the answer")
    m = next((x for x in items if x.get("model_name") == "general"), items[0])
    windows = []
    used = _used_from_remaining(m.get("current_interval_remaining_percent"))
    if used is not None:
        windows.append({"key": "5h", "used_percent": used, "resets_at": _ms_reset(now, m.get("remains_time"))})
    used = _used_from_remaining(m.get("current_weekly_remaining_percent"))
    if used is not None:
        windows.append({"key": "week", "used_percent": used,
                        "resets_at": _ms_reset(now, m.get("weekly_remains_time"))})
    if not windows:
        return _fail("quota", "no windows in the answer")
    return _ok("quota", windows=windows)


def _deepseek(cfg: dict, sub: dict, now: float) -> dict:
    key = _config_key(cfg, sub)
    if not key and sub["provider"] == "deepseek":
        key = deepseek.any_key(cfg)
    if not key:
        return _fail("balance", "no key (deepseek key_file / key_var_template)")
    url = _so(cfg, sub, "deepseek").get("url") or DEEPSEEK_URL
    data, err = http._get_json(str(url), key)
    if err:
        return _fail("balance", err)
    infos = data.get("balance_infos") if isinstance(data, dict) else None
    for info in infos if isinstance(infos, list) else []:
        if isinstance(info, dict) and info.get("currency") == "USD":
            v = _num(info.get("total_balance"))
            if v is not None:
                notes = ["is_available=false"] if data.get("is_available") is False else []
                return _ok("balance", balances=[{"currency": "USD", "amount": v}], notes=notes)
    return _fail("balance", "no USD balance in the answer")


def _go(cfg: dict, sub: dict, now: float) -> dict:
    key, err = _profile_key(cfg, sub)
    if err:
        return _fail("usage", err)
    prof = providers.profile_for(sub["launcher"], cfg) or {}
    penv = prof.get("env") if isinstance(prof.get("env"), dict) else {}
    proxy = (_so(cfg, sub, "go").get("proxy") or penv.get("HTTPS_PROXY") or penv.get("HTTP_PROXY")
             or providers.provider_value(sub["provider"], "proxy"))
    url = _so(cfg, sub, "go").get("url") or GO_URL
    data, err = http._get_json(str(url), key, proxy=str(proxy or "").strip())
    if err:
        return _fail("usage", err)
    usage = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(usage, dict):
        return _fail("usage", "no usage in the answer")
    windows, notes = [], []
    for wkey, name in GO_WINDOWS:
        w = usage.get(name)
        if not isinstance(w, dict):
            continue
        st = w.get("status")
        if isinstance(st, str) and st and st != "ok":
            notes.append("%s: status %s" % (wkey, st))
        pct = _num(w.get("percent"))
        if pct is not None:
            windows.append({"key": wkey, "used_percent": round(pct, 1), "resets_at": _iso_ts(w.get("resetsAt"))})
    if not windows:
        return _fail("usage", "no windows in the answer")
    return _ok("usage", windows=windows, notes=notes)


def _kodik(cfg: dict, sub: dict, now: float) -> dict:
    key, err = _profile_key(cfg, sub)
    if err:
        return _fail("balance", err)
    url = _so(cfg, sub, "kodik").get("url") or KODIK_URL
    data, err = http._get_json(str(url), key, direct=True)
    if err:
        return _fail("balance", err)
    org = data.get("org") if isinstance(data, dict) else None
    v = _num(org.get("credit_balance")) if isinstance(org, dict) else None
    if v is None:
        return _fail("balance", "no org.credit_balance in the answer")
    return _ok("balance", balances=[{"currency": "RUB", "amount": v}])


def _tesla(cfg: dict, sub: dict, now: float) -> dict:
    cmd = _so(cfg, sub, "tesla").get("cmd") or list(TESLA_CMD)
    if isinstance(cmd, str):
        cmd = shlex.split(cmd)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError) as e:
        return _fail("slots", "tesla-slot: " + type(e).__name__)
    if r.returncode != 0:
        why = " ".join((r.stderr or "").split())[:160]
        return _fail("slots", why or "tesla-slot status exited %d" % r.returncode)
    total = used = 0
    notes = []
    for line in (r.stdout or "").splitlines():
        s = line.strip()
        m = re.match(r"^slot\s+\d+\s+\S+\s+\d+:\s+(.+)$", s)
        if m:
            total += 1
            if m.group(1).strip() != "free":
                used += 1
        elif s.startswith("server:") or s.startswith("slot windows:"):
            notes.append(s)
    if not total:
        return _fail("slots", "unexpected tesla-slot output")
    return _ok("slots", capacity={"total": total, "used": used, "free": total - used}, notes=notes)


def _local(cfg: dict, sub: dict, now: float) -> dict:
    url = _so(cfg, sub, "local").get("url")
    if not url:
        return {"source": "health", "status": "unknown", "error": "", "windows": [], "balances": [],
                "notes": ["no health URL (limits.local.url)"]}
    data, err = http._get_json(str(url), "", timeout=5, direct=True)
    if err:
        return _fail("health", err)
    return _ok("health", notes=["running"])


def _jev(cfg: dict, sub: dict, now: float) -> dict:
    opts = _so(cfg, sub, "jev")
    root = os.path.expanduser(str(opts.get("journal") or ""))
    if not root or not os.path.isdir(root):
        return _fail("journal", "no journal directory (limits.jev.journal)")
    price = _num(opts.get("price_usd_per_1m")) or 0.0
    now_dt = datetime.datetime.fromtimestamp(now)
    month_start = now_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    today = now_dt.date()
    today_b = {"requests": 0, "input_tokens": 0}
    month_b = {"requests": 0, "input_tokens": 0}
    errors = 0
    mon_dir = os.path.join(root, now_dt.strftime("%Y-%m"))
    try:
        task_dirs = sorted(os.listdir(mon_dir))
    except OSError:
        task_dirs = []
    for name in task_dirs:
        try:
            with open(os.path.join(mon_dir, name, "events.jsonl"), encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            continue
        for raw in lines:
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            ts = _iso_float(ev.get("ts"))
            if ts is None or ts < month_start:
                continue
            kind = ev.get("ev")
            if kind == "jev":
                u = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
                tokens = int(_num(u.get("input_tokens")) or 0)
                month_b["requests"] += 1
                month_b["input_tokens"] += tokens
                if datetime.datetime.fromtimestamp(ts).date() == today:
                    today_b["requests"] += 1
                    today_b["input_tokens"] += tokens
            elif kind == "jev_error":
                errors += 1

    def cost(b):
        return round(b["input_tokens"] / 1e6 * price, 6)

    spend = {"currency": "USD",
             "today": {"requests": today_b["requests"], "input_tokens": today_b["input_tokens"], "amount": cost(today_b)},
             "month": {"requests": month_b["requests"], "input_tokens": month_b["input_tokens"], "amount": cost(month_b)},
             "month_errors": errors}
    return _ok("journal", spend=spend, notes=["no quota API: spend from the journal"])


def _codex(cfg: dict, sub: dict, now: float) -> dict:
    """Codex roles' account limits: the rate limits the newest rollout's last token_count saw. The roles come from
    the wake list (adapter = codex) and their session ids from the bridge's session map, unless the entry names a
    `role`; `root`/`sessions_map` override the rollout root and the map."""
    opts = _so(cfg, sub, "codex")
    root = os.path.expanduser(str(opts.get("root") or codex.sessions_root(cfg)))
    smap = codex.session_map(os.path.expanduser(str(opts["sessions_map"])) if opts.get("sessions_map")
                             else codex.map_path(cfg))
    roles = [str(opts["role"])] if opts.get("role") else sorted(codex.roles(cfg))
    if not roles:
        return _fail("codex", "no Codex roles in the wake list (adapter = codex)")
    best = {}
    for r in roles:
        sid = smap.get(r)
        if not sid:
            continue
        rl = codex.rollout_limits(codex.find_rollout(sid, root))
        if rl and (not best or rl.get("at", 0) > best.get("at", 0)):
            best = rl
    if not best:
        return _fail("codex", "no Codex rollout with rate limits for %s" % ", ".join(roles))
    windows = []
    for side in ("primary", "secondary"):
        w = best.get(side)
        if not isinstance(w, dict):
            continue
        pct = _num(w.get("used_percent"))
        if pct is None:
            continue
        mins = _num(w.get("window_minutes"))
        key = "5h" if mins == 300 else "week" if mins == 10080 else "month" if mins == 43200 else (
            "%dm" % int(mins) if mins else "window")
        resets = _num(w.get("resets_at"))
        windows.append({"key": key, "used_percent": round(pct, 1),
                        "resets_at": int(resets) if resets is not None else None})
    if not windows:
        return _fail("codex", "rate limits carry no windows")
    at = int(best.get("at") or now)
    notes = ["plan %s" % best["plan_type"]] if isinstance(best.get("plan_type"), str) and best["plan_type"] else []
    stale = now - at > CLAUDE_STALE
    if stale:
        notes.append("snapshot %d min old" % ((now - at) // 60))
    part = _ok("codex", windows=windows, notes=notes, at=at)
    if stale:
        part["stale"] = True
    return part


ADAPTERS = {"claude": _claude, "minimax": _minimax, "deepseek": _deepseek, "go": _go, "kodik": _kodik,
            "codex": _codex, "tesla": _tesla, "local": _local, "jev": _jev}
