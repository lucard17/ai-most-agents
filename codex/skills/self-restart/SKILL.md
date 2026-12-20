---
name: self-restart
description: Restart this Codex session itself — the same conversation comes back (codex resume) in the same pane with a fresh environment and freshly read settings, hooks and skills, then $ai-most-agents:wake-up. Use on "/self-restart", "restart yourself", after a change to settings, hooks, plugins or the environment that a running session does not pick up.
---

# /self-restart on Codex — restart yourself

`aia` is on `PATH` (`~/.local/bin/aia`).

## Steps

1. **`aia restart self`** from a Bash call in this session (not from an outside shell: the role comes from
   `AIMOST_ROLE` and the session map). It checks the role's live tmux window and the trust of the engine's Codex hooks
   (`aia codex-hooks check`), then writes the request. Without the trust of the Stop hook `aia: self-compact` it
   refuses and names `aia restart run <role>` for the person to run from outside. Unknown arguments print the usage.
2. **End the turn at once**, with one line: "Restart requested (<role>); the same Codex session comes back and
   `$ai-most-agents:wake-up` will come by itself — starting nothing else." After the request — no tool calls and no new
   work: the turn must end, otherwise the restart cuts it.
3. The Codex `Stop` hook (`aia hook stop`, trusted in `/hooks`) fires the request after the turn: the role's tmux
   window is closed and opened again on the same mapped session (`codex resume`), then `$ai-most-agents:wake-up` is
   typed into its composer. With `--no-wake` the restart happens without that mention.
4. After the restart and the wake-up skill mention: read the work home's `context.md` first and check it against the
   world (see the `$ai-most-agents:wake-up` skill).
