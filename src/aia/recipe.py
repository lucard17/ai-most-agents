"""The return recipe of a named session (restart spec: "A named session has a return recipe"): how to start the same
conversation again — name, role (`--agent`), launch directory, last session id, other launch flags. The SessionStart
hook writes it for every named session; `aia recipe set` corrects a field, and a corrected field is not overwritten by
the hook. `aia restart run` and `/self-restart` follow it; an outside restorer (after a reboot) may read it.

File: `{data}/recipes/<name>.json`, schema version 1:
  {"version": 1, "name", "session_id", "cwd", "agent" (or null), "kind" ("interactive" | "background"),
   "args" (other launch flags), "launcher" (only when not claude: the role's `launch:` program), "command" (the same as one shell line, without environment), "user_set" ([fields]),
   "updated" (ISO time)}
"""

from __future__ import annotations

import json
import os
import re
import shlex
import time
from typing import List, Optional, Tuple

from . import state

VERSION = 1
EDITABLE = ("cwd", "agent")
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def path(name: str) -> str:
    return os.path.join(state.data_dir("recipes"), name + ".json")


def read(name: str) -> Optional[dict]:
    if not NAME_OK.match(name or ""):
        return None
    try:
        with open(path(name), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def command(rec: dict) -> str:
    argv = [rec.get("launcher") or "claude"] + list(rec.get("args") or [])
    if rec.get("agent"):
        argv += ["--agent", rec["agent"]]
    argv += ["-n", rec["name"], "--resume", rec["session_id"]]
    return "cd %s && %s" % (shlex.quote(rec["cwd"]), " ".join(shlex.quote(a) for a in argv))


def _write(rec: dict) -> str:
    rec = dict(rec, version=VERSION, updated=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    rec["command"] = command(rec)
    p = path(rec["name"])
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
        f.write("\n")
    os.replace(tmp, p)
    return p


def split_launch(argv: List[str]) -> Tuple[Optional[str], Optional[str], List[str]]:
    """(agent, name, other flags) from a return command list `["claude", …, "--resume", id]`."""
    rest = list(argv[1:])
    if len(rest) >= 2 and rest[-2] == "--resume":
        rest = rest[:-2]
    agent = name = None
    out, i = [], 0
    while i < len(rest):
        a = rest[i]
        if a in ("--agent", "-n", "--name") and i + 1 < len(rest):
            if a == "--agent":
                agent = rest[i + 1]
            else:
                name = rest[i + 1]
            i += 2
            continue
        out.append(a)
        i += 1
    return agent, name, out


def record(cfg: dict, sid: str, cwd: str, pid: Optional[int], kind: str) -> str:
    """Write/refresh the recipe of the session running as `pid` (hook). Returns the file, or "" (no name, `-p`)."""
    from . import claude, procs, restart
    argv = procs.cmdline(pid) if pid else []
    if any(a in ("-p", "--print") for a in argv[1:]):
        return ""
    title = claude.session_title(sid) or ""
    launch = restart.return_command(cfg, pid, sid, title) if pid else ["claude"]
    agent, name, args = split_launch(launch)
    name = name or title
    if not name or not NAME_OK.match(name) or not sid:
        return ""
    old = read(name) or {}
    user_set = [f for f in old.get("user_set") or [] if f in EDITABLE]
    rec = {"name": name, "session_id": sid, "cwd": cwd, "agent": agent, "kind": kind, "args": args,
           "user_set": user_set}
    if launch and launch[0] != "claude":  # the role's own launcher (`launch:`), not claude itself
        rec["launcher"] = launch[0]
    for f in user_set:
        rec[f] = old.get(f)
    return _write(rec)


def set_field(name: str, field: str, value: Optional[str]) -> str:
    rec = read(name)
    if not rec:
        raise KeyError(name)
    if field not in EDITABLE:
        raise ValueError(field)
    if field == "cwd":
        value = os.path.abspath(os.path.expanduser(value or ""))
        if not os.path.isdir(value):
            raise FileNotFoundError(value)
    rec[field] = value or None
    rec["user_set"] = sorted(set(rec.get("user_set") or []) | {field})
    return _write(rec)


def remove(name: str) -> bool:
    try:
        os.unlink(path(name))
        return True
    except OSError:
        return False


def apply(rec: Optional[dict], argv: List[str], cwd: str) -> Tuple[List[str], str]:
    """The fields the session corrected (`user_set`) override what the live process says."""
    if not rec:
        return argv, cwd
    fixed = set(rec.get("user_set") or [])
    if "cwd" in fixed and rec.get("cwd"):
        cwd = rec["cwd"]
    if "agent" in fixed:
        agent, name, args = split_launch(argv)
        tail = argv[-2:] if len(argv) >= 2 and argv[-2] == "--resume" else []
        new = [argv[0] if argv else "claude"] + args
        if rec.get("agent"):
            new += ["--agent", rec["agent"]]
        if name:
            new += ["-n", name]
        argv = new + tail
    return argv, cwd
