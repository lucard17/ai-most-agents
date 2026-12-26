---
name: self-restart
description: Restart this session itself — the same conversation comes back (--resume) in the same pane with a fresh environment and freshly read settings, hooks and plugins, then /wake-up. Use on "/self-restart", "restart yourself", after a change to settings, hooks, plugins or the environment that a running session does not pick up.
---

# /self-restart — restart this session, keep the conversation

A running session reads its settings, hooks, plugins and environment once, at start. `/self-restart` ends this
session's process after the current turn and starts the same conversation again in the same place: same name, role,
launch directory (the session's return recipe — `aia recipe show`), with a fresh environment; then `/wake-up` comes in
by itself. Background tasks, Monitors and alarms of this process stop — set them up again after the wake-up.

`aia` below is this plugin's CLI (its `bin/` is on `PATH` while the plugin is enabled).

1. The session needs a name (`/rename <name>`) — it is found again by it.
2. Write the state down first, as before a compaction: `/pre-compact` (the home's `context.md`), so the wake-up has
   something to read.
3. `aia restart self` (or `aia restart self --no-wake` without the wake-up). Then **end the turn** with one short line —
   the restart starts when the turn has ended (the Stop hook), never in the middle of it.
   To move onto another provider or model in the same step: `aia restart self --provider <alias> [--model <m>]` (the
   same move as `aia restart run <name> --provider …`; an unknown alias is refused at once). **Before dropping yourself
   that way, warn your upstream session** (`ai-most` or `workbench`: what you do and how to bring you back) — the
   user's rule.
4. To come back somewhere else next time (another launch directory): `aia recipe set cwd <dir>` before step 3. The role
   cannot be dropped this way: Claude Code keeps it in the transcript and `--resume` brings it back.

5. Which program brings it back: the session's own, never the role file's `launch:`. In order — the person's
   `aia recipe set <name> launcher <program>|claude`; the `AIA_LAUNCHER` variable of this process (a wrapper that wants
   returns through it exports `AIA_LAUNCHER=<its program>` before it execs claude); plain `claude` when the process has
   no `ANTHROPIC_BASE_URL`. If it has one and no `AIA_LAUNCHER`, step 3 is refused: the message names the variables (not
   their values) — ask the person which program starts this session, then `aia recipe set <name> launcher <program>`
   (`claude` = plain claude; the program must be on PATH) and repeat step 3. The same refusal comes when the process's
   environment cannot be read and the recipe does not say which program started it.

If the session is in a plain terminal (no tmux pane to type into), the restart is refused and logged; restart it
yourself: the line is `aia recipe show` → `command`.
