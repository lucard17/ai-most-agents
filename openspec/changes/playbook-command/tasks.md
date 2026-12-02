# Tasks

Red — each guard first (a test that fails on the old behavior), then the change; commit per group.

- [x] 1. Tests first: `/playbook agree …` applied by the hook identically to `/agree …` (agreement, step ok,
      condition); `aia playbook <sub>` reaches the same dispatcher as `aia plan <sub>`; `aia plan`/`/agree`/`plan.*`
      still work and print a deprecation notice naming the new spelling; `{data}/plans` → `{data}/playbooks` one-time
      move on first touch (journals readable after); the `playbook` skill file carries the mode text and the
      `/playbook free` exit.
- [x] 2. `cli.py` (+ `cli_*`): register the `playbook` parser as primary, keep `plan` as an alias with the notice;
      help and errors name the primary spelling.
- [x] 3. `hooks.py` UserPromptSubmit: accept `/playbook agree …` (same parser as `/agree …`); `/agree` keeps working
      with the notice. The relay text in the `agree` skill moves into the `playbook` skill.
- [x] 4. `plan_store.py`: the store root becomes `{data}/playbooks/` with the one-time move of `plans/`;
      `config.py`: `playbook.*` keys, `plan.*` read as fallback (playbook wins when both present).
- [x] 5. Skills: `skills/agreed-plan` → `skills/playbook` (title, name, triggers "playbook"/"agreed plan"/
      "согласованный план"/"playbook X, step N is yours"); fold in the relay section of `skills/agree`; the mode
      section (no step-boundary asks inside the playbook, off-plan stops and asks with a button; `/playbook free`
      ends it for the conversation). Remove `skills/agree`. Every `aia plan`/`/agree` mention inside all skills and
      README/docs → the new spelling.
      (Done 02.12, one deviation: `skills/agree` stays as a one-release deprecation stub — an unknown slash command
      never reaches the hook, so `/agree` must remain a skill for the alias to work; D19.)
- [ ] 6. Mutation lists: rename `tools/mutations-plan.json` → `mutations-playbook.json`; update
      `tools/mutation-tests.json`, the nightly matrix row, `tests/test_mutation_select.py` expectations; re-pin every
      mutated string whose code changed (repo rule: after a rename run the touched lists; this diff touches tool
      files, so the smoke `mutations-ci` runs locally too).
      (Done 02.12: rename, refs, re-pin of the two changed pins (offline check: every old occurs once), smoke
      `mutations-ci` 10/10. Full `mutations-playbook` run 03.12: 67/67 KILL, nothing survived.)
- [x] 7. Docs: README command surface; `docs/decisions.md` D19 (the rename and why: "goal" is taken by ai-plan,
      the agreed plan is a playbook, one command for the person); the capability rename note — at archive time
      `openspec/specs/plan/` becomes `openspec/specs/playbook/` with the delta applied.
- [x] 8. Full suite green (415 + new); `aiw public-check`; the branch live-checked: `/playbook agree` typed into a
      real pane applies the agreement on a scratch playbook in a temp `{data}`.
      (Done 03.12: suite 437 OK, `aiw public-check` clean. Live check 03.12: a real `claude -p --settings` run whose
      UserPromptSubmit hook is this branch's `aia-hook prompt` applied `/playbook agree <name>` — the scratch journal
      holds the approve; a rerun with an inert actor name adds approve + notified with no side effects. One deviation
      from the wording: the command line was submitted by `-p`, not typed by hand — an interactive pane reaches the
      same UserPromptSubmit hook.)
