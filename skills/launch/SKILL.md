---
name: launch
description: Start a working session in one command — `aia up` opens the tmux tab, pins the work home, records the name in the ai-most wake list, delivers the task into the inbox and checks the wrapper (pid alive). Use on "/launch <name> …" or when the person asks to start an agent quickly.
argument-hint: "<name> [--cwd DIR] [--home DIR] [--provider P] [--model M] [--dangerously-skip-permissions] [--wake [--relaunch on|warn|off]] [--task TEXT | --task-file FILE] [--dry]"
---

# /launch — start an agent in one command

One `aia up` call does the whole start in about ten seconds; the rule that names the flags is `docs/launch-quickstart.md`.

Run (a dry preview first when something is uncertain — it changes nothing):

```
aia up <name> [--cwd DIR] [--home DIR] [--provider P] [--model M] [--dangerously-skip-permissions] \
       [--wake [--relaunch on|warn|off]] [--task TEXT | --task-file FILE] [--dry]
```

- A **role** (a role file exists): `aia up <role> …` — no `--cwd` (the role file names the directory; `--cwd` is
  refused).
- A session **without a role file**: give `--cwd DIR` for the first start; later `aia up <name>` takes the directory and
  the conversation from its recipe.
- `--wake` records the name in the ai-most wake list (`aimost wake add`; default relaunch `warn`; an existing entry is
  left alone); `--task`/`--task-file` puts the task into the session's ai-most inbox after the session is up.
- Relay the result: the wrapper line (`<name> is up, pid N, wrapper check passed` or the problem), what was added to the
  wake list and whether the task was delivered. A failed wake/task exits 1 — the tab may already be open, say so.
- Do not start a second copy: a live interactive name is refused (`already live`) — report that.
