"""Hand the work of an agreed plan over (playbook spec: "The tool hands the work over").

After every mark: each step that may start now is announced to its actor once; a person's step, a stop and the end of
the plan go to the person once. Once = a `notified` record per (what, step, sha) in the journal.
"""

from __future__ import annotations

import re
import subprocess
from typing import Optional

from . import claude, deliver, plan, plan_format, plan_store, recipe, state


def _log(msg: str) -> None:
    state.log("plan", msg)


def _notified(recs: list, sha: str) -> set:
    return {(r.get("what"), r.get("step")) for r in recs if r.get("ev") == "notified" and r.get("sha") == sha}


def _row_of(actor: str) -> Optional[dict]:
    """A live session that is the actor: by name, else one whose role (recipe) is the actor."""
    rows = claude.by_name(actor)
    if rows:
        return rows[0]
    for r in claude.agents():
        if not r.get("status") or not r.get("name"):
            continue
        rec = recipe.read(r["name"])
        if rec and rec.get("agent") == actor:
            return r
    return None


def announce(cfg: dict, once, what: str, step, who: str, text: str) -> None:
    """A ready step goes to its actor; with several performers — to each of the live ones once (a dead session is not
    started for a notice); none live — to the first listed, who is started for it as for a one-name step."""
    names = plan_format.performers(who)
    if len(names) == 1:
        once(what, step, lambda: to_actor(cfg, who, text))
        return
    for x in [n for n in names if _row_of(n)] or names[:1]:
        once("%s:%s" % (what, x), step, lambda x=x: to_actor(cfg, x, text))


def taken(cfg: dict, name: str, plan_: dict, s: dict, previous: str, now: str, why: str) -> None:
    """After a take: the previous holder (only if its session is alive — never start a dead one) and the curator."""
    msg = "playbook %s: step %s «%s» was taken over by %s (%s). Stop at once — it is not yours any more." % (
        name, s["num"], s["what"], now, why)
    if previous and _row_of(previous):
        to_actor(cfg, previous, msg)
    cur = plan_.get("curator")
    if cur:
        to_actor(cfg, cur, "[curator] " + msg)


def to_actor(cfg: dict, actor: str, text: str) -> str:
    """How the text reached the actor: aimost | pane | resume | started | ""."""
    log = lambda m: _log("handover %s: %s" % (actor, m))
    row = _row_of(actor)
    if row:
        return deliver.deliver(cfg, row, text, log, sender="aia-plan", use_bridge=bool(plan.chat_bridge(cfg)))
    bridge = plan.chat_bridge(cfg)
    if bridge:
        try:
            if subprocess.run([bridge, "inbox", "put", actor, text, "--from", "aia-plan", "--kind", "message"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=20).returncode == 0:
                # the inbox wakes a known role itself; a session that is not running gets it on start
                return "aimost"
        except (OSError, subprocess.SubprocessError):
            pass
    import io
    from contextlib import redirect_stderr, redirect_stdout
    from . import tab
    buf = io.StringIO()
    try:
        with redirect_stdout(buf), redirect_stderr(buf):
            rc = tab.main(["bg", actor, text])
        log("tab bg: " + " | ".join(l for l in buf.getvalue().splitlines() if l))
        if rc == 0:
            return "started"
    except Exception as e:  # a role that cannot be started is logged, the mark stays
        log("cannot start: %r" % e)
    return ""


def thread_of(name: str) -> str:
    root = ""
    for r in plan_store.journal(name):
        if r.get("ev") == "thread" and r.get("root"):
            root = r["root"]
    return root


def ensure_thread(cfg: dict, name: str) -> str:
    """The plan's chat thread: created once (the bridge), the curator and every actor follow it. "" — no bridge."""
    root = thread_of(name)
    bridge = plan.chat_bridge(cfg)
    if root or not bridge:
        return root
    text, p, sha, st = plan.load(name)
    head = "playbook %s — %s%s\nGoal: %s\n%s" % (name, p["title"], plan.origin(st), p["goal"], "\n".join(
        "%s. %s — %s" % (s["num"], s["what"], s["who"]) for s in p["steps"]))
    try:
        out = subprocess.run([bridge, "post", "--new-thread", head], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    ids = re.findall(r"\b[a-z0-9]{26}\b", out.stdout or "")
    if out.returncode != 0 or not ids:
        _log("thread %s: not created: %s" % (name, (out.stdout or out.stderr).strip()[:200]))
        return ""
    root = ids[-1]
    plan_store.append(name, {"ev": "thread", "root": root, "sha": sha})
    for who in sorted({x for s in p["steps"] for x in plan_format.performers(s["who"])} - plan.people(cfg) | ({p["curator"]} if p.get("curator")
                                                                           else set())):
        try:
            subprocess.run([bridge, "inbox", "follow", who, root], stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            pass
    return root


def to_person(cfg: dict, text: str, agreed: dict, root: str = "") -> str:
    """The person: the plan's thread, else the bridge's DM, else a line in the session where the plan was agreed."""
    bridge = plan.chat_bridge(cfg)
    if bridge:
        try:
            where = ["--thread", root] if root else ["--channel", "dm"]
            if subprocess.run([bridge, "post"] + where + [text], stdin=subprocess.DEVNULL, capture_output=True, timeout=30).returncode == 0:
                return "aimost"
        except (OSError, subprocess.SubprocessError):
            pass
    sid = (agreed or {}).get("sid") or ""
    row = claude.by_sid(sid) if sid else None
    if row:
        return deliver.deliver(cfg, row, text, lambda m: _log("handover person: " + m), sender="aia-plan",
                               use_bridge=bool(plan.chat_bridge(cfg)))
    _log("handover person: nowhere to say: " + text)
    return ""


def notify(cfg: dict, name: str) -> list:
    """Announce what is due now; returns [(what, step, how)]."""
    text, p, sha, st = plan.load(name)
    if not st["current"]:
        return []
    recs = plan_store.journal(name)
    done_before = _notified(recs, sha)
    people = plan.people(cfg)
    root = thread_of(name)
    curator = p.get("curator") or ""
    out = []
    person = lambda msg: (lambda: to_person(cfg, msg + plan.origin(st), st["agreed"], root))

    def once(what, step, how_fn):
        if (what, step) in done_before:
            return
        how = how_fn()
        plan_store.append(name, {"ev": "notified", "what": what, "step": step, "sha": sha, "how": how})
        out.append((what, step, how))

    for s in plan.ready(p, st):
        n = s["num"]
        if s.get("kind") == "if":
            if s["who"] in people:
                msg = ("playbook %s, condition %s is yours: %s — type /playbook agree %s %s yes or /playbook agree %s %s no"
                       % (name, n, s["done"], name, n, name, n))
                once("person", n, person(msg))
            else:
                msg = ("playbook %s, condition %s is yours: %s. Check it and answer once — aia playbook decide %s %s yes|no "
                       "--proof \"<what the answer rests on>\"." % (name, n, s["done"], name, n))
                announce(cfg, once, "actor", n, s["who"], msg)
            continue
        if s["who"] in people:
            msg = ("playbook %s, step %s «%s» is yours: %s. When it is so — type /playbook agree %s %s"
                   % (name, n, s["what"], s["done"], name, n))
            once("person", n, person(msg))
        else:
            msg = ("playbook %s, step %s «%s» is yours — aia playbook start %s %s. Done when: %s. The plan is agreed: do it "
                   "without asking; anything not in it — aia playbook stop and ask." % (name, n, s["what"], name, n,
                                                                                 s["done"]))
            if s.get("confirm") == "yes":
                msg += " This step is marked Confirm: `aia playbook start` asks the person for the go first."
            announce(cfg, once, "actor", n, s["who"], msg)
            go = [r for r in recs if r.get("ev") == "go" and r.get("step") == n and r.get("sha") == sha]
            if s.get("confirm") == "yes" and go and plan.go_given(name, n, sha):
                key = "%s:%s" % (n, go[-1].get("ts") or go[-1].get("t"))
                gmsg = ("playbook %s, step %s «%s»: the person gave the go — aia playbook start %s %s now, and do it without "
                        "asking." % (name, n, s["what"], name, n))
                announce(cfg, once, "go", key, s["who"], gmsg)
    for s in p["steps"]:
        n = s["num"]
        if s.get("kind") == "recovery" and st["marks"][n] == "done":  # rolled back by a recovery step
            msg = ("playbook %s: recovery %s done (%s) — the plan is rolled back and stopped. What next? Edit the plan and "
                   "/playbook agree %s again, or leave it stopped." % (name, n, st["why"][n], name))
            if curator:
                once("recovered", n, lambda: to_actor(cfg, curator, "[curator] " + msg))
            else:
                once("recovered", n, person(msg))
        if st["marks"][n] == "stop" and s["if_not"].get("kind") == "run" and \
                st["why"][n].startswith("failed → recovery"):
            rec = s["if_not"]["run"]
            msg = ("playbook %s: step %s «%s» (%s) %s — recovery %s runs now; you are told when it is done."
                   % (name, n, s["what"], s["who"], st["why"][n], rec))
            if curator:
                once("stop", n, lambda: to_actor(cfg, curator, "[curator] " + msg))
            else:
                once("stop", n, person(msg))
            continue
        if st["marks"][n] == "stop":
            msg = ("playbook %s stopped at step %s «%s» (%s): %s. What next? Edit the plan and /playbook agree %s again, or leave it "
                   "stopped." % (name, n, s["what"], s["who"], st["why"][n], name))
            if curator:  # the curator looks into it and brings the person the options
                once("stop", n, lambda: to_actor(cfg, curator, "[curator] " + msg + " Find the cause in the journal "
                                                 "(aia playbook show %s) and bring the person the options with buttons."
                                                 % name))
            else:
                once("stop", n, person(msg))
    if curator:  # every mark of the agreed content
        for r in recs:
            if r.get("sha") == sha and r.get("ev") in ("start", "done", "fail", "rolled-back", "go", "decide"):
                key = "%s:%s:%s" % (r["ev"], r.get("step"), r.get("ts") or r.get("t"))
                once("mark", key, lambda r=r: to_actor(cfg, curator, "[curator] playbook %s: step %s %s by %s%s" % (
                    name, r.get("step"), r["ev"], r.get("by"), (": " + (r.get("proof") or r.get("why") or ""))
                    if (r.get("proof") or r.get("why")) else "")))
    if st["status"] == "done":
        once("done", 0, person("playbook %s is done: %s" % (name, p["goal"])))
    return out


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def autorun_started(cfg: dict, name: str, caller: str, values: dict, std: dict) -> str:
    """A run was agreed by the standing agreement: its first steps go to their actors, the person gets one line after the
    fact (the plan's thread, else the bridge's DM, else the session where the standing agreement was given)."""
    root = ensure_thread(cfg, name)
    plan._after_mark(cfg, name)
    st = plan.load(name)[3]
    text = _one_line("playbook %s started by autorun (%s; %s) — standing agreement of %s @%s; stop it: aia playbook stop %s "
                     "<step> --why \"…\"" % (name, caller, ", ".join("%s=%s" % kv for kv in values.items()),
                                              std.get("by"), (std.get("digest") or "")[:8], name))
    how = to_person(cfg, text, {"sid": std.get("sid")}, root)
    plan_store.append(name, {"ev": "notified", "what": "autorun", "step": 0, "sha": (st["agreed"] or {}).get("sha"), "how": how})
    return how


def autorun_draft_notice(cfg: dict, name: str, concept: str, caller: str, reason: str, std: dict, period: int) -> str:
    """One line per period for the drafts of a concept (not one per draft)."""
    text = _one_line("autorun draft of concept %s: %s, created by %s, waits for you — %s. Further drafts of this concept are not "
                     "announced for %ds; aia playbook ls lists them." % (concept, name, caller, reason, period))
    return to_person(cfg, text, {"sid": (std or {}).get("sid")}, "")


def watch(cfg: dict) -> list:
    """One pass over all plans: a step running longer than its Within (or plan.step_within) is told once to the
    curator, else to the person. Returns [(plan, "overdue", step, how)]."""
    out = []
    default = plan_format.seconds((cfg.get("playbook") or {}).get("step_within") or "4h") or 4 * 3600
    for name in plan_store.names():
        try:
            text, p, sha, st = plan.load(name)
        except ValueError:
            continue
        if not st["current"]:
            continue
        recs = plan_store.journal(name)
        seen = _notified(recs, sha)
        root = thread_of(name)
        for s in p["steps"]:
            n = s["num"]
            if st["marks"][n] != "run":
                continue
            limit = plan_format.seconds(s.get("within") or "") or default
            if state.now() - st["started"][n] <= limit:
                continue
            key = "%s:%s" % (n, st["started"][n])
            if ("overdue", key) in seen:
                continue
            msg = ("playbook %s: step %s «%s» (%s) runs longer than %s. Ask the actor what is going on; no answer — "
                   "bring it to the person." % (name, n, s["what"], s["who"], s.get("within") or "the default"))
            if p.get("curator"):
                how = to_actor(cfg, p["curator"], "[curator] " + msg)
            else:
                how = to_person(cfg, msg, st["agreed"], root)
            plan_store.append(name, {"ev": "notified", "what": "overdue", "step": key, "sha": sha, "how": how})
            out.append((name, "overdue", n, how))
    return out
