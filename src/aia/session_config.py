"""`/session-config` — this session's settings in one command (UserPromptSubmit hook; skills spec).

  /session-config                                  show: name, home, recipe, idle compaction, inbox mode, thresholds
  /session-config mode cli|chat|auto               inbox mode (the ai-most bridge, if installed)
  /session-config pin [<dir>] | pin off            the work home (default <repo>/.work/<session name>/)
  /session-config compact off|remind|force|default idle compaction of this session
  /session-config reply-shape off|remind|block|default  the Stop hook's answer-shape check
  /session-config window <N>|default               this session's context window in tokens (1000..10000000)

The hook applies it by the session id from its input (the model does not know the id, and parsing the phrase in a model
turn is a chance to get it wrong) and returns one line as context; the model only relays it. Idle compaction goes to
`aia idle`, or to `session_config.compact_tool` (a program with the same `set <name> <mode>` / `unset <name>` / `ls`).
A project that pins homes its own way sets `session_config.pin_handled_by` to the text to answer instead.
"""

from __future__ import annotations

import io
import os
import re
import shlex
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from typing import List, Optional

from . import claude, config, deliver, home, idle, recipe, tiers

COMMAND = re.compile(r"^\s*/(ai-most-agents:)?session-config(?:\s+(.*))?\s*$", re.S)
PREFIX = "⚙️ /session-config: "
RELAY = "\n(Relay this to the person in one or two lines and do nothing else.)"
USAGE = ("/session-config (show) · mode cli|chat|auto · pin [<dir>]|off · compact off|remind|force|default · reply-shape off|remind|block|default · window <N>|default")


def bare_name_taken(root: str, name: str = "session-config") -> bool:
    """A project or user command/skill of the same name owns the bare `/session-config` (Claude Code gives the bare name
    to it, the plugin's one is `/ai-most-agents:session-config`): then only the prefixed form is the plugin's."""
    for base in (os.path.join(root, ".claude"), os.path.expanduser("~/.claude")):
        if os.path.isfile(os.path.join(base, "commands", name + ".md")) or os.path.isdir(
                os.path.join(base, "skills", name)):
            return True
    return False


def parse(prompt: str, root: str = "") -> Optional[List[str]]:
    m = COMMAND.match(prompt or "")
    if not m:
        return None
    if not m.group(1) and root and bare_name_taken(root):
        return None
    first = (m.group(2) or "").split("\n", 1)[0]  # the arguments are the first line; the rest is the person's comment
    try:
        return shlex.split(first)
    except ValueError:
        return first.split()


def _call(argv: List[str], timeout: float = 20) -> tuple:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or p.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def _aia(module_main, argv: List[str]) -> tuple:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = module_main(argv)
    return rc, (out.getvalue() or err.getvalue()).strip()


def _compact_tool(cfg: dict) -> List[str]:
    t = (cfg.get("session_config") or {}).get("compact_tool") or ""
    if isinstance(t, str):
        t = [t] if t else []
    return [os.path.expanduser(x) for x in t]


def _compact_show(cfg: dict, name: str, sid: str) -> str:
    tool = _compact_tool(cfg)
    if tool:
        rc, out = _call(tool + ["ls"])
        for line in out.splitlines():
            parts = line.split(None, 1)
            if parts and parts[0] == name:
                # `<name> <mode> (<source>) …more columns`: the mode and its source are enough here
                return " ".join(parts[1].split()[:2]) if len(parts) > 1 else "?"
        return "the tool's default (not in `%s ls`)" % os.path.basename(tool[0])
    row = claude.by_sid(sid) or {"name": name}
    mode, source = idle.mode_of(cfg, row, idle._load("marks.json"))
    return "%s (%s)" % (mode, source)


def _window_of(cfg: dict, sid: str) -> tuple:
    """(window, source, note) as the hook, idle and stats would say it: the last answer's model and size if there is
    one. The handler is a hook inside the session, so its own environment counts."""
    from . import procs
    path = claude.transcript(sid)
    u = claude.last_usage(path) if path else {"tokens": 0, "model": ""}
    pid = (claude.by_sid(sid) or {}).get("pid") or procs.claude_ancestor()
    w, src = claude.session_window(cfg, sid, pid, u["tokens"], u["model"], own_env=True)
    return w, src, "" if u["model"] else " (no answer yet)"


def _window_line(cfg: dict, sid: str) -> str:
    return "context window: %d (from %s)%s" % _window_of(cfg, sid)


def _show(cfg: dict, sid: str, name: str) -> str:
    h = home.home_of(cfg, sid)
    parts = ["name: " + (name or "none (/rename)"), "home: " + (home.describe(h) if h else "none")]
    if name:
        rec = recipe.read(name)
        if rec:
            parts.append("recipe: cd %s%s" % (rec.get("cwd"), (" · --agent " + rec["agent"]) if rec.get("agent") else ""))
        parts.append("idle compaction: " + _compact_show(cfg, name, sid))
        bridge = deliver.aimost()
        if bridge:
            rc, mode = _call([bridge, "inbox", "mode", name])
            rc2, count = _call([bridge, "inbox", "count", name])
            parts.append("mode: %s · unread in the inbox: %s" % (mode or "?", count or "0"))
        else:
            parts.append("mode: none (the ai-most bridge is not installed)")
    if sid:
        from . import reply_shape
        parts.append("reply shape: " + reply_shape.mode_of(cfg, sid))
        parts.append(_window_line(cfg, sid))
    t = tiers.get(cfg, name) if name else None
    parts.append("context thresholds: %s" % ("/".join(str(x) for x in t) + " %" if t else
                                             (os.environ.get(tiers.ENV) or "Claude Code's default")))
    return " · ".join(parts)


def handle(data: dict) -> Optional[str]:
    """The line to return as context, or None when the prompt is not /session-config."""
    if not COMMAND.match(data.get("prompt") or ""):
        return None
    cfg = config.load(data.get("cwd") or None)
    args = parse(data.get("prompt") or "", cfg["_root"])
    if args is None:
        return None
    sid = data.get("session_id") or ""
    name = (claude.session_title(sid) or (claude.by_sid(sid) or {}).get("name") or "") if sid else ""
    say = lambda text: PREFIX + text + RELAY
    need_name = "the session has no name — /rename <name> first: mode, recipe and compaction are kept by name."
    if not args:
        return say(_show(cfg, sid, name))
    what, rest = args[0], args[1:]
    ignored = ""
    if what in ("mode", "compact", "reply-shape", "window") and len(rest) > 1:
        rest, ignored = rest[:1], " (ignored: %s)" % " ".join(rest[1:])
    if ignored:
        say0 = say
        say = lambda text: say0(text + ignored)
    if what == "mode":
        if not name:
            return say(need_name)
        bridge = deliver.aimost()
        if not bridge:
            return say("no mode to set: the ai-most bridge is not installed.")
        if len(rest) != 1 or rest[0] not in ("cli", "chat", "auto"):
            return say("mode is cli, chat or auto: /session-config mode cli|chat|auto. Now: %s."
                       % _call([bridge, "inbox", "mode", name])[1])
        if rest[0] == "cli" and os.environ.get("CLAUDE_CODE_SESSION_ATTENDED") == "0":
            return say("refused: this is a background session — in cli mode nobody reads it in a terminal. Mode "
                       "unchanged: %s." % _call([bridge, "inbox", "mode", name])[1])
        rc, out = _call([bridge, "inbox", "mode", name, rest[0]])
        return say("mode: %s" % out if rc == 0 else "mode not changed: %s" % out)
    if what == "pin":
        other = (cfg.get("session_config") or {}).get("pin_handled_by") or ""
        if other:
            return say("in this project the work home is pinned its own way: %s. Nothing changed." % other)
        if not sid:
            return say("no session id in the hook input — nothing to pin.")
        if rest == ["off"]:
            p = home.pin_path(cfg, sid)
            try:
                os.unlink(p)
                return say("pin removed (%s); the home folder itself is kept." % p)
            except OSError:
                return say("no pin to remove.")
        if len(rest) > 1:
            return say("pin — /session-config pin [<dir>] or pin off.")
        target = rest[0] if rest else ""
        if not target:
            target, why = home.default_home(sid, data.get("cwd") or os.getcwd())
            if not target:
                return say("not pinned: " + why)
        path = home.set_home(cfg, sid, target)
        warn = (" Warning: it is inside a linked git worktree — `git worktree remove` deletes it."
                if home.in_linked_worktree(path) else "")
        return say("home pinned: %s.%s" % (home.describe(path), warn))
    if what == "compact":
        if not name:
            return say(need_name)
        if len(rest) != 1 or rest[0] not in idle.MODES + ("default",):
            return say("compaction is off, remind, force or default: /session-config compact <value>.")
        tool = _compact_tool(cfg)
        argv = ["unset", name] if rest[0] == "default" else ["set", name, rest[0]]
        rc, out = _call(tool + argv) if tool else _aia(idle.main, argv)
        return say("idle compaction: %s" % (out or "done") if rc == 0 else "idle compaction not changed: %s" % out)
    if what == "reply-shape":
        from . import reply_shape
        if not sid:
            return say("no session id in the hook input — nothing to set.")
        if len(rest) != 1 or rest[0] not in reply_shape.MODES + ("default",):
            return say("reply-shape is off, remind, block or default: /session-config reply-shape <value>. Now: %s."
                       % reply_shape.mode_of(cfg, sid))
        reply_shape.set_mode(sid, rest[0])
        return say("reply shape: %s." % reply_shape.mode_of(cfg, sid))
    if what == "window":
        if not claude.UUID.match(sid):
            return say("no valid session id in the hook input — nothing to set.")
        lo, hi = claude.WINDOW_MIN, claude.WINDOW_MAX
        if rest == ["default"]:
            claude.set_session_setting(sid, None)
        else:
            n = int(rest[0]) if len(rest) == 1 and re.fullmatch(r"\d+", rest[0]) else 0
            if not lo <= n <= hi:
                return say("window is a number of tokens from %d to %d, or default: /session-config window <N>|default. "
                           "Now — %s." % (lo, hi, _window_line(cfg, sid)))
            claude.set_session_setting(sid, n)
        return say(_window_line(cfg, sid) + ".")
    return say("unknown %r. There is: %s." % (what, USAGE))
