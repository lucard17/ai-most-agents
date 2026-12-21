---
name: home
description: Pin a work home to this mcode role session — a folder with context.md that holds the task's state across compactions, restarts and hand-overs (default <main copy of the repo>/.work/<role name>/), or show the pinned one. Use on "/home <dir>", "/home", "pin a home", or at the start of any task longer than one sitting.
---

# /home — the work home of this session

A **work home** is one folder per task: **`focus.md`** (what now and what next — the first file, read first: goal now,
next step, what waits for the person, timers, pointers; cleared and written anew before every compaction),
**`context.md`** (the current state, rewritten in place before every compaction — see `/pre-compact`), **`log.md`**
(history: what was done and checked), plus whatever else the task keeps (notes, probes, questions for the person) —
focus → context → log → everything else. It is **pinned** to
the session id the bridge maps for this mcode role, so after compaction, a restart or a hand-over the session finds it
without having to remember it. Knowledge put anywhere else is not lost loudly — it is just not found by whoever looks
for it later.

`aia` is on `PATH` (`~/.local/bin/aia`). In an mcode shell it knows the calling session by the role of the working
directory (the wake-list entry whose `--cwd` contains the cwd) and its mapped session id; run it from the role's
directory.

- With an argument (`/home <dir>`): `aia home set <dir>` — creates the folder if needed and pins it. If the folder is
  new, create `focus.md` and `context.md` in it at once: the focus (goal now, next step, what waits for the person) and
  the state (the task in one paragraph, what is decided).
- Without an argument: `aia home show` — the pinned home and how old its `context.md` is. None pinned — pin the
  default one: `aia home set` with no dir puts it at `<main copy of the repo>/.work/<role name>/`, in the **main copy**
  of the repo of the work (not a worktree). `.work/` keeps itself out of git (`.gitignore` = `*`).

One task — one home. Do not scatter the task's notes into per-session scratch folders; put them into the home.
