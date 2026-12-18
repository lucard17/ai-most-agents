---
name: self-restart
description: Restart this mcode role session so the same conversation comes back in the same window with a fresh environment and freshly read config (the mapped session id is resumed). On mcode the restart is run by the person or another session — `aia restart run <role>`. Use on "/self-restart", "restart yourself", after changing mcode config, hooks or AGENTS.md.
---

# /self-restart on mcode — the window is reopened by `aia restart run <role>`

A running session reads its settings, hooks and environment once, at start. On Claude Code the session restarts
itself after the turn (Stop hook). An mcode session cannot: `aia` has no `restart self` for it, and restarting its own
window ends this turn. The restart is run from outside — by the person or another session.

`aia` is on `PATH` (`~/.local/bin/aia`).

1. Write the state down first, as before a compaction: `/pre-compact` — rewrite the home's `context.md` in place.
2. Tell the person (short, one line): run `aia restart run <role>` (or press ⟳ on its card in the panel). `<role>` is
   the wake-list entry name — the tmux window name; `aia` takes its `--cwd`, model and the session id mapped in
   `~/.local/state/aimost/adapters/mcode-sessions.json`, takes the window down and opens `mcode --session <id> …`
   again in the same tmux session. Do **not** run it from this session's own shell — it would cut this turn.
3. End the turn. After the restart the conversation is the same; read `context.md` before acting on the summary, and
   the person (or the next wake) brings the task on with `/wake-up`.
