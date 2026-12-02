# Tasks: compact-wake-focus

## 1. The wake-up line carries the focus
- [x] 1.1 Red tests: the typed pair is `/compact <focus>`⏎ then `/wake-up <focus>`⏎ (zellij, tmux); the background
      second resume is `/wake-up <focus>`; the manual code-3 output ends with `/compact …` and `/wake-up …`
      (`tests/test_compact.py`)
- [x] 1.2 `compact.py`: both wake lines append the request's focus; `_manual` prints the wake line unless `--no-wake`

## 2. The last focus is kept
- [x] 2.1 Red test: after `request` the file `compact/last-focus.json` holds `focus` and `sid`
- [x] 2.2 `_keep_focus` writes it atomically next to the log for every titled request (interactive and background);
      an OSError there does not fail the request

## 3. Spec, docs, mutation check
- [x] 3.1 Spec delta `specs/compact/spec.md`: two modified requirements
- [x] 3.2 Skills `self-compact` (both manual lines; the wake-up arrives with the focus) and `wake-up`
      (the argument is your own brief; check it against context.md, trust the files)
- [x] 3.3 Four mutation lines in `mutations-compact.json`, each a KILL
