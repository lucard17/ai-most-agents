"""Claude Code hooks: `aia hook stop|stop-failure|session-start|budget|rm-home` with the hook JSON on stdin.

stop          — compact spec: execute this session's self-compaction request, if any. A payload with `turn_id` is a
                Codex Stop hook: the ask-guard and reply-shape checks first (block), then `compact.fire` and
                `restart.fire_self` of the mapped session.
stop-failure  — a turn failed with an API error (Claude Code StopFailure): a limit-class failure is reported to
                `limits.notify_role`'s ai-most inbox (role, error class, subscription; per-role cooldown).
session-start — home spec: tell the session its pinned home.
budget        — context spec: real context size; advice / require /self-compact at the session's thresholds.
bash-lint     — refuse a Bash command with `${` inside double quotes (it would stop for a permission prompt).
rm-home       — home spec (hygiene): allow a plain `rm` inside the session's own folders, silent elsewhere.
Every hook exits 0; output only as hook JSON on stdout.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time

from . import bash_lint, claude, compact, config, home, procs, recipe, rm_home, session_settings, state, tiers


def _emit(event: str, text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))


def stop(data: dict) -> None:
    if "turn_id" in data:  # Codex Stop hook: the checks, then the self-compaction and self-restart requests
        from . import ask_guard, reply_shape
        cfg = config.load(data.get("cwd") or None)
        reason = ask_guard.check(cfg, data)
        if not reason:
            reason = reply_shape.check(cfg, data, ask_guard.turn_text(data)[1])
        if reason:
            print(json.dumps({"decision": "block", "reason": reason}))
            return
        sid = data.get("session_id") or ""
        compact.fire(sid)
        from . import restart
        restart.fire_self(sid)
        return
    # the question guard first: if the turn does not end, nothing that waits for its end may start
    from . import ask_guard
    reason = ask_guard.check(config.load(data.get("cwd") or None), data)
    if not reason:
        from . import reply_shape
        cfg = config.load(data.get("cwd") or None)
        reason = reply_shape.check(cfg, data, ask_guard.turn_text(data)[1])
    if reason:
        print(json.dumps({"decision": "block", "reason": reason}))
        return
    compact.fire(data.get("session_id") or "")
    from . import restart
    restart.fire_self(data.get("session_id") or "")


def _old_sid_for_clear(sid: str) -> str:
    """The session id the recipe still names for this session (the conversation before /clear), or ""."""
    name = claude.session_title(sid) or ""
    if not name:
        try:
            _, name = recipe.observed_ident(procs.claude_ancestor())
        except Exception:
            name = ""
    rec = recipe.read(name) if name else None
    old = (rec or {}).get("session_id") or ""
    return old if old and old != sid else ""


def session_start(data: dict) -> None:
    sid = data.get("session_id") or ""
    if not sid:
        return
    cfg = config.load(data.get("cwd") or None)
    if data.get("source") == "clear":
        # /clear gives the same process a NEW session id: the home pin of the previous conversation follows it, or the
        # wake-up that comes right after would find no home (the recipe itself is re-recorded below)
        try:
            old = _old_sid_for_clear(sid)
            if old:
                moved = home.rebind(cfg, old, sid)
                state.log("home", "clear %s -> %s: pin %s" % (old[:8], sid[:8], moved or "not moved"))
        except Exception as e:  # a hook must never break the session
            state.log("home", "clear rebind %s: %r" % (sid, e))
    h = home.home_of(cfg, sid)
    by = ""
    if not h and os.environ.get("AIA_HOME_PIN"):
        # the launcher (`aia tab open|bg --home <dir>`) named a home for this session: pin it unless one exists
        try:
            home.set_home(cfg, sid, os.environ["AIA_HOME_PIN"])
            h = home.home_of(cfg, sid)
            by = " (pinned by the launcher's --home)"
        except OSError as e:
            state.log("home", "launcher pin %s: %r" % (sid, e))
    from . import restart
    title = claude.session_title(sid) or ""  # read once for the note and the recipe
    note = restart.provider_note(cfg, sid, procs.claude_ancestor(), dict(os.environ), title)
    note = " " + note if note else ""
    if h:
        _emit("SessionStart", "Work home: " + home.describe(h) + by + ". Read its context.md before acting on a summary."
              + note)
    else:
        _emit("SessionStart", "No work home pinned for this session. For a task longer than one sitting pin one: "
                              "`aia home set` (→ <repo>/.work/<session name>/, or give a dir); keep its context.md current." + note)
    try:
        pid = procs.claude_ancestor()
        recipe.record(cfg, sid, data.get("cwd") or os.getcwd(), pid,
                      "background" if procs.in_background() else "interactive", dict(os.environ), title)
    except Exception as e:  # a hook must never break the session
        state.log("recipe", "record %s: %r" % (sid, e))


def prompt(data: dict) -> None:
    """UserPromptSubmit: `/session-config …` is applied here, by the session id of the hook input. A Codex payload
    (`turn_id`) only carries the reply-shape reminder (its config is a skill and a CLI, not a slash command)."""
    if "turn_id" in data:
        from . import reply_shape
        text = reply_shape.reminder(data)
        if text:
            _emit("UserPromptSubmit", text)
        return
    from . import session_config
    try:  # the recipe of an older version, or one that disagrees with the environment: rewritten from the session itself
        if data.get("session_id"):
            recipe.refresh(config.load(data.get("cwd") or None), data["session_id"])
    except Exception as e:  # a hook never breaks the prompt
        state.log("recipe", "refresh: %r" % e)
    text = session_config.handle(data)
    if not text:
        from . import reply_shape
        text = reply_shape.reminder(data)
    if text:
        _emit("UserPromptSubmit", text)


def thresholds(cfg: dict) -> tuple:
    raw = os.environ.get(tiers.ENV, "")
    try:
        a, r, c = (int(x) for x in raw.split())
        return a, r, c
    except ValueError:
        pass
    d = cfg.get("context", {}).get("default_tiers")
    if isinstance(d, (list, tuple)) and len(d) >= 2:
        return int(d[0]), int(d[1]), int(d[2]) if len(d) > 2 else 0
    return ()


def _budget_codex(cfg: dict, data: dict) -> None:
    """Codex PostToolUse hook payload: context share from its rollout; thresholds from the role's tiers or config."""
    from . import codex
    sid = data.get("session_id") or ""
    if not sid:
        return
    path = data.get("transcript_path") or codex.find_rollout(sid)
    st = codex.rollout_status(path) if isinstance(path, str) and path else {}
    tokens, window = st.get("tokens"), st.get("window")
    if not tokens or not window:
        return
    role = codex.role_of_session(sid) or codex.calling_role(cfg)
    from . import session_settings
    t = session_settings.tiers_in(session_settings.codex_of(role)) or tiers.get(cfg, role) or thresholds(cfg)
    if not t:
        return
    pct = 100 * tokens // window
    level = 2 if pct >= t[1] else 1 if pct >= t[0] else 0
    mark = os.path.join(state.state_dir("budget"), sid)
    try:
        with open(mark, encoding="utf-8") as f:
            prev = int(f.read().strip() or 0)
    except (OSError, ValueError):
        prev = 0
    if level != prev:
        with open(mark, "w", encoding="utf-8") as f:
            f.write(str(level))
    if level <= prev:  # each threshold once per crossing; going below resets
        return
    if level == 2:
        msg = ("Context %d %% (threshold %d %%): run $ai-most-agents:self-compact now, at this step boundary."
               % (pct, t[1]))
    else:
        msg = ("Context %d %% (threshold %d %%): plan a $ai-most-agents:self-compact at the next step boundary."
               % (pct, t[0]))
    _emit(data.get("hook_event_name") or "PostToolUse", msg)


def budget(data: dict) -> None:
    if "turn_id" in data:  # Codex PostToolUse payload: its context share is in the rollout
        _budget_codex(config.load(data.get("cwd") or None), data)
        return
    sid = data.get("session_id") or ""
    path = data.get("transcript_path") or (claude.transcript(sid) if isinstance(sid, str) and sid else None)
    if not isinstance(sid, str) or not isinstance(path, str) or not sid or not path:  # an int path would be an fd
        return
    cfg = config.load(data.get("cwd") or None)
    # the hook runs inside the session: its claude process is the nearest `claude` up the parent chain; what its
    # environment says about the window is kept for idle and stats whatever the thresholds are
    pid = procs.claude_ancestor()
    claude.remember_env(sid, pid)
    t = session_settings.tiers_in(session_settings.by_sid(sid)) or thresholds(cfg)  # recipe wins over env/default
    if not t:
        return
    u = claude.last_usage(path, 512 * 1024)
    if not u["tokens"]:
        return
    window, _ = claude.session_window(cfg, sid, pid, u["tokens"], u["model"], own_env=True)
    pct = 100 * u["tokens"] // window
    level = 2 if pct >= t[1] else 1 if pct >= t[0] else 0
    mark = os.path.join(state.state_dir("budget"), sid)
    try:
        with open(mark, encoding="utf-8") as f:
            prev = int(f.read().strip() or 0)
    except (OSError, ValueError):
        prev = 0
    if level != prev:
        with open(mark, "w", encoding="utf-8") as f:
            f.write(str(level))
    if level <= prev:  # each threshold once per crossing; going below resets
        return
    if level == 2:
        msg = "Context %d %% (threshold %d %%): run /self-compact now, at this step boundary." % (pct, t[1])
    else:
        msg = "Context %d %% (threshold %d %%): plan a /self-compact at the next step boundary." % (pct, t[0])
    _emit(data.get("hook_event_name") or "PostToolUse", msg)


LIMIT_STOP_ERRORS = ("rate_limit", "billing_error", "account_on_hold")
LIMIT_TEXT = re.compile(r"rate.?limit|quota|usage.?limit|limit reached|insufficient|credit|exhaust|"
                        r"лимит|квот|额度|余额", re.I)
STOP_ALERTS_NAME = "limit-stops.json"


def _stop_alert_allowed(role: str, err: str, cooldown: float, now: float) -> bool:
    """The cooldown of one role+error in the limit-stop alerts file; True — not reported within `cooldown`."""
    path = os.path.join(state.data_dir(), STOP_ALERTS_NAME)
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    last = d.get(role + "|" + err)
    return not (isinstance(last, (int, float)) and 0 <= now - last < cooldown)


def _stop_alert_record(role: str, err: str, now: float) -> None:
    path = os.path.join(state.data_dir(), STOP_ALERTS_NAME)
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if not isinstance(d, dict):
            d = {}
    except (OSError, ValueError):
        d = {}
    d = {k: v for k, v in d.items() if isinstance(v, (int, float)) and now - v < 7 * 86400}
    d[role + "|" + err] = int(now)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass


def stop_failure(data: dict) -> None:
    """StopFailure: the turn failed with an API error. A limit-class failure (`rate_limit`, `billing_error`,
    `account_on_hold`, or an error text naming a quota / limit) is reported to `limits.notify_role`'s ai-most inbox:
    role, error class and its subscription; one report per role+error within `limits.notify_cooldown` seconds."""
    err = str(data.get("error") or "unknown")
    detail = " ".join(str(x) for x in (data.get("error_details"), data.get("last_assistant_message")) if x)
    if err not in LIMIT_STOP_ERRORS and not LIMIT_TEXT.search(detail):
        return
    from . import deliver, limits
    cfg = config.load(data.get("cwd") or None)
    sid = str(data.get("session_id") or "")
    rec = None
    try:
        rec = recipe.find_by_sid(sid) if sid else None
    except Exception:
        rec = None
    name = str((rec or {}).get("name") or "")
    if not name:
        try:
            name = claude.session_title(sid) or ""
        except Exception:
            name = ""
    if not name:
        name = os.path.basename(str(data.get("cwd") or "").rstrip("/")) or "?"
    target = limits.notify_role(cfg)
    launcher = str((rec or {}).get("launcher") or "")
    sub = launcher[7:] if launcher.startswith("claude-") else (launcher or "?")
    now = time.time()
    state.log("hooks", "StopFailure %s: error=%s%s" % (name, err, "" if target else " (notify_role is empty)"))
    if not target:
        return
    if not _stop_alert_allowed(name, err, limits.notify_cooldown(cfg), now):
        return
    text = "%s встала по лимиту: %s (подписка %s)" % (name, err, sub)
    if deliver.inbox_put(target, text, sender=name or "aia", timeout=8):
        _stop_alert_record(name, err, now)
        state.log("hooks", "StopFailure alert %s -> %s" % (name, target))


def main(argv: list) -> int:
    try:
        data = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        data = {}
    fn = {"stop": stop, "stop-failure": stop_failure, "session-start": session_start, "budget": budget,
          "prompt": prompt, "rm-home": rm_home.handle, "bash-lint": bash_lint.handle}.get(argv[0] if argv else "")
    if fn:
        try:
            fn(data if isinstance(data, dict) else {})
        except Exception as e:  # a hook never fails the session
            state.log("hooks", "%s: %r" % (argv[0], e))
    return 0
