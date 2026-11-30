"""A plan built from a concept and the values of one case (plan spec: "A concept and the values of a case").

  {data}/plans/<name>/source.json   {"concept": <abs path>, "values": <abs path>} — references, not copies

The plan text is the concept with `${NAME}` replaced by the values; `$${…}` is a literal `${…}`. The agreement is the
digest of the pair: sha256 of "concept\\t<path>\\t<sha256>\\nvalues\\t<path>\\t<sha256>\\n" — an edit or a move of
either file withdraws it, and an edit of a concept withdraws it from every case built on it.
"""

from __future__ import annotations

import json
import os
import re
from typing import Dict, List, Optional, Tuple

from . import plan_format

NAME = re.compile(r"^[A-Z][A-Z0-9_]*$")
PLACEHOLDER = re.compile(r"(?<!\$)\$\{([A-Z][A-Z0-9_]*)\}")
LITERAL = "\x00LIT\x00"


def path(plans_dir: str) -> str:
    return os.path.join(plans_dir, "source.json")


def read_source(plans_dir: str) -> Optional[dict]:
    try:
        with open(path(plans_dir), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("case"):  # a case folder: re-read, the concept line may change
            return case_source(data["case"])[0]
        return data if isinstance(data, dict) and data.get("concept") and data.get("values") else None
    except (OSError, ValueError):
        return None


def write_source(plans_dir: str, concept: str, values: str) -> str:
    os.makedirs(plans_dir, mode=0o700, exist_ok=True)
    p = path(plans_dir)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(concept if isinstance(concept, dict) else {"concept": os.path.abspath(concept),
                                                              "values": os.path.abspath(values)}, f, indent=1)
        f.write("\n")
    os.replace(p + ".tmp", p)
    return p


def parse_values(text: str) -> Tuple[Dict[str, str], List[str]]:
    out, errors = {}, []
    for no, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        k, eq, v = s.partition("=")
        k, v = k.strip(), v.strip()
        if not eq or not NAME.match(k):
            errors.append("values line %d: not NAME=value: %s" % (no, s))
            continue
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":
            v = v[1:-1]
        if k in out:
            errors.append("values line %d: %s given twice" % (no, k))
        out[k] = v
    return out, errors


def expand(concept: str, values: Dict[str, str], builtin=frozenset()) -> Tuple[str, List[str]]:
    """(text, problems): one pass; unknown ${NAME} stays (and is a problem); a value the concept does not use is a
    problem; `$${…}` becomes a literal `${…}`."""
    used = set(PLACEHOLDER.findall(concept))
    problems = ["unexpanded ${%s} — no such value" % n for n in sorted(used - set(values))]
    problems += ["value %s is not used by the concept" % n for n in sorted(set(values) - used - set(builtin))]
    text = concept.replace("$${", LITERAL)
    text = PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), text)
    return text.replace(LITERAL, "${"), problems


CONCEPT_LINE = re.compile(r"^#\s*concept:\s*(\S+)\s*$", re.M)


def concept_of(values_path: str) -> Optional[str]:
    """The concept a values file names in a `# concept: <path>` comment: relative to the root of the git repository
    the values file is in (else to its directory). None — no such line."""
    try:
        with open(values_path, encoding="utf-8") as f:
            m = CONCEPT_LINE.search(f.read())
    except OSError:
        return None
    if not m:
        return None
    rel = m.group(1)
    if os.path.isabs(rel):
        return rel
    import subprocess
    here = os.path.dirname(os.path.abspath(values_path))
    try:
        top = subprocess.run(["git", "-C", here, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        top = ""
    if top:
        return os.path.normpath(os.path.join(top, rel))
    # no git here (a bare CI image): the job runs at the root of the checkout; else next to the values file
    for base in (os.getcwd(), here):
        if os.path.exists(os.path.join(base, rel)):
            return os.path.normpath(os.path.join(base, rel))
    return os.path.normpath(os.path.join(here, rel))


KEYS = ("concept", "values", "readme")  # the order of the digest; `readme` — only in a case folder
CASE_PREFIX = re.compile(r"^\d{8}-\d{4}_")


def keys(src: dict) -> Tuple[str, ...]:
    return tuple(k for k in KEYS if src.get(k))


def case_source(case_dir: str) -> Tuple[Optional[dict], str]:
    """A case folder: <dir>/values.env (naming its concept), <dir>/README.md (why, decisions, window — agreed too);
    `result.md` written after the work is not part of it. (source, error)."""
    d = os.path.abspath(case_dir)
    values = os.path.join(d, "values.env")
    if not os.path.isdir(d):
        return None, "no case folder %s" % case_dir
    concept = concept_of(values) if os.path.isfile(values) else None
    return {"case": d, "concept": concept or "", "values": values, "readme": os.path.join(d, "README.md")}, ""


def case_name(case_dir: str) -> str:
    """The plan's name from a case folder: its name without the `YYYYMMDD-HHMM_` start prefix."""
    return CASE_PREFIX.sub("", os.path.basename(os.path.abspath(case_dir).rstrip(os.sep)))


def repo_path(p: str) -> str:
    """`p` relative to the root of its git repository (how a merge request names it), else as it is."""
    import subprocess
    try:
        top = subprocess.run(["git", "-C", os.path.dirname(p), "rev-parse", "--show-toplevel"], capture_output=True,
                             text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        top = ""
    return os.path.relpath(p, top) if top and os.path.abspath(p).startswith(top + os.sep) else p


def files(src: dict) -> Dict[str, Optional[str]]:
    """{"concept"|"values"|"readme": sha256 | None} of the files now (None — missing)."""
    out = {}
    for k in keys(src):
        try:
            with open(src[k], encoding="utf-8", newline="") as f:
                out[k] = plan_format.sha(f.read())
        except OSError:
            out[k] = None
    return out


def digest(src: dict, shas: Dict[str, Optional[str]]) -> str:
    """sha256 of "<key>\t<path>\t<sha256>\n" for concept, values (and the case README) in this order; a pair without a
    README digests exactly as before."""
    return plan_format.sha("".join("%s\t%s\t%s\n" % (k, src[k], shas.get(k) or "-") for k in keys(src)))


BUILTIN = ("PLAN",)  # ${PLAN} — the name of the case (a person's step says "/agree ${PLAN} <step>")


def build(src: dict, name: str = "") -> Tuple[Optional[str], List[str], List[str]]:
    """(expanded text or None, parse errors that stop reading, problems for check)."""
    texts = {}
    if src.get("case") and not src.get("concept"):
        return None, ["case %s: no concept — values.env needs a '# concept: <path>' line (or values.env is missing)"
                      % src["case"]], []
    for k in keys(src):
        try:
            with open(src[k], encoding="utf-8", newline="") as f:
                texts[k] = f.read()
        except OSError:
            return None, ["%s %s is missing" % (k, src[k])], []
    values, verr = parse_values(texts["values"])
    verr += ["values: %s is built in (the name of the case) — do not set it" % k for k in BUILTIN if k in values]
    builtin = {"PLAN": name} if name else {}
    text, problems = expand(texts["concept"], dict(values, **builtin), builtin=set(builtin))
    return text, [], verr + problems


def changed(src: dict, agreed: dict) -> List[str]:
    """Which files differ from the ones agreed (the approve record keeps their digests)."""
    now = files(src)
    was = (agreed or {}).get("files") or {}
    out = []
    for k in keys(src):
        if was.get(k) and was[k].get("path") != src[k]:
            out.append("%s moved: %s → %s" % (k, was[k].get("path"), src[k]))
        elif was.get(k) and was[k].get("sha") != now[k]:
            out.append("%s %s changed" % (k, src[k]) if now[k] else "%s %s is missing" % (k, src[k]))
    return out
