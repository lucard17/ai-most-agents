"""Ask the person with buttons, not in text (skills spec: "A question to the person is asked with AskUserQuestion").

With dozens of tabs open a question at the end of an answer ("Agree?", "Which one?") is not seen; a request for input
(AskUserQuestion) marks the tab. The Stop hook looks at the turn that is ending: its last lines ask a question, and
AskUserQuestion was not called in this turn → the turn does not end (decision: block) with a reminder. Never for a session
without a person (background, `-p`), never on the repeated stop (`stop_hook_active`), and only the last lines count —
a rhetorical "?" in the middle of a text is not a question to the person.
"""

from __future__ import annotations

import json
import os
import re
from typing import List, Optional

TAIL = 3
REASON = ("Your answer ends with a question to the person, asked in text — with many tabs open it is not seen. Ask it "
          "with AskUserQuestion (1–4 questions, the recommended option first with \"(Recommended)\", the consequences in "
          "the option descriptions); keep the answer itself as it is. If it was not a question to the person, end the "
          "turn again without it.")
CODEX_REASON = ("Your answer ends with a question to the person, asked in text — with many tabs open it is not seen. Ask it "
                "with the request_user_input tool (questions with options; the recommended option first) when it is "
                "available; keep the answer itself as it is. If it was not a question to the person or the tool is not "
                "available in this mode, end the turn again as it is.")
BUTTON_TOOLS = ("AskUserQuestion", "request_user_input", "request_user_input_async")
FENCE = re.compile(r"^\s*(```|~~~)")
# "…?" at the end of a line, optionally followed by a short parenthetical and closing marks
QUESTION = re.compile(r"[?？]\s*(\([^()]{0,120}\))?\s*[*_)\]»\"'`]*\s*$")


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text") or "" for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _is_prompt(rec: dict) -> bool:
    """A record that starts a turn: a user message that is not a tool result and not a system note."""
    if rec.get("type") != "user":
        return False
    c = (rec.get("message") or {}).get("content")
    if isinstance(c, list) and c and all(isinstance(b, dict) and b.get("type") == "tool_result" for b in c):
        return False
    if rec.get("isMeta") and not rec.get("origin"):
        return False
    return True


def turn(records: List[dict]) -> List[dict]:
    """The records of the last turn: after the last prompt."""
    for i in range(len(records) - 1, -1, -1):
        if _is_prompt(records[i]):
            return records[i + 1:]
    return records


def asked_with_buttons(records: List[dict]) -> bool:
    for r in records:
        c = (r.get("message") or {}).get("content")
        if r.get("type") == "assistant" and isinstance(c, list):
            if any(isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in BUTTON_TOOLS for b in c):
                return True
    return False


def last_text(records: List[dict]) -> str:
    for r in reversed(records):
        if r.get("type") == "assistant":
            t = _text_of((r.get("message") or {}).get("content"))
            if t.strip():
                return t
    return ""


def ends_with_question(text: str) -> bool:
    lines, fenced = [], False
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
            continue
        if not fenced:
            lines.append(line)
    tail = [l.strip() for l in lines if l.strip()][-TAIL:]
    for l in tail:
        if l.startswith(("#", "|", ">")):  # a heading, a table row, a quote
            continue
        if QUESTION.search(re.sub(r"`[^`]*`|https?://\S+", "", l)):
            return True
    return False


def _no_person(data: dict) -> bool:
    from . import procs
    if os.environ.get("CLAUDE_CODE_SESSION_KIND") == "bg" or procs.in_background():
        return True
    if "turn_id" in data and procs.codex_exec_ancestor():
        return True
    pid = procs.claude_ancestor()
    args = procs.cmdline(pid) if pid else []
    return any(a in ("-p", "--print") for a in args[1:])


def turn_text(data: dict) -> tuple:
    """(records of the turn, the last text answer): from the hook input and the transcript (a Codex Stop payload
    names its rollout; `turn_id` marks it)."""
    path = data.get("transcript_path") or ""
    if "turn_id" in data:
        from . import codex
        cur = codex.turn_records(path)
        return cur, (data.get("last_assistant_message") or "") or last_text(cur)
    records: List[dict] = []
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        records.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            records = []
    cur = turn(records)
    return cur, (data.get("last_assistant_message") or "") or last_text(cur)


def check(cfg: dict, data: dict) -> Optional[str]:
    """The reason to block the stop, or None."""
    if not (cfg.get("ask_guard") or {}).get("enabled", True):
        return None
    if data.get("stop_hook_active"):
        return None
    if _no_person(data):
        return None
    cur, text = turn_text(data)
    if asked_with_buttons(cur):
        return None
    if not (text and ends_with_question(text)):
        return None
    return CODEX_REASON if "turn_id" in data else REASON
