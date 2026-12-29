---
name: wake-up
description: Bring the session back after compaction, a pause or a hand-over — read the work home's context.md and check it against the world (outside-git state, alarms, background tasks, inbox, git, clock), then continue. Pair to /pre-compact; /self-compact types it after compacting with the focus the session left — that text is the brief for the first moves.
---

# /wake-up — the summary is a hint, the home is the anchor, the world is the truth

Every line of the anchor is checked, not believed. `aia` below is this plugin's CLI (its `bin/` is on `PATH` while the plugin is enabled).

**The text this command was called with (if any) is your own brief** — the focus line you wrote before the compaction
(`/self-compact request` passes it on; `compact/last-focus.json` keeps the last one). Treat it as the task of the first
moves; steps 1–8 check it against the files and the world, and where it disagrees with them, the files win. A bare
`/wake-up` runs the same steps without a brief.

1. **Home: `focus.md`, then `context.md`, then `log.md`.** The home named in the summary, or the pinned one
   (`aia home show`). Read its `focus.md` first — the brief for the first moves (the owner's goal for now as the first
   line `Цель: …`, next step, what waits for the person, timers, pointers); then `context.md` in full — the state
   written before the compaction; for history and what was already done — `log.md`. File and summary disagree — trust
   the files. A wait on a rule, a window or a limit is a decision, not a status: check it against the goal
   (`docs/self-check.md`).
   No home — say so and look for the anchor the summary points to.
2. **Outside git.** Check each "hanging" line of the anchor: services (`systemctl --user status …` / `launchctl list`),
   containers (`docker ps -a`), occupied resources, files in `/tmp` (after a reboot they are gone: `uptime`). Name what changed.
3. **Alarms and background tasks.** Scheduled wake-ups against the anchor (after a restart of Claude Code they are gone —
   set them up again); background tasks — read their output; unfinished ones — name them.
   A task that still "runs" after the work it served is long done (age in hours, empty or already-read output) is
   probably a hung process — a test runner kept alive by open handles, say. Name it at once, with its age, instead of
   treating it as live work; stop it only if it is yours.
4. **Inbox.** Only if the `aimost` command exists (`command -v aimost`): read this session's inbox (`aimost inbox name`,
   then `aimost inbox unread <name> --ack`) — what arrived while the session slept. No `aimost` — skip this step silently.
5. **Git.** For each repo and worktree of the anchor: `status --short`, `log @{u}..`, how far behind `origin`.
6. **Clock.** `date`; whatever the anchor scheduled for by now — did it happen (by the world, not by memory).
7. **Tasks.** Run `aia tasks show` — the session's open obligations when it is switched on in `tasks.sessions` (silent
   otherwise): the open stages of its plan assigned to the role, the hanging rows, the control dates and the home anchor.
   Check each against the facts and bring the state up to date: `aiplan now <plan>/<stage> "<what remains>" --by D` (or
   `wait` / `mr` / `done --effect`), then `context.md` (next step, waiting for, control date) and `focus.md`. A control
   date is a line `Проверить: YYYY-MM-DD HH:MM — what` (also `Check:`): when its time comes, the dispatcher's `tasks`
   step changes the digest's signature itself and sends one «пора проверить» signal.
8. **Project extra steps.** Run `aia steps wake-up`; if it prints steps, follow them.
9. **Answer and continue.** To the person, 3–5 lines: where I stand, what changed (only what steps 2–8 found), the next
   step; then continue from the anchor's next step without asking "shall I continue?".
