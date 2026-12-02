# Plan — delta for `plan-includes`

## MODIFIED Requirements

### Requirement: Only the person agrees, to exact content
A plan SHALL become agreed only by the person: in the terminal by typing `/agree <name>` (applied by the
`UserPromptSubmit` hook from the person's own prompt — a prompt that starts with the command; a message of another
session is never a command), or in the chat by the bridge's owner confirmation (`aia plan ask <name>` → `aimost confirm`,
when the bridge is installed). `/plan` is Claude Code's own command, so the person's command is `/agree`. The agreement
records the **digest of the content**, who, how (`terminal` | `chat`) and when, into the journal. The digest is the
sha256 of `plan.md`; for a concept + values pair it is the sha256 of `concept\t<path>\t<sha256>\nvalues\t<path>\t<sha256>\n`
(fixed order, with the paths), plus one `include\t<path>\t<sha256>\n` entry for each file the concept includes, after
those, in the order the directives appear — a concept without includes digests exactly as it did before includes
existed. The record keeps the digest of every one of those files. A plan whose current digest differs from the agreed
one is **not agreed** — any edit of any of those files withdraws the agreement until the person agrees again; `aia plan
show` says so and names the file that changed (one concept edited withdraws the agreement of every case built on it, and
so does one edited fragment). A session can neither write an agreement itself (`aia plan` has no such command) nor make
an edited plan count as agreed.

#### Scenario: an edit after the agreement
- **WHEN** a plan is agreed, and then a step is added to `plan.md`
- **THEN** `show` prints "not agreed: changed after the agreement of <time>", and `start` of any step is refused

#### Scenario: the concept is edited
- **WHEN** two cases `app-to-b` and `app-back` use the concept `app-move.md`, both agreed, and the concept is edited
- **THEN** `show` of each prints "not agreed: concept …/app-move.md changed after the agreement of <time>"; `start` is refused in both

#### Scenario: an included fragment is edited
- **WHEN** a case whose concept includes `preflight-access.md` is agreed, and then the fragment is edited
- **THEN** `show` prints "not agreed: include:work-plans/preflight-access.md … changed after the agreement of <time>"; `start` is refused

### Requirement: A case folder is agreed with its README
`aia plan new [<name>] --case <dir>` and `aia plan render --case <dir>` SHALL read a case folder: `<dir>/values.env` (with
the `# concept: <path>` line naming its concept) and `<dir>/README.md` (why, the person's decisions, the window, links).
The plan's name defaults to the folder's name without a `YYYYMMDD-HHMM_` prefix. The agreement is the digest of the
three files in the order concept, values, readme, with their paths, plus the include entries after them (a pair without
a README and without includes digests as before); an edit of the README withdraws the agreement and `show` names it;
`result.md`, written after the work, is not part of it. `show` and `render` print the README above the expanded plan and
the paths of all agreed files with their sha256 below. `check` refuses a case without `values.env`, without the concept
line, or without `README.md`.

#### Scenario: the window moves in the README
- **WHEN** case `runs/20261130-1900_app-to-b` is agreed and its README's window is edited
- **THEN** `show app-to-b` prints "not agreed: readme …/README.md changed after the agreement of <time>"
Test: `tests/test_plan_blocks_run.py` (Case)

## ADDED Requirements

### Requirement: A concept may include shared fragments
A concept SHALL be allowed directive lines `# include: <path>`: the text of that file is spliced in at the place of the
directive, before the values of the case are substituted, so a fragment is parameterized by `${NAME}` of the case and
names used only by fragments do not count as unused values. Path resolution SHALL be the one of `# concept:` — relative
to the root of the git repository of the file that carries the directive, else to its directory, and without git to the
working directory. An `# include:` inside an included file SHALL be a `check` problem (depth is 1, so cycles are
impossible by construction). A missing included file SHALL make `check` refuse the plan and `show` print it as MISSING.
The included files SHALL join the agreement as `include` entries after concept, values and README, in the order the
directives appear, and an edit of a fragment SHALL withdraw the agreement of every case whose concept includes it.
Because the directive line starts with `#`, a plugin version without includes (and a plan read as plain text) ignores
it as a comment — the agreed text stays valid, only without the fragment.

#### Scenario: a fragment of shared access checks
- **WHEN** concept `app-move.md` has `# include: work-plans/preflight-access.md` inside its ```plan fence
- **THEN** `show app-to-b` prints the fragment's steps in place, its `${OLD}`/`${NEW}` of the case, and the file table lists `include|work-plans/preflight-access.md` with its sha256

#### Scenario: a fragment includes another
- **WHEN** `preflight-access.md` itself has an `# include:` line
- **THEN** `check` refuses: "include … itself includes … — depth is 1"

#### Scenario: a plan without includes digests as before
- **WHEN** a concept without any `# include:` line is expanded for a case
- **THEN** its digest is the same string as before includes existed (a pinned reference)
Test: `tests/test_plan_blocks_run.py` (Include)
