# Tasks: playbook-group-actor

Code starts only after the maintainer's «да» on this proposal and design.

- [x] 1.1 Tests that fail on the current code (or pin the old behaviour): `who: a, b` parses into `performers`, `who` stays the
  text; a one-name step has the same `step_fp` and fold as before, and a second session of the role still marks it; either
  listed performer may start; a non-listed one is refused; two `start` records in a row → the first is the holder, the second
  is refused; `done` by a non-holder is refused; `take` on started / rollback moves the step and journals `from → to` with
  `sha` / `sfp` (and still counts after a re-agreement); `take` on waiting / done / stopped / skipped, by a non-listed one or
  by the holder is refused; the previous holder's marks are refused; a Confirm step needs the go again; `check` refuses an
  unknown name, a duplicate (session + its role), an empty element, persons only, a mix with a person; `Actors:` and `render`
  accept a listed performer; `decide` by either listed performer; the watch timer restarts at a take; a dead previous holder
  is not started by the notice.
- [x] 2.1 `plan_blocks` / `plan_format`: parse the list into `performers` after substitution; the table form; `check`
  (`Actors:`, duplicates, persons).
- [x] 2.2 `plan_store.fold`: the holder (first `start` since `wait`), the `take` event, ignoring a non-holder's mark; the lock.
- [x] 2.3 `plan.py`: `_actor_check` and the guards for a list, `take`, `show` (holder), `render`, `_set_mode`, the `main` entry and
  its docstring.
- [x] 2.4 `plan_handover`: announce to the live performers once each (key includes the performer), the take notices, never
  starting a dead session for a notice, the thread's followers, the watch restart.
- [x] 3.1 Mutations (`tools/mutations-playbook.json`): list ignored; non-listed may start; the lock removed; second start
  accepted as holder; take without journal; previous holder still marks; take allowed on a done step; the Confirm go kept
  after a take; a dead holder started by the notice.
- [x] 3.2 Skill `playbook`, `docs/decisions.md`, README line.
