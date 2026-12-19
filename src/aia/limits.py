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
  tesla     `tesla-slot status`: slots busy/free and the server line (no quota)
  local     GET <limits.local.url>: running or not (no quota)
  jev       events of the journal (limits.jev.journal, limits.jev.price_usd_per_1m): spend today / month; no quota API
  flash     derived from go and tesla: no limits of its own

A row: alias, family, launcher, source, status (ok | error | unknown), error, at (when the source observed, unix),
fetched_at, windows [{key: "5h" | "week" | "month", used_percent, resets_at}], balances [{currency, amount}], notes;
optional spend, capacity, stale. A key goes only into a request header: never into a row, an error text or a log.

`aia limits` serves a result younger than limits.max_age seconds from {data}/limits-cache.json (--refresh polls again)
and appends one compact line per subscription to {data}/limits-history.jsonl (lines older than limits.history_days are
dropped when the file grows past HISTORY_MAX_BYTES). Sources are configurable: limits.<family>.url (go, kodik, minimax,
deepseek, local), limits.claude.dir, limits.tesla.cmd, limits.jev.journal / price_usd_per_1m. `limits.disabled` is a
list of aliases and families left out of every report.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Optional

from . import config, deepseek, providers, state

MINIMAX_URL = "https://api.minimax.io/v1/token_plan/remains"
DEEPSEEK_URL = deepseek.BALANCE_URL
GO_URL = "https://opencode.ai/inference/go/v1/usage"
KODIK_URL = "https://api.kodikrouter.ru/v1/me"
TESLA_CMD = ("tesla-slot", "status")
CLAUDE_STALE = 2 * 3600
HISTORY_MAX_BYTES = 4 * 1024 * 1024
CACHE_NAME = "limits-cache.json"
HISTORY_NAME = "limits-history.jsonl"
GO_WINDOWS = (("5h", "rolling"), ("week", "weekly"), ("month", "monthly"))
UA = "aia-limits"
TIMEOUT = 20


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

def _get_json(url: str, key: str = "", timeout: float = TIMEOUT, direct: bool = False):
    """(parsed JSON, "") or (None, one-line reason). The key is only in the Authorization header; the error names the
    HTTP code or the exception type, never the request."""
    headers = {"Accept": "application/json", "User-Agent": UA}
    if key:
        headers["Authorization"] = "Bearer " + key
    try:
        req = urllib.request.Request(url, headers=headers)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if direct else urllib.request.build_opener()
        with opener.open(req, timeout=timeout) as r:
            raw = r.read(400_000)
        data = json.loads(raw.decode("utf-8", "replace") or "{}")
        return data, ""
    except urllib.error.HTTPError as e:
        try:
            e.close()
        except Exception:
            pass
        return None, "HTTP %d" % e.code
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", None)
        return None, type(reason).__name__ if isinstance(reason, BaseException) else type(e).__name__
    except (OSError, ValueError) as e:
        return None, type(e).__name__


def _config_key(cfg: dict, sub: dict, env=None) -> str:
    """The key of a config-driven launcher, as bin/claude-compat finds it: <PROVIDER>_API_KEY, key_env, then
    key_file + key_var (`key_var_template` is per agent — for a subscription the deepseek `any_key` covers it)."""
    env = os.environ if env is None else env
    provider = sub["provider"]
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
    url = _so(cfg, sub, "go").get("url") or GO_URL
    data, err = _get_json(str(url), key)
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


def _flash(cfg: dict, sub: dict, now: float) -> dict:
    return {"source": "derived", "status": "unknown", "error": "", "windows": [], "balances": [],
            "notes": ["derived from go and tesla: no limits of its own"]}


ADAPTERS = {"claude": _claude, "minimax": _minimax, "deepseek": _deepseek, "go": _go, "kodik": _kodik,
            "tesla": _tesla, "local": _local, "jev": _jev, "flash": _flash}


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


def _finish(sub: dict, part: dict, now: float) -> dict:
    row = {"alias": sub["alias"], "family": sub["family"], "launcher": sub["launcher"],
           "source": part.get("source", ""), "status": part.get("status", "ok"), "error": part.get("error", "") or "",
           "at": int(part.get("at", now)), "fetched_at": int(now),
           "windows": part.get("windows") or [], "balances": part.get("balances") or [],
           "notes": part.get("notes") or []}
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
    path = cache_path()
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": int(now), "subscriptions": rows}, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def _hist_line(row: dict, now: float) -> str:
    h = {"at": int(now), "alias": row["alias"], "family": row["family"], "status": row["status"]}
    if row.get("windows"):
        h["w"] = {w["key"]: w["used_percent"] for w in row["windows"]}
    if row.get("balances"):
        h["b"] = {b["currency"]: b["amount"] for b in row["balances"]}
    if "capacity" in row:
        h["c"] = row["capacity"]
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
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(kept)
        os.replace(tmp, path)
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
        if days and os.path.getsize(path) > HISTORY_MAX_BYTES:
            _trim_history(path, now - days * 86400)
    except OSError:
        pass


def collect(cfg: dict, refresh: bool = False, now: Optional[float] = None) -> list:
    """The rows of all subscriptions; a result younger than limits.max_age and for the same aliases comes from the
    cache. One adapter's failure is its row's error, never the others'."""
    now = time.time() if now is None else now
    subs = subscriptions(cfg)
    keys = [(s["alias"], s["family"], s["launcher"]) for s in subs]
    if not refresh:
        cached = _read_cache()
        if cached is not None and now - cached["at"] <= max_age(cfg):
            rows = cached["subscriptions"]
            if [(r.get("alias"), r.get("family"), r.get("launcher")) for r in rows if isinstance(r, dict)] == keys:
                return rows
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
    _write_cache(rows, now)
    _append_history(rows, now, history_days(cfg))
    return rows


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
            parts.append("error: " + (r.get("error") or "?"))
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


def main(argv: list) -> int:
    args = list(argv)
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
