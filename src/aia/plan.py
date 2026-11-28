"""Agreed plans (plan spec): one agreement by the person, then the steps run without questions.

  aia plan new <name> [--from <file>]        a new plan (a template, or the file's content)
  aia plan check <name>                      what keeps the plan from being agreed (code 1) — or nothing (code 0)
  aia plan show <name> | ls                  the table with the marks and the agreement / all plans
  aia plan start <name> <n>                  start step n — only inside the agreed plan, only its actor, only after
                                             the steps it waits for
  aia plan done <name> <n> --proof "<…>"     the step is done — a proof is required (a link, a number, an output)
  aia plan fail <name> <n> --why "<…>" [--rolled-back]   the step failed: follows its "If not"
  aia plan stop <name> <n> --why "<…>"       stop the plan at this step and ask the person
  aia plan ask <name>                        ask the person to agree in the chat (the ai-most bridge)
  aia plan watch                             one pass: steps running longer than their Within → the curator
  aia plan thread <name>                     the plan's chat thread (created at the agreement when the bridge is there)

The person agrees in the terminal by typing `/agree <name>` and gives the "ok" of a person's step by `/agree <name> <n>`
(applied by the plugin's prompt hook from the person's own prompt). No command here writes an agreement.
Exit codes: 0 done; 1 refused (the reason); 2 usage.
"""

from __future__ import annotations

import os
import re
import sys
from typing import List, Optional, Set, Tuple

from . import claude, config, plan_format, plan_store, procs, recipe, state

TEMPLATE = """# Plan: <title>
Goal: <one sentence: what is true when the plan is done>

| # | Step | Who | After | Done when | If not |
|---|------|-----|-------|-----------|--------|
| 1 | <what is done> | <session or role> | | <checkable: a number, a link, a `command`, CI green, merged> | fix 2 |
| 2 | <what is done> | <person> | 1 | "ok" from <person> | stop |
"""


def _fail(msg: str, code: int = 1) -> int:
    print("aia plan: " + msg, file=sys.stderr)
    return code


def _log(msg: str) -> None:
    state.log("plan", msg)


def chat_bridge(cfg: dict) -> str:
    """The ai-most CLI for plans, or "" — `plan.bridge: false` keeps plans off the chat (everything goes to panes)."""
    from . import deliver
    if (cfg.get("plan") or {}).get("bridge", True) is False:
        return ""
    return deliver.aimost()


def people(cfg: dict) -> Set[str]:
    return set((cfg.get("plan") or {}).get("people") or [])


def known_actors(cfg: dict) -> Set[str]:
    """Session and role names a step may name: live sessions, return recipes, role files, plan.actors."""
    out = set((cfg.get("plan") or {}).get("actors") or [])
    out |= {r.get("name") for r in claude.agents() if r.get("name")}
    try:
        out |= {f[:-5] for f in os.listdir(state.data_dir("recipes")) if f.endswith(".json")}
    except OSError:
        pass
    for d in cfg["tab"].get("agent_dirs") or []:
        d = config.expand(d, cfg["_root"])
        try:
            out |= {f[:-3] for f in os.listdir(d) if f.endswith(".md")}
        except OSError:
            pass
    return out


def caller() -> Tuple[str, str, str]:
    """(session name, its role, session id) of the calling session."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not sid:
        return "", "", ""
    name = claude.session_title(sid) or ((claude.by_sid(sid) or {}).get("name") or "")
    role = ""
    rec = recipe.read(name) if name else None
    if rec and rec.get("agent"):
        role = rec["agent"]
    else:
        pid = procs.claude_ancestor()
        args = procs.cmdline(pid) if pid else []
        if "--agent" in args[:-1]:
            role = args[args.index("--agent") + 1]
    return name, role, sid


def load(name: str):
    """(text, plan, sha, state) or raises ValueError with the reason."""
    if not plan_store.valid(name):
        raise ValueError("bad plan name %r — [a-z0-9][a-z0-9-]*" % name)
    text, plan, errors = plan_store.read(name)
    if text is None:
        raise ValueError("no plan %r (aia plan new %s)" % (name, name))
    if errors:
        raise ValueError("plan %r does not parse: %s" % (name, "; ".join(errors)))
    sha = plan_format.sha(text)
    return text, plan, sha, plan_store.fold(plan, plan_store.journal(name), sha)


def problems(cfg: dict, name: str) -> List[str]:
    text, plan, errors = plan_store.read(name)
    if text is None:
        return ["no plan %r" % name]
    if errors:
        return errors
    words = (cfg.get("plan") or {}).get("check_words") or []
    return plan_format.check(plan, known_actors(cfg), people(cfg), words)


def _step(plan: dict, n: str) -> Optional[dict]:
    try:
        num = int(n)
    except ValueError:
        return None
    return next((s for s in plan["steps"] if s["num"] == num), None)


def _agreement_line(st: dict) -> str:
    a = st["agreed"]
    if not a:
        return "not agreed (draft) — the person agrees with /agree <name> or aia plan ask <name>"
    if not st["current"]:
        return "not agreed: changed after the agreement of %s — the person agrees again" % a.get("t")
    return "agreed by %s · %s · %s · @%s" % (a.get("by"), a.get("via"), a.get("t"), (a.get("sha") or "")[:8])


def show(name: str) -> int:
    try:
        text, plan, sha, st = load(name)
    except ValueError as e:
        return _fail(str(e))
    print("plan %s — %s" % (name, plan["title"]))
    print("Goal: " + plan["goal"])
    print(_agreement_line(st))
    for s in plan["steps"]:
        n = s["num"]
        extra = st["why"].get(n) or ""
        print(" %s %2d  %-14s %s%s" % (plan_store.MARKS[st["marks"][n]], n, s["who"], s["what"],
                                        ("  — " + extra) if extra else ""))
    print(_summary(plan, st))
    return 0


def ready(plan: dict, st: dict) -> List[dict]:
    """Steps that may start now: waiting, with every step of After done."""
    return [s for s in plan["steps"] if st["marks"][s["num"]] == "wait"
            and all(st["marks"].get(a) == "done" for a in s["after"])]


def _summary(plan: dict, st: dict) -> str:
    if st["status"] in ("draft", "changed"):
        return "status: " + st["status"]
    if st["status"] == "done":
        return "status: done"
    stopped = [s for s in plan["steps"] if st["marks"][s["num"]] == "stop"]
    if stopped:
        s = stopped[0]
        return "stopped at step %d (%s): %s" % (s["num"], s["who"], st["why"][s["num"]])
    running = [s for s in plan["steps"] if st["marks"][s["num"]] in ("run", "rollback")]
    parts = ["running: step %d (%s)" % (s["num"], s["who"]) for s in running]
    parts += ["waits for: step %d (%s)" % (s["num"], s["who"]) for s in ready(plan, st)]
    return " · ".join(parts) or "status: " + st["status"]


def ls() -> int:
    for n in plan_store.names():
        try:
            _, plan, _, st = load(n)
            print("%-28s %-8s %s" % (n, st["status"], plan["title"]))
        except ValueError as e:
            print("%-28s %-8s %s" % (n, "broken", e))
    return 0


def _actor_check(cfg: dict, s: dict) -> Optional[str]:
    if s["who"] in people(cfg):
        return "step %d is %s's (a person's step — the person gives the ok: /agree <plan> %d)" % (
            s["num"], s["who"], s["num"])
    name, role, _ = caller()
    if not name:
        return "call it from a named Claude Code session"
    if s["who"] not in (name, role):
        return "step %d is %s's" % (s["num"], s["who"])
    return None


def _guard(cfg: dict, name: str, n: str, allowed: Tuple[str, ...]):
    """(plan, sha, state, step) when the caller may act on step n now, else raises ValueError."""
    text, plan, sha, st = load(name)
    if not st["current"]:
        raise ValueError(_agreement_line(st))
    s = _step(plan, n)
    if not s:
        raise ValueError("no step %s in plan %s" % (n, name))
    err = _actor_check(cfg, s)
    if err:
        raise ValueError(err)
    mark = st["marks"][s["num"]]
    if mark not in allowed:
        raise ValueError("step %d is %s (%s)" % (s["num"], mark, plan_store.MARKS[mark]))
    return plan, sha, st, s


def _record(name: str, ev: str, s: dict, sha: str, **kw) -> dict:
    who, _, sid = caller()
    rec = plan_store.append(name, dict({"ev": ev, "step": s["num"], "by": who, "sid": sid, "sha": sha, "via": "cli"},
                                       **kw))
    _log("%s %s step %d by %s%s" % (name, ev, s["num"], who,
                                   (": " + (kw.get("proof") or kw.get("why") or "")) if kw else ""))
    return rec


def _after_mark(cfg: dict, name: str) -> None:
    """Hand the work over after a mark (plan spec: "The tool hands the work over")."""
    try:
        from . import plan_handover
        plan_handover.notify(cfg, name)
    except ImportError:
        pass
    except Exception as e:  # a failed delivery never undoes a mark
        _log("%s handover: %r" % (name, e))


def start(cfg: dict, name: str, n: str) -> int:
    try:
        plan, sha, st, s = _guard(cfg, name, n, ("wait",))
    except ValueError as e:
        return _fail(str(e))
    missing = [a for a in s["after"] if st["marks"].get(a) != "done"]
    if missing:
        return _fail("step %d waits for step %s — not done yet" % (s["num"], ", ".join(str(a) for a in missing)))
    if s.get("confirm") == "yes" and not go_given(name, s["num"], sha):
        if not ask_go(cfg, name, plan, s, sha):
            return _fail("step %d needs the person's go at its start — the person: /agree %s %d (or the chat button)"
                         % (s["num"], name, s["num"]))
    _set_mode(cfg, plan, s)
    _record(name, "start", s, sha)
    print("aia plan: step %d «%s» started. Do exactly this step, without asking; done when: %s. Then: aia plan done "
          "%s %d --proof \"…\"" % (s["num"], s["what"], s["done"], name, s["num"]))
    return 0


def go_given(name: str, n: int, sha: str) -> bool:
    """The person's go for step n of this content, given after the step's last start (one go — one run)."""
    given = False
    for r in plan_store.journal(name):
        if r.get("step") != n or r.get("sha") != sha:
            continue
        if r.get("ev") == "go":
            given = True
        elif r.get("ev") == "start":
            given = False
    return given


def ask_go(cfg: dict, name: str, plan: dict, s: dict, sha: str) -> bool:
    """Ask the person for the go of a Confirm step through the bridge's owner confirmation; True — given."""
    import json
    import subprocess
    from . import deliver
    bridge = chat_bridge(cfg)
    if not bridge:
        return False
    spec = {"do": "step %d of plan %s: %s" % (s["num"], name, s["what"]),
            "why": "the plan is agreed (@%s); this step is marked Confirm — it needs your go now" % sha[:8],
            "steps": [s["what"], "done when: " + s["done"]],
            "keeps": "the other steps of the plan",
            "rollback": {"fix": "fixed again by its actor, at most %d rounds" % s["if_not"]["n"],
                         "rollback": "the actor rolls this step back", "stop": "the plan stops"}[s["if_not"]["kind"]]}
    try:
        p = subprocess.run([bridge, "confirm", "--spec", "-"], input=json.dumps(spec, ensure_ascii=False),
                           capture_output=True, text=True,
                           timeout=float((cfg.get("plan") or {}).get("ask_timeout") or 3600))
    except (OSError, subprocess.SubprocessError):
        return False
    if p.returncode != 0:
        return False
    plan_store.append(name, {"ev": "go", "step": s["num"], "by": _person(cfg), "via": "chat", "sha": sha})
    return True


def _set_mode(cfg: dict, plan: dict, s: dict) -> None:
    """The actor's inbox mode while its step runs (plan header `Actors: <name>=cli|chat|auto`)."""
    from . import deliver
    mode = (plan.get("modes") or {}).get(s["who"])
    bridge = chat_bridge(cfg)
    me, _, _ = caller()
    if mode and bridge and me:
        import subprocess
        try:
            subprocess.run([bridge, "inbox", "mode", me, mode], stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass


def done(cfg: dict, name: str, n: str, proof: str) -> int:
    if not proof.strip():
        return _fail('a proof is required: --proof "<a link, a number, an output>"', 2)
    try:
        plan, sha, st, s = _guard(cfg, name, n, ("run",))
    except ValueError as e:
        return _fail(str(e))
    _record(name, "done", s, sha, proof=proof.strip())
    print("aia plan: step %d done." % s["num"])
    _after_mark(cfg, name)
    return 0


def fail(cfg: dict, name: str, n: str, why: str, rolled_back: bool) -> int:
    if not why.strip():
        return _fail('say why: --why "…"', 2)
    try:
        plan, sha, st, s = _guard(cfg, name, n, ("rollback",) if rolled_back else ("run",))
    except ValueError as e:
        return _fail(str(e))
    if rolled_back:
        _record(name, "rolled-back", s, sha, why=why.strip())
        print("aia plan: step %d rolled back — the plan stops here, the person is told." % s["num"])
    else:
        _record(name, "fail", s, sha, why=why.strip())
        kind, limit = s["if_not"]["kind"], s["if_not"]["n"]
        st2 = load(name)[3]
        mark = st2["marks"][s["num"]]
        if mark == "wait":
            print("aia plan: step %d failed (round %d of %d) — fix it and start it again." % (
                s["num"], st2["rounds"][s["num"]], limit))
        elif mark == "rollback":
            print("aia plan: step %d failed — roll it back now, then: aia plan fail %s %d --why \"…\" --rolled-back"
                  % (s["num"], name, s["num"]))
        else:
            print("aia plan: step %d stopped (%s) — the person is told." % (s["num"], kind))
    _after_mark(cfg, name)
    return 0


def stop(cfg: dict, name: str, n: str, why: str) -> int:
    if not why.strip():
        return _fail('say why: --why "…"', 2)
    try:
        plan, sha, st, s = _guard(cfg, name, n, ("wait", "run", "rollback"))
    except ValueError as e:
        return _fail(str(e))
    _record(name, "stop", s, sha, why=why.strip())
    print("aia plan: plan %s stopped at step %d — the person is told." % (name, s["num"]))
    _after_mark(cfg, name)
    return 0


def new(name: str, src: str) -> int:
    if not plan_store.valid(name):
        return _fail("bad plan name %r — [a-z0-9][a-z0-9-]*" % name, 2)
    if plan_store.read(name)[0] is not None:
        return _fail("plan %r exists" % name)
    text = TEMPLATE
    if src:
        try:
            with open(src, encoding="utf-8", newline="") as f:
                text = f.read()
        except OSError as e:
            return _fail("cannot read %s: %s" % (src, e), 2)
    print("aia plan: %s — fill it in, then: aia plan check %s" % (plan_store.write(name, text), name))
    return 0


def _opt(rest: List[str], flag: str) -> Tuple[str, List[str]]:
    if flag in rest:
        i = rest.index(flag)
        if i + 1 < len(rest):
            return rest[i + 1], rest[:i] + rest[i + 2:]
        return "", rest[:i]
    return "", rest


def main(argv: list) -> int:
    cmd, rest = (argv[0], list(argv[1:])) if argv else ("", [])
    cfg = config.load()
    if cmd == "ls" and not rest:
        return ls()
    if cmd == "new" and rest:
        src, rest = _opt(rest, "--from")
        if len(rest) == 1:
            return new(rest[0], src)
    if cmd == "check" and len(rest) == 1:
        out = problems(cfg, rest[0])
        for p in out:
            print("aia plan: " + p, file=sys.stderr)
        if not out:
            print("aia plan: %s can be agreed — the person: /agree %s (or aia plan ask %s)"
                  % (rest[0], rest[0], rest[0]))
        return 1 if out else 0
    if cmd == "show" and len(rest) == 1:
        return show(rest[0])
    if cmd == "start" and len(rest) == 2:
        return start(cfg, rest[0], rest[1])
    if cmd == "done":
        proof, rest = _opt(rest, "--proof")
        if len(rest) == 2:
            return done(cfg, rest[0], rest[1], proof)
    if cmd == "fail":
        rolled = "--rolled-back" in rest
        why, rest = _opt([a for a in rest if a != "--rolled-back"], "--why")
        if len(rest) == 2:
            return fail(cfg, rest[0], rest[1], why, rolled)
    if cmd == "stop":
        why, rest = _opt(rest, "--why")
        if len(rest) == 2:
            return stop(cfg, rest[0], rest[1], why)
    if cmd == "ask" and len(rest) == 1:
        return ask(cfg, rest[0])
    if cmd == "watch" and not rest:
        from . import plan_handover
        for name, what, step, how in plan_handover.watch(cfg):
            print("aia plan: %s %s step %s → %s" % (name, what, step, how or "nowhere"))
        return 0
    if cmd == "thread" and len(rest) == 1:
        from . import plan_handover
        root = plan_handover.ensure_thread(cfg, rest[0])
        if not root:
            return _fail("no thread: the ai-most bridge is not installed or did not answer")
        print("aia plan: thread %s" % root)
        return 0
    print(__doc__, file=sys.stderr if cmd else sys.stdout)
    return 2


# the person ---------------------------------------------------------------------------------------------------------

PROMPT = re.compile(r"^\s*/(ai-most-agents:)?agree\s+([a-z0-9][a-z0-9-]*)(?:\s+(\d+))?\s*$")
PREFIX = "⚙️ /agree: "
RELAY = "\n(Relay this to the person in one or two lines and do nothing else.)"


def _person(cfg: dict) -> str:
    p = sorted(people(cfg))
    return p[0] if len(p) == 1 else "the person"


def approve(cfg: dict, name: str, via: str, sid: str, by: str) -> Tuple[bool, str]:
    """Record the person's agreement to the current content, if it passes `check`."""
    out = problems(cfg, name)
    if out:
        return False, "not agreed — %s cannot be agreed yet:\n- %s" % (name, "\n- ".join(out))
    text, plan, sha, st = load(name)
    if st["current"]:
        return True, "%s is already agreed (@%s)" % (name, sha[:8])
    plan_store.append(name, {"ev": "approve", "by": by, "via": via, "sid": sid, "sha": sha})
    _log("%s approve @%s by %s via %s" % (name, sha[:8], by, via))
    try:
        from . import plan_handover
        plan_handover.ensure_thread(cfg, name)
    except Exception as e:  # no thread is not a reason to undo the agreement
        _log("%s thread: %r" % (name, e))
    _after_mark(cfg, name)
    return True, ("agreed %s @%s by %s. From now on its steps run without questions — including the merges and "
                  "rollouts they name; anything not in it still asks. Any edit of the plan withdraws this agreement."
                  % (name, sha[:8], by))


def person_ok(cfg: dict, name: str, n: str, via: str, by: str) -> Tuple[bool, str]:
    """The person's "ok" for a person's step."""
    try:
        text, plan, sha, st = load(name)
    except ValueError as e:
        return False, str(e)
    if not st["current"]:
        return False, _agreement_line(st)
    s = _step(plan, n)
    if not s:
        return False, "no step %s in %s" % (n, name)
    if s["who"] not in people(cfg):
        if s.get("confirm") == "yes" and st["marks"][s["num"]] == "wait":
            plan_store.append(name, {"ev": "go", "step": s["num"], "by": by, "via": via, "sha": sha})
            _log("%s step %d go by %s via %s" % (name, s["num"], by, via))
            _after_mark(cfg, name)
            return True, "go for step %d of %s (%s may start it now)" % (s["num"], name, s["who"])
        return False, "step %d is %s's, not a person's — its actor marks it" % (s["num"], s["who"])
    missing = [a for a in s["after"] if st["marks"].get(a) != "done"]
    if missing:
        return False, "step %d waits for step %s" % (s["num"], ", ".join(str(a) for a in missing))
    if st["marks"][s["num"]] == "done":
        return True, "step %d is already done" % s["num"]
    plan_store.append(name, {"ev": "done", "step": s["num"], "by": by, "via": via, "sha": sha,
                             "proof": "%s: ok from %s" % (via, by)})
    _log("%s step %d ok by %s via %s" % (name, s["num"], by, via))
    _after_mark(cfg, name)
    return True, "step %d of %s done (ok from %s)" % (s["num"], name, by)


def handle_prompt(data: dict) -> Optional[str]:
    """UserPromptSubmit: `/agree <plan>` and `/agree <plan> <n>` typed by the person; None — not this command."""
    m = PROMPT.match(data.get("prompt") or "")
    if not m:
        return None
    cfg = config.load(data.get("cwd") or None)
    from . import session_config
    if not m.group(1) and session_config.bare_name_taken(cfg["_root"], "agree"):
        return None
    name, n = m.group(2), m.group(3)
    by = _person(cfg)
    try:
        if n:
            ok, text = person_ok(cfg, name, n, "terminal", by)
        else:
            ok, text = approve(cfg, name, "terminal", data.get("session_id") or "", by)
    except ValueError as e:
        text = str(e)
    return PREFIX + text + RELAY


def ask(cfg: dict, name: str) -> int:
    """Ask the person to agree through the bridge's owner confirmation."""
    import json
    import subprocess
    from . import deliver
    bridge = chat_bridge(cfg)
    if not bridge:
        return _fail("no bridge: the person agrees in the terminal — /agree %s" % name)
    out = problems(cfg, name)
    if out:
        return _fail("cannot be agreed yet:\n- " + "\n- ".join(out))
    text, plan, sha, st = load(name)
    if st["current"]:
        print("aia plan: %s is already agreed (@%s)" % (name, sha[:8]))
        return 0
    spec = {"do": "agree to plan %s @%s: %s" % (name, sha[:8], plan["title"]),
            "why": plan["goal"],
            "steps": ["%d. %s — %s; done when: %s; if not: %s" % (s["num"], s["what"], s["who"], s["done"],
                                                               s["if_not"]["kind"] + (" %d" % s["if_not"]["n"]
                                                                                      if s["if_not"]["n"] else ""))
                      for s in plan["steps"]],
            "keeps": "anything not in the plan still asks; any edit of the plan withdraws the agreement",
            "rollback": "aia plan stop %s <step> --why \"…\" stops it at any step" % name}
    try:
        p = subprocess.run([bridge, "confirm", "--spec", "-"], input=json.dumps(spec, ensure_ascii=False),
                           capture_output=True, text=True, timeout=float((cfg.get("plan") or {}).get("ask_timeout")
                                                                         or 3600))
    except (OSError, subprocess.SubprocessError) as e:
        return _fail("the bridge did not answer: %s" % e)
    if p.returncode != 0:
        return _fail("not agreed (%s)" % ((p.stdout or p.stderr).strip() or "declined"))
    if plan_format.sha(plan_store.read(name)[0] or "") != sha:
        return _fail("the plan changed while the person was asked — not agreed; ask again")
    ok, msg = approve(cfg, name, "chat", os.environ.get("CLAUDE_CODE_SESSION_ID", ""), _person(cfg))
    print("aia plan: " + msg)
    return 0 if ok else 1
