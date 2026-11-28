"""The format of an agreed plan (plan spec, "Format") — parse and check, pure functions.

  # Plan: <title>
  Goal: <one sentence>
  | # | Step | Who | After | Done when | If not |
  |---|------|-----|-------|-----------|--------|
  | 1 | …    | <actor> | <n, n> | <checkable> | fix <N> | rollback | stop [: text] |
"""

from __future__ import annotations

import hashlib
import re
from typing import Dict, Iterable, List, Optional, Tuple

COLUMNS = ["#", "Step", "Who", "After", "Done when", "If not"]
IF_NOT = re.compile(r"^(fix\s+(\d+)|rollback|stop)\s*(?::\s*(.*))?$", re.I)
CHECKABLE = re.compile(r"\d|https?://|`[^`]+`")
UNCHECKABLE = "step %d: 'Done when' cannot be checked — give a number, a link, a command or a state"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _cells(line: str) -> List[str]:
    """Cells of a table row; `\\|` is a pipe inside a cell."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    parts = re.split(r"(?<!\\)\|", body)
    return [p.strip().replace("\\|", "|") for p in parts]


def parse(text: str) -> Tuple[Optional[dict], List[str]]:
    """(plan, errors). The plan is {"title", "goal", "steps": [step]}; a step is {"num", "what", "who", "after",
    "done", "if_not": {"kind", "n", "text"}}."""
    errors: List[str] = []
    lines = (text or "").splitlines()
    title = goal = ""
    for l in lines:
        m = re.match(r"^#\s+Plan:\s*(.+?)\s*$", l)
        if m and not title:
            title = m.group(1)
        m = re.match(r"^Goal:\s*(.+?)\s*$", l)
        if m and not goal:
            goal = m.group(1)
    if not title:
        errors.append("no title: the first heading must be '# Plan: <title>'")
    if not goal:
        errors.append("no Goal: line")
    head = None
    for i, l in enumerate(lines):
        if l.strip().startswith("|") and _cells(l) == COLUMNS:
            head = i
            break
    if head is None:
        errors.append("no step table with the columns: " + " | ".join(COLUMNS))
        return None, errors
    steps = []
    for l in lines[head + 2:]:
        if not l.strip().startswith("|"):
            break
        c = _cells(l)
        if len(c) != len(COLUMNS):
            errors.append("a row with %d cells instead of %d: %s" % (len(c), len(COLUMNS), l.strip()))
            continue
        try:
            num = int(c[0])
        except ValueError:
            errors.append("step number is not a number: %r" % c[0])
            continue
        after, bad = [], False
        for a in [x.strip() for x in c[3].split(",") if x.strip()]:
            try:
                after.append(int(a))
            except ValueError:
                errors.append("step %d: After %r is not a step number" % (num, a))
                bad = True
        m = IF_NOT.match(c[5])
        if m:
            kind = "fix" if m.group(2) else m.group(1).lower()
            if_not = {"kind": kind, "n": int(m.group(2)) if m.group(2) else 0, "text": m.group(3) or ""}
        else:
            if_not = {"kind": "", "n": 0, "text": c[5]}
        if not bad:
            steps.append({"num": num, "what": c[1], "who": c[2], "after": after, "done": c[4], "if_not": if_not})
    if not steps and head is not None:
        errors.append("the step table has no steps")
    if errors:
        return None, errors
    return {"title": title, "goal": goal, "steps": steps}, []


def _cycle(steps: List[dict]) -> Optional[List[int]]:
    graph = {s["num"]: s["after"] for s in steps}
    state: Dict[int, int] = {}

    def visit(n, path):
        if state.get(n) == 1:
            return path[path.index(n):] + [n]
        if state.get(n) == 2 or n not in graph:
            return None
        state[n] = 1
        for a in graph[n]:
            found = visit(a, path + [n])
            if found:
                return found
        state[n] = 2
        return None

    for n in graph:
        found = visit(n, [])
        if found:
            return found
    return None


def checkable(done: str, words: Iterable[str]) -> bool:
    low = done.lower()
    return bool(CHECKABLE.search(done)) or any(w.lower() in low for w in words)


def check(plan: dict, known: Iterable[str], people: Iterable[str], words: Iterable[str]) -> List[str]:
    """Problems that keep the plan from being agreed (plan spec: "A plan is checked before it can be agreed")."""
    known, people, words = set(known), set(people), list(words)
    out: List[str] = []
    nums = [s["num"] for s in plan["steps"]]
    for n in sorted(set(x for x in nums if nums.count(x) > 1)):
        out.append("step %d: the number repeats" % n)
    for s in plan["steps"]:
        n = s["num"]
        if not s["who"]:
            out.append("step %d: no actor (Who)" % n)
        elif s["who"] not in known and s["who"] not in people:
            out.append("step %d: unknown actor %r — not a session, role or person of plan.people" % (n, s["who"]))
        for a in s["after"]:
            if a not in nums:
                out.append("step %d: After %d — no such step" % (n, a))
        if not s["if_not"]["kind"]:
            out.append("step %d: If not %r — use fix <N>, rollback or stop" % (n, s["if_not"]["text"]))
        if not checkable(s["done"], words):
            out.append(UNCHECKABLE % n)
    cyc = _cycle(plan["steps"])
    if cyc:
        out.append("After makes a cycle: " + " → ".join(str(x) for x in cyc))
    return out
