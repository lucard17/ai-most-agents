"""launch_plan — WHAT to run, in one place: which program, which `--agent` / `-n`, the person's recipe extras, the
builder's one `--settings`, the model, resume or fresh. Every launch of a Claude session asks here: the return after a
restart (`restart.return_command`), `aia tab open`, `aia tab bg`, the background relaunch (`compact.relaunch_bg`) and
the recipe recorder (`recipe`). Where to type or how to wait stays with the caller.

  program choice   `return_program` / `return_identity` (the person's recipe word → the live environment → the recipe's
                   own record → Refused); `declared_program` for a first start (the recipe's `launcher`, else claude)
  `plan(...)`      one entry: `bg=True` → a `claude --bg` argv (`Plan.program`, `Plan.argv`, `Plan.env_add`), `bg=False`
                   → the line typed into a shell (`return_line`); `open_plan` — the line of `aia tab open`
  `wait_sid`       how every caller finds the id of the session that came back (one helper)

The module imports no session module that imports it back: not `recipe`, `restart`, `tab` or `compact` (roles are read
here: `role_file`, `role_launch`; `tab` re-exports them). docs/launch-builder.md, docs/recipes-and-restart.md.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import time
from dataclasses import dataclass, field
from typing import List, Optional

from . import claude, config, home, procs, providers, session_settings
from . import launch as lb

C = "restart"


@dataclass
class Plan:
    """One launch: `program` (for a background start the runner program — an identity wrapper or the provider —, for a
    shell line its first word), `argv` (a background start: the arguments of `program`; a shell line: the whole line),
    `env_add` (a provider's config dir, an identity's AIA_INNER), `identity`, `built` (the launch builder's answer:
    warnings, errors, the one `--settings`)."""
    program: str
    argv: List[str]
    env_add: dict = field(default_factory=dict)
    identity: Optional[str] = None
    built: Optional[lb.Launch] = None


def args_of(value) -> List[str]:
    """`args` as a list of strings whatever the file holds: a list is taken element by element, a string is split like a
    shell line (never by characters; an unbalanced quote gives nothing), anything else is nothing."""
    if isinstance(value, str):
        try:
            return shlex.split(value)
        except ValueError:
            return []
    return [str(a) for a in value] if isinstance(value, list) else []


def program_ok(program: str) -> bool:
    """The program exists: an absolute executable, or a bare name on PATH."""
    if os.path.isabs(program):
        return os.path.isfile(program) and os.access(program, os.X_OK)
    return "/" not in program and shutil.which(program) is not None


# roles ---------------------------------------------------------------------------------------------------------------

def role_file(cfg: dict, role: str) -> Optional[str]:
    if not role or "/" in role:
        return None
    for d in cfg["tab"].get("agent_dirs") or []:
        path = os.path.join(config.expand(d, cfg["_root"]), role + ".md")
        if os.path.isfile(path):
            return path
    return None


def role_field(cfg: dict, role: str, key: str) -> str:
    """A `key: value` line of the role file's frontmatter ("" — no role, no such line)."""
    path = role_file(cfg, role)
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return ""
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            m = re.match(r"^%s:\s*(.*?)\s*$" % re.escape(key), line)
            if m:
                return m.group(1).strip("\"'")
    return ""


def role_workdir(cfg: dict, role: str) -> str:
    """`workdir:` of the role's frontmatter (`~`, `{project}`, relative to the project root); default the project root."""
    wd = role_field(cfg, role, "workdir")
    return config.expand(wd, cfg["_root"]) if wd else cfg["_root"]


def role_provider(cfg: dict, role: str) -> str:
    """`provider:` of the role's frontmatter — the provider alias the role is bound to by name; the program is resolved
    from the config `providers` table at every start (its `launch:` line's first word is then replaced by it)."""
    return role_field(cfg, role, "provider") if role else ""


def role_launch(cfg: dict, role: str, name: str) -> List[str]:
    """`launch:` of the role's frontmatter — the role's own launch line instead of `tab.launch`, e.g. a wrapper that
    runs claude against another model: `launch: claude-local --wait --agent {role} -n {name}`. [] — none.
    A frontmatter `provider: <alias>` makes the config the source of the program: the alias is resolved here, the
    first word of the launch line (the old program) is replaced (a line starting with flags gets the program before
    them; no launch line — the default `tab.launch` with the provider's program). An alias not in the config raises
    Refused with the role's name."""
    line = role_field(cfg, role, "launch") if role else ""
    try:
        argv = shlex.split(line)
    except ValueError:
        return []
    argv = [a.replace("{role}", role).replace("{name}", name) for a in argv]
    prov = role_provider(cfg, role)
    if not prov:
        return argv
    prog = providers.resolve(cfg, prov)
    if prog is None:
        raise Refused("role %s names provider %s, which is not in config providers — the role cannot start. Fix: "
                      "`aia session move <name> <provider>` for the session, `provider:` in the role file, or "
                      "`aia provider disable %s --move-to <provider>` for every session of it"
                      % (role, prov, prov))
    if not argv:
        tmpl = [str(a).replace("{role}", role).replace("{name}", name) for a in (cfg.get("tab") or {}).get("launch") or []]
        argv = tmpl or ["claude", "--agent", role, "-n", name]
    return [prog] + argv[1:] if not argv[0].startswith("-") else [prog] + argv


# program choice ------------------------------------------------------------------------------------------------------

class Refused(Exception):
    """A return that must not be guessed: the text says what is unknown and how the person fixes it."""


def provider_gone(cfg: dict, rec: Optional[dict]) -> str:
    """The provider alias a recipe names that is no longer in the config `providers` table, or ""."""
    prov = (rec or {}).get("provider")
    if isinstance(prov, str) and prov and providers.resolve(cfg, prov) is None:
        return prov
    return ""


def provider_gone_text(rec: Optional[dict], prov: str) -> str:
    who = (rec or {}).get("name") or "<name>"
    return ("the recipe of %s names provider %s, which is not in config providers — the session cannot start. Fix: "
            "`aia session move %s <provider>` (or `aia provider disable %s --move-to <provider>`)"
            % (who, prov, who, prov))


def _provider_names(env: dict) -> list:
    """Names (never values) of the provider variables the process has: ANTHROPIC_BASE_URL first, then other ANTHROPIC_*."""
    names = sorted(k for k, v in env.items() if k.startswith("ANTHROPIC_") and k != "ANTHROPIC_BASE_URL" and v)
    return (["ANTHROPIC_BASE_URL"] if env.get("ANTHROPIC_BASE_URL") else []) + names


def known_env(pid: Optional[int]) -> Optional[dict]:
    """The environment of the session's own process, or None when it is not known: no pid, unreadable, or a process that
    is not claude itself (a background session's pid in `claude agents` is a pre-spawned `claude bg-spare` of the
    daemon — its environment is not the wrapper's)."""
    if not pid or not procs.is_claude(int(pid)):
        return None
    return procs.environ_known(int(pid))


def return_program(cfg: dict, pid: Optional[int], rec: Optional[dict], name: str = "",
                   env: Optional[dict] = None) -> str:
    """The program of EVERY return (restart, background resume, the recipe written at SessionStart): the person's
    `launcher` in the recipe (`user_set`; `claude` = plain) → `AIA_LAUNCHER` of the session's environment → plain
    `claude` when that environment has no ANTHROPIC_BASE_URL → Refused. The role's `launch:` is for a first start
    only. `env`: the session's own environment when the caller is inside it (the hook); else it is read from `pid`.
    An environment that is NOT known is never "no provider": the recipe's recorded `launcher` answers (the hook wrote it
    from the real environment), a recipe that recorded plain claude from a read environment answers plain claude;
    no recipe, a recipe without the `env_read` mark (written before the hook read the environment — the next SessionStart
    rewrites it) or `launcher_unknown` — Refused. The program must exist (PATH or an absolute executable) — checked
    here, before anything is stopped."""
    rec = rec or {}
    who = name or rec.get("name") or "<name>"
    gone = provider_gone(cfg, rec)
    if gone:
        raise Refused(provider_gone_text(rec, gone))
    fix = "`aia recipe set %s launcher <program>` (or `claude` for plain claude)" % who
    if "launcher" in (rec.get("user_set") or []):
        program = rec.get("launcher") or "claude"
    else:
        if env is None:
            env = known_env(pid)
        if env is not None:
            if env.get("AIA_LAUNCHER"):
                program = env["AIA_LAUNCHER"]
                if providers.is_identity(cfg, program):
                    program = "claude"  # an account wrapper is the identity (`return_identity`), not the provider
            elif not env.get("ANTHROPIC_BASE_URL"):
                program = "claude"
            else:
                raise Refused("this session runs on a provider the plugin cannot name: its environment has %s (names "
                              "only; values are secrets and are never typed) and no AIA_LAUNCHER. Not restarting it "
                              "blindly. Tell the plugin which program starts it: %s."
                              % (", ".join(_provider_names(env)), fix))
        elif rec.get("env_read") and not rec.get("launcher_unknown"):
            # only a recipe the new hook wrote from the session's real environment (`env_read`) answers: an older recipe
            # has no such mark — its `launcher` was the role file's, and "no launcher" never meant "verified plain"
            program = rec.get("launcher") or "claude"
        elif rec.get("launcher_unknown") and rec.get("provider_vars"):
            raise Refused("this session runs on a provider the plugin cannot name: its environment had %s (names only; "
                          "values are secrets and are never typed) and no AIA_LAUNCHER. Not resuming it blindly. Tell "
                          "the plugin which program starts it: %s." % (", ".join(rec["provider_vars"]), fix))
        else:
            raise Refused("the environment of this session's process cannot be read, and the recipe does not say which "
                          "program started it — not guessing a provider. Tell the plugin which program starts it: %s."
                          % fix)
    if program != "claude" and not program_ok(program):
        raise Refused("the program %r that this session came through is not an executable on PATH (nor an absolute "
                      "path to one) — not stopping it. Fix: %s." % (program, fix))
    return program


def return_identity(cfg: dict, pid: Optional[int], rec: Optional[dict], name: str = "",
                    env: Optional[dict] = None) -> Optional[str]:
    """The account wrapper a return runs through, or None (no wrapper): the person's `identity` in the recipe (a cleared
    one is `None` and stays so) → the live environment's `AIA_IDENTITY`, else its `AIA_LAUNCHER` when that names an
    identity → the recipe's recorded `identity` when the environment is not known. The wrapper must exist (PATH or an
    absolute executable) — checked here, before anything is stopped. Names only. Raises Refused."""
    rec = rec or {}
    if "identity" in (rec.get("user_set") or []):
        ident = rec.get("identity") or None
    else:
        if env is None:
            env = known_env(pid)
        if env is not None:
            live = env.get("AIA_IDENTITY") or env.get("AIA_LAUNCHER") or ""
            ident = live if live and providers.is_identity(cfg, live) else None
        else:
            ident = rec.get("identity") or None
    if ident and not program_ok(ident):
        raise Refused("the identity wrapper %r of this session is not an executable on PATH (nor an absolute path to "
                      "one) — not stopping it. Fix: `aia recipe set %s identity <program>|-`."
                      % (ident, name or rec.get("name") or "<name>"))
    return ident


def _without_model(args: list) -> list:
    """The args without any `--model <v>` / `--model=<v>` pair."""
    out, i = [], 0
    args = list(args)
    while i < len(args):
        a = args[i]
        if a == "--model":
            i += 2
            continue
        if a.startswith("--model="):
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def _provider_programs(cfg: dict, declared: bool = False) -> list:
    """The programs whose generated `--settings` on a live line are old snapshots: the configured provider launchers
    (`claude-go`…) and, when the launch is built from the declared state (`declared`), plain claude too — its snapshot of
    thresholds and window is the builder's, rebuilt from the recipe and the role row. The recipe recorder describes the
    process as it ran and keeps plain claude's snapshot."""
    progs = {str(v) for v in (cfg.get("providers") or {}).values() if v and str(v) != "claude"}
    return sorted(progs | ({"claude"} if declared else set()))


def person_args(cfg: dict, program: str, agent: str, name: str, args: list) -> list:
    """The person's own extras of `args` without what the role file and the recipe already say: `--agent`/`-n`/`--name`
    pairs and, when the role's `launch:` line starts with the same program, the flags that line carries itself."""
    try:
        launch = role_launch(cfg, agent, name or "") if agent else []
    except Refused:
        launch = []  # the launch decision reports an unknown role provider; the recorder itself stays quiet
    own = set(launch) if launch and os.path.basename(launch[0]) == os.path.basename(program) else set()
    rest, i = [], 0
    while i < len(args):
        a = args[i]
        pair = a in lb.TAKES or a in ("--agent", "-n", "--name", "--settings")
        v = args[i + 1] if pair and i + 1 < len(args) else None
        i += 2 if pair else 1
        if a in ("--agent", "-n", "--name") or a.startswith(("--agent=", "--name=")) or \
                (a in own and (v is None or v in own)):
            continue
        rest += [a] + ([v] if v is not None else [])
    return rest


def recipe_extras(cfg: dict, rec: Optional[dict], program: str, name: str, drop_model: bool = False) -> list:
    """The person's own extras of the recipe (`args`) for a launch that is not typed into a shell (a background resume):
    the same cleaning as a return, without `--agent`/`-n`."""
    rec = rec or {}
    wrapper = set(cfg[C].get("wrapper_adds") or []) if os.path.basename(program) == "claude" else set()
    args = lb.carried(args_of(rec.get("args")), [] if rec.get("args_observed") else _provider_programs(cfg, True),
                      rec.get("cwd") or "", drop_model, wrapper, cfg=cfg)
    return person_args(cfg, program, rec.get("agent") or "", name, args)


def return_line(cfg: dict, pid: Optional[int], sid: str, name: str, rec: Optional[dict] = None,
                program: str = "", model: str = "", new_sid: str = "") -> list:
    """The launch of the session again, built from what is DECLARED and never from the live command line (docs/session-
    lifecycle.md): the program of `return_program` (`program` — already decided by the caller), `--agent` of the recipe,
    `-n` the name, the role's `launch:` flags, the person's own extras of the recipe (`args`; a hand-written `--settings`
    among them joins the builder's ONE `--settings`), the builder's `--settings`, `--model`, `--resume <sid>`. `pid` is
    read for the program's environment only. A recipe is required: `run` records it first from the live process (the one
    place that reads it, `recipe.record`); a flag without a value is kept once, and not at all if `restart.wrapper_adds`
    says the shell's `claude` wrapper adds it. `model` — relaunch on this model (replaces any `--model` of the recipe's
    args); without it the session's own `model` setting does the same. `new_sid` — a NEW conversation under that id
    (`--session-id <new_sid>` instead of `--resume <sid>`; a role change takes effect only in a new conversation).
    Raises Refused."""
    if not rec:
        raise Refused("this session has no recipe yet, so there is nothing declared to return from — it is recorded from the "
                      "live process at the next SessionStart (or `aia restart run` records it first)")
    name = name or rec.get("name") or ""
    model = model or ((session_settings.model_of(name) or "") if name else "")
    program = program or return_program(cfg, pid, rec, name)
    agent = rec.get("agent") or ""
    drop = bool(model)
    if not model and name:
        # the session's model was cleared in the editor: the `--model` the editor itself set must not come back
        applied = rec.get("applied_model")
        drop = bool(applied and lb._flag_value(args_of(rec.get("args")), "--model") == applied)
    wrapper = set(cfg[C].get("wrapper_adds") or []) if os.path.basename(program) == "claude" else set()
    cwd = rec.get("cwd") or ""
    # a recipe whose `args` were recorded or set (the mark) is curated: only a provider profile FILE is still taken out; an older
    # one may hold the builder's snapshots, which are cleaned by shape
    progs = [] if rec.get("args_observed") else _provider_programs(cfg, True)
    args = lb.carried(args_of(rec.get("args")), progs, cwd, drop, wrapper, cfg=cfg)
    launch = role_launch(cfg, agent, name) if agent else []
    rest = person_args(cfg, program, agent, name, args)
    if launch and os.path.basename(launch[0]) == os.path.basename(program):
        out = [program] + launch[1:] + rest  # the role's own launch line first, as the role file writes it
    else:  # the same order as the recipe's own `command`: the person's extras, then the role and the name
        out = [program] + rest + (["--agent", agent] if agent else []) + (["-n", name] if name else [])
    if model:
        out = [out[0]] + _without_model(out[1:])
    # the builder sees the WHOLE assembled line (the role's `--model` picks the window ceiling, as it did before)
    have = out[1:] + (["--model", model] if model else [])
    fresh = lb.build(cfg, name, program, via_shell=True, have=have,
                     settings=session_settings.of(name), cwd=cwd).args  # an error is the caller's to check (`run`); the hook never refuses
    # a `--settings` of the person's (or of the role's launch line) joins the fresh one in ONE merge (a second replaces the first)
    core, vals = lb.split_settings(out)
    if vals and (fresh or len(vals) > 1):
        fresh = lb.build(cfg, name, program, via_shell=True, have=have,
                         settings=session_settings.of(name), cwd=cwd,
                         extra_args=[x for v in vals for x in ("--settings", v)]).args
        out = core
    # a provider launcher has no permission classifier: a session that comes back on one without the flag stops at the
    # first question (a plain-claude session never had it) — the flag the config asks for background sessions is added
    want = [f for f in (cfg.get("tab", {}).get("bg_args") or []) if f == lb.BYPASS]
    if want and providers.profile_for(program, cfg) and lb.BYPASS not in out and lb.BYPASS not in fresh:
        out = out + want
    return out + fresh + (["--model", model] if model else []) + \
        (["--session-id", new_sid] if new_sid else ["--resume", sid])


def declared_program(cfg: dict, rec: Optional[dict]) -> str:
    """The program of a FIRST start from the recipe (no process to read an environment from): the recipe's `launcher`
    (resolved from its `provider` alias by `recipe.read`), else plain claude. A recipe naming a provider that is not in
    the config is refused by name. A return from a live process asks `return_program` instead."""
    gone = provider_gone(cfg, rec)
    if gone:
        raise Refused(provider_gone_text(rec, gone))
    return (rec or {}).get("launcher") or "claude"


# the plan ------------------------------------------------------------------------------------------------------------

def bg_plan(cfg: dict, name: str, rec: Optional[dict], *, program: str, identity: Optional[str], cwd: str, prompt: str,
            agent: str = "", resume: str = "", model: str = "") -> Plan:
    """`claude --bg …` for a named session (`aia tab bg`, the background relaunch of compact / clear / restart / sleep):
    `--bg`, the config's `tab.bg_args` (bypass goes to the builder), `--agent` (`agent`, else the recipe's — a resumed
    session carries no role of its own in its transcript), `-n <name>`, the builder's ONE `--settings` merged with a
    hand-written one of the recipe's extras, the extras, `--model`, `--resume <sid>` (none — a fresh conversation), the
    prompt. The recipe's `--model` is dropped when the call or the session's own settings give one. The runner is the
    identity wrapper when there is one (AIA_INNER) and the provider's own config dir rides in `env_add`."""
    rec = rec or {}
    bg_args = list(cfg["tab"].get("bg_args") or [])
    drop = bool(model) or bool(session_settings.model_of(name))
    extras = recipe_extras(cfg, rec, program, name, drop)
    rest, vals = lb.split_settings(extras)
    built = lb.build(cfg, name, program, bypass=True if lb.BYPASS in bg_args else None,
                     settings=session_settings.of(name), cwd=cwd,
                     extra_args=[x for v in vals for x in ("--settings", v)] + rest +
                     (["--model", model] if model else []) + (["--resume", resume] if resume else []))
    agent = agent or rec.get("agent") or ""
    argv = ["--bg"] + [a for a in bg_args if a != lb.BYPASS] + (["--agent", agent] if agent else []) + ["-n", name] + \
        built.args + ([prompt] if prompt else [])
    run_program, env_add = lb.runner(identity, program)
    cdir = providers.claude_dir_for(cfg, program)  # a provider's own config dir for its background supervisor
    if cdir:
        env_add = dict(env_add or {}, CLAUDE_CONFIG_DIR=cdir)
    return Plan(run_program, argv, dict(env_add or {}), identity, built)


def open_plan(cfg: dict, name: str, args: list, identity: Optional[str], *, wd: str, sid: str = "", extra=()) -> Plan:
    """The line `aia tab open` types: the role's launch line `args` (program first) through the builder — a
    `--settings` of the line joins the builder's one, the session's own model (or the call's `--model`) replaces the
    line's `--model`, `--resume <sid>`, the call's extra flags — composed with the identity wrapper."""
    program, (kept, own) = (args[0] if args else ""), lb.split_settings(args[1:])
    settings = session_settings.of(name)
    if session_settings.model_of(name) or lb._flag_value(list(extra), "--model"):
        # two `--model` would make the builder take the first for the window ceiling
        kept = lb.without_model(kept)
    built = lb.build(cfg, name, program, settings=settings,
                     extra_args=[x for v in own for x in ("--settings", v)] + (["--resume", sid] if sid else []) + list(extra),
                     have=kept, via_shell=True, cwd=wd)
    line = lb.compose(identity, program, kept + built.args) if program else kept + built.args
    return Plan(program, line, {}, identity, built)


def plan(cfg: dict, name: str, rec: Optional[dict] = None, *, bg: bool = False, program: str = "",
         identity: Optional[str] = None, cwd: str = "", sid: str = "", prompt: str = "", agent: str = "",
         model: str = "", pid: Optional[int] = None) -> Plan:
    """What to run for the session `name` from its recipe `rec`. `bg` — a `claude --bg` start (`bg_plan`: `sid` is
    resumed, none — a fresh conversation, then `prompt`); else the line of a return typed into a shell (`return_line`:
    `sid` is resumed; `pid` is read for the program's environment only). `program` — already decided by the caller
    (`return_program` / `declared_program`), a return decides it itself when it is empty. Raises Refused."""
    if bg:
        return bg_plan(cfg, name, rec, program=program or declared_program(cfg, rec), identity=identity, cwd=cwd,
                       prompt=prompt, agent=agent, resume=sid, model=model)
    line = return_line(cfg, pid, sid, name, rec, program=program, model=model)
    return Plan(line[0], line, {}, identity)


# the id of the session that came back --------------------------------------------------------------------------------

def wait_sid(name: str, *, seconds: float = 0, tries: int = 0, poll: float = 3, idle: bool = False,
             after: str = "", log=None) -> str:
    """The session id of the live session called `name` once it has come back ("" — it did not). Three ways to wait,
    one reading each: `after` — until the recipe of `name` carries a session id other than `after` (a `/clear`: the
    SessionStart hook re-records it), for up to `seconds`; `idle` — until exactly one row is idle with an id (a return
    typed into a pane), for up to `seconds`; else until a row exists (a background resume: it appears after a while),
    `tries` reads `poll` seconds apart."""
    if after:
        from . import recipe
        end = time.time() + seconds
        while True:
            new = (recipe.read(name or "") or {}).get("session_id") or ""
            if new and new != after:
                return new
            left = end - time.time()
            if left <= 0:
                if log:
                    log("new session id not seen in %s s" % seconds)
                return ""
            time.sleep(min(poll, left))
    if not idle:
        return home.wait_sid_by_name(name, tries or 1, poll) or ""
    end = time.time() + seconds
    while True:
        rows = claude.by_name(name)
        if len(rows) == 1 and claude.is_idle(rows[0]) and rows[0].get("sessionId"):
            return rows[0]["sessionId"]
        if time.time() >= end:
            return ""
        time.sleep(poll)
