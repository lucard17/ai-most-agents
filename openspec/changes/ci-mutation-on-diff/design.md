# Design: ci-mutation-on-diff

## Context

`tools/mutate.py <list> [-p <pattern>]` runs the suite unmutated (must be green), then once per mutation; `-p` is the
`unittest discover` pattern, so the suite per mutation can be narrowed to one feature's test files. The ten lists
(`tools/mutations-*.json`) are per feature, not per module: one list touches several source files (`mutations-plan`: 7
files, `mutations-tab`: 5) and one source file is touched by several lists (`hooks.py` by five). Tests are per feature
too (`test_plan.py`, `test_plan_blocks.py`, `test_plan_blocks_run.py`, `test_plan_handover.py` hold the plan guards).
So "per module" cannot be a file-name rule; it needs a map.

## Decisions (proposed)

### Mapping
- **Source file → lists:** derived, not written: a list *names* the `file` of each of its mutations, so the index
  source → lists is read from the lists themselves (nothing to keep in step).
- **List → test pattern:** a map `tools/mutation-tests.json`: `{"mutations-plan.json": "test_plan*.py", ...}` — the
  `-p` pattern of the list. A list missing from the map runs against the full suite (slow, safe), and the selector's own
  test fails when a list has no entry — the map cannot rot silently.
- **Test file → lists:** a changed `tests/test_x.py` selects every list whose pattern matches it (`fnmatch`).

### Selecting on a pull request
Changed files = `git diff --name-only <merge base with the target branch>` (the workflow checks out full history).
A list is selected when any changed file is: a source file the list names; a test file its pattern matches; or the list
file itself or its map entry. Output: the lists with their patterns, one per line; the job runs `mutate.py` on each.
An empty selection: the job succeeds and says so.

### Files with no list, and shared files
- A changed `src/` file that no list names: **reported** (`::warning::`) with its name, job stays green. (Open Q 1.)
- `tests/helpers.py` or `tools/mutate.py`, the selector, the map or the workflow changed: every list is *affected* but
  running all of them is the 11-hour run again. Proposed: run the one list with the fewest mutations as a smoke of the
  tool, leave the rest to the nightly. (Open Q 2.)

### Nightly
- A new workflow `mutation-nightly.yml`: `schedule` (daily, off-the-hour minute) and `workflow_dispatch`; ubuntu, Python
  3.13; `strategy.matrix.list` over the ten lists, `fail-fast: false`; each job runs
  `mutate.py <list> -p <pattern>` with `timeout-minutes: 120`. A list's job is the same command the pull request runs,
  only not filtered by the diff, so one command reproduces locally.
- The pull-request job has `timeout-minutes: 60`: a cancelled job must become a visible failure, not a silent six hours.
- **Where red goes:** a failed job fails the workflow run, and GitHub mails the person who last changed the schedule
  (the maintainer). A scheduled run fails visibly in the Actions list, with the list's name in the job name. Opening an
  issue on failure is possible but adds a token scope and a state to keep. (Open Q 3.)
- Scheduled workflows run on the default branch only; the schedule is paused by GitHub after 60 days without repository
  activity — noted in the workflow's comment, not engineered around.

### Push events
The `test` workflow runs on `push` and `pull_request`, so a pull-request commit is tested twice. The mutation step
should run once: on `pull_request` against the base, and on `push` to the default branch against the previous commit
(`github.event.before`). A push to another branch with an open pull request does not repeat it. (Open Q 4.)

### Regression on CI (red on the old configuration)
Two tests in `tests/` that fail on today's repository:
1. the selector: a diff naming only `src/aia/idle.py` selects exactly `mutations-idle.json` with its pattern; a diff
   naming `src/aia/hooks.py` selects the five lists that name it; a diff of a test file selects the lists whose pattern
   matches; an unlisted source file is reported. (Red: the script does not exist.)
2. the workflow: parsing `test.yml`, the mutation step on `pull_request` must not loop over `tools/mutations-*.json`
   and must call the selector; the nightly workflow must have a `schedule` trigger, a list matrix and a job
   `timeout-minutes` ≤ 360. (Red: today's step is the loop.)
Mutation checks for the new code: break the selector's list-by-source index, its test-file match, the empty-selection
case, the "list without map entry" check — a test must fail each.

## Open Questions

For the maintainer; none is decided by the author.

1. A changed source file that no list names: warn (proposed), or fail the pull request (a new module must come with a
   guard)? Several modules have no list today.
2. A change of the shared tooling (`helpers.py`, `mutate.py`, the selector, the workflow): one smallest list as a smoke
   (proposed), all lists on that pull request (slow, rare), or nothing until the nightly?
3. Where does a red nightly go: the failed run and the mail GitHub sends (proposed), or also an automatically opened issue?
4. Run the mutation step once: `pull_request` plus `push` to the default branch only (proposed), or keep `push` on every
   branch?
5. Nightly time of day and the per-list limit (120 minutes proposed from 2.5 min × the largest list of 56 mutations ≈
   2.5 h on the full suite — with `-p` it should be far less; is a measured number wanted before fixing it?).
6. Map as a separate file (proposed) or a field inside each list (a list becomes an object instead of an array — a
   format change for `mutate.py` and the ten lists)?
