"""Named sessions in a multiplexer tab or in the background (tab spec): `aia tab open|bg|attach|ls`.

  aia tab open <role> [--new | --resume <uuid>] [--name <name>] [--provider <alias>] [--identity <wrapper>] [--session <s>] [--no-verify] [--ephemeral] [-- <claude args>…]
  aia tab open <name> --cwd <dir> …        a session without a role: `claude -n <name>` in that directory
  aia tab bg <role> [--name <name>] [--resume <uuid>] [--model <m>] [--no-verify] [--ephemeral] ["<prompt>"]
                                              background (`claude --bg`); with --resume the prompt defaults to /wake-up
                                              and the home pin moves to the new session id
  aia tab attach <name> [--session <s>]    a background session in a new tab named after it (`claude attach <name>`)
  aia tab ls                               tabs of the configured multiplexer sessions: live, pid, status

The tab command runs through `bash -ic`, so the user's shell wrappers around `claude` apply. Without --resume and
--new, `open` resumes the most recent transcript named <name> in the project of the session's directory.
`--ephemeral` exports `AIA_EPHEMERAL=1` into the session (`recipe.record` marks the recipe `ephemeral: true`; the panel
forgets such a session from the tree once it is not live — a one-shot worker). A recipe that is already ephemeral keeps
the mark on its next start.
Codes: 0 started; 1 refused (already live, did not appear, multiplexer failure); 2 usage.
"""

from __future__ import annotations

import fnmatch
import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from typing import List, Optional

from . import claude, config, home, launch, launch_plan, providers, recipe, session_settings, state, terminal

NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MODEL = session_settings.MODEL  # one rule for a `--model` value (the session setting uses it too)


class Fail(Exception):
    def __init__(self, msg: str, code: int = 1):
        super().__init__(msg)
        self.code = code


def _launch_check(built) -> None:
    """The builder's static checks: warnings to stderr, errors refuse the start."""
    for w in built.warnings:
        print("aia tab: " + w, file=sys.stderr)
    if built.errors:
        raise Fail("; ".join(built.errors))


def _log(msg: str) -> None:
    state.log("tab", msg)


# roles ---------------------------------------------------------------------------------------------------------------

role_file = launch_plan.role_file  # the role files are read in launch_plan (the launch rules need them); tab keeps the names
role_field = launch_plan.role_field
role_workdir = launch_plan.role_workdir
role_launch = launch_plan.role_launch


# sessions and transcripts --------------------------------------------------------------------------------------------

def project_dir(wd: str, config_dir: Optional[str] = None) -> str:
    """Claude Code keeps the transcripts of a directory in projects/<path with / and . as ->, in the config dir
    `config_dir` (or, with none, the projects dir — `$AIA_PROJECTS` or the main one)."""
    base = os.path.join(config_dir, "projects") if config_dir else claude.projects_dir()
    return os.path.join(base, re.sub(r"[/.]", "-", os.path.abspath(wd)))


def transcript_cwd(sid: str) -> str:
    """The directory the session ran in: the first `cwd` of its transcript ("" — no transcript or no cwd)."""
    path = claude.transcript(sid)
    for rec in claude._lines(path) if path else ():
        if isinstance(rec, dict) and rec.get("cwd"):
            return str(rec["cwd"])
    return ""


def _title(path: str) -> str:
    return claude._title_of(path)


def last_session(name: str, wd: str) -> str:
    """Full id of the most recent transcript in the project of `wd` whose session name is `name`, across every config
    dir ("" — none). `claude --resume <id>` only finds sessions of the current directory's project."""
    files = []
    for cd in ([None] if os.environ.get("AIA_PROJECTS") else claude.config_dirs()):
        files.extend(glob.glob(os.path.join(project_dir(wd, cd), "*.jsonl")))
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    for path in files:
        sid = os.path.basename(path)[:-len(".jsonl")]
        if claude.UUID.match(sid) and _title(path) == name:
            return sid
    return ""


def mux_session(cfg: dict, name: str, role: str = "", explicit: str = "") -> str:
    """--session, else the first `tab.sessions` rule matching the name, then the role, else `tab.default_session`."""
    if explicit:
        return explicit
    rules = [r for r in cfg["tab"].get("sessions") or [] if isinstance(r, (list, tuple)) and len(r) >= 2]
    for n in (name, role):
        if not n:
            continue
        for pat, sess in ((str(r[0]), str(r[1])) for r in rules):
            if sess and fnmatch.fnmatchcase(n, pat):
                return sess
    return cfg["tab"].get("default_session") or "agents"


def pick_adapter(cfg: dict):
    name = terminal.detect(dict(os.environ), cfg["terminal"].get("adapter", ""), os.getpid())
    if not name:
        for cand in ("tmux",):
            if shutil.which(terminal.get(cand, cfg).bin):
                name = cand
                break
    if not name:
        raise Fail("no terminal multiplexer (tmux) — run the session in the background: aia tab bg …", 2)
    return terminal.get(name, cfg)


def _live(name: str) -> Optional[dict]:
    rows = claude.by_name(name)
    return rows[0] if rows else None


def refuse_live(name: str) -> None:
    rows = claude.by_name(name, include_superseded=True)
    row = next((r for r in rows if not r.get("superseded_in")), None)
    if row:
        raise Fail("%s is already live (pid %s) — a second copy under one name would answer twice; stop the first one "
                   "or switch to its tab" % (name, row.get("pid") or row.get("id") or "?"))
    old = next((r for r in rows if r.get("superseded_in")), None)
    if old:
        raise Fail("%s was continued in %s — its old process (pid %s) is still live; close it first"
                   % (name, old.get("superseded_in"), old.get("pid") or "?"))


def verify(cfg: dict, name: str) -> dict:
    timeout = float(cfg["tab"].get("verify_timeout") or 40)
    end = time.time() + timeout
    while True:
        row = _live(name)
        if row:
            print("ok: %s — pid %s" % (name, row.get("pid") or "?"))
            return row
        if time.time() >= end:
            raise Fail("%s did not appear in claude agents within %d s — look at the tab (folder trust prompt? launch "
                       "error?)" % (name, timeout))
        time.sleep(min(1.0, timeout))


def _check_name(name: str) -> None:
    if not NAME.match(name or ""):
        raise Fail("name %r: lowercase latin letters, digits and dashes, starting with a letter or digit" % name, 2)


def _check_uuid(sid: str) -> None:
    if not claude.UUID.match(sid or ""):
        raise Fail("--resume takes a full session id (uuid) only — a short id is not found by claude --resume", 2)


def _need(argv: List[str], i: int, flag: str) -> str:
    if i + 1 >= len(argv) or not argv[i + 1]:
        raise Fail("%s needs a value" % flag, 2)
    return argv[i + 1]


def _home_note(home_dir: str) -> str:
    return (", --home " + home_dir) if home_dir else ""


# open ----------------------------------------------------------------------------------------------------------------

def launch_args(cfg: dict, role: str, name: str) -> List[str]:
    return [str(a).replace("{role}", role).replace("{name}", name) for a in cfg["tab"].get("launch") or []]


def cmd_open(argv: List[str]) -> int:
    cfg = config.load()
    first = name = sid = sess = cwd = home_dir = provider = ident_arg = ""
    mode, verify_on, ephem, extra = "auto", True, False, []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--new":
            mode = "new"
        elif a == "--resume":
            mode, sid = "resume", _need(argv, i, a)
            i += 1
        elif a == "--home":
            home_dir = os.path.abspath(os.path.expanduser(_need(argv, i, a)))
            i += 1
        elif a == "--name":
            name = _need(argv, i, a)
            i += 1
        elif a == "--session":
            sess = _need(argv, i, a)
            i += 1
        elif a == "--cwd":
            cwd = _need(argv, i, a)
            i += 1
        elif a == "--provider":
            provider = _need(argv, i, a)
            i += 1
        elif a == "--identity":
            ident_arg = _need(argv, i, a)
            i += 1
        elif a == "--no-verify":
            verify_on = False
        elif a == "--ephemeral":
            ephem = True
        elif a == "--":
            extra = argv[i + 1:]
            break
        elif a.startswith("-"):
            raise Fail("unknown flag %s" % a, 2)
        elif not first:
            first = a
        else:
            raise Fail("extra argument %s" % a, 2)
        i += 1
    if not first:
        raise Fail("usage: aia tab open <role> [--new | --resume <uuid>] [--name <name>] [--home <dir>] "
                   "[-- <claude args>]", 2)
    if home_dir:
        try:
            os.makedirs(home_dir, exist_ok=True)
        except OSError as e:
            raise Fail("--home %s: %s" % (home_dir, e.strerror or e), 2)
    if cwd:
        if name:
            raise Fail("--name is for a copy of a role; a session without a role is named by the first argument", 2)
        wd = os.path.abspath(os.path.expanduser(cwd))
        if not os.path.isdir(wd):
            raise Fail("no directory %s" % cwd, 2)
        role, name = "", first
    else:
        role = first
        if not role_file(cfg, role):
            raise Fail("no role %r (%s); a session without a role: --cwd <dir>" % (
                role, ", ".join(cfg["tab"].get("agent_dirs") or [])), 2)
        wd = role_workdir(cfg, role)
        name = name or role
    _check_name(name)
    if mode == "resume":
        _check_uuid(sid)
        if not cwd:  # `claude --resume` finds a session only from its own directory
            there = transcript_cwd(sid)
            if there and os.path.isdir(there) and os.path.abspath(there) != os.path.abspath(wd):
                print("aia tab: %s was a session of %s — opening it there, not in %s" % (sid, there, wd),
                      file=sys.stderr)
                wd = there
    adapter = pick_adapter(cfg)
    target = mux_session(cfg, name, role, sess)
    refuse_live(name)
    if mode == "auto":
        sid = last_session(name, wd)
        if not sid and role and not cwd:
            # a role's recipe names its conversation: a role without `workdir:` would look in this checkout instead
            # of where the session really runs (the same rule as `aia up`)
            rid = (recipe.read(name) or {}).get("session_id") or ""
            there = transcript_cwd(rid) if rid and claude.UUID.match(rid) and claude.transcript(rid) else ""
            if there and os.path.isdir(there):
                sid = rid
                if os.path.abspath(there) != os.path.abspath(wd):
                    print("aia tab: %s was a session of %s — opening it there, not in %s" % (rid, there, wd),
                          file=sys.stderr)
                    wd = there
    if sid:  # a return to an existing conversation: the old process is gone (refuse_live above) — archive a big prefix
        from . import transcript
        arch = transcript.trim(sid, known_dead=True)
        if arch:
            print("aia tab: archived the prefix of %s before the last compaction: %s" % (sid, arch), file=sys.stderr)
    rec = recipe.read(name)
    gone = launch_plan.provider_gone(cfg, rec)
    if gone:
        raise Fail(launch_plan.provider_gone_text(rec, gone))
    ephem = ephem or bool((rec or {}).get("ephemeral"))
    default = launch_args(cfg, role, name) if role else []
    if role and not default:  # no template at all: the built-in default line
        default = ["claude", "--agent", role, "-n", name]
    if role:
        program = default[0] if default else "claude"
        flags = role_launch(cfg, role, name) + default[1:]  # the role's own flags first, then the default ones
    else:
        program, flags = "claude", ["-n", name]
    if rec and rec.get("launcher"):  # the session's own config — its recipe — names the program
        program = rec["launcher"]
    identity = None
    if providers.is_identity(cfg, program):  # the session's provider is an account wrapper
        identity, program = program, "claude"
    if rec and ("identity" in (rec.get("user_set") or []) or identity is None):  # the person's word on the account too
        identity = rec.get("identity") or None
    if ident_arg:  # the account wrapper of this start: a discovered identity, the call's word beats the recipe's
        if ident_arg not in providers.identities(cfg):
            raise Fail("identity %r is not a discovered identity; known: %s" % (ident_arg, " ".join(providers.identities(cfg))
                                                                                or "none"), 2)
        identity = ident_arg
    if provider:  # a new session on another provider: the program of an alias (`aia up --provider` does it by the recipe)
        launcher = providers.resolve(cfg, provider)
        if launcher is None:
            raise Fail(providers.unknown(cfg, provider), 2)
        program = launcher
    args = [program] + flags

    from . import session_move
    try:  # desired provider vs where the session's files actually are — reconciled here, at the start
        session_move.reconcile(cfg, name, args[0] if args else "claude", False,
                               lambda m: print("aia tab: " + m, file=sys.stderr), sid=sid, cwd=wd)
    except session_move.MoveError as e:
        raise Fail("%s: %s" % (name, e))
    plan = launch_plan.open_plan(cfg, name, args, identity, wd=wd, sid=sid, extra=extra)
    _launch_check(plan.built)
    args = plan.argv
    # the tab stays after the session ends: what it ended with is visible
    # --home rides to the session as AIA_HOME_PIN; its SessionStart hook pins it (see home spec); --ephemeral — as AIA_EPHEMERAL
    command = "cd %s && %s%s%s%s%s; exec bash" % (shlex.quote(wd), launch.unset_prefix(identity),
                                              launch.no_bg_prefix(cfg, name),
                                              "AIA_EPHEMERAL=1 " if ephem else "",
                                              ("AIA_HOME_PIN=%s " % shlex.quote(home_dir)) if home_dir else "",
                                              launch.shell_join(args))
    err = adapter.open_tab(target, name, wd, command)
    if err:
        raise Fail(err)
    _log("open %s in %s:%s, %s%s" % (name, adapter.NAME, target, "--resume " + sid if sid else "--new",
                                     _home_note(home_dir)))
    print("tab %s (%s:%s), %s%s" % (name, adapter.NAME, target, "--resume " + sid if sid else "--new",
                                    _home_note(home_dir)))
    if verify_on:
        verify(cfg, name)
    return 0


# attach --------------------------------------------------------------------------------------------------------------

def cmd_attach(argv: List[str]) -> int:
    cfg = config.load()
    name = sess = ""
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--session":
            sess = _need(argv, i, a)
            i += 1
        elif a.startswith("-"):
            raise Fail("unknown flag %s" % a, 2)
        elif not name:
            name = a
        else:
            raise Fail("extra argument %s" % a, 2)
        i += 1
    if not name:
        raise Fail("usage: aia tab attach <name of a background session>", 2)
    row = _live(name)
    if not row:
        raise Fail("no live session %r — start it: aia tab bg <role> --name %s [--resume <uuid>]" % (name, name))
    if row.get("kind") != "background":
        raise Fail("%r is not a background session (it has its own tab) — attach is not needed" % name)
    adapter = pick_adapter(cfg)
    target = mux_session(cfg, name, "", sess)
    err = adapter.ensure(target)
    if err:
        raise Fail(err)
    if any(terminal.tab_names(t, name) for t in adapter.tabs(target)):
        raise Fail("tab %r already exists in %s:%s — switch to it; close it and repeat if it holds another session"
                   % (name, adapter.NAME, target))
    wd = row.get("cwd") or ""
    if not os.path.isdir(wd):
        wd = cfg["_root"]
    err = adapter.open_tab(target, name, wd, "claude attach %s; exec bash" % shlex.quote(name))
    if err:
        raise Fail(err)
    print("tab %s (%s:%s): claude attach %s" % (name, adapter.NAME, target, name))
    return 0


# bg ------------------------------------------------------------------------------------------------------------------

def _root_of(wd: str) -> str:
    """Project root of a directory (its git top level), ignoring $CLAUDE_PROJECT_DIR of the caller."""
    try:
        top = subprocess.run(["git", "-C", wd, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        top = ""
    return top or wd


def cmd_bg(argv: List[str]) -> int:
    cfg = config.load()
    role = name = prompt = resume = model = home_dir = ""
    verify_on, ephem = True, False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--name", "--resume", "--model", "--home"):
            v = _need(argv, i, a)
            if a == "--name":
                name = v
            elif a == "--resume":
                resume = v
            elif a == "--home":
                home_dir = os.path.abspath(os.path.expanduser(v))
            else:
                model = v
            i += 1
        elif a == "--no-verify":
            verify_on = False
        elif a == "--ephemeral":
            ephem = True
        elif a.startswith("-"):
            raise Fail("unknown flag %s" % a, 2)
        elif not role:
            role = a
        elif not prompt:
            prompt = a
        else:
            raise Fail("extra argument %s" % a, 2)
        i += 1
    if resume and not prompt:
        prompt = "/wake-up"
    # --resume with only a name (a restore knows name and id): the role is the name, or the name without "-<N>"
    if resume and not role and name:
        role = name if role_file(cfg, name) else re.sub(r"-[0-9]+$", "", name)
    if not role or not prompt:
        raise Fail('usage: aia tab bg <role> [--name <name>] [--resume <uuid>] [--model <m>] [--home <dir>] '
                   '"<prompt>"', 2)
    if home_dir:
        try:
            os.makedirs(home_dir, exist_ok=True)
        except OSError as e:
            raise Fail("--home %s: %s" % (home_dir, e.strerror or e), 2)
    if resume:
        _check_uuid(resume)
    if not role_file(cfg, role):
        raise Fail("no role %r" % role, 2)
    name = name or role
    _check_name(name)
    if model and not MODEL.match(model):
        raise Fail("model %r: latin letters (any case), digits and . _ / ~ : @ + [ ] - , starting with a letter, "
                   "digit or ~, at most 101 characters, no spaces" % model, 2)
    refuse_live(name)
    wd = role_workdir(cfg, role)
    brec = recipe.read(name) or {}
    ephem = ephem or bool(brec.get("ephemeral"))
    # the provider of this session (not plain claude); the role file names the `--agent`, the recipe's extras go along
    try:
        first = launch_plan.declared_program(cfg, brec)
    except launch_plan.Refused as e:
        raise Fail(str(e), 2)
    from . import session_move
    try:  # desired provider vs where the session's files actually are — reconciled here, at the start
        session_move.reconcile(cfg, name, first, False, lambda m: print("aia tab: " + m, file=sys.stderr),
                               sid=resume or (brec.get("session_id") or ""), cwd=wd)
    except session_move.MoveError as e:
        raise Fail("%s: %s" % (name, e))
    plan = launch_plan.bg_plan(cfg, name, brec, program=first, identity=brec.get("identity") or None,
                               cwd=wd, prompt=prompt, agent=role, resume=resume, model=model)
    _launch_check(plan.built)
    args, run_program, run_env = plan.argv, plan.program, plan.env_add
    try:
        # --home rides to the session as AIA_HOME_PIN; its SessionStart hook pins it (see home spec); --ephemeral — as AIA_EPHEMERAL
        benv = dict(run_env, **({"AIA_HOME_PIN": home_dir} if home_dir else {}), **({"AIA_EPHEMERAL": "1"} if ephem else {}))
        p = claude.run(args, timeout=60, cwd=wd, program=run_program, env_drop=(cfg.get("restart") or {}).get("env_drop") or [],
                       env_add=benv or None)
    except (OSError, subprocess.SubprocessError) as e:
        raise Fail("claude --bg failed: %s" % e)
    if p.returncode != 0:
        raise Fail("claude --bg failed (code %d): %s" % (p.returncode, (p.stderr or p.stdout or "").strip()[:300]))
    _log("bg %s (role %s)%s%s" % (name, role, " --resume " + resume if resume else "", _home_note(home_dir)))
    print("background %s (role %s)%s%s" % (name, role, ", --resume " + resume if resume else "",
                                           _home_note(home_dir)))
    if resume:
        # a resumed background session gets a NEW id (a copy of the history) — the home pin follows it
        new = launch_plan.wait_sid(name, tries=int(os.environ.get("AIA_SPAWN_TRIES") or 20),
                                   poll=float(cfg["compact"].get("poll") or 3))
        if not new:
            _log("bg %s: no session with this name after --resume %s" % (name, resume))
            raise Fail("after --resume there is no session %r — the home pin was not moved" % name)
        moved = home.rebind(config.load(_root_of(wd)), resume, new)
        _log("bg %s: id %s → %s%s" % (name, resume, new, ", pin: " + moved if moved else ""))
        print("%s: id %s → %s%s" % (name, resume, new, ", pin: " + moved if moved else ""))
        return 0
    if verify_on:
        verify(cfg, name)
    return 0


# ls ------------------------------------------------------------------------------------------------------------------

def cmd_ls(argv: List[str]) -> int:
    cfg = config.load()
    adapter = pick_adapter(cfg)
    rows = claude.agents()
    sessions = [cfg["tab"].get("default_session") or "agents"]
    for r in cfg["tab"].get("sessions") or []:
        if isinstance(r, (list, tuple)) and len(r) >= 2 and str(r[1]) not in sessions:
            sessions.append(str(r[1]))
    live_mux = adapter.live_sessions()
    print("%-26s %-16s %-5s %-8s %s" % ("tab", "session", "live", "pid", "status"))
    for sess in sessions:
        if sess not in live_mux:
            continue
        for t in adapter.tabs(sess):
            n = t.split(" ", 1)[-1]
            hits = claude.by_name(n, rows, include_superseded=True) or claude.by_name(
                t, rows, include_superseded=True)
            # a tab holds an interactive session; when old (superseded) and new (background) share the name, the
            # row in the tab is the interactive one
            tabbed = [r for r in hits if r.get("kind") != "background"]
            r = (tabbed or hits)[0] if hits else {}
            st = ("superseded → %s" % r["superseded_in"]) if r.get("superseded_in") else (r.get("status") or "-")
            print("%-26s %-16s %-5s %-8s %s" % (t, "%s:%s" % (adapter.NAME, sess), "yes" if hits else "no",
                                                r.get("pid") or "-", st))
    return 0


def main(argv: list) -> int:
    cmds = {"open": cmd_open, "bg": cmd_bg, "attach": cmd_attach, "ls": cmd_ls}
    if not argv or argv[0] not in cmds:
        print(__doc__.strip(), file=sys.stderr if argv else sys.stdout)
        return 2
    try:
        return cmds[argv[0]](argv[1:])
    except Fail as e:
        print("aia tab: %s" % e, file=sys.stderr)
        return e.code
