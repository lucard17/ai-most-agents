"""aia identity — bring an identity wrapper to the wrapper contract (see docs/recipes-and-restart.md, "Wrapper contract").

  aia identity ls [--json]                        discovered identities: path, whether the contract is met, sessions using it
  aia identity check <name> [--json]              exit 0 met, 1 not met (says what is missing)
  aia identity fix <name> [--dry] [--yes]         show the minimal edit as a diff; with --yes write it (backup first, atomic,
                                                  re-checked, restored on any failure); a shape it cannot read is refused
  aia identity undo <name>                        restore the newest backup `<file>.aia-bak-<stamp>`

The contract: the wrapper ENDS with an `exec` of the program named by `AIA_INNER` (default `claude-capped`). The edit is
one line: the last line `exec claude-capped|claude …` gets its program replaced by `"${AIA_INNER:-claude-capped}"`.
Only a discovered identity (`providers.identities`) found as a real file on PATH is ever touched — no path argument.
Output names things (identity, path, sessions); file contents are never printed except the one changed line in the diff
(no context lines, so nothing around it can leak)."""

from __future__ import annotations

import datetime
import difflib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
from typing import List, Optional, Tuple

from . import config, providers, recipe, state

NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SHELLS = re.compile(r"^#!\s*(?:\S*/)?(?:env\s+(?:-S\s+)?)?(?:ba|z|da|k)?sh(?:\s|$)")
INNER_FORM = '"${AIA_INNER:-claude-capped}"'
# the program position of an exec that honors the contract
MET = re.compile(r'^\s*exec\s+(?:"\$\{AIA_INNER(?::?[-?=+][^}"]*|)\}"|"\$AIA_INNER"|\$\{AIA_INNER(?::?[-?=+][^}\s"]*|)\}|\$AIA_INNER)(?=\s|$)')
HARD = re.compile(r'^exec\s+("?)(claude-capped|claude)\1(\s.*)?$')   # column 0, a bare program name
ANY_CLAUDE_EXEC = re.compile(r'\bexec\s+["\']?(?:\S*/)?claude\b')
UNSAFE_REST = re.compile(r'[;|&<>`]|\$\(|\\$')
MAX_BYTES = 1 << 20
BAK = ".aia-bak-"


class Refused(Exception):
    """A wrapper (or a request) the tool will not touch; the message is the reason."""


def _say(msg: str) -> None:
    print(msg, file=sys.stderr)


# reading a wrapper -----------------------------------------------------------------------------------------------------

def _code_lines(lines: List[str]) -> List[int]:
    return [i for i, ln in enumerate(lines) if ln.strip() and not ln.lstrip().startswith("#")]


def analyse(text: str) -> Tuple[bool, str]:
    """(met, what is missing) — a static look at the LAST `exec` line of a wrapper."""
    lines = text.splitlines()
    execs = [i for i in _code_lines(lines) if lines[i].lstrip().startswith("exec ") or lines[i].strip() == "exec"]
    if not execs:
        return False, "no exec line: the wrapper must end with an exec of the program named by AIA_INNER"
    last = lines[execs[-1]]
    if MET.match(last):
        return True, ""
    return False, "the last exec line does not run the program named by AIA_INNER (it must be exec \"%s\" …)" % \
        "${AIA_INNER:-claude-capped}"


def plan(text: str) -> Tuple[Optional[str], str]:
    """(new text, "") — the minimal edit; (None, reason) — the shape is not recognised unambiguously, never guess."""
    if not text:
        raise Refused("the file is empty")
    if "\x00" in text or "\r" in text:
        raise Refused("not a plain unix text script (binary or CRLF)")
    lines = text.splitlines(keepends=True)
    if not SHELLS.match(lines[0]):
        raise Refused("no shell shebang on the first line (only sh/bash/zsh/dash/ksh scripts are edited)")
    plain = [ln.rstrip("\n") for ln in lines]
    if "AIA_INNER" in text:
        met, _ = analyse(text)
        if met:
            return text, ""
        raise Refused("AIA_INNER is already used in another way; edit it by hand")
    code = _code_lines(plain)
    execs = [i for i in code if ANY_CLAUDE_EXEC.search(plain[i])]
    if not execs:
        raise Refused("no exec of claude-capped or claude found")
    if len(execs) > 1:
        raise Refused("several lines exec claude: which one is the end is ambiguous")
    i = execs[0]
    if i != code[-1]:
        raise Refused("the exec is not the last command of the script")
    m = HARD.match(plain[i])
    if not m:
        raise Refused("the exec line is not a plain `exec claude-capped|claude …` at the start of its line "
                      "(indented, a path, a variable, or another program)")
    rest = m.group(3) or ""
    if UNSAFE_REST.search(rest):
        raise Refused("the exec line has a pipe, list, redirection, substitution or continuation after the program")
    if i > 0 and plain[i - 1].endswith("\\"):
        raise Refused("the exec line continues a command from the line above")
    end = lines[i][len(plain[i]):]
    lines[i] = "exec " + INNER_FORM + rest + end
    return "".join(lines), ""


def contract_ok(path: str) -> bool:
    try:
        with open(path, encoding="utf-8") as f:
            return analyse(f.read())[0]
    except (OSError, ValueError):
        return False


# finding the file --------------------------------------------------------------------------------------------------------

def locate(cfg: dict, name: str) -> str:
    """The path of a discovered identity as found on PATH. Refused: not a name, not discovered, not on PATH, not a file."""
    if not NAME_OK.match(name or "") or name not in providers.identities(cfg):
        raise Refused("%r is not a discovered identity (aia identity ls)" % name)
    for d in (os.environ.get("PATH") or "").split(os.pathsep):
        p = os.path.join(d or ".", name)
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    raise Refused("identity %s not found as an executable file on PATH" % name)


def _text(real: str) -> str:
    try:
        if os.path.getsize(real) > MAX_BYTES:
            raise Refused("the file is too large to be a wrapper")
        with open(real, "rb") as f:
            return f.read().decode("utf-8")
    except UnicodeDecodeError:
        raise Refused("the file is not UTF-8 text")
    except OSError as e:
        raise Refused("cannot read the file: %s" % e.strerror)


def _sessions(name: str) -> List[str]:
    try:
        names = sorted(fn[:-5] for fn in os.listdir(state.data_dir("recipes")) if fn.endswith(".json"))
    except OSError:
        return []
    return [n for n in names if (recipe.read(n) or {}).get("identity") == name]


# writing ------------------------------------------------------------------------------------------------------------------

def make_backup(real: str, data: bytes) -> str:
    """`<file>.aia-bak-<UTC stamp>` beside the real file: mode 0600 (never executable, so it is not taken for an identity)."""
    for _ in range(20):
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        bak = real + BAK + stamp
        try:
            fd = os.open(bak, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        return bak
    raise Refused("cannot name a backup file")


def atomic_write(real: str, data: bytes) -> None:
    """Temp file in the same directory (the file's own mode), fsync, rename over it."""
    mode = stat.S_IMODE(os.stat(real).st_mode)
    fd, tmp = tempfile.mkstemp(prefix=".aia-tmp-", dir=os.path.dirname(real))
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, real)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _writable(real: str) -> None:
    if not os.access(real, os.W_OK) or not os.access(os.path.dirname(real), os.W_OK):
        raise Refused("no write permission for the file or its directory")


def _backups(real: str) -> List[str]:
    d, base = os.path.dirname(real), os.path.basename(real) + BAK
    return sorted(os.path.join(d, n) for n in os.listdir(d) if n.startswith(base))


# commands -----------------------------------------------------------------------------------------------------------------

def _flags(argv: List[str], allowed: tuple, positional: int):
    flags = [a for a in argv if a.startswith("-")]
    pos = [a for a in argv if not a.startswith("-")]
    if len(pos) != positional or any(f not in allowed for f in flags):
        return None
    return pos, set(flags)


def _ls(argv, cfg) -> int:
    got = _flags(argv, ("--json",), 0)
    if got is None:
        return _usage()
    rows = []
    for n in providers.identities(cfg):
        try:
            p = locate(cfg, n)
            ok = analyse(_text(os.path.realpath(p)))[0]
        except Refused:
            p, ok = "", False
        rows.append({"name": n, "path": p, "ok": ok, "sessions": _sessions(n)})
    if "--json" in got[1]:
        print(json.dumps(rows))
        return 0
    if not rows:
        print("no identities discovered")
    for r in rows:
        print("%-28s %-9s %s%s" % (r["name"], "contract" if r["ok"] else "NO", r["path"] or "(not on PATH)",
                                   "  sessions: " + " ".join(r["sessions"]) if r["sessions"] else ""))
    return 0


def _check(argv, cfg) -> int:
    got = _flags(argv, ("--json",), 1)
    if got is None:
        return _usage()
    name = got[0][0]
    path = locate(cfg, name)
    ok, missing = analyse(_text(os.path.realpath(path)))
    if "--json" in got[1]:
        print(json.dumps({"name": name, "ok": ok, "missing": missing}))
    else:
        print("%s: %s" % (name, "the contract is met" if ok else "NOT met — " + missing))
    return 0 if ok else 1


def _fix(argv, cfg) -> int:
    got = _flags(argv, ("--dry", "--yes"), 1)
    if got is None:
        return _usage()
    name, flags = got[0][0], got[1]
    apply = "--yes" in flags and "--dry" not in flags
    path = locate(cfg, name)
    real = os.path.realpath(path)
    try:
        if not os.path.isfile(real):
            raise Refused("%s is not a regular file" % real)
        old = _text(real)
        new, _ = plan(old)
    except Refused as e:
        raise Refused("%s — %s: not changed" % (name, e))
    if new == old:
        print("%s: the contract is already met — nothing to do" % name)
        return 0
    diff = difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                "a/" + name, "b/" + name, n=0)
    sys.stdout.write("".join(l if l.endswith("\n") else l + "\n" for l in diff))
    if not apply:
        print("(show only) apply it: aia identity fix %s --yes   (a backup %s<stamp> is written first)" % (name, os.path.basename(real) + BAK))
        return 0
    try:
        _writable(real)
    except Refused as e:
        raise Refused("%s — %s: not changed" % (name, e))
    old_b = old.encode("utf-8")
    bak = make_backup(real, old_b)
    with open(real, "rb") as f:
        same = f.read() == old_b
    if not same:                                   # someone edited it since it was read: their edit stays, ours is dropped
        os.unlink(bak)
        raise Refused("%s — the file changed while it was being edited: not changed" % name)
    try:
        atomic_write(real, new.encode("utf-8"))
        if not contract_ok(real):
            raise Refused("the result does not meet the contract")
    except BaseException as e:
        try:
            atomic_write(real, old_b)
            os.unlink(bak)
            tail = "the original is restored"
        except OSError as e2:
            tail = "RESTORE FAILED (%s): the backup is %s" % (e2.strerror, bak)
        if isinstance(e, KeyboardInterrupt):
            raise
        _say("%s: %s; %s" % (name, e if isinstance(e, Refused) else "write failed: %s" % e, tail))
        return 1
    print("%s: fixed; backup %s; undo: aia identity undo %s" % (name, os.path.basename(bak), name))
    return 0


def _undo(argv, cfg) -> int:
    got = _flags(argv, (), 1)
    if got is None:
        return _usage()
    name = got[0][0]
    real = os.path.realpath(locate(cfg, name))
    found = _backups(real)
    if not found:
        raise Refused("no backup of %s next to %s" % (name, os.path.basename(real)))
    bak = found[-1]
    _writable(real)
    with open(bak, "rb") as f:
        data = f.read()
    atomic_write(real, data)
    os.unlink(bak)
    print("%s: restored from %s" % (name, os.path.basename(bak)))
    return 0


def _usage() -> int:
    print(__doc__.split("\n\n")[0], file=sys.stderr)
    return 2


def main(argv: List[str]) -> int:
    if not argv or argv[0] not in ("ls", "check", "fix", "undo"):
        return _usage()
    cfg = config.load()
    fn = {"ls": _ls, "check": _check, "fix": _fix, "undo": _undo}[argv[0]]
    try:
        return fn(argv[1:], cfg)
    except Refused as e:
        _say("aia identity: %s" % e)
        return 2 if "not a discovered identity" in str(e) or "not found as" in str(e) else 1
