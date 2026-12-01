# Tasks: ci-mutation-on-diff

Code starts only after the maintainer's «да» on this proposal and design.

## 1. A red run first
- [ ] 1.1 `tests/test_mutation_select.py`: the selector cases and the workflow-shape cases of the design; red on the
      current repository (no selector, the step loops over every list).
Check: `python -m unittest discover -s tests -t tests -p 'test_mutation_select.py'` — red on `origin/main`.

## 2. The selector and the map
- [ ] 2.1 `tools/mutation_select.py`: index source → lists from the lists, test file → lists from the map, changed
      files from an argument or `git diff --name-only`, output list + pattern; warnings for unlisted sources.
- [ ] 2.2 `tools/mutation-tests.json`: a pattern for each of the ten lists; a test that every list has an entry.
Check: the tests of 1.1 green for the selector part.

## 3. Workflows
- [ ] 3.1 `test.yml`: full-history checkout, mutation step runs the selector then `mutate.py` per selected list, job
      limit, run once per change (Open Questions 2, 4).
- [ ] 3.2 `mutation-nightly.yml`: schedule + manual, matrix over the lists, per-job limit.
Check: the workflow-shape tests of 1.1 green; one pull request against a change of `idle.py` shows only the idle list
in the job log, and a manual run of the nightly finishes within its limit (live check on the hosted runners).

## 4. Mutations, docs
- [ ] 4.1 `tools/mutations-ci.json`: the selector's list index, test-file match, empty selection, map-entry check.
- [ ] 4.2 README and `docs/decisions.md` (D18): what runs on a pull request, what runs nightly, how to reproduce.
Check: `python3 tools/mutate.py tools/mutations-ci.json -p 'test_mutation_select.py'` — every line KILL.
