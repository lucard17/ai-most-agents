"""pi roles: wake-list entries with `adapter = "pi"` — the `pi` coding agent (@earendil-works/pi-coding-agent, pinned
1.12.x, installed outside the repo) driven headless over its RPC pipe by the supervisor `aia pi serve <role>` (`pi_serve`).

A pi role is not a tmux window and not a Claude session: nobody can type into it. The supervisor owns pi's stdin, feeds it
the role's ai-most inbox and writes `{state}/adapters/pi/<role>.json` (pid, session id, status, last event, context use);
everything else the engine knows about the role — status, idle rows, stats, compaction — is read from that file and
from pi's own session JSONL. Entry args read by the engine: `--cwd <dir>` (the role's directory), `--provider <alias>`
(our provider: base URL, window and key come from `provider_spec`), `--model <id>`, `--home <dir>` (the work home with
context.md), `--prompt-file <file>` (the system prompt); everything else is passed to pi unchanged.

pi's own config dir is ours (`pi.home`, `PI_CODING_AGENT_DIR`), never `~/.pi`; its `models.json` is generated from our
providers and holds no key (`apiKey` is `$AIA_PI_API_KEY`, a reference, set in the child's environment only).
Telemetry: pi sends none; its only own network calls go to its vendor (version check, model catalog) and `PI_OFFLINE=1`
turns them off — the supervisor always sets it. Read-only for everything except `write_models` and the state file.
"""
from __future__ import annotations

import calendar
import json
import os
import re
import time
import uuid
from typing import List, Optional, Tuple

from . import config, provider_spec, state, wakelist

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")
PIN = "1.12"                      # the series the adapter is tested against (`npm install ...@1.12`)
PACKAGE = "@earendil-works/pi-coding-agent"
KEY_VAR = "AIA_PI_API_KEY"        # the child's environment variable models.json names; the value is never written
READ_VALUE = {"--cwd", "--provider", "--model", "--home", "--prompt-file"}
DEFAULT_WINDOW = 128000
SESSION_NS = uuid.UUID("6f1d0a52-3c2e-5b7e-9d11-0a1b2c3d4e5f")


def _expand(cfg: Optional[dict], raw: str) -> str:
    c = cfg if cfg is not None else config.load()
    return config.expand(raw, c.get("_root") or os.getcwd())


def _data_base() -> str:
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "ai-most-agents")


def prefix(cfg: Optional[dict] = None) -> str:
    c = cfg if cfg is not None else config.load()
    raw = str((c.get("pi") or {}).get("prefix") or "")
    return _expand(c, raw) if raw else os.path.join(_data_base(), "pi")


def command(cfg: Optional[dict] = None) -> str:
    env = os.environ.get("AIA_PI_BIN")
    if env:
        return env
    c = cfg if cfg is not None else config.load()
    raw = str((c.get("pi") or {}).get("command") or "")
    return _expand(c, raw) if raw else os.path.join(prefix(c), "node_modules", ".bin", "pi")


def agent_dir(cfg: Optional[dict] = None) -> str:
    """pi's config dir for our roles (`PI_CODING_AGENT_DIR`): settings, models.json, sessions. Not `~/.pi`."""
    c = cfg if cfg is not None else config.load()
    raw = str((c.get("pi") or {}).get("home") or "")
    return _expand(c, raw) if raw else os.path.join(_data_base(), "pi-home")


def poll_seconds(cfg: Optional[dict] = None) -> float:
    c = cfg if cfg is not None else config.load()
    v = (c.get("pi") or {}).get("poll")
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else 3.0


def wake_list_path(cfg: Optional[dict] = None) -> str:
    return wakelist.path(cfg, "pi")


def guard_extension() -> str:
    """The shipped guard extension (`pi/extensions/aia-guard.ts` in the repository)."""
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "pi", "extensions",
                        "aia-guard.ts")


# --- roles ----------------------------------------------------------------------------------------------------------

def _split_args(args: List[str]) -> Tuple[dict, List[str]]:
    """({cwd, provider, model, home, prompt_file}, the flags passed to pi) of an entry's args."""
    got = {"--cwd": "", "--provider": "", "--model": "", "--home": "", "--prompt-file": ""}
    rest: List[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        flag, val, has = a, "", False
        if a.startswith("--") and "=" in a:
            flag, val = a.split("=", 1)
            has = True
        if flag in READ_VALUE:
            if has:
                i += 1
            elif i + 1 < len(args):
                val, i = args[i + 1], i + 2
            else:
                i += 1
                continue
            got[flag] = val
            continue
        rest.append(a)
        i += 1
    return {"cwd": got["--cwd"], "provider": got["--provider"], "model": got["--model"], "home": got["--home"],
            "prompt_file": got["--prompt-file"]}, rest


def roles(cfg: Optional[dict] = None) -> dict:
    """{role: {"cwd", "provider", "model", "home", "prompt_file", "args", "pi_args", "relaunch"}} for the wake-list
    entries with `adapter = "pi"` ({} — unreadable)."""
    out = {}
    for e in wakelist.entries(cfg, "pi"):
        if e.adapter != "pi" or not NAME.match(e.name):
            continue
        got, rest = _split_args(e.args)
        got.update({"args": e.args, "pi_args": rest, "relaunch": e.relaunch})
        out.setdefault(e.name, got)
    return out


def role(cfg: Optional[dict], name: str) -> Optional[dict]:
    return roles(cfg).get(name)


def session_id(name: str) -> Optional[str]:
    """The stable session id of a role: derived from its name, so a restart of the supervisor (or of pi) resumes the same
    conversation (`pi --session-id` creates the session on the first start and finds it afterwards)."""
    return str(uuid.uuid5(SESSION_NS, "aia-pi:" + name)) if NAME.match(name or "") else None


def role_of_session(sid: str) -> str:
    return ""


def calling_role(cfg: Optional[dict] = None) -> str:
    """The pi role whose `--cwd` is the cwd or the nearest directory above it ("" — none)."""
    try:
        cwd = os.path.realpath(os.getcwd())
    except OSError:
        return ""
    best, found = "", ""
    for name, e in roles(cfg).items():
        d = e.get("cwd") or ""
        if not d:
            continue
        d = os.path.realpath(os.path.expanduser(d))
        if (cwd == d or cwd.startswith(d.rstrip(os.sep) + os.sep)) and len(d) > len(best):
            best, found = d, name
    return found


# --- providers and models.json ----------------------------------------------------------------------------------------

def _models_of(cfg: dict, alias: str, model: str) -> List[str]:
    raw = cfg.get(alias) if isinstance(cfg.get(alias), dict) else {}
    preset = raw.get("preset") if isinstance(raw.get("preset"), str) else ""
    listed = raw.get("models") or ((cfg.get(preset) or {}).get("models") if preset else None) or []
    out = [str(m) for m in listed if isinstance(m, str) and m]
    if model and model not in out:
        out.append(model)
    return out


def models_json(cfg: dict, wanted: List[Tuple[str, str]]) -> dict:
    """pi's `models.json` for `wanted` [(provider alias, model id)]: one custom provider per alias (the alias is the pi
    provider id) on our base URL, Anthropic Messages API; the key is the NAME of an environment variable, never a value."""
    providers = {}
    for alias, model in wanted:
        sp = provider_spec.spec(cfg, alias)
        base = str(sp.get("base_url") or "")
        if not base:
            continue
        win = sp.get("window")
        try:
            window = int(win) if win else DEFAULT_WINDOW
        except (TypeError, ValueError):
            window = DEFAULT_WINDOW
        ids = _models_of(cfg, alias, model or str(sp.get("model") or ""))
        providers[alias] = {"name": alias, "baseUrl": base, "api": "anthropic-messages", "apiKey": "$" + KEY_VAR,
                            "models": [{"id": m, "name": m, "contextWindow": window} for m in ids]}
    return {"providers": providers}


def write_models(cfg: dict) -> str:
    """(Re)write `<agent dir>/models.json` for every pi role's provider; returns its path. Atomic, mode 600."""
    wanted = []
    for name, r in sorted(roles(cfg).items()):
        if r.get("provider"):
            wanted.append((r["provider"], r.get("model") or ""))
    d = agent_dir(cfg)
    os.makedirs(d, mode=0o700, exist_ok=True)
    p = os.path.join(d, "models.json")
    tmp = "%s.%d.tmp" % (p, os.getpid())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(models_json(cfg, wanted), f, indent=1)
    os.replace(tmp, p)
    return p


def child_env(cfg: dict, provider: str, role_name: str = "", base: Optional[dict] = None) -> dict:
    """The environment of the pi child: pi's config dir, offline mode, the proxy/TZ of the provider and its key under
    `KEY_VAR` (the only place the value goes). Everything of Claude/Anthropic is dropped."""
    env = {k: v for k, v in (os.environ if base is None else base).items()
           if not k.startswith(("ANTHROPIC_", "CLAUDE_", "AIA_PI_"))}
    env.update({"PI_CODING_AGENT_DIR": agent_dir(cfg), "PI_OFFLINE": "1", "PI_SKIP_VERSION_CHECK": "1",
                "AIMOST_ROLE": role_name, "NODE_USE_ENV_PROXY": "1"})
    if provider:
        sp = provider_spec.spec(cfg, provider, role_name)
        if sp.get("proxy"):
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                env[k] = str(sp["proxy"])
            env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1,localhost"
        if sp.get("tz"):
            env["TZ"] = str(sp["tz"])
        key, _src = provider_spec.key_of(cfg, provider, role_name)
        if key:
            env[KEY_VAR] = key
    return env


def prompt_text(entry: dict) -> str:
    p = entry.get("prompt_file") or ""
    if not p:
        return ""
    try:
        with open(os.path.expanduser(p), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def launch_argv(cfg: Optional[dict], name: str, entry: Optional[dict] = None, extra=()) -> List[str]:
    """`pi --mode rpc --session-id <id> [--provider P --model M] [--system-prompt TEXT] -e <guard> <wake-list flags>`.
    The session id is stable: the same conversation after every start. Run in the role's `--cwd` by the supervisor."""
    entry = entry if entry is not None else (role(cfg, name) or {})
    argv = [command(cfg), "--mode", "rpc", "--session-id", session_id(name) or name]
    if entry.get("provider"):
        argv += ["--provider", entry["provider"]]
    if entry.get("model"):
        argv += ["--model", entry["model"]]
    text = prompt_text(entry)
    if text:
        argv += ["--system-prompt", text]
    argv += ["-e", guard_extension()]
    return argv + list(entry.get("pi_args") or []) + list(extra or ())


# --- the state file ---------------------------------------------------------------------------------------------------

def state_path(name: str) -> str:
    return os.path.join(state.state_dir("adapters", "pi"), name + ".json")


def ctl_path(name: str) -> str:
    return os.path.join(state.state_dir("adapters", "pi"), name + ".ctl")


def write_state(name: str, data: dict) -> None:
    p = state_path(name)
    tmp = "%s.%d.tmp" % (p, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, p)


def read_state(name: str) -> Optional[dict]:
    try:
        with open(state_path(name), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def pid_alive(pid) -> bool:
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def serving(name: str) -> Optional[dict]:
    """The state file of a role whose supervisor process is alive, else None."""
    st = read_state(name)
    return st if st and pid_alive(st.get("pid")) else None


def windows(cfg: dict, name: str) -> List[dict]:
    """A pi role has no window: its 'live process' is the supervisor [{pid, name}] — the same shape the table asks for."""
    st = serving(name)
    return [{"pid": st["pid"], "name": name, "tsession": "", "pane": ""}] if st else []


def status(cfg: Optional[dict], name: str) -> Tuple[str, str]:
    """("idle"|"busy"|"unknown", why) from the supervisor's state file: `compacting` and `starting` are busy; no live
    supervisor, an unreadable file or a child that is down is `unknown`, never `idle`."""
    st = serving(name)
    if not st:
        return "unknown", "pi: no supervisor running for %s (aia pi serve %s / aia-pi@%s.service)" % (name, name, name)
    s = st.get("status")
    if s == "idle":
        return "idle", "pi: idle"
    if s in ("busy", "compacting", "starting"):
        return "busy", "pi: %s" % s
    return "unknown", "pi: %s" % (s or "no status")


def session_info(cfg: Optional[dict], name: str) -> dict:
    st = serving(name) or read_state(name) or {}
    ctx = st.get("context") or {}
    return {"model": st.get("model") or "", "window": ctx.get("window"), "tokens": ctx.get("tokens"),
            "session_id": st.get("session_id") or session_id(name), "status": st.get("status") or "",
            "restarts": st.get("restarts", 0), "last_event": st.get("last_event") or {}}


# --- pi's own session JSONL (stats) -----------------------------------------------------------------------------------

def session_file(name: str, cfg: Optional[dict] = None) -> str:
    """pi's session file of the role: the one named in the state file, else `<agent dir>/sessions/**/*_<session id>.jsonl`."""
    st = read_state(name) or {}
    f = st.get("session_file")
    if isinstance(f, str) and os.path.isfile(f):
        return f
    sid = session_id(name) or ""
    root = os.path.join(agent_dir(cfg), "sessions")
    for d, _dirs, files in os.walk(root):
        for fn in files:
            if fn.endswith("_%s.jsonl" % sid):
                return os.path.join(d, fn)
    return ""


def scan_session(path: str, since: float = 0.0) -> dict:
    """{tokens, window?, model, total_tokens, cost, compactions, today, last, errors} from a session JSONL: the last
    assistant message's usage is the context size, `compaction` entries are the compactions. Reads the file once."""
    out = {"tokens": None, "model": "", "total_tokens": 0, "cost": 0.0, "compactions": 0, "last": 0.0, "errors": 0,
           "since": 0}
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return out
    with f:
        for line in f:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if not isinstance(e, dict):
                continue
            t = e.get("type")
            ts = _iso(e.get("timestamp"))
            if t == "compaction":
                out["compactions"] += 1
                out["last"] = max(out["last"], ts)
                if ts >= since:
                    out["since"] += 1
            elif t == "message" and isinstance(e.get("message"), dict):
                m = e["message"]
                if m.get("role") != "assistant":
                    continue
                u = m.get("usage") if isinstance(m.get("usage"), dict) else {}
                tot = u.get("totalTokens")
                if isinstance(tot, (int, float)) and not isinstance(tot, bool):
                    out["tokens"] = int(tot)
                    out["total_tokens"] += int(tot)
                c = (u.get("cost") or {}).get("total") if isinstance(u.get("cost"), dict) else None
                if isinstance(c, (int, float)) and not isinstance(c, bool):
                    out["cost"] += float(c)
                if m.get("model"):
                    out["model"] = str(m["model"])
                if m.get("stopReason") == "error":
                    out["errors"] += 1
    return out


def _iso(s) -> float:
    try:
        return float(calendar.timegm(time.strptime(str(s)[:19], "%Y-%m-%dT%H:%M:%S")))
    except (ValueError, OverflowError):
        return 0.0
