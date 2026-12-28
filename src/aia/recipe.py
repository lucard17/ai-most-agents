"""The return recipe of a named session (restart spec: "A named session has a return recipe"): how to start the same
conversation again — name, role (`--agent`), launch directory, last session id, other launch flags. The SessionStart
hook writes it for every named session; `aia recipe set` corrects a field, and a corrected field is not overwritten by
the hook. `aia restart run` and `/self-restart` follow it; an outside restorer (after a reboot) may read it.

File: `{data}/recipes/<name>.json`, schema version 1:
  {"version": 1, "name", "session_id", "cwd", "agent" (or null), "kind" ("interactive" | "background"),
   "args" (the person's own extras of the launch line: a list of strings. `record` takes them from the live process ONLY ONCE
   — while the recipe has no "args_observed" mark; after that they change only by the person, `aia recipe set <name> args
   '<flags>'`. A return is built from them and never reads the process), "args_observed" (true once `args` was recorded
   or set), "args_skipped" (value flags the recorder refused to record: the next token was another flag), "launcher" (only when not plain claude: the PROVIDER program the live process came through —
   the person's choice, or its AIA_LAUNCHER; never the role's `launch:`), "identity" (optional: the account wrapper the
   session runs through — `AIA_INNER=<launcher> <identity> …`; an old recipe whose `launcher` starts with a protected
   prefix is read as identity, see `_migrate`), "claude_dir" (optional, observed: the provider's own CLAUDE_CONFIG_DIR
   the live session ran in — absent for the main `~/.claude`), "env_read" (true: the launcher decision was made from the session's real environment — an unmarked recipe is not
   trusted when that environment is unknown), "provider_vars" (names of the provider variables the unknown launcher had), "launcher_unknown" (true: the process runs
   on a provider nothing names — no launcher is recorded and `command` is a comment, not a claim of plain claude),
   "command" (the same as one shell line, without environment), "user_set" ([fields]), "updated" (ISO time),
   "settings" (optional per-session overrides — tiers, window, model, idle ping; read and validated in `session_settings`),
   "applied_model" (optional: the model the editor last put on the session, kept after it is cleared — a restart drops a live `--model` equal to it),
   "ephemeral" (optional true: a one-shot session — launched with `--ephemeral` (`AIA_EPHEMERAL=1` in its own environment); the
   panel forgets it from the tree once it is not live, the recipe and its transcript stay)}
"""

from __future__ import annotations

import json
import os
import re
import shlex
import time
from typing import List, Optional, Tuple

from . import locks, state

VERSION = 1
EDITABLE = ("cwd", "agent", "launcher", "identity", "args")
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def path(name: str) -> str:
    return os.path.join(state.data_dir("recipes"), name + ".json")


_CFG: dict = {}


def _cfg_of(rec: Optional[dict]) -> dict:
    """The config the recipe's session lives under (its directory's project config over the user config). Cached per
    directory and checked by the two files' modification times, so reading a recipe does not re-read config each time."""
    from . import config
    cwd = (rec or {}).get("cwd")
    root = cwd if isinstance(cwd, str) and os.path.isdir(cwd) else config.config_home()
    files = (os.path.join(config.config_home(), "config.json"), os.path.join(root, ".claude", "ai-most-agents.json"))
    stamp = []
    for f in files:
        try:
            stamp.append(os.stat(f).st_mtime_ns)
        except OSError:
            stamp.append(None)
    hit = _CFG.get(root)
    if hit and hit[0] == stamp:
        return hit[1]
    cfg = config.load(root)
    if len(_CFG) > 64:
        _CFG.clear()
    _CFG[root] = (stamp, cfg)
    return cfg


def is_identity_of(rec: Optional[dict], program: str) -> bool:
    """`program` names an identity wrapper under the config of the recipe's session (a protected prefix, or the `identities` list)."""
    from . import providers
    return bool(program) and providers.is_identity(_cfg_of(rec), program)


def _migrate(rec: dict) -> dict:
    """The old shape: an account wrapper was the recipe's `launcher`. Read as `identity=<it>`, `launcher` unset (and the
    `user_set` mark follows); the new shape is written on the next rewrite. Nothing is written here."""
    launcher = rec.get("launcher")
    if rec.get("identity") is not None or "identity" in (rec.get("user_set") or []) or not isinstance(launcher, str) \
            or not launcher:
        return rec
    if not is_identity_of(rec, launcher):
        return rec
    rec = dict(rec, identity=launcher)
    rec.pop("launcher")
    if "launcher" in (rec.get("user_set") or []):
        rec["user_set"] = sorted({f for f in rec["user_set"] if f != "launcher"} | {"identity"})
    return rec


def args_of(value) -> List[str]:
    """`args` as a list of strings (launch_plan.args_of: one reading for the recipe and the launch plan; imported here,
    not at the top — launch_plan reaches this module through the settings and the providers)."""
    from . import launch_plan
    return launch_plan.args_of(value)


def _clean(rec: dict) -> dict:
    if "args" in rec:
        rec = dict(rec, args=args_of(rec["args"]))
    return rec


def _provider_resolve(cfg: dict, rec: dict) -> dict:
    """The recipe with its `launcher` resolved from the `provider` alias: the config `providers` table is the one source
    of the program. An alias no longer in the config leaves the recipe as recorded — every launch and the readiness
    check refuse by the provider's name. A recipe written before the alias was stored derives it from its launcher."""
    from . import providers
    prov = rec.get("provider")
    if isinstance(prov, str) and prov:
        prog = providers.resolve(cfg, prov)
        if prog is None:
            return rec
        if prog == "claude":
            return rec if rec.get("launcher") in (None, "claude") else dict({k: v for k, v in rec.items() if k != "launcher"})
        if rec.get("launcher") == prog:
            return rec
        return dict(rec, launcher=prog)
    launcher = rec.get("launcher")
    if launcher and launcher != "claude" and not rec.get("launcher_unknown"):
        alias = providers.alias_of(cfg, launcher)
        if alias and providers.resolve(cfg, alias) != "claude":
            return dict(rec, provider=alias, launcher=providers.resolve(cfg, alias))
    return rec


def _provider_named(cfg: dict, rec: dict) -> dict:
    """Before writing: `provider` is the alias of the configured provider whose launcher the recipe names (the file
    keeps the provider by name next to the program that name means now). An alias already gone from the config stays
    as the recipe carries it (so the launch can refuse by name); a plain claude has no provider."""
    from . import providers
    if rec.get("launcher_unknown"):
        return {k: v for k, v in rec.items() if k != "provider"} if "provider" in rec else rec
    prov = rec.get("provider")
    if isinstance(prov, str) and prov and providers.resolve(cfg, prov) is None:
        return rec
    prog = rec.get("launcher") or "claude"
    alias = "" if prog == "claude" else providers.alias_of(cfg, prog)
    if alias and providers.resolve(cfg, alias) != "claude":
        return rec if rec.get("provider") == alias else dict(rec, provider=alias)
    if "provider" in rec:
        return {k: v for k, v in rec.items() if k != "provider"}
    return rec


def read(name: str) -> Optional[dict]:
    if not NAME_OK.match(name or ""):
        return None
    try:
        with open(path(name), encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None
        rec = _migrate(_clean(data))
        return _provider_resolve(_cfg_of(rec), rec)
    except (OSError, ValueError):
        return None


def command(rec: dict, cfg: Optional[dict] = None) -> str:
    if rec.get("launcher_unknown") and "launcher" not in (rec.get("user_set") or []):
        # a shell comment: pasted, it does nothing and says why; never a plain `claude` on a provider it cannot repeat
        return "# launcher unknown (the session runs on a provider nothing names): " \
               "aia recipe set %s launcher <program>|claude" % rec.get("name")
    from . import launch, launch_plan, providers
    cfg = cfg if cfg is not None else _cfg_of(rec)
    prov = rec.get("provider")
    if isinstance(prov, str) and prov and providers.resolve(cfg, prov) is None:
        return "# provider %s is not in config providers — this session cannot start; choose another: " \
               "aia session move %s <provider> (or aia provider disable %s --move-to <provider>)" \
               % (prov, rec.get("name"), prov)
    args = list(rec.get("args") or [])
    try:
        role = launch_plan.role_launch(cfg, rec["agent"], rec["name"]) if rec.get("agent") else []
    except launch_plan.Refused as e:
        return "# %s" % e
    if role and os.path.basename(role[0]) == os.path.basename(rec.get("launcher") or "claude"):
        argv = launch.compose(rec.get("identity"), rec.get("launcher"), role[1:] + args)  # the role's own launch flags, as a return builds them
    else:
        argv = launch.compose(rec.get("identity"), rec.get("launcher"), args)
        if rec.get("agent"):
            argv += ["--agent", rec["agent"]]
        argv += ["-n", rec["name"]]
    if rec.get("session_id"):  # a copy of a session (`aia session copy`) has no conversation yet
        argv += ["--resume", rec["session_id"]]
    return "cd %s && %s" % (shlex.quote(rec["cwd"]), launch.shell_join(argv))


def _write(rec: dict, exclusive: bool = False, cfg: Optional[dict] = None) -> str:
    """Write the recipe file. `exclusive`: only when no recipe of that name exists — the file is linked into place, so of two
    writers racing for one name exactly one succeeds (FileExistsError for the other)."""
    cfg = cfg if cfg is not None else _cfg_of(rec)
    rec = _provider_named(cfg, rec)
    rec = dict(rec, version=VERSION, updated=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    rec["command"] = command(rec, cfg)
    p = path(rec["name"])
    text = json.dumps(rec, ensure_ascii=False, indent=1) + "\n"
    if exclusive:
        tmp = "%s.%d.tmp" % (p, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            os.link(tmp, p)
        finally:
            os.unlink(tmp)
        return p
    locks.atomic_write(p, text)       # a unique temp and a rename: two writers never share a temp, a reader never sees half
    return p


def split_launch(argv: List[str]) -> Tuple[Optional[str], Optional[str], List[str]]:
    """(agent, name, other flags) from a return command list `["claude", …, "--resume", id]`."""
    rest = list(argv[1:])
    if len(rest) >= 2 and rest[-2] == "--resume":
        rest = rest[:-2]
    agent = name = None
    out, i = [], 0
    while i < len(rest):
        a = rest[i]
        if a in ("--agent", "-n", "--name") and i + 1 < len(rest):
            if a == "--agent":
                agent = rest[i + 1]
            else:
                name = rest[i + 1]
            i += 2
            continue
        out.append(a)
        i += 1
    return agent, name, out


def record(cfg: dict, sid: str, cwd: str, pid: Optional[int], kind: str, env: Optional[dict] = None,
           title: Optional[str] = None) -> str:
    """Write/refresh the recipe of the session running as `pid` (hook). `env`: the session's own environment (the
    hook's — the pid of a background session is the daemon's spare process). Returns the file, or "" (no name, `-p`)."""
    from . import claude, launch_plan, procs
    argv = procs.cmdline(pid) if pid else []
    if any(a in ("-p", "--print") for a in argv[1:]):
        return ""
    # the hook payload's cwd follows the Bash tool's `cd`; the claude process keeps its launch directory, which is
    # where a restart must start (the project's .claude/settings.json hooks load from there)
    cwd = procs.process_cwd(pid) or cwd
    if title is None:
        title = claude.session_title(sid) or ""
    own = _value(argv, "-n") or _value(argv, "--name")
    old = read(title) or read(own) or find_by_sid(sid) or {}
    unknown = False
    ident = None
    saw = env is not None or launch_plan.known_env(pid) is not None  # this record saw the session's real environment
    try:
        if "launcher" in (old.get("user_set") or []):  # the person's word: kept, checked at return time, never "unknown"
            program = old.get("launcher") or "claude"
        else:
            program = launch_plan.return_program(cfg, pid, old, title, env)
        ident = launch_plan.return_identity(cfg, pid, old, title, env)
    except launch_plan.Refused:  # the hook never refuses a session: the recipe says the launcher is unknown
        program = "claude"
        unknown = True
    agent, name = observed_ident(pid)
    from . import launch as launch_mod, session_settings
    smodel = session_settings.model_of(name or title)
    applied = old.get("applied_model") if isinstance(old.get("applied_model"), str) else ""
    name = name or title
    if not name or not NAME_OK.match(name) or not sid:
        return ""
    prev = old
    with locks.held("recipe-" + name, 5, "record of " + name):  # read-modify-write: one writer at a time
        old = read(name) or {}
        if old and old.get("session_id") and old.get("session_id") != sid:
            # another session starts under the name of a LIVE one (a rogue background wake, a duplicate tab): the recipe
            # belongs to the live owner and is not overwritten (live 2026-12-20: failed wake jobs rewrote the session_id
            # of live roles onto their dead attempts). A dead owner's recipe is refreshed as usual.
            try:
                row = claude.by_sid(old["session_id"])
            except Exception:
                row = None
            if row and row.get("pid") and procs.alive(int(row["pid"])):
                try:
                    from . import state as _state
                    _state.log("recipe", "record %s: recipe belongs to live session %s — %s not recorded"
                               % (name, old["session_id"][:8], sid[:8]))
                except Exception:
                    pass
                return path(name)
        if isinstance(prev.get("settings"), dict) and not isinstance(old.get("settings"), dict):
            old = dict(old, settings=prev["settings"])  # a renamed session keeps the settings of its recipe by sid
        user_set = [f for f in old.get("user_set") or [] if f in EDITABLE]
        mark = old if old.get("args_observed") else (prev if prev.get("args_observed") else None)
        if mark is not None:  # the recipe is the declared state: the line of THIS process is not read back into it
            args, skipped = args_of(mark.get("args")), list(mark.get("args_skipped") or [])
        elif pid:  # the one reading of a live line (the migration)
            args, skipped = observed_args(cfg, pid, program, cwd, name or title, sid)
            if (smodel or applied) and _value(args, "--model") in (smodel, applied):
                args = launch_mod.without_model(args)  # the session's own setting puts it back at every start; a copy here would outlive it
        else:
            args, skipped = [], []
        rec = {"name": name, "session_id": sid, "cwd": cwd, "agent": agent, "kind": kind, "args": args,
               "user_set": user_set}
        if mark is not None or pid:
            rec["args_observed"] = True
        if skipped:
            rec["args_skipped"] = skipped
        if isinstance(old.get("settings"), dict):  # per-session settings outlive every rewrite of the recipe
            rec["settings"] = old["settings"]
        keep = old.get("applied_model") if isinstance(old.get("applied_model"), str) else ""
        if keep and not smodel and argv and launch_mod.flag_model(argv[1:]) != keep:
            keep = ""  # the session started without it: the cleared model has really gone
        if keep:
            rec["applied_model"] = keep
        if not unknown and (saw or old.get("env_read")):
            rec["env_read"] = True  # the program above was decided from a read environment (see launch_plan.return_program)
        if unknown:
            rec["launcher_unknown"] = True
            names = launch_plan._provider_names(env if env is not None else (launch_plan.known_env(pid) or {}))
            if names:
                rec["provider_vars"] = names  # names only, so a later refusal can say what the session had
        elif program != "claude":  # the program the live process came through, not claude itself
            rec["launcher"] = program
        cenv = env if env is not None else (launch_plan.known_env(pid) or {}) if pid else {}
        cdir = cenv.get("CLAUDE_CONFIG_DIR") if isinstance(cenv, dict) else ""
        if isinstance(cdir, str) and cdir.strip():
            cdir = os.path.abspath(os.path.expanduser(cdir.strip()))
            if cdir != os.path.abspath(os.path.expanduser("~/.claude")):
                rec["claude_dir"] = cdir  # observed: the provider's own config dir the session ran in
        ep = cenv.get("AIA_EPHEMERAL") if isinstance(cenv, dict) else None
        if ep is not None:  # a one-shot session: the launcher exported AIA_EPHEMERAL; stays for the recipe's life
            if str(ep).strip().lower() in ("1", "true", "yes", "on"):
                rec["ephemeral"] = True
        elif old.get("ephemeral"):
            rec["ephemeral"] = True
        if ident and "identity" not in user_set:  # the account wrapper the process came through (names only)
            rec["identity"] = ident
        for f in user_set:
            rec[f] = old.get(f)
        out = _write(rec, cfg=cfg)
        _dedupe(sid, name)
        return out


def observed_ident(pid: Optional[int]) -> Tuple[Optional[str], Optional[str]]:
    """(agent, name) of the LIVE process's command line (`--agent r`, `--agent=r`, `-n x`, `--name x`, `--name=x`): they are
    observed at every start; the recipe's other launch flags are not (`observed_args`)."""
    from . import procs
    argv = (procs.cmdline(pid) if pid else [])[1:]
    agent = _flag(argv, "--agent")
    return agent or None, (_flag(argv, "-n") or _flag(argv, "--name")) or None


def observed_args(cfg: dict, pid: Optional[int], program: str, cwd: str = "", name: str = "",
                  sid: str = "") -> Tuple[List[str], List[str]]:
    """(the person's own extras, the value flags refused) of the LIVE process's command line — the migration into the
    recipe, taken ONCE (while the recipe has no `args_observed` mark; `record`). After it the recipe is the declared state:
    a later process carries what the builder merged into its line, and reading that back would freeze it. The extras are
    everything but the OWNED set (`launch.OWNED`): no conversation flags, no prompt, no `--settings` the builder wrote (a profile
    file; of an inline one only the keys whose VALUE equals what the builder gives now — a project's own value under a
    managed key stays; a file path stays a path), no `--agent`/`-n`, no flag the
    role's `launch:` line carries or the shell's wrapper adds, no bypass flag that a provider launcher adds itself (`tab.bg_args`).
    A value flag whose next token is another flag is refused (it would eat that flag at a return) and reported."""
    from . import claude, launch as lb, launch_plan, procs, providers, session_settings, tiers
    argv = (procs.cmdline(pid) if pid else [])[1:]
    wrapper = set((cfg.get("restart") or {}).get("wrapper_adds") or []) if os.path.basename(program) == "claude" else set()
    agent, name = _flag(argv, "--agent"), _flag(argv, "-n") or _flag(argv, "--name")
    skipped: List[str] = []
    name = name or _flag(argv, "-n") or _flag(argv, "--name")
    benv = []  # what the builder writes into `env` now: for the program of this session and for each configured one
    for prog in [program] + [p for p in launch_plan._provider_programs(cfg, True) if p != program]:
        built = lb.build(cfg, name, prog,
                         settings=session_settings.of(name) if name else None, cwd=cwd)
        try:
            benv.append(json.loads(built.settings).get("env") or {} if built.settings else {})
        except ValueError:
            pass
    args = lb.carried(argv, launch_plan._provider_programs(cfg, True), cwd, wrapper=wrapper, subtract=benv, skipped=skipped, cfg=cfg)
    args = launch_plan.person_args(cfg, program, agent, name, args)
    if lb.BYPASS in ((cfg.get("tab") or {}).get("bg_args") or []) and providers.profile_for(program, cfg):
        args = [a for a in args if a != lb.BYPASS]  # the return adds it for a provider; plain claude never had it
    return args, skipped


def _flag(argv: List[str], flag: str) -> str:
    """The value of `flag` in `argv`: `flag V` or `flag=V` ("" — none)."""
    for i, a in enumerate(argv):
        if a == flag and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith(flag + "="):
            return a[len(flag) + 1:]
    return ""


def _value(argv: List[str], flag: str) -> str:
    return argv[argv.index(flag) + 1] if flag in argv[:-1] else ""


class NotOnPath(Exception):
    """A launcher program that is not an executable file and not on PATH."""


def program_ok(program: str) -> bool:
    from . import launch_plan
    return launch_plan.program_ok(program)


def _decision_holds(cfg: dict, rec: dict, env: dict, title: str) -> bool:
    """The recipe already says what this environment says."""
    from . import launch_plan
    if "launcher" in (rec.get("user_set") or []):
        return True
    try:
        program = launch_plan.return_program(cfg, None, rec, title, env)
    except launch_plan.Refused:
        return bool(rec.get("launcher_unknown"))
    return not rec.get("launcher_unknown") and (rec.get("launcher") or "claude") == program


def _matches(sid: str) -> List[dict]:
    d = state.data_dir("recipes")
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return []
    found = []
    for fn in names:
        if fn.endswith(".json"):
            rec = read(fn[:-5])
            if rec and rec.get("session_id") == sid:
                found.append(rec)
    return found


def _pick(found: List[dict], current: str = "") -> Optional[dict]:
    """Among the recipes of one session id (a rename, an old `<name>-NNNN`): the one named as the session is now; else
    the newest write; on equal times the shorter name (never just the alphabetical first)."""
    if not found:
        return None
    exact = [r for r in found if current and r.get("name") == current]
    pool = exact or found
    return sorted(pool, key=lambda r: (str(r.get("updated") or ""), -len(str(r.get("name") or ""))))[-1]


def find_by_sid(sid: str, current: str = "") -> Optional[dict]:
    """The recipe of session `sid` (a scan of the few small files in recipes/ — no transcript is read); `current` — the
    session's name now, when the caller knows it."""
    return _pick(_matches(sid), current)


def _dedupe(sid: str, keep: str) -> None:
    """After `keep` was written for session `sid`: the other recipes of the same session are stale (a rename, an old
    `<name>-NNNN`) and would be found instead of it. They are removed; what the person set in them (`user_set`
    fields) moves into the kept one unless it has its own."""
    d = state.data_dir("recipes")
    kept = read(keep)
    if not kept:
        return
    changed = False
    for fn in sorted(os.listdir(d)):
        name = fn[:-5]
        if not fn.endswith(".json") or name == keep:
            continue
        other = read(name)
        if not other or other.get("session_id") != sid:
            continue
        for f in other.get("user_set") or []:
            if f in EDITABLE and f not in (kept.get("user_set") or []):
                kept[f] = other.get(f)
                kept["user_set"] = sorted(set(kept.get("user_set") or []) | {f})
                changed = True
        remove(name)
    if changed:
        _write(kept)


def refresh(cfg: dict, sid: str, cwd: Optional[str] = None, force: bool = False) -> bool:
    """Rewrite the recipe of THE CALLING session from its own environment (hooks and commands run inside it): when the
    recipe lacks `env_read` (older code, or a session that was never resumed since) or its decision differs from the
    environment, or `force`. Cheap otherwise: a scan of the small recipe files, no transcript. A recipe of another
    session (same name, other id) is never rewritten. Without a claude process of its own (a background session) only
    the launcher decision is updated — agent, args and cwd stay. True — rewritten."""
    from . import claude, launch_plan, procs
    if not sid:
        return False
    cands = _matches(sid)
    current = ""
    if force or len(cands) > 1:  # a command asked, or the files disagree: the transcript is read, once
        current = claude.session_title(sid) or ""
    rec = _pick(cands, current)
    if rec:
        title = rec["name"]
    elif force:
        title = current
        rec = read(title) if NAME_OK.match(title or "") else None
        if rec and rec.get("session_id") != sid:
            return False  # another session of this name owns the recipe
    else:
        return False  # SessionStart writes it
    if not title or not NAME_OK.match(title) or "launcher" in (rec or {}).get("user_set", []):
        return False
    env = dict(os.environ)
    if rec and not force:
        if rec.get("env_read") and not rec.get("launcher_unknown") and _decision_holds(cfg, rec, env, title):
            return False
        if rec.get("launcher_unknown") and _decision_holds(cfg, rec, env, title):
            return False
    pid = procs.claude_ancestor()
    if pid:
        record(cfg, sid, cwd or (rec or {}).get("cwd") or os.getcwd(), pid,
               "background" if procs.in_background() else "interactive", env)
        return True
    if not rec:  # no recipe and no process to read launch flags from: the minimal one (name, id, launcher decision)
        record(cfg, sid, cwd or os.getcwd(), None, "background" if procs.in_background() else "interactive", env)
        return True
    new = {k: v for k, v in rec.items() if k not in ("launcher", "launcher_unknown", "provider_vars", "env_read", "provider")}
    try:
        program = launch_plan.return_program(cfg, None, rec, title, env)
        if program != "claude":
            new["launcher"] = program
        ident = launch_plan.return_identity(cfg, None, rec, title, env)
        if ident and "identity" not in (rec.get("user_set") or []):
            new["identity"] = ident
        new["env_read"] = True
    except launch_plan.Refused:
        new["launcher_unknown"] = True
        names = launch_plan._provider_names(env)
        if names:
            new["provider_vars"] = names
    _write(new)
    _dedupe(sid, title)
    return True


def settings(name: str) -> dict:
    """The recipe's per-session settings block ({} if none) — read and validated in `session_settings`."""
    from . import session_settings
    return session_settings.of(name)


def set_settings(name: str, settings: dict, applied_model: Optional[str] = "-") -> str:
    """Write the recipe's `settings` block ({} removes it). `applied_model` — the model the editor last put on the
    session (kept after the setting is cleared, so a restart can drop the live `--model` that came from it); "-" leaves
    it alone, None or "" removes it."""
    with locks.held("recipe-" + name, 5, "recipe update of " + name):
        return _set_settings(name, settings, applied_model)


def _set_settings(name: str, settings: dict, applied_model) -> str:
    rec = read(name)
    if not rec:
        raise KeyError(name)
    if applied_model != "-":
        if applied_model:
            rec["applied_model"] = applied_model
        else:
            rec.pop("applied_model", None)
    if settings:
        rec["settings"] = settings
    else:
        rec.pop("settings", None)
    return _write(rec)


def set_field(name: str, field: str, value: Optional[str]) -> str:
    with locks.held("recipe-" + name, 5, "recipe update of " + name):
        return _set_field(name, field, value)


def _set_field(name: str, field: str, value: Optional[str]) -> str:
    rec = read(name)
    if not rec:
        raise KeyError(name)
    if field not in EDITABLE:
        raise ValueError(field)
    if field == "cwd":
        value = os.path.abspath(os.path.expanduser(value or ""))
        if not os.path.isdir(value):
            raise FileNotFoundError(value)
    if field == "args":  # the person's own extras of the launch line: one shell-quoted line, `-` or empty clears
        rec["args"] = shlex.split(value) if value and value.strip() != "-" else []  # ValueError: an unbalanced quote
        rec["args_observed"] = True
        rec.pop("args_skipped", None)
        rec["user_set"] = sorted(set(rec.get("user_set") or []) | {field})
        return _write(rec)
    if field == "launcher" and value and is_identity_of(rec, value.strip()):
        field = "identity"  # an account wrapper typed as the old `launcher`: it is the identity, the provider stays
    if field == "launcher":
        value = (value or "claude").strip()
        if value == "claude":
            value = None  # plain claude: kept in user_set, so the process cannot say otherwise
        elif not program_ok(value):
            raise NotOnPath(value)
        rec.pop("launcher_unknown", None)
        rec.pop("provider", None)  # derived from the new launcher by `_write`
    if field == "identity":
        value = (value or "").strip()
        if value in ("", "-"):
            value = None  # no wrapper: kept in user_set, so the process cannot say otherwise
        elif not program_ok(value):
            raise NotOnPath(value)
    rec[field] = value or None
    rec["user_set"] = sorted(set(rec.get("user_set") or []) | {field})
    return _write(rec)


def remove(name: str) -> bool:
    try:
        os.unlink(path(name))
        return True
    except OSError:
        return False


def apply(rec: Optional[dict], argv: List[str], cwd: str) -> Tuple[List[str], str]:
    """The fields the person corrected (`user_set`) override the launch line in `argv` (cwd, launcher, agent). The line is
    built from the recipe, so this only makes sure a corrected field wins over anything the caller put there."""
    if not rec:
        return argv, cwd
    fixed = set(rec.get("user_set") or [])
    if "cwd" in fixed and rec.get("cwd"):
        cwd = rec["cwd"]
    if "launcher" in fixed and argv:
        argv = [rec.get("launcher") or "claude"] + list(argv[1:])
    if "agent" in fixed:
        agent, name, args = split_launch(argv)
        tail = argv[-2:] if len(argv) >= 2 and argv[-2] == "--resume" else []
        new = [argv[0] if argv else "claude"] + args
        if rec.get("agent"):
            new += ["--agent", rec["agent"]]
        if name:
            new += ["-n", name]
        argv = new + tail
    return argv, cwd
