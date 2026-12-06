"""A concept the person agreed to once runs on its own, inside bounds (playbook spec: "A concept may be agreed to run on
its own, inside bounds"; change playbook-autorun, decision D24).

  autorun:                           a block of the concept's own text, outside the table / the ```plan fence
    by:     <role>, <role>           bot roles (recipe / agent file — not a session title) that may start a run
    values: HOST in (host-a, host-b); SERVICE matches /[a-z]+/; REASON any       every value the concept uses
    limit:  3 per 1d                 at most N runs started by autorun per sliding window (m, h, d)

  {data}/concepts/<sha of realpath>.json            the standing agreement: the LATEST agreed digest, who, when, files
  {data}/concepts/<sha>.lock                        one writer per concept: count, check, record are one step
  {data}/concepts/<sha>.autoruns.jsonl              append-only: started / draft / draft-notice (deleting a run changes nothing)
  {data}/concepts/<sha>.history.jsonl               append-only: every give / off of the person

Only the person gives or withdraws it (the prompt hook: `/playbook autorun <concept> [off]`); no command does. A run is
agreed by it only inside `create` — the one place that writes an `approve` that is not the person's.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import time
import unicodedata
from typing import Dict, List, Optional, Tuple

from . import plan_blocks, plan_format, plan_source, plan_store, state

SAFE = re.compile(r"[A-Za-z0-9._:/@,=+ -]*")  # the alphabet of a value of an explicit `in (…)` list: no shell, markup or separator
SAFE_NOSPACE = re.compile(r"[A-Za-z0-9._:/@,=+-]*")  # `any` and `matches`: a space would split an argument (`x --force`)
ITEM = re.compile(r"[A-Za-z0-9._:/@=+ -]+")  # an item of `in (…)`: the same, without the comma that separates items
HEAD = re.compile(r"^autorun:\s*$")
LINE = re.compile(r"^\s+(by|values|limit):\s*(.*?)\s*$")
ROLE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
ENTRY = re.compile(r"\s*([A-Z][A-Z0-9_]*)\s+(?:in\s*\(([^)]*)\)|matches\s+/(.*?)/(?=\s*(?:;|$))|(any))\s*(?:;|$)")
LIMIT = re.compile(r"^(\d+)\s+per\s+(\d+)\s*([mhd])$")
MAX_REGEX = 200
PLACEHOLDER = plan_source.PLACEHOLDER


# the block ----------------------------------------------------------------------------------------------------------

def _outside(text: str):
    """(line number, line) of the lines outside a ```plan fence."""
    fenced = False
    for no, line in enumerate(text.splitlines(), 1):
        if not fenced and plan_blocks.FENCE.match(line):
            fenced = True
            continue
        if fenced:
            if line.strip().startswith("```"):
                fenced = False
            continue
        yield no, line


def has_block(text: str) -> bool:
    return any(HEAD.match(l) for _, l in _outside(text or ""))


def parse_block(text: str) -> Tuple[Optional[dict], List[str]]:
    """(block, errors): {"by": [role], "values": {NAME: ("in", [items]) | ("matches", regex) | ("any", None)},
    "limit": (n, seconds, "n per period")}. (None, []) — the text has no `autorun:` block."""
    lines = list(_outside(text or ""))
    heads = [i for i, (_, l) in enumerate(lines) if HEAD.match(l)]
    if not heads:
        return None, []
    errors: List[str] = []
    if len(heads) > 1:
        errors.append("autorun: more than one autorun: block")
    got: Dict[str, str] = {}
    i = heads[0] + 1
    while i < len(lines) and lines[i][1].strip() and lines[i][1][:1] in " \t":
        no, l = lines[i]
        m = LINE.match(l)
        if not m:
            errors.append("autorun: line %d is not by:, values: or limit: — %s" % (no, l.strip()))
        elif m.group(1) in got:
            errors.append("autorun: %s: given twice" % m.group(1))
        else:
            got[m.group(1)] = m.group(2)
        i += 1
    block = {"by": [], "values": {}, "limit": (0, 0, "")}
    if not got.get("by"):
        errors.append("autorun: by: is required — the roles that may start a run")
    else:
        for r in [x.strip() for x in got["by"].split(",")]:
            if not ROLE.match(r):
                errors.append("autorun by: %r is not a role name" % r)
            else:
                block["by"].append(r)
    errors += _values(got.get("values", ""), block["values"])
    m = LIMIT.match(got.get("limit", ""))
    if not m or int(m.group(1)) < 1 or int(m.group(2)) < 1:
        errors.append("autorun limit: is required, as '<N> per <period>' — 3 per 1d, 5 per 1h (m, h, d); got %r"
                      % got.get("limit", ""))
    else:
        block["limit"] = (int(m.group(1)), int(m.group(2)) * {"m": 60, "h": 3600, "d": 86400}[m.group(3)],
                          "%s per %s%s" % (m.group(1), m.group(2), m.group(3)))
    return (None if errors else block), errors


def _values(text: str, out: dict) -> List[str]:
    errors, pos = [], 0
    text = text.strip()
    while pos < len(text):
        m = ENTRY.match(text, pos)
        if not m:
            errors.append("autorun values: cannot read %r — NAME in (a, b) | NAME matches /regex/ | NAME any, separated by ;"
                          % text[pos:pos + 40])
            break
        name = m.group(1)
        if name in out:
            errors.append("autorun values: %s is bounded twice" % name)
        if m.group(4):
            out[name] = ("any", None)
        elif m.group(3) is not None:
            if len(m.group(3)) > MAX_REGEX:
                errors.append("autorun values: the regex of %s is longer than %d characters" % (name, MAX_REGEX))
            try:
                re.compile(m.group(3))
            except re.error as e:
                errors.append("autorun values: the regex of %s does not compile: %s" % (name, e))
            out[name] = ("matches", m.group(3))
        else:
            items = [x.strip() for x in m.group(2).split(",")]
            if not all(items) or not all(ITEM.fullmatch(x) for x in items):
                errors.append("autorun values: the items of %s must be non-empty, of [A-Za-z0-9._:/@=+-] and spaces: %r"
                              % (name, m.group(2)))
            out[name] = ("in", items)
        pos = m.end()
    return errors


def describe(bound: tuple) -> str:
    kind, arg = bound
    return "in (%s)" % ", ".join(arg) if kind == "in" else "matches /%s/" % arg if kind == "matches" else "any"


def check_value(name: str, value: str, bound: tuple) -> str:
    """"" — within the bounds; else the reason. The alphabet is the first wall, whatever the bound says."""
    kind, arg = bound
    if not (SAFE if kind == "in" else SAFE_NOSPACE).fullmatch(value):
        return ("out of bounds: %s has characters outside the safe alphabet [A-Za-z0-9._:/@,=+-]%s"
                % (name, " and spaces" if kind == "in" else " (a space only in an explicit in (…) list)"))
    if kind == "in" and value not in arg:
        return "out of bounds: %s=%s is not in (%s)" % (name, value, ", ".join(arg))
    if kind == "matches" and not re.fullmatch(arg, value):
        return "out of bounds: %s=%s does not match /%s/" % (name, value, arg)
    return ""


# the concept's own check -----------------------------------------------------------------------------------------------

def position_problems(text: str) -> List[str]:
    """Values change parameters, never the structure: in a concept with `autorun:` a placeholder may stand only in `do`,
    `ensure` and `require` (a table: the Done-when cell). `text` — the concept with its includes, placeholders in place."""
    out: List[str] = []
    head: List[str] = []
    for no, line in _outside(text):
        names = PLACEHOLDER.findall(line)
        if not names:
            if line.strip().startswith("|"):
                cells = plan_format._cells(line)
                if cells[:len(plan_format.COLUMNS)] == plan_format.COLUMNS:
                    head = cells
            continue
        if line.strip().startswith("|") and head:
            for i, c in enumerate(plan_format._cells(line)):
                if i != 4 and PLACEHOLDER.search(c):
                    out.append("line %d: ${%s} in the %s cell — a value may stand only in the Done when cell (autorun)"
                               % (no, PLACEHOLDER.search(c).group(1), head[i] if i < len(head) else "#%d" % (i + 1)))
        elif re.match(r"^#\s+Plan:", line):
            out.append("line %d: ${%s} in the title — a value may stand only in do, ensure and require (autorun)"
                       % (no, names[0]))
        else:
            out.append("line %d: ${%s} outside do / ensure / require (the goal, a note, the autorun: block …) — a value "
                       "may stand only there (autorun)" % (no, names[0]))
    plan, errors = plan_format.parse(text)
    if plan is None:
        return out + ["the concept does not parse with its placeholders in place: " + "; ".join(errors)]
    blocks = plan.get("format") == "blocks"
    for s in plan["steps"]:
        fields = [("the step id (a for header, the step line)", str(s["num"])),
                  ("who" if blocks else "the Who cell", s["who"]),
                  ("after" if blocks else "the After cell", ",".join(str(a) for a in s["after"])),
                  ("within" if blocks else "the Within cell", s["within"]),
                  ("else" if blocks else "the If not cell", " ".join(str(s["if_not"].get(k) or "") for k in ("text", "run")))]
        if s.get("kind") == "if":
            fields.append(("the if condition", s["done"]))
        if not blocks:
            fields += [("the Step cell", s["what"]), ("the Confirm cell", s.get("confirm") or "")]
        for label, v in fields:
            m = PLACEHOLDER.search(v or "")
            if m:
                out.append("step %s: ${%s} in %s — a value may stand only in do, ensure and require (autorun)"
                           % (s["num"], m.group(1), label))
    return out


def concept_problems(cfg: dict, raw: str, spliced: str, path: str = "") -> List[str]:
    """What keeps a concept with `autorun:` from being agreed to run on its own. [] for a concept without the block."""
    from . import plan as plan_cli
    block, errors = parse_block(raw)
    if block is None and not errors:
        if has_block(spliced):
            return ["autorun: an include carries the autorun: block — it belongs in the concept file itself"]
        return []
    out = list(errors)
    if path and os.path.basename(path) != plan_source.CONCEPT_NAME:
        out.append("autorun: the concept must be <dir>/plan.md in its own folder — the files beside any other concept are not "
                   "part of its digest, so an edit of a script next to %s would not withdraw the agreement"
                   % os.path.basename(path))
    if has_block(spliced) and spliced != raw and not has_block(raw):
        out.append("autorun: an include carries the autorun: block — it belongs in the concept file itself")
    if block:
        people, known = plan_cli.people(cfg), plan_cli.known_actors(cfg)
        for b in block["by"]:
            if b in people:
                out.append("autorun by: %s is a person — only a bot role may start a run on its own" % b)
            elif b not in known:
                out.append("autorun by: unknown role %r — not a role of this machine or of plan.actors" % b)
        used = sorted(set(PLACEHOLDER.findall(spliced)) - set(plan_source.BUILTIN))
        for n in used:
            if n not in block["values"]:
                out.append("value ${%s} is not bounded — name it in autorun values: (NAME in (a, b) | NAME matches /re/ | "
                           "NAME any)" % n)
    out += position_problems(spliced)
    return out


def _read(path: str) -> Optional[str]:
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def concept_check(cfg: dict, path: str) -> List[str]:
    """What keeps the concept at `path` from being agreed to autorun: the block, the bounds, the placement of
    placeholders, the files it stands on."""
    raw = _read(path)
    if raw is None:
        return ["the concept %s cannot be read" % path]
    src = plan_source.concept_src(path)
    spliced, out = plan_source.splice(raw, path)
    if not has_block(spliced):
        return ["the concept %s has no autorun: block" % path]
    for k, sha in plan_source.files(src).items():
        if sha is None:
            out.append("%s %s is missing or unreadable" % (k, src[k]))
    out += plan_source.folder_problems(src, plan_source.CONCEPT_FILE)
    return out + concept_problems(cfg, raw, spliced, path)


def concept_warnings(cfg: dict, path: str) -> List[str]:
    """Not refusals: the steps that stop for a person (autonomy removes only the agreement of the run)."""
    from . import plan as plan_cli
    raw = _read(path)
    if raw is None or not has_block(raw):
        return []
    spliced, _ = plan_source.splice(raw, path)
    plan, _ = plan_format.parse(spliced)
    people = plan_cli.people(cfg)
    out = []
    for s in (plan or {}).get("steps") or []:
        if s["who"] in people or s.get("confirm") == "yes":
            out.append("WARNING: this playbook stops for a person at step %s (%s) — a person's step and a Confirm go still wait"
                       % (s["num"], s["who"]))
    return out


def run_problems(cfg: dict, src: Optional[dict]) -> List[str]:
    """`check` of a run: the concept's autorun problems (the run's own files are checked as for any run)."""
    concept = (src or {}).get("concept") or ""
    raw = _read(concept) if concept else None
    if raw is None:
        return []
    spliced, _ = plan_source.splice(raw, concept)
    return concept_problems(cfg, raw, spliced, concept) if has_block(spliced) else []


def skeleton(plan: dict) -> list:
    """What a value must never change: ids, kinds, who, after, within, confirm, else, the number of steps, the curator."""
    return [[(s["num"], s.get("kind"), s["who"], list(s["after"]), s.get("within"), s.get("confirm"),
              json.dumps(s["if_not"], sort_keys=True), json.dumps(s.get("branch")), s.get("group"))
             for s in plan["steps"]], plan.get("curator"), sorted((plan.get("modes") or {}).items())]


def skeleton_problems(spliced: str, plan: dict) -> List[str]:
    """The parsed run against the concept parsed with its placeholders unexpanded: equal, or the run is out of bounds."""
    base, errors = plan_format.parse(spliced)
    if base is None:
        return ["the concept does not parse with its placeholders in place: " + "; ".join(errors)]
    if skeleton(base) != skeleton(plan):
        return ["out of bounds: the run's structure (steps, who, after, within, confirm, else) differs from the concept's"]
    return []


# the standing agreement -------------------------------------------------------------------------------------------------

def concept_name(path: str) -> str:
    """The folder name of `<dir>/plan.md`, else the file name without `.md`; "" — not addressable."""
    base = os.path.basename(path)
    name = os.path.basename(os.path.dirname(path)) if base == plan_source.CONCEPT_NAME else (
        base[:-3] if base.endswith(".md") else base)
    return name if plan_store.valid(name) else ""


def cid(path: str) -> str:
    return hashlib.sha256(os.path.realpath(path).encode("utf-8")).hexdigest()[:32]


def _file(path: str, suffix: str) -> str:
    return os.path.join(state.data_dir("concepts"), cid(path) + suffix)


def standing_path(path: str) -> str:
    return _file(path, ".json")


def read_standing(path: str) -> Optional[dict]:
    try:
        with open(standing_path(path), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def write_standing(path: str, rec: dict) -> None:
    p = standing_path(path)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(p + ".tmp", p)


def standing_valid(rec: Optional[dict], digest: str) -> bool:
    """Valid only for the digest of the LATEST agreed version, and only while it is not off."""
    return bool(rec and rec.get("active") and rec.get("digest") == digest)


@contextlib.contextmanager
def concept_lock(path: str):
    import fcntl
    with open(_file(path, ".lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _jappend(path: str, suffix: str, rec: dict) -> dict:
    rec = dict(rec, t=time.strftime("%Y-%m-%dT%H:%M:%S%z"), ts=state.now())
    with open(_file(path, suffix), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return rec


def journal(path: str) -> List[dict]:
    out = []
    try:
        with open(_file(path, ".autoruns.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


# finding concepts -----------------------------------------------------------------------------------------------------

def _linked(path: str) -> bool:
    return os.path.islink(path) or os.path.islink(os.path.dirname(path))


def find_concepts(cfg: dict, cwd: str = "") -> Dict[str, List[str]]:
    """{name: [paths]} of the concepts with an `autorun:` block: the folders in `playbook.concept_dirs` (default
    `work-plans`, relative to the repository of `cwd`), the concepts of existing runs, the concepts that have a record."""
    found: Dict[str, List[str]] = {}

    def add(p: str) -> None:
        p = os.path.abspath(p)
        name = concept_name(p)
        text = _read(p)
        if not name or text is None or not has_block(text):
            return
        for q in found.setdefault(name, []):
            if q == p or (os.path.realpath(q) == os.path.realpath(p) and not _linked(q) and not _linked(p)):
                return
        found[name].append(p)

    for d in (cfg.get("playbook") or {}).get("concept_dirs") or ["work-plans"]:
        root = d if os.path.isabs(d) else plan_source.resolve(os.path.join(cwd or os.getcwd(), "x"), d)
        try:
            children = sorted(os.listdir(root))
        except OSError:
            continue
        for c in children:
            p = os.path.join(root, c)
            if os.path.isdir(p):
                add(os.path.join(p, plan_source.CONCEPT_NAME))
            elif c.endswith(".md"):
                add(p)
    for rec in standing_records():  # the person's own records — never the concepts of runs (a bot writes those)
        add(rec["path"])
    return found


def standing_records() -> List[dict]:
    out = []
    try:
        for f in sorted(os.listdir(state.data_dir("concepts"))):
            if f.endswith(".json"):
                rec = read_json(os.path.join(state.data_dir("concepts"), f))
                if rec and rec.get("path"):
                    out.append(rec)
    except OSError:
        pass
    return out


def read_json(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def is_path(ref: str) -> bool:
    return "/" in ref or ref.startswith("~") or ref.endswith(".md")


def _abs(ref: str, cwd: str = "") -> str:
    """A path given to the verb: `~` expanded, a relative one against the SESSION's directory (not the hook process's)."""
    ref = os.path.expanduser(ref)
    return os.path.abspath(ref if os.path.isabs(ref) else os.path.join(cwd or os.getcwd(), ref))


def resolve_concept(cfg: dict, name: str, cwd: str = "") -> Tuple[Optional[str], str]:
    """(path, error): the concept of that name (only the folders of `playbook.concept_dirs` and the person's own records
    are searched), or the file at that path; not reached through a symlink."""
    if is_path(name):
        p = _abs(name, cwd)
        text = _read(p)
        if text is None or not has_block(text):
            return None, "no concept with an autorun: block at %s" % p
        if _linked(p):
            return None, "the concept %s is reached through a symlink — refused; name the real file" % p
        return p, ""
    paths = find_concepts(cfg, cwd).get(name) or []
    if not paths:
        dirs = (cfg.get("playbook") or {}).get("concept_dirs") or ["work-plans"]
        return None, "no concept %r with an autorun: block (looked in %s and in the concepts of existing runs) — `aia " \
                     "playbook concepts` lists them" % (name, ", ".join(dirs))
    if len(paths) > 1:
        return None, "two concepts are named %r: %s — rename one, then ask again" % (name, " and ".join(paths))
    if _linked(paths[0]):
        return None, "the concept %s is reached through a symlink — refused; name the real file" % paths[0]
    return paths[0], ""


def status(cfg: dict, path: str) -> Tuple[str, str]:
    """(code, text): none | agreed | withdrawn | off | invalid."""
    std = read_standing(path)
    digest = plan_source.concept_digest(path)
    if not std:
        return "none", "not agreed"
    if standing_valid(std, digest):
        return "agreed", "agreed @%s by %s %s" % (digest[:8], std.get("by"), std.get("t"))
    if not std.get("active"):
        return "off", "off (by %s %s, was @%s)" % (std.get("off_by"), std.get("off_t"), (std.get("digest") or "")[:8])
    return "withdrawn", "withdrawn — the concept, an include or a file beside it changed since @%s (%s)" % (
        (std.get("digest") or "")[:8], std.get("t"))


def listing(cfg: dict, cwd: str = "") -> int:
    found = find_concepts(cfg, cwd)
    if not found:
        print("aia playbook: no concept with an autorun: block found")
        return 0
    for name in sorted(found):
        for p in found[name]:
            note = "  DUPLICATE name" if len(found[name]) > 1 else ("  SYMLINK" if _linked(p) else "")
            print("%-28s %s  %s%s" % (name, status(cfg, p)[1], p, note))
    return 0


def show_concept(cfg: dict, name: str, cwd: str = "") -> int:
    import sys
    path, err = resolve_concept(cfg, name, cwd)
    if not path:
        print("aia playbook: " + err, file=sys.stderr)
        return 1
    raw = _read(path) or ""
    src = plan_source.concept_src(path)
    spliced, _ = plan_source.splice(raw, path)
    shas = plan_source.files(src)
    print("concept %s — %s" % (name, os.path.realpath(path)))
    print(spliced.rstrip("\n"))
    print("-" * 40)
    block, _ = parse_block(raw)
    if block:
        print("placeholders:")
        for n in sorted(set(PLACEHOLDER.findall(spliced))):
            print("  ${%s}  %s" % (n, describe(block["values"][n]) if n in block["values"] else
                                   "built in (the name of the run)" if n in plan_source.BUILTIN else "NOT BOUNDED"))
    for k in plan_source.keys(src):
        print("%-8s %s  sha256 %s" % (k, src[k], shas[k] or "MISSING"))
    print("digest   %s" % plan_source.digest(src, shas))
    print("standing %s" % status(cfg, path)[1])
    out = concept_check(cfg, path)
    for p in out:
        print("aia playbook: " + p, file=sys.stderr)
    for w in concept_warnings(cfg, path):
        print("aia playbook: " + w, file=sys.stderr)
    return 1 if out else 0


def _off(ref: str, by: str, sid: str, cwd: str) -> Tuple[bool, str]:
    """`off` by name withdraws EVERY active record of that name (a decoy of the same name cannot keep one alive); by path —
    the record of that file."""
    want = os.path.realpath(_abs(ref, cwd)) if is_path(ref) else ""
    hit, done = [], []
    for rec in standing_records():
        if (os.path.realpath(rec["path"]) == want) if want else ((rec.get("name") or concept_name(rec["path"])) == ref):
            hit.append(rec)
    for rec in hit:
        with concept_lock(rec["path"]):
            cur = read_standing(rec["path"]) or rec
            if cur.get("active"):
                write_standing(rec["path"], dict(cur, active=False, off_by=by,
                                                 off_t=time.strftime("%Y-%m-%dT%H:%M:%S%z")))
                _jappend(rec["path"], ".history.jsonl", {"ev": "off", "by": by, "sid": sid, "digest": cur.get("digest")})
                done.append("%s @%s" % (rec["path"], (cur.get("digest") or "")[:8]))
    if not hit:
        gone = ["%s (%s)" % (r.get("name") or concept_name(r["path"]), r["path"]) for r in standing_records()
                if r.get("active") and not os.path.isfile(r["path"])]
        return True, ("autorun was never agreed for concept %s — nothing to withdraw%s" % (ref, (
            ". Active agreements whose concept file is no longer at its path (a move or a rename) — `off` them by name: %s"
            % "; ".join(gone)) if gone else ""))
    if not done:
        return True, "autorun is already off for concept %s" % ref
    return True, ("autorun is off for concept %s: %s. A bot can start no more runs of it; runs already started go on — stop "
                  "one with aia playbook stop <run> <step> --why \"…\"" % (ref, "; ".join(done)))


def person_verb(cfg: dict, name: str, off: bool, sid: str, by: str, cwd: str = "") -> Tuple[bool, str]:
    """`/playbook autorun <concept> [off]` — the person's standing agreement (the prompt hook is its only door)."""
    if off:
        return _off(name, by, sid, cwd)
    path, err = resolve_concept(cfg, name, cwd)
    if not path:
        return False, err
    name = concept_name(path) or name
    real = os.path.realpath(path)
    with concept_lock(path):
        problems = concept_check(cfg, path)
        if problems:
            return False, "not agreed — concept %s cannot be agreed to autorun yet:\n- %s" % (name, "\n- ".join(problems))
        src = plan_source.concept_src(path)
        shas = plan_source.files(src)
        digest = plan_source.digest(src, shas)
        rec = {"path": real, "digest": digest, "by": by, "sid": sid, "via": "terminal", "active": True,
               "t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "name": name,
               "files": {k: {"path": src[k], "sha": shas[k]} for k in plan_source.keys(src)}}
        write_standing(path, rec)
        _jappend(path, ".history.jsonl", {"ev": "give", "by": by, "sid": sid, "digest": digest})
    block = parse_block(_read(path) or "")[0]
    return True, ("autorun agreed: concept %s (%s) @%s by %s. Bots of the role %s may now create runs of it that start on their "
                  "own, inside: %s; limit %s. An edit of the concept, an include or a file beside it withdraws this; "
                  "/playbook autorun %s off ends it.%s" % (
                      name, real, digest[:8], by, ", ".join(block["by"]),
                      "; ".join("%s %s" % (k, describe(v)) for k, v in sorted(block["values"].items())) or "no values",
                      block["limit"][2], name, "".join(" " + w for w in concept_warnings(cfg, path))))


def not_a_person_session(sid: str) -> str:
    """"" when the prompting session may give or withdraw a standing agreement (an interactive session without a role);
    else why not: a bot could type the verb into its own prompt."""
    from . import claude, procs, recipe
    from . import plan as plan_cli
    name = claude.session_title(sid) if sid else ""
    rec = recipe.read(name) if name else None
    role = rec["agent"] if rec and rec.get("agent") and rec.get("session_id") == sid else plan_cli.cmdline_role()
    if role:
        return "this session runs the role %s — only a person's own session may give or withdraw a standing agreement" % role
    # the WHOLE chain: a bot in `claude --agent devops` can run `claude -p "/playbook autorun X"` — the nearest claude is plain
    for p in procs.ancestors(os.getpid()):
        if procs.is_claude(p):
            flags = [a for a in procs.cmdline(p)[1:] if a in ("--agent", "--bg", "--bg-spare", "-p", "--print")]
            if flags:
                return ("a Claude process above this one runs with %s (a role, a background or a print session) — only a "
                        "person's own interactive session may give or withdraw a standing agreement" % flags[0])
    if procs.in_background():
        return "this is a background session — only a person's own interactive session may give or withdraw a standing agreement"
    return ""


def eligible(cfg: dict, concept: str) -> bool:
    """The caller takes the autorun path only when its ROLE (verified against its own session id) is in `by:` of a valid
    block; anyone else — a person, a session without a role — gets the ordinary `new --case`."""
    from . import plan as plan_cli
    block, _ = parse_block(_read(concept) or "")
    who = plan_cli.caller(strict=True)
    return bool(block and who[0] and who[1] in block["by"])


# a run started by autorun -------------------------------------------------------------------------------------------------

def _between() -> None:
    """Between the check and the record — a seam for the tests (a file swapped here must not be agreed)."""


def evaluate(cfg: dict, name: str, case: str, who: Tuple[str, str, str]) -> dict:
    """Everything `create` decides, from ONE read of the bytes: {"reason": "" when the run is inside the bounds,
    "block", "standing", "src", "digest", "files", "values"}. Never writes."""
    from . import plan as plan_cli
    cname, role, _ = who
    ev = {"reason": "", "block": None, "standing": None, "src": None, "digest": "", "files": {}, "values": {}, "concept": ""}

    def no(reason: str) -> dict:
        ev["reason"] = reason
        return ev

    src, err = plan_source.case_source(case, True)
    if not src or not src.get("concept"):
        return no(err or "values.env names no concept ('# concept: <path>')")
    ev["src"], ev["concept"] = src, src["concept"]
    blobs, xbits = plan_source.snapshot(src)
    shas = plan_source.files_of(src, blobs, xbits)
    ev["files"] = {k: {"path": src[k], "sha": shas[k]} for k in plan_source.keys(src)}
    ev["digest"] = plan_source.digest(src, shas)
    texts = {}
    for k in plan_source.keys(src):
        if not k.startswith(plan_source.BYTE_KEYS):
            texts[k] = plan_source.text_of(blobs.get(k))
            if texts[k] is None:
                return no("%s %s is missing or not UTF-8" % (k, src[k]))
    raw = texts["concept"]
    block, errors = parse_block(raw)
    ev["block"] = block
    if block is None:
        return no("the concept has no valid autorun: block (%s)" % ("; ".join(errors) or "none"))
    cname_c = concept_name(src["concept"])
    if not cname:
        return no("no named session — a bare script has no identity; a trigger wakes the bot's session and the bot creates "
                  "the run")
    if not role or role not in block["by"]:
        return no("%s (role %s) may not start it — by: %s" % (cname, role or "none", ", ".join(block["by"])))
    sub = {k: src[k] for k in plan_source.keys(src) if k == "concept" or k.startswith((plan_source.INCLUDE,
                                                                                        plan_source.CONCEPT_FILE))}
    std = read_standing(src["concept"])
    ev["standing"] = std
    if not std:
        return no("no standing agreement for the concept %s — the person: /playbook autorun %s" % (cname_c, cname_c))
    if not std.get("active"):
        return no("the standing agreement of concept %s was withdrawn (off by %s)" % (cname_c, std.get("off_by")))
    if std.get("digest") != plan_source.digest(sub, {k: shas[k] for k in sub}):
        return no("the concept %s changed after the standing agreement of %s — the person agrees again: /playbook autorun %s"
                  % (cname_c, std.get("t"), cname_c))
    if {k: shas[k] for k in sub} != {k: (v or {}).get("sha") for k, v in (std.get("files") or {}).items()}:
        return no("the files of the concept differ from the record of the standing agreement of %s" % std.get("t"))
    reader = plan_source.reader(src, texts)
    spliced, sprob = plan_source.splice(raw, src["concept"], reader)
    probs = concept_problems(cfg, raw, spliced, src["concept"])
    if probs:
        return no("the concept does not pass the autorun check: " + "; ".join(probs[:3]))
    entries = sorted(os.listdir(src["case"]))
    if entries != ["values.env"]:
        return no("the run's folder holds more than values.env (%s) — an autorun run has only values.env, so that nothing "
                  "the bot wrote goes unseen" % ", ".join(e for e in entries if e != "values.env"))
    values_text = texts["values"]
    for ch in values_text:
        if ch != "\n" and unicodedata.category(ch) in ("Cc", "Zl", "Zp"):
            return no("values.env has a control character or a line separator (U+%04X) — refused" % ord(ch))
    values, verr = plan_source.parse_values(values_text)
    if verr:
        return no("values.env: " + "; ".join(verr))
    ev["values"] = values
    bad = []
    for k, v in values.items():
        bound = block["values"].get(k)
        r = ("out of bounds: %s is not bounded by the concept's autorun values" % k) if bound is None else check_value(k, v, bound)
        if r:
            bad.append(r)
    if bad:
        return no("; ".join(bad))
    text, hard, bproblems = plan_source.build(src, name, texts)
    if text is None:
        return no("; ".join(hard))
    plan, perr = plan_format.parse(text)
    if plan is None:
        return no("the run does not parse: " + "; ".join(perr))
    plan["source_problems"] = bproblems
    words = (cfg.get("playbook") or {}).get("check_words") or []
    cprob = plan_format.check(plan, plan_cli.known_actors(cfg), plan_cli.people(cfg), words)
    if cprob:
        return no("the run does not pass check: " + "; ".join(cprob[:3]))
    sk = skeleton_problems(spliced, plan)
    if sk:
        return no(sk[0])
    n, period, text_l = block["limit"]
    window = state.now() - period
    started = [r for r in journal(src["concept"]) if r.get("ev") == "started" and float(r.get("ts") or 0) > window]
    if len(started) >= n:
        return no("limit %s reached (%d started in the window)" % (text_l, len(started)))
    return ev


def create(cfg: dict, name: str, case: str, who: Optional[Tuple[str, str, str]] = None) -> dict:
    """`aia playbook new --case <dir>` of a concept with an `autorun:` block: {"outcome": agreed | draft | refused,
    "name", "reason", "concept", …}. The decision, the run's `approve` and the concept's journal are written under the
    concept's lock — two triggers cannot both pass a limit of one."""
    from . import plan as plan_cli
    who = who or plan_cli.caller(strict=True)
    out = {"outcome": "refused", "name": name, "reason": "", "caller": who[0], "concept": ""}
    src, err = plan_source.case_source(case, True)
    if not src or not src.get("concept"):
        out["reason"] = err or "values.env names no concept ('# concept: <path>')"
        return out
    concept = src["concept"]
    out["concept"] = concept_name(concept)
    notify_draft = False
    with concept_lock(concept):
        if plan_store.read(name)[0] is not None or plan_store.source(name):
            out["reason"] = "playbook %r exists" % name
            return out
        ev = evaluate(cfg, name, case, who)
        block = ev["block"]
        n, period = (block["limit"][:2] if block else (10, 86400))
        if not ev["reason"]:
            _between()
        elif len([r for r in journal(concept) if r.get("ev") == "draft" and float(r.get("ts") or 0) > state.now() - period]) >= n:
            out["reason"] = ("too many autorun drafts of this concept (%d per %ds) — no more are created until the person "
                             "has looked at them: aia playbook ls; last reason: %s" % (n, period, ev["reason"]))
            return out
        with plan_store.locked(name):
            plan_source.write_source(plan_store.path(name), {"case": src["case"], "autorun": True}, "")
            if ev["reason"]:
                plan_store.append(name, {"ev": "autorun-draft", "by": who[0], "sid": who[2], "reason": ev["reason"]})
                _jappend(concept, ".autoruns.jsonl", {"ev": "draft", "run": name, "caller": who[0], "reason": ev["reason"]})
                last = max([float(r.get("ts") or 0) for r in journal(concept) if r.get("ev") == "draft-notice"] or [0])
                if state.now() - last >= period:
                    _jappend(concept, ".autoruns.jsonl", {"ev": "draft-notice", "run": name})
                    notify_draft = True
            else:
                std = ev["standing"]
                plan_store.append(name, {"ev": "approve", "by": who[0], "via": "autorun", "sid": who[2], "sha": ev["digest"],
                                         "files": ev["files"], "standing_by": std.get("by"), "standing": std.get("digest"),
                                         "values": ev["values"]})
                _jappend(concept, ".autoruns.jsonl", {"ev": "started", "run": name, "caller": who[0], "role": who[1],
                                                      "values": ev["values"], "standing": std.get("digest")})
    out.update(outcome="draft" if ev["reason"] else "agreed", reason=ev["reason"])
    std = ev["standing"] or {}
    out.update(standing_by=std.get("by") or "", standing=(std.get("digest") or "")[:8])
    from . import plan_handover
    try:
        if ev["reason"]:
            if notify_draft:
                plan_handover.autorun_draft_notice(cfg, name, out["concept"], who[0], ev["reason"], std, period)
        else:
            plan_handover.autorun_started(cfg, name, who[0], ev["values"], std)
    except Exception as e:  # a notice never undoes a run
        state.log("plan", "%s autorun notice: %r" % (name, e))
    return out
