# Change: a restart keeps the provider the session runs on

## Why

A role may name its own launcher in its frontmatter (`launch: wrapper-x --agent {role} -n {name}`), a wrapper that
runs claude against another provider. `restart.return_command` uses that launcher whenever the live process has
`--agent`, without looking at how the process was really started. A role started by hand as plain `claude --agent X
--model sonnet` (subscription) came back from `/self-restart` through its launcher on another provider and model — the
person had chosen the subscription days before, and the restart silently undid it. The recipe written at SessionStart
inherits the same answer, so an outside restorer repeats it.

## What changes

1. **A restart repeats the live process.** The return command is built from the process itself: its program, its flags,
   its `--model`. The role's `launch:` is used only for a first start from nothing (`aia tab open/bg`), never for a
   return. A wrapper is repeated only when the process says it came through one: a launcher that wants returns to come
   back through it exports `AIA_LAUNCHER=<program>` before it execs claude; the return command starts with that program.
   No `AIA_LAUNCHER` and no provider variables (`ANTHROPIC_BASE_URL` unset) — plain `claude`.
2. **A process on a provider it cannot repeat is not restarted blindly.** No `AIA_LAUNCHER` but `ANTHROPIC_BASE_URL` set
   (a wrapper that does not say its name; values are secrets and are never typed into a pane): the restart refuses with
   the names of the provider variables and how to fix it (`aia recipe set launcher <program>`), instead of guessing.
3. **One warning when the role and the process disagree.** SessionStart compares the role's `launch:` program with the
   process (`AIA_LAUNCHER`, or plain claude); when they differ and the recipe has no person's choice, the session's
   context gets one line, once per session id: "role X runs on <A>, its role file says <B> — ask the person which is
   right; the answer goes to `aia recipe set launcher`".
4. **One source of truth.** The person's decision lives in the recipe (`launcher` becomes an editable field, kept in
   `user_set`); the recipe wins over the live process and over the role file on every return. The role file stays the
   default for first starts only.

## Out of scope

- Changing launchers outside this repository (they add `export AIA_LAUNCHER=…`; their owners do it).
- Choosing a provider for the person.
