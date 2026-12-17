"""Context thresholds per session (context spec): config `context.tiers` = [[glob, advice, require, autocompact], …],
first match wins. The launch builder (launch.py) puts them into the one `claude --settings <json>` — the caller's environment does not reach a
background session, and `--settings` is not kept across `--resume`, so every launch path passes it again."""

from __future__ import annotations

import fnmatch
import json
import os
from typing import Optional, Tuple

ENV = "AIA_CONTEXT_TIERS"


def get(cfg: dict, name: str) -> Optional[Tuple[int, int, int]]:
    if not name:
        return None
    for row in cfg.get("context", {}).get("tiers") or []:
        if not isinstance(row, (list, tuple)) or len(row) < 4:
            continue
        if fnmatch.fnmatchcase(name, str(row[0])):
            try:
                return int(row[1]), int(row[2]), int(row[3])
            except (TypeError, ValueError):
                return None
    return None


def window(cfg: dict, name: str) -> Optional[int]:
    """The fifth value of the matching row — the session's context window in tokens (None — the launcher's own)."""
    for row in cfg.get("context", {}).get("tiers") or []:
        if isinstance(row, (list, tuple)) and len(row) >= 5 and fnmatch.fnmatchcase(name or "", str(row[0])):
            try:
                n = int(row[4])
            except (TypeError, ValueError):
                return None
            return n if n > 0 else None
    return None


def provider_settings(program: str) -> dict:
    """The settings file a `claude-<provider>` launcher passes (`~/.claude/providers/<provider>.json`, or
    $AI_DELEGATE_PROVIDERS_DIR): a second `--settings` REPLACES the first, so the tiers must carry its content
    (live 2026-12-16: tiers after claude-go dropped the provider's address and model — the session ran on Anthropic)."""
    base = os.path.basename(program or "")
    if not base.startswith("claude-") or base == "claude-":
        return {}
    d = os.environ.get("AI_DELEGATE_PROVIDERS_DIR") or os.path.expanduser("~/.claude/providers")
    try:
        with open(os.path.join(d, base[len("claude-"):] + ".json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def provider_aia(program: str) -> dict:
    """Our own block for a provider — `<provider>.aia.json` next to its profile (the profile itself is passed to Claude Code
    by a wrapper, so a key of ours inside it would reach it): {} when the file is absent or unreadable."""
    base = os.path.basename(program or "")
    if not base.startswith("claude-") or base == "claude-":
        return {}
    d = os.environ.get("AI_DELEGATE_PROVIDERS_DIR") or os.path.expanduser("~/.claude/providers")
    try:
        with open(os.path.join(d, base[len("claude-"):] + ".aia.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def settings(cfg: dict, name: str, program: str = "") -> str:
    """The one `--settings` json of the launch builder (see launch.py); "" — nothing to pass."""
    from . import launch, session_settings
    return launch.build(cfg, name, program, settings=session_settings.of(name)).settings
