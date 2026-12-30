"""The engine's own hooks in Codex's user hooks file (`$CODEX_HOME/hooks.json`, default `~/.codex/hooks.json`).

The bridge (`ai-most`) owns the inbox and guard groups in the same file; this module installs the engine's five:
  SessionStart   — matcher `^(startup|resume|clear|compact|fork)$`, `<aia> hook role` (`statusMessage` "aia: role",
                   timeout 10, `additionalContextLimit` 0 — the hook caps the text itself): the role's agent file (the
                   Markdown body, frontmatter dropped) as developer context — the Codex counterpart of Claude Code's
                   `--agent` role, so a Codex role gets its current role text at the start and after every compaction;
  Stop           — `<aia> hook stop` (`statusMessage` "aia: self-compact", timeout 30): the answer-shape and question
                   checks (Codex's `turn_id` payload), then a pending self-compaction / self-restart request;
  PostToolUse    — matcher `.*`, `<aia> hook budget` (`statusMessage` "aia: context budget", timeout 10): the context
                   share of the session rollout against the session's tiers;
  PreToolUse     — matcher `^Bash$`, `<aia> hook bash-lint` (`statusMessage` "aia: bash-lint", timeout 10): refuse a
                   Bash command with `${` inside double quotes (Codex normalises its shell tool to `Bash`);
  UserPromptSubmit — `<aia> hook prompt` (`statusMessage` "aia: reply-shape", timeout 10): the one-line reminder
                   after a wall of text in `remind` mode.
Groups are appended after the owner's and the bridge's: Codex keys a hook's trust by its position in the file and by
its handler, so existing groups are never moved or changed. `install` writes nothing when the groups are current;
every write keeps a `hooks.json.aia-<UTC>.bak` copy and replaces the file atomically. Trust is never written: the
person trusts the groups in Codex (`/hooks` in the CLI, Settings → Hooks in the desktop app); an untrusted hook is
skipped without a word. `check` reports whether both groups are current and trusted (`[hooks.state]` of
`~/.codex/config.toml`, keys `<hooks file>:<event_snake>:<group>:<handler>`).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import sys
import time
from typing import Dict, List, Optional, Tuple

from . import codex

EVENTS = ("Stop", "PostToolUse", "PreToolUse", "UserPromptSubmit", "SessionStart")
KIND = {"Stop": "stop", "PostToolUse": "budget", "PreToolUse": "bash-lint", "UserPromptSubmit": "prompt",
        "SessionStart": "role"}
TRUST_STEP = ("trust them in Codex: `/hooks` in the CLI (or Settings → Hooks → Trust all in the desktop app) — an "
              "untrusted hook is skipped without a word, and any edit of a handler needs trusting again")


class Refused(Exception):
    """The hooks file cannot be rewritten safely; the message says why."""


def hooks_file() -> str:
    env = os.environ.get("AIA_CODEX_HOOKS")
    if env:
        return os.path.expanduser(env)
    return os.path.join(os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex"), "hooks.json")


def _tomllib():
    try:
        import tomllib  # type: ignore[import-not-found]
        return tomllib
    except ImportError:
        return None


def _config_toml() -> Tuple[str, Optional[dict]]:
    """(the text of Codex's config.toml, its parsed table — None where this Python reads no TOML or it does not parse)."""
    try:
        with open(codex.config_path(), encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return "", {}
    t = _tomllib()
    if t is None:
        return text, None
    try:
        return text, t.loads(text)
    except Exception:
        return text, None


INLINE_RE = re.compile(r"^\s*\[\[?\s*\"?hooks\"?\s*(?:\.\s*\"?([A-Za-z_]+)\"?)?\s*[\].]", re.M)


def inline_hooks() -> bool:
    """Codex's config.toml declares hooks inline (`[[hooks.<Event>]]`): Codex warns on a layer that has both forms.
    The trust state Codex itself writes there (`[hooks.state]`) is not hooks."""
    text, data = _config_toml()
    if data is not None:
        hooks = data.get("hooks")
        return isinstance(hooks, dict) and any(k != "state" for k in hooks)
    return any(m.group(1) != "state" for m in INLINE_RE.finditer(text) if m.group(1))


def aia_bin() -> str:
    """The `aia` entry the hook commands run: `AIA_CODEX_HOOK_BIN`, else `aia` on PATH, else `~/.local/bin/aia`, else
    this checkout's `bin/aia`."""
    env = os.environ.get("AIA_CODEX_HOOK_BIN")
    if env:
        return os.path.expanduser(env)
    w = shutil.which("aia")
    if w:
        return os.path.abspath(w)
    cand = os.path.expanduser("~/.local/bin/aia")
    if os.path.exists(cand):
        return cand
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.path.join(root, "bin", "aia")


def _handler(ev: str) -> dict:
    if ev == "SessionStart":
        # the hook caps the text itself (hooks.ROLE_MAX_CHARS): Codex's default ~2500-token cut would drop the middle
        return {"type": "command", "command": "%s hook role" % shlex.quote(aia_bin()), "timeout": 10,
                "statusMessage": "aia: role", "additionalContextLimit": 0}
    if ev == "Stop":
        return {"type": "command", "command": "%s hook stop" % shlex.quote(aia_bin()), "timeout": 30,
                "statusMessage": "aia: self-compact"}
    if ev == "PostToolUse":
        return {"type": "command", "command": "%s hook budget" % shlex.quote(aia_bin()), "timeout": 10,
                "statusMessage": "aia: context budget"}
    if ev == "PreToolUse":
        return {"type": "command", "command": "%s hook bash-lint" % shlex.quote(aia_bin()), "timeout": 10,
                "statusMessage": "aia: bash-lint"}
    return {"type": "command", "command": "%s hook prompt" % shlex.quote(aia_bin()), "timeout": 10,
            "statusMessage": "aia: reply-shape"}


def block() -> Dict[str, List[dict]]:
    """The engine's groups per event, as they are written."""
    return {
        "Stop": [{"hooks": [_handler("Stop")]}],
        "PostToolUse": [{"matcher": ".*", "hooks": [_handler("PostToolUse")]}],
        "PreToolUse": [{"matcher": "^Bash$", "hooks": [_handler("PreToolUse")]}],
        "UserPromptSubmit": [{"hooks": [_handler("UserPromptSubmit")]}],
        "SessionStart": [{"matcher": "^(startup|resume|clear|compact|fork)$", "hooks": [_handler("SessionStart")]}],
    }


def _words(h: object) -> List[str]:
    cmd = h.get("command") if isinstance(h, dict) else None
    if not isinstance(cmd, str):
        return []
    try:
        return shlex.split(cmd)
    except ValueError:
        return cmd.split()


def is_ours(h: object, ev: str) -> bool:
    """The engine's handler for `ev`: runs an `aia` entry with `hook stop` / `hook budget` / `hook bash-lint` / `hook prompt`."""
    kind = KIND.get(ev)
    w = _words(h)
    if not kind or len(w) < 3 or w[1] != "hook" or w[2] != kind:
        return False
    return os.path.basename(w[0]) == "aia" or w[0] == aia_bin()


def _handlers(g: object) -> list:
    hs = g.get("hooks") if isinstance(g, dict) else None
    return hs if isinstance(hs, list) else []


def _ours_group(g: object, ev: str) -> bool:
    hs = _handlers(g)
    return bool(hs) and all(is_ours(h, ev) for h in hs)


def ours_positions(doc: dict) -> List[Tuple[str, int, int]]:
    """(event, group index, handler index) of every engine handler in the file."""
    got = []
    for ev in EVENTS:
        gs = (doc.get("hooks") or {}).get(ev)
        for gi, g in enumerate(gs if isinstance(gs, list) else []):
            for hi, h in enumerate(_handlers(g)):
                if is_ours(h, ev):
                    got.append((ev, gi, hi))
    return got


def snake(ev: str) -> str:
    """The event as Codex names it in a trust key: `PostToolUse` → `post_tool_use`."""
    return re.sub(r"(?<!^)(?=[A-Z])", "_", ev).lower()


def read() -> dict:
    """The hooks file as a document ({} when there is none); Refused when it is not JSON or its `hooks` is no object of
    lists."""
    f = hooks_file()
    try:
        with open(f, encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise Refused("%s cannot be read (%s)" % (f, e))
    try:
        doc = json.loads(text) if text.strip() else {}
    except ValueError as e:
        raise Refused("%s is not valid JSON (%s); fix or move it, then run `aia codex-hooks install` again" % (f, e))
    if not isinstance(doc, dict) or not isinstance(doc.get("hooks", {}), dict) or \
            not all(isinstance(v, list) for v in (doc.get("hooks") or {}).values()):
        raise Refused("%s is not a hooks file (an object whose `hooks` maps events to lists of groups); nothing written" % f)
    return doc


def _toml_value(v: object) -> str:
    return json.dumps(v, ensure_ascii=False) if not isinstance(v, bool) else str(v).lower()


def as_toml() -> str:
    """The block as the `[[hooks.<Event>]]` tables of config.toml."""
    lines: List[str] = []
    for ev, groups in block().items():
        for g in groups:
            lines.append("[[hooks.%s]]" % ev)
            if "matcher" in g:
                lines.append("matcher = %s" % _toml_value(g["matcher"]))
            for h in g["hooks"]:
                lines.append("[[hooks.%s.hooks]]" % ev)
                lines += ["%s = %s" % (k, _toml_value(v)) for k, v in h.items()]
            lines.append("")
    return "\n".join(lines)


def _backup() -> Optional[str]:
    f = hooks_file()
    if not os.path.exists(f):
        return None
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    b = "%s.aia-%s.bak" % (f, stamp)
    n = 1
    while os.path.exists(b):
        n += 1
        b = "%s.aia-%s-%d.bak" % (f, stamp, n)
    shutil.copy2(f, b)
    return b


def _write(doc: dict) -> Optional[str]:
    f = hooks_file()
    os.makedirs(os.path.dirname(f) or ".", exist_ok=True)
    bak = _backup()
    tmp = "%s.aia-%d.tmp" % (f, os.getpid())
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
    os.replace(tmp, f)
    return bak


def merged(doc: dict) -> dict:
    """`doc` with the engine's groups current: per event the engine's own groups are rewritten in their positions,
    missing ones appended after the owner's, surplus ones dropped; every other key, group and handler is kept."""
    new = dict(doc)
    hooks = dict(doc.get("hooks") or {})
    for ev, want in block().items():
        groups = list(hooks.get(ev) or [])
        pos = [i for i, g in enumerate(groups) if _ours_group(g, ev)]
        if [groups[i] for i in pos] == want:
            continue
        for k, i in enumerate(pos[:len(want)]):
            groups[i] = want[k]
        drop = set(pos[len(want):])
        groups = [g for j, g in enumerate(groups) if j not in drop] + want[len(pos):]
        hooks[ev] = groups
    new["hooks"] = hooks
    return new


def state(doc: dict) -> Tuple[str, List[str]]:
    """(`current` | `stale` | `partly` | `missing`, the events that are not current)."""
    hooks = doc.get("hooks") or {}
    absent, differs = [], []
    for ev, want in block().items():
        gs = hooks.get(ev) if isinstance(hooks.get(ev), list) else []
        have = [g for g in gs if _ours_group(g, ev)]
        if not have:
            absent.append(ev)
        elif have != want:
            differs.append(ev)
    if not absent and not differs:
        return "current", []
    if len(absent) == len(block()):
        return "missing", absent
    if absent:
        return "partly", absent + differs
    return "stale", differs


def _shift_warning(old: dict, new: dict) -> List[str]:
    """Non-engine groups whose position changed between `old` and `new` — Codex keys trust by position."""
    notes = []
    for ev in sorted(set(old.get("hooks") or {}) | set(new.get("hooks") or {})):
        o = (old.get("hooks") or {}).get(ev) or []
        n = (new.get("hooks") or {}).get(ev) or []
        used = set()
        for oi, g in enumerate(o if isinstance(o, list) else []):
            if not isinstance(g, dict) or _ours_group(g, ev):
                continue  # pure engine groups are rewritten or removed, not matched
            for ni, ng in enumerate(n if isinstance(n, list) else []):
                if ni not in used and ng == g:
                    used.add(ni)
                    if ni != oi:
                        notes.append("%s group %d → %d" % (ev, oi + 1, ni + 1))
                    break
    return notes


def _trust(doc: dict) -> Tuple[Optional[int], int]:
    """(how many engine handlers have a `trusted_hash` under `hooks.state`, how many handlers there are). None — this
    Python cannot read the TOML (config unreadable/invalid). Codex's hash is not recomputed: an entry counts as
    trusted once its key holds a non-empty `trusted_hash`."""
    pos = ours_positions(doc)
    _, data = _config_toml()
    if data is None:
        return None, len(pos)
    st = ((data.get("hooks") or {}).get("state") or {}) if isinstance(data.get("hooks"), dict) else {}
    if not isinstance(st, dict):
        st = {}
    files = {hooks_file(), os.path.realpath(hooks_file())}
    n = 0
    for ev, gi, hi in pos:
        keys = ["%s%s:%s:%d:%d" % (pre, f, snake(ev), gi, hi) for f in files for pre in ("", "file:")]
        entry = next((st[k] for k in keys if isinstance(st.get(k), dict)), None)
        if entry and entry.get("trusted_hash"):
            n += 1
    return n, len(pos)


def trusted(doc: Optional[dict] = None) -> Optional[bool]:
    """True when the engine's groups are current and all handlers carry a `trusted_hash`; False when they are
    missing/stale or untrusted; None when the hooks file or TOML cannot be read."""
    try:
        d = read() if doc is None else doc
    except Refused:
        return False
    if state(d)[0] != "current":
        return False
    n, total = _trust(d)
    if n is None:
        return None
    return n >= total


def install(out=print) -> int:
    """`aia codex-hooks install`: append/refresh the engine's groups; returns 1 when refused, nothing written."""
    if inline_hooks():
        out("✗ %s declares hooks inline (`[[hooks.<Event>]]`) and Codex warns on a layer with both forms, so %s is "
            "not written. Add the engine's groups there yourself:\n\n%s"
            % (codex.config_path(), hooks_file(), as_toml()))
        return 1
    try:
        doc = read()
    except Refused as e:
        out("✗ %s" % e)
        return 1
    new = merged(doc)
    if new == doc and os.path.exists(hooks_file()):
        out("✓ %s: the engine's hooks are current — nothing written" % hooks_file())
    else:
        bak = _write(new)
        out("+ %s: the engine's hooks (SessionStart role file, Stop self-compact and checks, PostToolUse context "
            "budget, PreToolUse bash-lint, UserPromptSubmit reply-shape)%s"
            % (hooks_file(), (" (the old file kept as %s)" % os.path.basename(bak)) if bak else ""))
        notes = _shift_warning(doc, new)
        if notes:
            out("! groups that shifted: %s — Codex keys trust by position; trust them again in /hooks" % ", ".join(notes))
    out("  %s" % TRUST_STEP)
    return 0


def remove(out=print) -> int:
    """`aia codex-hooks remove`: drop only the engine's handlers (and the groups that leaves empty)."""
    try:
        doc = read()
    except Refused as e:
        out("✗ %s" % e)
        return 1
    hooks = dict(doc.get("hooks") or {})
    changed = False
    for ev, gs in list(hooks.items()):
        kept = []
        for g in gs:
            hs = _handlers(g)
            if not any(is_ours(h, ev) for h in hs):
                kept.append(g)
                continue
            changed = True
            rest = [h for h in hs if not is_ours(h, ev)]
            if rest:
                kept.append(dict(g, hooks=rest))
        if kept:
            hooks[ev] = kept
        else:
            hooks.pop(ev, None)
    if not changed:
        out("✓ %s: no engine hook — nothing written" % hooks_file())
        return 0
    new = dict(doc, hooks=hooks)
    bak = _write(new)
    out("- %s: the engine's hooks removed%s"
        % (hooks_file(), (" (the old file kept as %s)" % os.path.basename(bak)) if bak else ""))
    notes = _shift_warning(doc, new)
    if notes:
        out("! groups that followed the engine's moved: %s — Codex keys trust by position; trust them again in /hooks"
            % ", ".join(notes))
    return 0


def status(out=print) -> int:
    """`aia codex-hooks status`: where the engine's groups are and whether Codex trusts them (read-only)."""
    f = hooks_file()
    out("hooks file: %s" % f)
    if inline_hooks():
        out("! %s declares hooks inline (`[[hooks.<Event>]]`) — Codex warns on a layer with both forms" % codex.config_path())
    try:
        doc = read()
    except Refused as e:
        out("✗ %s" % e)
        return 0
    want = block()
    for ev in EVENTS:
        gs = (doc.get("hooks") or {}).get(ev)
        gs = gs if isinstance(gs, list) else []
        have = [g for g in gs if _ours_group(g, ev)]
        what = "current" if have == want[ev] else ("missing" if not have else "stale")
        where = (" group %d" % [i for i, g in enumerate(gs) if _ours_group(g, ev)][0]) if have else ""
        out("  %-12s %-8s%s" % (ev, what, where))
    n, total = _trust(doc)
    if total == 0:
        out("trust: no engine handler installed")
    elif n is None:
        out("trust: cannot read [hooks.state] of %s on this Python" % codex.config_path())
    elif n < total:
        out("trust: %d of %d trusted — %s" % (n, total, TRUST_STEP))
    else:
        out("trust: %d of %d trusted" % (n, total))
    return 0


def check(out=print) -> int:
    """`aia codex-hooks check`: 0 when both groups are current and trusted, 1 otherwise."""
    bad = 0
    f = hooks_file()
    if inline_hooks():
        out("✗ %s declares hooks inline (`[[hooks.<Event>]]`), so %s is not the only hooks layer"
            % (codex.config_path(), f))
        bad = 1
    try:
        doc = read()
    except Refused as e:
        out("✗ %s" % e)
        return 1
    st, evs = state(doc)
    if st == "current":
        out("✓ %s: the engine's hooks are current" % f)
    elif st == "missing":
        out("✗ %s: no engine hooks (SessionStart, Stop, PostToolUse, PreToolUse, UserPromptSubmit) — "
            "`aia codex-hooks install`" % f)
        bad = 1
    else:
        what = "partly there (missing or changed: %s)" % ", ".join(evs) if st == "partly" else \
            "stale (changed: %s)" % ", ".join(evs)
        out("✗ %s: the engine's hooks are %s — `aia codex-hooks install`" % (f, what))
        bad = 1
    if st != "missing":
        n, total = _trust(doc)
        if n is None:
            out("! %s cannot be read on this Python — %s" % (codex.config_path(), TRUST_STEP))
        elif n < total:
            out("✗ %d of %d engine handlers are not trusted — %s" % (total - n, total, TRUST_STEP))
            bad = 1
        else:
            out("✓ the engine's hooks are trusted (%d of %d)" % (n, total))
    else:
        out("! after install: %s" % TRUST_STEP)
    return bad


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else "status"
    fn = {"install": install, "remove": remove, "status": status, "check": check}.get(cmd)
    if not fn or len(args) > 1:
        print("usage: aia codex-hooks install|remove|status|check", file=sys.stderr)
        return 2
    return fn()
