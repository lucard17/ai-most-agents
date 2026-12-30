"""aia up | close | provider | check — bring a named session up, stop it cleanly, see its provider, find wrong wrappers.

  aia up <name> [--provider P] [--model M] [--dry] [--ephemeral] [--cwd DIR] [--home DIR]
         [--dangerously-skip-permissions] [--wake [--relaunch on|warn|off]] [--task TEXT | --task-file FILE]
         [-- <extra args for aia tab open>]
        a live background session is moved into a tmux tab: `claude stop`, then `tab open --resume <its conversation>`;
        a live interactive name is refused; records the provider in the recipe; a session without a role file is opened
        from its recipe (cwd, conversation id, args); --cwd DIR starts a session without a role file in DIR (refused for
        a role) and --home DIR pins its work home; --model overrides a recipe's --model; --ephemeral makes it a one-shot
        session (AIA_EPHEMERAL=1: the panel forgets it from the tree once it is not live); --dangerously-skip-permissions
        adds the flag to the claude line unless it is already there; --wake records the name in the ai-most wake list
        (`aimost wake add <name> [--relaunch …]`, an existing entry is left alone) and --task/--task-file puts a task
        into its ai-most inbox, both after the session is up; opens it in the tmux session `agents`; then checks the
        wrapper. An `mcode` role (the ai-most wake list entry for the name with `adapter = "mcode"`) opens a tmux window
        named after it running `mcode` in the entry's `--cwd`, resuming the session mapped for the role (`--model`
        overrides the entry's; `--provider` is for Claude only; busy check: the role's mcode window in the tmux session
        `agents`)
  aia close <name> [--yes] [--force]   an idle session, or with --force a busy one (the turn is cut): TERM claude and its
                              wrappers (a background one: claude stop), wait, remove its tmux window (no --yes: show).
                              An `mcode` role: stop its `minimax-code` window (not idle by its journal — --force anyway)
  aia provider <name>         the launcher of the recipe and whether a person set it
  aia check                   live sessions started around their wrapper (exit 1 if any)
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from typing import List, Optional

from . import deliver, claude, config, harness, launch, locks, procs, providers, recipe, session_settings, tab, terminal, wakelist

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
    """-> (positional, after `--`, options dict)."""
    o = {"provider": None, "model": None, "dry": False, "ephemeral": False, "cwd": None, "home": None,
         "skip_perms": False, "wake": False, "relaunch": None, "task": None, "task_file": None}
    pos, rest, i = [], [], 0
    values = {"--provider": "provider", "--model": "model", "--cwd": "cwd", "--home": "home",
              "--relaunch": "relaunch", "--task": "task", "--task-file": "task_file"}
    while i < len(argv):
        a = argv[i]
        if a == "--":
            rest = argv[i + 1:]
            break
        if a in values:
            if i + 1 >= len(argv) or argv[i + 1].startswith("--"):
                raise ValueError("%s needs a value" % a)
            o[values[a]] = argv[i + 1]
            i += 1
        elif a == "--dry":
            o["dry"] = True
        elif a == "--ephemeral":
            o["ephemeral"] = True
        elif a == "--dangerously-skip-permissions":
            o["skip_perms"] = True
        elif a == "--wake":
            o["wake"] = True
        else:
            pos.append(a)
        i += 1
    if o["task"] is not None and o["task_file"] is not None:
        raise ValueError("--task and --task-file are one or the other")
    if o["relaunch"] is not None:
        if o["relaunch"] not in ("on", "warn", "off"):
            raise ValueError("--relaunch on|warn|off (not %r)" % o["relaunch"])
        o["wake"] = True
    return pos, rest, o


def _recipe_claude_args(rec: dict) -> List[str]:
    """The recipe's claude args without old builder-generated `--settings` (a provider profile file, a snapshot of a
    provider's or plain claude's managed keys): thresholds and window come from the current recipe settings, while a
    hand-written `--settings` and every flag this plugin does not own stay (`launch.OWNED`)."""
    program, cwd = rec.get("launcher") or "claude", rec.get("cwd") or ""
    progs = sorted({str(v) for v in (config.load().get("providers") or {}).values() if v} | {"claude", program})
    return launch.without_derived(rec.get("args") or [], progs, cwd)


def no_role_args(name: str, extra: List[str], cwd: Optional[str] = None) -> Optional[List[str]]:
    """`aia tab open` arguments for a session without a role file: directory, conversation and claude args from its
    recipe. `cwd` — the directory the call names instead of the recipe's (`aia up --cwd`): the start is there and the
    recipe's conversation is not resumed by force (tab open resumes `<name>` in that directory if it has one)."""
    rec = recipe.read(name) or {}
    base = os.path.abspath(os.path.expanduser(cwd)) if cwd else rec.get("cwd")
    if not base:
        return None
    flags, claude_args = extra, []
    if "--" in extra:
        k = extra.index("--")
        flags, claude_args = extra[:k], extra[k + 1:]
    out = ["--cwd", base]
    if "--new" in flags:
        flags = [f for f in flags if f != "--new"]
    elif not cwd and rec.get("session_id") and "--resume" not in flags:
        out += ["--resume", rec["session_id"]]
        # claude finds a conversation by the directory it STARTS in; the recipe's cwd is where the session was last seen
        # (it may have changed directory since) — resume from the transcript's own directory, as for a role
        there = tab.transcript_cwd(rec["session_id"])
        if there and os.path.isdir(there) and os.path.realpath(there) != os.path.realpath(base):
            out[1] = there
    out += flags
    tail = _recipe_claude_args(rec) if rec else []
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


# roles of the other harnesses (mcode, codex, opencode: the ai-most wake list entries with that adapter) ---------------
# One implementation over the harness table (`harness.py`): what differs per harness is a method or an attribute there.
# `Harness.up` / `.close` call `open_role` / `close_role`.

def open_role(cfg: dict, h, name: str, entry: Optional[dict] = None, prov: Optional[str] = None,
              model: Optional[str] = None, dry: bool = False, extra: Optional[List[str]] = None) -> int:
    """`aia up` of a role of harness `h`: a tmux window named `name` running its TUI in the entry's directory, resuming
    the role's mapped session."""
    entry = entry if entry is not None else (h.role(cfg, name) or {})
    if prov is not None:
        _say("--provider is for Claude sessions: %s role takes its model from the wake list (--model overrides)"
             % h.article_name)
        return 2
    wins = h.windows(cfg, name)
    if wins:
        _say("%s is already live (pid %s) — not started twice (restart: aia restart run %s)"
             % (name, wins[0].get("pid") or "?", name))
        return 1
    wd = os.path.expanduser(entry.get("cwd") or "")
    if not wd or not os.path.isdir(wd):
        _say("%s role %r has no %s directory in the wake list — nothing to start it in"
             % (h.name, name, h.cwd_flag))
        return 1
    prep = h.up_prepare(cfg, name, entry, model, extra, dry, wd)
    if isinstance(prep, int):
        return prep
    argv, dry_text, note = prep
    if dry:
        _say(dry_text)
        return 0
    try:
        err, target = h.open_tab(cfg, name, argv, wd)
    except tab.Fail as e:
        print("aia: %s" % e, file=sys.stderr)
        return e.code
    if err:
        _say(err)
        return 1
    print("tab %s (tmux:%s), %s" % (name, target, note))
    terr = h.wait_live(cfg, name, float(cfg["tab"].get("verify_timeout") or 40))
    if terr:
        _say(terr)
        return 1
    w = h.windows(cfg, name)
    _say("%s is up, pid %s (%s)" % (name, w[0]["pid"] if w else "?", h.name))
    return 0


def close_role(cfg: dict, h, name: str, yes: bool = True, force: bool = False) -> int:
    """`aia close` of a role of harness `h`: TERM its window's process, wait, take the window down."""
    wins = h.windows(cfg, name)
    if not wins:
        _say("%s is not live" % name)
        return 1
    st, why = h.status(cfg, name)
    if st != "idle" and not force:
        _say("%s is not idle (%s) — closing it would cut its turn; --force closes it anyway" % (name, why))
        return 1
    pids = ", ".join(str(w.get("pid") or "?") for w in wins)
    _say("close %s%s (%s, %s): stop pid %s, remove the window%s; bring it back: aia up %s"
         % (name, " (busy, " + why + ")" if st != "idle" else "", h.name, "doing it" if yes else "show only", pids,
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
    while h.windows(cfg, name) and time.time() < end:
        time.sleep(0.2)
    for w in h.windows(cfg, name):                     # TERM did not stop it (or a busy turn holds it): tmux takes the window down
        terminal.get("tmux", cfg).run(["kill-window", "-t", w["wid"]])
    end = time.time() + 5
    while h.windows(cfg, name) and time.time() < end:
        time.sleep(0.2)
    if h.windows(cfg, name):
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


def _claude_tail(extra: List[str]) -> List[str]:
    """The claude arguments of `aia tab open` extras (after `--`)."""
    return extra[extra.index("--") + 1:] if "--" in extra else []


def _with_flag(extra: List[str], flag: str, val: str) -> List[str]:
    """`extra` with `flag val` among the tab open flags (before `--`)."""
    k = extra.index("--") if "--" in extra else len(extra)
    return extra[:k] + [flag, val] + extra[k:]


def _with_claude(extra: List[str], args: List[str]) -> List[str]:
    """`extra` with `args` appended to the claude arguments after `--`."""
    if not args:
        return extra
    return extra + args if "--" in extra else extra + ["--"] + args


def _record_wake(cfg: dict, name: str, relaunch: Optional[str]) -> int:
    """`--wake`: put `name` into the ai-most wake list unless it is there already (an existing entry is never touched)."""
    have = wakelist.by_name(cfg).get(name)
    if have is not None:
        _say("%s is already in the wake list (adapter %s, relaunch %s) — not changed"
             % (name, have.adapter or "claude", have.relaunch or "warn"))
        return 0
    if not deliver.aimost():
        _say("no ai-most bridge — %s is not added to the wake list" % name)
        return 1
    if deliver.wake_add(name, relaunch or ""):
        _say("wake list: %s added (relaunch %s)" % (name, relaunch or "warn"))
        return 0
    _say("aimost wake add %s failed — the session is up, not in the wake list" % name)
    return 1


def _deliver_task(name: str, text: str) -> int:
    """`--task`/`--task-file`: put the task into the session's ai-most inbox."""
    sender = os.environ.get("AIMOST_ROLE") or "aia"
    if not deliver.aimost():
        _say("no ai-most bridge — the task is not delivered to %s" % name)
        return 1
    if deliver.inbox_put(name, text, sender=sender):
        _say("task delivered to %s's inbox (from %s)" % (name, sender))
        return 0
    _say("could not deliver the task to %s's inbox — the session is up" % name)
    return 1


def _dry_post(cfg: dict, name: str, wake: bool, relaunch: Optional[str], task: Optional[str]) -> None:
    """`--dry`: the wake/task part of the plan."""
    if wake:
        have = wakelist.by_name(cfg).get(name)
        if have is not None:
            _say("(dry) %s is already in the wake list (adapter %s, relaunch %s) — not changed"
                 % (name, have.adapter or "claude", have.relaunch or "warn"))
        else:
            _say("(dry) add %s to the ai-most wake list%s" % (name, " (relaunch %s)" % relaunch if relaunch else ""))
    if task is not None:
        _say("(dry) deliver the task to %s's inbox (%d characters)" % (name, len(task)))


def _up(argv: List[str]) -> int:
    try:
        pos, extra, o = _take(argv)
    except ValueError as e:
        print("aia up: %s" % e, file=sys.stderr)
        return 2
    cfg = config.load()
    if len(pos) != 1:
        print(__doc__.strip().split("\n\n")[0], file=sys.stderr)
        return 2
    name = pos[0]
    prov, model, dry, ephem = o["provider"], o["model"], o["dry"], o["ephemeral"]
    cwd, home_dir, skip_perms = o["cwd"], o["home"], o["skip_perms"]
    wake, relaunch, task = o["wake"], o["relaunch"], o["task"]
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
    if o["task_file"] is not None:
        try:
            with open(os.path.expanduser(o["task_file"]), encoding="utf-8") as f:
                task = f.read().strip()
        except OSError as e:
            _say("--task-file %s: %s" % (o["task_file"], e.strerror or e))
            return 2
        if not task:
            _say("--task-file %s is empty" % o["task_file"])
            return 2
    elif task is not None:
        task = task.strip()
        if not task:
            _say("--task is empty")
            return 2
    if cwd is not None:
        if tab.role_file(cfg, name):
            _say("--cwd is for a session without a role file: %s is a role (%s)" % (name, tab.role_file(cfg, name)))
            return 2
        cwd = os.path.abspath(os.path.expanduser(cwd))
        if not os.path.isdir(cwd):
            _say("no directory %s" % cwd)
            return 2
    if home_dir is not None:
        home_dir = os.path.abspath(os.path.expanduser(home_dir))
    row = _row(name)
    if not row:
        h = harness.get(harness.role(cfg, name) or "claude")   # nothing live as Claude: the wake-list role decides
        if h.name != "claude":
            bad = [f for f, v in (("--cwd", o["cwd"]), ("--home", o["home"]),
                                  ("--dangerously-skip-permissions", skip_perms)) if v]
            if bad:
                _say("%s: for Claude sessions only (%s is a %s role)" % (", ".join(bad), name, h.name))
                return 2
            rc = h.up(cfg, name, h.role(cfg, name), prov, model, dry, extra)
            if dry:
                if not rc:
                    _dry_post(cfg, name, wake, relaunch, task)
                return rc
            if rc:
                return rc
            if wake:
                rc = _record_wake(cfg, name, relaunch) or rc
            if task is not None:
                rc = _deliver_task(name, task) or rc
            return rc
    from_bg = None
    if row:
        if row.get("kind") != "background":                 # an interactive session is already in a tab
            _say("%s is already live (pid %s) — not started twice (restart: aia restart run %s)" % (name, row.get("pid") or "?", name))
            return 1
        from_bg = row                                      # live in the background: move it into a tmux tab below
    rec = recipe.read(name)
    if prov is not None:
        if rec:
            rc = providers.apply(cfg, name, prov, dry, _say)
            if rc:
                return rc
        else:  # no recipe yet: the provider is this start's own word — tab open puts it on the line
            launcher = providers.resolve(cfg, prov)
            if providers.is_identity(cfg, launcher):
                _say("provider %r is the identity wrapper %s (it carries an account): choose it as the identity, not as a "
                     "provider" % (prov, os.path.basename(launcher)))
                return 1
            extra = _with_flag(extra, "--provider", prov)
    if home_dir:
        extra = _with_flag(extra, "--home", home_dir)
    if model is not None:
        extra = _with_claude(extra, ["--model", model])
    if skip_perms and launch.BYPASS not in _claude_tail(extra):
        have: List[str] = []
        if tab.role_file(cfg, name):
            try:
                have = tab.role_launch(cfg, name, name) or []
            except Exception:
                have = []
        elif rec:
            have = _recipe_claude_args(rec)
        if launch.BYPASS not in have:
            extra = _with_claude(extra, [launch.BYPASS])
    if from_bg and "--new" not in extra and "--resume" not in extra and from_bg.get("sessionId"):
        k = extra.index("--") if "--" in extra else len(extra)   # resume the conversation that runs in the background now
        extra = extra[:k] + ["--resume", from_bg["sessionId"]] + extra[k:]
    args = [name] + extra
    rec = rec or {}
    is_role = bool(tab.role_file(cfg, name))
    if is_role and rec.get("session_id") and not {"--new", "--resume", "--cwd"} & set(extra) \
            and tab.transcript_cwd(rec["session_id"]):
        # a role's directory comes from where aia runs (the panel runs it from its own): without this a role without
        # `workdir:` started a NEW conversation there; the recipe names the conversation, and tab open goes to its directory
        args = [name, "--resume", rec["session_id"]] + extra
    if not is_role and "--cwd" not in extra:
        more = no_role_args(name, extra, cwd=cwd)
        if more is None:
            _say("%r has no role file and no recipe — nothing to start it from. A role: <agent_dirs>/%s.md; or "
                 "aia up %s --cwd <dir>" % (name, name, name))
            return 1
        args = [name] + more
        _say("no role %r — starting from %s: %s" % (name, "--cwd" if cwd else "its recipe", " ".join(more)))
    if ephem and "--ephemeral" not in args:               # a one-shot: rides to tab open before the `--` extras
        args = [args[0], "--ephemeral"] + args[1:]
    if dry:
        if from_bg:
            why = "" if claude.is_idle(from_bg) else " — %s, its turn is cut" % claude.busy_why(from_bg)
            _say("(dry) %s is live in the background (pid %s%s): stop it, then open a tmux tab resuming %s"
                 % (name, from_bg.get("pid") or "?", why, from_bg.get("sessionId") or "?"))
        _say("(dry) aia tab open %s [tmux, session agents]" % " ".join(args))
        _dry_post(cfg, name, wake, relaunch, task)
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
    if rc:
        return rc
    up_rc = check_wrapper(name)
    if wake or task is not None:
        if not _row(name):
            _say("the session did not come up — the wake/task is not recorded")
            return up_rc or 1
        post_rc = 0
        if wake:
            post_rc = _record_wake(cfg, name, relaunch) or post_rc
        if task is not None:
            post_rc = _deliver_task(name, task) or post_rc
        return up_rc or post_rc
    return up_rc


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
        h = harness.of(cfg, name)
        if h.name != "claude":
            return h.close(cfg, name, yes, force)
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
    if argv and argv[0] == "disable":
        from . import provider_ops
        return provider_ops.disable(argv[1:])
    if len(argv) != 1:
        print("usage: aia provider <name> | aia provider disable <alias> --move-to <target> [--dry] [--keep-config]",
              file=sys.stderr)
        return 2
    rec = recipe.read(argv[0])
    if not rec:
        _say("%s has no recipe" % argv[0])
        return 1
    who = "set by a person" if "launcher" in (rec.get("user_set") or []) else "from the role / process"
    ident = rec.get("identity")
    prov = rec.get("provider") or ""
    print("%s: provider=%s launcher=%s (%s)%s" % (argv[0], prov or "-", rec.get("launcher") or "claude", who,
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
