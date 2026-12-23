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

from . import claude, config, home, launch, providers, recipe, session_settings, state, terminal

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


def role_launch(cfg: dict, role: str, name: str) -> List[str]:
    """`launch:` of the role's frontmatter — the role's own launch line instead of `tab.launch`, e.g. a wrapper that
    runs claude against another model: `launch: claude-local --wait --agent {role} -n {name}`. [] — none."""
    line = role_field(cfg, role, "launch") if role else ""
    try:
        argv = shlex.split(line)
    except ValueError:
        return []
    return [a.replace("{role}", role).replace("{name}", name) for a in argv]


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
    row = _live(name)
    if row:
        raise Fail("%s is already live (pid %s) — a second copy under one name would answer twice; stop the first one "
                   "or switch to its tab" % (name, row.get("pid") or row.get("id") or "?"))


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
    args = (role_launch(cfg, role, name) or launch_args(cfg, role, name)) if role else ["claude", "-n", name]
    rec = recipe.read(name)
    ephem = ephem or bool((rec or {}).get("ephemeral"))
    identity = None
    if args and providers.is_identity(cfg, args[0]):  # the role's launch line starts with an account wrapper
        identity, args[0] = args[0], "claude"
    if rec and "launcher" in (rec.get("user_set") or []) and args:  # the person's word on the provider beats the role's
        args[0] = rec.get("launcher") or "claude"
    if rec and ("identity" in (rec.get("user_set") or []) or identity is None):  # the person's word on the account too
        identity = rec.get("identity") or None
    if ident_arg:  # the account wrapper of this start: a discovered identity, the call's word beats the recipe's and the role's
        if ident_arg not in providers.identities(cfg):
            raise Fail("identity %r is not a discovered identity; known: %s" % (ident_arg, " ".join(providers.identities(cfg))
                                                                                or "none"), 2)
        identity = ident_arg
    if provider:  # a new session on another provider: the program of an alias (`aia up --provider` does it by the recipe)
        launcher = providers.resolve(cfg, provider)
        if launcher is None:
            raise Fail(providers.unknown(cfg, provider), 2)
        args[0] = launcher
    # a `--settings` of the role's launch line joins the merge (a second one would replace the first)
    program, (kept, own) = (args[0] if args else ""), launch.split_settings(args[1:])
    settings = session_settings.of(name)
    if session_settings.model_in(settings) or launch._flag_value(extra, "--model"):
        # the session's own model, or the call's `--model`, replaces the role's launch line's one: two `--model` would
        # make the builder take the first for the window ceiling
        kept = launch.without_model(kept)
    built = launch.build(cfg, name, program, requested_window=claude.session_setting(sid) if sid else None,
                         settings=settings,
                         extra_args=[x for v in own for x in ("--settings", v)] + (["--resume", sid] if sid else []) + list(extra),
                         have=kept, via_shell=True, cwd=wd)
    _launch_check(built)
    args = launch.compose(identity, program, kept + built.args) if program else kept + built.args
    # the tab stays after the session ends: what it ended with is visible
    # --home rides to the session as AIA_HOME_PIN; its SessionStart hook pins it (see home spec); --ephemeral — as AIA_EPHEMERAL
    command = "cd %s && %s%s%s%s; exec bash" % (shlex.quote(wd), launch.unset_prefix(identity),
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
    program = brec.get("launcher") or "claude"  # the provider of this session, not plain claude
    run_program, run_env = launch.runner(brec.get("identity") or None, program)  # an account wrapper runs it (AIA_INNER)
    cdir = providers.claude_dir_for(cfg, program)  # a provider's own config dir for its background supervisor
    if cdir:
        run_env = dict(run_env, CLAUDE_CONFIG_DIR=cdir)
    bg_args = list(cfg["tab"].get("bg_args") or [])
    # the person's own extras of the recipe go with the launch (a hand-written `--settings` among them is merged by the builder)
    from . import restart
    extras = restart.recipe_extras(cfg, brec, program, name, bool(model) or bool(session_settings.model_of(name)))
    rest, vals = launch.split_settings(extras)
    built = launch.build(cfg, name, program, bypass=True if launch.BYPASS in bg_args else None,
                         requested_window=claude.session_setting(resume) if resume else None,
                         settings=session_settings.of(name), cwd=wd,
                         extra_args=[x for v in vals for x in ("--settings", v)] + rest +
                         (["--resume", resume] if resume else []) + (["--model", model] if model else []))
    _launch_check(built)
    args = ["--bg"] + [a for a in bg_args if a != launch.BYPASS] + ["--agent", role, "-n", name] + built.args + [prompt]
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
        new = home.wait_sid_by_name(name, int(os.environ.get("AIA_SPAWN_TRIES") or 20),
                                    float(cfg["compact"].get("poll") or 3))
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
            hit = claude.by_name(n, rows) or claude.by_name(t, rows)
            r = hit[0] if hit else {}
            print("%-26s %-16s %-5s %-8s %s" % (t, "%s:%s" % (adapter.NAME, sess), "yes" if hit else "no",
                                                r.get("pid") or "-", r.get("status") or "-"))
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
