"""Configuration: built-in defaults <- user file <- project file (project wins).

User file:    $AIA_CONFIG_HOME/config.json, default ~/.config/ai-most-agents/config.json
Project file: <project root>/.claude/ai-most-agents.json
Project root: $CLAUDE_PROJECT_DIR, else the git top level of the current directory, else the current directory.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess

DEFAULTS = {
    "home": {
        "pin": "{data}/pins/{session_id}",
    },
    "extra_steps": {
        "pre-compact": ".claude/sessions/pre-compact.md",
        "wake-up": ".claude/sessions/wake-up.md",
    },
    "compact": {
        "context_max_age": 900,
        "ttl": 900,
        "delay": 3,
        "wake_delay": 2,
        "busy_tries": 5,
        "busy_pause": 6,
        "bg_idle_timeout": 600,
        "bg_compact_timeout": 900,
        "poll": 3,
    },
    "terminal": {
        "adapter": "",
        "chunk": 64,
        "chunk_pause": 0.03,
        "launcher_patterns": [],
    },
    "tab": {
        "launch": ["claude", "--agent", "{role}", "-n", "{name}"],
        "agent_dirs": ["~/.claude/agents", "{project}/.claude/agents"],
        "sessions": [],
        "default_session": "agents",
        "verify_timeout": 40,
        "bg_args": ["--dangerously-skip-permissions"],
    },
    "idle": {
        "pct": 70,
        "lead": 600,
        "window": 0,
        "compact_tokens": 100000,
    },
    "restart": {
        "exit_timeout": 30,
        "up_timeout": 90,
        "watch": [],
        "wrapper_adds": [],
        "fresh_env": True,
        "env_from_pane": [],
        "env_drop": [],
    },
    "playbook": {
        "people": [],
        "actors": [],
        "step_within": "4h",
        "bridge": True,
        "check_words": ["green", "merged", "deployed", "enabled", "passes", "returns", "exists", "\"ok\" from"],
    },
    "ask_guard": {
        "enabled": True,
    },
    "reply_shape": {
        "mode": "remind",
        "short": 600,
        "paragraph_chars": 900,
        "paragraph_lines": 6,
        "code_share": 0.5,
    },
    "session_config": {
        "compact_tool": "",
        "pin_handled_by": "",
    },
    "context": {
        "tiers": [],
        "default_tiers": None,
        "windows": [],  # [[model glob, tokens]] — the context window by model, first match
    },
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def project_root(cwd: str | None = None) -> str:
    env = os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return env
    cwd = cwd or os.getcwd()
    try:
        top = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                             timeout=5).stdout.strip()
        if top:
            return top
    except (OSError, subprocess.SubprocessError):
        pass
    return cwd


def config_home() -> str:
    return os.environ.get("AIA_CONFIG_HOME") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "ai-most-agents")


def _read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _fold_legacy(cfg: dict) -> None:
    """One release: the old `plan.*` keys (before the rename to playbook) are a fallback — `playbook.*` set by the
    user wins (a key still equal to the built-in default counts as unset); every old key prints a notice."""
    legacy = cfg.pop("plan", None)
    if not isinstance(legacy, dict):
        return
    import sys
    pb = cfg.setdefault("playbook", {})
    for k, v in legacy.items():
        if k not in pb or pb[k] == DEFAULTS["playbook"].get(k):
            pb[k] = v
            print("aia: config key plan.%s is deprecated — use playbook.%s" % (k, k), file=sys.stderr)
        else:
            print("aia: config key plan.%s is ignored, playbook.%s is set — remove the old one" % (k, k),
                  file=sys.stderr)


def load(root: str | None = None) -> dict:
    root = root or project_root()
    cfg = _merge(DEFAULTS, _read(os.path.join(config_home(), "config.json")))
    cfg = _merge(cfg, _read(os.path.join(root, ".claude", "ai-most-agents.json")))
    _fold_legacy(cfg)
    cfg["_root"] = root
    return cfg


def expand(path: str, root: str) -> str:
    """`~`, `{project}` and `{data}` (the plugin's durable per-user dir) expanded; relative paths are relative to the
    project root."""
    if "{data}" in path:
        from . import state
        path = path.replace("{data}", state.data_dir())
    path = os.path.expanduser(path.replace("{project}", root))
    return path if os.path.isabs(path) else os.path.join(root, path)
