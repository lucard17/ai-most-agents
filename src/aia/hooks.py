"""Claude Code hooks: `aia hook stop|stop-failure|session-start|budget|rm-home` with the hook JSON on stdin.

stop          — compact spec: execute this session's self-compaction request, if any. A payload with `turn_id` is a
                Codex Stop hook: the ask-guard, reply-shape and self-check checks first (block), then the session's
                pending self-compaction and self-restart (`session.fire_pending`).
stop-failure  — a turn failed with an API error (Claude Code StopFailure): a limit-class failure is reported to
                `limits.notify_role`'s ai-most inbox (role, error class, subscription; per-role cooldown).
session-start — home spec: tell the session its pinned home.
role          — Codex SessionStart: the role's agent file (`tab.agent_dirs`, the Markdown body without the YAML
                frontmatter) as developer context — the Codex counterpart of Claude Code's `--agent` role; the role
                comes from `AIMOST_ROLE` and must be a Codex wake-list role; no role or no file — nothing.
budget        — context spec: real context size; advice / require /self-compact at the session's thresholds; also the
                self-check spec nudge (self_check.post_tool): after N tool calls or M minutes of one turn one
                reminder line quoting the `Цель:` line of focus.md.
bash-lint     — refuse a Bash command with `${` or a backtick inside double quotes (the first stops for a permission
                prompt; the second runs the text as a command).
ask-watch     — PreToolUse of AskUserQuestion: start the watcher that types an answer given in chat into
                the dialog (ask_answer).
rm-home       — home spec (hygiene): allow a plain `rm` inside the session's own folders, silent elsewhere.
home-guard    — PreToolUse of a write: refuse a write into the project's named-home folder (config home.guard_dir)
                outside the session's pinned home; session-start lists the living homes and prompt pins/unpins one.
Every hook exits 0; output only as hook JSON on stdout.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time

from . import ask_answer, bash_lint, claude, config, effective, home, home_guard, procs, recipe, rm_home, session, state


def _emit(event: str, text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))


# the hook's own ceiling for the role text (Codex's `additionalContextLimit` is 0 — no cut by Codex); a longer file is
# cut here with a note naming the file, never silently
ROLE_MAX_CHARS = 60000


def role_body(text: str) -> str:
    """A role file's Markdown body: the YAML frontmatter block (`---` … `---` at the top) is dropped."""
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for i, ln in enumerate(lines[1:], 1):
            if ln.strip() == "---":
                lines = lines[i + 1:]
                break
    return "\n".join(lines).strip()


def role(data: dict) -> None:
    """Codex SessionStart: the role's agent file as developer context (see the module docstring, `role`)."""
    from . import codex, launch_plan
    cfg = config.load(data.get("cwd") or None)
    name = codex.calling_role(cfg)            # AIMOST_ROLE, a wake-list role of the codex adapter; "" otherwise
    if not name:
        return
    path = launch_plan.role_file(cfg, name)
    if not path:
        sys.stderr.write("aia hook role: no role file for %r in tab.agent_dirs\n" % name)
        state.log("hooks", "role: no role file for %s" % name)
        return
    try:
        with open(path, encoding="utf-8") as f:
            body = role_body(f.read())
    except (OSError, ValueError) as e:
        sys.stderr.write("aia hook role: cannot read %s (%s)\n" % (path, e))
        state.log("hooks", "role: cannot read %s: %r" % (path, e))
        return
    if not body:
        sys.stderr.write("aia hook role: role file %s has no body\n" % path)
        state.log("hooks", "role: %s has no body" % path)
        return
    total = len(body)
    if total > ROLE_MAX_CHARS:
        body = body[:ROLE_MAX_CHARS].rstrip() + (
            "\n\n… (файл роли обрезан: %d из %d знаков — прочитай файл %s целиком)" % (ROLE_MAX_CHARS, total, path))
    state.log("hooks", "role %s source=%s chars=%d%s" % (name, data.get("source") or "", len(body),
                                                         " (cut from %d)" % total if total > ROLE_MAX_CHARS else ""))
    _emit("SessionStart", body)


def stop(data: dict) -> None:
    # the checks in order: the question guard first, then the answer shape and the self-check; if the turn does not
    # end, nothing that waits for its end may start. A Codex Stop payload (`turn_id`) goes through the same checks.
    from . import ask_guard, reply_shape, self_check
    cfg = config.load(data.get("cwd") or None)
    cur, text = ask_guard.turn_text(data)
    reason = ask_guard.check(cfg, data)
    if not reason:
        reason = reply_shape.check(cfg, data, text)
    if not reason:
        reason = self_check.check(cfg, data, text, cur)
    if reason:
        print(json.dumps({"decision": "block", "reason": reason}))
        return
    session.fire_pending(data.get("session_id") or "")


def session_start(data: dict) -> None:
    sid = data.get("session_id") or ""
    if not sid:
        return
    cfg = config.load(data.get("cwd") or None)
    if (data.get("source") or "") == "compact":
        try:  # the compaction is done: the session may receive messages again
            from . import quiet
            quiet.close(sid=sid)
        except Exception as e:  # a hook never breaks the session
            state.log("quiet", "session start: %r" % e)
    # /clear gives the same process a NEW session id: the home pin of the previous conversation follows it, or the
    # wake-up that comes right after would find no home (the recipe itself is re-recorded below); a launcher's
    # `--home` pins a home when none exists
    try:
        pinned = session.on_start(cfg, sid, data.get("source") or "", dict(os.environ))
    except Exception as e:  # a hook must never break the session
        state.log("home", "session start %s: %r" % (sid, e))
        pinned = False
    h = home.home_of(cfg, sid)
    by = " (pinned by the launcher's --home)" if pinned else ""
    title = claude.session_title(sid) or ""  # read once for the recipe
    if h:
        msg = "Work home: " + home.describe(h) + by + ". Read its context.md before acting on a summary."
    else:
        msg = ("No work home pinned for this session. For a task longer than one sitting pin one: "
               "`aia home set` (→ <repo>/.work/<session name>/, or give a dir); keep its context.md current.")
    try:  # the project's named homes (config home.guard_dir): living list and the session's pin
        extra = home_guard.start_text(cfg, sid, data)
        if extra:
            msg = msg + "\n\n" + extra
    except Exception as e:  # a hook never breaks the session
        state.log("home-guard", "start: %r" % e)
    _emit("SessionStart", msg)
    try:
        pid = procs.claude_ancestor()
        session.record(cfg, sid, data.get("cwd") or os.getcwd(), pid,
                       "background" if procs.in_background() else "interactive", dict(os.environ), title)
    except Exception as e:  # a hook must never break the session
        state.log("recipe", "record %s: %r" % (sid, e))


def _note_prompt(data: dict) -> None:
    """Record when a person last wrote to the session; the commands aia types itself are not a person."""
    sid = str(data.get("session_id") or "")
    text = str(data.get("prompt") or "").lstrip()
    if not sid or "/" in sid or text.split(" ", 1)[0] in ("/compact", "/wake-up", "/clear"):
        return
    try:
        path = os.path.join(state.state_dir("prompt"), sid)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            f.write("%f\n" % state.now())
        os.replace(path + ".tmp", path)
    except OSError:
        pass  # a record only: it must never break the prompt


def prompt(data: dict) -> None:
    """UserPromptSubmit: `/session-config …` is applied here, by the session id of the hook input. A Codex payload
    (`turn_id`) only carries the reply-shape reminder (its config is a skill and a CLI, not a slash command).
    The time of a person's prompt is kept in `{state}/prompt/<sid>` (`compact.retry_busy` reads it)."""
    _note_prompt(data)
    try:  # the session's own next prompt closes the quiet window of its compaction (/compact and /clear keep it open)
        if str(data.get("prompt") or "").lstrip().split(" ", 1)[0] not in ("/compact", "/clear"):
            from . import quiet
            quiet.close(sid=str(data.get("session_id") or ""))
    except Exception as e:  # a hook never breaks the prompt
        state.log("quiet", "prompt: %r" % e)
    from . import self_check
    self_check.reset(str(data.get("session_id") or ""))
    if "turn_id" in data:
        from . import reply_shape
        text = reply_shape.reminder(data) or self_check.reminder(data)
        if text:
            _emit("UserPromptSubmit", text)
        return
    from . import session_config
    try:  # the recipe of an older version, or one that disagrees with the environment: rewritten from the session itself
        if data.get("session_id"):
            session.refresh(config.load(data.get("cwd") or None), data["session_id"])
    except Exception as e:  # a hook never breaks the prompt
        state.log("recipe", "refresh: %r" % e)
    text = session_config.handle(data)
    try:  # the owner's pin/unpin phrase (home guard, config home.guard_dir)
        g = home_guard.prompt_text(config.load(data.get("cwd") or None), data)
        if g:
            text = (text + "\n\n" + g) if text else g
    except Exception as e:  # a hook never breaks the prompt
        state.log("home-guard", "prompt: %r" % e)
    if not text:
        from . import reply_shape
        text = reply_shape.reminder(data) or self_check.reminder(data)
    if text:
        _emit("UserPromptSubmit", text)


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
    t, _src = effective.tiers(cfg, role, harness="codex")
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
    cfg = config.load(data.get("cwd") or None)
    try:  # the periodic self-check nudge rides the same PostToolUse entry (docs/self-check.md)
        from . import self_check
        self_check.post_tool(cfg, data)
    except Exception as e:  # a hook never breaks the session
        state.log("self-check", "post: %r" % e)
    if "turn_id" in data:  # Codex PostToolUse payload: its context share is in the rollout
        _budget_codex(cfg, data)
        return
    sid = data.get("session_id") or ""
    path = data.get("transcript_path") or (claude.transcript(sid) if isinstance(sid, str) and sid else None)
    if not isinstance(sid, str) or not isinstance(path, str) or not sid or not path:  # an int path would be an fd
        return
    # the hook runs inside the session: its claude process is the nearest `claude` up the parent chain; what its
    # environment says about the window is kept for idle and stats whatever the thresholds are
    pid = procs.claude_ancestor()
    claude.remember_env(sid, pid)
    rec = recipe.find_by_sid(sid) or {}
    # session > role > the process's own env > config default
    t, _src = effective.tiers(cfg, str(rec.get("name") or ""), settings=rec.get("settings") or {})
    if not t:
        return
    u = claude.last_usage(path, 512 * 1024)
    if not u["tokens"]:
        return
    window, _ = effective.window(cfg, sid, pid, u["tokens"], u["model"], own_env=True)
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
_BILLING_TEXT = re.compile(r"billing|insufficient|credit|balance|payment|余额|баланс", re.I)
_RATE_TEXT = re.compile(r"rate.?limit|quota|usage.?limit|limit reached|too many requests|\b429\b|exhaust|лимит|квот|额度", re.I)
_OVERLOAD_TEXT = re.compile(r"overload|\b529\b|capacity", re.I)
_SERVER_TEXT = re.compile(r"\b5\d\d\b|server.?error|internal error|bad gateway|service unavailable|gateway time|upstream|"
                          r"unavailable", re.I)
_CONN_TEXT = re.compile(r"ECONN\w*|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|EPIPE|socket hang up|connection (?:error|reset|refused|"
                        r"closed|lost)|network|fetch failed|timed? ?out|unable to connect|terminated", re.I)


def classify_failure(err: str, detail: str = "") -> str:
    """The class of a failed turn for the provider fallback (docs/fallback.md), from the StopFailure `error` field and its
    text: billing | rate_limit | overloaded | server_error | connection, or "" (not a provider failure: a rejected key,
    an invalid request, an output cut). The one place the classes are decided."""
    err = str(err or "")
    if err in ("billing_error", "account_on_hold") or (_BILLING_TEXT.search(detail) and err not in ("rate_limit",)):
        return "billing"
    if err == "rate_limit" or _RATE_TEXT.search(detail):
        return "rate_limit"
    if err in ("authentication_failed", "invalid_request", "max_output_tokens"):
        return ""
    if err == "overloaded" or _OVERLOAD_TEXT.search(detail):
        return "overloaded"
    if err == "server_error" or _SERVER_TEXT.search(detail):
        return "server_error"
    if err in ("connection", "network_error") or _CONN_TEXT.search(detail):
        return "connection"
    return ""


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
    """StopFailure: the turn failed with an API error. Every failure of a provider class (`classify_failure`) is also
    appended to `{state}/fallback/<name>.jsonl` for the provider fallback. A limit-class failure (`rate_limit`, `billing_error`,
    `account_on_hold`, or an error text naming a quota / limit) is reported to `limits.notify_role`'s ai-most inbox:
    role, error class and its subscription; one report per role+error within `limits.notify_cooldown` seconds."""
    err = str(data.get("error") or "unknown")
    detail = " ".join(str(x) for x in (data.get("error_details"), data.get("last_assistant_message")) if x)
    cls = classify_failure(err, detail)
    limit_class = err in LIMIT_STOP_ERRORS or bool(LIMIT_TEXT.search(detail))
    if not cls and not limit_class:
        return
    from . import deliver, limits
    cfg = config.load(data.get("cwd") or None)
    sid = str(data.get("session_id") or "")
    s = session.of_sid(sid) if sid else None
    name = s.name if s else ""
    rec = (s.recipe or None) if s else None
    if not name:
        name = os.path.basename(str(data.get("cwd") or "").rstrip("/")) or "?"
    if cls:  # the provider fallback reads this file; the hook itself never restarts anything
        try:
            from . import fallback
            fallback.record_failure(name, str((rec or {}).get("launcher") or ""), cls, time.time())
        except Exception as e:
            state.log("hooks", "StopFailure record %s: %r" % (name, e))
    if not limit_class:
        return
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
    fn = {"stop": stop, "stop-failure": stop_failure, "session-start": session_start, "role": role, "budget": budget,
          "prompt": prompt, "rm-home": rm_home.handle, "bash-lint": bash_lint.handle, "ask-watch": ask_answer.hook,
          "home-guard": home_guard.handle_pre}.get(argv[0] if argv else "")
    if fn:
        try:
            fn(data if isinstance(data, dict) else {})
        except Exception as e:  # a hook never fails the session
            state.log("hooks", "%s: %r" % (argv[0], e))
    return 0
