---
name: self-compact
description: Compact this session's context by itself, without a manual /compact — move the state into files (/pre-compact), file a request, and "/compact <pointers-only focus>" is typed into this session's own zellij or tmux pane after the turn ends, followed by /wake-up. The session id, alarms and background tasks survive (unlike /clear). Use on "/self-compact", "compact yourself", or when the context budget hook asks for it.
---

# /self-compact — compact yourself

Why not `/clear` and not a bare `/compact`: `/clear` gives the session a new id (alarms, background tasks and its address
are lost), and the summary of a bare `/compact` is whatever the model decides. Here the important part goes into files
first, and the summary is pointers only.

`aisess` below is this plugin's CLI (its `bin/` is on `PATH` while the plugin is enabled).

## Steps

1. **Rewrite the work home's `context.md` in place** (`aisess home show` names it): decisions of the person with quotes,
   the next step, what we do not do and why, state outside git, alarms and background tasks. A request with a
   `context.md` older than 15 minutes is refused with code 4. Then run **`/pre-compact` in full**. Alarms and background
   tasks survive `/compact`, but list them in the home anyway (they survive compaction, not a restart).
2. **Focus** — one line, up to ~1500 characters, pointers not a retelling: the home path, open branches / PRs with their
   ids, alarms, promises to sessions, decisions of the person with dates, what waits for the person. End with the
   sentence "Do not retell command outputs, diffs and logs — they are in files." No secrets, no values from `.env`.
3. **Request:** `aisess compact request "<focus>"`
   - code 0 — after this turn ends the Stop hook types `/compact <focus>` into this pane (about 3 s later), and 2 s
     after it `/wake-up` (queued, runs after the compaction). Without the wake-up: `aisess compact request --no-wake "<focus>"`.
   - code 4 — `context.md` is not fresh: rewrite it and repeat.
   - code 3 — nothing can type here (plain terminal, the session has no name, the pane is ambiguous): show the person the
     printed `/compact …` line and ask them to paste it. In zellij and tmux this is automatic; a background session is
     compacted by stop + resume.
4. **End the turn at once**, with one line: "State saved (<where>); /compact and /wake-up will come by themselves —
   starting nothing." After the request — no tool calls and no new work: the turn must end, otherwise the typing lands
   in a busy session (it then waits for an empty input line and gives up after a while).
5. After the compaction `/wake-up` comes by itself (with `--no-wake` — call it yourself): read the home and check the
   summary against the files; where they disagree, trust the files.

A message from another session in those seconds starts a new turn — `/compact` then waits for an empty input line.
Log of the typing: `aisess` state dir, `compact.log`.
