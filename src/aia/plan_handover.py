"""Hand the work of an agreed plan over (plan spec: "The tool hands the work over").

After every mark: each step that may start now is announced to its actor once; a person's step, a stop and the end of
the plan go to the person once. Once = a `notified` record per (what, step, sha) in the journal.
"""

from __future__ import annotations

import subprocess
from typing import Optional

from . import claude, deliver, plan, plan_store, recipe, state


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


def to_actor(cfg: dict, actor: str, text: str) -> str:
    """How the text reached the actor: aimost | pane | resume | started | ""."""
    log = lambda m: _log("handover %s: %s" % (actor, m))
    row = _row_of(actor)
    if row:
        return deliver.deliver(cfg, row, text, log, sender="aia-plan")
    bridge = deliver.aimost()
    if bridge:
        try:
            if subprocess.run([bridge, "inbox", "put", actor, text, "--from", "aia-plan", "--kind", "message"],
                              capture_output=True, timeout=20).returncode == 0:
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


def to_person(cfg: dict, text: str, agreed: dict) -> str:
    """The person: the bridge's DM, else a line in the session where the plan was agreed."""
    bridge = deliver.aimost()
    if bridge:
        try:
            if subprocess.run([bridge, "post", "--channel", "dm", text], capture_output=True,
                              timeout=30).returncode == 0:
                return "aimost"
        except (OSError, subprocess.SubprocessError):
            pass
    sid = (agreed or {}).get("sid") or ""
    row = claude.by_sid(sid) if sid else None
    if row:
        return deliver.deliver(cfg, row, text, lambda m: _log("handover person: " + m), sender="aia-plan")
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
    out = []

    def once(what, step, how_fn):
        if (what, step) in done_before:
            return
        how = how_fn()
        plan_store.append(name, {"ev": "notified", "what": what, "step": step, "sha": sha, "how": how})
        out.append((what, step, how))

    for s in plan.ready(p, st):
        n = s["num"]
        if s["who"] in people:
            msg = ("plan %s, step %d «%s» is yours: %s. When it is so — type /agree %s %d"
                   % (name, n, s["what"], s["done"], name, n))
            once("person", n, lambda: to_person(cfg, msg, st["agreed"]))
        else:
            msg = ("plan %s, step %d «%s» is yours — aia plan start %s %d. Done when: %s. The plan is agreed: do it "
                   "without asking; anything not in it — aia plan stop and ask." % (name, n, s["what"], name, n,
                                                                                 s["done"]))
            once("actor", n, lambda: to_actor(cfg, s["who"], msg))
    for s in p["steps"]:
        n = s["num"]
        if st["marks"][n] == "stop":
            msg = ("plan %s stopped at step %d «%s» (%s): %s. What next? Edit the plan and /agree %s again, or leave it "
                   "stopped." % (name, n, s["what"], s["who"], st["why"][n], name))
            once("stop", n, lambda: to_person(cfg, msg, st["agreed"]))
    if st["status"] == "done":
        once("done", 0, lambda: to_person(cfg, "plan %s is done: %s" % (name, p["goal"]), st["agreed"]))
    return out
