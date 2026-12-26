"""The writing verbs of `aia agent`: new | adopt | set | retire | restore (docs/agent.md, "Writing verbs").

Every change of an agent folder is one atomic write under the agent's lock, then ONE commit in the git repo that holds
the folder — only the agent's own paths (`git add -A -- <paths>`, `git commit -- <paths>`), never the rest of the repo, no
push. A folder outside any git repo is written and the commit is skipped with a line saying so. A refusing commit hook:
its message is printed, the file stays written, exit 1. Exit codes: 0 done; 1 refused or failed; 2 usage.
"""

from __future__ import annotations

import os
import time
import re
import subprocess
import sys
from typing import Callable, List, Optional, Tuple

from . import agent, cliargs, config, locks, recipe, session_settings

ARCHIVE = "archive"
TOP_KEYS = ("description", "role", "place", "state", "sleep", "harness", "provider", "model")
SESSION_KEYS = session_settings.KEYS
HOST = agent.NAME_OK


# --- git -------------------------------------------------------------------------------------------------------------

def _git(args: List[str], cwd: str) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM")}
    return subprocess.run(["git"] + args, cwd=cwd, env=env, capture_output=True, text=True)


def repo_of(path: str) -> Optional[str]:
    """The top of the git work tree holding `path` (or its nearest existing parent), None outside any repo."""
    d = os.path.abspath(path)
    while d and not os.path.isdir(d):
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up
    try:
        r = _git(["rev-parse", "--show-toplevel"], d)
    except OSError:
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def _ascii(text: str) -> str:
    return "".join(c if 32 <= ord(c) < 127 else "?" for c in text)


def commit(paths: List[str], message: str, top: Optional[str] = None) -> Tuple[str, str]:
    """Commit `paths` (and nothing else) in their repo. -> (status, text): committed (short sha) | nogit | nochange | failed
    (git's own message)."""
    top = top or repo_of(paths[0])
    if not top:
        return "nogit", ""
    here = [p for p in paths if os.path.lexists(p)]
    if here:
        r = _git(["add", "-A", "--"] + here, top)
        if r.returncode != 0:
            return "failed", (r.stderr or r.stdout).strip()
    d = _git(["diff", "--cached", "--quiet", "--"] + paths, top)
    if d.returncode == 0:
        return "nochange", ""
    amend, message = _squash(top, paths, _ascii(message))
    r = _git(["commit", "-q"] + (["--amend"] if amend else []) + ["-m", message, "--"] + paths, top)
    if r.returncode != 0:
        return "failed", (r.stderr.strip() + "\n" + r.stdout.strip()).strip()
    s = _git(["rev-parse", "--short", "HEAD"], top)
    return "committed", s.stdout.strip()


SQUASH_SECONDS = 300
_SUBJ = re.compile(r"^(chore\(agent\): \S+) (.*) \(([a-z]+)\)$")


def _squash(top: str, paths: List[str], message: str) -> Tuple[bool, str]:
    """Fold this save into the previous commit when that one is the same agent's own save, younger than
    `SQUASH_SECONDS`, not on any remote branch yet, and touches nothing outside `paths` -> (amend?, message). Five quick
    switches in the panel make one commit; history and revert stay per agent."""
    m = _SUBJ.match(message)
    if not m:
        return False, message
    head = _git(["log", "-1", "--format=%ct%n%B"], top)
    if head.returncode != 0 or not head.stdout.strip():
        return False, message
    when, _, body = head.stdout.partition("\n")
    lines = [x for x in body.strip().splitlines() if x.strip()]
    pm = _SUBJ.match(lines[0]) if lines else None
    try:
        young = time.time() - int(when) < SQUASH_SECONDS
    except ValueError:
        young = False
    life = ("new", "adopt", "retire", "restore")  # lifecycle steps stay their own commits; only edits fold
    if not (pm and pm.group(1) == m.group(1) and young) or m.group(2) in life or pm.group(2) in life:
        return False, message
    if _git(["branch", "-r", "--contains", "HEAD"], top).stdout.strip():
        return False, message  # already pushed: never rewrite
    tops = [os.path.relpath(os.path.realpath(p), os.path.realpath(top)) for p in paths]
    files = _git(["diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "HEAD"], top).stdout.split()
    if not files or not all(any(f == t or f.startswith(t.rstrip("/") + "/") for t in tops) for f in files):
        return False, message  # the previous commit holds other paths: keep it as it is
    items = [x[2:] for x in lines[1:] if x.startswith("- ")] or [pm.group(2)]
    items.append(m.group(2))
    subject = "%s %s (%s)" % (m.group(1), "; ".join(items), m.group(3))
    if len(subject) > 100:
        subject = "%s %d changes (%s)" % (m.group(1), len(items), m.group(3))
    return True, subject + "\n\n" + "\n".join("- " + x for x in items) + "\n"


def _report_commit(status: str, text: str, name: str) -> int:
    if status == "committed":
        print("committed %s" % text)
        return 0
    if status == "nogit":
        print("not in a git repo: written, no commit")
        return 0
    if status == "nochange":
        print("nothing to commit")
        return 0
    print("aia agent %s: the commit failed (the files stay written):\n%s" % (name, text), file=sys.stderr)
    return 1


# --- parsing and validation ------------------------------------------------------------------------------------------

def _onoff(v: str) -> Tuple[Optional[bool], str]:
    t = (v or "").strip().lower()
    if t in ("on", "true", "yes"):
        return True, ""
    if t in ("off", "false", "no"):
        return False, ""
    return None, "must be on or off"


def parse_plugin(item: str) -> Tuple[Optional[Tuple[str, bool]], str]:
    name, eq, val = item.partition("=")
    if not eq:
        return None, "%r: use NAME=on|off" % item
    b, err = _onoff(val)
    if b is None:
        return None, "%r: %s" % (item, err)
    try:
        session_settings.check("plugins." + name, b)
    except ValueError as e:
        return None, str(e)
    return (name, b), ""


def parse_top(key: str, val: str) -> Tuple[object, str]:
    """-> (value, error) for one top-level manifest key; "" removes nothing here (callers handle `-`)."""
    if key == "state":
        return (val, "") if val in agent.STATES else (None, "state is one of %s" % "|".join(agent.STATES))
    if key == "sleep":
        b, err = _onoff(val)
        return (b, "") if b is not None else (None, "sleep " + err)
    if key == "place":
        return (val, "") if HOST.match(val) else (None, "place is `local` or a host name")
    if key in ("provider", "harness"):
        return (val, "") if HOST.match(val) else (None, "%s is a plain name" % key)
    if key == "model":
        try:
            return session_settings.check("model", val), ""
        except ValueError as e:
            return None, str(e)
    if key == "role":
        p = os.path.abspath(os.path.expanduser(val))
        return (p, "") if os.path.isfile(p) else (None, "role: no such file %s" % val)
    if key == "description":
        return (val, "") if val.strip() and "\n" not in val else (None, "description is one non-empty line")
    return None, "unknown key %r" % key


def parse_session(key: str, val: str) -> Tuple[object, str]:
    if key not in SESSION_KEYS:
        return None, "session key %r is not one of: %s" % (key, " ".join(SESSION_KEYS))
    v: object = val
    try:
        v = [int(x) for x in val.split(",")] if key == "tiers" else int(val)
    except ValueError:
        v = val
    try:
        return session_settings.check(key, v), ""
    except ValueError as e:
        return None, str(e)


def _put_session(sess: dict, key: str, value) -> None:
    """One session key into the manifest's `session` dict (None removes it); `ping.*` is kept in a nested `ping` dict."""
    if key.startswith("ping."):
        sub = key[5:]
        sess.pop(key, None)
        p = dict(sess.get("ping")) if isinstance(sess.get("ping"), dict) else {}
        if value is None:
            p.pop(sub, None)
        else:
            p[sub] = value
        if p:
            sess["ping"] = p
        else:
            sess.pop("ping", None)
    elif value is None:
        sess.pop(key, None)
    else:
        sess[key] = value


def _new_errors(old: List[str], data: dict) -> List[str]:
    return [p for p in agent.manifest_problems(data) if p.startswith("error:") and p not in old]


# --- the folder ------------------------------------------------------------------------------------------------------

def _target(cfg: dict, name: str) -> Optional[str]:
    ds = agent.dirs(cfg)
    return os.path.join(ds[0], name) if ds else None


def _lock(name: str, what: str):
    return locks.held("agent-" + name, 10, what)


def _write_manifest(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    locks.atomic_write_json(path, data, 0o644)


def _bad_name(name: str, verb: str) -> Optional[int]:
    if not agent.NAME_OK.match(name or "") or name == ARCHIVE:
        return cliargs.fail("aia agent %s: %r is not a usable agent name (letters, digits, . _ -; not %r)" % (verb, name, ARCHIVE))
    return None


# --- new -------------------------------------------------------------------------------------------------------------

NEW_FLAGS = ("--role", "--provider", "--model", "--place", "--state", "--sleep", "--description")
NEW_USAGE = ("usage: aia agent new <name> [--description TEXT] [--role PATH] [--provider P] [--model M] [--place P]\n"
             "                      [--state running|asleep|off] [--sleep on|off] [--plugin NAME=on|off]... [--yes]")
# key, flag, prompt, default shown, required
QUESTIONS = (("description", "--description", "What does the agent do (one line)", None, True),
             ("role", "--role", "Role file (path of a .md)", "none", False),
             ("provider", "--provider", "Provider", "none", False),
             ("model", "--model", "Model", "none", False),
             ("place", "--place", "Where it lives (local or a host)", "local", False),
             ("state", "--state", "Desired state (running|asleep|off)", "none (not managed)", False),
             ("sleep", "--sleep", "Nightly /sleep (on|off)", "on", False))


def _isatty() -> bool:
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _ask(prompt: str, default: Optional[str], parse: Callable[[str], Tuple[object, str]], required: bool):
    """One question until the answer is valid; None on end of input. Enter takes the default (empty = unset)."""
    while True:
        print("%s%s: " % (prompt, " [%s]" % default if default else ""), end="", flush=True)
        line = sys.stdin.readline()
        if not line:
            print()
            return None
        ans = line.strip()
        if not ans:
            if required:
                print("  a value is needed")
                continue
            return ""
        v, err = parse(ans)
        if err:
            print("  " + err)
            continue
        return v


class Refused(Exception):
    """A refusal of `new`/`adopt` (the message is the core's own words, without the CLI prefix); `code` is the CLI exit code."""

    def __init__(self, msg: str, code: int = 1):
        super().__init__(msg)
        self.code = code


def _check_name(name: str) -> None:
    if not agent.NAME_OK.match(name or "") or name == ARCHIVE:
        raise Refused("%r is not a usable agent name (letters, digits, . _ -; not %r)" % (name, ARCHIVE), 2)


def _done(path: str, fdir: str, name: str, what: str, via: str, wrote: str) -> dict:
    st, tx = commit([fdir], "chore(agent): %s %s (%s)" % (name, what, via))
    return {"path": path, "status": st, "text": tx, "commit": tx if st == "committed" else None,
            "note": {"committed": "", "nogit": "not in a git repo: written, no commit", "nochange": "nothing to commit"}.get(st, tx),
            "wrote": wrote}


def new(cfg: dict, name: str, values: dict, via: str = "cli", need_description: bool = True) -> dict:
    """Write a new agent's manifest and commit it. `values`: description (required), role, provider, model, place, state, sleep
    (on|off or a bool), plugins ({name: bool}); a value that is empty or None is "not given". -> {path, commit, note, status,
    text, wrote}; raises Refused (the core's message), locks.Busy when the agent's lock is held."""
    _check_name(name)
    fdir = _target(cfg, name)
    if not fdir:
        raise Refused("no agent.dirs configured")
    if agent.manifest_path(cfg, name) or os.path.exists(fdir):
        raise Refused("agent %r already has a folder or manifest (%s)" % (name, agent.folder(cfg, name) or fdir))
    data: dict = {"version": agent.VERSION, "name": name}
    for key, _flag, _prompt, _default, required in QUESTIONS:
        raw = values.get(key)
        if isinstance(raw, bool):
            raw = "on" if raw else "off"
        if raw is None or raw == "":
            if required and need_description:
                raise Refused("%s is needed (one line)" % key, 2)
            continue
        v, err = parse_top(key, raw if isinstance(raw, str) else str(raw))
        if err:
            raise Refused("%s: %s" % (key, err), 2)
        if v not in ("", None):
            data[key] = v
    plugins = {}
    for pn, pv in (values.get("plugins") or {}).items():
        item, err = parse_plugin("%s=%s" % (pn, "on" if pv is True else "off" if pv is False else pv))
        if err:
            raise Refused("plugins: %s" % err, 2)
        plugins[item[0]] = item[1]
    if plugins:
        data["plugins"] = plugins
    errs = _new_errors([], data)
    if errs:
        raise Refused("\n".join(errs))
    path = os.path.join(fdir, "agent.json")
    with _lock(name, "agent new " + name):
        if os.path.exists(fdir):
            raise Refused("agent %r already has a folder (%s)" % (name, fdir))
        _write_manifest(path, data)
        return _done(path, fdir, name, "new", via, "agent %s: wrote %s" % (name, path))


def _new(argv: List[str]) -> int:
    try:
        opts, pos = cliargs.scan(argv, flags=("--yes",), values=NEW_FLAGS, repeat=("--plugin",), max_pos=1)
    except cliargs.Bad:
        return cliargs.fail(NEW_USAGE)
    if len(pos) != 1:
        return cliargs.fail(NEW_USAGE)
    name = pos[0]
    bad = _bad_name(name, "new")
    if bad is not None:
        return bad
    cfg = config.load()
    fdir = _target(cfg, name)
    if not fdir:
        return cliargs.fail("aia agent new: no agent.dirs configured", 1)
    if agent.manifest_path(cfg, name) or os.path.exists(fdir):
        return cliargs.fail("aia agent new: agent %r already has a folder or manifest (%s)" % (name, agent.folder(cfg, name) or fdir), 1)
    tty = _isatty() and not opts["--yes"]
    if not tty and not opts["--yes"]:
        missing = [fl for k, fl, _p, _d, req in QUESTIONS if req and opts[fl] is None]
        if missing:
            return cliargs.fail("aia agent new: missing %s (give the flag, or --yes to take the defaults)\n%s"
                                % (" ".join(missing), NEW_USAGE))
    values: dict = {}
    for key, flag, prompt, default, required in QUESTIONS:
        raw = opts[flag]
        if raw is not None:
            v, err = parse_top(key, raw)
            if err:
                return cliargs.fail("aia agent new: %s: %s" % (flag, err))
        elif tty:
            v = _ask(prompt, default, lambda t, k=key: parse_top(k, t), required)
            if v is None:
                return cliargs.fail("aia agent new: input ended; nothing written")
        else:
            v = ""
        if v not in ("", None):
            values[key] = v
    plugins = {}
    items = list(opts["--plugin"])
    if not items and tty:
        print("Plugin switches NAME=on|off, space-separated (Enter = none): ", end="", flush=True)
        line = sys.stdin.readline()
        items = line.split()
    for it in items:
        pv, err = parse_plugin(it)
        if err:
            return cliargs.fail("aia agent new: --plugin %s" % err)
        plugins[pv[0]] = pv[1]
    values["plugins"] = plugins
    try:
        r = new(cfg, name, values, "cli", need_description=False)
    except Refused as e:
        print("aia agent new: %s" % e if "\n" not in str(e) else str(e), file=sys.stderr)
        return e.code if e.code != 2 else 1
    print(r["wrote"])
    return _report_commit(r["status"], r["text"], name)


# --- adopt -----------------------------------------------------------------------------------------------------------

def adopt(cfg: dict, name: str, via: str = "cli") -> dict:
    """A manifest for an existing flat role (from what `agent.view` sees), committed. Same return and errors as `new`."""
    _check_name(name)
    if agent.manifest_path(cfg, name):
        raise Refused("%r already has a manifest (%s); use `aia agent set`" % (name, agent.manifest_path(cfg, name)))
    v = agent.view(cfg, name)
    if not v["known"]:
        raise Refused("no agent %r (no role file, recipe or wake-list entry)" % name, 2)
    fdir = _target(cfg, name)
    if not fdir:
        raise Refused("no agent.dirs configured")
    data: dict = {"version": agent.VERSION, "name": name}
    desc = (v["role"] or {}).get("description")
    if desc:
        data["description"] = desc
    if v.get("recipe"):
        for k in ("provider", "model"):
            if v["launch"].get(k):
                data[k] = v["launch"][k]
    data["place"] = "local"
    errs = _new_errors([], data)
    if errs:
        raise Refused("\n".join(errs))
    with _lock(name, "agent adopt " + name):
        if agent.manifest_path(cfg, name):
            raise Refused("%r already has a manifest" % name)
        path = os.path.join(fdir, "agent.json")
        _write_manifest(path, data)
        return _done(path, fdir, name, "adopt", via, "agent %s: wrote %s (no `state`: not managed until a person sets it)" % (name, path))


def _adopt(argv: List[str]) -> int:
    try:
        _o, pos = cliargs.scan(argv, max_pos=1)
    except cliargs.Bad:
        return cliargs.fail("usage: aia agent adopt <name>")
    if len(pos) != 1:
        return cliargs.fail("usage: aia agent adopt <name>")
    name = pos[0]
    bad = _bad_name(name, "adopt")
    if bad is not None:
        return bad
    try:
        r = adopt(config.load(), name, "cli")
    except Refused as e:
        print("aia agent adopt: %s" % e if "\n" not in str(e) else str(e), file=sys.stderr)
        return e.code
    print(r["wrote"])
    return _report_commit(r["status"], r["text"], name)


# --- set -------------------------------------------------------------------------------------------------------------

def _label(key: str, raw: str) -> str:
    if raw == "-":
        return "%s removed" % key
    if key.startswith("plugins."):
        return "plugins %s %s" % (key[8:], raw)
    if key in ("description", "role") or len(raw) > 24:
        return key
    return "%s %s" % (key, raw)


def apply_set(cfg: dict, name: str, items: List[str], via: str = "cli") -> int:
    """`aia agent set` for ready `key=value` items; the one write path the panel calls too."""
    path = agent.manifest_path(cfg, name)
    if not path:
        return cliargs.fail("aia agent set: %r has no manifest (`aia agent adopt %s` or `aia agent new %s` first)" % (name, name, name), 1)
    with _lock(name, "agent set " + name):
        man, old = agent.load_manifest(cfg, name)
        if man is None:
            return cliargs.fail("aia agent set: %s" % (old[0] if old else "manifest unreadable"), 1)
        old_errors = [p for p in old if p.startswith("error:")]
        new = dict(man)
        labels = []
        for it in items:
            key, eq, raw = it.partition("=")
            if not eq or not key:
                return cliargs.fail("aia agent set: %r is not key=value" % it)
            drop = raw == "-"
            if key in ("name", "version"):
                return cliargs.fail("aia agent set: %s is not editable" % key)
            if key.startswith("plugins."):
                pn = key[8:]
                if drop:
                    val = None
                else:
                    pv, err = parse_plugin("%s=%s" % (pn, raw))
                    if err:
                        return cliargs.fail("aia agent set: %s" % err)
                    val = pv[1]
                pl = dict(new["plugins"]) if isinstance(new.get("plugins"), dict) else {}
                if drop:
                    pl.pop(pn, None)
                else:
                    try:
                        session_settings.check(key, val)
                    except ValueError as e:
                        return cliargs.fail("aia agent set: %s" % e)
                    pl[pn] = val
                if pl:
                    new["plugins"] = pl
                else:
                    new.pop("plugins", None)
            elif key.startswith("session."):
                sk = key[8:]
                if drop:
                    if sk not in SESSION_KEYS:
                        return cliargs.fail("aia agent set: session key %r is not one of: %s" % (sk, " ".join(SESSION_KEYS)))
                    val = None
                else:
                    val, err = parse_session(sk, raw)
                    if err:
                        return cliargs.fail("aia agent set: session.%s: %s" % (sk, err))
                sess = dict(new["session"]) if isinstance(new.get("session"), dict) else {}
                _put_session(sess, sk, val)
                if sess:
                    new["session"] = sess
                else:
                    new.pop("session", None)
            elif key == "fallback":
                if drop:
                    new.pop("fallback", None)
                else:
                    new["fallback"] = [x for x in raw.split(",") if x]
            elif key == "secrets":
                names_ = [x for x in raw.split(",") if x]
                if drop:
                    new.pop("secrets", None)
                else:
                    new["secrets"] = names_
            elif key in TOP_KEYS:
                if drop:
                    new.pop(key, None)
                else:
                    val, err = parse_top(key, raw)
                    if err:
                        return cliargs.fail("aia agent set: %s: %s" % (key, err))
                    new[key] = val
            else:
                return cliargs.fail("aia agent set: unknown key %r (keys: %s, secrets, fallback, session.<key>, plugins.<name>)"
                                    % (key, " ".join(TOP_KEYS)))
            labels.append(_label(key, raw))
        errs = _new_errors(old_errors, new)
        if errs:
            for e in errs:
                print(e, file=sys.stderr)
            return 1
        if new == man:
            print("agent %s: no change" % name)
            return 0
        _write_manifest(path, new)
        print("agent %s: set %s" % (name, ", ".join(labels)))
        st, tx = commit([os.path.dirname(path)], "chore(agent): %s %s (%s)" % (name, "; ".join(labels), via))
    return _report_commit(st, tx, name)


def _set(argv: List[str]) -> int:
    try:
        _o, pos = cliargs.scan(argv)
    except cliargs.Bad:
        return cliargs.fail("usage: aia agent set <name> key=value...   (`-` removes a key)")
    if len(pos) < 2:
        return cliargs.fail("usage: aia agent set <name> key=value...   (`-` removes a key; keys: %s secrets fallback session.<key> "
                            "plugins.<name>)" % " ".join(TOP_KEYS))
    bad = _bad_name(pos[0], "set")
    if bad is not None:
        return bad
    return apply_set(config.load(), pos[0], pos[1:])


# --- retire and restore ----------------------------------------------------------------------------------------------

def _move(src: str, dst: str) -> bool:
    """git mv when the folder is tracked, else a plain rename; True when git knew the source."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    top = repo_of(src)
    if top:
        r = _git(["mv", src, dst], top)
        if r.returncode == 0:
            return True
    os.rename(src, dst)
    return False


def _move_and_commit(src: str, dst: str, name: str, what: str) -> int:
    with _lock(name, "agent %s %s" % (what, name)):
        tracked = _move(src, dst)
        print("agent %s: moved %s -> %s" % (name, src, dst))
        st, tx = commit([src, dst] if tracked else [dst], "chore(agent): %s %s (cli)" % (name, what))
    return _report_commit(st, tx, name)


def _archive_of(cfg: dict, name: str) -> Optional[str]:
    for d in agent.dirs(cfg):
        p = os.path.join(d, ARCHIVE, name)
        if os.path.isdir(p):
            return p
    return None


def _retire(argv: List[str]) -> int:
    try:
        opts, pos = cliargs.scan(argv, flags=("--yes",), max_pos=1)
    except cliargs.Bad:
        return cliargs.fail("usage: aia agent retire <name> [--yes]")
    if len(pos) != 1:
        return cliargs.fail("usage: aia agent retire <name> [--yes]")
    name = pos[0]
    bad = _bad_name(name, "retire")
    if bad is not None:
        return bad
    cfg = config.load()
    v = agent.view(cfg, name)
    if not v["known"]:
        return cliargs.fail("aia agent retire: no agent %r" % name)
    fdir = v.get("folder")
    dst = os.path.join(os.path.dirname(fdir), ARCHIVE, name) if fdir else None
    if dst and os.path.exists(dst):
        return cliargs.fail("aia agent retire: %s already exists (restore or clear it first)" % dst, 1)
    rec = recipe.path(name) if v.get("recipe") else None
    print("aia agent retire %s (%s):" % (name, "doing it" if opts["--yes"] else "plan only, add --yes"))
    print("  session   %s" % ("live: aia close %s --yes" % name if v["live"] else "not live"))
    print("  recipe    %s" % ("remove %s, forget the name in the panel registry" % rec if rec else "none; forget the name in the panel registry"))
    print("  folder    %s" % ("git mv %s -> %s, one commit `chore(agent): %s retire (cli)`" % (fdir, dst, name) if fdir else "none (a flat role: nothing to move)"))
    print("  left as it is (a person archives them): role file %s; home %s; memory %s; the bot and the inbox (admins)"
          % (v["role"].get("path") or "-", v["home"].get("path") or "-", v["memory"]["path"]))
    if not opts["--yes"]:
        return 0
    if v["live"]:
        from . import sessions
        rc = sessions.close([name, "--yes"])
        if rc != 0:
            return cliargs.fail("aia agent retire: the session did not close (exit %s); nothing else changed" % rc, 1)
    from . import cli_forget
    recipe.remove(name)
    cli_forget.forget(cli_forget.db_path(), [name])
    print("agent %s: session closed, recipe removed, name forgotten" % name)
    if not fdir:
        return 0
    return _move_and_commit(fdir, dst, name, "retire")


def _restore(argv: List[str]) -> int:
    try:
        _o, pos = cliargs.scan(argv, max_pos=1)
    except cliargs.Bad:
        return cliargs.fail("usage: aia agent restore <name>")
    if len(pos) != 1:
        return cliargs.fail("usage: aia agent restore <name>")
    name = pos[0]
    bad = _bad_name(name, "restore")
    if bad is not None:
        return bad
    cfg = config.load()
    src = _archive_of(cfg, name)
    if not src:
        return cliargs.fail("aia agent restore: no archived agent %r" % name, 1)
    dst = os.path.join(os.path.dirname(os.path.dirname(src)), name)
    if os.path.exists(dst):
        return cliargs.fail("aia agent restore: %s already exists" % dst, 1)
    rc = _move_and_commit(src, dst, name, "restore")
    if rc == 0:
        print("restored; raise it with: aia up %s" % name)
    return rc


# --- entry -----------------------------------------------------------------------------------------------------------

VERBS = {"new": _new, "adopt": _adopt, "set": _set, "retire": _retire, "restore": _restore}


def main(verb: str, argv: List[str]) -> int:
    try:
        return VERBS[verb](argv)
    except locks.Busy as e:
        return cliargs.fail("aia agent %s: busy: %s" % (verb, e), 3)
