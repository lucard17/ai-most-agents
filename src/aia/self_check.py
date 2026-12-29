"""The self-check (docs/self-check.md): «is what I am doing now what the owner needs? the goal? does it bring it closer?»

A wait on a rule, a window or a limit is a decision, not a status. The question comes back to the agent by itself:

  * PostToolUse (the same hook entry as the context budget): after `self_check.every_tools` (12) tool calls or
    `self_check.every_minutes` (10) minutes of one turn, one reminder line is added to the context — it quotes the
    `Цель:` line of the work home's `focus.md`;
  * Stop: a turn whose last answer reports waiting on a window, a clock time or a limit is judged by
    `self_check.mode`: `off`, `remind` (a mark, no block, the next prompt carries one reminder line) or `block` (the
    default: the stop is blocked once per turn — `stop_hook_active` passes). The reason asks to say the goal, the rule
    and the contradiction; to propose a bypass or ask the owner with a card; to watch the result event, not an
    intermediate object; to check the premise of an action already done (measure the effect, revert if it did not
    hold). A question asked with buttons in the same turn passes; a session without a person (background, `-p`) is
    never judged. Every judged answer and every nudge is logged (`{state}/self-check.log`).
"""

from __future__ import annotations

import json
import os
import re
from typing import Optional

from . import ask_guard, home, state

MODES = ("off", "remind", "block")
DEFAULTS = {"mode": "block", "every_tools": 12, "every_minutes": 10}
GAP_SECONDS = 600          # a gap between two tool calls longer than this starts a new turn count

FENCE = re.compile(r"^\s*(```|~~~)")
QUOTED = re.compile(r"«[^»]*»|“[^”]*”|\"[^\"]*\"|`[^`]*`")     # a quotation or a code span: not the agent's own report
GOAL = re.compile(r"^\s*(?:[-*+]\s+)?(?:\*\*)?(?:Цель|ЦЕЛЬ|Goal|GOAL)(?:\*\*)?\s*[:\-—–]\s*(.+?)\s*$", re.M)
WAIT = re.compile(
    r"(?<![\wа-яё])(?:жду|ждём|ждем|ждёт|ждет|ждут|ждать|ожидаю|ожидаем|ожидает|ожидают|"
    r"подожду|подождём|подождем|дождёмся|дождемся|дождусь|буду\s+ждать|пережду|переждём|переждем|"
    r"просто[йя]|ожидани[ея])(?![\wа-яё])"
    r"|\b(?:wait(?:s|ing)?\s+(?:for|until|till)|will\s+wait(?:ing)?|'ll\s+wait)\b", re.I)
WHY = re.compile(
    r"(?:\b(?:окн\w*|сброс\w*|лимит\w*|таймер\w*|расписан\w*|по\s+плану|пауз\w*|просто\w*|"
    r"утр\w*|вечер\w*|ноч\w*|завтра|послезавтра|"
    r"понедельник\w*|вторник\w*|сред\w*|четверг\w*|пятниц\w*|суббот\w*|воскресень\w*|"
    r"window\w*|reset\w*|limit\w*|quota\w*|timer\w*|schedul\w*|morning|tomorrow|evening|night)\b)"
    r"|(?:\b\d{1,2}[:.]\d{2}\b)"
    r"|(?:\b(?:через|in)\s+(?:\d+\s+)?(?:час\w*|минут\w*|сут\w*|дн\w*|недел\w*|days?|hours?|minutes?)\b)"
    r"|(?:\b\d+\s*(?:час\w*|мин\w*|сут\w*|дн\w*|недел\w*|days?|hours?|minutes?)\b)"
    r"|(?:(?:до|к|by|until|till)\s+(?:утра|вечера|ночи|завтра|конца|morning|evening|tomorrow))", re.I)

REASON = (
    "Your answer reports waiting on a rule, a window or a limit — a wait is a decision, not a status. Before ending "
    "the turn: (1) what is the owner's goal now (the `Цель:` line of focus.md)? (2) does waiting serve it — if the "
    "rule, the window or the limit contradicts the goal, say so plainly and propose a bypass, or ask the owner with "
    "AskUserQuestion now (one card, options); (3) a watcher belongs on the result event (job finished), not on an "
    "intermediate object; (4) after a premised action check the premise — measure the effect, revert if it did not "
    "hold. If the wait is justified, say it in one line: until which event and why. Keep the rest of the answer.")
CODEX_REASON = (
    "Your answer reports waiting on a rule, a window or a limit — a wait is a decision, not a status. Before ending "
    "the turn: (1) what is the owner's goal now (the `Цель:` line of focus.md)? (2) does waiting serve it — if the "
    "rule, the window or the limit contradicts the goal, say so plainly and propose a bypass, or ask the owner with a "
    "card (`aimost post --ask`; request_user_input when the person can see it) now; (3) a watcher belongs on the "
    "result event (job finished), not on an intermediate object; (4) after a premised action check the premise — "
    "measure the effect, revert if it did not hold. If the wait is justified, say it in one line: until which event "
    "and why. Keep the rest of the answer.")
REMINDER = ("The last answer reported a wait — a wait is a decision: check it against the goal (`Цель:` of focus.md); "
            "a rule/window/limit against the goal — say so and ask; a watcher — on the result event.")
NUDGE = ("Самопроверка: то ли я делаю?%s (1) то, что я делаю сейчас, приближает к ней? (2) чего я жду — и точно ли "
         "это нужно владельцу сейчас? (3) правило/окно/лимит противоречит цели — скажи прямо, предложи обход или "
         "спроси владельца карточкой; после действия проверь посылку (измерь эффект, не подтвердилась — откати); "
         "watcher — на событие-результат, не на промежуточный объект.")


def conf(cfg: dict) -> dict:
    """`self_check.*` over its defaults; a value of the wrong kind keeps the default."""
    raw = cfg.get("self_check") if isinstance(cfg.get("self_check"), dict) else {}
    out = dict(DEFAULTS)
    if raw.get("mode") in MODES:
        out["mode"] = raw["mode"]
    for k in ("every_tools", "every_minutes"):
        v = raw.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[k] = v
    return out


def _dir() -> str:
    return state.state_dir("self-check")


def _prose(text: str) -> str:
    """The answer without fenced code and block quotes."""
    out, fenced = [], False
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        if fenced or line.lstrip().startswith(">"):
            continue
        out.append(line)
    return "\n".join(out)


def waits(text: str) -> Optional[str]:
    """The sentence that reports waiting on a window/time/limit, or None. A quotation or a code span is not a report."""
    prose = QUOTED.sub(" ", _prose(text))
    for m in WAIT.finditer(prose):
        start = max(prose.rfind(".", 0, m.start()), prose.rfind("\n", 0, m.start())) + 1
        end = prose.find("\n", m.end())
        sentence = prose[start:end if end != -1 else len(prose)]
        if WHY.search(sentence):
            return " ".join(sentence.split())[:160]
    return None


def goal_of(cfg: dict, sid: str) -> str:
    """The `Цель:` line (or `Goal:`) of the work home's focus.md, else of context.md; "" when there is none."""
    h = home.home_of(cfg, sid) if sid else None
    if not h:
        return ""
    for p in (home.focus_path(h), os.path.join(h, "context.md")):
        try:
            with open(p, encoding="utf-8") as f:
                m = GOAL.search(f.read())
        except OSError:
            continue
        if m:
            return " ".join(m.group(1).split())[:300]
    return ""


def _log(sid: str, msg: str) -> None:
    state.log("self-check", "%s %s" % ((sid or "-")[:8], msg))


def check(cfg: dict, data: dict, text: str, records=None) -> Optional[str]:
    """The reason to block the stop, or None. In `remind` it only marks the session."""
    s = conf(cfg)
    sid = str(data.get("session_id") or "")
    if s["mode"] == "off" or not text or data.get("stop_hook_active") or ask_guard._no_person(data):
        return None
    if records and ask_guard.asked_with_buttons(records):
        return None
    why = waits(text)
    _log(sid, "stop mode=%s wait=%s" % (s["mode"], ("yes (%s)" % why) if why else "no"))
    if not why:
        return None
    if s["mode"] == "block":
        return CODEX_REASON if "turn_id" in data else REASON
    with open(os.path.join(_dir(), sid + ".mark"), "w", encoding="utf-8") as f:
        f.write(why)
    return None


def reminder(data: dict) -> str:
    """The one line for the next prompt after a wait in `remind`; the mark is spent."""
    p = os.path.join(_dir(), (data.get("session_id") or "") + ".mark")
    if not os.path.exists(p):
        return ""
    try:
        os.unlink(p)
    except OSError:
        pass
    return REMINDER


def reset(sid: str) -> None:
    """A new prompt starts a new turn: the tool counter starts over."""
    if not sid:
        return
    try:
        os.unlink(os.path.join(_dir(), sid + ".json"))
    except OSError:
        pass


def post_tool(cfg: dict, data: dict) -> None:
    """PostToolUse: count the tool calls of the turn and emit the self-check nudge when it is due."""
    s = conf(cfg)
    if s["mode"] == "off" or not (s["every_tools"] or s["every_minutes"]):
        return
    sid = str(data.get("session_id") or "")
    if not sid:
        return
    now = state.now()
    p = os.path.join(_dir(), sid + ".json")
    try:
        with open(p, encoding="utf-8") as f:
            st = json.load(f)
        if not isinstance(st, dict):
            st = {}
    except (OSError, ValueError):
        st = {}
    if not st or now - float(st.get("last", 0)) > GAP_SECONDS:   # a new turn since the prompt hook may not have run
        st = {"start": now, "tools": 0, "said": 0.0, "last": now}
    st["tools"] = int(st.get("tools", 0)) + 1
    st["last"] = now
    fire = False
    if s["every_tools"] and st["tools"] % int(s["every_tools"]) == 0:
        fire = True
    if s["every_minutes"] and now - float(st.get("start", now)) >= s["every_minutes"] * 60 \
            and now - float(st.get("said", 0)) >= s["every_minutes"] * 60:
        fire = True
    if fire:
        st["said"] = now
        goal = goal_of(cfg, sid)
        g = " Цель: «%s»." % goal if goal else " Цель: строка `Цель:` в focus.md."
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": data.get("hook_event_name") or "PostToolUse",
            "additionalContext": NUDGE % g}}))
        _log(sid, "nudge tools=%d minutes=%.0f goal=%s" % (st["tools"], (now - st["start"]) // 60, "yes" if goal else "no"))
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(st, f)
    except OSError:
        pass
