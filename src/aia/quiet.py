"""Quiet window of a session that compacts itself (compact spec): `<state>/quiet/<sid>.json`.

While a self-compaction or self-clear request of a named session is being carried out, the marker (`sid`, `title`,
`at`, `action`) tells the bridge (ai-most) to hand the session no messages: the inbox hook passes without reading or
acking, the dispatcher does not wake it. The window opens in `compact.request` and closes when the typing is done.
An interactive `/compact` is an exception: the typed `/wake-up` waits in the input while the compaction runs, so the
window stays open until the session's own next start after the compaction (`SessionStart: compact`) or any other
prompt — `/compact` and `/clear` themselves keep it open. After `/clear` the marker follows the new session id
(`carry`). A marker older than TTL (an hour) is ignored by the bridge and pruned here.
"""

from __future__ import annotations

import json
import os

from . import state

TTL = 3600  # s: the same safety term the bridge keeps for a marker it reads


def _dir() -> str:
    return state.state_dir("quiet")


def _prune(now: float) -> None:
    d = _dir()
    try:
        names = os.listdir(d)
    except OSError:
        return
    for n in names:
        if not n.endswith(".json"):
            continue
        p = os.path.join(d, n)
        try:
            with open(p, encoding="utf-8") as f:
                at = float(json.load(f).get("at"))
        except (OSError, ValueError, TypeError):
            try:
                at = os.stat(p).st_mtime
            except OSError:
                continue
        if now - at > TTL:
            try:
                os.unlink(p)
            except OSError:
                pass


def open_window(sid: str, title: str, action: str = "compact") -> None:
    """Open the quiet window of session `sid` (called by the session's name `title`). Never raises: a marker only."""
    if not sid or not title or os.path.basename(sid) != sid:
        return
    try:
        now = state.now()
        _prune(now)
        path = os.path.join(_dir(), sid + ".json")
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"sid": sid, "title": title, "at": now, "action": action}, f)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


def close(sid: str = "", title: str = "") -> None:
    """Close the quiet window of a session, by its id and/or its title (the title covers a new id after `/clear`)."""
    if not sid and not title:
        return
    try:
        d = _dir()
        names = os.listdir(d)
    except OSError:
        return
    for n in names:
        if not n.endswith(".json"):
            continue
        p = os.path.join(d, n)
        if sid and n == sid + ".json":
            try:
                os.unlink(p)
            except OSError:
                pass
            continue
        if title:
            try:
                with open(p, encoding="utf-8") as f:
                    if json.load(f).get("title") != title:
                        continue
            except (OSError, ValueError):
                continue
            try:
                os.unlink(p)
            except OSError:
                pass


def carry(old: str, new: str) -> None:
    """After `/clear` the conversation's new session id takes the window over (it was opened under the old id)."""
    if not old or not new or old == new or os.path.basename(old) != old or os.path.basename(new) != new:
        return
    try:
        d = _dir()
        src, dst = os.path.join(d, old + ".json"), os.path.join(d, new + ".json")
        with open(src, encoding="utf-8") as f:
            m = json.load(f)
        m["sid"] = new
        with open(dst + ".tmp", "w", encoding="utf-8") as f:
            json.dump(m, f)
        os.replace(dst + ".tmp", dst)
        os.unlink(src)
    except (OSError, ValueError):
        pass


def is_open(sid: str) -> bool:
    """True — the session's quiet window is open (for the engine's own decisions; the bridge reads the same files)."""
    if not sid or os.path.basename(sid) != sid:
        return False
    try:
        return os.path.isfile(os.path.join(_dir(), sid + ".json"))
    except OSError:
        return False
