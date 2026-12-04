# Design: playbook-group-actor

## Context

`who` of a step is one string in many places: the parser (`plan_format`, `plan_blocks`), `check` (known actors, the `Actors:`
modes line), the guards of `start` / `done` / `fail` (`_actor_check`: the caller's session name or role equals `who`), the
handover (`plan_handover`: announce to `who`, the thread's followers), per-actor `modes`, the condition `if` (decided by its
actor), `render`, `show`. The journal records `by` for every mark; the fold takes the last `start` as the owner. The
journal is appended with a plain `open("a")` — no lock — and `start` reads, checks and then appends.

## Decisions (proposed — the maintainer approves)

### Representation: `who` stays a string
`who` keeps the text as written (`ai-most, devops`), so the step fingerprint (`step_fp`), `show` and `render` of a step with
one name do not change at all. The list is read from the text by one function (`plan_format.performers`, split on commas **after** the loop variables and
`${VALUES}` are substituted) — there is no separate stored field; a one-name step is unchanged. `check` reads `performers` where it
reads `who` today (`Actors:`, `render`'s known-actor test, the thread's followers).

### Syntax
`who: a, b` — a comma-separated list (a pipe would clash with the table form; the table form takes the same list in its
Who column). A list comes out of the values too (`who: ${PERFORMERS}`); `Curator:` and `Actors:` take one name each, as today.
The text is part of the agreement: changing a list is an edit of the plan and withdraws the agreement like any edit.

### Who holds a step
- A step with **one name** works exactly as today (the caller's session name or role equals `who`; any session of the role
  may mark it). Nothing about owners changes for it, and it needs no `take`.
- A step with a **list**: the **holder** is the session that started it, or that took it over. `done` / `fail` / `stop` are
  accepted only from the holder (a session whose name or role is the holder's name or role as listed). `start` by another
  listed performer while the step is started is refused naming the holder.
- A condition `if` with a list: any listed performer decides, **once**: `decide` takes the same lock as `start`, and the
  fold takes the **first** `decide` of an `if` and ignores later ones (today the last wins — two simultaneous decides would flip
  the branch afterwards). A condition with a list is announced to the live performers like a step.
- `stop` of a step that is only waiting (no holder yet) may be made by any listed performer.
- Journal: `start` and `take` record `as: <the listed name that matched>` besides `by` (the session name), and the holder
  test compares against `as` — a session whose recipe is gone is still recognised. Per-actor `modes` are looked up by the
  holder's listed name.

### The race between two starts
Announcing a step to several performers makes two simultaneous `start` calls normal, so "the first start wins" has to be
true. The journal append and the check become one step under a lock (`flock` on the playbook's journal file): read, check,
append; the fold takes the **first** `start` since the step last returned to `wait` as the holder, and ignores a mark by a
non-holder that slipped in before the lock existed or by another tool. The same lock covers `take` against the holder's
`done`.

### Handing over
`aia playbook take <name> <n> --why "<…>"` by another listed performer, on a step that is **started or in rollback** (decided
04.12 — a holder that died in the middle of a dangerous action is exactly the case). Journal: `{ev: take, step, from, by, why,
sha, sfp}` (it carries the step digest like every mark, so it survives a re-agreement). After it the previous holder's marks are
refused ("step n is now <by>'s"); the new holder repeats nothing blindly: the notice to the previous holder says to stop at once,
and the new holder first checks what was already done (a step's `require` / `ensure` are the way). The watch timer restarts at
the take. A **Confirm** step needs the person's `go` again after a take (decided 04.12): the go was given for the previous
holder — checked at the holder's next mark, and `go_given` is reset by the take like by a start; for a `for … confirm` loop
the group's one go is reset too. A take of a step that is **rolling back** does not need a new go: the rollback undoes an
action the person already agreed to, and holding it for a person at night would leave the damage in place. `take` on a step that is waiting, done, stopped or skipped is refused (a waiting step is simply started).

### Announcements
A ready step is announced once **per listed performer, to the live sessions among them** (decided 04.12) — a performer with no
live session is not started for it. If none is live, the first listed performer is announced and started, as for a one-name step
today. The "already told" key includes the performer (today it is one mark per step). `start` and `take` trigger the notices
("taken by X" to the others, "handed over" to the previous holder if reachable — never starting a dead session — and to the
curator).

### check
Each listed name must be a known actor or session; refused: a duplicate (a session and its own role in one list included), an
empty element (`a,`), a list of persons only or a person among actors (a person's step is the person's own: the person's ok
is not a performer's mark).

### `show`
Prints the holder of a started step next to the list.

## Open Questions

None. Answers of the maintainer, 04.12: announce to the live sessions of the list; a Confirm step needs a new go after a
take; take is allowed on started and rollback steps.
