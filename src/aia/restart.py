"""Restart sessions one by one, gently (restart spec): the SAME session with its conversation (`--resume`), only while
idle, and only after it was asked.

  aia restart ls                     live sessions: name, kind, status, last answer, watched child processes
  aia restart ask <name> [--provider P] [--model M] [--then TEXT]
                                     ask an idle session whether it may be restarted now (busy / waiting — code 1); the
                                     options are kept with the question (and who asked): a "yes" restarts the asked
                                     session by itself after its turn, onto them
  aia restart answer yes|no "<why>"  the asked session answers (its name from CLAUDE_CODE_SESSION_ID); "yes" to a
                                     question asked by this version files a self-restart request (as `restart self`
                                     with the stored options), "no" files nothing
  aia restart run <name> [--force] [--wait <s>] [--then <text>] [--provider P] [--model M] [--new] [--dry]
                                     --provider: record the provider (config `providers`) in the recipe first, then
                                     restart and check the wrapper; --model: relaunch on this model instead of the
                                     role's / recipe's / live command's one; --dry: only say what would be done;
                                     --new: a NEW conversation (fresh session id, `--session-id`) under the session's
                                     role and settings, home pin follows — the way a role change takes effect; the
                                     old transcript stays in /resume; default --then for it is "/wake-up"
                                     restart: idle checked again (--wait: up to <s> seconds for idle); a stored "no"
                                     refuses unless --force; a busy session (interactive, or background not done)
                                     refuses unless --force (the turn is cut); --then: typed into the session once back;
                                     --notify <name> (set by a self-restart): tell that session's inbox how it went.
                                     An `mcode` role (the ai-most wake list entry with adapter = "mcode"): the tmux
                                     window is taken down and opened again on the same mapped session; busy = its
                                     journal says a turn is running (--force cuts it); --provider and --then are refused
  aia restart self [--no-wake] [--provider P] [--model M]
                                     the calling session: restart me after this turn (/self-restart), then /wake-up;
                                     --provider / --model: move onto them, exactly as `restart run --provider` does
                                     (a non-Claude role refuses --provider); unknown provider / bad model — exit 2 now
    background  — stopped and resumed with /wake-up; the pin follows the new id;
    interactive — /exit typed into the empty input of its pane, the process exit awaited (restart.exit_timeout), then
                  the return command typed: `cd <cwd> && <program> <launch args> [--settings <tiers>] --resume <id>`;
                  the program is the live process's own (return_program: the recipe's `launcher`, else AIA_LAUNCHER,
                  else plain claude) — a process on an unnamed provider (ANTHROPIC_BASE_URL, no AIA_LAUNCHER) is refused.
Exit codes: 0 done; 1 refused (busy, no pane, did not exit / come back, unnamed provider); 2 usage.

A session whose conversation was continued in another live session (see claude.py) is listed as `superseded → <new id>`
and is refused by ask/run — nothing restarts the old conversation.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
import uuid
from typing import Optional, Tuple

from . import claude, compact, config, deliver, freshenv, harness, home, launch_plan, locks, procs, providers, recipe, session_settings, state, terminal, tiers
from . import launch as lb

C = "restart"
DIALOG = "Exit and stop tasks"
SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh"}


LOCK_WAIT = 10.0   # seconds a person waits for a busy session before "busy" (exit 3)


def _log(msg: str) -> None:
    state.log(C, msg)


def _fail(msg: str, code: int = 1) -> int:
    print("aia restart: " + msg, file=sys.stderr)
    return code


# answers: {name: {"answer": "yes"|"no", "why": str, "at": ts} | {"asked": ts}}
def _answers_path() -> str:
    return os.path.join(state.state_dir(C), "answers.json")


def _answers() -> dict:
    try:
        with open(_answers_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _store(name: str, rec: dict) -> None:
    data = _answers()
    data[name] = rec
    path = _answers_path()
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(path + ".tmp", path)


def _answer_text(rec: Optional[dict]) -> str:
    if not rec:
        return "—"
    if rec.get("answer"):
        return "%s: %s (%s)" % (rec["answer"], rec.get("why") or "", time.strftime("%m-%d %H:%M",
                                                                                   time.localtime(rec.get("at") or 0)))
    if rec.get("asked"):
        return "asked %s" % time.strftime("%m-%d %H:%M", time.localtime(rec["asked"]))
    return "—"


def _row(name: str) -> Tuple[Optional[dict], str]:
    rows = claude.by_name(name, include_superseded=True)
    active = [r for r in rows if not r.get("superseded_in")]
    if not active:
        old = next((r for r in rows if r.get("superseded_in")), None)
        if old:
            return None, "%r was continued in %s — the old session is superseded and not touched" % (
                name, old.get("superseded_in"))
        return None, "no live session %r" % name
    if len(active) > 1:
        return None, "several live sessions are named %r — close the duplicate first" % name
    return active[0], ""


def _watched(pid, patterns: list, kids: dict) -> list:
    if not pid or not patterns:
        return []
    cmds = [" ".join(procs.cmdline(c)) for c in procs.descendants(int(pid), kids)]
    return [p for p in patterns if any(p in c for c in cmds)]


def _status(row: dict) -> str:
    if row.get("superseded_in"):
        return "superseded → %s" % row["superseded_in"]
    return str(row.get("status"))


def ls() -> int:
    cfg = config.load()
    patterns = [str(p) for p in cfg[C].get("watch") or []]
    rows = claude.live()
    answers = _answers()
    kids = procs.children_map() if patterns else {}
    table = [("NAME", "KIND", "STATUS", "ANSWER", "WATCH")]
    hits = {p: 0 for p in patterns}
    for r in rows:
        w = _watched(r.get("pid"), patterns, kids)
        for p in w:
            hits[p] += 1
        ans = _answer_text(answers.get(r.get("name") or ""))
        pend = _pending_self(r.get("sessionId") or "")
        table.append((r.get("name") or "?", r.get("kind") or "?", _status(r),
                      ans + ("; " + pend if pend else ""), ",".join(w) or "—"))
    widths = [max(len(t[i]) for t in table) for i in range(5)]
    for t in table:
        print("  ".join(c.ljust(widths[i]) for i, c in enumerate(t)).rstrip())
    for p in patterns:
        print("with %s: %d of %d" % (p, hits[p], len(rows)))
    return 0


QUESTION = ("aia restart → %s: planned restart (to pick up new hooks, settings and plugins; the conversation stays). "
            "May I restart you now? Do you need /self-compact first? Answer with "
            "`aia restart answer yes|no \"<why>\"`.")


def _options(argv: list, allowed: tuple) -> Tuple[Optional[dict], str]:
    """`--provider P --model M [--then T] [--no-wake]` -> ({"provider","model","then","no_wake"}, "") or (None, usage error)."""
    out = {"provider": "", "model": "", "then": "", "no_wake": False}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--no-wake" and "--no-wake" in allowed:
            out["no_wake"] = True
        elif a in allowed and a != "--no-wake":
            if i + 1 >= len(argv) or argv[i + 1].startswith("--") or not argv[i + 1]:
                return None, "%s needs a value" % a
            out[a[2:]] = argv[i + 1]
            i += 1
        else:
            return None, "unknown argument %r" % a
        i += 1
    return out, ""


def _check_options(cfg: dict, opts: dict) -> str:
    """"" or why the provider / model is refused (exit 2 at the request, before anything is filed)."""
    if opts["provider"] and providers.resolve(cfg, opts["provider"]) is None:
        return providers.unknown(cfg, opts["provider"])
    if opts["model"]:
        from . import tab
        if not tab.MODEL.match(opts["model"]):
            return ("model %r: latin letters (any case), digits and . _ / ~ : @ + [ ] - , starting with a letter, digit "
                    "or ~, at most 101 characters, no spaces" % opts["model"])
    return ""


def _caller_name() -> str:
    """The calling session's name, or "" (a plain shell)."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    return (claude.session_title(sid) or ((claude.by_sid(sid) or {}).get("name") or "")) if sid else ""


def ask(argv: list) -> int:
    if not argv or argv[0].startswith("--"):
        print(__doc__)
        return 2
    name = argv[0]
    opts, err = _options(argv[1:], ("--provider", "--model", "--then"))
    if opts is None:
        return _fail(err, 2)
    cfg = config.load()
    bad = _check_options(cfg, opts)
    if bad:
        return _fail(bad, 2)
    row, err = _row(name)
    if not row:
        return _fail(err)
    if not claude.is_idle(row):
        return _fail("%r is %s now — ask while it is idle" % (name, row.get("status")))
    text = QUESTION % name
    target = "/".join(x for x in (opts["provider"], opts["model"]) if x)
    if target:
        text += " A yes restarts you by itself right after your turn, onto %s." % target
    how = deliver.deliver(cfg, row, text, lambda m: _log("ask %s: %s" % (name, m)), sender="aia-restart")
    if not how:
        return _fail("the question did not reach %r" % name)
    _store(name, {"asked": state.now(), "by": _caller_name() or "-", "provider": opts["provider"],
                  "model": opts["model"], "then": opts["then"]})
    _log("ask %s: delivered (%s)" % (name, how))
    print("aia restart: the question is with %r (%s); its answer: aia restart ls" % (name, how))
    return 0


def answer(argv: list) -> int:
    if not argv or argv[0] not in ("yes", "no"):
        return _fail('usage: answer yes|no "<why>"', 2)
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not sid:
        return _fail("no CLAUDE_CODE_SESSION_ID — answer from the asked session itself", 2)
    name = claude.session_title(sid) or ((claude.by_sid(sid) or {}).get("name") or "")
    if not name:
        return _fail("this session has no name — nothing to answer for")
    why = " ".join(" ".join(argv[1:]).split())
    asked = _answers().get(name) or {}
    _store(name, {"answer": argv[0], "why": why, "at": state.now(), "sid": sid})
    _log("answer %s: %s: %s" % (name, argv[0], why))
    print("aia restart: answer stored for %r: %s%s" % (name, argv[0], ": " + why if why else ""))
    if argv[0] == "yes" and "by" in asked:  # a question of this version: the yes restarts the session by itself
        opts = {"provider": asked.get("provider") or "", "model": asked.get("model") or "",
                "then": asked.get("then") or "", "no_wake": False}
        return _file_self(config.load(), sid, name, opts, notify="" if asked.get("by") in (None, "-") else asked["by"])
    return 0


def _refused_dir() -> str:
    return state.state_dir(C, "refused")


def tell_person(cfg: dict, name: str, sid: str, text: str) -> None:
    """A refusal that will not pass by itself (an unattended resume was refused): shown by `aia idle ls` until it is
    answered, and — with the bridge — told once per session id (the `.told` mark is written only after the bridge took
    the message; a failed send is tried again at the next refusal). Never raises."""
    try:
        entry = os.path.join(_refused_dir(), sid + ".json")
        fresh = not os.path.exists(entry)
        if fresh:
            with open(entry, "w", encoding="utf-8") as f:
                json.dump({"name": name, "sid": sid, "text": text, "at": state.now()}, f)
        told = os.path.join(_refused_dir(), sid + ".told")
        from . import deliver
        bridge = deliver.aimost()
        if bridge and not os.path.exists(told):
            msg = "aia: session %s was not resumed. %s" % (name, text)
            if subprocess.run([bridge, "post", "--channel", "dm", msg], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=30).returncode == 0:
                with open(told, "w", encoding="utf-8") as f:
                    f.write("1\n")
                _log("told the person once: %s: %s" % (name, text))
            else:
                _log("tell_person %s: the bridge did not take the message — tried again at the next refusal" % name)
        elif fresh:
            _log("refusal shown in `aia idle ls`: %s: %s" % (name, text))
    except Exception as e:
        _log("tell_person %s: %r" % (name, e))


def pending_refusals(cfg: dict) -> list:
    """[(name, text)] of refusals still standing; an answered one (the recipe now decides) is dropped."""
    out = []
    d = _refused_dir()
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".json"):
            continue
        p = os.path.join(d, fn)
        try:
            with open(p, encoding="utf-8") as f:
                r = json.load(f)
            return_program(cfg, None, recipe.read(r["name"]), r["name"])
            os.unlink(p)
            if os.path.exists(p[:-5] + ".told"):
                os.unlink(p[:-5] + ".told")
        except Refused:
            out.append((r["name"], r["text"]))
        except (OSError, ValueError, KeyError):
            continue
    return out


# the rules of WHAT to run live in launch_plan; these names stay for the callers (and tests) that ask restart
Refused = launch_plan.Refused
known_env = launch_plan.known_env
return_program = launch_plan.return_program
return_identity = launch_plan.return_identity
person_args = launch_plan.person_args
recipe_extras = launch_plan.recipe_extras
_provider_names = launch_plan._provider_names
_provider_programs = launch_plan._provider_programs
_without_model = launch_plan._without_model


def return_command(cfg: dict, pid: Optional[int], sid: str, name: str, rec: Optional[dict] = None,
                   program: str = "", model: str = "", new_sid: str = "") -> list:
    """The launch of the session again — `launch_plan.return_line` of the recipe (read here when `rec` is None).
    `new_sid` builds a NEW conversation under that id (`--session-id`) instead of `--resume <sid>`. Raises Refused."""
    rec = rec if rec is not None else recipe.read(name or "")
    return launch_plan.return_line(cfg, pid, sid, name, rec, program=program, model=model, new_sid=new_sid)


def provider_note(cfg: dict, sid: str, pid: Optional[int], env: Optional[dict] = None,
                  title: Optional[str] = None) -> str:
    """SessionStart: one context line, once per session id, when the role's `launch:` program differs from the program
    the session runs through (AIA_LAUNCHER, an unnamed provider, else plain claude) and the person has not set a
    `launcher`. `env` — the session's own environment (the hook's). Never raises."""
    try:
        argv = procs.cmdline(pid) if pid else []
        agent = _value(argv, "--agent")
        if not agent or not sid:
            return ""
        if title is None:
            title = claude.session_title(sid)
        title = title or _value(argv, "-n") or _value(argv, "--name")
        want = (launch_plan.role_launch(cfg, agent, title) or [""])[0]
        if not want:
            return ""
        if env is None:
            env = known_env(pid)
        if env is None:
            return ""  # unknown environment: nothing to compare
        if env.get("AIA_LAUNCHER"):
            have = os.path.basename(env["AIA_LAUNCHER"])
        elif env.get("ANTHROPIC_BASE_URL"):
            have = "an unnamed provider (ANTHROPIC_BASE_URL)"
        else:
            have = "claude"
        rec = recipe.read(title) or {}
        if {"launcher", "identity"} & set(rec.get("user_set") or []) or os.path.basename(want) == have:
            return ""
        mark = os.path.join(state.state_dir(C), "provider-note-%s" % sid)
        if os.path.exists(mark):
            return ""
        with open(mark, "w", encoding="utf-8") as f:
            f.write(want + "\n")
        return ("Role %s runs on %s, its role file says %s. Ask the person which is right; the answer goes to "
                "`aia recipe set %s launcher <program>|claude` (a restart repeats the recipe, never the role file)."
                % (agent, have, os.path.basename(want), title or "<name>"))
    except Exception as e:  # a hint never fails the hook
        _log("provider note %s: %r" % (sid, e))
        return ""


def _value(argv: list, flag: str) -> str:
    return argv[argv.index(flag) + 1] if flag in argv[:-1] else ""


def _stays(argv: list) -> bool:
    if not argv:
        return False
    if len(argv) == 1 and os.path.basename(argv[0]).lstrip("-") in SHELLS:
        return True
    joined = " ".join(argv)
    return any("exec " + s in joined for s in SHELLS)


def _pane_shell(pid: int) -> int:
    """The shell that stays in the pane after /exit — the parent of claude, or above a launcher between them (a wrapper
    like `gpu-slot run -- claude`, which ends with claude). 0 — none."""
    p = procs.parent(pid)
    for _ in range(4):
        if not p:
            return 0
        if _stays(procs.cmdline(p)):
            return p
        p = procs.parent(p)
    return 0


def _shell_stays(pid: int) -> bool:
    """After /exit the pane must keep a shell to type the return command into."""
    return bool(_pane_shell(pid))


def _stopped_tasks(screen: str) -> str:
    lines, on = [], False
    for l in screen.splitlines():
        if "will stop when you exit" in l:
            on = True
            continue
        if DIALOG in l:
            break
        if on and l.strip():
            lines.append(l.strip())
    return "; ".join(lines[:5]) or "the session's tasks"


ALARMS = ("aia restart → %s: restart done, the conversation is the same. On exit these session tasks were stopped: "
          "%s — check your scheduled tasks: durable ones survive a restart, set up again only the missing ones.")


def _until_idle(name: str, seconds: float, poll: float):
    """The row of `name` once it is idle (or the waiting exit dialog), waiting up to `seconds`; else the last row."""
    end = time.time() + seconds
    while True:
        row, err = _row(name)
        if not row or claude.is_idle(row) or time.time() >= end:
            return row, err
        time.sleep(poll or 1)


def run(name: str, force: bool, wait: float = 0, then: str = "", model: str = "", new: bool = False) -> int:
    """One restart of a session at a time (`locks.session`); a held lock — exit 3 naming the holder."""
    try:
        with locks.session(name, LOCK_WAIT, "restart of " + name):
            return _run(name, force, wait, then, model, new=new)
    except locks.Busy as e:
        return _fail("session %s is busy: %s" % (name, e), 3)


def _run(name: str, force: bool, wait: float = 0, then: str = "", model: str = "", new: bool = False) -> int:
    cfg = config.load()
    then = then or ("/wake-up" if new else "")
    h = harness.of(cfg, name)
    if h.name != "claude":
        return _restart_role(cfg, h, name, force, wait, then, None, False, model)
    row, err = _until_idle(name, wait, cfg["compact"]["poll"]) if wait else _row(name)
    if not row:
        return _fail(err)
    st = row.get("status")
    kind = row.get("kind")
    # "waiting" only on the exit dialog of an earlier /exit (checked on screen below)
    if not claude.is_idle(row) and not (kind != "background" and st == "waiting"):
        if not force:
            return _fail("%r is not idle (%s) — a restart would cut its turn; --force restarts anyway"
                         % (name, claude.busy_why(row)))
        _log("run %s: forcing a restart of a busy session (%s)" % (name, claude.busy_why(row)))
    rec = _answers().get(name) or {}
    if rec.get("answer") == "no" and not force:
        return _fail("%r declined: %s — run with --force to restart anyway" % (name, rec.get("why") or "no reason"))
    sid = row.get("sessionId") or ""
    if not sid:
        return _fail("%r has no sessionId — nothing to resume" % name)
    if new and kind == "background":
        return _fail("--new is for an interactive session — %r is background" % name, 2)
    new_sid = str(uuid.uuid4()) if new else ""
    log = lambda m: _log("run %s: %s" % (name, m))
    if kind == "background":
        try:
            return_program(cfg, row.get("pid"), recipe.read(name), name)
            return_identity(cfg, row.get("pid"), recipe.read(name), name)
        except Refused as e:
            log("refused: %s" % e)
            return _fail("%r: %s" % (name, e))
        new = compact.relaunch_bg(cfg, sid, row.get("cwd") or cfg["_root"], name, then or "/wake-up", log, model=model,
                                  force=force)
        if not new:
            return _fail("background %r was not resumed — see the log" % name)
        log("background, stop → resume %s" % sid)
        print("aia restart: %r restarted (background, id %s → %s)" % (name, sid, new))
        return 0
    pid = row.get("pid")
    if not pid:
        return _fail("interactive %r has no pid" % name)
    pid = int(pid)
    addr = deliver.locate(cfg, row)
    if not addr:
        return _fail("the pane of %r is not found — close it and start it yourself: claude --resume %s" % (name, sid))
    adapter = terminal.get(addr["adapter"], cfg, addr.get("server", ""))
    screen = lambda: adapter.screen(addr["session"], addr["pane"]) or ""
    dialog = False
    if st == "waiting":
        if DIALOG not in screen():
            return _fail("%r is waiting for a human — not touching it" % name)
        dialog = True
    if not _shell_stays(pid):
        return _fail("the pane of %r closes with the session (no shell stays after /exit) — restart it yourself: "
                     "claude --resume %s" % (name, sid))
    cwd = row.get("cwd") or ""
    if not cwd:
        try:
            cwd = os.readlink(os.path.join(procs.root(), str(pid), "cwd"))
        except OSError:
            return _fail("the working directory of %r is unknown" % name)
    rrec = recipe.read(name)
    if not rrec and os.path.exists(recipe.path(name)):
        # a file is there but cannot be read (corrupt, or not an object): recording would overwrite what the person set in it
        return _fail("the recipe of %r exists but cannot be read (%s) — not overwriting it, and not restarting from a guess. "
                     "Fix the file, or remove it with `aia recipe off` to have it recorded again from the live process"
                     % (name, recipe.path(name)))
    if not rrec:  # the live process is read in exactly one place — the recorder; after it the recipe is the declared state
        recipe.record(cfg, sid, cwd, pid, "interactive", title=name)
        rrec = recipe.read(name)
        if not rrec:
            return _fail("%r has no recipe and none could be recorded from its process — not restarting it" % name)
    if "cwd" in (rrec.get("user_set") or []) and rrec.get("cwd"):
        cwd = rrec["cwd"]  # the person's word on the directory wins, as `recipe.apply` decides the launch with
    from . import session_move

    def reconcile(files: bool, warnings: bool = True) -> None:
        session_move.reconcile(cfg, name, program, False, lambda m: _log("run %s: %s" % (name, m)), sid=sid, cwd=cwd,
                               files=files, warn=warnings, reset_model=not model)

    try:
        program = return_program(cfg, pid, rrec, name)
        identity = return_identity(cfg, pid, rrec, name)
        # desired vs actual before anything is stopped: a newer/equal target copy refuses here, the model of another
        # family is reset before the return line is built (the files themselves follow once the old process is gone)
        reconcile(files=False)
    except Refused as e:
        _log("run %s: refused: %s" % (name, e))
        return _fail("%r: %s" % (name, e))
    except session_move.MoveError as e:
        _log("run %s: refused: %s" % (name, e))
        return _fail("%r: %s" % (name, e))
    try:
        launch, cwd = recipe.apply(rrec, return_command(cfg, pid, sid, name, rrec, program=program, model=model,
                                                        new_sid=new_sid), cwd)
    except Refused as e:
        _log("run %s: refused: %s" % (name, e))
        return _fail("%r: %s" % (name, e))
    # a refusal only for a flag the restart LOST: a session that never had the bypass flag keeps running as it was
    needs = lb.BYPASS in recipe.args_of(rrec.get("args")) or (
        lb.BYPASS in (cfg.get("tab", {}).get("bg_args") or []) and bool(launch) and bool(providers.profile_for(launch[0], cfg)))
    lost = launch and needs and lb.BYPASS not in launch
    bad = lb.build(cfg, name, launch[0], have=launch[1:], via_shell=True, strict=bool(lost),
                   settings=session_settings.of(name)).errors if launch else []
    if bad:
        _log("run %s: refused: %s" % (name, "; ".join(bad)))
        return _fail("%r: %s" % (name, "; ".join(bad)))
    typed_launch = lb.compose(identity, launch[0], launch[1:]) if launch else launch
    back = "cd %s && %s%s%s%s" % (shlex.quote(cwd), lb.unset_prefix(identity), lb.no_bg_prefix(cfg, name),
                                  "AIA_EPHEMERAL=1 " if rrec.get("ephemeral") else "", lb.shell_join(typed_launch))
    cc = cfg["compact"]
    # read before /exit: the process and its environment are gone afterwards
    pid_env = procs.environ(pid)
    pp = _pane_shell(pid) or procs.parent(pid)
    parent_argv, parent_env = (procs.cmdline(pp), procs.environ(pp)) if pp else ([], {})
    if not dialog:
        if not terminal.input_free(adapter, addr, cc["busy_tries"], cc["busy_pause"], log):
            return _fail("there is text in the input of %r — not typing" % name)
        if not terminal.type_line(adapter, addr, "/exit"):
            return _fail("%s did not type /exit" % addr["adapter"])
    timeout = float(cfg[C].get("exit_timeout") or 30)
    start = procs.start(pid)
    end = time.time() + timeout
    stopped = ""
    while procs.alive(pid) and procs.start(pid) == start:
        if not stopped:
            sc = screen()
            if DIALOG in sc:
                stopped = _stopped_tasks(sc)
                if not adapter.enter(addr["session"], addr["pane"]):
                    return _fail("%s did not press Enter in the exit dialog" % addr["adapter"])
                log("exit dialog — %r: %s" % (DIALOG, stopped))
        if time.time() >= end:
            return _fail("%r did not exit in %d s after /exit — the return command is not typed" % (name, timeout))
        time.sleep(cc["poll"])
    from . import transcript
    arch = "" if new else transcript.trim(sid, known_dead=True)
    if arch:
        log("archived the prefix of the transcript before its last compaction: %s" % arch)
    try:
        reconcile(files=True, warnings=False)
    except session_move.MoveError as e:
        _log("run %s: refused: %s" % (name, e))
        return _fail("%r: %s" % (name, e))
    typed = back
    if cfg[C].get("fresh_env", True):
        typed = _fresh_launch(cfg, pid_env, parent_argv, parent_env, sid, back, plain=launch[0] == "claude" and not identity)
    if not terminal.type_line(adapter, addr, typed, shell=True):
        return _fail("%s did not type the return command: %s" % (addr["adapter"], back))
    nid = launch_plan.wait_sid(name, seconds=float(cfg[C].get("up_timeout") or 90), poll=cc["poll"], idle=True)
    if not nid:
        return _fail("after the return command %r is not idle — check pane %s in %s" % (name, addr["pane"],
                                                                                       addr["session"]))
    moved = home.rebind(cfg, sid, nid)
    log("interactive, /exit → %s; id %s → %s%s" % (back, sid, nid, ", pin: " + moved if moved else ""))
    if then:
        nrow, _ = _row(name)
        if nrow and deliver.type_into(cfg, nrow, [then], log):
            log("typed after the return: %s" % then)
        else:
            log("could not type %r after the return" % then)
    if stopped:
        nrow, _ = _row(name)
        if not nrow or not deliver.deliver(cfg, nrow, ALARMS % (name, stopped), log, sender="aia-restart"):
            log("the reminder about stopped tasks did not reach the session")
    print("aia restart: %r restarted in pane %s (%s): id %s → %s%s" % (name, addr["pane"], addr["session"], sid, nid,
                                                                         ", pin: " + moved if moved else ""))
    return 0


SELF_TTL = 900


def _self_path(sid: str) -> str:
    return os.path.join(state.state_dir(C), "self-%s.json" % sid)


def _pending_self(sid: str) -> str:
    """The `ls` note of a self-restart request still waiting for the end of the turn, or ""."""
    p = _self_path(sid) if sid else ""
    try:
        if not os.path.isfile(p) or state.now() - os.stat(p).st_mtime > SELF_TTL:
            return ""
        with open(p, encoding="utf-8") as f:
            req = json.load(f)
    except (OSError, ValueError):
        return ""
    to = "/".join(x for x in (req.get("provider"), req.get("model")) if x)
    return "self: after this turn" + (", → " + to if to else "")


def _file_self(cfg: dict, sid: str, name: str, opts: dict, notify: str = "") -> int:
    """File the self-restart request of the session `sid` named `name` (the calling session's own turn)."""
    prov, model = opts["provider"], opts["model"]
    if prov:
        h = harness.of(cfg, name)
        if h.name != "claude":
            return _fail("--provider is for Claude sessions: %s role takes its model from the wake list" % h.article_name, 2)
    try:  # refuse now, in the session's own turn where the message is read — not in the detached run after it
        # this command runs inside the session: its environment is the session's — write it to the recipe first, then
        # decide by the same recipe the deferred run will use
        recipe.refresh(cfg, sid, force=True)
        if not prov:  # a move onto a provider sets the launcher itself: the deferred run checks after it
            return_program(cfg, procs.claude_ancestor(), recipe.read(name), name)
            return_identity(cfg, procs.claude_ancestor(), recipe.read(name), name)
    except Refused as e:
        _log("self %s (%s): refused: %s" % (name, sid, e))
        return _fail(str(e))
    then = opts["then"] or ("" if opts["no_wake"] else "/wake-up")
    req = {"sid": sid, "name": name, "then": then}
    if prov:
        req["provider"] = prov
    if model:
        req["model"] = model
    if notify:
        req["notify"] = notify
    with open(_self_path(sid), "w", encoding="utf-8") as f:
        json.dump(req, f)
    _log("self %s (%s): requested%s" % (name, sid, (" → " + "/".join(x for x in (prov, model) if x)) if prov or model else ""))
    to = "/".join(x for x in (prov, model) if x)
    print("aia restart: request accepted — after this turn %r is restarted (same conversation)%s%s. End the turn now."
          % (name, " onto " + to if to else "", ", then " + then if then else ""))
    return 0


def self_request(argv: list) -> int:
    """`aia restart self [--no-wake] [--provider P] [--model M]`: the calling session asks to be restarted after this turn
    (/self-restart)."""
    opts, err = _options(argv, ("--no-wake", "--provider", "--model"))
    if opts is None:
        print(__doc__)
        return 2
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not sid:
        from . import harness
        cfg = config.load()
        for h in harness.REGISTRY.values():
            if not h.supports("self_request"):
                continue
            role = h.calling_role(cfg)
            csid = (h.mod.calling_session_id(cfg) if role else "") or ""
            if role and csid:
                if opts["provider"]:
                    return _fail("--provider is for Claude sessions: %s role takes its model from the wake list"
                                 % h.article_name, 2)
                return h.self_request(cfg, role, csid, argv)
        return _fail("no CLAUDE_CODE_SESSION_ID — call it from a Claude Code or Codex session", 2)
    name = claude.session_title(sid) or ""
    if not name:
        return _fail("the session has no name — /rename it first (a restart finds the session by name)", 2)
    cfg = config.load()
    bad = _check_options(cfg, opts)
    if bad:
        return _fail(bad, 2)
    return _file_self(cfg, sid, name, opts)


def fire_self(sid: str) -> int:
    """Stop hook: start the requested self-restart detached from this session. Never blocks, never fails."""
    p = _self_path(sid) if sid else ""
    if not p or not os.path.isfile(p):
        return 0
    try:
        age = state.now() - os.stat(p).st_mtime
        with open(p, encoding="utf-8") as f:
            req = json.load(f)
        os.replace(p, p + ".fired")  # one request — one run
    except (OSError, ValueError):
        return 0
    if age > SELF_TTL:
        _log("self %s: request older than %d s — not executed" % (sid, SELF_TTL))
        return 0
    argv = ["restart", "run", req["name"], "--force", "--wait", "120"] + (["--then", req["then"]] if req.get("then")
                                                                         else [])
    for flag, key in (("--provider", "provider"), ("--model", "model"), ("--notify", "notify")):
        if req.get(key):
            argv += [flag, str(req[key])]
    if os.environ.get("AIA_SYNC") == "1":  # tests: in place
        if req.get("provider") or req.get("model") or req.get("notify"):
            return _run_and_tell(req.get("notify") or "", req["name"], True, 120, req.get("then") or "",
                                 req.get("provider") or None, req.get("model") or "")
        return _run_with_provider(req["name"], True, 120, req.get("then") or "", None, False)
    cmd = [sys.executable, "-m", "aia"] + argv
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(x for x in sys.path if x))
    import shutil
    import subprocess
    try:
        runner = os.environ.get("AIA_SYSTEMD_RUN") or shutil.which("systemd-run")
        if runner:
            # out of the session's own process group and scope: the restart outlives the process it stops. The unit
            # gets the session's PATH and the plugin's own settings: the service manager's PATH has no `claude`
            # (live 2026-11-28: "no live session" from inside the unit)
            unit = "aia-self-restart-%s-%d" % (sid[:8], int(time.time()))
            setenv = ["--setenv=%s=%s" % (k, v) for k, v in sorted(env.items())
                      if k in ("PATH", "PYTHONPATH", "HOME") or k.startswith(("AIA_", "XDG_"))]
            # `--` ends systemd-run's own options: without it systemd-run parses the command's `--wait`/`--then` as its
            # own. systemd also expands `$VAR` in a unit's ExecStart, so double every `$` in command arguments (live
            # 2026-12-20: `--then $ai-most-agents:wake-up` lost its value and the unit ran `aia restart` with usage).
            unit_cmd = [a.replace("$", "$$") for a in cmd]
            subprocess.Popen([runner, "--user", "--quiet", "--collect", "--unit", unit] + setenv + ["--"] + unit_cmd,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, env=env)
        else:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True, close_fds=True, env=env)
        _log("self %s: started %s" % (req["name"], " ".join(argv)))
    except OSError as e:
        _log("self %s: cannot start: %s" % (req["name"], e))
    return 0


def tell_asker(cfg: dict, asker: str, text: str) -> None:
    """One inbox message to the session that asked for a restart, the way `ask` delivers its question; without a way to
    deliver it — the log only. Never raises."""
    try:
        row, _ = _row(asker)
        how = deliver.deliver(cfg, row, text, lambda m: _log("tell %s: %s" % (asker, m)), sender="aia-restart") if row else ""
        if not how and deliver.inbox_put(asker, text, sender="aia-restart"):
            how = "aimost"
        _log("tell %s: %s (%s)" % (asker, text, how or "not delivered"))
    except Exception as e:
        _log("tell %s: %r" % (asker, e))


def _run_and_tell(asker: str, name: str, force: bool, wait: float, then: str, prov: Optional[str], model: str,
                  new: bool = False) -> int:
    """`_run_with_provider`, then one line to the asker (if any): `restarted <name> on <provider>/<model>: ok`, or why not."""
    import io
    from contextlib import redirect_stderr
    err = io.StringIO()
    try:
        with redirect_stderr(err):
            rc = _run_with_provider(name, force, wait, then, prov, False, model, new) if model else \
                _run_with_provider(name, force, wait, then, prov, False, new=new)
    finally:
        sys.stderr.write(err.getvalue())
    to = "/".join(x for x in (prov, model) if x)
    head = "restarted %s%s" % (name, " on " + to if to else "")
    if asker and asker != "-":
        if rc == 0:
            tell_asker(config.load(), asker, "%s: ok" % head)
        else:
            why = next((l for l in reversed(err.getvalue().splitlines()) if l.strip()), "")
            tell_asker(config.load(), asker, "%s: FAILED (exit %d) %s" % (head, rc, why[:300]))
    return rc


def _fresh_launch(cfg: dict, pid_env: dict, parent_argv: list, parent_env: dict, sid: str, back: str,
                  plain: bool = False) -> str:
    """Write a one-shot script that replaces the pane's old shell with a fresh one running `back`; return the line
    to type. The old shell's environment is NOT inherited (see freshenv)."""
    env = freshenv.build(cfg, pid_env, parent_env)
    if plain:  # plain claude must not inherit the provider of whoever runs the restart
        env = freshenv.without_provider(env)
    path = os.path.join(state.state_dir(C), "return-%s.sh" % sid)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(freshenv.script(env, freshenv.shell_of(parent_env, parent_argv), back))
    return "exec sh %s" % shlex.quote(path)


def _restart_role(cfg: dict, h, name: str, force: bool, wait: float, then: str, prov: Optional[str], dry: bool,
                  model: str) -> int:
    """`aia restart run` of a role of another harness (mcode, codex, opencode): the window is taken down and opened
    again on the same mapped session. What differs per harness is on the table: its windows and status, whether it takes
    `--then` (`caps`), and its own `up` / `close`."""
    if prov is not None:
        return _fail("--provider is for Claude sessions: %s role takes its model from the wake list (--model overrides)"
                     % h.article_name, 2)
    if then and not h.supports("then"):
        return _fail("--then is not supported for %s role — type into its tab" % h.article_name, 2)
    if wait and not force:
        end = time.time() + wait
        while h.windows(cfg, name) and h.status(cfg, name)[0] != "idle" and time.time() < end:
            time.sleep(float(cfg["compact"].get("poll") or 1))
    if not h.windows(cfg, name):
        return _fail("no live session %r — start it: aia up %s" % (name, name))
    st, why = h.status(cfg, name)
    if st != "idle" and not force:
        return _fail("%r is not idle (%s) — a restart would cut its turn; --force restarts anyway" % (name, why))
    if dry:
        print("aia restart: (dry) would restart %s (%s)%s" % (name, h.name, (" --model " + model) if model else ""))
        return 0
    if h.close(cfg, name, True, force):
        return _fail("%r was not stopped — not restarted" % name)
    if h.up(cfg, name, h.role(cfg, name), None, model or None, False, []):
        return _fail("%r did not come back — see the log or `aia up %s`" % (name, name))
    if then:
        typed = deliver.type_into(cfg, {"name": name, "harness": h.name}, [then],
                                  lambda m: _log("run %s: %s" % (name, m)))
        if not typed:
            _log("run %s: then not typed (%s): %r" % (name, h.name, then))
            print("aia restart: %r restarted (%s), but %r was not typed — type it into its tab" % (name, h.name, then),
                  file=sys.stderr)
    _log("run %s: %s, stop → open%s%s" % (name, h.name, ", --model " + model if model else "",
                                          ", then " + then if then else ""))
    print("aia restart: %r restarted (%s)" % (name, h.name))
    return 0


def _run_with_provider(name: str, force: bool, wait: float, then: str, prov: Optional[str], dry: bool,
                       model: str = "", new: bool = False) -> int:
    """One lock across the provider change, the restart and the rollback (the nested `run` takes it again — reentrant)."""
    try:
        with locks.session(name, LOCK_WAIT, "restart of " + name):
            return _run_with_provider_locked(name, force, wait, then, prov, dry, model, new)
    except locks.Busy as e:
        return _fail("session %s is busy: %s" % (name, e), 3)


def _run_with_provider_locked(name: str, force: bool, wait: float, then: str, prov: Optional[str], dry: bool,
                              model: str = "", new: bool = False) -> int:
    from . import sessions
    cfg = config.load()
    h = harness.of(cfg, name)
    if h.name != "claude":
        if new:
            return _fail("--new is for Claude sessions — %r is a %s role" % (name, h.name), 2)
        return _restart_role(cfg, h, name, force, wait, then, prov, dry, model)
    if prov is None and not dry:
        if model:
            return run(name, force, wait, then, model=model, new=new)
        return run(name, force, wait, then, new=new)
    if prov is not None and providers.resolve(cfg, prov) is None:
        return _fail(providers.unknown(cfg, prov), 2)
    row, err = _row(name)
    if not row:
        return _fail("%s — start it: aia up %s" % (err, name))
    before = None
    if prov is not None:
        before = _recipe_bytes(name)
        rc = providers.apply(cfg, name, prov, dry, lambda m: print("aia restart: " + m))
        if rc:
            return rc
    if dry:
        if not claude.is_idle(row) and not force and not (row.get("kind") != "background" and row.get("status") == "waiting"):
            print("aia restart: %s is not idle (%s) — a restart would cut its turn; --force restarts anyway"
                  % (name, claude.busy_why(row)), file=sys.stderr)
            return 1
        print("aia restart: (dry) would restart %s%s%s" % (name, (" --model " + model) if model else "",
                                                           " --new" if new else ""))
        return 0
    pid = int(row.get("pid") or 0)
    born = procs.start(pid) if pid else ""
    rc = run(name, force, wait, then, model=model, new=new) if model else run(name, force, wait, then, new=new)
    if rc and before is not None and pid and procs.alive(pid) and procs.start(pid) == born:
        # the restart refused and the old process still runs on the old provider: its recipe goes back to it (the
        # files have not moved — reconcile runs only once the old process is gone)
        _recipe_restore(name, before)
        print("aia restart: %s was not restarted — the provider change is undone (the recipe is back)" % name,
              file=sys.stderr)
        _log("run %s: refused after --provider %s — the provider change is undone" % (name, prov))
    return rc or sessions.check_wrapper(name)


def _recipe_bytes(name: str) -> Optional[bytes]:
    try:
        with open(recipe.path(name), "rb") as f:
            return f.read()
    except OSError:
        return None


def _recipe_restore(name: str, data: Optional[bytes]) -> None:
    """Put the recipe file back as it was (`None` — there was none)."""
    p = recipe.path(name)
    try:
        if data is None:
            os.remove(p)
            return
        tmp = p + ".undo"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, p)
    except OSError as e:
        _log("run %s: the recipe could not be put back: %s" % (name, e))


def main(argv: list) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "ls":
        return ls()
    if cmd == "ask" and rest:
        return ask(rest)
    if cmd == "answer":
        return answer(rest)
    if cmd == "run" and rest:
        force, wait, then, names, i, prov, dry, model, notify, new = False, 0.0, "", [], 0, None, False, "", "", False
        while i < len(rest):
            a = rest[i]
            if a == "--force":
                force = True
            elif a == "--dry":
                dry = True
            elif a == "--new":
                new = True
            elif a in ("--provider", "--model", "--wait", "--then", "--notify"):
                if i + 1 >= len(rest) or rest[i + 1].startswith("--") or (a == "--model" and not rest[i + 1]):
                    return _fail("%s needs a value" % a, 2)
                if a == "--provider":
                    prov = rest[i + 1]
                elif a == "--model":
                    model = rest[i + 1]
                elif a == "--notify":
                    notify = rest[i + 1]
                elif a == "--wait":
                    try:
                        wait = float(rest[i + 1])
                    except ValueError:
                        return _fail("--wait needs a number of seconds", 2)
                else:
                    then = rest[i + 1]
                i += 1
            else:
                names.append(a)
            i += 1
        else:
            if len(names) == 1:
                if model:
                    from . import tab
                    if not tab.MODEL.match(model):
                        return _fail("model %r: latin letters (any case), digits and . _ / ~ : @ + [ ] - , starting with "
                                     "a letter, digit or ~, at most 101 characters, no spaces" % model, 2)
                if notify and not dry:
                    return _run_and_tell(notify, names[0], force, wait, then, prov, model, new)
                return _run_with_provider(names[0], force, wait, then, prov, dry, model, new=new)
    if cmd == "self":
        return self_request([a for a in rest])
    print(__doc__)
    return 2
