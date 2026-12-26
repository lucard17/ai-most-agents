---
name: report
description: Report the status of this agent's work exactly as its own report.md describes it — read the file in the agent's folder, gather only what it lists with read-only commands, answer in the format it gives, keep a copy in the work home as report-last.md. No report.md yet — say so in one line and propose a draft. Use on "/report", "status report", "report on the work".
---

# /report — show that the purpose is being met, the way report.md says

`report.md` in the agent's folder is the place where the agent keeps **what it is for now and how its report is made**
(role = who I am; `context.md` = where I am now; `report.md` = what I am for now and how to show it). This command gathers
exactly what that file lists — no more, no less. `aia` below is this plugin's CLI (its `bin/` is on `PATH` while the
plugin is enabled).

## Steps

1. **Find the file.** `aia agent report --path` (your own agent: the name is taken from this session) prints where it is;
   `aia agent report` prints it. No file (exit 1) — go to "No report.md" below.
2. **Read it.** `## Goal now`, `## For whom`, `## Sources`, `## Show`, `Updated:`. If `aia agent show <name>` marks the report
   `[stale]`, or `## Goal now` plainly disagrees with `context.md` (`aia home show`), say so in one line at the top of the
   answer — the person decides whether the file is refreshed; do not rewrite it yourself.
3. **Gather exactly what `## Sources` lists** — run the listed commands, read the listed files. Read-only commands only. A
   source that would change the world (write, restart, deploy, post, delete, merge): do not run it, list it under
   "skipped" with the reason. A source that fails or is missing: say that, do not fill the gap from memory.
4. **Answer in the format `## Show` gives** — its sections, in its order, with its good/bad signs applied to what you
   gathered: say which sign each section shows, with the number or the line that proves it. Start with one line: the goal
   and whether it is being met. End with "skipped / not gathered" (if any) and what waits for the person.
5. **Keep a copy.** Overwrite `report-last.md` in the work home (`aia home show`; no home pinned — say so and skip the
   copy): the first lines are the date and time and the report.md `Updated:` it was made from, then the answer as given.
6. **End the turn.** Do not post to a chat, do not write anywhere except the work home's `report-last.md`.

## No report.md

Say it in one line ("no report.md for <name>"), then show a draft — do not write it:

1. `aia agent report --template` (the headings filled with the role description and the home path);
2. improve it from the role text and the home's `context.md`: a real goal, real read-only sources, the signs that fit;
3. show the draft to the person and ask. Only on their word save it: write the draft to a temp file and run
   `aia agent report --write <file>` — it writes `report.md` in the agent folder and makes one commit
   `chore(agent): <name> report (cli)`; a secret-looking text is refused.

## Never

- Never write outside the work home (`report-last.md`) and the agent's own `report.md` (only on the person's word).
- Never post to a chat, never push, merge, deploy or restart for the sake of a report.
- Secrets and values from `.env` never go into the report, the copy or the output.
