---
name: session-config
description: This OpenCode role's settings in one command — show them, or change one (inbox mode cli|chat|auto, work home pin, idle compaction ping, context thresholds, context window, model). Runs `aia session-config ...` through the engine and relays its answer. Use on "/session-config", "show this session's settings", or when asked to set the mode, pin, compact/ping, tiers, window or model of this role.
---

# /session-config on OpenCode — this role's settings

`aia` is on `PATH` (`~/.local/bin/aia`).

## Steps

1. **Run in a Bash call:** `aia session-config` (show) or `aia session-config <args…>` with the arguments the person
   gave after the skill name. The role comes from the wake list's `--cwd` of this shell (and the session id from the
   bridge's session map); the command prints one line.
   - no arguments — show: name (the OpenCode role), home, model, idle compaction mode and source, ping keys, inbox
     mode, context window (the live `context/usage` limit and any session override), context thresholds.
   - `mode cli|chat|auto` — the ai-most inbox mode of this role.
   - `pin [<dir>]` / `pin off` — the work home pinned to this session's id (default `<main copy>/.work/<role>`).
   - `compact off|remind|force|default` — idle compaction mode.
   - `ping <pct|tokens|lead|growth|period> <N>|default` — one idle threshold; `ping` alone shows all.
   - `tiers <a> <r> <c>|default` — context thresholds in % (advice <= require <= autocompact); stored for the role
     (OpenCode has no PostToolUse hook to deliver tier advice; the idle pass still uses the window and ping).
   - `window <N>|default` — context window override in tokens for the idle trigger and the panel (the provider's
     `limit.context` stays the real model limit); restart with `aia restart run <role>` from outside to reopen.
   - `model <M>|default` — model override (`provider/model`) for the role: applied to the session through the V2 API
     at the next start (`aia up` / `aia restart run <role>`).
2. **Relay the command's answer to the person in one or two lines**; do not change settings yourself (the command
   validates and writes `{data}/opencode-settings/<role>.json`; nothing else does).
3. `/rename`-based recipe errors and Claude-only fields do not apply to an OpenCode role; the command says so.
