# Tasks: playbook-autorun

Code starts only after the maintainer's «да» on this proposal and design and the answers to the open questions.

- [ ] 1.1 Tests that fail on the current code: the `autorun:` block parses; `check` refuses an unbounded value, a bad limit, an
  unknown `by:`; `/playbook agree concept <name>` writes the standing agreement (a command cannot); an edit of the concept, an
  include or a script beside it withdraws it; a run by a listed bot within bounds is agreed with `via: autorun` and starts; a
  value out of bounds / a non-listed caller / the limit reached / no standing agreement → draft with the reason; two runs at
  once cannot both pass a limit of one; a person's step inside an autorun run still waits; the notice; show/ls wording.
- [ ] 2.1 `plan_format` / `plan_blocks`: parse and check the `autorun:` block.
- [ ] 2.2 `plan_source`: the concept digest (concept, includes, concept-file entries).
- [ ] 2.3 `plan.py` / `plan_store`: the standing agreement (store, prompt hook, `show concept`, `concepts`), the autorun path
  in `new` under the lock, the limit window, show/ls/agreement line.
- [ ] 2.4 `plan_handover`: the notice to the person.
- [ ] 3.1 Mutations; skill `playbook`; `docs/decisions.md`; one paragraph in `openspec/changes/playbook-mattermost`.
