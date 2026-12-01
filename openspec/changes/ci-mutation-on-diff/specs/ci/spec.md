# CI — delta for `ci-mutation-on-diff`

## ADDED Requirements

### Requirement: A pull request runs the mutation check of what it touches
The mutation check of a pull request SHALL run only the mutation lists the change touches, and for each list only the
tests of its feature. A list is touched when a changed file is a source file one of its mutations names, a test file
matching the list's test pattern, or the list or its map entry. A change that touches no list SHALL pass the step and
say so. A changed source file that no list names SHALL be reported in the job log. The job SHALL have a time limit
below the hosted-runner ceiling, so a run too slow to finish is a visible failure, not a silent cancellation.

#### Scenario: one module changed
- **WHEN** a pull request changes only `src/aia/idle.py`
- **THEN** only the idle list runs, against the idle tests
Test: NEW

#### Scenario: a shared module changed
- **WHEN** a pull request changes `src/aia/hooks.py`
- **THEN** every list that names `hooks.py` runs, and no other
Test: NEW

#### Scenario: a source file with no list
- **WHEN** a pull request changes a source file no list names
- **THEN** the job log names the file as unguarded and the step does not fail
Test: NEW

### Requirement: Every list has its test pattern
Every mutation list SHALL have an entry in the map of test patterns; a list without one is an error of the selector's
own test, not a silent run of the whole suite.

#### Scenario: a new list without an entry
- **WHEN** `tools/mutations-new.json` is added and the map is not updated
- **THEN** the selector's test fails naming the list
Test: NEW

### Requirement: Every list is run in full on a schedule
A separate scheduled workflow (and a manual trigger) SHALL run every mutation list in full, one job per list with its
own time limit, so that a guard broken by a change outside the diff-selected lists is found, and a failure names its
list. The command a job runs is the one a pull request runs, unfiltered by the diff.

#### Scenario: the nightly names the broken list
- **WHEN** a mutation of the tab list lives
- **THEN** the job of that list fails and the others finish independently
Test: NEW
