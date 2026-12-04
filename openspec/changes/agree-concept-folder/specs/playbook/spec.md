# Playbook — delta for `agree-concept-folder`

## ADDED Requirements

### Requirement: The files beside a concept are agreed with its cases
For a concept named `plan.md` in its own folder, the agreement of a case SHALL contain one `concept-file:<path from the
concept's folder>` entry for every regular file of that folder, recursively, except `plan.md`, the fixed ignore list, the
`runs/` subfolder, any subfolder whose regular `values.env` names this concept in its `# concept:` line (a case), at the top level `.work/`, `.hg/` and a file `.git` (a `.git` directory at any depth), FIFOs, sockets and devices, and every file already in the agreement as values, readme, include or `file:` entry (listed once). An edit, an addition or a removal
of such a file SHALL withdraw the agreement of every case of that concept. `check` SHALL refuse a symlink (a symlinked directory too, before any skip), an unreadable
file or directory, more than 200 files or 5 MB; a case whose concept folder has no extra files SHALL digest as before.

#### Scenario: a shared script is edited
- **WHEN** two cases of `work-plans/move/plan.md` are agreed and `work-plans/move/scripts/move.sh` is edited
- **THEN** both are "not agreed: concept-file:scripts/move.sh … changed" and `start` refuses
Test: `tests/test_plan_blocks_run.py` (ConceptFolder)

### Requirement: A concept without a folder of its own is warned about
A concept that is not `plan.md` in its own folder SHALL get no entries from its neighbours, and `check` SHALL warn (not
refuse): "the concept has no folder of its own — the files next to it are not part of the agreement".
