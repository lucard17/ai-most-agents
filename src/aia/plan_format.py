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
# optional columns, after the six, in any order: Within — how long a step may run (30m, 2h, 1d; the curator is told when
# it is longer); Confirm — `yes`: the step needs the person's go at its start, the agreement of the plan is not enough
OPTIONAL = ["Within", "Confirm"]
MODES = ("cli", "chat", "auto")
DURATION = re.compile(r"^(\d+)\s*([mhd])$")


def seconds(text: str) -> Optional[int]:
    m = DURATION.match((text or "").strip())
    return int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)] if m else None
IF_NOT = re.compile(r"^(fix\s+(\d+)|rollback|stop)\s*(?::\s*(.*))?$", re.I)
CHECKABLE = re.compile(r"\d|https?://|`[^`]+`")
UNCHECKABLE = "step %s: 'Done when' cannot be checked — give a number, a link, a command or a state"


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
    title = goal = curator = ""
    modes: Dict[str, str] = {}
    for l in lines:
        m = re.match(r"^Actors:\s*(.+?)\s*$", l)
        if m and not modes:
            for part in m.group(1).split(","):
                k, _, v = part.strip().partition("=")
                if k.strip():
                    modes[k.strip()] = v.strip()
        m = re.match(r"^Curator:\s*(\S+)\s*$", l)
        if m and not curator:
            curator = m.group(1)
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
    from . import plan_blocks
    if plan_blocks.has_block(text or ""):
        body, berr = plan_blocks.parse_steps(text)
        errors += berr
        if errors:
            return None, errors
        return {"title": title, "goal": goal, "curator": curator, "modes": modes, "format": "blocks",
                "steps": body["steps"], "noreturn": body["noreturn"],
                "proposal": plan_blocks.proposal_problems(text)}, []
    head = None
    for i, l in enumerate(lines):
        cells = _cells(l) if l.strip().startswith("|") else []
        if cells[:len(COLUMNS)] == COLUMNS and all(x in OPTIONAL for x in cells[len(COLUMNS):]) and len(
                set(cells[len(COLUMNS):])) == len(cells) - len(COLUMNS):
            head = i
            width = len(cells)
            extra = cells[len(COLUMNS):]
            break
    if head is None:
        errors.append("no step table with the columns: " + " | ".join(COLUMNS))
        return None, errors
    steps = []
    for l in lines[head + 2:]:
        if not l.strip().startswith("|"):
            break
        c = _cells(l)
        if len(c) != width:
            errors.append("a row with %d cells instead of %d: %s" % (len(c), width, l.strip()))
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
            opt = dict(zip(extra, c[len(COLUMNS):]))
            steps.append({"num": num, "what": c[1], "who": c[2], "after": after, "done": c[4], "if_not": if_not,
                          "within": opt.get("Within", ""), "confirm": opt.get("Confirm", "").lower(),
                          "kind": "step", "branch": None, "group": ""})
    if not steps and head is not None:
        errors.append("the step table has no steps")
    if errors:
        return None, errors
    return {"title": title, "goal": goal, "curator": curator, "modes": modes, "steps": steps}, []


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


def performers(who: str) -> List[str]:
    """The names of a step's `who`: one name — as it is; `a, b` — the listed performers (any of them may do the step)."""
    return [x.strip() for x in (who or "").split(",")] if "," in (who or "") else [who or ""]


def check(plan: dict, known: Iterable[str], people: Iterable[str], words: Iterable[str]) -> List[str]:
    """Problems that keep the plan from being agreed (plan spec: "A plan is checked before it can be agreed")."""
    known, people, words = set(known), set(people), list(words)
    out: List[str] = []
    nums = [s["num"] for s in plan["steps"]]
    for n in sorted(set(x for x in nums if nums.count(x) > 1)):
        out.append("step %s: the number repeats" % n)
    for s in plan["steps"]:
        n = s["num"]
        if not s["who"]:
            out.append("step %s: no actor (Who)" % n)
        else:
            names = performers(s["who"])
            if len(names) > 1:
                if any(not x for x in names):
                    out.append("step %s: Who %r has an empty element" % (n, s["who"]))
                if len(set(names)) != len(names):
                    out.append("step %s: Who %r names a performer twice" % (n, s["who"]))
                if any(x in people for x in names):
                    out.append("step %s: Who %r — a person cannot be one of several performers (a person's step is the "
                               "person's own)" % (n, s["who"]))
            for x in names:
                if x and x not in known and x not in people:
                    out.append("step %s: unknown actor %r — not a session, role or person of plan.people" % (n, x))
        for a in s["after"]:
            if a not in nums:
                out.append("step %s: After %s — no such step" % (n, a))
        if not s["if_not"]["kind"]:
            out.append("step %s: If not %r — use fix <N>, rollback, stop or run <recovery>" % (n, s["if_not"]["text"]))
        if s.get("kind") == "if":
            if s["who"] not in people and not checkable(s["done"], words):
                out.append("if %s%s: the condition cannot be checked — give a number, a link, a command or a state: %r"
                           % (n, " (line %d)" % s["line"] if s.get("line") else "", s["done"]))
        elif not s["done"].strip() and plan.get("format") == "blocks":
            pass  # "no ensure" is a parse error already
        elif not checkable(s["done"], words):
            out.append(UNCHECKABLE.replace("'Done when'", "'ensure'") % n + " (line %d): %r" % (s.get("line") or 0, s["done"])
                       if plan.get("format") == "blocks" else UNCHECKABLE % n)
        if s.get("within") and seconds(s["within"]) is None:
            out.append("step %s: Within %r — use 30m, 2h or 1d" % (n, s["within"]))
        if s.get("confirm") not in ("", "yes", "no"):
            out.append("step %s: Confirm %r — use yes or leave it empty" % (n, s["confirm"]))
    actors = {x for s in plan["steps"] for x in performers(s["who"])} | ({plan["curator"]} if plan.get("curator") else set())
    for k, v in (plan.get("modes") or {}).items():
        if v not in MODES:
            out.append("Actors: %s=%s — the mode is cli, chat or auto" % (k, v))
        if k not in actors:
            out.append("Actors: %s is neither an actor of a step nor the curator" % k)
    if plan.get("curator") and plan["curator"] not in known:
        out.append("unknown curator %r — not a session or role" % plan["curator"])
    cyc = _cycle(plan["steps"])
    if cyc:
        out.append("After makes a cycle: " + " → ".join(str(x) for x in cyc))
    out += plan.get("source_problems") or []
    if plan.get("format") == "blocks":
        from . import plan_blocks
        out += plan.get("proposal") or []
        out += plan_blocks.check(plan, people)
    return out
