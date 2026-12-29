---
name: self-compact
description: Compact this mcode session's context by itself — move the state into files first (context.md rewritten in place, a focus line kept in the home), then the person types /compact and /wake-up (mcode has no Stop hook to type them). Use on "/self-compact", "compact yourself", or when the context is about to be compacted.
---

# /self-compact on mcode — state into files, then the person runs /compact

On Claude Code the plugin types `/compact <focus>` and `/wake-up <focus>` into the pane after the turn (Stop hook).
On mcode there is no such hook: a request cannot be typed by itself, so the compaction is asked from the person and
`/compact` is mcode's own built-in command. The important part still goes into files first, and the summary is
pointers only.

`aia` is on `PATH` (`~/.local/bin/aia`).

## Steps

1. **Rewrite the work home's `context.md` in place** (`aia home show` names it; `aia home set <dir>` pins one): decisions
   of the person with quotes, the next step, what we do not do and why, state outside git, alarms and background tasks.
   Run `/pre-compact` in full first.
2. **Focus** — one line, up to ~1500 characters, pointers not a retelling: the home path, open branches / PRs with their
   ids, alarms, promises to sessions, decisions of the person with dates, what waits for the person. End with the
   sentence "Do not retell command outputs, diffs and logs — they are in files." No secrets, no values from `.env`.
   Clear the home's `focus.md` and write it anew (never append to the old text; it is the first file of the home and
   outlives the conversation; its first line is the owner's goal for now, `Цель: …` — the self-check hook quotes it)
   and show it in your answer.
3. **End the turn** with one short line: "State saved (<home>); type /compact, then /wake-up — starting nothing else."
   No tool calls after it, no new work: the person presses `/compact` (mcode compacts the conversation) and then
   `/wake-up`, which loads this skill with the focus.
4. After `/compact`, `/wake-up` (skill `wake-up`): read `focus.md` first, then `context.md`; check the summary against
   the files and the world — where they disagree, trust the files.

mcode also compacts automatically when its context window fills (`contextManagement.compactionTriggerAt` in
`~/.minimax/config.yaml`): `context.md` is the anchor either way — keep it current.
