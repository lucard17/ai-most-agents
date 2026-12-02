# Tasks

- [x] A red run first: editing a later step and re-agreeing loses all marks, editing a done step must reset only it
      (`tests/test_plan_blocks_run.py`, Run.test_an_edit_reagreed_resumes_where_it_stopped,
      Run.test_an_edit_reagreed_resets_the_edited_step).
- [x] `plan_store.step_fp(step)` — the sha256 of the step's parsed content as canonical JSON (sort_keys).
- [x] `plan.py` stamps `sfp` into every mark record: `_record` (start/done/fail/stop/rolled-back), the `decide` of a
      condition and the person's `done` from the chat. `approve` and `go` keep no sfp — they bind to the exact digest.
- [x] `fold`: a record counts under the agreement's sha or, after a re-agreement, when its `sfp` is the current
      fingerprint of its step; without `sfp` (an old journal) behaviour is as before.
- [x] Docs: `plan_store` module docstring names the `sfp` field; the spec delta below.
