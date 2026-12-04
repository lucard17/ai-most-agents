"""Playbooks on disk and their journal (playbook spec: "The journal is the record").

  {data}/playbooks/<name>/plan.md        the playbook (Markdown, see plan_format; the file name did not change)
  {data}/playbooks/<name>/journal.jsonl  append-only: {"t", "ev", "step", "by", "sid", "sha", "sfp", "via", "proof"|"why"}

ev: approve (the person) · start · done · fail · rolled-back · stop · notified. `fold` turns the journal into the state.
The store root is moved once, on first touch, from the old `{data}/plans/` (the rename to playbook): the directory
changes its name, the journals are never rewritten.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import List, Optional, Tuple

from . import plan_format, state

NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MARKS = {"wait": "⏳", "run": "▶", "done": "✅", "stop": "⛔", "rollback": "↩", "skip": "⏭", "off": "·"}
DONE = ("done", "skip")  # what counts as done for After and for the end of the plan


def valid(name: str) -> bool:
    return bool(NAME.match(name or ""))


def root() -> str:
    """`{data}/playbooks`, moved once (on first touch) from the old `{data}/plans/` root."""
    base = state.data_dir()
    new, old = os.path.join(base, "playbooks"), os.path.join(base, "plans")
    if not os.path.exists(new) and os.path.isdir(old):
        try:
            os.rename(old, new)  # another process may have just migrated (ENOTEMPTY — nothing lost either way)
        except OSError:
            pass
    os.makedirs(new, mode=0o700, exist_ok=True)
    return new


def path(name: str, *parts: str) -> str:
    return os.path.join(root(), name, *parts)


def names() -> List[str]:
    base = root()
    return sorted(n for n in os.listdir(base) if valid(n) and (os.path.isfile(os.path.join(base, n, "plan.md")) or
                                                                os.path.isfile(os.path.join(base, n, "source.json"))))


def source(name: str) -> Optional[dict]:
    from . import plan_source
    return plan_source.read_source(path(name))


import contextlib


@contextlib.contextmanager
def locked(name: str):
    """One writer at a time for a playbook: read, check and append are one step (two performers start at once)."""
    import fcntl
    os.makedirs(path(name), mode=0o700, exist_ok=True)
    with open(os.path.join(path(name), ".lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def digest(name: str, text: str) -> str:
    """What the agreement is of: sha256 of plan.md, or for a concept + values pair the digest of both files."""
    from . import plan_source
    src = source(name)
    return plan_source.digest(src, plan_source.files(src)) if src else plan_format.sha(text)


def read(name: str) -> Tuple[Optional[str], Optional[dict], List[str]]:
    src = source(name)
    if src:
        from . import plan_source
        text, hard, problems = plan_source.build(src, name)
        if text is None:
            return None, None, hard
        plan, errors = plan_format.parse(text)
        if plan is not None:
            plan["source_problems"] = problems
        return text, plan, errors
    try:
        with open(path(name, "plan.md"), encoding="utf-8", newline="") as f:
            text = f.read()
    except OSError:
        return None, None, ["no playbook %r" % name]
    plan, errors = plan_format.parse(text)
    return text, plan, errors


def write(name: str, text: str) -> str:
    d = path(name)
    os.makedirs(d, mode=0o700, exist_ok=True)
    p = os.path.join(d, "plan.md")
    with open(p + ".tmp", "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(p + ".tmp", p)
    return p


def append(name: str, rec: dict) -> dict:
    rec = dict(rec, t=time.strftime("%Y-%m-%dT%H:%M:%S%z"), ts=state.now())
    os.makedirs(path(name), mode=0o700, exist_ok=True)
    with open(path(name, "journal.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def journal(name: str) -> List[dict]:
    out = []
    try:
        with open(path(name, "journal.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def step_fp(step: dict) -> str:
    """The fingerprint of one step's content — what a mark carries across an edit of the rest of the plan."""
    return plan_format.sha(json.dumps(step, sort_keys=True, ensure_ascii=False))


def fold(plan: dict, recs: List[dict], current_sha: str) -> dict:
    """{"agreed": the last approve or None, "current": it is of the current content, "marks": {num: mark},
    "rounds": {num: failed fix rounds}, "why": {num: last reason/proof}, "status": draft|changed|agreed|running|stopped|done}.
    A record counts under the agreement of its sha; after the plan was edited and agreed again, a record of a step
    whose text the edit did not touch counts too — by the step's fingerprint (``sfp``)."""
    steps = {s["num"]: s for s in plan["steps"]}
    fps = {n: step_fp(s) for n, s in steps.items()}
    # a recovery step is off until a failure sends there (`else run <id>`)
    marks = {n: "off" if s.get("kind") == "recovery" else "wait" for n, s in steps.items()}
    decided = {}
    rounds = {n: 0 for n in steps}
    why = {n: "" for n in steps}
    started = {n: 0.0 for n in steps}
    holder = {}  # step with several performers → {"by", "as"} of the session that started or took it
    agreed = None
    for r in recs:
        if r.get("ev") == "approve":
            agreed = r
    current = bool(agreed and agreed.get("sha") == current_sha)
    if agreed:
        for r in recs:
            n, ev = r.get("step"), r.get("ev")
            if n not in steps:
                continue
            if r.get("sha") != agreed.get("sha") and r.get("sfp") != fps.get(n):
                continue  # edited and re-agreed: only a step of the same text keeps its marks
            listed = len(plan_format.performers(steps[n]["who"])) > 1
            if listed and ev in ("done", "fail", "stop", "rolled-back") and n in holder and marks[n] in ("run", "rollback") \
                    and r.get("as") != holder[n].get("as"):
                continue  # a step with several performers: only its holder marks it
            if ev == "start" and marks[n] == "run":
                continue  # the first start holds the step
            if ev == "take":
                if listed and marks[n] in ("run", "rollback"):
                    holder[n] = {"by": r.get("by"), "as": r.get("as")}
                    started[n] = float(r.get("ts") or 0)
                continue
            if ev == "decide" and n in decided:
                continue  # the first decision of a condition stands
            if ev == "start":
                marks[n] = "run"
                started[n] = float(r.get("ts") or 0)
                holder[n] = {"by": r.get("by"), "as": r.get("as")}
            elif ev == "done":
                marks[n], why[n] = "done", r.get("proof") or ""
            elif ev == "stop":
                marks[n], why[n] = "stop", r.get("why") or ""
            elif ev == "rolled-back":
                marks[n], why[n] = "stop", "rolled back: " + (r.get("why") or why[n])
            elif ev == "decide":
                marks[n], why[n] = "done", "%s: %s" % (r.get("value"), r.get("proof") or "")
                decided[n] = r.get("value")
            elif ev == "fail":
                kind, limit = steps[n]["if_not"]["kind"], steps[n]["if_not"]["n"]
                why[n] = r.get("why") or ""
                if kind == "run":
                    target = steps[n]["if_not"]["run"]
                    marks[n], why[n] = "stop", "failed → recovery %s: %s" % (target, why[n])
                    if marks.get(target) == "off":
                        marks[target] = "wait"
                    continue
                if kind == "fix":
                    rounds[n] += 1
                    if rounds[n] > limit:
                        marks[n], why[n] = "stop", "%d rounds, limit %d: %s" % (rounds[n], limit, why[n])
                    else:
                        marks[n] = "wait"
                elif kind == "rollback":
                    marks[n] = "rollback"
                else:
                    marks[n] = "stop"
    for s in plan["steps"]:  # the branch not taken (an outer one skipped — this one too; ifs precede their bodies)
        b = s.get("branch")
        if b and marks[s["num"]] == "wait":
            ifid, side = b
            if marks.get(ifid) == "skip" or (ifid in decided and decided[ifid] != ("yes" if side == "then" else "no")):
                marks[s["num"]] = "skip"
    if not agreed:
        status = "draft"
    elif not current:
        status = "changed"
    elif any(m == "stop" for m in marks.values()):
        status = "stopped"
    elif marks and all(m in DONE + ("off",) for m in marks.values()):
        status = "done"
    elif any(m in ("run", "done", "rollback", "skip") for m in marks.values()):
        status = "running"
    else:
        status = "agreed"
    return {"agreed": agreed, "current": current, "marks": marks, "rounds": rounds, "why": why, "started": started,
            "status": status, "decided": decided, "holder": holder}
