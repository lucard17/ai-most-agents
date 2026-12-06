"""Playbooks — agreed plans (playbook spec): one agreement by the person, then the steps run without questions.

  aia playbook new <name> [--from <file>]        a new playbook (a template, or the file's content)
  aia playbook new <name> --concept <f> --values <f>   a playbook of a concept and the values of one case — read in place
  aia playbook new [<name>] --case <dir>         a case folder: values.env (+ its concept) and README.md, read in place;
                                             a concept with an `autorun:` block: a bot of its `by:` role inside the bounds
                                             gets the run agreed by the standing agreement [--json] — exit 0 agreed, 3 a
                                             draft (the reason), 1 refused
  aia playbook concepts                          the concepts with an `autorun:` block and their standing agreement
  aia playbook show concept <name>               what the person agrees to when they allow a concept to run on its own
  aia playbook render (--case <dir> | [--concept <f>] --values <f>) [--name <n>] [--format md]   no local state (CI)
  aia playbook decide <name> <if> yes|no --proof "<…>"   answer a condition (its actor; a person's: /playbook agree …)
  aia playbook check <name>                      what keeps the playbook from being agreed (code 1) — or nothing (code 0)
  aia playbook verify <name>                     read-only: the files on disk against the agreement, per file (code 0 / 1)
  aia playbook show <name> [--full] | ls                  the table with the marks and the agreement / all playbooks
  aia playbook start <name> <n>                  start step n — only inside the agreed playbook, only its actor, only
                                             after the steps it waits for
  aia playbook done <name> <n> --proof "<…>"     the step is done — a proof is required (a link, a number, an output)
  aia playbook fail <name> <n> --why "<…>" [--rolled-back]   the step failed: follows its "If not"
  aia playbook take <name> <n> --why "<…>"       take a started step of several performers over from its holder
  aia playbook stop <name> <n> --why "<…>"       stop the playbook at this step and ask the person
  aia playbook ask <name> [n]                    ask the person in the chat (the ai-most bridge): the agreement; with
                                             n — the ok of a person's step, or the yes/no of a person's condition
  aia playbook watch                             one pass: steps running longer than their Within → the curator
  aia playbook thread <name>                     the playbook's chat thread (created at the agreement when the bridge is)

The person agrees in the terminal by typing `/playbook agree <name>` and gives the "ok" of a person's step by
`/playbook agree <name> <n>` (applied by the plugin's prompt hook from the person's own prompt). No command here writes
an agreement — the one exception is `new --case` inside a standing agreement (`/playbook autorun <concept> [off]`, the
person's own verb, never a command). For one release `aia plan` and `/agree` still work and print a deprecation notice;
inside a case the file names (`plan.md`, the ```plan fence) do not change.
Exit codes: 0 done; 1 refused (the reason); 2 usage; 3 (`new`) created as a draft.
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
    print("aia playbook: " + msg, file=sys.stderr)
    return code


def _log(msg: str) -> None:
    state.log("plan", msg)


def chat_bridge(cfg: dict) -> str:
    """The ai-most CLI for plans, or "" — `plan.bridge: false` keeps plans off the chat (everything goes to panes)."""
    from . import deliver
    if (cfg.get("playbook") or {}).get("bridge", True) is False:
        return ""
    return deliver.aimost()


def people(cfg: dict) -> Set[str]:
    return set((cfg.get("playbook") or {}).get("people") or [])


def known_actors(cfg: dict) -> Set[str]:
    """Session and role names a step may name: live sessions, return recipes, role files, plan.actors."""
    out = set((cfg.get("playbook") or {}).get("actors") or [])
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


def cmdline_role() -> str:
    """The `--agent` of the calling Claude process, or ""."""
    pid = procs.claude_ancestor()
    args = procs.cmdline(pid) if pid else []
    return args[args.index("--agent") + 1] if "--agent" in args[:-1] else ""


def caller(strict: bool = False) -> Tuple[str, str, str]:
    """(session name, its role, session id) of the calling session. `strict` (the autorun door): the role comes from the
    return recipe only when the recipe is of THIS session id — a session titled like a bot does not get the bot's role."""
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not sid:
        return "", "", ""
    name = claude.session_title(sid) or ((claude.by_sid(sid) or {}).get("name") or "")
    role = ""
    rec = recipe.read(name) if name else None
    if rec and rec.get("agent") and not (strict and rec.get("session_id") != sid):
        role = rec["agent"]
    else:
        role = cmdline_role()
    return name, role, sid


def load(name: str):
    """(text, plan, sha, state) or raises ValueError with the reason."""
    if not plan_store.valid(name):
        raise ValueError("bad playbook name %r — [a-z0-9][a-z0-9-]*" % name)
    text, plan, errors = plan_store.read(name)
    if text is None:
        raise ValueError("no playbook %r (aia playbook new %s)%s" % (name, name, (": " + "; ".join(errors)) if errors else ""))
    if errors:
        raise ValueError("playbook %r does not parse: %s" % (name, "; ".join(errors)))
    sha = plan_store.digest(name, text)
    st = plan_store.fold(plan, plan_store.journal(name), sha)
    src = plan_store.source(name)
    if src and st["agreed"] and not st["current"]:
        from . import plan_source
        st["changed_files"] = plan_source.changed(src, st["agreed"])
    return text, plan, sha, st


def verify(name: str) -> int:
    """Read-only: does what is on disk now match what the person agreed? One line per file; exit 0 / 1. A step that runs
    a script calls it first — `start` checked the digest when the step began, this checks it again at the moment."""
    try:
        text, plan, sha, st = load(name)
    except ValueError as e:
        return _fail(str(e))
    if not st["agreed"]:
        print("aia playbook: %s is not agreed" % name, file=sys.stderr)
        return 1
    src = plan_store.source(name)
    if src:
        from . import plan_source
        bad = {w.split(" ")[0] for w in plan_source.changed(src, st["agreed"])}
        for k in plan_source.keys(src):
            print("%-8s %s  %s" % ("ok" if k not in bad else "DIFFERS", k, src[k]))
    if st["current"]:
        print("verify %s: matches the agreement of %s" % (name, st["agreed"].get("t")))
        return 0
    print("verify %s: does NOT match the agreement — %s" % (name, "; ".join(st.get("changed_files") or ["changed"])),
          file=sys.stderr)
    return 1


def problems(cfg: dict, name: str) -> List[str]:
    text, plan, errors = plan_store.read(name)
    if text is None:
        return errors or ["no playbook %r" % name]
    if errors:
        return errors
    words = (cfg.get("playbook") or {}).get("check_words") or []
    out = plan_format.check(plan, known_actors(cfg), people(cfg), words)
    src = plan_store.source(name)
    if src and src.get("concept"):
        from . import plan_autorun
        out += plan_autorun.run_problems(cfg, src)
    return out


def _step(plan: dict, n: str) -> Optional[dict]:
    """A step by its number (table) or id (`preflight`, `gateway[gw-2]`)."""
    return next((s for s in plan["steps"] if str(s["num"]) == str(n).strip()), None)


def _waits_for(st: dict, s: dict) -> List:
    return [a for a in s["after"] if st["marks"].get(a) not in plan_store.DONE]


def _agreement_line(st: dict) -> str:
    a = st["agreed"]
    if not a:
        return "not agreed (draft) — the person agrees with /playbook agree <name> or aia playbook ask <name>"
    if not st["current"]:
        what = st.get("changed_files") or []
        return "not agreed: %s after the agreement of %s — the person agrees again" % (
            ", ".join(what) if what else "changed", a.get("t"))
    if a.get("via") == "autorun":
        return "agreed by autorun (standing agreement of %s @%s), started by %s · %s · @%s" % (
            a.get("standing_by"), (a.get("standing") or "")[:8], a.get("by"), a.get("t"), (a.get("sha") or "")[:8])
    return "agreed by %s · %s · %s · @%s" % (a.get("by"), a.get("via"), a.get("t"), (a.get("sha") or "")[:8])


def origin(st: dict) -> str:
    """" (agreed by autorun: …)" for a run agreed by a standing agreement, else "" — added to what the person is told."""
    a = (st or {}).get("agreed") or {}
    if a.get("via") != "autorun":
        return ""
    return " (agreed by autorun: standing agreement of %s @%s, run by %s)" % (a.get("standing_by"),
                                                                            (a.get("standing") or "")[:8], a.get("by"))


def _autorun_draft(name: str) -> Optional[dict]:
    """The record of a run that autorun created as a draft (the last one), else None."""
    return next((r for r in reversed(plan_store.journal(name)) if r.get("ev") == "autorun-draft"), None)


def show(name: str, full: bool = False) -> int:
    try:
        text, plan, sha, st = load(name)
    except ValueError as e:
        return _fail(str(e))
    src = plan_store.source(name)
    if full or (plan.get("format") == "blocks" and st["status"] in ("draft", "changed")):
        # what the person agrees to: the case's README, then the plan as it will run — with the real names and addresses
        readme = _readme(src)
        if readme:
            print(readme.rstrip("\n"))
            print("=" * 40)
        print(text.rstrip("\n"))
        print("-" * 40)
    if src:
        from . import plan_source
        shas = plan_source.files(src)
        for k in plan_source.keys(src):
            print("%-8s %s  sha256 %s" % (k, src[k], shas[k] or "MISSING"))
    print("playbook %s — %s" % (name, plan["title"]))
    print("Goal: " + plan["goal"])
    print(_agreement_line(st))
    d = _autorun_draft(name)
    if d and not st["current"]:
        print("autorun: created by %s as a draft — %s" % (d.get("by"), d.get("reason")))
    width = max([len(str(s["num"])) for s in plan["steps"]] + [2])
    for s in plan["steps"]:
        n = s["num"]
        extra = st["why"].get(n) or ""
        h = st["holder"].get(n) if len(plan_format.performers(s["who"])) > 1 and st["marks"][n] in ("run", "rollback") else None
        if h:
            extra = ("held by %s" % h.get("as")) + (" · " + extra if extra else "")
        # a block step: what will count as done matters more before the agreement than how
        what = s["what"] if plan.get("format") != "blocks" else (
            "%s — ensure: %s" % (n, " ".join(s["done"].split())[:90]) if s.get("kind") != "if" else s["what"])
        print((" %s %2d  %-14s %s%s" if isinstance(n, int) else " %s " + "%%-%ds" % width + "  %-14s %s%s") % (
            plan_store.MARKS[st["marks"][n]], n, s["who"], what,
                                        ("  — " + extra) if extra else ""))
    print(_summary(plan, st))
    return 0


def ready(plan: dict, st: dict) -> List[dict]:
    """Steps (and conditions) that may start now: waiting, with every step of After done or skipped."""
    return [s for s in plan["steps"] if st["marks"][s["num"]] == "wait" and not _waits_for(st, s)]


def _summary(plan: dict, st: dict) -> str:
    if st["status"] in ("draft", "changed"):
        return "status: " + st["status"]
    if st["status"] == "done":
        return "status: done"
    stopped = [s for s in plan["steps"] if st["marks"][s["num"]] == "stop"]
    recovering = [s for s in plan["steps"] if s.get("kind") == "recovery" and st["marks"][s["num"]] in ("wait", "run")]
    if stopped:
        s = stopped[0]
        return "stopped at step %s (%s): %s%s" % (s["num"], s["who"], st["why"][s["num"]], "".join(
            " · recovering: %s (%s)" % (r["num"], r["who"]) for r in recovering))
    running = [s for s in plan["steps"] if st["marks"][s["num"]] in ("run", "rollback")]
    parts = ["running: step %s (%s)" % (s["num"], s["who"]) for s in running]
    parts += ["waits for: step %s (%s)" % (s["num"], s["who"]) for s in ready(plan, st)]
    return " · ".join(parts) or "status: " + st["status"]


def ls() -> int:
    for n in plan_store.names():
        try:
            _, plan, _, st = load(n)
            d = _autorun_draft(n)
            tag = ("  [autorun by %s]" % st["agreed"].get("by")) if (st["agreed"] or {}).get("via") == "autorun" else (
                ("  [autorun draft by %s]" % d.get("by")) if d and not st["agreed"] else "")
            print("%-28s %-8s %s%s" % (n, st["status"], plan["title"], tag))
        except ValueError as e:
            print("%-28s %-8s %s" % (n, "broken", e))
    return 0


def _matched(cfg: dict, s: dict) -> str:
    """The listed performer the caller is (by session name first, then by role); "" — none."""
    name, role, _ = caller()
    for x in plan_format.performers(s["who"]):
        if x and x in (name, role):
            return x
    return ""


def _actor_check(cfg: dict, s: dict) -> Optional[str]:
    names = plan_format.performers(s["who"])
    if s["who"] in people(cfg) or (len(names) == 1 and names[0] in people(cfg)):
        return "step %s is %s's (a person's step — the person gives the ok: /playbook agree <plan> %s)" % (
            s["num"], s["who"], s["num"])
    name, role, _ = caller()
    if not name:
        return "call it from a named Claude Code session"
    if not _matched(cfg, s):
        return "step %s is %s's" % (s["num"], s["who"])
    return None


def _guard(cfg: dict, name: str, n: str, allowed: Tuple[str, ...], holder_only: bool = False):
    """(plan, sha, state, step) when the caller may act on step n now, else raises ValueError."""
    text, plan, sha, st = load(name)
    if not st["current"]:
        raise ValueError(_agreement_line(st))
    s = _step(plan, n)
    if not s:
        raise ValueError("no step %s in playbook %s" % (n, name))
    err = _actor_check(cfg, s)
    if err:
        raise ValueError(err)
    mark = st["marks"][s["num"]]
    if mark == "off":
        raise ValueError("%s is a recovery — it runs only when a step fails into it (else run %s)" % (s["num"], s["num"]))
    if mark == "skip":
        raise ValueError("step %s is skipped — its branch was not taken" % s["num"])
    if mark not in allowed:
        h = st["holder"].get(s["num"]) if mark in ("run", "rollback") else None
        if h and len(plan_format.performers(s["who"])) > 1 and "wait" in allowed:
            raise ValueError("step %s is started by %s" % (s["num"], h.get("as")))
        raise ValueError("step %s is %s (%s)" % (s["num"], mark, plan_store.MARKS[mark]))
    h = st["holder"].get(s["num"])
    if holder_only and h and mark in ("run", "rollback") and len(plan_format.performers(s["who"])) > 1 \
            and _matched(cfg, s) != h.get("as"):
        raise ValueError("step %s is now %s's" % (s["num"], h.get("as")))
    return plan, sha, st, s


def _record(name: str, ev: str, s: dict, sha: str, **kw) -> dict:
    who, _, sid = caller()
    extra = {"as": _matched({}, s)} if len(plan_format.performers(s["who"])) > 1 else {}
    rec = plan_store.append(name, dict({"ev": ev, "step": s["num"], "by": who, "sid": sid, "sha": sha,
                                        "sfp": plan_store.step_fp(s), "via": "cli"}, **extra, **kw))
    _log("%s %s step %s by %s%s" % (name, ev, s["num"], who,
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
    with plan_store.locked(name):
        return _start(cfg, name, n)


def _start(cfg: dict, name: str, n: str) -> int:
    try:
        plan, sha, st, s = _guard(cfg, name, n, ("wait",))
    except ValueError as e:
        return _fail(str(e))
    if s.get("kind") == "if":
        return _fail("%s is a condition, not a step — decide it: aia playbook decide %s %s yes|no --proof \"…\""
                     % (s["num"], name, s["num"]))
    missing = _waits_for(st, s)
    if missing:
        return _fail("step %s waits for step %s — not done yet" % (s["num"], ", ".join(str(a) for a in missing)))
    if s.get("confirm") == "yes" and not (go_given(name, s["num"], sha) or group_go(plan, name, s, sha)):
        if not ask_go(cfg, name, plan, s, sha):
            return _fail("step %s needs the person's go at its start — the person: /playbook agree %s %s (or the chat button)"
                         % (s["num"], name, s["num"]))
    _set_mode(cfg, plan, s)
    _record(name, "start", s, sha)
    if s.get("require"):
        print("aia playbook: first check (require): %s — not met: aia playbook stop %s %s --why \"require: …\" (nothing is "
              "done, nothing to undo)." % (s["require"].replace("\n", "; "), name, s["num"]))
    if s.get("do"):
        print("do:\n  " + s["do"].replace("\n", "\n  "))
    print("aia playbook: step %s «%s» started. Do exactly this step, without asking; done when: %s. Then: aia playbook done "
          "%s %s --proof \"…\"" % (s["num"], s["what"], s["done"], name, s["num"]))
    return 0


def group_go(plan: dict, name: str, s: dict, sha: str) -> bool:
    """`for … confirm:` — one go for the whole loop: a go given to any of its iterations in this agreement."""
    if not s.get("group"):
        return False
    members = {x["num"] for x in plan["steps"] if x.get("group") == s["group"]}
    given = False
    for r in plan_store.journal(name):
        if r.get("step") in members and r.get("sha") == sha:
            if r.get("ev") == "go":
                given = True
            elif r.get("ev") == "take":
                given = False  # a take hands the step to another performer: the group's go is asked again
    return given


def go_given(name: str, n: int, sha: str) -> bool:
    """The person's go for step n of this content, given after the step's last start (one go — one run)."""
    given = False
    for r in plan_store.journal(name):
        if r.get("step") != n or r.get("sha") != sha:
            continue
        if r.get("ev") == "go":
            given = True
        elif r.get("ev") in ("start", "take"):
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
    spec = {"do": "step %s of playbook %s: %s" % (s["num"], name, s["what"]),
            "why": "the plan is agreed (@%s); this step is marked Confirm — it needs your go now" % sha[:8],
            "steps": [s["what"], "done when: " + s["done"]],
            "keeps": "the other steps of the plan",
            "rollback": {"fix": "fixed again by its actor, at most %d rounds" % s["if_not"]["n"],
                         "rollback": "the actor rolls this step back", "stop": "the plan stops",
                         "run": "recovery %s takes over" % s["if_not"].get("run")}.get(s["if_not"]["kind"], "stop")}
    try:
        p = subprocess.run([bridge, "confirm", "--spec", "-"], input=json.dumps(spec, ensure_ascii=False),
                           capture_output=True, text=True,
                           timeout=float((cfg.get("playbook") or {}).get("ask_timeout") or 3600))
    except (OSError, subprocess.SubprocessError):
        return False
    if p.returncode != 0:
        return False
    plan_store.append(name, {"ev": "go", "step": s["num"], "by": _person(cfg), "via": "chat", "sha": sha})
    return True


def _set_mode(cfg: dict, plan: dict, s: dict) -> None:
    """The actor's inbox mode while its step runs (plan header `Actors: <name>=cli|chat|auto`)."""
    from . import deliver
    mode = (plan.get("modes") or {}).get(_matched(cfg, s) or s["who"])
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
        plan, sha, st, s = _guard(cfg, name, n, ("run",), True)
    except ValueError as e:
        return _fail(str(e))
    _record(name, "done", s, sha, proof=proof.strip())
    print("aia playbook: step %s done." % s["num"])
    _after_mark(cfg, name)
    return 0


def fail(cfg: dict, name: str, n: str, why: str, rolled_back: bool) -> int:
    if not why.strip():
        return _fail('say why: --why "…"', 2)
    try:
        plan, sha, st, s = _guard(cfg, name, n, ("rollback",) if rolled_back else ("run",), True)
    except ValueError as e:
        return _fail(str(e))
    if rolled_back:
        _record(name, "rolled-back", s, sha, why=why.strip())
        print("aia playbook: step %s rolled back — the plan stops here, the person is told." % s["num"])
    else:
        _record(name, "fail", s, sha, why=why.strip())
        kind, limit = s["if_not"]["kind"], s["if_not"]["n"]
        st2 = load(name)[3]
        mark = st2["marks"][s["num"]]
        if mark == "wait":
            print("aia playbook: step %s failed (round %d of %d) — fix it and start it again." % (
                s["num"], st2["rounds"][s["num"]], limit))
        elif kind == "run":
            print("aia playbook: step %s failed — recovery %s is handed to its actor; the plan stops after it." % (
                s["num"], s["if_not"]["run"]))
        elif mark == "rollback":
            print("aia playbook: step %s failed — roll it back now, then: aia playbook fail %s %s --why \"…\" --rolled-back"
                  % (s["num"], name, s["num"]))
        else:
            print("aia playbook: step %s stopped (%s) — the person is told." % (s["num"], kind))
    _after_mark(cfg, name)
    return 0


def take(cfg: dict, name: str, n: str, why: str) -> int:
    """Another listed performer takes a started (or rolling-back) step over — the holder is gone or stuck. The journal
    keeps from → to; the agreement is untouched (playbook spec: "A started step can be taken over")."""
    if not why.strip():
        return _fail('say why: --why "…"', 2)
    with plan_store.locked(name):
        try:
            plan, sha, st, s = _guard(cfg, name, n, ("run", "rollback"))
        except ValueError as e:
            return _fail(str(e))
        if len(plan_format.performers(s["who"])) < 2:
            return _fail("step %s has one performer — take is for a step with several (Who: a, b)" % s["num"])
        h = st["holder"].get(s["num"]) or {}
        me = _matched(cfg, s)
        if h.get("as") == me:
            return _fail("step %s is already yours" % s["num"])
        if s.get("confirm") == "yes" and st["marks"][s["num"]] == "run" and not ask_go(cfg, name, plan, s, sha):
            return _fail("step %s is a Confirm step: the person's go is needed again for the new holder — the person: "
                         "/playbook agree %s %s (or the chat button)" % (s["num"], name, s["num"]))
        _record(name, "take", s, sha, why=why.strip(), **{"from": h.get("as") or h.get("by") or ""})
    print("aia playbook: step %s is now yours (from %s). The previous holder must stop at once; check what was already done "
          "(require / ensure) before you repeat anything." % (s["num"], h.get("as") or "?"))
    try:
        from . import plan_handover
        plan_handover.taken(cfg, name, plan, s, h.get("as") or "", me, why.strip())
    except Exception as e:  # a notice never undoes a take
        _log("%s take notice: %r" % (name, e))
    return 0


def stop(cfg: dict, name: str, n: str, why: str) -> int:
    if not why.strip():
        return _fail('say why: --why "…"', 2)
    try:
        plan, sha, st, s = _guard(cfg, name, n, ("wait", "run", "rollback"), True)
    except ValueError as e:
        return _fail(str(e))
    _record(name, "stop", s, sha, why=why.strip())
    print("aia playbook: plan %s stopped at step %s — the person is told." % (name, s["num"]))
    _after_mark(cfg, name)
    return 0


def decide(cfg: dict, name: str, ifid: str, value: str, proof: str, via: str = "cli", by: str = "") -> Tuple[bool, str]:
    with plan_store.locked(name):
        return _decide(cfg, name, ifid, value, proof, via, by)


def _decide(cfg: dict, name: str, ifid: str, value: str, proof: str, via: str = "cli", by: str = "") -> Tuple[bool, str]:
    """The answer to a condition (`if <id>`): by its actor (`aia playbook decide`) or, for a person's `if`, by the person
    (`/playbook agree <plan> <id> yes|no`). Once per agreement."""
    if value not in ("yes", "no"):
        return False, "the answer is yes or no"
    try:
        text, plan, sha, st = load(name)
    except ValueError as e:
        return False, str(e)
    if not st["current"]:
        return False, _agreement_line(st)
    s = _step(plan, ifid)
    if not s or s.get("kind") != "if":
        return False, "no condition %s in playbook %s" % (ifid, name)
    if via == "cli":
        if not proof.strip():
            return False, 'a proof is required: --proof "<the output the answer rests on>"'
        err = _actor_check(cfg, s)
        if err:
            return False, err.replace("step ", "condition ", 1)
    elif s["who"] not in people(cfg):
        return False, "%s is decided by %s, not by the person" % (ifid, s["who"])
    if st["marks"][s["num"]] != "wait":
        return False, "%s was decided %s" % (ifid, (st["why"].get(s["num"]) or st["marks"][s["num"]]).split(":")[0])
    missing = _waits_for(st, s)
    if missing:
        return False, "%s waits for step %s" % (ifid, ", ".join(str(a) for a in missing))
    who, _, sid = caller() if via == "cli" else (by, "", "")
    plan_store.append(name, {"ev": "decide", "step": s["num"], "value": value, "by": who, "sid": sid, "sha": sha,
                             "sfp": plan_store.step_fp(s), "via": via,
                             "proof": proof.strip() or "%s: %s from %s" % (via, value, by)})
    _log("%s decide %s=%s by %s" % (name, ifid, value, who))
    _after_mark(cfg, name)
    return True, "%s decided %s — the branch %s runs, the other is skipped" % (ifid, value,
                                                                               "then" if value == "yes" else "otherwise")


def _readme(src: Optional[dict]) -> str:
    try:
        with open((src or {}).get("readme") or "", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def render(concept: str, values: str, name: str = "", fmt: str = "text", case: str = "") -> int:
    """`aia playbook render`: the expanded plan of a concept + values pair, with no local state — for CI (a note in the
    merge request). Prints what `show` prints before the agreement; code 1 with the check's problems. Actors are not
    checked: there are no sessions to know them by."""
    from . import plan_source
    if case:
        src, err = plan_source.case_source(case)
        if not src:
            return _fail(err, 2)
        name = name or plan_source.case_name(case)
    else:
        if values and not concept:
            concept = plan_source.concept_of(values) or ""
            if not concept:
                return _fail("no concept: give --concept <file> or a '# concept: <path>' line in %s" % values, 2)
        if not (concept and values):
            return _fail("usage: aia playbook render (--case <dir> | [--concept <file>] --values <file>) [--name <case>] "
                         "[--format md]", 2)
        src = plan_source.with_includes({"concept": os.path.abspath(concept), "values": os.path.abspath(values)})
        name = name or re.sub(r"\.[^.]*$", "", os.path.basename(values))
    text, hard, src_problems = plan_source.build(src, name)
    plan = None
    if text is not None:
        plan, errors = plan_format.parse(text)
        problems = errors + src_problems
        if plan is not None:
            plan["source_problems"] = src_problems
            cfg = config.load()
            actors = {x for s in plan["steps"] for x in plan_format.performers(s["who"])} | ({plan["curator"]} if plan.get("curator") else set())
            problems = plan_format.check(plan, actors, people(cfg), (cfg.get("playbook") or {}).get("check_words") or [])
            from . import plan_autorun
            problems += plan_autorun.run_problems(cfg, src)
    else:
        problems = hard
    shas = plan_source.files(src)
    digest = plan_source.digest(src, shas)
    rows = []
    for s in (plan or {}).get("steps") or []:
        rows.append((str(s["num"]), s["who"], s["done"] if s.get("kind") != "if" else "if: " + s["done"], s.get("kind")))
    readme = _readme(src)
    if fmt == "md":
        print("### Agreed playbook `%s` — %s" % (name, "❌ does not pass check" if problems else "✅ passes check"))
        print()
        if problems:
            print("Problems:")
            for p in problems:
                print("- " + p)
            print()
        if readme:
            print("<details open><summary>The case (README.md — agreed too)</summary>\n\n~~~~markdown")
            print(readme.rstrip("\n"))
            print("~~~~\n\n</details>\n")
        print("| | file | sha256 |\n|---|---|---|")
        for k in plan_source.keys(src):
            print("| %s | `%s` | `%s` |" % (k, plan_source.repo_path(src[k]), shas.get(k) or "MISSING"))
        print("\nThe agreement will be of digest `%s` — `aia playbook show %s` prints the same." % (digest[:16], name))
        if rows:
            print("\n| step | who | ensure |\n|---|---|---|")
            for sid, who, ens, kind in rows:
                print("| %s%s | %s | %s |" % ("⤷ " if kind == "recovery" else "", sid, who,
                                              " ".join(ens.split()).replace("|", "\\|")))
        if text is not None:
            print("\n<details><summary>The expanded plan (what the person agrees to)</summary>\n\n~~~~markdown")
            print(text.rstrip("\n"))
            print("~~~~\n\n</details>")
    else:
        if readme:
            print(readme.rstrip("\n"))
            print("=" * 40)
        if text is not None:
            print(text.rstrip("\n"))
            print("-" * 40)
        for k in plan_source.keys(src):
            print("%-8s %s  sha256 %s" % (k, src[k], shas.get(k) or "MISSING"))
        print("digest   %s" % digest)
        width = max([len(r[0]) for r in rows] + [2])
        for sid, who, ens, kind in rows:
            print((" %%-%ds  %%-14s %%s" % width) % (sid, who, " ".join(ens.split())[:100]))
    for p in problems + plan_source.warnings(src):
        print("aia playbook: " + p, file=sys.stderr)
    return 1 if problems else 0


def _new_autorun(name: str, case: str, as_json: bool) -> int:
    """`new --case` of a concept with an `autorun:` block: exit 0 agreed by the standing agreement, 3 a draft, 1 refused."""
    import json
    from . import plan_autorun
    res = plan_autorun.create(config.load(), name, case)
    code = {"agreed": 0, "draft": 3}.get(res["outcome"], 1)
    if as_json:
        print(json.dumps(res, ensure_ascii=False, sort_keys=True))
    elif res["outcome"] == "agreed":
        print("aia playbook: %s agreed by autorun (standing agreement of %s @%s), started by %s — its first steps are announced "
              "to their actors" % (name, res["standing_by"], res["standing"], res["caller"]))
    elif res["outcome"] == "draft":
        print("aia playbook: %s created as a draft — %s\naia playbook: the person agrees it as any run: /playbook agree %s"
              % (name, res["reason"], name), file=sys.stderr)
    else:
        print("aia playbook: refused — %s" % res["reason"], file=sys.stderr)
    return code


def new(name: str, src: str, concept: str = "", values: str = "", case: str = "", as_json: bool = False) -> int:
    if case:
        from . import plan_autorun, plan_source
        csrc, err = plan_source.case_source(case)
        if not csrc:
            return _fail(err, 2)
        name = name or plan_source.case_name(case)
        if not plan_store.valid(name):
            return _fail("bad playbook name %r — [a-z0-9][a-z0-9-]*; give a name: aia playbook new <name> --case <dir>" % name, 2)
        if plan_store.read(name)[0] is not None or plan_store.source(name):
            if as_json:
                import json
                print(json.dumps({"outcome": "refused", "name": name, "reason": "playbook %r exists" % name}))
                return 1
            return _fail("playbook %r exists" % name)
        if csrc.get("concept") and plan_autorun.eligible(config.load(), csrc["concept"]):
            return _new_autorun(name, case, as_json)
        plan_source.write_source(plan_store.path(name), {"case": csrc["case"]}, "")
        print("aia playbook: %s = case %s (values.env, README.md and the concept it names — read in place) — then: "
              "aia playbook check %s; aia playbook show %s" % (name, csrc["case"], name, name))
        return 0
    if not plan_store.valid(name):
        return _fail("bad playbook name %r — [a-z0-9][a-z0-9-]*" % name, 2)
    if plan_store.read(name)[0] is not None or plan_store.source(name):
        return _fail("playbook %r exists" % name)
    if values and not concept:
        from . import plan_source
        concept = plan_source.concept_of(values) or ""
    if concept or values:
        if not (concept and values):
            return _fail("a pair needs both: --concept <file> --values <file>", 2)
        for f in (concept, values):
            if not os.path.isfile(f):
                return _fail("no file %s" % f, 2)
        from . import plan_source
        plan_source.write_source(plan_store.path(name), concept, values)
        print("aia playbook: %s = %s + %s (read in place, not copied) — then: aia playbook check %s; aia playbook show %s"
              % (name, os.path.abspath(concept), os.path.abspath(values), name, name))
        return 0
    text = TEMPLATE
    if src:
        try:
            with open(src, encoding="utf-8", newline="") as f:
                text = f.read()
        except OSError as e:
            return _fail("cannot read %s: %s" % (src, e), 2)
    print("aia playbook: %s — fill it in, then: aia playbook check %s" % (plan_store.write(name, text), name))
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
        concept, rest = _opt(rest, "--concept")
        values, rest = _opt(rest, "--values")
        case, rest = _opt(rest, "--case")
        as_json = "--json" in rest
        rest = [a for a in rest if a != "--json"]
        if len(rest) == 1 or (case and not rest):
            return new(rest[0] if rest else "", src, concept, values, case, as_json)
    if cmd == "check" and len(rest) == 1:
        out = problems(cfg, rest[0])
        for p in out:
            print("aia playbook: " + p, file=sys.stderr)
        if plan_store.valid(rest[0]):
            from . import plan_autorun, plan_source
            for w in plan_source.warnings(plan_store.source(rest[0])):
                print("aia playbook: " + w, file=sys.stderr)
            src = plan_store.source(rest[0])
            if src and src.get("concept"):
                for w in plan_autorun.concept_warnings(cfg, src["concept"]):
                    print("aia playbook: " + w, file=sys.stderr)
        if not out:
            print("aia playbook: %s can be agreed — the person: /playbook agree %s (or aia playbook ask %s)"
                  % (rest[0], rest[0], rest[0]))
        return 1 if out else 0
    if cmd == "verify" and len(rest) == 1:
        return verify(rest[0])
    if cmd == "concepts" and not rest:
        from . import plan_autorun
        return plan_autorun.listing(cfg)
    if cmd == "show" and len(rest) == 2 and rest[0] == "concept":
        from . import plan_autorun
        return plan_autorun.show_concept(cfg, rest[1])
    if cmd == "show" and len([a for a in rest if a != "--full"]) == 1:
        return show([a for a in rest if a != "--full"][0], "--full" in rest)
    if cmd == "render":
        concept, rest = _opt(rest, "--concept")
        values, rest = _opt(rest, "--values")
        nm, rest = _opt(rest, "--name")
        fmt, rest = _opt(rest, "--format")
        case, rest = _opt(rest, "--case")
        if not rest and fmt in ("", "text", "md"):
            return render(concept, values, nm, fmt or "text", case)
    if cmd == "decide":
        proof, rest = _opt(rest, "--proof")
        if len(rest) == 3:
            ok, text = decide(cfg, rest[0], rest[1], rest[2], proof)
            print("aia playbook: " + text, file=sys.stdout if ok else sys.stderr)
            return 0 if ok else 1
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
    if cmd == "take":
        why, rest = _opt(rest, "--why")
        if len(rest) == 2:
            return take(cfg, rest[0], rest[1], why)
    if cmd == "stop":
        why, rest = _opt(rest, "--why")
        if len(rest) == 2:
            return stop(cfg, rest[0], rest[1], why)
    if cmd == "ask" and len(rest) in (1, 2):
        return ask(cfg, rest[0]) if len(rest) == 1 else ask_step(cfg, rest[0], rest[1])
    if cmd == "watch" and not rest:
        from . import plan_handover
        for name, what, step, how in plan_handover.watch(cfg):
            print("aia playbook: %s %s step %s → %s" % (name, what, step, how or "nowhere"))
        return 0
    if cmd == "thread" and len(rest) == 1:
        from . import plan_handover
        root = plan_handover.ensure_thread(cfg, rest[0])
        if not root:
            return _fail("no thread: the ai-most bridge is not installed or did not answer")
        print("aia playbook: thread %s" % root)
        return 0
    print(__doc__, file=sys.stderr if cmd else sys.stdout)
    return 2


# the person ---------------------------------------------------------------------------------------------------------

PROMPT = re.compile(r"^\s*/(?:(?P<plug>ai-most-agents:)?(?P<cmd>playbook\s+agree|agree)\s+"
                    r"([a-z0-9][a-z0-9-]*)(?:\s+(\d+|[a-z][a-z0-9-]*(?:\[[^\]\s]+\])?)(?:\s+(yes|no))?)?)\s*$")
AUTORUN = re.compile(r"^\s*/(?P<plug>ai-most-agents:)?playbook\s+autorun\s+([^\s]+)(?:\s+(off))?\s*$")
PREFIX_AUTORUN = "⚙️ /playbook autorun: "
PREFIX = "⚙️ /playbook agree: "
PREFIX_OLD = "⚙️ /agree: "
DEPRECATED = ("\n(Note: /agree is deprecated — the command is /playbook agree now; the alias goes away in the next "
              "release.)")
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
    rec = {"ev": "approve", "by": by, "via": via, "sid": sid, "sha": sha}
    src = plan_store.source(name)
    if src:  # which files were read: `show` names the one that changes later
        from . import plan_source
        shas = plan_source.files(src)
        rec["files"] = {k: {"path": src[k], "sha": shas[k]} for k in plan_source.keys(src)}
    plan_store.append(name, rec)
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
            _log("%s step %s go by %s via %s" % (name, s["num"], by, via))
            _after_mark(cfg, name)
            return True, "go for step %s of %s (%s may start it now)" % (s["num"], name, s["who"])
        return False, "step %s is %s's, not a person's — its actor marks it" % (s["num"], s["who"])
    missing = _waits_for(st, s)
    if missing:
        return False, "step %s waits for step %s" % (s["num"], ", ".join(str(a) for a in missing))
    if st["marks"][s["num"]] == "done":
        return True, "step %s is already done" % s["num"]
    plan_store.append(name, {"ev": "done", "step": s["num"], "by": by, "via": via, "sha": sha,
                             "sfp": plan_store.step_fp(s), "proof": "%s: ok from %s" % (via, by)})
    _log("%s step %s ok by %s via %s" % (name, s["num"], by, via))
    _after_mark(cfg, name)
    return True, "step %s of %s done (ok from %s)" % (s["num"], name, by)


def handle_prompt(data: dict) -> Optional[str]:
    """UserPromptSubmit: `/playbook agree <name> …` (or, for one release, `/agree <name> …`) typed by the person;
    None — not this command. `/playbook free` and any other sub-word are not the hook's: they reach the skill."""
    a = AUTORUN.match(data.get("prompt") or "")
    if a:
        cfg = config.load(data.get("cwd") or None)
        from . import plan_autorun, session_config
        if not a.group("plug") and session_config.bare_name_taken(cfg["_root"], "playbook"):
            return None
        why = plan_autorun.not_a_person_session(data.get("session_id") or "")
        if why:
            return PREFIX_AUTORUN + "refused — " + why + RELAY
        ok, text = plan_autorun.person_verb(cfg, a.group(2), bool(a.group(3)), data.get("session_id") or "", _person(cfg),
                                            data.get("cwd") or "")
        return PREFIX_AUTORUN + text + RELAY
    m = PROMPT.match(data.get("prompt") or "")
    if not m:
        return None
    cfg = config.load(data.get("cwd") or None)
    from . import session_config
    new = m.group("cmd").startswith("playbook")
    if not m.group("plug") and session_config.bare_name_taken(cfg["_root"], "playbook" if new else "agree"):
        return None
    name, n = m.group(3), m.group(4)
    by = _person(cfg)
    try:
        if n and m.group(5):
            ok, text = decide(cfg, name, n, m.group(5), "", "terminal", by)
        elif n:
            ok, text = person_ok(cfg, name, n, "terminal", by)
        else:
            ok, text = approve(cfg, name, "terminal", data.get("session_id") or "", by)
    except ValueError as e:
        text = str(e)
    return (PREFIX + text + RELAY) if new else (PREFIX_OLD + text + DEPRECATED + RELAY)


def ask(cfg: dict, name: str) -> int:
    """Ask the person to agree through the bridge's owner confirmation."""
    import json
    import subprocess
    from . import deliver
    bridge = chat_bridge(cfg)
    if not bridge:
        return _fail("no bridge: the person agrees in the terminal — /playbook agree %s" % name)
    out = problems(cfg, name)
    if out:
        return _fail("cannot be agreed yet:\n- " + "\n- ".join(out))
    text, plan, sha, st = load(name)
    if st["current"]:
        print("aia playbook: %s is already agreed (@%s)" % (name, sha[:8]))
        return 0
    spec = {"do": "agree to playbook %s @%s: %s" % (name, sha[:8], plan["title"]),
            "why": plan["goal"],
            "steps": ["%s. %s — %s; done when: %s; if not: %s" % (s["num"], s["what"], s["who"], s["done"],
                                                               s["if_not"]["kind"] + (" %d" % s["if_not"]["n"]
                                                                                      if s["if_not"]["n"] else ""))
                      for s in plan["steps"]],
            "keeps": "anything not in the plan still asks; any edit of the plan withdraws the agreement",
            "rollback": "aia playbook stop %s <step> --why \"…\" stops it at any step" % name}
    try:
        p = subprocess.run([bridge, "confirm", "--spec", "-"], input=json.dumps(spec, ensure_ascii=False),
                           capture_output=True, text=True, timeout=float((cfg.get("playbook") or {}).get("ask_timeout")
                                                                         or 3600))
    except (OSError, subprocess.SubprocessError) as e:
        return _fail("the bridge did not answer: %s" % e)
    if p.returncode != 0:
        return _fail("not agreed (%s)" % ((p.stdout or p.stderr).strip() or "declined"))
    if plan_store.digest(name, plan_store.read(name)[0] or "") != sha:  # the agreement's own digest (a case: its files)
        return _fail("the plan changed while the person was asked — not agreed; ask again")
    ok, msg = approve(cfg, name, "chat", os.environ.get("CLAUDE_CODE_SESSION_ID", ""), _person(cfg))
    print("aia playbook: " + msg)
    return 0 if ok else 1


def ask_step(cfg: dict, name: str, n: str) -> int:
    """The ok of a person's step (the yes/no of a person's condition) asked in the chat, with the answer written into
    THIS journal by the waiting call — the writer is the one who waits. A plan running on a machine where the person
    has no session (the plan's journal is local to it) is therefore marked on the machine its journal lives on: the
    bridge never writes to a plan store and the answer needs no addressing. The exit code of `aimost confirm` is the
    press itself: 0 — yes, 1 — no, 2 — no answer in time (nothing is then marked)."""
    import json
    import subprocess
    bridge = chat_bridge(cfg)
    if not bridge:
        return _fail("no bridge: the person answers in the terminal — /playbook agree %s %s" % (name, n))
    try:
        text, plan, sha, st = load(name)
    except ValueError as e:
        return _fail(str(e))
    if not st["current"]:
        return _fail(_agreement_line(st))
    s = _step(plan, n)
    if not s:
        return _fail("no step %s in playbook %s" % (n, name))
    if s["who"] not in people(cfg):
        return _fail("step %s is %s's, not a person's — its actor marks it" % (s["num"], s["who"]))
    cond = s.get("kind") == "if"
    spec = {"do": ("the answer of condition %s of playbook %s (@%s): %s" if cond else
                   "the ok of step %s of playbook %s (@%s): %s") % (s["num"], name, sha[:8], s["what"]),
            "why": ("condition %s is decided by %s (a person); done when: %s" if cond else
                    "step %s is %s's (a person's step); done when: %s") % (s["num"], s["who"], s["done"]),
            "steps": (["yes — the then-branch runs; no — the otherwise branch"] if cond else
                      [s["what"], "done when: " + s["done"]]),
            "keeps": "every other step of the plan stays as agreed",
            "rollback": "aia playbook stop %s %s --why \"…\" stops the plan at any step" % (name, s["num"])}
    timeout = float((cfg.get("playbook") or {}).get("ask_timeout") or 3600)
    try:
        p = subprocess.run([bridge, "confirm", "--spec", "-", "--timeout", "%d" % timeout],
                           input=json.dumps(spec, ensure_ascii=False), capture_output=True, text=True,
                           timeout=timeout + 60)
    except (OSError, subprocess.SubprocessError) as e:
        return _fail("the bridge did not answer: %s" % e)
    press = {0: "yes", 1: "no", 2: ""}.get(p.returncode)
    if press is None:
        return _fail((p.stdout or p.stderr).strip() or "the bridge refused (code %d)" % p.returncode)
    if press == "":
        return _fail("no answer in time — nothing is marked; ask again when %s is ready" % s["who"])
    if press == "no" and not cond:
        return _fail("step %s declined by %s — it stays ⏳ until %s is ready" % (s["num"], s["who"], s["who"]))
    if cond:
        ok, msg = decide(cfg, name, str(s["num"]), "yes" if press == "yes" else "no", "", "chat", _person(cfg))
    else:
        ok, msg = person_ok(cfg, name, str(s["num"]), "chat", _person(cfg))
    print("aia playbook: " + msg, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1
