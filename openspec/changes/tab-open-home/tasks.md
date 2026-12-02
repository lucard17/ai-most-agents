# Tasks: tab-open-home

## 1. --home on open and bg
- [x] 1.1 Red tests: open passes `AIA_HOME_PIN=<dir>` into the tab command and creates the dir; an uncreatable dir
      refuses with code 2 and no tab; bg puts the value in the child environment; the same refusal there
      (`tests/test_tab.py`, Open and Background)
- [x] 1.2 `claude.run(env_add=…)` applies extra variables to the started process (`tests/test_tab.py`, Background)
- [x] 1.3 `tab.py`: parse `--home` (abspath+expanduser, create at once) in `open` and `bg`; env prefix in the tab
      command; `env_add` for bg; the note in the printed line and the log (one helper `_home_note`)
- [x] 1.4 The SessionStart hook pins `AIA_HOME_PIN` when the session has no pin (announces "pinned by the launcher's
      --home"); never overwrites; uncreatable — the no-pin hint stays, exit 0 (`tests/test_tiers_budget.py`,
      SessionStart); `AIA_HOME_PIN` joins the env keys the tests drop

## 2. Spec and mutation check
- [x] 2.1 Spec deltas: `specs/home/spec.md` (added requirement), `specs/tab/spec.md` (modified launch)
- [x] 2.2 Seven mutation lines (six tab, one home), each a KILL
