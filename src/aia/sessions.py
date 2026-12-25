"""aia up | close | provider | check — bring a named session up, stop it cleanly, see its provider, find wrong wrappers.

  aia up <name> [--provider P] [--model M] [--dry] [--ephemeral] [-- <extra args for aia tab open>]
        a live background session is moved into a tmux tab: `claude stop`, then `tab open --resume <its conversation>`;
        a live interactive name is refused; records the provider in the recipe; a session without a role file is opened
        from its recipe (cwd, conversation id, args); --model overrides a recipe's --model; --ephemeral makes it a
        one-shot session (AIA_EPHEMERAL=1: the panel forgets it from the tree once it is not live); opens it in the tmux
        session `agents`; then checks the wrapper. An `mcode` role (the ai-most wake list entry for the name with
        `adapter = "mcode"`) opens a tmux window named after it running `mcode` in the entry's `--cwd`, resuming the
        session mapped for the role (`--model` overrides the entry's; `--provider` is for Claude only; busy check: the
        role's mcode window in the tmux session `agents`)
  aia close <name> [--yes] [--force]   an idle session, or with --force a busy one (the turn is cut): TERM claude and its
                              wrappers (a background one: claude stop), wait, remove its tmux window (no --yes: show).
                              An `mcode` role: stop its `minimax-code` window (not idle by its journal — --force anyway)
  aia provider <name>         the launcher of the recipe and whether a person set it
  aia check                   live sessions started around their wrapper (exit 1 if any)
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import time
from typing import List, Optional

from . import claude, codex, config, launch, locks, mcode, opencode, procs, providers, recipe, session, session_settings, tab, terminal

NAME_RE = re.compile(r"(?:^|\s)(?:-n|--name)[= ](\S+)")


LOCK_WAIT = 10.0   # seconds a person waits for a busy session before "busy" (exit 3)


def _say(msg: str) -> None:
    print("aia: " + msg)


def _row(name: str) -> Optional[dict]:
    rows = claude.by_name(name)
    return rows[0] if rows else None


def _launcher(name: str) -> Optional[str]:
    return (recipe.read(name) or {}).get("launcher")


def wrapper_problems(name: str, pid: int) -> List[str]:
    """Why the process of `name` does not run the way its recipe says ([] — fine, or its environment is unknown)."""
    env = procs.environ_known(pid)
    if env is None:
        return []
    bad = []
    if "CLAUDE_CODE_CHILD_SESSION" in env:
        bad.append("CLAUDE_CODE_CHILD_SESSION is set (started from inside another session)")
    launcher = _launcher(name) or (recipe.read(name) or {}).get("identity")
    if launcher and not (env.get("AIA_LAUNCHER") or env.get("AIA_IDENTITY")):
        bad.append("no AIA_LAUNCHER (the recipe requires %s) — started around the wrapper" % launcher)
    rec = recipe.read(name) or {}
    if rec.get("launcher") and rec.get("identity") and \
            os.path.basename(env.get("AIA_LAUNCHER") or "") == os.path.basename(rec["identity"]):
        # the provider wrapper that should have run under the identity leaves its own name in AIA_LAUNCHER; the identity's
        # name there means the wrapper did not run `AIA_INNER`
        bad.append("the wrapper does not run AIA_INNER (the recipe wants %s under %s, the process shows only %s)"
                   % (rec["launcher"], rec["identity"], rec["identity"]))
    return bad


def check_wrapper(name: str, timeout: float = 20) -> int:
    end = time.time() + timeout
    while True:
        row = _row(name)
        if row and row.get("pid"):
            break
        if time.time() >= end:
            _say("%s did not appear within %d s — look at the tab and `aia tab ls`" % (name, timeout))
            return 1
        time.sleep(min(1.0, max(timeout, 0.01)))
    bad = wrapper_problems(name, int(row["pid"]))
    _say("%s is up, pid %s%s" % (name, row["pid"], " — PROBLEM: " + "; ".join(bad) if bad else ", wrapper check passed"))
    return 1 if bad else 0


# up ------------------------------------------------------------------------------------------------------------------

def _take(argv: List[str]):
    """-> (positional, provider|None, dry, after `--`, model|None, ephemeral)."""
    pos, prov, dry, rest, model, ephem, i = [], None, False, [], None, False, 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            rest = argv[i + 1:]
            break
        if a in ("--provider", "--model"):
            if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
                raise ValueError("%s needs a value" % a)
            if a == "--provider":
                prov = argv[i + 1]
            else:
                model = argv[i + 1]
            i += 1
        elif a == "--dry":
            dry = True
        elif a == "--ephemeral":
            ephem = True
        else:
            pos.append(a)
        i += 1
    return pos, prov, dry, rest, model, ephem


def _recipe_claude_args(rec: dict) -> List[str]:
    """The recipe's claude args without old builder-generated `--settings` (a provider profile file, a snapshot of a
    provider's or plain claude's managed keys): thresholds and window come from the current recipe settings, while a
    hand-written `--settings` and every flag this plugin does not own stay (`launch.OWNED`)."""
    program, cwd = rec.get("launcher") or "claude", rec.get("cwd") or ""
    progs = sorted({str(v) for v in (config.load().get("providers") or {}).values() if v} | {"claude", program})
    return launch.without_derived(rec.get("args") or [], progs, cwd)


def no_role_args(name: str, extra: List[str]) -> Optional[List[str]]:
    """`aia tab open` arguments for a session without a role file: directory, conversation and claude args from its recipe."""
    rec = recipe.read(name) or {}
    cwd = rec.get("cwd")
    if not cwd:
        return None
    flags, claude_args = extra, []
    if "--" in extra:
        k = extra.index("--")
        flags, claude_args = extra[:k], extra[k + 1:]
    out = ["--cwd", cwd]
    if "--new" in flags:
        flags = [f for f in flags if f != "--new"]
    elif rec.get("session_id") and "--resume" not in flags:
        out += ["--resume", rec["session_id"]]
        # claude finds a conversation by the directory it STARTS in; the recipe's cwd is where the session was last seen
        # (it may have changed directory since) — resume from the transcript's own directory, as for a role
        there = tab.transcript_cwd(rec["session_id"])
        if there and os.path.isdir(there) and os.path.realpath(there) != os.path.realpath(cwd):
            out[1] = there
    out += flags
    tail = _recipe_claude_args(rec)
    if any(a == "--model" or a.startswith("--model=") for a in claude_args):
        # the caller's --model overrides the recipe's own one: the recipe's pair is dropped so the launch has exactly one
        tail = _without_model(tail)
    elif session_settings.model_of(name) or (rec.get("applied_model") and
                                             launch._flag_value(tail, "--model") == rec["applied_model"]):
        tail = _without_model(tail)  # the session's own model setting replaces the recipe's `--model`; the launch builder adds it
    if rec.get("agent") and not rec.get("session_id") and "--agent" not in claude_args:
        tail = ["--agent", rec["agent"]] + tail  # a conversation not started yet has no role in a transcript: the recipe's goes on the line
    tail = tail + claude_args
    return out + (["--"] + tail if tail else [])


def _without_model(args: List[str]) -> List[str]:
    """The args without any `--model <v>` / `--model=<v>` pair."""
    out, i = [], 0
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


# mcode roles (the ai-most wake list entries with adapter = "mcode") ---------------------------------------------------


def mcode_open(cfg: dict, name: str, entry: Optional[dict] = None, prov: Optional[str] = None, model: Optional[str] = None,
               dry: bool = False, extra: Optional[List[str]] = None) -> int:
    """`aia up` of an mcode role: a tmux window named `name` running the TUI, resuming the role's mapped session."""
    entry = entry if entry is not None else (mcode.role(cfg, name) or {})
    if prov is not None:
        _say("--provider is for Claude sessions: an mcode role takes its model from the wake list (--model overrides)")
        return 2
    wins = mcode.windows(cfg, name)
    if wins:
        _say("%s is already live (pid %s) — not started twice (restart: aia restart run %s)"
             % (name, wins[0].get("pid") or "?", name))
        return 1
    wd = os.path.expanduser(entry.get("cwd") or "")
    if not wd or not os.path.isdir(wd):
        _say("mcode role %r has no --cwd directory in the wake list — nothing to start it in" % name)
        return 1
    argv = mcode.launch_argv(cfg, name, entry, model or "", extra or [])
    sid = mcode.session_id(name)
    if dry:
        _say("(dry) mcode %s [tmux, %s, cwd %s]" % (" ".join(shlex.quote(a) for a in argv[1:]),
                                                    "--session " + sid if sid else "new conversation", wd))
        return 0
    try:
        err, target = mcode.open_tab(cfg, name, argv, wd)
    except tab.Fail as e:
        print("aia: %s" % e, file=sys.stderr)
        return e.code
    if err:
        _say(err)
        return 1
    print("tab %s (tmux:%s), %s" % (name, target, "--session " + sid if sid else "new conversation"))
    terr = mcode.wait_live(cfg, name, float(cfg["tab"].get("verify_timeout") or 40))
    if terr:
        _say(terr)
        return 1
    w = mcode.windows(cfg, name)
    _say("%s is up, pid %s (mcode)" % (name, w[0]["pid"] if w else "?"))
    return 0


def mcode_close(cfg: dict, name: str, yes: bool = True, force: bool = False) -> int:
    """`aia close` of an mcode role: TERM its mcode window's process, wait, take the window down."""
    wins = mcode.windows(cfg, name)
    if not wins:
        _say("%s is not live" % name)
        return 1
    st, why = mcode.status(name)
    if st != "idle" and not force:
        _say("%s is not idle (%s) — closing it would cut its turn; --force closes it anyway" % (name, why))
        return 1
    pids = ", ".join(str(w.get("pid") or "?") for w in wins)
    _say("close %s%s (mcode, %s): stop pid %s, remove the window%s; bring it back: aia up %s"
         % (name, " (busy, " + why + ")" if st != "idle" else "", "doing it" if yes else "show only", pids,
            "s" if len(wins) > 1 else "", name))
    if not yes:
        return 0
    for w in wins:
        try:
            pid = int(w.get("pid") or 0)
            if pid > 1 and pid != os.getpid():
                os.kill(pid, 15)
        except (OSError, ValueError):
            pass
    end = time.time() + float(cfg["close"].get("exit_timeout") or 30)
    while mcode.windows(cfg, name) and time.time() < end:
        time.sleep(0.2)
    for w in mcode.windows(cfg, name):                 # TERM did not stop it (or a busy turn holds it): tmux takes the window down
        terminal.get("tmux", cfg).run(["kill-window", "-t", w["wid"]])
    end = time.time() + 5
    while mcode.windows(cfg, name) and time.time() < end:
        time.sleep(0.2)
    if mcode.windows(cfg, name):
        _say("%s did not stop — the window is left alone" % name)
        return 1
    _say("%s stopped" % name)
    return 0


# codex roles (the ai-most wake list entries with adapter = "codex") --------------------------------------------------


def codex_open(cfg: dict, name: str, entry: Optional[dict] = None, prov: Optional[str] = None, model: Optional[str] = None,
               dry: bool = False, extra: Optional[List[str]] = None) -> int:
    """`aia up` of a Codex role: a tmux window named `name` running `codex`, resuming the role's mapped session."""
    entry = entry if entry is not None else (codex.role(cfg, name) or {})
    if prov is not None:
        _say("--provider is for Claude sessions: a codex role takes its model from the wake list (--model overrides)")
        return 2
    wins = codex.windows(cfg, name)
    if wins:
        _say("%s is already live (pid %s) — not started twice (restart: aia restart run %s)"
             % (name, wins[0].get("pid") or "?", name))
        return 1
    wd = os.path.expanduser(entry.get("cwd") or "")
    if not wd or not os.path.isdir(wd):
        _say("codex role %r has no -C directory in the wake list — nothing to start it in" % name)
        return 1
    argv = codex.launch_argv(cfg, name, entry, model or "", extra or [])
    sid = codex.session_id(name)
    if dry:
        _say("(dry) %s [tmux, %s, cwd %s]" % (" ".join(shlex.quote(a) for a in argv),
                                              "session " + sid if sid else "new conversation", wd))
        return 0
    try:
        err, target = codex.open_tab(cfg, name, argv, wd)
    except tab.Fail as e:
        print("aia: %s" % e, file=sys.stderr)
        return e.code
    if err:
        _say(err)
        return 1
    print("tab %s (tmux:%s), %s" % (name, target, "session " + sid if sid else "new conversation"))
    terr = codex.wait_live(cfg, name, float(cfg["tab"].get("verify_timeout") or 40))
    if terr:
        _say(terr)
        return 1
    w = codex.windows(cfg, name)
    _say("%s is up, pid %s (codex)" % (name, w[0]["pid"] if w else "?"))
    return 0


def codex_close(cfg: dict, name: str, yes: bool = True, force: bool = False) -> int:
    """`aia close` of a Codex role: TERM its codex window's process, wait, take the window down."""
    wins = codex.windows(cfg, name)
    if not wins:
        _say("%s is not live" % name)
        return 1
    st, why = codex.status(name)
    if st != "idle" and not force:
        _say("%s is not idle (%s) — closing it would cut its turn; --force closes it anyway" % (name, why))
        return 1
    pids = ", ".join(str(w.get("pid") or "?") for w in wins)
    _say("close %s%s (codex, %s): stop pid %s, remove the window%s; bring it back: aia up %s"
         % (name, " (busy, " + why + ")" if st != "idle" else "", "doing it" if yes else "show only", pids,
            "s" if len(wins) > 1 else "", name))
    if not yes:
        return 0
    for w in wins:
        try:
            pid = int(w.get("pid") or 0)
            if pid > 1 and pid != os.getpid():
                os.kill(pid, 15)
        except (OSError, ValueError):
            pass
    end = time.time() + float(cfg["close"].get("exit_timeout") or 30)
    while codex.windows(cfg, name) and time.time() < end:
        time.sleep(0.2)
    for w in codex.windows(cfg, name):
        terminal.get("tmux", cfg).run(["kill-window", "-t", w["wid"]])
    end = time.time() + 5
    while codex.windows(cfg, name) and time.time() < end:
        time.sleep(0.2)
    if codex.windows(cfg, name):
        _say("%s did not stop — the window is left alone" % name)
        return 1
    _say("%s stopped" % name)
    return 0


# opencode roles (the ai-most wake list entries with adapter = "opencode") ---------------------------------------------


def opencode_open(cfg: dict, name: str, entry: Optional[dict] = None, prov: Optional[str] = None,
                  model: Optional[str] = None, dry: bool = False, extra: Optional[List[str]] = None) -> int:
    """`aia up` of an OpenCode V2 role: a tmux window named `name` running `opencode2` in the entry's `--cwd`,
    resuming the mapped session (a role without one gets it created through the V2 service first)."""
    entry = entry if entry is not None else (opencode.role(cfg, name) or {})
    if prov is not None:
        _say("--provider is for Claude sessions: an opencode role takes its model from the wake list (--model overrides)")
        return 2
    wins = opencode.windows(cfg, name)
    if wins:
        _say("%s is already live (pid %s) — not started twice (restart: aia restart run %s)"
             % (name, wins[0].get("pid") or "?", name))
        return 1
    wd = os.path.expanduser(entry.get("cwd") or "")
    if not wd or not os.path.isdir(wd):
        _say("opencode role %r has no --cwd directory in the wake list — nothing to start it in" % name)
        return 1
    sid = opencode.session_id(name)
    want_model = model or session_settings.model_in(session_settings.opencode_of(name)) or ""
    if dry:
        argv = opencode.launch_argv(cfg, name, entry, extra or [])
        _say("(dry) %s [tmux, opencode, cwd %s]" % (" ".join(shlex.quote(a) for a in argv), wd))
        return 0
    if not sid:
        if not opencode.ensure_service(cfg):
            _say("opencode role %r has no mapped session and the V2 service did not come up — start it (`%s service start`) "
                 "and repeat" % (name, opencode.command(cfg)))
            return 1
        use_model = want_model or entry.get("model") or ""
        sid = opencode.session_create(cfg, name, wd, agent=entry.get("agent") or "", model=use_model)
        if not sid:
            _say("the V2 service refused to create the session of %r (agent %r, model %r)"
                 % (name, entry.get("agent") or "", use_model))
            return 1
        opencode.note_session(name, sid)
    elif want_model:
        if not opencode.session_set_model(cfg, sid, want_model):
            _say("could not set model %r on the session of %r through the V2 service — starting it as it is"
                 % (want_model, name))
    argv = opencode.launch_argv(cfg, name, entry, extra or [])
    try:
        err, target = opencode.open_tab(cfg, name, argv, wd)
    except tab.Fail as e:
        print("aia: %s" % e, file=sys.stderr)
        return e.code
    if err:
        _say(err)
        return 1
    print("tab %s (tmux:%s), session %s" % (name, target, sid))
    terr = opencode.wait_live(cfg, name, float(cfg["tab"].get("verify_timeout") or 40))
    if terr:
        _say(terr)
        return 1
    w = opencode.windows(cfg, name)
    _say("%s is up, pid %s (opencode)" % (name, w[0]["pid"] if w else "?"))
    return 0


def opencode_close(cfg: dict, name: str, yes: bool = True, force: bool = False) -> int:
    """`aia close` of an OpenCode role: TERM its opencode window's process, wait, take the window down."""
    wins = opencode.windows(cfg, name)
    if not wins:
        _say("%s is not live" % name)
        return 1
    st, why = opencode.status(cfg, name)
    if st != "idle" and not force:
        _say("%s is not idle (%s) — closing it would cut its turn; --force closes it anyway" % (name, why))
        return 1
    pids = ", ".join(str(w.get("pid") or "?") for w in wins)
    _say("close %s%s (opencode, %s): stop pid %s, remove the window%s; bring it back: aia up %s"
         % (name, " (busy, " + why + ")" if st != "idle" else "", "doing it" if yes else "show only", pids,
            "s" if len(wins) > 1 else "", name))
    if not yes:
        return 0
    for w in wins:
        try:
            pid = int(w.get("pid") or 0)
            if pid > 1 and pid != os.getpid():
                os.kill(pid, 15)
        except (OSError, ValueError):
            pass
    end = time.time() + float(cfg["close"].get("exit_timeout") or 30)
    while opencode.windows(cfg, name) and time.time() < end:
        time.sleep(0.2)
    for w in opencode.windows(cfg, name):
        terminal.get("tmux", cfg).run(["kill-window", "-t", w["wid"]])
    end = time.time() + 5
    while opencode.windows(cfg, name) and time.time() < end:
        time.sleep(0.2)
    if opencode.windows(cfg, name):
        _say("%s did not stop — the window is left alone" % name)
        return 1
    _say("%s stopped" % name)
    return 0


def up(argv: List[str]) -> int:
    """One start of a session at a time (`locks.session`); a held lock — exit 3 naming the holder."""
    try:
        pos = _take(argv)[0]
    except ValueError:
        return _up(argv)                                    # the usage error is told there
    if len(pos) != 1:
        return _up(argv)
    name = pos[0]
    try:
        with locks.session(name, LOCK_WAIT, "up of " + name):
            return _up(argv)
    except locks.Busy as e:
        print("aia: session %s is busy: %s" % (name, e), file=sys.stderr)
        return 3


def _up(argv: List[str]) -> int:
    try:
        pos, prov, dry, extra, model, ephem = _take(argv)
    except ValueError as e:
        print("aia up: %s" % e, file=sys.stderr)
        return 2
    cfg = config.load()
    if len(pos) != 1:
        print(__doc__.strip().split("\n\n")[0], file=sys.stderr)
        return 2
    name = pos[0]
    if prov is not None and providers.resolve(cfg, prov) is None:
        _say(providers.unknown(cfg, prov))
        return 2
    if model == "":
        _say("--model needs a value")
        return 2
    if model is not None and not tab.MODEL.match(model):
        _say("model %r: latin letters (any case), digits and . _ / ~ : @ + [ ] - , starting with a letter, digit or ~, "
             "at most 101 characters, no spaces" % model)
        return 2
    row = _row(name)
    if not row:
        h = session.role_harness(cfg, name)
        if h == "mcode":
            return mcode_open(cfg, name, mcode.role(cfg, name), prov, model, dry, extra)
        if h == "codex":
            return codex_open(cfg, name, codex.role(cfg, name), prov, model, dry, extra)
        if h == "opencode":
            return opencode_open(cfg, name, opencode.role(cfg, name), prov, model, dry, extra)
    from_bg = None
    if row:
        if row.get("kind") != "background":                 # an interactive session is already in a tab
            _say("%s is already live (pid %s) — not started twice (restart: aia restart run %s)" % (name, row.get("pid") or "?", name))
            return 1
        from_bg = row                                      # live in the background: move it into a tmux tab below
    if prov is not None:
        rc = providers.apply(cfg, name, prov, dry, _say)
        if rc:
            return rc
    if model is not None:
        extra = extra + (["--model", model] if "--" in extra else ["--", "--model", model])
    if from_bg and "--new" not in extra and "--resume" not in extra and from_bg.get("sessionId"):
        k = extra.index("--") if "--" in extra else len(extra)   # resume the conversation that runs in the background now
        extra = extra[:k] + ["--resume", from_bg["sessionId"]] + extra[k:]
    args = [name] + extra
    rec = recipe.read(name) or {}
    if tab.role_file(cfg, name) and rec.get("session_id") and not {"--new", "--resume", "--cwd"} & set(extra) \
            and tab.transcript_cwd(rec["session_id"]):
        # a role's directory comes from where aia runs (the panel runs it from its own): without this a role without
        # `workdir:` started a NEW conversation there; the recipe names the conversation, and tab open goes to its directory
        args = [name, "--resume", rec["session_id"]] + extra
    if not tab.role_file(cfg, name) and "--cwd" not in extra:
        more = no_role_args(name, extra)
        if more is None:
            _say("%r has no role file and no recipe — nothing to start it from. A role: <agent_dirs>/%s.md; or "
                 "aia tab open %s --cwd <dir>" % (name, name, name))
            return 1
        args = [name] + more
        _say("no role %r — starting from its recipe: %s" % (name, " ".join(more)))
    if ephem and "--ephemeral" not in args:               # a one-shot: rides to tab open before the `--` extras
        args = [args[0], "--ephemeral"] + args[1:]
    if dry:
        if from_bg:
            why = "" if claude.is_idle(from_bg) else " — %s, its turn is cut" % claude.busy_why(from_bg)
            _say("(dry) %s is live in the background (pid %s%s): stop it, then open a tmux tab resuming %s"
                 % (name, from_bg.get("pid") or "?", why, from_bg.get("sessionId") or "?"))
        _say("(dry) aia tab open %s [tmux, session agents]" % " ".join(args))
        return 0
    if from_bg:                                            # background → tab: stop the daemon's session, the tab resumes it
        try:
            claude.stop(from_bg)
        except (OSError, subprocess.SubprocessError) as e:
            _say("claude stop failed: %s" % e)
            return 1
        end = time.time() + float(cfg["close"].get("exit_timeout") or 30)
        while _row(name) and time.time() < end:
            time.sleep(0.2)
        if _row(name):
            _say("%s did not stop in time — no tab opened" % name)
            return 1
        _say("background %s stopped (pid %s) — opening it in a tmux tab" % (name, from_bg.get("pid") or "?"))
    if "--session" not in args:  # one tmux session for everybody; groups are panel labels
        args[1:1] = ["--session", "agents"]
    try:
        rc = tab.cmd_open(args)
    except tab.Fail as e:
        print("aia tab: %s" % e, file=sys.stderr)
        return e.code
    return rc or check_wrapper(name)


# close ---------------------------------------------------------------------------------------------------------------

def _argline(pid: int) -> str:
    return " ".join(procs.cmdline(pid))


def wrappers(leaf: int, name: str, markers: List[str]) -> List[int]:
    """Shells and wrappers above the claude process that carry this session: the tab shell with its name, a configured
    wrapper, the background pty host (nothing above it is ours). Stops at tmux."""
    out = []
    for p in procs.ancestors(leaf):
        argv = procs.cmdline(p)
        line = " ".join(argv)
        if argv and os.path.basename(argv[0]).startswith("tmux"):
            break
        m = NAME_RE.search(line)
        if "bg-pty-host" in line:
            out.append(p)
            break
        if (m and m.group(1) == name) or any(k in line for k in markers):
            out.append(p)
    return out


def tmux_windows(cfg: dict, name: str) -> List[str]:
    """Window ids with this name in any tmux session except browser views (`view-*`)."""
    ad = terminal.get("tmux", cfg)
    out = ad.run(["list-windows", "-a", "-F", "#{session_name}\t#{window_id}\t#{window_name}"]) or ""
    ids = []
    for ln in out.splitlines():
        p = ln.split("\t")
        if len(p) == 3 and not p[0].startswith("view-") and p[2] == name:
            ids.append(p[1])
    return ids


def _trim(name: str, sid: str) -> None:
    """Archive a big transcript prefix after the session's process is gone (transcript.trim; silent when small)."""
    if not sid:
        return
    from . import transcript
    arch = transcript.trim(sid, known_dead=True)
    if arch:
        _say("transcript of %s archived before its last compaction: %s" % (name, arch))


def close(argv: List[str]) -> int:
    """One close of a session at a time (`locks.session`); a held lock — exit 3 naming the holder."""
    pos = [a for a in argv if a not in ("--yes", "--force")]
    name = pos[0] if len(pos) == 1 and not pos[0].startswith("-") else ""
    if not name:
        return _close(argv)
    try:
        with locks.session(name, LOCK_WAIT, "close of " + name):
            return _close(argv)
    except locks.Busy as e:
        print("aia: session %s is busy: %s" % (name, e), file=sys.stderr)
        return 3


def _close(argv: List[str]) -> int:
    yes = "--yes" in argv
    force = "--force" in argv
    pos = [a for a in argv if a not in ("--yes", "--force")]
    if len(pos) != 1 or pos[0].startswith("-"):
        print("usage: aia close <name> [--yes] [--force]", file=sys.stderr)
        return 2
    name = pos[0]
    cfg = config.load()
    row = _row(name)
    if not row:
        h = session.live_harness(cfg, name) or session.role_harness(cfg, name)
        if h == "mcode":
            return mcode_close(cfg, name, yes, force)
        if h == "codex":
            return codex_close(cfg, name, yes, force)
        if h == "opencode":
            return opencode_close(cfg, name, yes, force)
        _say("%s is not live" % name)
        return 1
    if not claude.is_idle(row) and not force:
        _say("%s is not idle (%s) — closing it would lose a turn or a question; --force closes it anyway"
             % (name, claude.busy_why(row)))
        return 1
    sid = row.get("sessionId") or (recipe.read(name) or {}).get("session_id") or ""
    if row.get("kind") == "background":                     # a background session is stopped by the daemon, not by pid
        _say("close %s (background%s): stop it%s" % (name, ", " + claude.busy_why(row) if not claude.is_idle(row) else "",
                                                    "" if yes else " (show only)"))
        if not yes:
            return 0
        try:
            claude.stop(row)
        except (OSError, subprocess.SubprocessError) as e:
            _say("claude stop failed: %s" % e)
            return 1
        end = time.time() + float(cfg["close"].get("exit_timeout") or 30)
        while _row(name):
            if time.time() >= end:
                _say("%s did not stop in time — left alone" % name)
                return 1
            time.sleep(0.2)
        _say("%s stopped" % name)
        _trim(name, sid)
        return 0
    pid = row.get("pid")
    if not pid or not procs.is_claude(int(pid)) or procs.is_bg_daemon(int(pid)):
        _say("the process of %s (pid %s) is not a claude session of its own — not touching it" % (name, pid))
        return 1
    pid = int(pid)
    if pid in set(procs.ancestors(os.getpid())):
        _say("%s is the session that runs this command — not closing it" % name)
        return 1
    targets = [pid] + wrappers(pid, name, [str(m) for m in cfg["close"].get("wrapper_markers") or []])
    _say("close %s%s (%s): stop pid %s + wrappers %s, remove the window; bring it back: aia up %s"
         % (name, " (busy, " + claude.busy_why(row) + ")" if not claude.is_idle(row) else "",
            "doing it" if yes else "show only", pid, targets[1:] or "none", name))
    if not yes:
        return 0
    for t in targets:
        try:
            os.kill(t, 15)
        except ProcessLookupError:
            pass
    end = time.time() + float(cfg["close"].get("exit_timeout") or 30)
    while _row(name) and time.time() < end:
        time.sleep(0.2)
    if _row(name) and force:                                # a forced close of a busy turn: TERM was not enough — KILL it
        for t in targets:
            try:
                os.kill(t, 9)
            except ProcessLookupError:
                pass
        end = time.time() + 5
        while _row(name) and time.time() < end:
            time.sleep(0.2)
    if _row(name):
        _say("%s did not finish in time — the window is left alone" % name)
        return 1
    for wid in tmux_windows(cfg, name):
        terminal.get("tmux", cfg).run(["kill-window", "-t", wid])
        _say("tmux window %s removed" % wid)
    _say("%s stopped" % name)
    _trim(name, sid)
    return 0


# provider / check ----------------------------------------------------------------------------------------------------

def provider(argv: List[str]) -> int:
    if len(argv) != 1:
        print("usage: aia provider <name>", file=sys.stderr)
        return 2
    rec = recipe.read(argv[0])
    if not rec:
        _say("%s has no recipe" % argv[0])
        return 1
    who = "set by a person" if "launcher" in (rec.get("user_set") or []) else "from the role / process"
    ident = rec.get("identity")
    print("%s: launcher=%s (%s)%s" % (argv[0], rec.get("launcher") or "claude", who,
                                       ", identity=%s" % ident if ident else ""))
    return 0


def check(argv: List[str]) -> int:
    if argv:
        print("usage: aia check", file=sys.stderr)
        return 2
    bad = []
    for row in sorted(claude.live(), key=lambda r: r.get("name") or ""):
        pid, name = row.get("pid"), row.get("name")
        if not pid or not name or procs.is_bg_daemon(int(pid)):
            continue
        for why in wrapper_problems(name, int(pid)):
            bad.append((name, why))
    print("wrappers of live sessions: %d problem(s)" % len(bad))
    for n, why in bad:
        print("  %s: %s" % (n, why))
    return 1 if bad else 0
