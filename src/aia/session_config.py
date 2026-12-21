"""`/session-config` — this session's settings in one command (UserPromptSubmit hook; skills spec).

  /session-config                                  show: name, home, recipe, idle compaction, inbox mode, thresholds, window
  /session-config mode cli|chat|auto               inbox mode (the ai-most bridge, if installed)
  /session-config pin [<dir>] | pin off            the work home (default <repo>/.work/<session name>/)
  /session-config compact off|remind|force|default idle compaction of this session (its ping mode)
  /session-config ping [off|remind|force|default | <pct|tokens|lead|growth|period> <N>|default]
  /session-config reply-shape off|remind|block|default  the Stop hook's answer-shape check
  /session-config tiers <a> <r> <c>|default       context thresholds of this session (1..100 %, rising)
  /session-config window <N>|default              this session's context window in tokens (1000..10000000)

Codex roles (`codex.role_of_session(sid)`): the same answers through `aia session-config [args…]` (skill
`ai-most-agents:session-config`); their settings live in `{data}/codex-settings/<role>.json` (window and model apply
at the next start through `codex.launch_argv`, tiers in the budget hook, ping/mode in `aia idle`), not in a Claude
recipe. `reply-shape` is the same per-session file keyed by the session id; `/rename`-based recipe errors do not apply.

Per-session overrides live in the session's recipe (`settings`); the hook applies it by the session id from its input
(the model does not know the id, and parsing the phrase in a model turn is a chance to get it wrong) and returns one
line as context; the model only relays it. A project that pins homes its own way sets `session_config.pin_handled_by`
to the text to answer instead.
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from typing import List, Optional

from . import claude, codex, config, deliver, home, idle, opencode, recipe, session_settings, tiers

COMMAND = re.compile(r"^\s*/(ai-most-agents:)?session-config(?:\s+(.*))?\s*$", re.S)
PREFIX = "⚙️ /session-config: "
RELAY = "\n(Relay this to the person in one or two lines and do nothing else.)"
USAGE = ("/session-config (show) · mode cli|chat|auto · pin [<dir>]|off · compact off|remind|force|default · "
         "ping [<key> <N>|default] · reply-shape off|remind|block|default · tiers <a> <r> <c>|default · "
         "window <N>|default")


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


INBOX_MODES = ("cli", "chat", "auto")


BRIDGE_MODE = re.compile(r"^\s*(cli|chat|auto)\b(?:\s*(?:→|->)\s*(cli|chat|auto)\b)?")


def bare_mode(text: str) -> tuple:
    """(mode, now) from the bridge's status text — the bare mode word and the mode it is answered in now (None when the
    text names none). Nothing else of the text is ever kept: it may carry a thread id, a time or a user name."""
    m = BRIDGE_MODE.match(text or "")
    return (m.group(1), m.group(2)) if m else (None, None)


def inbox_mode_of(name: str) -> str:
    """The inbox mode the bridge keeps for `name` ("" — no bridge or no answer)."""
    bridge = deliver.aimost()
    return _call([bridge, "inbox", "mode", name])[1] if bridge else ""


def inbox_mode_refusal(name: str, mode: str, background: bool) -> str:
    """Why `mode` must not be set on a background session ("" — allowed): in cli mode nobody reads it in a terminal."""
    if mode == "cli" and background:
        return ("refused: this is a background session — in cli mode nobody reads it in a terminal. Mode unchanged: %s."
                % (bare_mode(inbox_mode_of(name))[0] or "unknown"))
    return ""


def set_inbox_mode(name: str, mode: str) -> tuple:
    """(return code, the bridge's words) of `aimost inbox mode <name> <mode>`; code 1 without a bridge."""
    bridge = deliver.aimost()
    if not bridge:
        return 1, "the ai-most bridge is not installed"
    return _call([bridge, "inbox", "mode", name, mode])


def unpin(cfg: dict, sid: str) -> str:
    """Remove the work-home pin of a session; the pin file's path, or "" when there was none."""
    p = home.pin_path(cfg, sid)
    try:
        os.unlink(p)
        return p
    except OSError:
        return ""


def pin(cfg: dict, sid: str, target: str) -> tuple:
    """Pin `target` as the work home of a session -> (absolute path, a warning or "")."""
    path = home.set_home(cfg, sid, target)
    warn = ("Warning: it is inside a linked git worktree — `git worktree remove` deletes it."
            if home.in_linked_worktree(path) else "")
    return path, warn


def _recipe_error(name: str) -> Optional[str]:
    if not name:
        return "the session has no name — /rename <name> first: per-session settings are kept in its recipe."
    if not recipe.read(name):
        return "no recipe for %r yet — it is written at session start; nothing changed." % name
    return None


def _compact_show(cfg: dict, name: str, sid: str) -> str:
    row = claude.by_sid(sid) or {"name": name}
    mode, source = idle.mode_of(cfg, row, idle._load("marks.json"))
    return "%s (%s)" % (mode, source)


def _tiers_show(cfg: dict, name: str) -> str:
    st = session_settings.tiers_of(name) if name else None
    if st:
        return "/".join(str(x) for x in st) + " % (session)"
    t = tiers.get(cfg, name) if name else None
    if t:
        return "/".join(str(x) for x in t) + " %"
    return os.environ.get(tiers.ENV) or "Claude Code's default"


def _ping_show(cfg: dict, name: str, sid: str) -> str:
    ic = cfg.get("idle") or {}
    row = claude.by_sid(sid) or {"name": name}
    mode, source = idle.mode_of(cfg, row, idle._load("marks.json"))
    p = session_settings.ping_of(name)
    parts = ["mode=%s (%s)" % (mode, source)]
    ct = ic.get("compact_tokens")
    tok_default = ct if ct is not None else "%d%% window" % int(ic.get("compact_pct", 50))
    defaults = (("pct", ic.get("pct", 70)), ("tokens", tok_default),
                ("lead", ic.get("lead", 600)), ("growth", ic.get("min_growth", 50000)), ("period", 0))
    for k, v in defaults:
        parts.append("%s=%s (%s)" % (k, p[k] if k in p else v, "session" if k in p else "config"))
    return "ping: " + ", ".join(parts)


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
        p = session_settings.ping_of(name)
        if p:
            parts.append("ping: " + " ".join("%s=%s" % (k, p[k]) for k in session_settings.PING_KEYS if k in p)
                         + " (session)")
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
    parts.append("context thresholds: " + _tiers_show(cfg, name))
    return " · ".join(parts)


def _h_row(role: str, harness: str) -> dict:
    return {"name": role, "harness": harness}


def _h_settings(harness: str):
    return session_settings.codex_of if harness == "codex" else session_settings.opencode_of


def _h_set(harness: str):
    return session_settings.codex_set_value if harness == "codex" else session_settings.opencode_set_value


def _h_label(harness: str) -> str:
    return "Codex" if harness == "codex" else "OpenCode"


def _h_current(cfg: dict, role: str, harness: str) -> dict:
    """{"window", "model", "window_why"} of the role's live session (the harness's own state)."""
    if harness == "codex":
        st = codex.session_info(role)
        return {"window": st.get("window"), "model": st.get("model") or "?",
                "window_why": "current rollout, effective"}
    sid = opencode.session_id(role) or ""
    u = opencode.session_usage(cfg, sid) or {}
    w = u.get("window") or {}
    info = opencode.session_info(cfg, sid) or {}
    m = info.get("model") or w.get("model") or {}
    model = ("%s/%s" % (m.get("providerID"), m.get("id"))) if isinstance(m, dict) and m.get("id") else "?"
    win = w.get("limit")
    return {"window": win if isinstance(win, int) and win > 0 else None, "model": model,
            "window_why": "context/usage"}


def _compact_show_h(cfg: dict, role: str, harness: str) -> str:
    mode, source = idle.mode_of(cfg, _h_row(role, harness), idle._load("marks.json"))
    return "%s (%s)" % (mode, source)


def _tiers_show_h(cfg: dict, role: str, harness: str) -> str:
    st = session_settings.tiers_in(_h_settings(harness)(role))
    if st:
        return "/".join(str(x) for x in st) + " % (session)"
    t = tiers.get(cfg, role) if role else None
    if t:
        return "/".join(str(x) for x in t) + " %"
    return os.environ.get(tiers.ENV) or "Claude Code's default"


def _ping_show_h(cfg: dict, role: str, harness: str) -> str:
    ic = cfg.get("idle") or {}
    mode, source = idle.mode_of(cfg, _h_row(role, harness), idle._load("marks.json"))
    p = session_settings.ping_in(_h_settings(harness)(role))
    parts = ["mode=%s (%s)" % (mode, source)]
    ct = ic.get("compact_tokens")
    tok_default = ct if ct is not None else "%d%% window" % int(ic.get("compact_pct", 50))
    defaults = (("pct", ic.get("pct", 70)), ("tokens", tok_default),
                ("lead", ic.get("lead", 600)), ("growth", ic.get("min_growth", 50000)), ("period", 0))
    for k, v in defaults:
        parts.append("%s=%s (%s)" % (k, p[k] if k in p else v, "session" if k in p else "config"))
    return "ping: " + ", ".join(parts)


def _window_line_h(cfg: dict, sid: str, role: str, harness: str) -> str:
    cur = _h_current(cfg, role, harness)
    win = cur.get("window")
    s = _h_settings(harness)(role)
    out = "context window: " + (("%d (%s)" % (win, cur.get("window_why"))) if win else "unknown")
    if s.get("window"):
        out += " · session override: %d (restart to apply)" % s["window"]
    return out


def _model_line_h(cfg: dict, sid: str, role: str, harness: str) -> str:
    s = _h_settings(harness)(role)
    m = session_settings.model_in(s)
    cur = _h_current(cfg, role, harness).get("model") or "?"
    if m:
        return "model: %s (session, restart to apply; current %s)" % (m, cur)
    return "model: %s (current)" % cur


def _show_h(cfg: dict, sid: str, role: str, harness: str) -> str:
    h = home.home_of(cfg, sid)
    parts = ["name: " + role, "home: " + (home.describe(h) if h else "none")]
    parts.append(_model_line_h(cfg, sid, role, harness))
    parts.append("idle compaction: " + _compact_show_h(cfg, role, harness))
    p = session_settings.ping_in(_h_settings(harness)(role))
    if p:
        parts.append("ping: " + " ".join("%s=%s" % (k, p[k]) for k in session_settings.PING_KEYS if k in p)
                     + " (session)")
    bridge = deliver.aimost()
    if bridge:
        rc, mode = _call([bridge, "inbox", "mode", role])
        rc2, count = _call([bridge, "inbox", "count", role])
        parts.append("mode: %s · unread in the inbox: %s" % (mode or "?", count or "0"))
    else:
        parts.append("mode: none (the ai-most bridge is not installed)")
    parts.append(_window_line_h(cfg, sid, role, harness))
    parts.append("context thresholds: " + _tiers_show_h(cfg, role, harness))
    from . import reply_shape
    parts.append("reply shape: " + reply_shape.mode_of(cfg, sid))
    return " · ".join(parts)


def _harness_answer(cfg: dict, sid: str, role: str, args: List[str], data: dict, harness: str) -> str:
    if not args:
        return _show_h(cfg, sid, role, harness)
    what, rest = args[0], args[1:]
    ignored = ""
    if what in ("mode", "compact", "reply-shape", "window") and len(rest) > 1:
        rest, ignored = rest[:1], " (ignored: %s)" % " ".join(rest[1:])
    set_value = _h_set(harness)

    def say(text: str) -> str:
        return text + ignored
    if what == "mode":
        bridge = deliver.aimost()
        if not bridge:
            return say("no mode to set: the ai-most bridge is not installed.")
        if len(rest) != 1 or rest[0] not in INBOX_MODES:
            return say("mode is cli, chat or auto: /session-config mode cli|chat|auto. Now: %s." % inbox_mode_of(role))
        refusal = inbox_mode_refusal(role, rest[0], False)
        if refusal:
            return say(refusal)
        rc, out = set_inbox_mode(role, rest[0])
        return say("mode: %s" % out if rc == 0 else "mode not changed: %s" % out)
    if what == "pin":
        other = (cfg.get("session_config") or {}).get("pin_handled_by") or ""
        if other:
            return say("in this project the work home is pinned its own way: %s. Nothing changed." % other)
        if rest == ["off"]:
            p = unpin(cfg, sid)
            return say("pin removed (%s); the home folder itself is kept." % p if p else "no pin to remove.")
        if len(rest) > 1:
            return say("pin — /session-config pin [<dir>] or pin off.")
        target = rest[0] if rest else ""
        if not target:
            target, why = home.default_home(sid, data.get("cwd") or os.getcwd())
            if not target:
                return say("not pinned: " + why)
        path, warn = pin(cfg, sid, target)
        return say("home pinned: %s.%s" % (home.describe(path), (" " + warn) if warn else ""))
    if what == "compact":
        if len(rest) != 1 or rest[0] not in idle.MODES + ("default",):
            return say("compaction is off, remind, force or default: /session-config compact <value>.")
        idle.set_mode(role, None if rest[0] == "default" else rest[0])
        return say("idle compaction: " + _compact_show_h(cfg, role, harness) + ".")
    if what == "ping":
        keys = tuple(session_settings.PING_RANGES)
        if not rest:
            return say(_ping_show_h(cfg, role, harness))
        if len(rest) == 1 and rest[0] in idle.MODES + ("default",):
            idle.set_mode(role, None if rest[0] == "default" else rest[0])
            return say("idle compaction: " + _compact_show_h(cfg, role, harness) + ".")
        if len(rest) == 2 and rest[0] in keys:
            key, raw = rest
            lo, hi = session_settings.PING_RANGES[key]
            if raw == "default":
                value = None
            elif re.fullmatch(r"\d+", raw):
                value = int(raw)
            else:
                return say("ping %s is a whole number from %d to %d, or default: /session-config ping %s <N>|default. "
                           "Now — %s." % (key, lo, hi, key, _ping_show_h(cfg, role, harness)))
            try:
                set_value(role, "ping." + key, value)
            except ValueError as e:
                return say("%s. Now — %s." % (e, _ping_show_h(cfg, role, harness)))
            return say(_ping_show_h(cfg, role, harness))
        return say("ping is off, remind, force or default, or ping <pct|tokens|lead|growth|period> <N>|default: "
                   "/session-config ping. Now — %s." % _ping_show_h(cfg, role, harness))
    if what == "reply-shape":
        from . import reply_shape
        if len(rest) != 1 or rest[0] not in reply_shape.MODES + ("default",):
            return say("reply-shape is off, remind, block or default: /session-config reply-shape <value>. Now: %s."
                       % reply_shape.mode_of(cfg, sid))
        reply_shape.set_mode(sid, rest[0])
        return say("reply shape: %s." % reply_shape.mode_of(cfg, sid))
    if what == "tiers":
        if rest == ["default"]:
            set_value(role, "tiers", None)
            return say("context thresholds: " + _tiers_show_h(cfg, role, harness) + ".")
        vals = [int(x) if re.fullmatch(r"\d+", x) else None for x in rest]
        if len(rest) != 3 or any(v is None for v in vals):
            return say("tiers are three percentages from 1 to 100, rising (advice <= require <= autocompact) or default: "
                       "/session-config tiers <a> <r> <c>|default. Now — %s." % _tiers_show_h(cfg, role, harness))
        try:
            set_value(role, "tiers", vals)
        except ValueError as e:
            return say("%s. Now — %s." % (e, _tiers_show_h(cfg, role, harness)))
        return say("context thresholds: " + _tiers_show_h(cfg, role, harness) + ".")
    if what == "window":
        lo, hi = claude.WINDOW_MIN, claude.WINDOW_MAX
        if rest == ["default"]:
            set_value(role, "window", None)
        else:
            n = int(rest[0]) if len(rest) == 1 and re.fullmatch(r"\d+", rest[0]) else 0
            if not lo <= n <= hi:
                return say("window is a number of tokens from %d to %d, or default: /session-config window <N>|default. "
                           "Now — %s." % (lo, hi, _window_line_h(cfg, sid, role, harness)))
            set_value(role, "window", n)
        return say(_window_line_h(cfg, sid, role, harness) + ".")
    if what == "model":
        if not rest or rest == ["default"]:
            set_value(role, "model", None)
            return say(_model_line_h(cfg, sid, role, harness) + ".")
        if len(rest) != 1:
            return say("model is a model name or default: /session-config model <M>|default. Now — %s."
                       % _model_line_h(cfg, sid, role, harness))
        try:
            set_value(role, "model", rest[0])
        except ValueError as e:
            return say("%s. Now — %s." % (e, _model_line_h(cfg, sid, role, harness)))
        return say(_model_line_h(cfg, sid, role, harness) + ".")
    return say("unknown %r. There is: %s · model <M>|default (%s)." % (what, USAGE, _h_label(harness)))


def handle(data: dict) -> Optional[str]:
    """The line to return as context, or None when the prompt is not /session-config."""
    if not COMMAND.match(data.get("prompt") or ""):
        return None
    cfg = config.load(data.get("cwd") or None)
    args = parse(data.get("prompt") or "", cfg["_root"])
    if args is None:
        return None
    sid = data.get("session_id") or ""
    role = codex.role_of_session(sid) if sid else ""
    if role:
        return PREFIX + _harness_answer(cfg, sid, role, args, data, "codex") + RELAY
    orole = opencode.role_of_session(sid) if sid else ""
    if orole:
        return PREFIX + _harness_answer(cfg, sid, orole, args, data, "opencode") + RELAY
    name = (claude.session_title(sid) or (claude.by_sid(sid) or {}).get("name") or "") if sid else ""
    say = lambda text: PREFIX + text + RELAY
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
            return say("the session has no name — /rename <name> first: mode, recipe and compaction are kept by name.")
        bridge = deliver.aimost()
        if not bridge:
            return say("no mode to set: the ai-most bridge is not installed.")
        if len(rest) != 1 or rest[0] not in INBOX_MODES:
            return say("mode is cli, chat or auto: /session-config mode cli|chat|auto. Now: %s." % inbox_mode_of(name))
        refusal = inbox_mode_refusal(name, rest[0], os.environ.get("CLAUDE_CODE_SESSION_ATTENDED") == "0")
        if refusal:
            return say(refusal)
        rc, out = set_inbox_mode(name, rest[0])
        return say("mode: %s" % out if rc == 0 else "mode not changed: %s" % out)
    if what == "pin":
        other = (cfg.get("session_config") or {}).get("pin_handled_by") or ""
        if other:
            return say("in this project the work home is pinned its own way: %s. Nothing changed." % other)
        if not sid:
            return say("no session id in the hook input — nothing to pin.")
        if rest == ["off"]:
            p = unpin(cfg, sid)
            return say("pin removed (%s); the home folder itself is kept." % p if p else "no pin to remove.")
        if len(rest) > 1:
            return say("pin — /session-config pin [<dir>] or pin off.")
        target = rest[0] if rest else ""
        if not target:
            target, why = home.default_home(sid, data.get("cwd") or os.getcwd())
            if not target:
                return say("not pinned: " + why)
        path, warn = pin(cfg, sid, target)
        return say("home pinned: %s.%s" % (home.describe(path), (" " + warn) if warn else ""))
    if what == "compact":
        err = _recipe_error(name)
        if err:
            return say(err)
        if len(rest) != 1 or rest[0] not in idle.MODES + ("default",):
            return say("compaction is off, remind, force or default: /session-config compact <value>.")
        mode = None if rest[0] == "default" else rest[0]
        idle.set_mode(name, mode)
        return say("idle compaction: " + _compact_show(cfg, name, sid) + ".")
    if what == "ping":
        err = _recipe_error(name)
        if err:
            return say(err)
        keys = tuple(session_settings.PING_RANGES)
        if not rest:
            return say(_ping_show(cfg, name, sid))
        if len(rest) == 1 and rest[0] in idle.MODES + ("default",):
            mode = None if rest[0] == "default" else rest[0]
            idle.set_mode(name, mode)
            return say("idle compaction: " + _compact_show(cfg, name, sid) + ".")
        if len(rest) == 2 and rest[0] in keys:
            key, raw = rest
            lo, hi = session_settings.PING_RANGES[key]
            if raw == "default":
                value = None
            elif re.fullmatch(r"\d+", raw):
                value = int(raw)
            else:
                return say("ping %s is a whole number from %d to %d, or default: /session-config ping %s <N>|default. "
                           "Now — %s." % (key, lo, hi, key, _ping_show(cfg, name, sid)))
            try:
                session_settings.set_value(name, "ping." + key, value)
            except ValueError as e:
                return say("%s. Now — %s." % (e, _ping_show(cfg, name, sid)))
            return say(_ping_show(cfg, name, sid))
        return say("ping is off, remind, force or default, or ping <pct|tokens|lead|growth|period> <N>|default: "
                   "/session-config ping. Now — %s." % _ping_show(cfg, name, sid))
    if what == "reply-shape":
        from . import reply_shape
        if not sid:
            return say("no session id in the hook input — nothing to set.")
        if len(rest) != 1 or rest[0] not in reply_shape.MODES + ("default",):
            return say("reply-shape is off, remind, block or default: /session-config reply-shape <value>. Now: %s."
                       % reply_shape.mode_of(cfg, sid))
        reply_shape.set_mode(sid, rest[0])
        return say("reply shape: %s." % reply_shape.mode_of(cfg, sid))
    if what == "tiers":
        err = _recipe_error(name)
        if err:
            return say(err)
        if rest == ["default"]:
            session_settings.set_value(name, "tiers", None)
            return say("context thresholds: " + _tiers_show(cfg, name) + ".")
        vals = [int(x) if re.fullmatch(r"\d+", x) else None for x in rest]
        if len(rest) != 3 or any(v is None for v in vals):
            return say("tiers are three percentages from 1 to 100, rising (advice <= require <= autocompact) or "
                       "default: /session-config tiers <a> <r> <c>|default. Now — %s." % _tiers_show(cfg, name))
        try:
            session_settings.set_value(name, "tiers", vals)
        except ValueError as e:
            return say("%s. Now — %s." % (e, _tiers_show(cfg, name)))
        return say("context thresholds: " + _tiers_show(cfg, name) + ".")
    if what == "window":
        if not claude.UUID.match(sid):
            return say("no valid session id in the hook input — nothing to set.")
        err = _recipe_error(name)
        if err:
            return say(err)
        lo, hi = claude.WINDOW_MIN, claude.WINDOW_MAX
        if rest == ["default"]:
            session_settings.set_value(name, "window", None)
            claude.set_session_setting(sid, None)  # the legacy state file must not answer after a reset
        else:
            n = int(rest[0]) if len(rest) == 1 and re.fullmatch(r"\d+", rest[0]) else 0
            if not lo <= n <= hi:
                return say("window is a number of tokens from %d to %d, or default: /session-config window <N>|default. "
                           "Now — %s." % (lo, hi, _window_line(cfg, sid)))
            session_settings.set_value(name, "window", n)
            claude.set_session_setting(sid, None)
        return say(_window_line(cfg, sid) + ".")
    return say("unknown %r. There is: %s." % (what, USAGE))


def main(argv: List[str]) -> int:
    """`aia session-config [args…]` — the same answers from a shell (a Codex role has no UserPromptSubmit hook)."""
    argv = list(argv)
    cfg = config.load()
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not sid:
        role = codex.calling_role(cfg)
        sid = (codex.session_id(role) if role else "") or ""
    if not sid:
        orole = opencode.calling_role(cfg)
        sid = (opencode.session_id(orole) if orole else "") or ""
    if not sid:
        print("aia session-config: not called from a session — no CLAUDE_CODE_SESSION_ID and no Codex/OpenCode role",
              file=sys.stderr)
        return 2
    prompt = "/ai-most-agents:session-config" + (" " + shlex.join(argv) if argv else "")
    line = handle({"session_id": sid, "prompt": prompt, "cwd": os.getcwd()})
    if line is None:
        print("aia session-config: " + USAGE, file=sys.stderr)
        return 2
    if line.startswith(PREFIX) and line.endswith(RELAY):
        line = line[len(PREFIX):-len(RELAY)]
    print(line)
    return 0
