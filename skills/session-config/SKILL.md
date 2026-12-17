---
name: session-config
description: This session's settings in one command — show them, or change one (inbox mode cli|chat|auto, work home pin, idle compaction ping, context thresholds, context window). The plugin's hook has already applied it before this turn; relay its line. Use on "/session-config", "/session-config mode cli", "/session-config pin", "/session-config compact off", "/session-config ping pct 60", "/session-config tiers 20 35 50", "/session-config window 1000000".
argument-hint: "[mode cli|chat|auto | pin [<dir>]|off | compact off|remind|force|default | ping <key> <N>|default | reply-shape off|remind|block|default | tiers <a> <r> <c>|default | window <N>|default]"
---

# /session-config — show or change this session's settings

The plugin's `UserPromptSubmit` hook has already done it, by this session's id (which you do not know): its result is in
this turn's context as a line starting with `⚙️ /session-config:`. **Relay that line to the person in one or two lines
and do nothing else** — do not call tools, do not change settings yourself.

No such line in the context — the hook did not run (the plugin is not enabled in this session, or the prompt was not
typed in the terminal). Say so and do nothing: the settings are kept in the session's recipe by its name.

What the settings are (per-session overrides live in the session's recipe):
- `mode cli|chat|auto` — with the ai-most bridge: `cli` — the inbox does not wake the session, events wait for
  `/inbox`, questions are asked in the terminal; `chat` — the inbox wakes it, questions go as buttons in the chat.
- `pin [<dir>]` — pin the work home (default `<repo>/.work/<session name>/`); `pin off` — unpin (the folder is kept).
- `compact off|remind|force|default` — idle compaction of this session; sets the same ping mode as `ping <mode>`.
- `ping off|remind|force|default` — the idle compaction mode of this session.
- `ping <pct|tokens|lead|growth|period> <N>|default` — one ping option of this session: `pct` 1..100, `tokens` and
  `growth` 0..10000000, `lead` and `period` 0..86400 seconds. `default` drops the override. `ping` alone shows the
  effective values with their source.
- `reply-shape off|remind|block|default` — the Stop hook's answer-shape check.
- `tiers <a> <r> <c>|default` — context thresholds of this session in percent: 1..100, rising
  (`advice <= require <= autocompact`). `default` drops the override and the role row answers.
- `window <N>|default` — this session's context window in tokens (1000 to 10000000); the percent in the budget hook,
  `aia idle` and `aia stats` is of it. `default` drops it and the next source answers: the process's
  `CLAUDE_CODE_MAX_CONTEXT_TOKENS`, a `[1m]` model, config `context.windows` (`[[model glob, tokens]]`), the legacy
  `AIA_CONTEXT_WINDOW` / `idle.window`, the model name. The plain `/session-config` shows `context window: N (from <source>)`.
