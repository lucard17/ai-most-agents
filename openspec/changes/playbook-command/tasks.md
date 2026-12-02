# Tasks

Red — each guard first (a test that fails on the old behavior), then the change; commit per group.

- [ ] 1. Tests first: `/playbook agree …` applied by the hook identically to `/agree …` (agreement, step ok,
      condition); `aia playbook <sub>` reaches the same dispatcher as `aia plan <sub>`; `aia plan`/`/agree`/`plan.*`
      still work and print a deprecation notice naming the new spelling; `{data}/plans` → `{data}/playbooks` one-time
      move on first touch (journals readable after); the `playbook` skill file carries the mode text and the
      `/playbook free` exit.
- [ ] 2. `cli.py` (+ `cli_*`): register the `playbook` parser as primary, keep `plan` as an alias with the notice;
      help and errors name the primary spelling.
- [ ] 3. `hooks.py` UserPromptSubmit: accept `/playbook agree …` (same parser as `/agree …`); `/agree` keeps working
      with the notice. The relay text in the `agree` skill moves into the `playbook` skill.
- [ ] 4. `plan_store.py`: the store root becomes `{data}/playbooks/` with the one-time move of `plans/`;
      `config.py`: `playbook.*` keys, `plan.*` read as fallback (playbook wins when both present).
- [ ] 5. Skills: `skills/agreed-plan` → `skills/playbook` (title, name, triggers "playbook"/"agreed plan"/
      "согласованный план"/"playbook X, step N is yours"); fold in the relay section of `skills/agree`; the mode
      section (no step-boundary asks inside the playbook, off-plan stops and asks with a button; `/playbook free`
      ends it for the conversation). Remove `skills/agree`. Every `aia plan`/`/agree` mention inside all skills and
      README/docs → the new spelling.
- [ ] 6. Mutation lists: rename `tools/mutations-plan.json` → `mutations-playbook.json`; update
      `tools/mutation-tests.json`, the nightly matrix row, `tests/test_mutation_select.py` expectations; re-pin every
      mutated string whose code changed (repo rule: after a rename run the touched lists; this diff touches tool
      files, so the smoke `mutations-ci` runs locally too).
- [ ] 7. Docs: README command surface; `docs/decisions.md` D19 (the rename and why: "goal" is taken by ai-plan,
      the agreed plan is a playbook, one command for the person); the capability rename note — at archive time
      `openspec/specs/plan/` becomes `openspec/specs/playbook/` with the delta applied.
- [ ] 8. Full suite green (415 + new); `aiw public-check`; the branch live-checked: `/playbook agree` typed into a
      real pane applies the agreement on a scratch playbook in a temp `{data}`.
