"""`report.md` of an agent — what the agent is for now and how it shows that the purpose is met (docs/agent.md "Report").

The file sits next to `agent.json` (manifest key `report`, a relative path, default `report.md`). The `/report` skill
reads it and gathers exactly what it lists. This module reads and checks the file, builds the line of `aia agent show`,
the template, and writes the file (one commit) on a person's word. Nothing here runs the listed sources."""

from __future__ import annotations

import datetime
import os
import re
from typing import List, Optional

from . import agent, state

DEFAULT_NAME = "report.md"
LAST_NAME = "report-last.md"
STALE_DAYS = 14
MAX_LINES = 60
HEADINGS = ("Goal now", "For whom", "Sources", "Show")
UPDATED = re.compile(r"^Updated:[ \t]*(\S*)[ \t]*$", re.M)


def rel_name(man: Optional[dict]) -> str:
    """The manifest's `report` (relative, inside the folder) or the default."""
    v = (man or {}).get("report")
    return v if isinstance(v, str) and v else DEFAULT_NAME


def rel_problem(value) -> Optional[str]:
    """Why a manifest `report` value cannot name the file (absolute or leaving the folder), else None."""
    if not isinstance(value, str) or not value:
        return None
    if os.path.isabs(value) or ".." in value.replace("\\", "/").split("/"):
        return "error: manifest `report` must be a relative path inside the agent folder"
    return None


def path_of(cfg: dict, name: str, man: Optional[dict] = None) -> Optional[str]:
    """Where the report of `name` is (or would be): inside the agent's folder. None without a folder."""
    fdir = agent.folder(cfg, name)
    if not fdir:
        return None
    if man is None:
        man, _p = agent.load_manifest(cfg, name)
    rel = rel_name(man)
    return os.path.join(fdir, DEFAULT_NAME if rel_problem(rel) else rel)


def stale_days(cfg: dict) -> int:
    v = (cfg.get("agent") or {}).get("report_stale_days")
    return v if isinstance(v, int) and not isinstance(v, bool) and v > 0 else STALE_DAYS


def updated_of(text: str) -> Optional[str]:
    """The `Updated: YYYY-MM-DD` date as written, None when the line is missing or the date is not a date."""
    m = UPDATED.search(text)
    if not m:
        return None
    try:
        datetime.date.fromisoformat(m.group(1))
    except ValueError:
        return None
    return m.group(1)


def sections(text: str) -> dict:
    """{heading: [non-empty lines]} of the `## ` sections."""
    out: dict = {}
    cur = None
    for line in text.splitlines():
        m = re.match(r"^##[ \t]+(.+?)[ \t]*$", line)
        if m:
            cur = m.group(1)
            out[cur] = []
        elif cur is not None and line.strip():
            out[cur].append(line)
    return out


def text_problems(text: str) -> List[str]:
    """Lines `error: ` / `warning: ` for the report text. A secret-looking value is an error (rule name only); the rest are
    warnings: a missing heading, a missing or wrong `Updated:`, a goal longer than 3 lines, more than 60 lines."""
    from . import cli_pack
    out: List[str] = []
    rule = cli_pack.scan_text(text.encode("utf-8"))
    if rule:
        out.append("error: report.md looks like it holds a secret (rule %s); keep names and commands only" % rule)
    sec = sections(text)
    for h in HEADINGS:
        if h not in sec:
            out.append("warning: report.md has no section `## %s`" % h)
    if len(sec.get("Goal now", [])) > 3:
        out.append("warning: report.md `## Goal now` is longer than 3 lines")
    if updated_of(text) is None:
        out.append("warning: report.md has no valid `Updated: YYYY-MM-DD` line")
    n = len(text.splitlines())
    if n > MAX_LINES:
        out.append("warning: report.md has %d lines (more than %d): trim it" % (n, MAX_LINES))
    return out


def _read(path: Optional[str]) -> Optional[str]:
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def problems(cfg: dict, name: str) -> List[str]:
    """What `aia agent check` adds for the report file: nothing when there is no file."""
    text = _read(path_of(cfg, name))
    return text_problems(text) if text is not None else []


def _days(updated: Optional[str], now: float) -> Optional[int]:
    if not updated:
        return None
    today = datetime.datetime.fromtimestamp(now).date()
    return (today - datetime.date.fromisoformat(updated)).days


def last_of(home_path: Optional[str], lines: int = 6) -> Optional[dict]:
    """The latest saved report (`report-last.md` in the work home): its path, mtime and first lines."""
    if not home_path:
        return None
    p = os.path.join(home_path, LAST_NAME)
    text = _read(p)
    if text is None:
        return None
    return {"path": p, "mtime": int(os.path.getmtime(p)), "head": text.splitlines()[:lines]}


def view(cfg: dict, name: str, man: Optional[dict], home_path: Optional[str], now: Optional[float] = None) -> dict:
    """The `report` block of the agent view: {path, present, updated, days, stale, stale_days, last}."""
    now = state.now() if now is None else now
    p = path_of(cfg, name, man)
    text = _read(p) if p and os.path.isfile(p) else None
    limit = stale_days(cfg)
    upd = updated_of(text) if text is not None else None
    days = _days(upd, now)
    return {"path": p, "present": text is not None, "updated": upd, "days": days,
            "stale": text is not None and (days is None or days > limit), "stale_days": limit,
            "last": last_of(home_path)}


def line(r: dict) -> str:
    """The `aia agent show` line."""
    if not r.get("present"):
        return "none"
    if r["updated"] is None:
        return "%s (no valid Updated line)  [stale]" % r["path"]
    return "%s (updated %s, %d days)%s" % (r["path"], r["updated"], r["days"],
                                          "  [stale: over %d days]" % r["stale_days"] if r["stale"] else "")


def template(cfg: dict, name: str, description: str = "", home_path: Optional[str] = None, now: Optional[float] = None) -> str:
    """A report.md draft: the headings, the role's description as the starting goal, the home for the context. No write."""
    today = datetime.datetime.fromtimestamp(state.now() if now is None else now).strftime("%Y-%m-%d")
    goal = (description or "").strip().splitlines()[0] if (description or "").strip() else "<what this agent is for now, 1-3 lines>"
    ctx = os.path.join(home_path, "context.md") if home_path else "<work home>/context.md"
    return "\n".join([
        "# Report of %s" % name, "",
        "## Goal now", goal, "",
        "## For whom", "<who reads the report and what they decide by it>", "",
        "## Sources",
        "Read-only commands and files the report gathers, one per line:",
        "- `%s` (current state of the work)" % ctx,
        "- `git status --short` in the working repository",
        "- <more: a command or a file; no command that changes the world>", "",
        "## Show",
        "Sections of the answer, each with a good and a bad sign:",
        "- Progress: good - <what shows the goal moves>; bad - <what shows it stands>",
        "- Blockers: good - none; bad - <what waits for a person>",
        "- Next: the next step and who does it", "",
        "Updated: %s" % today, ""])


def write(cfg: dict, name: str, text: str, via: str = "cli") -> dict:
    """Save `text` as the agent's report.md and make one commit `chore(agent): <name> report (<via>)` (only that file).
    Raises agent_write.Refused for a text with an error (a secret-looking value) or an agent without a folder.
    -> {path, commit, note, status, text}."""
    from . import agent_write, locks
    agent_write._check_name(name)
    fdir = agent.folder(cfg, name) or agent_write._target(cfg, name)
    if not fdir:
        raise agent_write.Refused("no agent.dirs configured")
    man, _p = agent.load_manifest(cfg, name)
    if rel_problem(rel_name(man)):
        raise agent_write.Refused(rel_problem(rel_name(man)).replace("error: ", ""))
    errs = [x for x in text_problems(text) if x.startswith("error:")]
    if errs:
        raise agent_write.Refused("\n".join(errs))
    path = os.path.join(fdir, rel_name(man))
    with agent_write._lock(name, "agent report " + name):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text if text.endswith("\n") else text + "\n")
        os.replace(tmp, path)
        st, tx = agent_write.commit([path], "chore(agent): %s report (%s)" % (name, via))
    return {"path": path, "status": st, "text": tx, "commit": tx if st == "committed" else None,
            "note": {"committed": "", "nogit": "not in a git repo: written, no commit", "nochange": "nothing to commit"}.get(st, tx)}
