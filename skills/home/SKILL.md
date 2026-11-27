---
name: home
description: Pin a work home to this session (a folder with context.md that holds the task's state across compactions, restarts and hand-overs), or show the pinned one. Use on "/home <dir>", "/home", "pin a home", or at the start of any task longer than one sitting.
---

# /home — the work home of this session

A **work home** is one folder per task: `context.md` (the current state, rewritten in place before every compaction —
see `/pre-compact`) plus whatever else the task keeps (notes, probes, questions for the person). It is **pinned** to the
session id, so after compaction, a restart or a hand-over the session finds it without having to remember it.
Knowledge put anywhere else is not lost loudly — it is just not found by whoever looks for it later.

`aisess` below is this plugin's CLI (its `bin/` is on `PATH` while the plugin is enabled).

- With an argument (`/home <dir>`): `aisess home set <dir>` — creates the folder if needed and pins it. If the folder is
  new, create `context.md` in it at once: the task in one paragraph, what is decided, the next step.
- Without an argument: `aisess home show` — the pinned home and how old its `context.md` is; none pinned — say so and
  propose a folder name from the task.

One task — one home. Do not scatter the task's notes into per-session scratch folders; put them into the home.
Where the project pins homes its own way, the plugin is configured to read that pin (`home.pin` in
`.claude/ai-most-sessions.json`) — use the project's way of pinning then.
