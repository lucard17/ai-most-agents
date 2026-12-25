"""Restart sessions one by one, gently (restart spec): the SAME session with its conversation (`--resume`), only while
idle, and only after it was asked.

  aia restart ls                     live sessions: name, kind, status, last answer, watched child processes
  aia restart ask <name>             ask an idle session whether it may be restarted now (busy / waiting — code 1)
  aia restart answer yes|no "<why>"  the asked session answers (its name from CLAUDE_CODE_SESSION_ID)
  aia restart run <name> [--force] [--wait <s>] [--then <text>] [--provider P] [--model M] [--dry]
                                     --provider: record the provider (config `providers`) in the recipe first, then
                                     restart and check the wrapper; --model: relaunch on this model instead of the
                                     role's / recipe's / live command's one; --dry: only say what would be done
                                     restart: idle checked again (--wait: up to <s> seconds for idle); a stored "no"
                                     refuses unless --force; a busy session (interactive, or background not done)
                                     refuses unless --force (the turn is cut); --then: typed into the session once back.
                                     An `mcode` role (the ai-most wake list entry with adapter = "mcode"): the tmux
                                     window is taken down and opened again on the same mapped session; busy = its
                                     journal says a turn is running (--force cuts it); --provider and --then are refused
  aia restart self [--no-wake]       the calling session: restart me after this turn (/self-restart), then /wake-up
    background  — stopped and resumed with /wake-up; the pin follows the new id;
    interactive — /exit typed into the empty input of its pane, the process exit awaited (restart.exit_timeout), then
                  the return command typed: `cd <cwd> && <program> <launch args> [--settings <tiers>] --resume <id>`;
                  the program is the live process's own (return_program: the recipe's `launcher`, else AIA_LAUNCHER,
                  else plain claude) — a process on an unnamed provider (ANTHROPIC_BASE_URL, no AIA_LAUNCHER) is refused.
Exit codes: 0 done; 1 refused (busy, no pane, did not exit / come back, unnamed provider); 2 usage.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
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
    rows = claude.by_name(name)
    if not rows:
        return None, "no live session %r" % name
    if len(rows) > 1:
        return None, "several live sessions are named %r — close the duplicate first" % name
    return rows[0], ""


def _watched(pid, patterns: list, kids: dict) -> list:
    if not pid or not patterns:
        return []
    cmds = [" ".join(procs.cmdline(c)) for c in procs.descendants(int(pid), kids)]
    return [p for p in patterns if any(p in c for c in cmds)]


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
        table.append((r.get("name") or "?", r.get("kind") or "?", str(r.get("status")),
                      _answer_text(answers.get(r.get("name") or "")), ",".join(w) or "—"))
    widths = [max(len(t[i]) for t in table) for i in range(5)]
    for t in table:
        print("  ".join(c.ljust(widths[i]) for i, c in enumerate(t)).rstrip())
    for p in patterns:
        print("with %s: %d of %d" % (p, hits[p], len(rows)))
    return 0


QUESTION = ("aia restart → %s: planned restart (to pick up new hooks, settings and plugins; the conversation stays). "
            "May I restart you now? Do you need /self-compact first? Answer with "
            "`aia restart answer yes|no \"<why>\"`.")


def ask(name: str) -> int:
    cfg = config.load()
    row, err = _row(name)
    if not row:
        return _fail(err)
    if not claude.is_idle(row):
        return _fail("%r is %s now — ask while it is idle" % (name, row.get("status")))
    how = deliver.deliver(cfg, row, QUESTION % name, lambda m: _log("ask %s: %s" % (name, m)), sender="aia-restart")
    if not how:
        return _fail("the question did not reach %r" % name)
    _store(name, {"asked": state.now()})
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
    _store(name, {"answer": argv[0], "why": why, "at": state.now(), "sid": sid})
    _log("answer %s: %s: %s" % (name, argv[0], why))
    print("aia restart: answer stored for %r: %s%s" % (name, argv[0], ": " + why if why else ""))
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
                   program: str = "", model: str = "") -> list:
    """The launch of the session again — `launch_plan.return_line` of the recipe (read here when `rec` is None).
    Raises Refused."""
    rec = rec if rec is not None else recipe.read(name or "")
    return launch_plan.return_line(cfg, pid, sid, name, rec, program=program, model=model)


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


def run(name: str, force: bool, wait: float = 0, then: str = "", model: str = "") -> int:
    """One restart of a session at a time (`locks.session`); a held lock — exit 3 naming the holder."""
    try:
        with locks.session(name, LOCK_WAIT, "restart of " + name):
            return _run(name, force, wait, then, model)
    except locks.Busy as e:
        return _fail("session %s is busy: %s" % (name, e), 3)


def _run(name: str, force: bool, wait: float = 0, then: str = "", model: str = "") -> int:
    cfg = config.load()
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
    try:
        launch, cwd = recipe.apply(rrec, return_command(cfg, pid, sid, name, rrec, model=model), cwd)
        identity = return_identity(cfg, pid, rrec, name)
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
    back = "cd %s && %s%s%s" % (shlex.quote(cwd), lb.unset_prefix(identity),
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
    arch = transcript.trim(sid, known_dead=True)
    if arch:
        log("archived the prefix of the transcript before its last compaction: %s" % arch)
    typed = back
    if cfg[C].get("fresh_env", True):
        typed = _fresh_launch(cfg, pid_env, parent_argv, parent_env, sid, back, plain=launch[0] == "claude" and not identity)
    if not terminal.type_line(adapter, addr, typed, shell=True):
        return _fail("%s did not type the return command: %s" % (addr["adapter"], back))
    new = launch_plan.wait_sid(name, seconds=float(cfg[C].get("up_timeout") or 90), poll=cc["poll"], idle=True)
    if not new:
        return _fail("after the return command %r is not idle — check pane %s in %s" % (name, addr["pane"],
                                                                                       addr["session"]))
    moved = home.rebind(cfg, sid, new)
    log("interactive, /exit → %s; id %s → %s%s" % (back, sid, new, ", pin: " + moved if moved else ""))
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
    print("aia restart: %r restarted in pane %s (%s): id %s → %s%s" % (name, addr["pane"], addr["session"], sid, new,
                                                                         ", pin: " + moved if moved else ""))
    return 0


SELF_TTL = 900


def _self_path(sid: str) -> str:
    return os.path.join(state.state_dir(C), "self-%s.json" % sid)


def _self_request_codex(cfg: dict, role: str, sid: str, argv: list) -> int:
    """`aia restart self` from a Codex role: the request names the role; the Stop hook restarts its tmux window on the
    same mapped session and types the wake-up skill mention."""
    from . import codex, codex_hooks
    if any(a not in ("--no-wake",) for a in argv):
        print(__doc__)
        return 2
    if not codex.windows(cfg, role):
        return _fail("no live tmux window for the Codex role %r — nothing to restart" % role, 1)
    trusted = codex_hooks.trusted()
    if trusted is False:
        return _fail("the engine's Codex hooks are not trusted — trust them in `/hooks` (Stop self-compact/checks, "
                     "PostToolUse context budget, PreToolUse bash-lint, UserPromptSubmit reply-shape; "
                     "`aia codex-hooks check`), or run `aia restart run %s` from outside" % role, 1)
    if trusted is None:
        print("aia restart: cannot read [hooks.state] of %s on this Python — the Stop hook may not fire"
              % codex.config_path(), file=sys.stderr)
    then = "" if "--no-wake" in argv else codex.WAKE_SKILL
    with open(_self_path(sid), "w", encoding="utf-8") as f:
        json.dump({"sid": sid, "name": role, "then": then, "codex": True}, f)
    _log("self %s (%s): requested (codex)" % (role, sid))
    print("aia restart: request accepted — after this turn %r is restarted (same Codex session)%s. End the turn now."
          % (role, (", then " + then) if then else ""))
    return 0


def self_request(argv: list) -> int:
    """`aia restart self [--no-wake]`: the calling session asks to be restarted after this turn (/self-restart)."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not sid:
        from . import codex
        cfg = config.load()
        role = codex.calling_role(cfg)
        csid = (codex.calling_session_id(cfg) if role else "") or ""
        if role and csid:
            return _self_request_codex(cfg, role, csid, argv)
        return _fail("no CLAUDE_CODE_SESSION_ID — call it from a Claude Code or Codex session", 2)
    name = claude.session_title(sid) or ""
    if not name:
        return _fail("the session has no name — /rename it first (a restart finds the session by name)", 2)
    if any(a not in ("--no-wake",) for a in argv):
        print(__doc__)
        return 2
    cfg = config.load()
    try:  # refuse now, in the session's own turn where the message is read — not in the detached run after it
        # this command runs inside the session: its environment is the session's — write it to the recipe first, then
        # decide by the same recipe the deferred run will use
        recipe.refresh(cfg, sid, force=True)
        return_program(cfg, procs.claude_ancestor(), recipe.read(name), name)
        return_identity(cfg, procs.claude_ancestor(), recipe.read(name), name)
    except Refused as e:
        _log("self %s (%s): refused: %s" % (name, sid, e))
        return _fail(str(e))
    then = "" if "--no-wake" in argv else "/wake-up"
    with open(_self_path(sid), "w", encoding="utf-8") as f:
        json.dump({"sid": sid, "name": name, "then": then}, f)
    _log("self %s (%s): requested" % (name, sid))
    print("aia restart: request accepted — after this turn %r is restarted (same conversation)%s. End the turn now."
          % (name, ", then /wake-up" if then else ""))
    return 0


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
    if os.environ.get("AIA_SYNC") == "1":  # tests: in place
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
                       model: str = "") -> int:
    """One lock across the provider change, the restart and the rollback (the nested `run` takes it again — reentrant)."""
    try:
        with locks.session(name, LOCK_WAIT, "restart of " + name):
            return _run_with_provider_locked(name, force, wait, then, prov, dry, model)
    except locks.Busy as e:
        return _fail("session %s is busy: %s" % (name, e), 3)


def _run_with_provider_locked(name: str, force: bool, wait: float, then: str, prov: Optional[str], dry: bool,
                              model: str = "") -> int:
    from . import sessions
    cfg = config.load()
    h = harness.of(cfg, name)
    if h.name != "claude":
        return _restart_role(cfg, h, name, force, wait, then, prov, dry, model)
    if prov is None and not dry:
        return run(name, force, wait, then, model=model) if model else run(name, force, wait, then)
    if prov is not None and providers.resolve(cfg, prov) is None:
        return _fail(providers.unknown(cfg, prov), 2)
    row, err = _row(name)
    if not row:
        return _fail("%s — start it: aia up %s" % (err, name))
    undo: list = []
    if prov is not None:
        before = _recipe_bytes(name)
        rc = providers.apply(cfg, name, prov, dry, lambda m: print("aia restart: " + m), undo)
        if rc:
            return rc
    if dry:
        if not claude.is_idle(row) and not force and not (row.get("kind") != "background" and row.get("status") == "waiting"):
            print("aia restart: %s is not idle (%s) — a restart would cut its turn; --force restarts anyway"
                  % (name, claude.busy_why(row)), file=sys.stderr)
            return 1
        print("aia restart: (dry) would restart %s%s" % (name, (" --model " + model) if model else ""))
        return 0
    pid = int(row.get("pid") or 0)
    born = procs.start(pid) if pid else ""
    rc = run(name, force, wait, then, model=model) if model else run(name, force, wait, then)
    if rc and undo and pid and procs.alive(pid) and procs.start(pid) == born:
        # the restart refused and the old process still runs on the old provider: its files and recipe go back to it
        from . import session_move
        session_move.rollback_now(undo[0])
        _recipe_restore(name, before)
        print("aia restart: %s was not restarted — the provider change is undone (transcript and recipe are back)" % name,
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
    if cmd == "ask" and len(rest) == 1:
        return ask(rest[0])
    if cmd == "answer":
        return answer(rest)
    if cmd == "run" and rest:
        force, wait, then, names, i, prov, dry, model = False, 0.0, "", [], 0, None, False, ""
        while i < len(rest):
            a = rest[i]
            if a == "--force":
                force = True
            elif a == "--dry":
                dry = True
            elif a in ("--provider", "--model", "--wait", "--then"):
                if i + 1 >= len(rest) or rest[i + 1].startswith("--") or (a == "--model" and not rest[i + 1]):
                    return _fail("%s needs a value" % a, 2)
                if a == "--provider":
                    prov = rest[i + 1]
                elif a == "--model":
                    model = rest[i + 1]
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
                return _run_with_provider(names[0], force, wait, then, prov, dry, model)
    if cmd == "self":
        return self_request([a for a in rest])
    print(__doc__)
    return 2
