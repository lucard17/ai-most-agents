"""aia limits [--json] [--refresh] — subscription limits of the providers in one place (limits spec).

A subscription is an alias of config `providers` (alias -> launcher); a second subscription of one family is another
alias whose config object has `"preset": "<family>"` (e.g. minimax-b) or `"family": "<family>"`. The family chooses the
adapter:

  claude    the status line's snapshot: $XDG_RUNTIME_DIR/claude-usage.json (plain claude) or
            claude-usage-<launcher>.json (a session whose launcher is not plain claude); written by the status line
            when Claude Code reports `rate_limits`
  minimax   GET /v1/token_plan/remains (key of the provider object, as bin/claude-compat finds it): interval, week
  deepseek  GET /user/balance (key as the deepseek config finds it): USD balance
  go        GET /inference/go/v1/usage (key: apiKeyHelper of the provider profile): rolling, weekly, monthly
  kodik     GET /v1/me (key: apiKeyHelper of the provider profile): org.credit_balance, RUB
  codex     the newest Codex rollout of the mapped roles (~/.codex/sessions, codex.sessions_map): the account's
            rate limits from its last `event_msg/token_count` (primary/secondary: used_percent, window_minutes,
            resets_at); windows 5h (300 min), week (10080), month (43200), otherwise <N>m
  tesla     `tesla-slot status`: slots busy/free and the server line (no quota)
  local     GET <limits.local.url>: running or not (no quota)
  jev       events of the journal (limits.jev.journal, limits.jev.price_usd_per_1m): spend today / month; no quota API

A row: alias, family, launcher, source, status (ok | error | unknown), error, at (when the source observed, unix),
fetched_at, windows [{key: "5h" | "week" | "month", used_percent, resets_at}], balances [{currency, amount}], notes;
optional spend, capacity, stale, anchor (the one anchor date of the subscription, `limits.providers.<alias>.anchor`;
every count goes from it). A key goes only into a request header: never into a row, an error text or a log.

`aia limits` serves a result younger than limits.max_age seconds from {data}/limits-cache.json (--refresh polls again)
and appends one compact line per subscription to {data}/limits-history.jsonl (w: window percents, wr: their reset
times when known; lines older than limits.history_days are dropped when the file grows past HISTORY_MAX_BYTES).
`aia limits correlate [--days N] [--json]` joins consecutive snapshots with the subscription's tokens and priced money
from the usage database: tokens and USD per 1% of each window. Sources are configurable: limits.<family>.url (go,
kodik, minimax, deepseek, local), limits.claude.dir, limits.tesla.cmd, limits.jev.journal / price_usd_per_1m.
`limits.disabled` is a list of aliases and families left out of every report.
"""

from __future__ import annotations

import bisect
import datetime
import json
import os
import sqlite3
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Optional

from . import codex, config, deepseek, deliver, locks, providers, state

MINIMAX_URL = "https://api.minimax.io/v1/token_plan/remains"
DEEPSEEK_URL = deepseek.BALANCE_URL
GO_URL = "https://opencode.ai/inference/go/v1/usage"
KODIK_URL = "https://api.kodikrouter.ru/v1/me"
TESLA_CMD = ("tesla-slot", "status")
CLAUDE_STALE = 2 * 3600
HISTORY_MAX_BYTES = 4 * 1024 * 1024
HISTORY_COMPACT_BYTES = 256 * 1024   # past this the history is compacted: older repeats of one state are dropped
HISTORY_FULL_HOURS = 48              # the recent part keeps every sample
PER_PER_MONTH = {"month": 1.0, "week": 365.25 / 7 / 12}   # how many whole windows fit in a month
CACHE_NAME = "limits-cache.json"
HISTORY_NAME = "limits-history.jsonl"
GO_WINDOWS = (("5h", "rolling"), ("week", "weekly"), ("month", "monthly"))
UA = "aia-limits"
TIMEOUT = 20
RETRY_ATTEMPTS = 3     # a transient network failure of one poll is retried with a doubling pause
RETRY_PAUSE = 0.4      # seconds before the second attempt (0.4, 0.8, ...)
ALERT_AFTER = 3        # consecutive failed polls of one subscription before Attention shows it (limits.alert_after)


# ── small helpers ────────────────────────────────────────────────────────────

def _num(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        f = float(v)
    elif isinstance(v, str) and v.strip():
        try:
            f = float(v)
        except ValueError:
            return None
    else:
        return None
    return f if f == f and abs(f) != float("inf") else None


def _iso_ts(v) -> Optional[int]:
    if not isinstance(v, str) or not v:
        return None
    try:
        return int(datetime.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def _iso_float(v) -> Optional[float]:
    if not isinstance(v, str) or not v:
        return None
    try:
        return datetime.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _ms_reset(now: float, v) -> Optional[int]:
    x = _num(v)
    return int(now + x / 1000.0) if x is not None and x > 0 else None


def _used_from_remaining(v) -> Optional[float]:
    x = _num(v)
    return round(max(0.0, min(100.0, 100.0 - x)), 1) if x is not None else None


def _limits_cfg(cfg: dict) -> dict:
    lim = cfg.get("limits") if isinstance(cfg, dict) else None
    return lim if isinstance(lim, dict) else {}


def _opts(cfg: dict, family: str) -> dict:
    v = _limits_cfg(cfg).get(family)
    return v if isinstance(v, dict) else {}


def _aia_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ok(source: str, **kw) -> dict:
    out = {"source": source, "status": "ok", "error": "", "windows": [], "balances": [], "notes": []}
    out.update(kw)
    return out


def _fail(source: str, error: str, **kw) -> dict:
    out = {"source": source, "status": "error", "error": error, "windows": [], "balances": [], "notes": []}
    out.update(kw)
    return out


# ── subscriptions (alias -> launcher -> family) ──────────────────────────────

def _so(cfg: dict, sub: dict, family: str) -> dict:
    """Adapter options: legacy `limits.<family>` (or `limits.jev`) overridden by the entry's own options."""
    base = dict(_opts(cfg, family))
    extra = sub.get("options")
    if isinstance(extra, dict):
        base.update(extra)
    return base


def subscriptions(cfg: dict) -> list:
    """One entry per subscription.

    With `limits.providers` (a map alias -> {"source": <adapter>, ...options}, or an alias -> source string) the map is
    the whole list: the person says which providers are shown and by which source their limits are read; each entry
    also carries the source's own options (url, cmd, dir, journal, price_usd_per_1m, launcher) and may name the
    provider config object (`provider`, when several subscriptions share one source, e.g. minimax and minimax-b each
    with its own key). Without it the list is the aliases of `providers` with the family taken from the
    launcher/preset/family, plus the jev source when `limits.jev.journal` is set (jev is not a session launcher: an
    external orchestrator calls it)."""
    table = providers.table(cfg)
    out = []
    explicit = _limits_cfg(cfg).get("providers")
    if isinstance(explicit, dict) and explicit:
        for alias, ent in explicit.items():
            if not isinstance(alias, str) or not alias.strip():
                continue
            if isinstance(ent, str):
                ent = {"source": ent}
            if not isinstance(ent, dict):
                continue
            source = str(ent.get("source") or ent.get("family") or alias)
            fam = str(ent.get("family") or source)
            launcher = str(table.get(alias) or ent.get("launcher") or "")
            prov = ent.get("provider")
            if not isinstance(prov, str) or not prov:
                prov = alias if alias != source and providers.provider_object(cfg, alias) else source
            out.append({"alias": alias, "family": fam, "provider": prov, "launcher": launcher,
                        "options": {k: v for k, v in ent.items() if k not in ("family", "launcher", "source", "provider")}})
        out.sort(key=lambda s: s["alias"])
        return out
    for alias in table:
        launcher = str(table[alias] or "")
        base = os.path.basename(launcher)
        if base.startswith("claude-") and base != "claude-":
            provider = base[len("claude-"):]
        else:
            provider = base or str(alias)
        obj = providers.provider_object(cfg, provider) if provider else {}
        fam = obj.get("family") if isinstance(obj.get("family"), str) and obj.get("family") else ""
        if not fam:
            fam = obj.get("preset") if isinstance(obj.get("preset"), str) and obj.get("preset") else provider
        out.append({"alias": str(alias), "family": str(fam), "provider": str(provider), "launcher": launcher})
    if _opts(cfg, "jev").get("journal") and not any(s["family"] == "jev" for s in out):
        out.append({"alias": "jev", "family": "jev", "provider": "jev", "launcher": ""})
    out.sort(key=lambda s: s["alias"])
    return out


# ── HTTP and keys ────────────────────────────────────────────────────────────

def _get_json(url: str, key: str = "", timeout: float = TIMEOUT, direct: bool = False, proxy: str = "",
              attempts: Optional[int] = None, pause: Optional[float] = None):
    """(parsed JSON, "") or (None, one-line reason). The key is only in the Authorization header; the error names the
    HTTP code or the exception type, never the request. `proxy` — go through this HTTP proxy (a provider's own
    `proxy`); `direct` — bypass any environment proxy. A transient network failure (URLError, OSError/TimeoutError,
    HTTP 429 or 5xx) is retried `attempts` times (default RETRY_ATTEMPTS) with a doubling pause (RETRY_PAUSE); a
    client error or a bad JSON answer is returned at once."""
    headers = {"Accept": "application/json", "User-Agent": UA}
    if key:
        headers["Authorization"] = "Bearer " + key
    tries = max(1, int(RETRY_ATTEMPTS if attempts is None else attempts))
    nap = RETRY_PAUSE if pause is None else float(pause)
    err = ""
    for i in range(tries):
        if i:
            time.sleep(nap * (2 ** (i - 1)))
        try:
            req = urllib.request.Request(url, headers=headers)
            if proxy:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
            elif direct:
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            else:
                opener = urllib.request.build_opener()
            with opener.open(req, timeout=timeout) as r:
                raw = r.read(400_000)
            data = json.loads(raw.decode("utf-8", "replace") or "{}")
            return data, ""
        except urllib.error.HTTPError as e:
            try:
                e.close()
            except Exception:
                pass
            err = "HTTP %d" % e.code
            if e.code in (429, 500, 502, 503, 504) and i + 1 < tries:
                continue
            return None, err
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", None)
            err = type(reason).__name__ if isinstance(reason, BaseException) else type(e).__name__
            if i + 1 < tries:
                continue
            return None, err
        except ValueError as e:                   # a broken JSON answer is not a network blip
            return None, type(e).__name__
        except OSError as e:
            err = type(e).__name__
            if i + 1 < tries:
                continue
            return None, err
    return None, err or "error"


def _config_key(cfg: dict, sub: dict, env=None) -> str:
    """The key of a config-driven launcher, as bin/claude-compat finds it: the provider folder's `key` first (an
    empty file is no key), then <PROVIDER>_API_KEY, key_env, then key_file + key_var (`key_var_template` is per
    agent — for a subscription the deepseek `any_key` covers it)."""
    env = os.environ if env is None else env
    provider = sub["provider"]
    if provider:
        folder_key = "".join(providers.provider_value(provider, "key").split())
        if folder_key:
            return folder_key
    obj = providers.provider_object(cfg, provider)
    pfx = re.sub(r"[^A-Za-z0-9]", "_", provider or "").upper()
    key = env.get(pfx + "_API_KEY") or "" if pfx else ""
    if not key and obj.get("key_env"):
        key = env.get(str(obj["key_env"])) or ""
    if not key and obj.get("key_file") and obj.get("key_var"):
        key = deepseek._from_file(str(obj["key_file"]), str(obj["key_var"]))
    return key


def _profile_key(cfg: dict, sub: dict):
    """(key, "") from the profile's apiKeyHelper (go, kodik), run with the project root as cwd — that is how the
    helper picks its project; when the root is outside its projects, the repository root is tried."""
    profile = providers.profile_for(sub["launcher"], cfg)
    if not profile:
        return "", "no provider profile"
    helper = profile.get("apiKeyHelper")
    if not isinstance(helper, str) or not helper.strip():
        return "", "no apiKeyHelper in the provider profile"
    cwds = []
    for c in (cfg.get("_root") if isinstance(cfg, dict) else None, _aia_root()):
        if c and c not in cwds and os.path.isdir(str(c)):
            cwds.append(str(c))
    cwds.append(None)
    last = "apiKeyHelper failed"
    for cwd in cwds:
        try:
            r = subprocess.run(helper, shell=True, capture_output=True, text=True, timeout=20, cwd=cwd)
        except (OSError, subprocess.SubprocessError) as e:
            last = "apiKeyHelper failed: " + type(e).__name__
            continue
        key = (r.stdout or "").strip()
        if r.returncode == 0 and key:
            return key, ""
        why = " ".join((r.stderr or "").split())[:160]
        if key:
            why = why.replace(key, "***")
        last = "no key" + (": " + why if why else " (apiKeyHelper gave nothing)")
    return "", last


# ── adapters: family -> normalized partial row ───────────────────────────────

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
    data, err = _get_json(str(url), key)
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
    data, err = _get_json(str(url), key)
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
    data, err = _get_json(str(url), key, proxy=str(proxy or "").strip())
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
    data, err = _get_json(str(url), key, direct=True)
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
    data, err = _get_json(str(url), "", timeout=5, direct=True)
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


# ── collect, cache, history ──────────────────────────────────────────────────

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


NOTIFY_NAME = "limits-notify.json"
RESET_JITTER = 120       # seconds: a resets_at moving by no more than this is the same window (countdown rounding)


def notify_path() -> str:
    return os.path.join(state.data_dir(), NOTIFY_NAME)


def notify_role(cfg: dict) -> str:
    """The role whose ai-most inbox gets threshold / reset / limit-stop events; "" — no events."""
    v = _limits_cfg(cfg).get("notify_role")
    return v.strip() if isinstance(v, str) else ""


def notify_pcts(cfg: dict) -> list:
    """The upward thresholds of a window's used_percent (`limits.notify_pct`, default 90, 95, 100)."""
    raw = _limits_cfg(cfg).get("notify_pct")
    if raw is None:
        raw = [90, 95, 100]
    out = []
    for x in raw if isinstance(raw, (list, tuple)) else []:
        if isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and 0 < x <= 100:
            out.append(float(x))
    return sorted(set(out))


def notify_reset(cfg: dict) -> bool:
    return bool(_limits_cfg(cfg).get("notify_reset", True))


def notify_cooldown(cfg: dict) -> float:
    """Seconds before the same role's limit stop is reported to the notify role again."""
    v = _num(_limits_cfg(cfg).get("notify_cooldown", 600))
    return float(v) if v is not None and v >= 0 else 600.0


def _read_notify() -> dict:
    try:
        with open(notify_path(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _write_notify(d: dict) -> None:
    try:
        locks.atomic_write(notify_path(), json.dumps(d, ensure_ascii=False))
    except OSError:
        pass


def _notify_alerts(cfg: dict, rows: list, now: float) -> None:
    """Threshold / reset events into `limits.notify_role`'s ai-most inbox; fired thresholds are kept per window and
    reset time, so one crossing is reported once and a failed send is retried at the next fresh poll."""
    role = notify_role(cfg)
    if not role:
        return
    pcts, reset_on = notify_pcts(cfg), notify_reset(cfg)
    st = _read_notify()
    new_st: dict = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        alias = str(row.get("alias") or "")
        if not alias:
            continue
        old = st.get(alias) if isinstance(st.get(alias), dict) else {}
        cur: dict = {}
        for w in row.get("windows") or []:
            if not isinstance(w, dict):
                continue
            key = str(w.get("key") or "")
            used = _num(w.get("used_percent"))
            if not key or used is None:
                continue
            reset = _num(w.get("resets_at"))
            cell = old.get(key) if isinstance(old.get(key), dict) else {}
            fired = sorted({float(x) for x in cell.get("fired") or []
                            if isinstance(x, (int, float)) and not isinstance(x, bool)})
            old_reset, was_used = _num(cell.get("resets_at")), _num(cell.get("used"))
            # a reset timestamp computed as now + remaining jitters by the poll's latency/rounding: a new window is
            # minutes or hours ahead of the old one, not seconds
            if reset is not None and old_reset is not None and abs(int(reset) - int(old_reset)) > RESET_JITTER:
                if fired and reset_on:
                    text = "%s: окно %s сброшено (было %.1f%%, стало %.1f%%)" % (
                        alias, key, was_used or 0.0, used)
                    ok = deliver.inbox_put(role, text, sender="aia-limits")
                    state.log("limits", ("notify %s: %s" if ok else "notify %s failed: %s") % (role, text))
                    if ok:
                        fired = []
                else:
                    fired = []
            crossed = [p for p in pcts if used >= p and p not in fired]
            if crossed:
                th = max(crossed)
                text = "%s: окно %s %.1f%% (порог %g%%)" % (alias, key, used, th)
                if used >= 100:
                    text += " — подписка исчерпана"
                if reset is not None:
                    text += ", сброс " + time.strftime("%d.%m %H:%M %Z", time.localtime(reset))
                ok = deliver.inbox_put(role, text, sender="aia-limits")
                state.log("limits", ("notify %s: %s" if ok else "notify %s failed: %s") % (role, text))
                if ok:
                    fired = sorted(set(fired) | {p for p in pcts if used >= p})
            cur[key] = {"resets_at": int(reset) if reset is not None else None,
                        "fired": fired, "used": round(used, 2)}
        # a failed poll (no windows) or a window missing from this poll keeps its previous cell: otherwise the next
        # good poll re-sends the thresholds already sent and a reset during the outage is not noticed
        for key, cell in old.items():
            if key not in cur and isinstance(cell, dict):
                cur[key] = cell
        if cur:
            new_st[alias] = cur
    _write_notify(new_st)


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


def _finish(sub: dict, part: dict, now: float) -> dict:
    row = {"alias": sub["alias"], "family": sub["family"], "launcher": sub["launcher"],
           "source": part.get("source", ""), "status": part.get("status", "ok"), "error": part.get("error", "") or "",
           "at": int(part.get("at", now)), "fetched_at": int(now),
           "windows": part.get("windows") or [], "balances": part.get("balances") or [],
           "notes": part.get("notes") or []}
    opts = sub.get("options") if isinstance(sub.get("options"), dict) else {}
    an = _anchor_ts(opts.get("anchor"))
    if an is not None:
        row["anchor"] = an
    cm = _cost_month(opts.get("cost_usd_month"))
    if cm is not None:
        row["cost_usd_month"] = cm
    for k in ("spend", "capacity", "stale"):
        if k in part:
            row[k] = part[k]
    return row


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
    """{alias: {"last_ok", "errors", "error_since"}} from the history, scanned newest first: the trailing run of
    `error` lines and the last `ok` time of each subscription."""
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
        elif st == "error":
            if cur["open"]:
                cur["errors"] += 1
                cur["error_since"] = int(at)
        else:
            cur["open"] = False
    return out


def _track_state(row: dict, prior: dict, hist: dict, now: float, alert_after_n: int) -> None:
    """`last_ok` / `error_count` / `error_since` of one collect row from the previous cache row and the history;
    a failure is logged on its first poll, at the alert threshold, and a recovery after a failure."""
    a = row.get("alias")
    p = prior.get(a) or {}
    h = hist.get(a) or {}
    if row.get("status") == "ok":
        row["last_ok"] = int(now)
        if p.get("status") == "error":
            n = int(p.get("error_count") or 1)
            state.log("limits", "%s: ok after %d failed poll(s) (%s)" % (a, n, p.get("error") or "?"))
    elif row.get("status") == "error":
        if p:
            if p.get("status") == "error":
                n = int(p.get("error_count") or 1) + 1
                since = p.get("error_since") or int(now)
            else:
                n = 1
                since = int(now)
        else:
            n = int(h.get("errors") or 0) + 1
            since = (h.get("error_since") if h.get("errors") else None) or int(now)
        lo = (p.get("last_ok") if p.get("status") == "ok" else p.get("last_ok")) or \
             (p.get("fetched_at") if p.get("status") == "ok" else None) or h.get("last_ok")
        row["error_count"] = n
        row["error_since"] = int(since)
        if lo:
            row["last_ok"] = int(lo)
        if n == 1 or n == max(2, alert_after_n):
            state.log("limits", "%s: %s error %s x%d%s" % (
                a, row.get("source") or "", row.get("error") or "?", n,
                (" (last ok %s)" % _fmt_ts(lo, now)) if lo else ""))


COLLECT_WAIT = 5.0      # seconds a poll waits for another poll (limits lock) before it takes the cache


def collect(cfg: dict, refresh: bool = False, now: Optional[float] = None) -> list:
    """The rows of all subscriptions; a result younger than limits.max_age and for the same aliases comes from the
    cache. One adapter's failure is its row's error, never the others'. A failed row carries `error_count` (consecutive
    failed polls), `error_since` and `last_ok` (the last successful poll of that subscription); a successful row carries
    `last_ok`."""
    now = time.time() if now is None else now
    subs = subscriptions(cfg)
    keys = [(s["alias"], s["family"], s["launcher"]) for s in subs]
    def fresh(cache, since=None):
        if cache is None:
            return None
        rows = cache["subscriptions"]
        if [(r.get("alias"), r.get("family"), r.get("launcher")) for r in rows if isinstance(r, dict)] != keys:
            return None
        if since is not None and cache["at"] >= int(since):      # polled by another process while this one waited
            return rows
        return rows if not refresh and now - cache["at"] <= max_age(cfg) else None

    hit = fresh(_read_cache())
    if hit is not None:
        return hit
    t0 = time.time()
    try:
        with locks.held("limits", wait=COLLECT_WAIT, what="limits poll"):
            prev_cache = _read_cache()
            hit = fresh(prev_cache, t0)
            if hit is not None:
                return hit
            return _poll(cfg, subs, now, prev_cache)
    except locks.Busy as e:      # another process is polling: its result is the cache, never a second poll
        state.log("limits", "poll skipped: %s" % e)
        cur = _read_cache()
        return cur["subscriptions"] if cur is not None else []


def _poll(cfg: dict, subs: list, now: float, prev_cache) -> list:
    rows = []
    for sub in subs:
        fn = ADAPTERS.get(sub["family"])
        if fn is None:
            part = _fail("", "unknown family %r" % sub["family"])
        else:
            try:
                part = fn(cfg, sub, now)
            except Exception as e:      # an adapter's surprise never hides the other subscriptions
                part = _fail("", "adapter failed: " + type(e).__name__)
        rows.append(_finish(sub, part, now))
    prior = {r["alias"]: r for r in (prev_cache or {}).get("subscriptions", []) if isinstance(r, dict) and r.get("alias")}
    hist = _history_status()
    after = alert_after(cfg)
    for row in rows:
        _track_state(row, prior, hist, now, after)
    _write_cache(rows, now)
    _append_history(rows, now, history_days(cfg))
    try:
        _notify_alerts(cfg, rows, now)
    except Exception as e:      # an alert must never break the poll
        state.log("limits", "notify error: %r" % (e,))
    return rows


# ── correlate: limit % against tokens / money of the same subscription ───────

def _pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (vx * vy) ** 0.5


def _history_rows(path: str, since: float) -> list:
    rows = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                try:
                    r = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(r, dict) or _num(r.get("at")) is None:
                    continue
                if r["at"] < since or not isinstance(r.get("w"), dict):
                    continue
                rows.append(r)
    except OSError:
        return []
    return rows


def correlate(cfg: dict, days: int = 14, now: Optional[float] = None, history: Optional[str] = None,
              db: Optional[str] = None) -> dict:
    """How much of a subscription's usage one percent of a limit window buys: from the snapshot where the window last
    changed to the snapshot where it rose again (with no reset between them — the percent did not fall and the reset
    time recorded in both, when present, is the same), against the tokens and the priced money of that subscription's
    events in the time in between; the tokens of the intervals where the whole percent had not ticked yet pile up to the
    next rise. Per alias and window: pairs,
    summed percent / tokens / USD, tokens and USD per 1% (`tokens_per_pct`, `usd_per_pct`), Pearson r between the
    percent step and the tokens (`r`) / the USD (`r_usd`), and the full-window estimate (per 1% x 100). A gap longer
    than 5 h is not used for the rolling 5h window. A subscription with no snapshots, or a missing database, gives an
    empty or partial answer, never an error."""
    now = time.time() if now is None else now
    since = now - days * 86400
    anch = anchors(cfg)
    cost_of = costs(cfg)
    hist = _history_rows(history or history_path(), since)
    out = {"days": days, "generated": int(now), "aliases": []}
    if not hist:
        return out
    by: dict = {}
    for r in hist:
        if isinstance(r.get("alias"), str):
            by.setdefault(r["alias"], []).append(r)
    con, pr, usage = None, None, None
    try:
        from . import usage
        pr = usage.Pricing(cfg)
        dbp = db or usage.db_path()
        if os.path.exists(dbp):
            con = sqlite3.connect("file:%s?mode=ro" % dbp, uri=True, timeout=5)
    except Exception:
        con = None
    try:
        for alias in sorted(by):
            a0 = anch.get(alias, 0)
            snaps = sorted((r for r in by[alias] if r["at"] >= a0), key=lambda r: r["at"])
            if not snaps:
                continue
            ded = []
            for r in snaps:                 # two snapshots of one second: the last one counts
                if ded and int(ded[-1]["at"]) == int(r["at"]):
                    ded[-1] = r
                else:
                    ded.append(r)
            snaps = ded
            family = next((s.get("family") for s in reversed(snaps) if isinstance(s.get("family"), str)), alias)
            ts_list, p_tok, p_usd = [], [0], [0.0]
            if con is not None:
                try:
                    for ts, model, inp, o, cw1h, cw5m, cr in con.execute(
                            "SELECT ts,model,inp,out,cw1h,cw5m,cr FROM events "
                            "WHERE COALESCE(NULLIF(provider,''),?) = ? AND ts>=? ORDER BY ts",
                            (usage.UNKNOWN_PROVIDER, alias, max(since, a0))):
                        tok = (inp or 0) + (o or 0) + (cw1h or 0) + (cw5m or 0) + (cr or 0)
                        fk = pr.key(model)
                        usd = pr.cost(fk, inp or 0, o or 0, cr or 0, (cw1h or 0) + (cw5m or 0), ts) if fk else 0.0
                        ts_list.append(ts)
                        p_tok.append(p_tok[-1] + tok)
                        p_usd.append(p_usd[-1] + usd)
                except sqlite3.Error:
                    ts_list, p_tok, p_usd = [], [0], [0.0]

            def upto(t):
                i = bisect.bisect_left(ts_list, t)
                return p_tok[i], p_usd[i]

            keys = []
            for s in snaps:
                for k in s["w"]:
                    if k not in keys:
                        keys.append(k)
            all_tok = p_tok[-1]
            cm = cost_of.get(alias)
            has_month = "month" in keys
            win_rows = []
            for k in keys:
                pairs = 0
                dps, toks, usd = 0.0, 0, 0.0
                xs, yt, yu = [], [], []
                base = None       # the snapshot where the window last changed: its tokens are what the next rise cost
                for s in snaps:
                    if k not in s["w"] or _num(s["w"][k]) is None:
                        continue
                    p1 = _num(s["w"][k])
                    if base is None:
                        base = s
                        continue
                    p0 = _num(base["w"][k])
                    ra, rb = base.get("wr") or {}, s.get("wr") or {}
                    if p1 < p0 or (k in ra and k in rb and int(ra[k]) != int(rb[k])):
                        base = s          # the window reset: a new baseline, the tokens before it are not a rise
                        continue
                    gap = s["at"] - base["at"]
                    if gap <= 0:
                        continue
                    if k == "5h" and gap > 5 * 3600:
                        base = s          # an unobserved rollover of the rolling window
                        continue
                    if p1 == p0:
                        continue          # the percent has not ticked yet: keep the baseline, tokens pile up
                    dp = p1 - p0
                    t0, u0 = upto(base["at"])
                    t1, u1 = upto(s["at"])
                    pairs += 1
                    dps += dp
                    toks += t1 - t0
                    usd += u1 - u0
                    xs.append(dp)
                    yt.append(t1 - t0)
                    yu.append(u1 - u0)
                    base = s
                per_month = PER_PER_MONTH.get(k)
                full_usd = (usd / dps * 100) if dps > 0 else None
                monthly_usd = (full_usd * per_month) if (full_usd is not None and per_month) else None
                # a subscription with a monthly window is bounded by it: its weekly rate is not multiplied to a month
                vm_mult = per_month if (k == "month" or not has_month) else None
                win_rows.append({
                    "key": k, "pairs": pairs, "delta_pct": dps, "tokens": toks, "cost_usd": usd,
                    "tokens_per_pct": (toks / dps) if dps > 0 else None,
                    "usd_per_pct": (usd / dps) if dps > 0 else None,
                    "r": _pearson(xs, yt), "r_usd": _pearson(xs, yu),
                    "estimated_window_tokens": (toks / dps * 100) if dps > 0 else None,
                    "estimated_window_usd": full_usd,
                    "monthly_value_usd": monthly_usd,
                    "value_multiple": (full_usd * vm_mult / cm) if (full_usd is not None and vm_mult and cm) else None,
                    "share_of_alias_tokens": (toks / all_tok) if all_tok else None})
            last = snaps[-1]
            lw = []
            for k in keys:
                if k in last["w"]:
                    rv = (last.get("wr") or {}).get(k)
                    lw.append({"key": k, "used_percent": last["w"][k],
                               "resets_at": int(rv) if _num(rv) is not None else None})
            row_a = {"alias": alias, "family": family, "snapshots": len(snaps),
                     "from": int(snaps[0]["at"]), "to": int(last["at"]), "latest": lw, "windows": win_rows}
            if anch.get(alias) is not None:
                row_a["anchor"] = int(anch[alias])
            if cm:
                row_a["cost_usd_month"] = cm
            out["aliases"].append(row_a)
    finally:
        if con is not None:
            con.close()
    return out


# ── text and CLI ─────────────────────────────────────────────────────────────

def _pct(v) -> str:
    f = float(v)
    return "%d" % f if f.is_integer() else "%.1f" % f


def _money(v) -> str:
    a = abs(float(v))
    return ("%.2f" if a >= 0.01 else "%.4f" if a >= 0.0001 else "%.6f") % float(v)


def _fmt_ts(ts, now: float) -> str:
    try:
        t = datetime.datetime.fromtimestamp(ts)
        n = datetime.datetime.fromtimestamp(now)
    except (TypeError, ValueError, OverflowError, OSError):
        return "?"
    return t.strftime("%H:%M") if t.date() == n.date() else t.strftime("%d.%m %H:%M")


def _fmt_spend(s: dict) -> str:
    t = s.get("today") if isinstance(s.get("today"), dict) else {}
    m = s.get("month") if isinstance(s.get("month"), dict) else {}
    return "%s %s today (%s req), %s month (%s req)" % (
        s.get("currency", "?"), _money(t.get("amount", 0)), t.get("requests", 0),
        _money(m.get("amount", 0)), m.get("requests", 0))


def text(rows: list, now: Optional[float] = None) -> str:
    now = time.time() if now is None else now
    w = max([len(r["alias"]) for r in rows] + [len("subscription")])
    out = ["%-*s %-9s %s" % (w, "subscription", "family", "limits")]
    for r in rows:
        parts = []
        if r["status"] == "error":
            e = "error: " + (r.get("error") or "?")
            if (r.get("error_count") or 0) > 1:
                e += " x%d" % r["error_count"]
            if r.get("last_ok"):
                e += " (last ok %s)" % _fmt_ts(r["last_ok"], now)
            parts.append(e)
        else:
            for win in r.get("windows") or []:
                s = "%s %s%%" % (win["key"], _pct(win["used_percent"]))
                if win.get("resets_at"):
                    s += " (reset %s)" % _fmt_ts(win["resets_at"], now)
                parts.append(s)
            for b in r.get("balances") or []:
                parts.append("%s %s" % (b.get("currency", "?"), _money(b.get("amount", 0))))
            cap = r.get("capacity")
            if isinstance(cap, dict):
                parts.append("slots %s/%s used" % (cap.get("used", 0), cap.get("total", 0)))
            if isinstance(r.get("spend"), dict):
                parts.append(_fmt_spend(r["spend"]))
            parts += list(r.get("notes") or [])
            if not parts:
                parts.append(r["status"])
        out.append("%-*s %-9s %s" % (w, r["alias"], r["family"], "  ".join(parts)))
    return "\n".join(out)


def _correlate_text(rep: dict) -> str:
    lines = ["limit percent against usage, last %d days: pairs = a run from the snapshot where the window last changed"
             " to the snapshot where it rose (no reset between them); tokens/USD = the subscription's answers in between;"
             " per 1%% of the window" % rep["days"]]
    if not rep["aliases"]:
        return "\n".join(lines + ["", "no snapshots yet — history fills as `aia limits` is polled"])
    w = max([len(a["alias"]) for a in rep["aliases"]] + [7])
    lines += ["", "%-*s %-5s %5s %7s %12s %11s %9s %9s %7s %7s" % (
        w, "alias", "window", "pairs", "% sum", "tokens", "tokens/1%", "USD", "USD/1%", "r", "r_usd")]
    for a in rep["aliases"]:
        for r in a["windows"]:
            def f(v, fmt):
                return (fmt % v) if v is not None else "-"
            lines.append("%-*s %-5s %5d %7.1f %12d %11s %9s %9s %7s %7s" % (
                w, a["alias"][:w], r["key"], r["pairs"], r["delta_pct"], r["tokens"],
                f(r["tokens_per_pct"], "%.0f"), f(r["cost_usd"], "%.4f"), f(r["usd_per_pct"], "%.5f"),
                f(r["r"], "%.2f"), f(r["r_usd"], "%.2f")))
    for a in rep["aliases"]:
        vs = [(r["key"], r["value_multiple"]) for r in a["windows"] if r.get("value_multiple") is not None]
        if vs and a.get("cost_usd_month"):
            lines.append("%s: subscription $%g/month; value for the price: %s" % (
                a["alias"], a["cost_usd_month"], ", ".join("%s %.1fx" % kv for kv in vs)))
    return "\n".join(lines)


def _correlate_main(args: list) -> int:
    as_json, days, i = False, 14, 0
    try:
        while i < len(args):
            if args[i] == "--json":
                as_json = True
            elif args[i] == "--days" and i + 1 < len(args):
                days = int(args[i + 1])
                i += 1
            else:
                raise ValueError(args[i])
            i += 1
    except ValueError as e:
        print("aia limits correlate: bad argument %s" % e, file=sys.stderr)
        return 2
    rep = correlate(config.load(), days=days, now=state.now())
    print(json.dumps(rep, indent=1) if as_json else _correlate_text(rep))
    return 0


def main(argv: list) -> int:
    args = list(argv)
    if args and args[0] == "correlate":
        return _correlate_main(args[1:])
    as_json, refresh = False, False
    while args:
        a = args.pop(0)
        if a == "--json":
            as_json = True
        elif a == "--refresh":
            refresh = True
        else:
            print("aia limits: unexpected %r\n\n%s" % (a, __doc__.split("\n")[0]), file=sys.stderr)
            return 2
    cfg = config.load()
    now = state.now()
    rows = collect(cfg, refresh=refresh, now=now)
    if as_json:
        print(json.dumps({"at": int(now), "subscriptions": rows}, ensure_ascii=False, indent=1))
    else:
        print(text(rows, now))
    return 0
