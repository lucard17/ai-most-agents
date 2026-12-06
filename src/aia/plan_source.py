"""A plan built from a concept and the values of one case (plan spec: "A concept and the values of a case").

  {data}/plans/<name>/source.json   {"concept": <abs path>, "values": <abs path>} — references, not copies

The plan text is the concept with `${NAME}` replaced by the values; `$${…}` is a literal `${…}`. The agreement is the
digest of the pair: sha256 of "concept\\t<path>\\t<sha256>\\nvalues\\t<path>\\t<sha256>\\n" — an edit or a move of
either file withdraws it, and an edit of a concept withdraws it from every case built on it.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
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
            return case_source(data["case"], bool(data.get("autorun")))[0]
        return with_includes(data) if isinstance(data, dict) and data.get("concept") and data.get("values") else None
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


def resolve(holder: str, rel: str) -> str:
    """A path written in a directive of the file `holder`, relative to it: from the root of holder's git repository;
    without git (a bare CI image) from the working directory when the path is there, else from holder's directory."""
    if os.path.isabs(rel):
        return rel
    import subprocess
    here = os.path.dirname(os.path.abspath(holder))
    try:
        top = subprocess.run(["git", "-C", here, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        top = ""
    if top:
        return os.path.normpath(os.path.join(top, rel))
    for base in (os.getcwd(), here):
        if os.path.exists(os.path.join(base, rel)):
            return os.path.normpath(os.path.join(base, rel))
    return os.path.normpath(os.path.join(here, rel))


def concept_of(values_path: str) -> Optional[str]:
    """The concept a values file names in a `# concept: <path>` comment. None — no such line."""
    try:
        with open(values_path, encoding="utf-8") as f:
            m = CONCEPT_LINE.search(f.read())
    except OSError:
        return None
    return resolve(values_path, m.group(1)) if m else None


KEYS = ("concept", "values", "readme")  # the order of the digest; `readme` — only in a case folder
CASE_PREFIX = re.compile(r"^\d{8}-\d{4}_")
INCLUDE_LINE = re.compile(r"^#\s*include:\s*(\S+)\s*$", re.M)
INCLUDE = "include:"  # a digest key of an included file: "include:<path from the repo root>"


FILE = "file:"  # a digest key of a file of the case folder: "file:<POSIX path in the folder>"
CONCEPT_FILE = "concept-file:"  # ... of the folder of a concept named plan.md: "concept-file:<POSIX path in that folder>"
BYTE_KEYS = (FILE, CONCEPT_FILE)  # hashed as bytes, with the executable bit; the folder's own path stays out of the digest
CONCEPT_NAME = "plan.md"  # only a concept with this name owns its folder
CONCEPT_BASE_FILES = (CONCEPT_NAME, "result.md")  # the concept itself (its own key) and what is written after the work
CONCEPT_SKIP_DIRS = ("runs",)  # the cases: each is agreed by its own digest
IGNORED_DIRS = ("__pycache__", ".git")
IGNORED_SUFFIXES = (".pyc", ".pyo", ".log", ".swp", "~")
IGNORED_NAMES = (".DS_Store",)
BASE_FILES = ("values.env", "README.md", "result.md")  # their own keys, or written after the work (top level only)
MAX_FILES, MAX_BYTES = 200, 5 * 1024 * 1024
CHUNK = 1024 * 1024  # files are hashed in chunks


def keys(src: dict) -> Tuple[str, ...]:
    """What the agreement is of, in digest order: concept, values, the case README, then the included files in the
    order their directives appear, then the other files of the case folder, then the files of the concept's folder
    (each group sorted bytewise by path)."""
    def group(prefix):
        return tuple(sorted((k for k in src if k.startswith(prefix) and src[k]), key=lambda k: k.encode("utf-8")))
    return (tuple(k for k in KEYS if src.get(k)) + tuple(k for k in src if k.startswith(INCLUDE) and src[k])
            + group(FILE) + group(CONCEPT_FILE))


def _ignored(rel: str, base_files=BASE_FILES) -> bool:
    parts = rel.split("/")
    return (any(d in IGNORED_DIRS for d in parts[:-1]) or parts[-1] in IGNORED_NAMES
            or parts[-1].endswith(IGNORED_SUFFIXES) or (len(parts) == 1 and parts[0] in base_files))


def folder_files(case_dir: str, base_files=BASE_FILES, skip_dirs=(), concept: str = "", exclude=frozenset(),
                 errors: Optional[list] = None) -> List[str]:
    """Paths (POSIX, relative to the folder) of every regular file or symlink under the folder that is not on the fixed
    ignore list — the part of the agreement that is not named anywhere. `base_files` are the top-level files that
    have their own keys; `skip_dirs` are top-level subfolders left out (directories only). `concept` — the path of the
    concept whose folder this is. A case folder is NOT recognised by its content (a forged `values.env` would
    hide scripts): cases live in `skip_dirs` (`runs/`). At the top level `.work/`, `.hg/` and a plain file `.git`
    stay out (a `.git` directory is skipped at any depth). `exclude` — real paths already in the agreement. A symlinked directory is always an
    entry (refused by `check`), before any skip. A FIFO, socket or device is skipped (it would hang the hash).
    A directory that cannot be read is appended to `errors`. The walk stops after MAX_FILES + 1 entries."""
    out = []
    for top, dirs, names in os.walk(case_dir, onerror=(errors.append if errors is not None else None)):
        dirs.sort()
        names.sort()
        names = names + [d for d in dirs if os.path.islink(os.path.join(top, d))]  # a symlinked directory: refused,
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(top, d))]  # before any skip or ignore
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        if top == case_dir:
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            if concept:
                dirs[:] = [d for d in dirs if d not in (".work", ".hg")]
        real_top = os.path.realpath(top)
        for n in names:
            full = os.path.join(top, n)
            try:
                mode = os.lstat(full).st_mode
            except OSError:
                mode = stat.S_IFREG  # `check` will say unreadable
            if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
                continue
            rel = os.path.relpath(full, case_dir).replace(os.sep, "/")
            if _ignored(rel, base_files) or (concept and rel == ".git" and stat.S_ISREG(mode)) \
                    or os.path.join(real_top, n) in exclude:
                continue
            out.append(rel)
            if len(out) > MAX_FILES:
                return sorted(out, key=lambda r: r.encode("utf-8"))
    return sorted(out, key=lambda r: r.encode("utf-8"))


def with_folder(src: dict) -> dict:
    """`src` of a case plus a key per file of the folder: "file:<path>" = the absolute path. A file that is also an
    include is listed once, as the include."""
    case = src.get("case")
    if not case:
        return src
    taken = {v for k, v in src.items() if k.startswith(INCLUDE)}
    for rel in folder_files(case):
        p = os.path.join(case, rel)
        if p not in taken:
            src[FILE + rel] = p
    return src


def _taken(src: dict) -> set:
    """Real paths already in the agreement (concept, values, readme, include:, file:) — never listed a second time."""
    return {os.path.realpath(v) for k, v in src.items()
            if v and (k in KEYS or k.startswith((INCLUDE, FILE)))}


def _concept_dir(src: dict) -> Optional[str]:
    concept = (src or {}).get("concept") or ""
    return os.path.dirname(concept) if os.path.basename(concept) == CONCEPT_NAME else None


def _concept_entries(src: dict, errors: Optional[list] = None) -> List[str]:
    return folder_files(_concept_dir(src), CONCEPT_BASE_FILES, CONCEPT_SKIP_DIRS,
                        concept=src["concept"],
                        exclude=_taken(src), errors=errors)


def with_concept_folder(src: dict) -> dict:
    """`src` plus a key per file beside a concept named plan.md: "concept-file:<path>" = the absolute path. Only a
    concept in its own folder (<dir>/plan.md) owns <dir>; `runs/` (the cases), the top-level `.work/` and a file that is already in the agreement are
    left out. A case-like folder elsewhere is an ordinary folder."""
    here = _concept_dir(src)
    if here:
        for rel in _concept_entries(src):
            src[CONCEPT_FILE + rel] = os.path.join(here, rel)
    return src


def warnings(src: Optional[dict]) -> List[str]:
    """What `check` says without refusing: a concept that is not `plan.md` owns no folder."""
    concept = (src or {}).get("concept") or ""
    if concept and os.path.basename(concept) != CONCEPT_NAME:
        return ["WARNING: the concept has no folder of its own — the files next to it are not part of the agreement "
                "(name it plan.md in its own folder to agree them)"]
    return []


def folder_problems(src: dict, prefix: str = FILE) -> List[str]:
    """What keeps a folder from being agreed: a symlink, an unreadable file, more than 200 files or 5 MB — of the case
    folder (`file:`) or of the concept's folder (`concept-file:`)."""
    what = "the case folder" if prefix == FILE else "the concept folder"
    out, total, n = [], 0, 0
    for k in keys(src):
        if not k.startswith(prefix):
            continue
        n += 1
        p = src[k]
        if os.path.islink(p):
            out.append("%s %s is a symlink — it can point outside the folder or change on its own; copy the file" % (k, p))
            continue
        try:
            total += os.stat(p).st_size
            with open(p, "rb"):
                pass
        except OSError as e:
            out.append("%s %s is unreadable: %s" % (k, p, e.strerror or e))
    errors = []
    if prefix == FILE and src.get("case"):
        folder_files(src["case"], errors=errors)
    elif prefix == CONCEPT_FILE and _concept_dir(src):
        _concept_entries(src, errors)
    for e in errors:
        out.append("%s: directory %s is unreadable: %s" % (what, e.filename, e.strerror or e))
    if n > MAX_FILES:
        out.append("%s has more than %d files — it is not a data store; outputs go to result.md or "
                   "elsewhere" % (what, MAX_FILES))
    if total > MAX_BYTES:
        out.append("%s's files are more than %d MB in total" % (what, MAX_BYTES // (1024 * 1024)))
    return out


def with_includes(src: Optional[dict], concept_folder: bool = True) -> Optional[dict]:
    """`src` plus a key per `# include:` line of the concept: "include:<path from the repo root>" = the absolute path.
    Re-read on every read, so a directive added later joins the agreement (and withdraws it). A file that is missing is
    still listed — `check` names it, `show` prints MISSING."""
    concept = (src or {}).get("concept") or ""
    if not concept:
        return src
    try:
        with open(concept, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return src
    for rel in INCLUDE_LINE.findall(text):
        p = resolve(concept, rel)
        src.setdefault(INCLUDE + repo_path(p), p)
    return with_concept_folder(src) if concept_folder else src


def splice(text: str, concept: str, read=None) -> Tuple[str, List[str]]:
    """(text with every `# include:` line replaced by that file's text, problems). Spliced before the values are
    substituted, so a fragment is parameterized by the case; a fragment that itself includes is refused (depth 1 —
    cycles are impossible by construction). A missing fragment needs no error here: it is one of `keys(src)`, so
    `build`'s read loop reports it as missing and `check` refuses. `read(path)` — the text of a fragment from bytes
    already read (the autorun path checks and records the same bytes), None — missing; default: the file."""
    problems = []

    def fragment(p: str) -> Optional[str]:
        if read is not None:
            return read(p)
        if not os.path.isfile(p):
            return None
        with open(p, encoding="utf-8") as f:
            return f.read()

    for rel in INCLUDE_LINE.findall(text):
        p = resolve(concept, rel)
        body = fragment(p)
        if body is not None and INCLUDE_LINE.search(body):
            problems.append("include %s itself has an `# include:` — depth is 1, put the rest in the concept" % p)

    def one(m: re.Match) -> str:
        body = fragment(resolve(concept, m.group(1)))
        if body is None:
            return m.group(0)
        return INCLUDE_LINE.sub("", body).rstrip("\n") + "\n"

    return INCLUDE_LINE.sub(one, text), problems


def case_source(case_dir: str, autorun: bool = False) -> Tuple[Optional[dict], str]:
    """A case folder: <dir>/values.env (naming its concept), <dir>/README.md (why, decisions, window — agreed too);
    `result.md` written after the work is not part of it. (source, error). A run started by autorun (playbook-autorun)
    needs no README: it is part of the agreement only when the file exists (one added later withdraws it)."""
    d = os.path.abspath(case_dir)
    values = os.path.join(d, "values.env")
    if not os.path.isdir(d):
        return None, "no case folder %s" % case_dir
    concept = concept_of(values) if os.path.isfile(values) else None
    src = {"case": d, "concept": concept or "", "values": values, "readme": os.path.join(d, "README.md")}
    if autorun and not os.path.isfile(src["readme"]):
        del src["readme"]
    return with_concept_folder(with_folder(with_includes(src, False))), ""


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
    """{key: sha256 | None} of the files now (None — missing or unreadable). A file of the case folder is hashed as
    bytes, and an executable one carries a `\tx` suffix after the hash."""
    out = {}
    for k in keys(src):
        if k.startswith(BYTE_KEYS):
            try:
                h = hashlib.sha256()
                with open(src[k], "rb") as f:
                    for chunk in iter(lambda: f.read(CHUNK), b""):
                        h.update(chunk)
                out[k] = h.hexdigest() + ("\tx" if os.access(src[k], os.X_OK) else "")
            except OSError:
                out[k] = None
            continue
        try:
            with open(src[k], encoding="utf-8", newline="") as f:
                out[k] = plan_format.sha(f.read())
        except OSError:
            out[k] = None
    return out


def digest(src: dict, shas: Dict[str, Optional[str]]) -> str:
    """sha256 of "<key>\t<path>\t<sha256>\n" for concept, values (and the case README) in this order; a pair without a
    README digests exactly as before."""
    return plan_format.sha("".join(
        ("%s\t%s\n" % (k, shas.get(k) or "-")) if k.startswith(BYTE_KEYS)  # the folder's own path stays out of the entry
        else "%s\t%s\t%s\n" % (k, src[k], shas.get(k) or "-") for k in keys(src)))


def snapshot(src: dict) -> Tuple[Dict[str, Optional[bytes]], Dict[str, bool]]:
    """The bytes of every key of the agreement, read once: ({key: bytes | None}, {key: executable}). The autorun path
    checks the bounds on these bytes and records the digest of these same bytes (a file swapped in between is then
    simply not agreed)."""
    blobs, xbits = {}, {}
    for k in keys(src):
        try:
            with open(src[k], "rb") as f:
                blobs[k] = f.read()
            xbits[k] = os.access(src[k], os.X_OK)
        except OSError:
            blobs[k], xbits[k] = None, False
    return blobs, xbits


def text_of(blob: Optional[bytes]) -> Optional[str]:
    try:
        return None if blob is None else blob.decode("utf-8")
    except UnicodeDecodeError:
        return None


def files_of(src: dict, blobs: Dict[str, Optional[bytes]], xbits: Dict[str, bool]) -> Dict[str, Optional[str]]:
    """What `files(src)` returns, computed from a snapshot."""
    out = {}
    for k in keys(src):
        b = blobs.get(k)
        if b is None:
            out[k] = None
        elif k.startswith(BYTE_KEYS):
            out[k] = hashlib.sha256(b).hexdigest() + ("\tx" if xbits.get(k) else "")
        else:
            t = text_of(b)
            out[k] = None if t is None else plan_format.sha(t)
    return out


def concept_src(concept: str) -> dict:
    """The part of an agreement that belongs to the concept alone: the file, its includes and the files beside it."""
    return with_includes({"concept": os.path.abspath(concept)})


def concept_digest(concept: str) -> str:
    """The digest of a concept on its own (concept, includes, `concept-file:` entries — the same keys and rules as a run's,
    minus values / README / case files): the standing agreement of playbook-autorun is of this."""
    src = concept_src(concept)
    return digest(src, files(src))


BUILTIN = ("PLAN",)  # ${PLAN} — the name of the case (a person's step says "/playbook agree ${PLAN} <step>")


def build(src: dict, name: str = "", preloaded: Optional[Dict[str, str]] = None) -> Tuple[Optional[str], List[str], List[str]]:
    """(expanded text or None, parse errors that stop reading, problems for check). `preloaded` — {key: text} already
    read (the autorun path: the bytes that were checked are the bytes that are expanded)."""
    texts = {}
    if src.get("case") and not src.get("concept"):
        return None, ["case %s: no concept — values.env needs a '# concept: <path>' line (or values.env is missing)"
                      % src["case"]], []
    for k in keys(src):
        if k.startswith(BYTE_KEYS):  # bytes, not text: `check` reads the problems from folder_problems
            continue
        if preloaded is not None:
            if preloaded.get(k) is None:
                return None, ["%s %s is missing" % (k, src[k])], []
            texts[k] = preloaded[k]
            continue
        try:
            with open(src[k], encoding="utf-8", newline="") as f:
                texts[k] = f.read()
        except OSError:
            return None, ["%s %s is missing" % (k, src[k])], []
    texts["concept"], iproblems = splice(texts["concept"], src["concept"], reader(src, preloaded))
    values, verr = parse_values(texts["values"])
    verr += ["values: %s is built in (the name of the case) — do not set it" % k for k in BUILTIN if k in values]
    builtin = {"PLAN": name} if name else {}
    text, problems = expand(texts["concept"], dict(values, **builtin), builtin=set(builtin))
    return text, [], verr + iproblems + folder_problems(src) + folder_problems(src, CONCEPT_FILE) + problems


def reader(src: dict, preloaded: Optional[Dict[str, str]]):
    """A fragment reader over preloaded texts for `splice`; None — read the disk."""
    if preloaded is None:
        return None
    by_path = {src[k]: preloaded.get(k) for k in keys(src) if k.startswith(INCLUDE)}
    return lambda p: by_path.get(p)


def changed(src: dict, agreed: dict) -> List[str]:
    """Which files differ from the ones agreed (the approve record keeps their digests)."""
    now = files(src)
    was = (agreed or {}).get("files") or {}
    out = []
    for k in keys(src):
        if k not in was:
            out.append("%s %s is new since the agreement" % (k, src[k]))
        elif was[k].get("path") != src[k] and not k.startswith(BYTE_KEYS):
            out.append("%s moved: %s → %s" % (k, was[k].get("path"), src[k]))
        elif was[k].get("sha") != now[k]:
            out.append("%s %s changed" % (k, src[k]) if now[k] else "%s %s is missing" % (k, src[k]))
    out += ["%s %s is no longer part of the plan" % (k, was[k].get("path")) for k in was if k not in now]
    return out
