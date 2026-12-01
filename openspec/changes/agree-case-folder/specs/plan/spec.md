# Plan — delta for `agree-case-folder`

## MODIFIED Requirements

### Requirement: A case folder is agreed with its README
`aia plan new [<name>] --case <dir>` and `aia plan render --case <dir>` SHALL read a case folder: `<dir>/values.env` (with
the `# concept: <path>` line naming its concept) and `<dir>/README.md` (why, the person's decisions, the window, links).
The plan's name defaults to the folder's name without a `YYYYMMDD-HHMM_` prefix. The agreement is the digest of the
three files in the order concept, values, readme, with their paths, plus the include entries after them, followed by one
`file:<path>` entry for every other file of the folder (see "The files of a case folder are agreed too"); a file that is
both in the folder and an include is listed once, as the include; a folder with no other file and no include digests as
before. An
edit of the README withdraws the agreement and `show` names it; `result.md`, written after the work, is not part of it.
`show` and `render` print the README above the expanded plan and the paths of all agreed files with their sha256 below.
`check` refuses a case without `values.env`, without the concept line, or without `README.md`.

#### Scenario: the window moves in the README
- **WHEN** case `runs/20261130-1900_app-to-b` is agreed and its README's window is edited
- **THEN** `show app-to-b` prints "not agreed: readme …/README.md changed after the agreement of <time>"
Test: `tests/test_plan_blocks_run.py` (Case)

## ADDED Requirements

### Requirement: The files of a case folder are agreed too
Every regular file under the case folder SHALL be part of the agreement — recursively, except `result.md`, `values.env`
and `README.md` (their own rules), directories `__pycache__/` and `.git/`, and files `*.pyc`, `*.pyo`, `*.log`, `*.swp`,
`*~`, `.DS_Store`. Each is one digest entry `file:<path>\t<sha256>\n` (path POSIX, relative to the folder, no `./`;
entries sorted bytewise by path; the sha256 of the file's bytes as they are), after the entries of concept, values and
readme; the entry of an executable file carries its mode. The record keeps the digest of every such file. `show` and
`render` list them with their sha256. A file that changed, appeared or was removed after the agreement withdraws it, and
`show` names the file. `check` SHALL refuse a symbolic link inside the folder, an unreadable file, and a folder of more
than 200 files or 5 MB. A case folder without such files digests exactly as it did before this requirement, so an
agreement given on it stays valid; one that has them is not agreed until the person agrees again.

#### Scenario: a script is edited after the agreement
- **WHEN** a case with `scripts/move.sh` is agreed, and then `move.sh` is edited
- **THEN** `show` prints "not agreed: file:scripts/move.sh … changed after the agreement of <time>"; `start` of any step is refused
Test: NEW

#### Scenario: a script is added next to the README
- **WHEN** a case is agreed, and then `scripts/extra.sh` is created in its folder
- **THEN** `show` prints "not agreed: file:scripts/extra.sh … is new since the agreement"
Test: NEW

#### Scenario: a log is not an edit
- **WHEN** a case is agreed, and then `run.log` and `scripts/__pycache__/m.pyc` appear in its folder
- **THEN** `show` still prints the plan as agreed
Test: NEW

#### Scenario: a case without extra files keeps its agreement
- **WHEN** a case whose folder holds only `values.env` and `README.md` was agreed before this requirement
- **THEN** its digest is the old one and `show` prints it as agreed
Test: NEW

### Requirement: A step may re-check the agreed files before it runs them
`aia plan verify <name>` SHALL recompute the digest of the plan's agreed files and print, per file, whether it matches the
agreement; the exit code is 0 only when every file matches and the plan is agreed. It SHALL write nothing (no journal
record, no mark) — a step calls it as its first command, right before the script of the case runs.

#### Scenario: edited between the start of a step and the script
- **WHEN** a step is started, `scripts/move.sh` is then edited, and the step runs `aia plan verify <name>`
- **THEN** it prints "file:scripts/move.sh … changed" and exits 1
Test: NEW
