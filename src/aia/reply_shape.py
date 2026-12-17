"""The shape of the final answer (reply-shape spec): a wall of text is told by the Stop hook.

A wall: after cutting code blocks and quotes, more than `short` characters and no markdown element at all, or a paragraph
longer than `paragraph_chars` characters / `paragraph_lines` lines (a list, a heading or a table is not a paragraph).
An answer that is mostly code or quote passes. Modes: off; remind — no block, a mark, and the next prompt carries one
line; block — the stop is blocked once per turn (the repeated stop passes). The mode of a session is set by
`/session-config reply-shape …`, else `reply_shape.mode`. Every judged answer is logged; `aia stats` counts firings.
"""

from __future__ import annotations

import json
import os
import re
from typing import List, Optional

from . import ask_guard, state

MODES = ("off", "remind", "block")
FENCE = re.compile(r"^\s*(```|~~~)")
MARKUP = re.compile(r"^\s*([-*+]\s|\d+[.)]\s|#{1,6}\s|\|)|\*\*[^*\n]+\*\*", re.M)
BLOCK_START = re.compile(r"^\s*([-*+]\s|\d+[.)]\s|#{1,6}\s|\|)")
HINT = ("structure: the point in the first line, lists, paragraphs of 3–4 lines")
REASON = ("Your answer is a wall of text — rewrite it with " + HINT + ". Keep the content; end the turn again.")
REMINDER = "The last answer was a wall of text — write with " + HINT + "."


def _split(text: str):
    """(prose without code blocks and quotes, characters that were code or quote)."""
    keep, fenced, cut = [], False, 0
    for line in text.splitlines():
        if FENCE.match(line):
            fenced = not fenced
            cut += len(line) + 1
        elif fenced or line.lstrip().startswith(">"):
            cut += len(line) + 1
        else:
            keep.append(line)
    return "\n".join(keep), cut


def rule(text: str, s: dict) -> Optional[str]:
    """The rule that makes `text` a wall, or None."""
    prose, cut = _split(text)
    total = len(prose) + cut
    if not total or cut / total > float(s.get("code_share", 0.5)):
        return None
    if len(prose.strip()) <= int(s.get("short", 600)):
        return None
    for para in re.split(r"\n\s*\n", prose):
        lines = [l for l in para.splitlines() if l.strip()]
        if not lines or BLOCK_START.match(lines[0]):
            continue
        if len(para.strip()) > int(s.get("paragraph_chars", 900)) or len(lines) > int(s.get("paragraph_lines", 6)):
            return "long-paragraph"
    return None if MARKUP.search(prose) else "no-markup"


def _dir(create: bool = True) -> str:
    """The state folder; a reader (`aia stats`, a prompt) must not create it."""
    return state.state_dir("reply-shape") if create else os.path.join(state.state_dir(), "reply-shape")


def mode_of(cfg: dict, sid: str) -> str:
    try:
        with open(os.path.join(_dir(False), sid + ".mode"), encoding="utf-8") as f:
            m = f.read().strip()
        if m in MODES:
            return m
    except OSError:
        pass
    m = (cfg.get("reply_shape") or {}).get("mode", "remind")
    return m if m in MODES else "remind"


def own_mode(sid: str) -> str:
    """The session's own mode ("" — none set: the config default applies)."""
    try:
        with open(os.path.join(_dir(False), sid + ".mode"), encoding="utf-8") as f:
            m = f.read().strip()
        return m if m in MODES else ""
    except OSError:
        return ""


def set_mode(sid: str, mode: str) -> None:
    p = os.path.join(_dir(), sid + ".mode")
    if mode == "default":
        try:
            os.unlink(p)
        except OSError:
            pass
        return
    with open(p, "w", encoding="utf-8") as f:
        f.write(mode)


def _log(sid: str, length: int, why: Optional[str], mode: str) -> None:
    try:
        with open(os.path.join(_dir(), "log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": state.now(), "session": sid, "len": length, "rule": why or "", "mode": mode}) + "\n")
    except OSError:
        pass


def log_rows() -> List[dict]:
    out = []
    try:
        with open(os.path.join(_dir(False), "log.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def stats_line(since: float) -> str:
    rows = [r for r in log_rows() if r.get("t", 0) >= since]
    if not rows:
        return ""
    fired = sum(1 for r in rows if r.get("rule"))
    return "reply shape: %d of %d answers a wall of text (%.1f per 100)" % (fired, len(rows), 100.0 * fired / len(rows))


def check(cfg: dict, data: dict, text: str) -> Optional[str]:
    """The reason to block the stop, or None. In `remind` it only marks the session."""
    sid = data.get("session_id") or ""
    mode = mode_of(cfg, sid)
    if mode == "off" or not text or data.get("stop_hook_active") or ask_guard._no_person(data):
        return None
    why = rule(text, cfg.get("reply_shape") or {})
    _log(sid, len(text), why, mode)
    if not why:
        return None
    if mode == "block":
        return REASON
    with open(os.path.join(_dir(), sid + ".mark"), "w", encoding="utf-8") as f:
        f.write(why)
    return None


def reminder(data: dict) -> str:
    """The one line for the next prompt after a wall in `remind`; the mark is spent."""
    p = os.path.join(_dir(False), (data.get("session_id") or "") + ".mark")
    if not os.path.exists(p):
        return ""
    try:
        os.unlink(p)
    except OSError:
        pass
    return REMINDER
