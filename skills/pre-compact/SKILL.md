---
name: pre-compact
description: Move this session's state from the conversation into files BEFORE its context is compacted — also before a long pause or handing the task to another session. Use on "/pre-compact", "get ready for compact", "save state".
---

# /pre-compact — move state into files before compaction

**Compaction squashes the conversation, not files.** Whatever lives only in the conversation — "I already checked X",
"the service runs with a flag I set by hand", "this server is busy with my test", "after Y do not forget Z" — is gone
after compaction without a trace. A summary in your answer does not help: the next turn will not see it either.

The task is to **move knowledge into files**: the work home, project docs and plan, memory, commits.
Done means: *a session without a single line of this conversation can continue from the same place and will not break
anything left in an inconsistent state.*

`aia` below is this plugin's CLI (its `bin/` is on `PATH` while the plugin is enabled).

## Checklist

Top to bottom; each item by a check, not from memory.

### 1. Uncommitted and unpushed work

```bash
git -C <repo> status --porcelain     # every repo / worktree you touched
git -C <repo> log --oneline @{u}..   # unpushed commits (if there is a remote)
git worktree list                    # forgotten worktrees
```

- Commit by the repository's rules. Push only where that is the norm or you were asked to.
- A branch or worktree that is not merged — name it: what is in it and why it is not merged.

### 2. State changed OUTSIDE git — the most dangerous part

What is not in any diff. List it, and either undo it or write it down as "hanging, must be undone / remembered":

- **Services and configs on machines**: system and user services, files under `/etc`, env files, cron and timers —
  what changed, where the backup is, how to undo.
- **Remote hosts**: what changed, backup, undo.
- **Occupied resources**: test servers, locks, GPUs, long-running jobs — release, or write down why they are held.
- **Temporary files and processes**: `/tmp`, detached background processes, browsers with a debug port, test data.
- **Secrets**: only in their stores (`.env`, vaults), never in docs or output.

### 3. Memory

If the project keeps agent memory: update it BEFORE compaction — the task status in one line, the next concrete step
(files, commands), pitfalls of this session (a working command, a trap, a false alarm and its cause; refuted beliefs are
corrected, not appended next to), decisions of the person with dates, external identifiers (commits, branches, ticket ids,
addresses). Do not write a retelling of the conversation or what git, code and docs already show.

### 4. Project docs and plan

- Guides and journals reflect the **facts**: what was done, commands, undo, check. Wrong statements are corrected with a
  date, not silently removed.
- Plan or roadmap: what is closed, what is left, what is postponed by the person's decision.

### 5. Other sessions

- If the work went together with other sessions, they have been told everything they need (what changed, what we expect).
- Promises to other sessions ("I will write when…") are written down — after compaction they will not be kept otherwise.

### 6. Background tasks and alarms

Unfinished background commands, monitors, scheduled wake-ups, sub-agents — name each: what runs, what we wait for, where
the result will be. After compaction "I started it" turns into nothing.

### 7. The work home — `focus.md` → `context.md` → `log.md`

`aia home show` names the home pinned to this session (none — pin one: `aia home set <dir>`).
The home's files in order of reading: **`focus.md`** (the brief for the first moves — read first: the owner's goal
for now as the first line `Цель: …` (the self-check hook quotes it, `docs/self-check.md`), the next step (1–3 concrete
actions), what waits for the person, timers/deadlines, pointers; a wait is written as the control date
`Проверить: YYYY-MM-DD HH:MM — what`; ≤ 15 lines, **cleared and
written anew before every compaction**, no retelling), **`context.md`** (the current state, rewritten in place: where the work stands, decisions of the
person with quotes and dates, what we do NOT do and why, everything from item 2 that is still hanging, alarms and
background tasks) and **`log.md`** (the history: what was done and checked — append, never rewrite).
`/wake-up` reads `focus.md` and `context.md` first and trusts them over the summary; `aia compact request` with no
argument takes the focus from `focus.md`.

What goes into the home is sorted by class — no size limits, by importance:
- **A — the turn's entry** (`focus.md`): without it the next turn cannot start — goal now, next step, what waits for the person, deadlines;
- **B — the state** (`context.md`): what the next step needs now — rewritten in place, not accumulated; a fact that no longer bears on the next decision leaves A and B;
- **C — on demand** (`log.md`, catalogues, old reports, big inputs): kept by pointer — one line saying where it is, read by grep; never loaded whole;
- **D — not in the home**: reproducible by a command or already in the primary source — a link, or to the bin in the same session.

### 8. Project extra steps

Run `aia steps pre-compact`. If it prints steps, follow them now — they are this project's additions to the checklist.
