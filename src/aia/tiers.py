"""Context thresholds per session (context spec): config `context.tiers` = [[glob, advice, require, autocompact], …],
first match wins. Passed to a launched session as `claude --settings <json>` — the caller's environment does not reach a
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


def settings(cfg: dict, name: str, program: str = "") -> str:
    t = get(cfg, name)
    if not t:
        return ""
    env = {"CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": str(t[2]), ENV: "%d %d %d" % t}
    w = window(cfg, name)
    if w:
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(w)
    base = provider_settings(program)
    if base:
        env = dict(base.get("env") or {}, **env)
        return json.dumps(dict(base, env=env), separators=(",", ":"))
    return json.dumps({"env": env}, separators=(",", ":"))


def settings_args(cfg: dict, name: str, program: str = "") -> list:
    s = settings(cfg, name, program)
    return ["--settings", s] if s else []
