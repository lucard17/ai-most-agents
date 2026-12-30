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
        "guard_dir": "",             # project-relative folder of named work homes (e.g. "temp"); empty — the home guard is off
        "guard_passport": "CLAUDE.md",  # passport file of a home (what · why · status · where secrets · pointers)
        "guard_fresh_days": 45,      # a home touched within this many days is listed as living at session start
        "guard_max_listed": 12,      # at most this many living homes are listed
    },
    "extra_steps": {
        "pre-compact": ".claude/sessions/pre-compact.md",
        "wake-up": ".claude/sessions/wake-up.md",
        "sleep": ".claude/sessions/sleep.md",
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
        "codex_compact_timeout": 600,     # a Codex role: seconds to wait for the `compacted` event
        "opencode_compact_timeout": 600,  # an OpenCode role: seconds to wait for compactionCount to grow (docs/opencode.md)
        "opencode_wait_timeout": 120,     # an OpenCode role: seconds to wait for the session to be idle before compacting
    },
    "terminal": {
        "adapter": "",
        "chunk": 64,
        "chunk_pause": 0.03,
        "launcher_patterns": [],
    },
    "link": {
        "open": ["xdg-open"],   # a click on an http(s) link in the panel runs this with the URL appended (xdg-open goes to the system https handler, e.g. browser-router)
    },
    "tab": {
        "launch": ["claude", "--agent", "{role}", "-n", "{name}"],
        "agent_dirs": ["~/.claude/agents", "{project}/.claude/agents"],
        "sessions": [],
        "default_session": "agents",
        "verify_timeout": 40,
        "bg_args": ["--dangerously-skip-permissions"],
        "block_bg": True,     # an interactive tab gets CLAUDE_CODE_DISABLE_AGENT_VIEW=1: no `/background` inside it
        "bg_allowed": [],     # name globs of sessions that may still be sent to the background by hand
    },
    "agent": {
        "dirs": ["~/.config/ai-most-agents/agents"],  # folders of agents: <dir>/<name>/agent.json (docs/agent.md); first wins
        "reconcile": "report",     # report | apply: the `desired` step of the pass only lists what it would raise, or raises
        "reconcile_max": 2,        # at most this many raises per pass
        "reconcile_backoff": 1800, # seconds before a raise that failed is tried again
        "report_stale_days": 14,   # a report.md whose `Updated:` is older than this many days is shown as stale
    },
    "fallback": {
        "mode": "apply",        # report | apply: the pass's `fallback` step only logs what it would do, or moves the session
        "chain": [],            # provider aliases a session moves along when its agent's manifest has no `fallback`; empty = nothing moves
        "errors": 2,            # failed turns of one session (of `classes`) within `window` that move it
        "window": 600,          # seconds
        "classes": ["rate_limit", "overloaded", "server_error", "connection", "billing"],
        "headroom_pct": 90,     # a chain provider is taken only while every limit window of it is below this percent
        "move_pct": 95,         # the session's own subscription this full moves it BEFORE a failure
        "back_pct": 80,         # back to the own subscription once it is below this percent ...
        "quiet": 1800,          # ... and the session saw no failure and no move for this many seconds
        "daily_usd": 5,         # most USD a money-based (API) provider may spend per 24 hours before the session no longer moves there
        "max_moves": 2,         # at most this many moves per pass
        "backoff": 1800,        # seconds a session whose move failed is left alone
    },
    "rebalance": {
        "mode": "report",       # off | report | apply: report only says what it would move, apply moves the sessions
        "pools": {},            # interchangeable providers by pool name, e.g. {"go": ["go-a", "go-b", "go-c", "go-tess"]}; {} = nothing moves
        "spill": {},            # providers outside a pool taken as last targets, e.g. {"go": ["minimax"]}
        "used_max": 85,         # a subscription whose window is this full is hot
        "pace_max": 1.0,        # ... or whose projection to its reset (used x period / elapsed) is this many full windows
        "target_used": 70,      # a cold target: every window below this percent ...
        "target_pace": 0.8,     # ... and the projection below this many full windows
        "fit_pct": 85,          # the session's context must fit in this share of the target's context window
        "max_moves": 1,         # at most this many moves per pass
        "cooldown_h": 12,       # a session is not moved again for this many hours after a rebalance move
        "window_days": 7,       # days of the usage database for the burn of a session on its provider
        "skip": [],             # session names never moved
        "notify_role": "",      # role whose inbox gets the moves; empty = limits.notify_role
    },
    "proxy_failover": {
        "enabled": False,        # base_url of the listed providers points at the local proxy (aia proxy serve)
        "providers": [],         # provider names whose launcher goes through the proxy, e.g. ["go-a", "go-b", "go-c", "go-tess"]
        "listen": "127.0.0.1:8788",
        "fallback": "deepseek",  # provider alias the requests go to while the primary fails
        "errors": 3,             # primary failures within `window` seconds that open the circuit
        "window": 180,           # seconds
        "cool": 300,             # seconds the circuit stays open before one probe of the primary
        "daily_usd": 5,          # most USD the fallback may spend per UTC day before the failover pauses
        "map": {"deepseek-v4.1-flash": "deepseek-flash", "deepseek-v4-flash": "deepseek-flash"},
        "timeout": 600,          # seconds one upstream socket read or write may wait
    },
    "idle": {
        "pct": 70,
        "lead": 600,
        # token threshold outside the cache window: a share of the session's window (50 % — the old 100000 on a 200000
        # window); `compact_tokens` is an explicit absolute threshold instead (0 turns the token trigger off)
        "compact_pct": 50,
        "compact_tokens": None,
        "min_growth": 50000,
    },
    "sleep": {
        "window": "03:00-05:00",  # local time; may cross midnight; a timer runs `aia sleep once` every few minutes
    },
    "tasks": {
        # sessions whose open obligations (ai-plan stages of the agent, hanging rows, control dates of the home) are
        # watched by the dispatcher's `tasks` step: name -> {"plan": "<aiplan plan>", "agent": "<agent name>",
        # "env_file": "<aiplan env file>"} (agent defaults to the name, env_file to ~/.config/aiplan/env; docs/tasks.md)
        "sessions": {},
        "timeout": 15,  # seconds one aiplan request may take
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
    "pi": {
        "wake_list": "~/.config/aimost/wake.list",  # roles on pi: entries with adapter = "pi" (`--cwd <dir>`, `--provider <alias>`, `--model <id>`, `--home <dir>`, `--prompt-file <file>`, flags)
        "command": "",  # the pinned binary (empty: <prefix>/node_modules/.bin/pi); env AIA_PI_BIN overrides
        "prefix": "",  # `npm install --prefix` dir of the pinned pi (empty: ~/.local/share/ai-most-agents/pi)
        "home": "",  # pi's own agent dir (PI_CODING_AGENT_DIR: settings, models.json, sessions); empty: ~/.local/share/ai-most-agents/pi-home
        "poll": 3,  # seconds between the supervisor's looks at the role's inbox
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
    "ask_answer": {
        "enabled": True,      # an answer given in chat or a panel is typed into the open question dialog
        "poll": 3,            # seconds between reads of the question's record
        "tries": 5,           # attempts while the screen is not that dialog
        "max_hours": 24,      # the watcher of one dialog ends after this
        "dispatch": False,    # `aia dispatch once` also runs `aia ask once` (sessions without the hook)
    },
    "transcript": {
        "archive_db": "",       # the cold archive database ("" = {data}/transcript-archive.db)
        "archive_over_mb": 16,  # up/restart/close/tab open archive the prefix before the last compact_boundary when it is at least this big; 0 — off
    },
    "reply_shape": {
        "mode": "remind",
        "short": 600,
        "paragraph_chars": 900,
        "paragraph_lines": 6,
        "code_share": 0.5,
    },
    "self_check": {
        "mode": "block",       # off | remind | block: the Stop check on a turn that reports a wait (docs/self-check.md)
        "every_tools": 12,     # PostToolUse: one self-check nudge after this many tool calls of one turn (0 — off)
        "every_minutes": 10,   # PostToolUse: ... or after this many minutes of one turn (0 — off)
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


# ---------------------------------------------------------------------------------------------------------------------
# Schema: one line per leaf of DEFAULTS — `path: (type, doc)`. Types: int, num (int or float), bool, str, list, dict;
# a trailing `?` also allows null. A `dict` entry is an open object (its children are not listed); a section (`compact`)
# is not listed itself. tests/test_config.py checks that SCHEMA and DEFAULTS describe the same paths.
SCHEMA = {
    "home.pin": ("str", "where a session's home pin lives; {data} and {session_id} are expanded"),
    "home.guard_dir": ("str", "project-relative folder of named work homes for the home guard hook (e.g. temp); empty = off"),
    "home.guard_passport": ("str", "passport file of a work home (what, why, status, pointers to canon)"),
    "home.guard_fresh_days": ("int", "days without a write after which a home is no longer listed as living"),
    "home.guard_max_listed": ("int", "at most this many living homes listed at session start"),
    "extra_steps.pre-compact": ("str", "project file of extra /pre-compact steps"),
    "extra_steps.wake-up": ("str", "project file of extra /wake-up steps"),
    "extra_steps.sleep": ("str", "project file of extra /sleep steps"),
    "compact.context_max_age": ("int", "seconds a context.md may be old before the wake-up warns"),
    "compact.ttl": ("int", "seconds a compact request lives"),
    "compact.busy_ttl": ("int", "seconds a `.busy` request is retried by the idle pass"),
    "compact.delay": ("num", "seconds to wait before typing /compact"),
    "compact.wake_delay": ("num", "seconds between the compact and the /wake-up"),
    "compact.busy_tries": ("int", "attempts to type while the pane is busy"),
    "compact.busy_pause": ("num", "seconds between those attempts"),
    "compact.bg_idle_timeout": ("int", "seconds a background compact waits for the session to go idle"),
    "compact.bg_compact_timeout": ("int", "seconds a background compact waits for the compaction"),
    "compact.poll": ("num", "seconds between polls while waiting for a session state"),
    "compact.action": ("str", "compact | clear: what the scheduled reset types"),
    "compact.clear_timeout": ("int", "seconds to wait for the new session id after /clear"),
    "compact.codex_compact_timeout": ("int", "Codex role: seconds to wait for the compacted event"),
    "compact.opencode_compact_timeout": ("int", "OpenCode role: seconds to wait for the compaction"),
    "compact.opencode_wait_timeout": ("int", "OpenCode role: seconds to wait for idle before compacting"),
    "terminal.adapter": ("str", "terminal adapter name ('' = detect)"),
    "terminal.chunk": ("int", "characters typed per chunk"),
    "terminal.chunk_pause": ("num", "seconds between chunks"),
    "terminal.launcher_patterns": ("list", "command-line patterns that mark a pane as a Claude launcher"),
    "link.open": ("list", "command that opens an http(s) link clicked in the panel (the URL is appended); xdg-open hands it to the system https handler"),
    "tab.launch": ("list", "argv template of a new session tab"),
    "tab.agent_dirs": ("list", "folders searched for role definitions"),
    "tab.sessions": ("list", "tmux sessions the tabs live in"),
    "tab.default_session": ("str", "tmux session used when none is named"),
    "tab.verify_timeout": ("int", "seconds to wait for a new tab's session to appear"),
    "tab.bg_args": ("list", "extra claude arguments for a background session"),
    "tab.block_bg": ("bool", "an interactive tab refuses /background (CLAUDE_CODE_DISABLE_AGENT_VIEW=1 in its environment)"),
    "tab.bg_allowed": ("list", "name globs of sessions whose tab keeps /background"),
    "agent.dirs": ("list", "folders of agents (<dir>/<name>/agent.json); the first one holding the name wins"),
    "agent.reconcile": ("str", "report | apply: the pass's `desired` step lists what it would raise, or raises (docs/agent.md)"),
    "agent.reconcile_max": ("int", "most raises of agents per pass"),
    "agent.reconcile_backoff": ("int", "seconds before an agent whose raise failed is raised again"),
    "agent.report_stale_days": ("int", "days after which an agent's report.md (`Updated:` line) is shown as stale"),
    "idle.pct": ("num", "cache-window trigger: % of the window the context must reach"),
    "idle.lead": ("int", "seconds before the 1h cache expires to compact"),
    "idle.compact_pct": ("num", "token trigger as % of the session window"),
    "idle.compact_tokens": ("int?", "explicit absolute token threshold (0 = off; null = use compact_pct)"),
    "idle.min_growth": ("int", "tokens the context must grow before another idle compaction"),
    "sleep.window": ("str", "nightly sleep window, local HH:MM-HH:MM"),
    "tasks.sessions": ("dict", "switched-on sessions of the `tasks` step: name -> {plan, agent, env_file}"),
    "tasks.timeout": ("int", "seconds one aiplan request may take"),
    "restart.exit_timeout": ("int", "seconds to wait for a session to exit"),
    "restart.up_timeout": ("int", "seconds to wait for a session to come back"),
    "restart.watch": ("list", "extra paths watched for a restart"),
    "restart.wrapper_adds": ("list", "extra arguments a wrapper adds to claude"),
    "restart.fresh_env": ("bool", "restart with a fresh environment"),
    "restart.env_from_pane": ("list", "variables copied from the old pane"),
    "restart.env_drop": ("list", "variables dropped on restart"),
    "deepseek": ("dict", "key source of the balance check: key_file + key_var, or key_env"),
    "limits.max_age": ("int", "seconds a cached `aia limits` result is served"),
    "limits.alert_after": ("int", "failed polls in a row before Attention shows a subscription"),
    "limits.history_days": ("int", "days of snapshots kept in limits-history.jsonl"),
    "limits.notify_role": ("str", "role whose inbox gets limit events ('' = none)"),
    "limits.notify_pct": ("list", "used_percent thresholds that notify"),
    "limits.notify_reset": ("bool", "notify when an alerted window resets"),
    "limits.notify_cooldown": ("int", "seconds before the same role's limit stop is reported again"),
    "agents": ("dict", "per-agent overrides: {name: {provider: {...}}}"),
    "providers": ("dict", "alias -> launcher program"),
    "mcode.wake_list": ("str", "wake-list file of MiniMax Code roles"),
    "codex.wake_list": ("str", "wake-list file of Codex roles"),
    "codex.sessions_map": ("str", "role -> Codex session id map"),
    "codex.sessions_root": ("str", "folder of Codex rollouts"),
    "opencode.wake_list": ("str", "wake-list file of OpenCode roles"),
    "opencode.sessions_map": ("str", "role -> session id map ('' = state default)"),
    "opencode.service_json": ("str", "V2 service discovery file ('' = state default)"),
    "opencode.db": ("str", "V2 SQLite database ('' = data default)"),
    "opencode.command": ("str", "the V2 binary"),
    "pi.wake_list": ("str", "wake-list file of pi roles"),
    "pi.command": ("str", "the pinned pi binary ('' = <prefix>/node_modules/.bin/pi)"),
    "pi.prefix": ("str", "npm prefix of the pinned pi install ('' = data default)"),
    "pi.home": ("str", "pi's own agent dir, PI_CODING_AGENT_DIR ('' = data default)"),
    "pi.poll": ("int", "seconds between the pi supervisor's looks at the inbox"),
    "protected_launcher_prefixes": ("list", "PATH name prefixes of account wrappers (identities)"),
    "identities": ("list", "more identity wrapper names"),
    "close.exit_timeout": ("int", "seconds `aia close` waits for the exit"),
    "close.wrapper_markers": ("list", "command-line substrings of wrappers closed with claude"),
    "ask_guard.enabled": ("bool", "block a turn that ends with an unasked question"),
    "ask_answer.enabled": ("bool", "type an answer given in chat into the open question dialog"),
    "ask_answer.poll": ("num", "seconds between reads of the question's record"),
    "ask_answer.tries": ("int", "attempts while the screen is not that dialog"),
    "ask_answer.max_hours": ("num", "hours after which the watcher of a dialog ends"),
    "ask_answer.dispatch": ("bool", "the dispatcher pass also types answers into the dialogs of sessions without the hook"),
    "transcript.archive_db": ("str", "cold archive database ('' = {data}/transcript-archive.db)"),
    "fallback.mode": ("str", "report | apply: the pass's `fallback` step logs what it would do, or moves the session (docs/fallback.md)"),
    "fallback.chain": ("list", "provider aliases a session moves along when its agent's manifest has no `fallback`"),
    "fallback.errors": ("int", "failed turns of one session within `window` that move it to the next provider"),
    "fallback.window": ("int", "seconds the failed turns are counted in"),
    "fallback.classes": ("list", "failure classes that count: rate_limit overloaded server_error connection billing"),
    "fallback.headroom_pct": ("num", "a chain provider is taken only while every limit window of it is below this percent"),
    "fallback.move_pct": ("num", "the session's own subscription this full moves it before a failure"),
    "fallback.back_pct": ("num", "the own subscription below this percent lets the session come back"),
    "fallback.quiet": ("int", "seconds without a failure (and since the move) before the session goes back"),
    "fallback.daily_usd": ("num", "most USD a money-based provider may spend per 24 hours before sessions stop moving there"),
    "fallback.max_moves": ("int", "most moves per pass"),
    "fallback.backoff": ("int", "seconds a session whose move failed is left alone"),
    "rebalance.mode": ("str", "off | report | apply: the rebalance process says what it would move, or moves the sessions (docs/rebalance.md)"),
    "rebalance.pools": ("dict", "interchangeable providers by pool name: {\"go\": [\"go-a\", \"go-b\", ...]}"),
    "rebalance.spill": ("dict", "providers outside a pool taken as last targets, e.g. {\"go\": [\"minimax\"]}"),
    "rebalance.used_max": ("num", "a subscription whose window is this full is hot"),
    "rebalance.pace_max": ("num", "a subscription whose projection to the reset is this many full windows is hot"),
    "rebalance.target_used": ("num", "a cold target: every window below this percent"),
    "rebalance.target_pace": ("num", "a cold target: the projection below this many full windows"),
    "rebalance.fit_pct": ("num", "the session's context must fit in this share of the target's context window"),
    "rebalance.max_moves": ("int", "at most this many moves per pass"),
    "rebalance.cooldown_h": ("int", "hours after a move in which the session is not moved again"),
    "rebalance.window_days": ("int", "days of the usage database used for the burn of a session on its provider"),
    "rebalance.skip": ("list", "session names never moved by rebalance"),
    "rebalance.notify_role": ("str", "role whose inbox gets the moves; empty = limits.notify_role"),
    "proxy_failover.enabled": ("bool", "base_url of the listed providers goes through the local failover proxy (docs/proxy-failover.md)"),
    "proxy_failover.providers": ("list", "provider names whose launcher uses the failover proxy"),
    "proxy_failover.listen": ("str", "address the failover proxy listens on (127.0.0.1:8788)"),
    "proxy_failover.fallback": ("str", "provider alias requests go to while the primary fails"),
    "proxy_failover.errors": ("int", "primary failures within `window` seconds that open the circuit"),
    "proxy_failover.window": ("int", "seconds the primary failures are counted in"),
    "proxy_failover.cool": ("int", "seconds the circuit stays open before one probe of the primary"),
    "proxy_failover.daily_usd": ("num", "most USD the fallback may spend per UTC day before the failover pauses"),
    "proxy_failover.map": ("dict", "fallback model name by the primary's model name"),
    "proxy_failover.timeout": ("int", "seconds one upstream socket read or write may wait"),
    "transcript.archive_over_mb": ("num", "archive a transcript prefix at this size (0 = off)"),
    "reply_shape.mode": ("str", "off | remind | block"),
    "reply_shape.short": ("int", "characters of a short reply"),
    "reply_shape.paragraph_chars": ("int", "longest paragraph, characters"),
    "reply_shape.paragraph_lines": ("int", "longest paragraph, lines"),
    "reply_shape.code_share": ("num", "largest share of code in a reply"),
    "self_check.mode": ("str", "off | remind | block: a turn that reports a wait is marked or sent back (docs/self-check.md)"),
    "self_check.every_tools": ("int", "PostToolUse self-check nudge after this many tool calls of one turn (0 - off)"),
    "self_check.every_minutes": ("num", "PostToolUse self-check nudge after this many minutes of one turn (0 - off)"),
    "session_config.pin_handled_by": ("str", "who handles the /session-config pin"),
    "usage.days": ("int", "days of transcripts read"),
    "usage.tz": ("str", "zone of the hour/weekday map ('' = this machine's)"),
    "usage.mcode_journal": ("str", "JSONL journal of MiniMax Code spend ('' = not read)"),
    "usage.mcode_provider": ("str", "subscription alias of mcode spend"),
    "usage.codex_provider": ("str", "subscription alias of Codex spend"),
    "usage.opencode_provider": ("str", "subscription alias of OpenCode spend"),
    "usage.model_providers": ("dict", "{model-name prefix: subscription alias}"),
    "usage.hosts": ("list", "extra Host names the dashboard answers to"),
    "usage.weights": ("dict", "estimated token weights against the limit"),
    "usage.prices": ("dict", "USD per 1M tokens by model prefix"),
    "usage.price_aliases": ("dict", "model prefix -> price key"),
    "usage.peak_utc": ("dict", "peak hours (UTC) and weekdays"),
    "usage.off_peak_factor": ("num", "off-peak price as a share of the peak price"),
    "context.tiers": ("list", "context thresholds (advice / require / autocompact)"),
    "context.default_tiers": ("list?", "tiers used when a role has none"),
    "context.windows": ("list", "[[model glob, tokens]]: the window by model"),
}

# "int" takes a float too: seconds and pauses are written as 0.5 (tests) or 1.5 (a person); only bool is not a number
_TYPES = {"int": (int, float), "num": (int, float), "bool": (bool,), "str": (str,), "list": (list,), "dict": (dict,)}

# Top-level keys of the same file that belong to other tools, and the fields that mark an object as a provider object
# (provider and family objects sit at the top level next to the sections: `go`, `minimax`, `claude-ams2`, …).
EXTERNAL_KEYS = ("nodes", "playbook")
PROVIDER_FIELDS = ("preset", "oauth", "base_url", "model", "models", "subagent_model", "window", "key_file", "key_var",
                   "key_env", "proxy", "tz", "url", "cmd", "dir", "journal", "price_usd_per_1m")


def _type_ok(value, spec: str) -> bool:
    if value is None and spec.endswith("?"):
        return True
    ok = _TYPES[spec.rstrip("?")]
    if isinstance(value, bool) and bool not in ok:
        return False
    return isinstance(value, ok)


def _tname(spec: str) -> str:
    return {"int": "an integer", "num": "a number", "bool": "true/false", "str": "a string", "list": "a list",
            "dict": "an object"}[spec.rstrip("?")] + (" or null" if spec.endswith("?") else "")


def _walk(raw: dict, path: str):
    cur = raw
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return False, None
        cur = cur[part]
    return True, cur


def _drop(raw: dict, path: str) -> None:
    parts = path.split(".")
    cur = raw
    for part in parts[:-1]:
        cur = cur[part]
    del cur[parts[-1]]


def _check_layer(raw: dict, label: str, errors: list) -> dict:
    """The layer without values of the wrong type (each one adds a line to `errors`; the default stays)."""
    raw = copy.deepcopy(raw)
    for path, (spec, _doc) in SCHEMA.items():
        if spec == "dict":      # an object default is guarded by _merge
            continue
        found, value = _walk(raw, path)
        if found and not _type_ok(value, spec):
            errors.append(f"{label}: {path}: expected {_tname(spec)}, got {type(value).__name__}; the default is kept")
            _drop(raw, path)
    return raw


def _is_provider_object(name, value, aliases) -> bool:
    if name in aliases or name in EXTERNAL_KEYS:
        return True
    return isinstance(value, dict) and any(f in value for f in PROVIDER_FIELDS)


def _unknown_keys(raw: dict, label: str, aliases: set, errors: list) -> None:
    for name, value in raw.items():
        if name in DEFAULTS or name.startswith("_") or _is_provider_object(name, value, aliases):
            continue
        errors.append(f"{label}: unknown top-level key {name!r} (a typo? known: {', '.join(sorted(DEFAULTS))})")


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


def layer_paths(root: str) -> list:
    """The two config files, weakest first: user, then project."""
    return [os.path.join(config_home(), "config.json"), os.path.join(root, ".claude", "ai-most-agents.json")]


def load(root: str | None = None) -> dict:
    root = root or project_root()
    errors: list = []
    layers = [(p, _read(p, errors)) for p in layer_paths(root)]
    cfg = copy.deepcopy(DEFAULTS)
    for path, raw in layers:
        cfg = _merge(cfg, _check_layer(raw, os.path.basename(path), errors), errors)
    aliases = set(cfg.get("providers") or {}) if isinstance(cfg.get("providers"), dict) else set()
    for path, raw in layers:
        _unknown_keys(raw, os.path.basename(path), aliases, errors)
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
