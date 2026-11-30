"""Block plans (plan spec: "A plan may be written as blocks") — a fenced ```plan block of steps, conditions, loops and
recovery steps, parsed into the same step dicts as the table (plan_format), with string ids for `num`.

  step <id> [confirm]            who: · after: · within: · require · do · ensure · else
  if <id>: <condition>           who: · after: · then <body> · otherwise <body>
  for <var> in <list> [confirm]: <body>          unrolled here: <id>[<item>]
  recovery <id>                  a step that runs only from `else run <id>`
  noreturn <step id>             no `else rollback` downstream of it

Two spaces per level; a section's continuation lines are indented deeper than the section's keyword.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

FENCE = re.compile(r"^```plan\s*$")
ID = r"[a-z][a-z0-9-]*"
STEP = re.compile(r"^(step|recovery)\s+(%s)(\s+confirm)?$" % ID)
IF = re.compile(r"^if\s+(%s)\s*:\s*(.+)$" % ID)
FOR = re.compile(r"^for\s+([a-z][a-z0-9_]*)\s+in\s+(.+?)(\s+confirm)?\s*:$")
NORETURN = re.compile(r"^noreturn\s+(%s)$" % ID)
SINGLE = ("who", "after", "within")
SECTIONS = ("require", "do", "ensure", "else")
ELSE = re.compile(r"^(?:fix\s+(\d+)|rollback(?:\s*\((.*)\))?|stop|run\s+(%s))\s*$" % ID, re.S)
PROPOSAL = ("Why", "What changes", "What does not change", "Risks", "Rollback")
LOOPVAR = re.compile(r"\$\{([a-z][a-z0-9_]*)\}")


def has_block(text: str) -> bool:
    return any(FENCE.match(l) for l in (text or "").splitlines())


def _block(text: str) -> Tuple[List[Tuple[int, int, str]], List[str]]:
    """Lines of the ```plan block: (line number, indent, text without a trailing `  # comment` on statement heads)."""
    out, inside, errors = [], False, []
    for no, raw in enumerate(text.splitlines(), 1):
        if not inside:
            inside = bool(FENCE.match(raw))
            continue
        if raw.strip().startswith("```"):
            return out, errors
        if not raw.strip():
            continue
        if "\t" in raw[:len(raw) - len(raw.lstrip())]:
            errors.append("line %d: a tab in the indent — use spaces" % no)
        out.append((no, len(raw) - len(raw.lstrip(" ")), raw.strip()))
    errors.append("the ```plan block is not closed")
    return out, errors


def _head(text: str) -> str:
    return re.sub(r"\s+#.*$", "", text).strip()


class _P:
    def __init__(self, lines):
        self.L, self.i, self.errors = lines, 0, []

    def err(self, no, msg):
        self.errors.append("line %d: %s" % (no, msg))

    def body(self, indent: int) -> List[dict]:
        nodes = []
        while self.i < len(self.L):
            no, ind, text = self.L[self.i]
            if ind < indent:
                break
            if ind > indent:
                self.err(no, "unexpected indent: %s" % text)
                self.i += 1
                continue
            head = _head(text)
            self.i += 1
            m = STEP.match(head)
            if m:
                node = {"t": m.group(1), "id": m.group(2), "confirm": bool(m.group(3)), "line": no}
                node.update(self.fields(ind, no))
                nodes.append(node)
                continue
            m = IF.match(head)
            if m:
                node = {"t": "if", "id": m.group(1), "cond": m.group(2).strip(), "line": no, "then": [],
                        "otherwise": []}
                node.update(self.fields(ind, no, branches=node))
                nodes.append(node)
                continue
            m = FOR.match(head)
            if m:
                node = {"t": "for", "var": m.group(1), "items": [x for x in re.split(r"[\s,]+", m.group(2)) if x],
                        "confirm": bool(m.group(3)), "line": no}
                nxt = self.L[self.i][1] if self.i < len(self.L) else ind
                node["body"] = self.body(nxt) if nxt > ind else []
                if not node["body"]:
                    self.err(no, "for without a body")
                nodes.append(node)
                continue
            m = NORETURN.match(head)
            if m:
                nodes.append({"t": "noreturn", "id": m.group(1), "line": no})
                continue
            self.err(no, "not a statement (step, recovery, if, for, noreturn): %s" % text)
        return nodes

    def fields(self, indent: int, head_no: int, branches: Optional[dict] = None) -> dict:
        out: Dict[str, str] = {}
        last, fi = None, None
        while self.i < len(self.L):
            no, ind, text = self.L[self.i]
            if ind <= indent:
                break
            if fi is None:
                fi = ind
            if ind > fi and last:
                out[last] += "\n" + text
                self.i += 1
                continue
            if ind != fi:
                self.err(no, "unexpected indent: %s" % text)
                self.i += 1
                continue
            if branches is not None and text in ("then", "otherwise"):
                self.i += 1
                nxt = self.L[self.i][1] if self.i < len(self.L) else ind
                branches[text] = self.body(nxt) if nxt > ind else []
                if not branches[text]:
                    self.err(no, "%s without a body" % text)
                last = None
                continue
            m = re.match(r"^([a-z]+)(:?)(?:\s+(.*))?$", text)
            key = m.group(1) if m else ""
            if key in SINGLE and m.group(2):
                out[key] = (m.group(3) or "").strip()
                last = None
            elif key in SECTIONS and branches is None:
                if key in out:
                    self.err(no, "%s given twice" % key)
                out[key] = (m.group(3) or "").strip()
                last = key
            else:
                self.err(no, "unknown field: %s" % text)
            self.i += 1
        return out


def _else(text: str) -> dict:
    m = ELSE.match((text or "").strip())
    if not m:
        return {"kind": "", "n": 0, "text": text or "", "run": ""}
    if m.group(1):
        return {"kind": "fix", "n": int(m.group(1)), "text": "", "run": ""}
    if m.group(3):
        return {"kind": "run", "n": 0, "text": "", "run": m.group(3)}
    if text.strip().startswith("rollback"):
        return {"kind": "rollback", "n": 0, "text": (m.group(2) or "").strip(), "run": ""}
    return {"kind": "stop", "n": 0, "text": "", "run": ""}


def _subst(value: str, env: Dict[str, str]) -> str:
    return LOOPVAR.sub(lambda m: env.get(m.group(1), m.group(0)), value)


def _unroll(nodes: List[dict], suffix: str, env: Dict[str, str], branch, group: str, out: dict) -> None:
    """Flatten the tree: steps (with their loop suffix), ifs, noreturn markers; `local` remembers which base ids live in
    this iteration, so `after` inside a loop body points to the same iteration."""
    for n in nodes:
        t = n["t"]
        if t == "noreturn":
            out["_noreturn"].append((n["id"], suffix))
            continue
        if t == "for":
            for item in n["items"]:
                e = dict(env, **{n["var"]: _subst(item, env)})
                sfx = suffix + "[%s]" % _subst(item, env)
                grp = group or ("for:%d" % n["line"] if n["confirm"] else "")
                _unroll(n["body"], sfx, e, branch, grp, out)
            continue
        sid = n["id"] + suffix
        out["base"].setdefault(n["id"], []).append(sid)
        out["suffix_of"][sid] = suffix
        common = {"num": sid, "who": _subst(n.get("who", ""), env), "_after": _subst(n.get("after", ""), env),
                  "within": _subst(n.get("within", ""), env), "branch": branch, "line": n["line"],
                  "group": group}
        if t == "if":
            cond = _subst(n["cond"], env)
            out["steps"].append(dict(common, what="if %s: %s" % (sid, cond), done=cond, kind="if",
                                     if_not={"kind": "stop", "n": 0, "text": "", "run": ""}, confirm="",
                                     require="", do="", group=""))
            _unroll(n["then"], suffix, env, (sid, "then"), group, out)
            _unroll(n["otherwise"], suffix, env, (sid, "otherwise"), group, out)
            continue
        do = _subst(n.get("do", ""), env)
        first = do.splitlines()[0] if do else ""
        out["steps"].append(dict(common, what=sid + (": " + first if first else ""), done=_subst(n.get("ensure", ""), env),
                                 kind="recovery" if t == "recovery" else "step", if_not=_else(_subst(n.get("else", ""), env)),
                                 confirm="yes" if n.get("confirm") or group else "",
                                 require=_subst(n.get("require", ""), env), do=do))
        if t == "step" and "else" not in n:
            out["errors"].append("step %s: no else (fix <N> | rollback (…) | stop | run <recovery>)" % sid)
        if t == "step" and "ensure" not in n:
            out["errors"].append("step %s: no ensure" % sid)


def _resolve_after(out: dict) -> None:
    for s in out["steps"]:
        refs = [x.strip() for x in s.pop("_after").split(",") if x.strip()]
        sfx = out["suffix_of"][s["num"]]
        after: List[str] = []
        for r in refs:
            if r + sfx in out["suffix_of"] and sfx:
                after.append(r + sfx)          # the same iteration
            elif r in out["base"]:
                after += out["base"][r]        # every iteration (or the plain step)
            else:
                after.append(r)                # unknown: check says so
        if s["branch"] and s["branch"][0] not in after:
            after.append(s["branch"][0])       # a branch waits for its decision
        s["after"] = after


def parse_steps(text: str) -> Tuple[Optional[dict], List[str]]:
    """{"steps": [...], "noreturn": [...]} from the ```plan block, or (None, errors)."""
    lines, errors = _block(text)
    p = _P(lines)
    nodes = p.body(lines[0][1] if lines else 0)
    errors += p.errors
    out = {"steps": [], "_noreturn": [], "base": {}, "suffix_of": {}, "errors": []}
    _unroll(nodes, "", {}, None, "", out)
    _resolve_after(out)
    noreturn = []
    for base, sfx in out["_noreturn"]:
        noreturn += [base + sfx] if sfx and base + sfx in out["suffix_of"] else out["base"].get(base, [base])
    ids = [s["num"] for s in out["steps"]]
    for x in sorted(set(i for i in ids if ids.count(i) > 1)):
        errors.append("%s: the id repeats" % x)
    errors += out["errors"]
    if not out["steps"]:
        errors.append("the ```plan block has no steps")
    if errors:
        return None, errors
    return {"steps": out["steps"], "noreturn": noreturn}, []


def proposal_problems(text: str) -> List[str]:
    """The `## Proposal` section with the five labels, each followed by text."""
    lines = text.splitlines()
    start = next((i for i, l in enumerate(lines) if re.match(r"^##\s+Proposal\s*$", l)), None)
    if start is None:
        return ["no '## Proposal' section (Why, What changes, What does not change, Risks, Rollback)"]
    body = []
    for l in lines[start + 1:]:
        if re.match(r"^##\s", l) or FENCE.match(l):
            break
        body.append(l)
    sec = "\n".join(body)
    out = []
    for label in PROPOSAL:
        if not re.search(r"\*\*%s[.:]?\*\*[.:]?\s*\S" % re.escape(label), sec):
            out.append("proposal: no %s" % label)
    return out


def check(plan: dict, people) -> List[str]:
    """What the table check does not know: run targets, recovery use, noreturn, if conditions, leftover ${…}."""
    from .plan_format import checkable  # noqa: F401 — the words come from the caller's check
    out = []
    steps = {s["num"]: s for s in plan["steps"]}
    used_rec = set()
    for s in plan["steps"]:
        r = s["if_not"].get("run")
        if r:
            if r not in steps or steps[r]["kind"] != "recovery":
                out.append("step %s: else run %s — no such recovery" % (s["num"], r))
            used_rec.add(r)
        for field in ("who", "done", "do", "require", "within"):
            for m in re.finditer(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", s.get(field) or ""):
                out.append("step %s: unexpanded ${%s}" % (s["num"], m.group(1)))
    for s in plan["steps"]:
        if s["kind"] == "recovery" and s["num"] not in used_rec:
            out.append("recovery %s is never run (no step says else run %s)" % (s["num"], s["num"]))
    for nr in plan.get("noreturn") or []:
        if nr not in steps:
            out.append("noreturn %s — no such step" % nr)
            continue
        below, frontier = set(), [nr]
        while frontier:
            x = frontier.pop()
            for s in plan["steps"]:
                if x in s["after"] and s["num"] not in below:
                    below.add(s["num"])
                    frontier.append(s["num"])
        for x in sorted(below | {nr}):
            if x != nr and steps[x]["if_not"]["kind"] == "rollback":
                out.append("step %s: else rollback after noreturn %s — the way back is a recovery (else run …)"
                           % (x, nr))
    return out
