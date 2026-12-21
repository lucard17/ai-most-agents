---
name: self-compact
description: Compact this Codex session's context by itself — move the state into files (/pre-compact), file a request, and bare `/compact` is typed into this session's own tmux pane after the turn ends (Codex TUI executes it from the slash-command popup), followed by the wake-up skill with the pointers-only focus. Use on "/self-compact", "compact yourself", or when the context is about to be compacted.
---

# /self-compact on Codex — compact yourself

Why not a bare `/compact`: the important part goes into files first, and the summary is pointers only. The session id
stays the same.

`aia` is on `PATH` (`~/.local/bin/aia`).

## Steps

1. **Rewrite the work home's `context.md` in place** (`aia home show` names it): decisions of the person with quotes,
   the next step, what we do not do and why, state outside git, alarms and background tasks. A request with a
   `context.md` older than 15 minutes is refused with code 4. Then run **`/pre-compact` in full**. The home's files in
   order of reading: `focus.md` (cleared and written anew at every compaction) → `context.md` → `log.md` (history).
2. **Focus** — one line, up to ~1500 characters, pointers not a retelling: the home path, open branches / PRs with their
   ids, alarms, promises to sessions, decisions of the person with dates, what waits for the person. End with the
   sentence "Do not retell command outputs, diffs and logs — they are in files." No secrets, no values from `.env`.
   Clear the home's `focus.md` and write it anew (never append to the old text; it is the first file of the home and
   outlives the conversation) and show it in your answer.
3. **Request:** `aia compact request "<focus>"`
   - code 0 — after this turn ends Codex's Stop hook (`aia hook stop`, if trusted in `/hooks`) types bare `/compact`
     into this pane and picks it from the slash-command popup (Ctrl+Enter as a key event), waits for the compaction
     event (`"type":"compacted"`) in the session rollout, and then types the wake-up skill mention
     `$ai-most-agents:wake-up <focus>`. Codex 0.174's `/compact` takes no inline focus: text after `/compact` is sent
     as an ordinary user message, so the focus travels in the wake-up mention and in `<home>/focus.md`. Without the
     wake-up: `aia compact request --no-wake "<focus>"`.
   - code 4 — `context.md` is not fresh: rewrite it and repeat the request.
   - code 3 — nothing can type here (not in tmux, the pane is ambiguous): show the person the printed lines — bare
     `/compact` (run it from the TUI's slash-command popup), then the wake-up skill (`$ai-most-agents:wake-up <focus>`,
     or `/skills` → wake-up).
4. **End the turn at once**, with one line: "State saved (<where>); /compact and wake-up will come by themselves —
   starting nothing else." After the request — no tool calls and no new work: the turn must end, otherwise the typing
   lands in a busy session.
5. After the compaction the wake-up skill comes by itself (with `--no-wake` — call it yourself): read `focus.md` first,
   then `context.md`; check the summary against the files and the world — where they disagree, trust the files.

Codex also compacts automatically when its context window fills: `context.md` is the anchor either way — keep it
current.
