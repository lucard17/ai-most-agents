---
name: sleep
description: Nightly self-care of this session's own work home and memory without a person — clean obvious junk in the home and scratch, rewrite context.md in place, check memory against the world, record a short "Sleep <date>" summary. Only the role's own home and memory; never edits repository instructions, other sessions, git or production. Use on "/sleep", or when the night timer hands the role its sleep.
---

# /sleep — put your own home and memory in order

A short autonomous procedure a role does by itself, without asking a person: bring its work home and its memory into
order so the next wake-up starts from an exact `context.md` and without junk. This procedure is the whole job of the
turn — do not start other work (no new tasks, commits, pushes, messages to chats). One run, then end the turn.

`aia` below is this plugin's CLI (its `bin/` is on `PATH` while the plugin is enabled).

## What is yours (and what is not)

Yours:
- your work home — the folder from `aia home show`, and your `/tmp` scratch with the session id;
- your role memory — `~/.claude/agent-memory/<role>/`; project memory — `~/.claude/projects/<project path>/memory/`.

Not without a separate word from the person: other sessions' folders, repositories in git (including `CLAUDE.md` and
`AGENTS.md` — only a proposal in the summary), production, chats, branches and worktrees, bots; commits, pushes, merges,
releases. Anything you are not sure about — leave it and list it under "left in doubt".

## Steps

1. **Check the world.** `date`; `aia home show` (the home path; if none is pinned, say so and end — there is nothing to
   sleep); list what the home and the memory folders hold; `git status --short` (read only) if the home sits in a
   repository.
2. **Clean the home** — only obvious junk: temporary files and scratch, drafts and exports that `context.md` does not
   refer to, duplicates, empty folders, cancelled tasks; closed tasks by the home's own rules (for example `tasks/` →
   `done/` where the home keeps one).  Leave the doubtful alone and write it down. Sort by class — no size limits, by importance: a fact that no longer bears on the next decision leaves `focus.md` (A) and `context.md` (B); what is only occasionally needed stays by pointer (C — `log.md`, catalogues, old reports: one line where it is); what a command reproduces or the primary source already holds is not kept in the home at all (D — a link or the bin). Never keep secrets in the home (keys, tokens, passwords): a secret found there is not moved or deleted while no copy is confirmed — the owner of the store confirms the copy by comparing hashes without printing the values, and writes the verdict with a date as a line in the home's `context.md`; only then the file goes to the bin (`mv`, not `rm`). The passport keeps only a pointer line saying where the secret lives, never the value.
3. **`context.md` — rewrite it in place** (not append): the current state, the person's decisions with dates, what comes
   next; remove what is done and duplicates; keep everything alive — open questions, promises, anything hanging outside
   git.
4. **Memory** — check every record against the world: correct or delete what is wrong, merge duplicates, write down what
   is new; keep `MEMORY.md` current. Do not write a retelling of the work: the repository, code, docs and git already
   show it.
5. **Repository instructions** (`CLAUDE.md`, `AGENTS.md`, role definitions) — do not edit. If something should change,
   put one line `proposal: …` in the summary.
6. **Report.** `aia agent report --path` (no file — skip this step). If `aia agent show <name>` marks the report stale
   or its `## Goal now` contradicts the new `context.md`, put one line `proposal: refresh report.md (<why>)` in the
   summary. Do not edit `report.md` at night.
7. **Summary of the sleep** — a short block at the end of `context.md`: `## Sleep <YYYY-MM-DD HH:MM>` with what was
   removed, what was updated, what was left in doubt, proposals. A clean short home may get "checked, clean, no changes".
   Do not post to chat unless asked.
8. **End the turn.** The sleep is one procedure, not a reason to start another work.

## Project extra steps

Run `aia steps sleep`. If it prints steps, follow them now — they are this project's additions to the sleep.

Secrets and values from `.env` never go into files, docs or output.
