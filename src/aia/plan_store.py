"""Plans on disk and their journal (plan spec: "The journal is the record").

  {data}/plans/<name>/plan.md        the plan (Markdown, see plan_format)
  {data}/plans/<name>/journal.jsonl  append-only: {"t", "ev", "step", "by", "sid", "sha", "via", "proof"|"why"}

ev: approve (the person) · start · done · fail · rolled-back · stop · notified. `fold` turns the journal into the state.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import List, Optional, Tuple

from . import plan_format, state

NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
MARKS = {"wait": "⏳", "run": "▶", "done": "✅", "stop": "⛔", "rollback": "↩"}


def valid(name: str) -> bool:
    return bool(NAME.match(name or ""))


def path(name: str, *parts: str) -> str:
    return os.path.join(state.data_dir("plans"), name, *parts)


def names() -> List[str]:
    base = state.data_dir("plans")
    return sorted(n for n in os.listdir(base) if valid(n) and os.path.isfile(os.path.join(base, n, "plan.md")))


def read(name: str) -> Tuple[Optional[str], Optional[dict], List[str]]:
    try:
        with open(path(name, "plan.md"), encoding="utf-8", newline="") as f:
            text = f.read()
    except OSError:
        return None, None, ["no plan %r" % name]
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


def fold(plan: dict, recs: List[dict], current_sha: str) -> dict:
    """{"agreed": the last approve or None, "current": it is of the current content, "marks": {num: mark},
    "rounds": {num: failed fix rounds}, "why": {num: last reason/proof}, "status": draft|changed|agreed|running|stopped|done}.
    Marks count only for the agreed content (records with its sha)."""
    steps = {s["num"]: s for s in plan["steps"]}
    marks = {n: "wait" for n in steps}
    rounds = {n: 0 for n in steps}
    why = {n: "" for n in steps}
    started = {n: 0.0 for n in steps}
    agreed = None
    for r in recs:
        if r.get("ev") == "approve":
            agreed = r
    current = bool(agreed and agreed.get("sha") == current_sha)
    if agreed:
        for r in recs:
            n, ev = r.get("step"), r.get("ev")
            if r.get("sha") != agreed.get("sha") or n not in steps:
                continue
            if ev == "start":
                marks[n] = "run"
                started[n] = float(r.get("ts") or 0)
            elif ev == "done":
                marks[n], why[n] = "done", r.get("proof") or ""
            elif ev == "stop":
                marks[n], why[n] = "stop", r.get("why") or ""
            elif ev == "rolled-back":
                marks[n], why[n] = "stop", "rolled back: " + (r.get("why") or why[n])
            elif ev == "fail":
                kind, limit = steps[n]["if_not"]["kind"], steps[n]["if_not"]["n"]
                why[n] = r.get("why") or ""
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
    if not agreed:
        status = "draft"
    elif not current:
        status = "changed"
    elif any(m == "stop" for m in marks.values()):
        status = "stopped"
    elif marks and all(m == "done" for m in marks.values()):
        status = "done"
    elif any(m in ("run", "done", "rollback") for m in marks.values()):
        status = "running"
    else:
        status = "agreed"
    return {"agreed": agreed, "current": current, "marks": marks, "rounds": rounds, "why": why, "started": started,
            "status": status}
