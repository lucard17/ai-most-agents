# Change: the mutation check runs on what a pull request touches; the full run is nightly

## Why

The `mutation check` step of the `test` workflow (ubuntu, Python 3.13) runs every mutation list one after another,
and for every mutation (260 of them in ten lists) the whole test suite (366 tests, about 2.5 minutes). That is about
11 hours against the 6-hour ceiling of a hosted job: the step is cancelled, so none of the last 100 runs was green
and a red mutation check no longer means anything — a mutation that lives would not be seen either. A check that never
finishes protects nothing.

The mutations of one list belong to one feature and their guards are held by that feature's tests; running them against
the whole suite is what costs the time and adds nothing.

## What changes

- **On a pull request** the job runs only the lists the change touches, and for each list only its own tests
  (`mutate.py <list> -p <pattern>` — the option already exists). Which lists: those that name a changed source file,
  those whose test files changed, and the list itself when it changed. A new `tools/mutation_select.py` computes it
  from `git diff --name-only <base>` and a small map list → test pattern (design: "Mapping").
- **A full run of every list** moves to a separate scheduled job (nightly and on demand), one job per list so each fits
  its own time limit and a failure names the list.
- A changed source file that no list names is **reported** in the job log, not failed (design: Open Questions).
- The unit-test step and the platform matrix stay as they are.

## Out of scope

- Writing new mutations, changing `mutate.py`'s algorithm (it already copies `src/` and `tests/` to a temp dir and
  takes `-p`), or making the suite faster.
- Other CI jobs, releases, the Python/OS matrix.

## Impact

- Affected: `.github/workflows/test.yml`, a new `.github/workflows/mutation-nightly.yml`, `tools/mutation_select.py`
  and its map, tests of both, `openspec/specs/ci` (new capability).
- A guard broken by a change outside the diff-selected lists is found by the nightly run, not by the pull request —
  a deliberate trade for a check that finishes.
