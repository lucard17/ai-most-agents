"""agent — the layer above provider and session: one read-only view of an agent, assembled from what exists today
(role file, harness, wake list, recipe, session settings, home, memory, the provider's plugins) plus an optional
manifest `<agent.dirs>/<name>/agent.json` (docs/agent.md). L1 writes nothing anywhere.

No manifest is a valid agent with every default (a flat role `.md` keeps working). The manifest's `session` dict is the layer "agent"
of the effective settings (session > agent > role > provider/config; `session_settings.agent_layer`), and its `plugins`
feed the plugin switches of the launch (`launch.plugin_layers`). Launches and show lines read it from there.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import List, Optional, Tuple

from . import config, home, launch_plan, providers, recipe, session_settings, wakelist

VERSION = 1
STATES = ("running", "asleep", "off")
KEYS = {"version": int, "name": str, "description": str, "role": str, "place": str, "state": str, "sleep": bool,
        "harness": str, "provider": str, "model": str, "session": dict, "plugins": dict, "secrets": list, "fallback": list,
        "report": str, "harnesses": dict}
HARNESS_KEYS = {"args": list}
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def dirs(cfg: dict) -> List[str]:
    """The folders of agents, in order of preference (`agent.dirs`, expanded)."""
    raw = (cfg.get("agent") or {}).get("dirs")
    raw = raw if isinstance(raw, list) and raw else config.DEFAULTS["agent"]["dirs"]
    return [config.expand(str(d), cfg["_root"]) for d in raw if isinstance(d, str) and d]


def folder(cfg: dict, name: str) -> Optional[str]:
    """The agent's folder: the first dir holding `<name>/agent.json`, else the first holding the folder `<name>/`."""
    if not NAME_OK.match(name or ""):
        return None
    found = None
    for d in dirs(cfg):
        f = os.path.join(d, name)
        if os.path.isfile(os.path.join(f, "agent.json")):
            return f
        if found is None and os.path.isdir(f):
            found = f
    return found


def manifest_path(cfg: dict, name: str) -> Optional[str]:
    """The manifest file of `name` (the first dir that has `<name>/agent.json`), None if no dir has one."""
    if not NAME_OK.match(name or ""):
        return None
    for d in dirs(cfg):
        p = os.path.join(d, name, "agent.json")
        if os.path.isfile(p):
            return p
    return None


def _secret_problems(data: dict) -> List[str]:
    """One error per manifest value that looks like a secret — the key path and the rule name, never the text."""
    from . import cli_pack
    out: List[str] = []

    def walk(v, path):
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, path + [str(k)])
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, path + [str(i)])
        elif isinstance(v, str):
            where = ".".join(path)
            rule = cli_pack.scan_text(v.encode("utf-8")) or cli_pack.scan_text(
                ("%s: %s" % (path[-1] if path else "", v)).encode("utf-8"))
            if rule:
                out.append("error: manifest value at %r looks like a secret (rule %s); keep names only" % (where, rule))

    walk(data, [])
    return out


def load_manifest(cfg: dict, name: str) -> Tuple[Optional[dict], List[str]]:
    """-> (manifest dict or None, problems). Problems are lines starting `error: ` or `warning: `. None with no
    problems: there is no manifest (valid). A manifest that cannot be read gives None and an error."""
    path = manifest_path(cfg, name)
    if not path:
        return None, []
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return None, ["error: %s is not readable JSON (%s)" % (path, type(e).__name__)]
    if not isinstance(data, dict):
        return None, ["error: %s is not a JSON object" % path]
    return data, manifest_problems(data)


def manifest_problems(data: dict) -> List[str]:
    """The problems of a manifest dict (lines starting `error: ` or `warning: `): the rules `check` and the writers share."""
    problems: List[str] = []
    if data.get("version") != VERSION:
        problems.append("error: manifest `version` must be %d (got %r)" % (VERSION, data.get("version")))
    for k, v in data.items():
        if k not in KEYS:
            problems.append("warning: unknown manifest key %r" % k)
        elif not isinstance(v, KEYS[k]) or (KEYS[k] is int and isinstance(v, bool)):
            problems.append("error: manifest key %r must be a %s" % (k, KEYS[k].__name__))
    if isinstance(data.get("state"), str) and data["state"] not in STATES:
        problems.append("error: manifest `state` must be one of %s" % "|".join(STATES))
    if isinstance(data.get("secrets"), list) and not all(isinstance(x, str) for x in data["secrets"]):
        problems.append("error: manifest `secrets` must list names (strings)")
    if isinstance(data.get("plugins"), dict) and not all(isinstance(x, bool) for x in data["plugins"].values()):
        problems.append("error: manifest `plugins` must map a name to true/false")
    if isinstance(data.get("fallback"), list) and not all(isinstance(x, str) and x for x in data["fallback"]):
        problems.append("error: manifest `fallback` must list provider names (strings)")
    hs = data.get("harnesses")
    if isinstance(hs, dict):
        for hname, h in hs.items():
            if not isinstance(h, dict):
                problems.append("error: manifest `harnesses.%s` must be an object" % hname)
                continue
            for k, v in h.items():
                if k not in HARNESS_KEYS:
                    problems.append("warning: unknown manifest key `harnesses.%s.%s`" % (hname, k))
                elif not isinstance(v, HARNESS_KEYS[k]) or not all(isinstance(x, str) for x in v):
                    problems.append("error: manifest `harnesses.%s.%s` must be a list of strings" % (hname, k))
    from . import agent_report
    bad = agent_report.rel_problem(data.get("report"))
    if bad:
        problems.append(bad)
    problems += _secret_problems(data)
    return problems


def names(cfg: dict) -> List[str]:
    """Every agent name known anywhere: agent folders, role files, recipes, wake lists."""
    from . import session
    found = set()
    for d in dirs(cfg):
        try:
            for n in os.listdir(d):
                f = os.path.join(d, n)
                if NAME_OK.match(n) and os.path.isdir(f) and (os.path.isfile(os.path.join(f, "agent.json"))
                                                              or os.path.isfile(os.path.join(f, "agent.md"))):
                    found.add(n)
        except OSError:
            pass
    for d in cfg["tab"].get("agent_dirs") or []:
        try:
            for n in os.listdir(config.expand(d, cfg["_root"])):
                if n.endswith(".md") and NAME_OK.match(n[:-3]):
                    found.add(n[:-3])
        except OSError:
            pass
    found |= session.recipe_names()
    found |= set(wakelist.by_name(cfg))
    return sorted(found)


def _role(cfg: dict, name: str, man: Optional[dict], fdir: Optional[str], problems: List[str]) -> dict:
    path = launch_plan.role_file(cfg, name)
    out = {"path": path, "realpath": os.path.realpath(path) if path else None,
           "description": launch_plan.role_field(cfg, name, "description") if path else "",
           "model": launch_plan.role_field(cfg, name, "model") if path else "",
           "manifest_role": None, "mismatch": False}
    rel = (man or {}).get("role") if isinstance((man or {}).get("role"), str) else None
    if rel is None and fdir and os.path.isfile(os.path.join(fdir, "agent.md")):
        rel = "agent.md"
    if rel:
        mp = rel if os.path.isabs(rel) else os.path.join(fdir or "", rel)
        out["manifest_role"] = mp
        if not os.path.isfile(mp):
            problems.append("manifest role file is missing: %s" % mp)
        elif path and os.path.realpath(mp) != out["realpath"]:
            out["mismatch"] = True
            problems.append("role mismatch: the manifest's role is %s, the launched role file is %s" % (mp, path))
    if not path and not (rel and os.path.isfile(out["manifest_role"] or "")):
        problems.append("no role file for %r in tab.agent_dirs" % name)
    return out


def _session_rows(name: str, problems: List[str]) -> Optional[dict]:
    """The effective rows `aia session show` computes: {key: {value, source, own}}; None without a recipe."""
    from . import session_edit
    try:
        data = session_edit.show(name)
    except session_edit.NoSession:
        return None
    except Exception as e:
        problems.append("session settings unavailable (%s)" % type(e).__name__)
        return None
    return {k: {"value": e["value"], "source": e["source"], "own": e["own"]} for k, e in data["keys"].items()}


def _plugins(cfg: dict, alias: str, name: str = "", settings: Optional[dict] = None) -> dict:
    """`enabledPlugins` of the provider's Claude config dir: {"dir", "enabled": {name: bool} | None, "effective": {name:
    {value, source}}}. The effective map is provider <- manifest `plugins` <- the session's `plugins` (as the launch builder
    writes it). Names only."""
    from . import launch, provider_dir
    d = ""
    program = "claude"
    if alias:
        program = providers.resolve(cfg, alias) or alias
        d = providers.claude_dir_for(cfg, program)
    d = d or provider_dir.main_claude_dir()
    out = {"dir": d, "enabled": None,
           "effective": {k: {"value": e["value"], "source": e["source"], "base": e["base"]}
                         for k, e in launch.plugin_layers(cfg, name, program, settings).items()}}
    try:
        with open(os.path.join(d, "settings.json"), encoding="utf-8") as f:
            ep = json.load(f).get("enabledPlugins")
    except (OSError, ValueError, AttributeError):
        return out
    if isinstance(ep, dict):
        out["enabled"] = {str(k): bool(v) for k, v in sorted(ep.items())}
    return out


def _memory(name: str) -> dict:
    p = os.path.join(os.path.expanduser("~/.claude/agent-memory"), name)
    n = sum(len(fs) for _r, _d, fs in os.walk(p)) if os.path.isdir(p) else 0
    return {"path": p, "exists": os.path.isdir(p), "files": n}


def _view(cfg: dict, name: str) -> dict:
    """The assembled agent (JSON-able). `known` is False when nothing at all names it."""
    from . import harness, session
    problems: List[str] = []
    man, mprob = load_manifest(cfg, name)
    problems += mprob
    mpath = manifest_path(cfg, name)
    fdir = folder(cfg, name)
    rec = recipe.read(name) if NAME_OK.match(name or "") else None
    entry = wakelist.by_name(cfg).get(name) if NAME_OK.match(name or "") else None
    role = _role(cfg, name, man, fdir, problems) if NAME_OK.match(name or "") else {"path": None, "manifest_role": None}
    known = bool(role.get("path") or rec or mpath or entry)
    out = {"name": name, "known": known, "folder": fdir}
    if not known:
        return out
    h = harness.of(cfg, name)
    live = None
    try:
        live = session.Session(name, cfg).live
    except Exception:
        live = None
    rows = _session_rows(name, problems) if rec else None
    sess = (man or {}).get("session") if isinstance((man or {}).get("session"), dict) else {}
    _applied, awarn = session_settings.agent_layer(name, cfg)
    problems += [w for w in awarn if w not in problems]
    provider = (rows or {}).get("provider", {}).get("value") or (man or {}).get("provider")
    model = (rows or {}).get("model", {}).get("value") or (man or {}).get("model")
    sid = (rec or {}).get("session_id") or ""
    hpath = home.home_of(cfg, sid) if sid else None
    desired = {}
    for k, dflt in (("place", "local"), ("state", None), ("sleep", None)):
        mv = (man or {}).get(k)
        desired[k] = {"value": mv if mv is not None else dflt, "source": "manifest" if mv is not None else "default"}
    from . import agent_report
    rep = agent_report.view(cfg, name, man, hpath)
    problems += [w for w in agent_report.problems(cfg, name) if w not in problems]
    out.update({
        "report": rep,
        "manifest": {"path": mpath, "present": bool(mpath), "name": (man or {}).get("name"),
                     "description": (man or {}).get("description"), "harness": (man or {}).get("harness"),
                     "secrets": list((man or {}).get("secrets") or []) if isinstance((man or {}).get("secrets"), list) else []},
        "role": role,
        "harness": {"name": h.name, "wake": ({"adapter": entry.adapter, "relaunch": entry.relaunch, "file": entry.path}
                                             if entry else None)},
        "recipe": ({"cwd": rec.get("cwd"), "kind": rec.get("kind"), "args": recipe.args_of(rec.get("args")),
                    "session_id": sid or None, "agent": rec.get("agent")} if rec else None),
        "live": bool(live), "live_status": (live or {}).get("status"),
        "launch": {"provider": provider, "model": model, "window": (rows or {}).get("window", {}).get("value")},
        "session": rows,
        "agent_layer": sess,
        "home": {"path": hpath, "context": bool(hpath and os.path.isfile(os.path.join(hpath, "context.md")))},
        "memory": _memory(name),
        "plugins": dict(_plugins(cfg, str(provider) if provider else "", name, session_settings.of(name)),
                        manifest=(man or {}).get("plugins") if isinstance((man or {}).get("plugins"), dict) else {}),
        "desired": desired,
        "fallback": _fallback_view(cfg, name),
        "reconcile": _reconcile_line(cfg, name, bool(live)),
        "problems": problems,
    })
    return out


def _fallback_view(cfg: dict, name: str) -> dict:
    """The provider fallback of the agent (docs/fallback.md): its chain (manifest, else `fallback.chain`) and the move now."""
    try:
        from . import fallback
        return fallback.view(cfg, name)
    except Exception:
        return {"chain": [], "source": "none", "moved": None}


def _reconcile_line(cfg: dict, name: str, live: bool) -> str:
    v = reconcile_verdict(cfg, name, live)
    if not v:
        return "not managed"
    return v["verdict"] + (" " + v["detail"] if v["verdict"] == "backoff" else "")


def row(cfg: dict, name: str, live_names: Optional[set] = None) -> Optional[dict]:
    """The light line of `aia agent ls` (no session settings, no plugins); None for a name nothing knows."""
    from . import harness, session
    if not NAME_OK.match(name or ""):
        return None
    rec = recipe.read(name)
    entry = wakelist.by_name(cfg).get(name)
    role = launch_plan.role_file(cfg, name)
    mpath = manifest_path(cfg, name)
    if not (role or rec or mpath or entry):
        return None
    man, _p = load_manifest(cfg, name)
    prov = (man or {}).get("provider")
    if not prov and rec:
        program = rec.get("launcher") or "claude"
        prov = next((a for a, p in providers.table(cfg).items()
                     if p == program or os.path.basename(p) == os.path.basename(program)), program)
    if live_names is None:
        try:
            live = bool(session.Session(name, cfg).live)
        except Exception:
            live = False
    else:
        live = name in live_names
    return {"name": name, "harness": harness.role(cfg, name) or "claude", "provider": prov, "live": live,
            "manifest": bool(mpath), "role": bool(role), "desired": (man or {}).get("state")}


# reconcile: the pass's `desired` step (docs/agent.md "Reconcile") -----------------------------------------------------

def sleep_off(cfg: dict, name: str) -> bool:
    """True when the manifest says `sleep: false` (the nightly /sleep skips the agent). No manifest or `true`: today's rule."""
    man, _p = load_manifest(cfg, name)
    return bool(man) and man.get("sleep") is False


def _backoff_path() -> str:
    from . import state
    return os.path.join(state.state_dir("agent"), "reconcile.json")


def _failures() -> dict:
    try:
        with open(_backoff_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def reconcile_verdict(cfg: dict, name: str, live: Optional[bool] = None, now: Optional[float] = None) -> Optional[dict]:
    """What the pass would do about `name`: {"verdict": would raise|ok|not here|should be off|asleep|no recipe|backoff,
    "detail"}; None when the agent has no manifest or no `state` (not managed)."""
    from . import session, state
    man, _p = load_manifest(cfg, name)
    if not man or man.get("state") not in STATES:
        return None
    if (man.get("place") or "local") != "local":
        return {"verdict": "not here", "detail": "place %s" % man.get("place")}
    if live is None:
        try:
            live = bool(session.Session(name, cfg).live)
        except Exception:
            live = False
    st = man["state"]
    if st == "off":
        return {"verdict": "should be off" if live else "ok", "detail": ""}
    if st == "asleep":
        return {"verdict": "asleep", "detail": "nothing is done for it yet"}
    if live:
        return {"verdict": "ok", "detail": ""}
    if not recipe.read(name):
        return {"verdict": "no recipe", "detail": "nothing to raise it from"}
    until = float((_failures().get(name) or {}).get("until") or 0)
    now = state.now() if now is None else now
    if until > now:
        return {"verdict": "backoff", "detail": "until %s" % time.strftime("%H:%M:%S", time.localtime(until)), "until": until}
    return {"verdict": "would raise", "detail": ""}


def _note_raise(name: str, until: Optional[float], rc) -> None:
    """Remember a failed raise (until when not to try again) or forget it after a good one."""
    from . import locks

    def fn(d):
        if until is None:
            d.pop(name, None)
        else:
            d[name] = {"until": until, "rc": str(rc)}
    locks.update_json(_backoff_path(), fn, "agent-reconcile", 0)


def reconcile_pass(cfg: dict, dry: bool = False, now: Optional[float] = None) -> dict:
    """The `desired` step. Report mode (`agent.reconcile` default) prints what it would raise; apply mode raises an
    agent whose manifest says `running` and whose session is not live, the way `aia up <name>` does, under the session
    lock (wait 0), at most `agent.reconcile_max` per pass, a failed raise not again before `agent.reconcile_backoff`.
    A session that should be off is only reported — never closed. -> {"count": raised or would-raise}."""
    from . import locks, sessions, state
    c = cfg.get("agent") or {}
    apply = c.get("reconcile") == "apply" and not dry
    cap = int(c.get("reconcile_max") if c.get("reconcile_max") is not None else 2)
    pause = int(c.get("reconcile_backoff") if c.get("reconcile_backoff") is not None else 1800)
    t = state.now() if now is None else now
    count = raised = 0
    for name in names(cfg):
        if not manifest_path(cfg, name):
            continue
        v = reconcile_verdict(cfg, name, None, t)
        if not v:
            continue
        if v["verdict"] != "would raise":
            if v["verdict"] not in ("ok", "asleep"):
                print("%s: %s%s" % (name, v["verdict"], " (%s)" % v["detail"] if v["detail"] else ""))
            continue
        if not apply:
            print("%s: would raise%s" % (name, "" if dry else " (agent.reconcile = report)"))
            count += 1
            continue
        if raised >= cap:
            print("%s: would raise — over agent.reconcile_max (%d), next pass" % (name, cap))
            continue
        try:
            with locks.session(name, 0, "reconcile raise of " + name):
                rc = sessions.up([name])
        except locks.Busy as e:
            print("%s: busy this pass (%s)" % (name, e))
            continue
        except Exception as e:
            rc = "%s: %s" % (type(e).__name__, e)
        raised += 1
        count += 1
        if rc == 0:
            print("%s: raised" % name)
            state.log("dispatch", "agent %s raised" % name)
            _note_raise(name, None, rc)
        else:
            print("%s: raise failed (%s) — not again for %d s" % (name, rc, pause))
            state.log("dispatch", "agent %s raise failed (%s)" % (name, rc))
            _note_raise(name, t + pause, rc)
    return {"count": count}


def view(cfg: dict, name: str) -> dict:
    """The assembled agent (see `_view`); one reading of the live sessions for the whole view."""
    from . import claude
    with claude.snapshot():
        return _view(cfg, name)
