---
name: home
description: Pin a work home to this session — a folder with context.md that holds the task's state across compactions, restarts and hand-overs (default <repo>/.work/<session name>/), or show the pinned one. Use on "/home <dir>", "/home", "pin a home", or at the start of any task longer than one sitting.
---

# /home — the work home of this session

A **work home** is one folder per task: **`focus.md`** (what now and what next — the first file, read first:
goal now, next step, what waits for the person, timers, pointers), **`context.md`** (the current state, rewritten in
place before every compaction — see `/pre-compact`), **`log.md`** (history: what was done and checked), plus whatever
else the task keeps (notes, probes, questions for the person) — focus → context → log → everything else. It is
**pinned** to the session id, so after compaction, a restart or a hand-over the session finds it without having to
remember it. Knowledge put anywhere else is not lost loudly — it is just not found by whoever looks for it later.

`aia` below is this plugin's CLI (its `bin/` is on `PATH` while the plugin is enabled).

- With an argument (`/home <dir>`): `aia home set <dir>` — creates the folder if needed and pins it. If the folder is
  new, create `focus.md` and `context.md` in it at once: the focus (goal now, next step, what waits for the person) and
  the state (the task in one paragraph, what is decided).
- Without an argument: `aia home show` — the pinned home and how old its `context.md` is. None pinned — pin the
  default one: `aia home set` with no dir puts it at `<repo>/.work/<session name>/`, in the **main copy** of the repo of
  the work (not a worktree). The session must have a name (`/rename`). A task across several repos — run it from the
  main repo of the work, or from the meta repo if there is no main one. `.work/` keeps itself out of git (the plugin
  writes `.work/.gitignore` = `*`).

A launcher can name the home up front: `aia tab open|bg --home <dir>` opens the new session with that home already
pinned (it appears by its SessionStart; a resumed session's own pin is never overwritten).

One task — one home. Do not scatter the task's notes into per-session scratch folders; put them into the home.
Where the project pins homes its own way, the plugin is configured to read that pin (`home.pin` in
`.claude/ai-most-agents.json`) — use the project's way of pinning then.
