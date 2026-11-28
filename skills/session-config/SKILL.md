---
name: session-config
description: This session's settings in one command — show them, or change one (inbox mode cli|chat|auto, work home pin, idle compaction). The plugin's hook has already applied it before this turn; relay its line. Use on "/session-config", "/session-config mode cli", "/session-config pin", "/session-config compact off".
argument-hint: "[mode cli|chat|auto | pin [<dir>]|off | compact off|remind|force|default]"
---

# /session-config — show or change this session's settings

The plugin's `UserPromptSubmit` hook has already done it, by this session's id (which you do not know): its result is in
this turn's context as a line starting with `⚙️ /session-config:`. **Relay that line to the person in one or two lines
and do nothing else** — do not call tools, do not change settings yourself.

No such line in the context — the hook did not run (the plugin is not enabled in this session, or the prompt was not
typed in the terminal). Say so and do nothing: the settings are kept by session id.

What the settings are:
- `mode cli|chat|auto` — with the ai-most bridge: `cli` — the inbox does not wake the session, events wait for
  `/inbox`, questions are asked in the terminal; `chat` — the inbox wakes it, questions go as buttons in the chat.
- `pin [<dir>]` — pin the work home (default `<repo>/.work/<session name>/`); `pin off` — unpin (the folder is kept).
- `compact off|remind|force|default` — idle compaction of this session (`aia idle`, or the configured tool).
