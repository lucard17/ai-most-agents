---
name: session-config
description: This Codex role's settings in one command — show them, or change one (inbox mode cli|chat|auto, work home pin, idle compaction ping, context thresholds, context window, reply shape). Runs `aia session-config ...` and relays its answer. Use on "/session-config", "show this session's settings", or when asked to set the mode, pin, compact/ping, tiers, window or reply-shape of this role.
---

# /session-config on Codex — this role's settings

`aia` is on `PATH` (`~/.local/bin/aia`).

## Steps

1. **Run in a Bash call:** `aia session-config` (show) or `aia session-config <args…>` with the arguments the person
   gave after the skill name. The role comes from `AIMOST_ROLE`; the command prints one line (the same answer the
   `/session-config` hook gives in a Claude Code session).
   - no arguments — show: name (the Codex role), home, idle compaction mode and source, ping keys, inbox mode,
     context window (current rollout's effective window and any session override), context thresholds.
   - `mode cli|chat|auto` — the ai-most inbox mode of this role.
   - `pin [<dir>]` / `pin off` — the work home pinned to this session's id (default `<main copy>/.work/<role>`).
   - `compact off|remind|force|default` — idle compaction mode.
   - `ping <pct|tokens|lead|growth|period> <N>|default` — one idle threshold; `ping` alone shows all.
   - `tiers <a> <r> <c>|default` — context thresholds in % (advice <= require <= autocompact); read by
     `aia hook budget` and the idle pass.
   - `window <N>|default` — context window override in tokens; affects the next start
     (`codex.launch_argv` adds `-c model_context_window=<N>`); restart with `$ai-most-agents:self-restart` to apply.
   - `model <M>|default` — model override for the role's launch line (`-m`); affects the next start.
   - `reply-shape off|remind|block|default` — the Stop-hook answer-shape check of this session (a wall of text:
     remind marks it and the next prompt carries a line; block stops the turn once).
2. **Relay the command's answer to the person in one or two lines**; do not change settings yourself (the command
   validates and writes `{data}/codex-settings/<role>.json`; nothing else does).
3. `/rename`-based recipe errors and Claude-only fields do not apply to a Codex role; the command says so.
