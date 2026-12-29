---
name: self-compact
description: Compact this session's context by itself, without a manual /compact — move the state into files (/pre-compact), file a request, and "/compact <pointers-only focus>" is typed into this session's own tmux pane after the turn ends, followed by "/wake-up <the same focus>". The session id stays the same. For a fresh conversation with no summarization cost use /self-clear instead. Use on "/self-compact", "compact yourself", or when the context budget hook asks for it.
---

# /self-compact — compact yourself

Why a compaction and not a bare `/compact`: the summary of a bare `/compact` is whatever the model decides; here the
important part goes into files first, and the summary is pointers only. `/clear` would cost no summarization tokens but
starts a new conversation with a NEW session id (the recipe and the home pin follow it, yet the thread of the
conversation itself is gone) — that path is `/self-clear` (or the scheduled reset with `ping.action=clear`).

`aia` below is this plugin's CLI (its `bin/` is on `PATH` while the plugin is enabled).

## Steps

1. **Rewrite the work home's `context.md` in place** (`aia home show` names it): decisions of the person with quotes,
   the next step, what we do not do and why, state outside git, alarms and background tasks. A request with a
   `context.md` older than 15 minutes is refused with code 4. Then run **`/pre-compact` in full**. Alarms and background
   tasks survive `/compact`, but list them in the home anyway (they survive compaction, not a restart).
2. **Focus** — clear `focus.md` in the home and write it anew on every `/self-compact` (never append to the old text;
   start from an empty file: the owner's goal for now as the first line `Цель: …` (the self-check hook quotes it), the
   next step (1–3 concrete actions), what waits for the person, timers, open
   branches / PRs with their ids, alarms, promises to sessions, decisions of the person with dates, pointers — ≤ ~1500
   characters, no retelling). This is the first file of the home: focus → context → log. End with the sentence
   "Do not retell command outputs, diffs and logs — they are in files." No secrets, no values from `.env`.
   This text is also the brief `/wake-up` will carry — if `context.md` keeps a "Wake-up: what to do in the first moves"
   block, put its essence into the focus too.
3. **Request:** `aia compact request` — with no argument it reads `<home>/focus.md` (whitespace-normalized to one line);
   an explicit `aia compact request "<focus>"` still wins.
   - code 0 — after this turn ends the Stop hook types `/compact <focus>` into this pane (about 3 s later), and 2 s
     after it `"/wake-up <focus>"` (queued, runs after the compaction). Without the wake-up: `aia compact request --no-wake`.
   - code 4 — `context.md` is not fresh: rewrite it and repeat.
   - code 3 — nothing can type here (plain terminal, the session has no name, the pane is ambiguous): show the person the
     two printed lines — `/compact <focus>` and `"/wake-up <focus>"` — and ask them to paste the first, then the second
     once the compaction is done. In tmux this is automatic; a background session is compacted by stop + resume.
4. **End the turn at once**, with one line: "State saved (<where>); /compact and /wake-up will come by themselves —
   starting nothing." After the request — no tool calls and no new work: the turn must end, otherwise the typing lands
   in a busy session (it then waits for an empty input line and gives up after a while).
5. After the compaction `"/wake-up <focus>"` comes by itself (with `--no-wake` — call it yourself): read the home and
   check the summary against the files; where they disagree, trust the files.

A message from another session in those seconds starts a new turn — `/compact` then waits for an empty input line.
Log of the typing: `aia` state dir, `compact.log`; the focus of the last request: `compact/last-focus.json` there.
