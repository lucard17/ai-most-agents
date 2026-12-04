# Tasks: playbook-group-actor

Code starts only after the maintainer's «да» on this proposal and design and the answers to the open questions.

- [ ] 1.1 Tests that fail on the current code: `who: a, b` parses; a step of one name digests as before (pinned digest);
  either listed performer may start; a non-listed one is refused; the second `start` is refused naming the holder;
  `done` by a non-holder is refused; `take` moves a started step, journals `from → to`, refuses the previous owner's
  later marks; `check` refuses an unknown name, a duplicate, a mix with a person.
- [ ] 2.1 `plan_format` / `plan_blocks`: parse the list; `who` stays a string for one name, a tuple/list for several.
- [ ] 2.2 `plan.py`: `_actor_check` for a list, the holder of a step, `take`, `show` / `render`.
- [ ] 2.3 `plan_handover`: announce to every performer once; the take notices.
- [ ] 3.1 Mutations (`tools/mutations-playbook.json`): list ignored, non-listed may start, second start accepted, take
  without journal, previous owner still marks, one-name digest changed.
- [ ] 3.2 Skill `playbook`, `docs/decisions.md`, README line.
