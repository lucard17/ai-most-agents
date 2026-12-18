---
name: session-config
description: What /session-config means on a MiniMax Code (mcode) role. An mcode role has no Claude session recipe — its provider/model/directory come from the bridge's wake list, the context window from mcode's own model config, the work home from `aia home`. Use on "/session-config".
---

# /session-config on mcode

There is no Claude Code session here and no recipe: `aia session set` / `/session-config` (inbox mode cli|chat|auto,
tiers, window, ping, reply-shape) describe Claude Code sessions where the plugin's hooks run. On an mcode role those
hooks are not installed — say so in one line instead of changing settings, and do not call `aia session set`.

What an mcode role has instead:

- **Role and model** — the wake-list entry (`~/.config/aimost/wake.list`, `adapter = "mcode"`, read by ai-most and
  `aia`): its `--cwd` is the role's working directory, its `--model` the model (e.g. `minimax/DeepSeek-Flash`).
  The TUI window runs `mcode --session <mapped id> --model <m> --no-ptc …`; `aia up <role>` and
  `aia restart run <role>` reopen it; `aia up <role> --model M` overrides the model for that start.
- **Context window** — the model's own in `~/.minimax/config.yaml` (and mcode's automatic compaction), not a
  per-session setting.
- **Work home** — `aia home show` / `aia home set [<dir>]`; the pin follows the session id the bridge maps for the
  role in `~/.local/state/aimost/adapters/mcode-sessions.json`.
- **Inbox** — the ai-most bridge's own hooks in `~/.minimax/hooks.json` (inbox events, guards); their mode is the
  bridge's configuration, not a session setting here.
