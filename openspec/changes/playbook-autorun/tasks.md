# Tasks: playbook-autorun

Code starts only after the maintainer's «да» on this proposal and design and the answers to the open questions.

- [x] 1.1 Tests that fail on the current code: the `autorun:` block parses; `check` refuses an unbounded value, a bad limit, an
  unknown `by:`; `/playbook autorun <name>` writes the standing agreement (a command cannot); an edit of the concept, an
  include or a script beside it withdraws it; a run by a listed bot within bounds is agreed with `via: autorun` and starts; a
  value out of bounds / a non-listed caller / the limit reached / no standing agreement → draft with the reason; two runs at
  once cannot both pass a limit of one; a person's step inside an autorun run still waits; the notice; show/ls wording.
- [x] 1.2 Tests for the review's attacks: a value in who/for/else/after/table cell; shell metacharacters and line separators
  in a value; a README or `file:` in the run folder; two runs with different names at a limit of one; a deleted run folder;
  values.env swapped between check and record; `/playbook autorun x off`; two concepts with one name; a concept through a
  symlink; ABA revert; `approve.by` is the bot; exit codes 0/3/1.
- [x] 2.1 `plan_format` / `plan_blocks`: parse and check the `autorun:` block.
- [x] 2.2 `plan_source`: the concept digest (concept, includes, concept-file entries).
- [x] 2.3 `plan.py` / `plan_store`: the standing agreement (store, prompt hook, `show concept`, `concepts`), the autorun path
  in `new` under the lock, the limit window, show/ls/agreement line.
- [x] 2.4 `plan_handover`: the notice to the person.
- [x] 3.1 Mutations (`tools/mutations-autorun.json`); skill `playbook`; `docs/decisions.md` (D24).
- [ ] 3.2 One paragraph in `openspec/changes/playbook-mattermost` (its own worktree).
