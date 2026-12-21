---
name: self-clear
description: Start a fresh conversation in this session (like /clear) with the state already in the work home — rewrite context.md and focus.md, run /pre-compact, file a request with `aia clear request`; after the turn ends "/clear" is typed into this session's own tmux pane, then "/wake-up <the same focus>" once the new session id appears. The session gets a NEW id: the recipe and the home pin follow it, the old transcript stays in /resume. Use on "/self-clear", "clear yourself", "сбрось контекст", or when the scheduled reset action is clear.
---

# /self-clear — clear yourself

Why `/clear` and a new conversation instead of `/compact`: `/clear` costs no summarization tokens; everything that
matters is in the work home's files anyway, and `/wake-up` brings the fresh conversation up from them. Use
`/self-compact` when the thread of the conversation itself has to survive.

`aia` below is this plugin's CLI (its `bin/` is on `PATH` while the plugin is enabled).

## Steps

1. **Rewrite the work home's `context.md` in place** (`aia home show` names it): decisions of the person with quotes,
   the next step, what we do not do and why, state outside git, alarms and background tasks. A request with a
   `context.md` older than 15 minutes is refused with code 4. Then run **`/pre-compact` in full**.
2. **Focus** — clear `focus.md` in the home and write it anew (same rules as `/self-compact`: goal now, the next step
   (1–3 concrete actions), what waits for the person, timers, open branches / PRs with their ids, alarms, promises,
   decisions with dates, pointers — ≤ ~1500 characters, no secrets; end with the sentence "Do not retell command
   outputs, diffs and logs — they are in files.").
3. **Request:** `aia clear request` — with no argument it reads `<home>/focus.md` (whitespace-normalized to one line);
   an explicit `aia clear request "<focus>"` wins.
   - code 0 — after this turn ends the Stop hook types `/clear` into this pane; it waits for the new session id (the
     SessionStart hook re-records the recipe and moves the home pin to it), then types `/wake-up <focus>`. Without the
     wake-up: `aia clear request --no-wake`.
   - code 4 — `context.md` is not fresh: rewrite it and repeat.
   - code 3 — nothing can type here (plain terminal, no name, ambiguous pane): show the person the two printed lines —
     `/clear` and `/wake-up <focus>` — and ask them to paste the first, then the second once the screen is empty. In
     tmux this is automatic; a background session is stopped and started fresh with `/wake-up <focus>`.
4. **End the turn at once**, with one line: "State saved (<where>); /clear and /wake-up will come by themselves —
   starting nothing." After the request — no tool calls and no new work: the turn must end, otherwise the typing lands
   in a busy session.
5. After the clear `/wake-up <focus>` comes by itself (with `--no-wake` — call it yourself): read the home and check
   every anchor line against the world; the new conversation starts empty — the files are its memory.

The scheduled reset (`aia idle`) does the same without a skill when the config `compact.action` or the session's
`ping.action` is `clear` (see `docs/idle-compaction.md`).
