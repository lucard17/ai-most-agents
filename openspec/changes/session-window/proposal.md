# Change: one context window per session, from one place

## Why

The percent of context a session has used is tokens divided by the window. Three places compute the window, each with
its own order of sources:

- the budget hook (`hooks.budget`): `AIA_CONTEXT_WINDOW`, then `CLAUDE_CODE_MAX_CONTEXT_TOKENS` of the hook's own env;
- `idle` (`idle.usage`): config `idle.window`, then the session process's `CLAUDE_CODE_MAX_CONTEXT_TOKENS`;
- `stats` (`stats.collect`): the process's `CLAUDE_CODE_MAX_CONTEXT_TOKENS`, then config `idle.window`.

The fallback is the model name: `opus`/`fable`/`mythos` or more than 200k tokens seen — 1M, else 200k. A Sonnet session
with a 1M window therefore reads "75 %" at ~17 % until it passes 200k, and is told to compact early. The model name in the
transcript does not carry the window (`claude-sonnet-5-5` for both), and no `[1m]` mark reaches the transcript.

The workaround in use — a machine-wide `AIA_CONTEXT_WINDOW=1000000` in `~/.claude/settings.json` — makes it worse for
every session whose window is smaller: the hook reads `AIA_CONTEXT_WINDOW` before the process's own
`CLAUDE_CODE_MAX_CONTEXT_TOKENS`, so a session in a 253k slot of a local model is told 25 % at 100 %.

## What changes

- One function answers "what is this session's window, and where from": `claude.session_window(cfg, sid, pid, tokens,
  model)` → `(window, source)`. The hook, `idle` and `stats` call it; nothing else computes a window.
- Order of sources (first that answers):
  1. the session's own setting — `/session-config window <N>|default` (kept by session id, like `reply-shape`);
  2. the process's hard limit — `CLAUDE_CODE_MAX_CONTEXT_TOKENS` in its `--settings` or environ (a slot of a shared pool);
  3. a `[1m]` suffix on the model the process was started with (`--model x[1m]`, `ANTHROPIC_MODEL`) — 1M;
  4. config `context.windows` — `[[model glob, tokens], …]` matched against the transcript's model, first match wins;
  5. legacy `AIA_CONTEXT_WINDOW` and `idle.window` — read for one release with a deprecation line in `aia stats`;
  6. the model name rule as today (and more than 200k tokens seen → 1M).
- `/session-config` shows `context window: N (from <source>)`; `aia stats` gets a source column.

## Out of scope

- Changing thresholds (`tiers`) — already per session.
- Detecting the window from the API (no such field in the transcript).
- Removing the legacy variables in this change — after one release, separate change.
