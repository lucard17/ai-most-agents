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
import sys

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
        "busy_ttl": 900,           # a `.busy` request is retried by the idle pass while younger than this (s)
        "delay": 3,
        "wake_delay": 2,
        "busy_tries": 5,
        "busy_pause": 6,
        "bg_idle_timeout": 600,
        "bg_compact_timeout": 900,
        "poll": 3,
        "action": "compact",      # compact | clear: /clear instead of /compact for the scheduled reset
        "clear_timeout": 60,      # seconds to wait for the new session id after /clear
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
        # token threshold outside the cache window: a share of the session's window (50 % — the old 100000 on a 200000
        # window); `compact_tokens` is an explicit absolute threshold instead (0 turns the token trigger off)
        "compact_pct": 50,
        "compact_tokens": None,
        "min_growth": 50000,
    },
    "sleep": {
        "window": "03:00-05:00",  # local time; may cross midnight; a timer runs `aia sleep once` every few minutes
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
    "deepseek": {},   # key source for the balance check, as for bin/claude-deepseek: key_file + key_var, or key_env; per agent under "agents"
    "limits": {
        "max_age": 120,       # seconds `aia limits` serves a cached result without asking the sources again
        "alert_after": 3,     # consecutive failed polls of one subscription before the panel's Attention shows it
        "history_days": 30,   # days of snapshots kept in {data}/limits-history.jsonl
        # threshold events into an ai-most inbox: `aimost inbox put <notify_role> ...` when a window crosses a percent
        # upward, when a window that had alerted resets, and (StopFailure hook) when a role stops on a limit error
        "notify_role": "",    # role to notify; empty — no events
        "notify_pct": [90, 95, 100],  # window used_percent thresholds (100 = exhausted)
        "notify_reset": True, # an event when a window that had alerted resets
        "notify_cooldown": 600,  # seconds before the same role's limit stop is reported again
        # family sources: limits.<family>.url (go, kodik, minimax, deepseek, local), limits.claude.dir,
        # limits.tesla.cmd, limits.jev.journal / price_usd_per_1m — see docs/usage-and-spend.md
    },
    "agents": {},     # {"<name>": {"deepseek": {...}}} overrides of the above for one agent (also "<preset>": minimax for claude-minimax)
    "providers": {"claude": "claude"},  # `--provider <alias>` -> launcher program; add your own wrappers in the user config
    "mcode": {
        "wake_list": "~/.config/aimost/wake.list",  # roles on MiniMax Code: the bridge's wake-list entries with adapter = "mcode" (their --cwd, --model, args)
    },
    "codex": {
        "wake_list": "~/.config/aimost/wake.list",  # roles on Codex: entries with adapter = "codex" (`-C <dir>`, `-m <model>`, flags)
        "sessions_map": "~/.local/state/aimost/adapters/codex-sessions.json",  # role -> Codex session id (written by the bridge's hook)
        "sessions_root": "~/.codex/sessions",  # rollouts: status and tokens
    },
    "opencode": {
        "wake_list": "~/.config/aimost/wake.list",  # roles on OpenCode V2: entries with adapter = "opencode" (`--cwd <dir>`, `-m provider/model`, `--agent <id>`, flags)
        "sessions_map": "",  # role -> `ses_...` (empty: <state>/adapters/opencode-sessions.json, the bridge's map)
        "service_json": "",  # V2 background service discovery (empty: <state>/opencode/service.json: url, password)
        "db": "",  # V2 SQLite database (empty: <data>/opencode/opencode.db)
        "command": "opencode2",  # the V2 binary (`opencode` on PATH is V1); env AIMOST_OPENCODE_BIN overrides
    },
    "protected_launcher_prefixes": [],  # executables on PATH with such a name prefix are identities (account wrappers); an old recipe launcher with one is read as `identity`
    "identities": [],  # more identity wrapper names (besides the PATH scan by the prefixes above)
    "close": {
        "exit_timeout": 30,
        "wrapper_markers": [],  # substrings of command lines of wrappers that `aia close` stops together with claude
    },
    "ask_guard": {
        "enabled": True,
    },
    "transcript": {
        "archive_over_mb": 16,  # up/restart/close/tab open archive the prefix before the last compact_boundary when it is at least this big; 0 — off
    },
    "reply_shape": {
        "mode": "remind",
        "short": 600,
        "paragraph_chars": 900,
        "paragraph_lines": 6,
        "code_share": 0.5,
    },
    "session_config": {
        "pin_handled_by": "",
    },
    "usage": {
        "days": 30,  # how far back transcripts are read (the page offers 7, 14 and 30)
        "tz": "",    # zone of the hour/weekday map: "" = this machine's, "UTC", "+03:00" or an IANA name (Python 3.9+)
        # mcode roles spend outside Claude transcripts: the bridge writes a JSONL journal (at, role, model, session,
        # message, fresh, cached, cache_write, out). "" — not read. `mcode_provider` — the subscription alias their
        # spend belongs to (its family comes from the provider config, as for any subscription).
        "mcode_journal": "",
        "mcode_provider": "minimax",
        # Codex roles spend in their own rollouts (`codex.sessions_root`, mapped by `codex.sessions_map`): no journal
        # needed; `codex_provider` — the subscription alias their spend belongs to.
        "codex_provider": "codex",
        # OpenCode V2 roles spend in their own database (`opencode.db`, mapped by `opencode.sessions_map`);
        # `opencode_provider` — the subscription alias their spend belongs to.
        "opencode_provider": "opencode",
        # {"<model-name prefix>": "<subscription alias>"}: the model names a subscription serves. An event of such a
        # model is attributed to that alias whatever the session's recipe says (a recipe is rewritten on a role's
        # restart and would otherwise relabel old events). Case-sensitive prefix, the longest prefix wins.
        "model_providers": {},
        # ESTIMATED weights of a token against the limit — not a bill. Defaults: public ratios, cache read 0.05 as measured
        # for the current model; change them when the provider changes its prices.
        "hosts": [],  # extra exact Host names the dashboard answers to behind a local reverse proxy (see `aia dashboard`)
        "weights": {"input": 1.0, "output": 5.0, "cache_write_1h": 2.0, "cache_write_5m": 1.25, "cache_read": 0.05},
        # Priced models (not Claude): USD per 1M tokens at the PEAK price, keyed by a model-name prefix (longest prefix wins);
        # off-peak is `off_peak_factor` of it. hit = cached prompt tokens, miss = uncached prompt tokens, out = output (with
        # thinking). A model with no price shows no money. The limit-share weights of a priced model follow its price ratio.
        "prices": {
            "deepseek-flash": {"hit": 0.006, "miss": 0.30, "out": 1.20},
            "deepseek-v4-pro": {"hit": 0.044, "miss": 1.32, "out": 3.96},
        },
        "price_aliases": {"deepseek-v4-flash": "deepseek-flash",
                          "deepseek-v4.1-flash": "deepseek-flash"},  # prefix -> the price key it is billed as
        # Peak hours, UTC: [from, to) hours on the given weekdays (0 = Monday). All other time is off-peak.
        # Public holidays of the provider are off-peak too; they are not modelled.
        "peak_utc": {"hours": [[1, 4], [6, 10]], "weekdays": [0, 1, 2, 3, 4]},
        "off_peak_factor": 0.5,
    },
    "context": {
        "tiers": [],
        "default_tiers": None,
        "windows": [],  # [[model glob, tokens]] — the context window by model, first match
    },
}


def _merge(base: dict, over: dict, errors: list | None = None, path: str = "") -> dict:
    """Override wins; but a non-dict over a dict default is a type error: the default stays, `errors` gets a line."""
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(out.get(k), dict) and not isinstance(v, dict):
            if errors is not None:
                errors.append(f"{path}{k}: expected an object, got {type(v).__name__}; the default is kept")
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v, errors, f"{path}{k}.")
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


def _read(path: str, errors: list | None = None) -> dict:
    """A missing file is {}; a JSON syntax error is {} too (hooks must work) but loud: one stderr line + `errors`."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError as e:
        msg = f"{path}: not valid JSON (line {e.lineno}, column {e.colno}): {e.msg}; the file is ignored"
        print(f"aia config: {msg}", file=sys.stderr)
        if errors is not None:
            errors.append(msg)
        return {}
    except (OSError, ValueError):
        return {}


def load(root: str | None = None) -> dict:
    root = root or project_root()
    errors: list = []
    cfg = _merge(DEFAULTS, _read(os.path.join(config_home(), "config.json"), errors), errors)
    cfg = _merge(cfg, _read(os.path.join(root, ".claude", "ai-most-agents.json"), errors), errors)
    cfg["_root"] = root
    cfg["_errors"] = errors
    return cfg


def expand(path: str, root: str) -> str:
    """`~`, `{project}` and `{data}` (the plugin's durable per-user dir) expanded; relative paths are relative to the
    project root."""
    if "{data}" in path:
        from . import state
        path = path.replace("{data}", state.data_dir())
    path = os.path.expanduser(path.replace("{project}", root))
    return path if os.path.isabs(path) else os.path.join(root, path)
