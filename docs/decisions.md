# Decisions

Decisions taken before any code was moved. Each entry: what, why, what it rules out.

## D1. A separate open repository, MIT — 2026-11-27

The session layer (work home with `context.md`, `/pre-compact`, `/self-compact`, `/wake-up`, role tabs, idle compaction,
restarts, context thresholds) is published apart from the ai-most bridge: a different audience (anyone running long
Claude Code sessions, no chat server needed), no shared code, its own releases. License MIT, like ai-most.

- Public history starts fresh. No internal hostnames, workspace paths, people, or company-specific logic.
- The author's live tools stay where they are; this repository is a generalized copy (see D8).

## D2. Works without a chat bridge; ai-most is optional — 2026-11-27

Nothing here requires Mattermost. Where the upstream version talks to a session through the bridge inbox, this one has its
own path (D6). When the `aimost` command is on `PATH`, `/wake-up` also reads the session's inbox (`aimost inbox`);
otherwise that step is skipped silently. No code is shared with ai-most — only its CLI is called.

## D3. Scope of v1: all eight tools — 2026-11-27

The maintainer chose "everything at once" over a smaller core:

| Tool | What it does |
| --- | --- |
| work home | a folder with `context.md` per task, pinned to the session id; read by `/wake-up`, required fresh by `/self-compact` |
| `/pre-compact` | checklist: move everything that lives only in the conversation into files before compaction |
| `/self-compact` + Stop hook | the session compacts itself: request → after the turn `/compact <focus>` is typed into its own pane, then `/wake-up` |
| `/wake-up` | after compaction, pause or hand-over: read `context.md`, check it against the world (git, background tasks, clock) |
| `agent-tab` | open a named session (or a role, `claude --agent`) in a terminal tab or in the background; refuse a duplicate |
| `agents-compact` | compact idle sessions shortly before their prompt cache expires (`off` / `remind` / `force` per session) |
| `agents-restart` | restart sessions one by one with `--resume`, only when idle and after the session agreed |
| `context-stats`, `context-tiers` | read-only view of context size and compactions per session; low context thresholds for listed sessions |

`context-tiers` upstream only feeds a context-budget hook that lives in another repository; v1 ships its own
context-budget hook (advice at the first threshold, a request to `/self-compact` at the second), otherwise the thresholds
would have no reader.

## D4. Terminal is an adapter: zellij, tmux, or a line to paste — 2026-11-27

Claude Code cannot run `/compact` on its own; something has to type it into the session's input. That is possible only
where an outside process can write into the pane:

| Where the session runs | `/compact` and `/wake-up` |
| --- | --- |
| zellij | typed automatically (as upstream today) |
| tmux | typed automatically (`tmux send-keys`; new adapter, own tests) |
| background session (`claude --bg`) | automatic: stop after the turn, `claude --bg --resume <id> "/compact <focus>"`, then `/wake-up` |
| plain terminal | not possible (Linux no longer lets a process inject input into another terminal); the session prints a ready `/compact …` line, the person pastes it |

Safety rules kept from upstream: type only into an empty input line (never glue onto what a person is typing), re-check
before typing that the pane still holds the same Claude process, type in short chunks (a long single write is taken as a
paste), one request — one run, a request older than 15 minutes is dropped.

## D5. Embedding into a project's harness: the project extends, the plugin does the common part — 2026-11-27

The maintainer will share the plugin with a team whose workspace already has its own `/pre-compact`, `/wake-up` and a
hook that pins a work home. Decision: the plugin does the common part and the project adds to it, nothing is replaced.

- **Extra steps.** `/pre-compact` and `/wake-up` end by reading a project file with additional steps, if present
  (`.claude/sessions/pre-compact.md`, `.claude/sessions/wake-up.md`; paths configurable).
- **Home pin.** Where the pin lives is configurable (a path template with `{session_id}`). A project that already pins
  homes its own way points the template at its pin; there is never a second home. Default: `{data}/pins/{session_id}` (see D12).
- **Launch.** How `agent-tab` starts a role is configurable (default `claude --agent {role} -n {name}`; a project may
  set its own launcher script).
- Config: project `.claude/ai-most-agents.json`, user `~/.config/ai-most-agents/config.json`; project wins.

## D6. Without the bridge, talking to a session goes through its pane or `--resume` — 2026-11-27

Upstream `agents-compact remind` and `agents-restart ask` put a message into the bridge inbox. Here:

- interactive session in zellij/tmux, idle, empty input → the text is typed into the pane as a user message;
- background session, done → `claude --bg --resume <id> "<text>"`;
- with ai-most installed → its inbox, as upstream.

A session answers `agents-restart ask` with a CLI call (`… restart answer yes|no "<why>"`), stored in the plugin state;
`run` reads it. No chat needed.

## D7. Commands are plugin skills — short names work — 2026-11-27

The maintainer asked for `/self-compact`, not `/ai-most-agents:self-compact`. Claude Code runs a plugin *skill*
(`skills/<name>/SKILL.md`) by its bare name unless another command already uses that name; plugin `commands/*.md` are
documented only with the prefix (code.claude.com/docs: slash-commands, plugins-reference). So every command ships as a skill.
Where a project or user command has the same name (`/pre-compact`, `/wake-up` in a workspace that has its own), the bare
name goes to that command and the plugin one stays reachable by the full name; to give the bare name to the plugin, the
project turns its command into the extra-steps file of D5. Checked 2026-11-28 on a live install (`claude --plugin-dir`):
with user-level `pre-compact`, `self-compact`, `wake-up` present, those bare names stay with the user's commands and the
plugin's are listed as `ai-most-agents:<name>`; the plugin's `bin/` is on the session's `PATH`, so skills call `aia`
directly (`CLAUDE_PLUGIN_ROOT` is not set in the Bash environment).

## D8. The author's live setup is not touched — 2026-11-27

The author's private harness and user commands are read-only sources; their history is not rewritten. Switching the author's
own sessions to the plugin is a separate later decision. What stays private: role definitions and their launcher, personal
flow rules between sessions, project-specific checklist items, the memory-limited systemd scope around `claude`, the
author's tables (which tab session a role goes to, which sessions get low thresholds) — the plugin reads such tables from
config, the author's content is not shipped.

## D9. Language: Python standard library, port with cleanup — 2026-11-27

Same choice as ai-most: Python ≥ 3.8, no runtime dependencies, one CLI `aia` with subcommands (`compact`, `tab`,
`idle`, `restart`, `stats`, `tiers`, `home`); hooks are 3–5 line shims. Reasons: upstream logic leans on `jq`, `/proc`
and `systemd-run`, which do not exist on macOS; pytest with fakes for `claude` and the multiplexer is easier to keep honest
than shell tests; the two projects then share conventions. The upstream shell tests (≈1.2k lines) are the behavioural
oracle: same input, same observable result; each ported module also gets a mutation check (break the guard → a test fails).

Rejected: keep bash (cheapest port, but Linux-only and `jq` required), TypeScript (no benefit for a CLI of this size).

## D10. Order of work — 2026-11-27

1. Port map: every upstream file → plugin / stays private ([port-map.md](port-map.md)).
2. Specs in English (`openspec/specs/<area>`), with D4–D7 built in.
3. Port module by module: spec scenarios → pytest → code; mutation check per guard.
4. Packaging: Claude Code plugin (`.claude-plugin/`, `skills/`, `hooks/hooks.json`, `bin/`), `uv`/`pipx` install, CI on Linux and macOS.
5. Live check: install the plugin in a throwaway project, run each skill in zellij, tmux and a plain terminal.
6. Publish on GitHub — only on the maintainer's word.

## D11. Name: ai-most-agents, CLI `aia` — 2026-11-28

Renamed from `ai-most-sessions` before publication. The plugin is about running a team of agent sessions (role tabs,
idle compaction, restarts, stats), not only about one session surviving compaction. The CLI follows: `aia`
(environment variables `AIA_*`, config `~/.config/ai-most-agents/`, project file `.claude/ai-most-agents.json`).
Nothing was published under the old name, so no compatibility aliases are kept.

## D12. Home in the repo of the work: `<repo>/.work/<session name>/` — 2026-11-28

The maintainer's rule: a session's data is pinned into the repo being worked on — `.work/` in that repo, or in the meta
repo for a multi-repo task; inside it, a folder per session. `aia home set` without a dir does exactly that, in the main
copy (not a worktree). `.work/` ignores itself with its own `.gitignore` (`*`) instead of a global git ignore: it works
for every teammate with no change to their git config. The pin moved out of the project into the user's durable data
dir with an absolute path: the upstream pin was looked up under one fixed project root, so sessions started elsewhere
had none and the freshness check silently did nothing.

## D13. Agreed plans: one agreement, no questions between steps — 2026-11-28

The maintainer's idea: for important, easily checked work across several sessions (a delivery of one project into
another, infrastructure work) the person agrees to the plan once — steps, who does each, how each step's success is
checked, what happens when it fails — and agents then do every step written in it without asking, a merge, a rollout or a
production write included when the step names it; anything not in the plan stops and asks. Decided with the maintainer:
the plan is a Markdown file with a strict table (what is read is what is agreed — the agreement is the sha256 of the
file, any edit withdraws it); the person agrees in the terminal (a command applied by the prompt hook) or with the
bridge's owner button; the tool refuses a step outside the agreed plan, of another actor, before its predecessors, or
without a checkable "done when", and marks done only with a proof; the tool wakes the next actor itself. Not in v1:
conditions on metrics, ai-plan integration, several machines. Spec: `openspec/specs/playbook` (the surface was
renamed to `/playbook` — D19).

## D14. Plan blocks: an agreed plan as pseudocode, a concept plus the values of a case — 2026-11-30

The first customer of agreed plans (host work: an application and a database moved between hosts) could not fit a step
into a table row — preconditions, actions on several hosts, the result and the way back ran together — and plans are now
reviewed in a merge request before the agreement. Decided with the maintainer (30.11) and reviewed by that customer: a
plan may be a fenced ```plan block of step blocks (who, after, within, confirm, require, do, ensure, else) with `if`
(a checkable condition answered once by its actor with a proof, or by the person), `for` (unrolled before the agreement,
one step per item), `recovery` steps reached by `else run` and a `noreturn` marker, under a required proposal header.
A reusable concept with `${NAME}` plus the values of one case are read in place, not copied: the agreement is the digest
of both files with their paths, so what the merge request reviewed is literally what is agreed, and an edit of a concept
withdraws every case built on it; `check` refuses an unexpanded placeholder and an unused value; `show` prints the
expanded plan the person agrees to. `fix <N>` keeps its D13 meaning (rounds of the same step), a failed `require` stops
the step. Table plans are unchanged. Change: `openspec/changes/archive/2026-11-30-plan-blocks`.

## D15. Re-agreeing an edited plan keeps the marks of the steps the edit did not touch — 2026-12-01

An edit of an agreed plan always asks a new `/agree` (D13 stands); what the new agreement forgot until now was every
mark, even on steps the edit never touched — a reworded late step reset a running plan to paper-zero, and in a live plan
people worked around it by re-approving with the same proof, duplicating journal entries. Decided with the maintainer
(01.12): every mark record carries the sha256 of its step's parsed content (`sfp`); after the fresh agreement `fold`
counts a record under the agreement's sha or by that fingerprint, so an unchanged step keeps ✅ with its proof and only
the edited, added or renumbered steps fall back to ⏳. A go for a Confirm step stays bound to the exact digest — after a
re-agreement the person gives it again. Change: `openspec/changes/plan-carry-marks`.

## D16. A concept may include shared fragments, and they are agreed with the case — 2026-12-01

Two host-move cases repeated the same access-and-rights check, and D14 left no place for shared text: a concept is one
file, and copying a fragment between concepts means an edit fixes one plan and silently leaves the others. Decided with
the maintainer (01.12) for the first customer of plan blocks: a concept may carry `# include: <path>` directives; the
file's text is spliced in at the directive before the values are substituted, so a fragment is parameterized by the case
and is part of what the person agrees to — its sha256 joins the digest entry after concept, values and README, in the
order the directives appear. An edit of a fragment therefore withdraws the agreement of every case built on it, the same
way an edit of the concept does (D13, D14). Depth is 1 (a fragment may not include), a missing fragment makes `check`
refuse, and because the directive starts with `#`, a plugin version without includes ignores it as a comment — an agreed
plan stays valid, only without the fragment. A concept without directives digests byte for byte as before, so no open
plan had to be re-agreed. Change: `openspec/changes/plan-includes`.

## D17. A pull request runs the mutation lists its diff touches; the full round is nightly — 2026-12-02

The mutation check had stopped protecting anything: every list × the whole suite is ~11 hours against the 6-hour
ceiling of a hosted job, so the step always ended cancelled and a surviving mutation could not be told apart from a
slow machine. The guards of a list are held by its feature's own tests, so the pull request runs each selected list
against exactly those (`tools/mutation_select.py` reads the source→list index from the lists themselves and takes the
test pattern from `tools/mutation-tests.json`; a list missing from the map is the selector's own test failing, not a
silent full-suite run). What the diff cannot see — a guard broken from outside the selected lists — is found by the
nightly workflow, one job per list with its own limit, so a failure names the list. A change to the mutation tool or
the workflows runs only the smallest list as a smoke of the tool; running all of them there is the never-finishing
round again. A source file no list names is reported in the log, not failed — it says the source is unguarded, not
that this change is wrong. Spec by another session (`openspec/changes/ci-mutation-on-diff`, PR #3); this is its
implementation.

## D18. /wake-up carries the focus of the request; the last focus is kept as a file — 2026-12-02

The summary of a compaction is the model's own text; a bare `/wake-up` made it the only carrier of "what to do first".
The maintainer ruled (02.12): the waking brief is the focus line the session itself wrote before compacting, so the
typed and resumed wake-up is `/wake-up <focus>` (the manual code-3 hand-over gives the person both lines), and the last
focus is kept in `compact/last-focus.json` next to the log — surviving the consumed request file and a badly written
summary. No new state machine: the focus is already in the request record; the file is a record, not a request, and
losing it never fails a request. The companion convention — the session keeps a "Wake-up: what to do in the first
moves" block in `context.md` — is documentation, not enforcement.

## D19. The surface is `/playbook`: the agreed plan is a playbook, one command for the person — 2026-12-02

"Goal" is taken in ai-plan for goal-setting; the agreed plan is, in plain words, a playbook for an llm — a worked
procedure an actor follows without re-asking. The maintainer ruled (02.12): rename the whole surface to **playbook** —
the person's `/playbook agree …` (a subcommand because `/plan` is Claude Code's own), the CLI `aia playbook …`, one
skill `playbook` carrying the working mode (no step-boundary asks inside an agreed playbook; off-plan — stop and ask;
`/playbook free` ends the mode for the conversation; no mode state is stored), the store `{data}/playbooks/`, config
`playbook.*`. For one release the old spellings work and print a notice: `/agree …` (so `skills/agree` stays as a thin
relay stub — without the skill the person's `/agree` would never reach the hook), `aia plan …`, `plan.*` keys (a
`playbook.*` key set by the user wins). What does NOT change: inside a case the file names and grammar (`plan.md`, the
```plan fence, `values.env`, `journal.jsonl`) — old agreements stay digest-valid; the store root is renamed once on
first touch, journals untouched; the capability `openspec/specs/plan/` is renamed to `specs/playbook/` at archive
time. The noun "plan" survives in prose for the content itself (a playbook holds steps of a plan of work).

## D20. The agreement covers every file of the case folder — 2026-12-04

A case folder could hold scripts that a step runs, yet only `values.env` and `README.md` were agreed: a script next to the
README changed or appeared without withdrawing anything, and one case worked around the gap by pinning each script's
sha256 in its README and checking it by hand. Decided with the maintainer (01.12, go to code 04.12): every regular file
under the folder joins the digest as a `file:<path>` entry (POSIX path relative to the folder, sorted bytewise, raw bytes
hashed, the executable bit as a `\tx` suffix), except a fixed ignore list (`result.md`, `__pycache__/`, `.git/`,
`*.pyc`, `*.pyo`, `*.log`, `*.swp`, `*~`, `.DS_Store`) — a run's own output must not withdraw its agreement. The folder's
own absolute path stays out of the entries, so a checkout elsewhere digests the same. `check` refuses a symlink, an
unreadable file, more than 200 files or 5 MB. A folder without extra files digests byte for byte as before; a folder
with scripts is "not agreed" until re-agreed (no grandfathering — it would stay unchecked exactly where the gap is).
`aia playbook verify <name>` is the read-only re-check a step that runs a script calls first: `start` checks the digest
when a step begins, `verify` at the moment the script runs. Change: `openspec/changes/agree-case-folder`.

## D21. The Stop hook judges the shape of the final answer — 2026-12-04

"Not a wall of text" is a rule for every agent session, and a long unstructured answer in a terminal with many tabs is
skipped. Decided with the maintainer (04.12), next to the question check (`ask_guard`) in `aia-hook stop`: the last text
answer of the turn, with code blocks and quotes cut out, is a wall when it is longer than 600 characters and has no
markdown element, or has a paragraph of more than 900 characters or 6 lines (a list, heading or table is not a paragraph);
an answer that is more than half code or quote passes. Three modes: `off`; `remind` (no block — a mark, and the next prompt
carries one line); `block` (once per turn; the repeated stop passes, no loop). Default `remind` for sessions with a person,
a role in a terminal tab included; background and `-p` sessions are never judged. Per session: `/session-config reply-shape
off|remind|block|default`; thresholds are the `reply_shape` config block. Every judged answer is logged and `aia stats`
prints the firings per 100 answers; `block` is for after a week with under 5 % false firings. Characters, not bytes.
Change: `openspec/changes/reply-shape-guard`.

## D22. A step may name several performers, and a started step can be taken over — 2026-12-04

A playbook runs on its own after the person's one agreement, but a step had one named actor: when that session died or hung,
the only way on was an edit of the playbook, which withdraws the agreement. Decided with the maintainer (04.12): `who: a, b`
lets any listed performer do the step; the journal append and its check became one locked step (`flock`), the first `start`
holds the step, and the fold ignores the marks of a non-holder and takes the first decision of a condition. `aia playbook take
<name> <n> --why "…"` hands a started or rolling-back step to another listed performer (journal: from → to, with the step's
`sha` / `sfp`, so it survives a re-agreement); a Confirm step needs the person's go again. A ready step is announced to the
live performers only — a dead session is never started for a notice. `who` stays the text as written and the list is read from
it (`plan_format.performers`), so a step with one name has the same fingerprint and behaves exactly as before. Where marks are
kept for several machines is a separate question (`playbook-mattermost`). Change: `openspec/changes/playbook-group-actor`.

## D23. The agreement covers the files beside the concept — 2026-12-05

D20 agreed the case folder, but shared scripts live once beside the concept (`work-plans/<plan>/scripts/`) and the cases
(`runs/<case>/`) hold only values and a README: such a script could be edited after `/playbook agree` and the run went by
code nobody agreed to. Decided with the maintainer (04.12): for a concept named `plan.md` in its own folder, every regular
file of that folder joins the digest of each of its cases as `concept-file:<path from the folder>` (after the `file:`
entries, same hashing, executable bit and refusals as D20; the same 200 files / 5 MB limit), except `plan.md`, the D20
ignore list, the `runs/` directory, at the top level `.work/`, `.hg/` and a file `.git` (a `.git` directory at any depth),
non-regular files (FIFO, socket, device) and any path already in the agreement (values, readme, include, `file:`; compared by
real path — listed once). `check` also refuses an unreadable directory; the walk stops after 201 entries and files are hashed
in chunks (same digest). An edit, an addition or a removal withdraws the agreement of every case of that concept. A concept
that is not `plan.md` in its own folder gets nothing from its neighbours, and `check` warns (exit 0, a refusal would break
every existing case): the layout "scripts beside it" must not be had unnoticed without the protection. No extra files: the
digest is as before. Change: `openspec/changes/agree-concept-folder`.

## D24. A concept the person agreed to once runs on its own, inside bounds — 2026-12-06

Every run of a playbook needed the person's agreement, which is right for retiring a server and wrong for a repair that
should start when a check fails: the person would be woken at night to press a button for a playbook she had read. Decided
with the maintainer (06.12, four predictions confirmed, then a design review that found ways for a bot to leave the bounds):
the person agrees **once to the concept** (with its includes and the files beside it, D23) as "may run without me" —
`/playbook autorun <concept> [off]`, her own prompt through the hook, never a command. The concept carries an `autorun:`
block (`by:` bot roles, `values:` a bound for every value it uses, `limit: N per <m|h|d>`), part of the text she agrees to.
The record is one per concept, the latest agreed digest only (agree v1, v2, revert to v1 is not valid); `off` is sticky for
that digest and stops no run already started (each is stopped as any run). A run created by a named bot session whose
**role** (recipe or agent file, not the free-text title) is in `by:` is agreed by `aia playbook new --case <dir>` — the only
`approve` a session may write, with `by` the bot, `via: autorun`, `standing_by` the person, `standing` the digest — when:
the run's folder holds only `values.env`; every value is of the safe alphabet `[A-Za-z0-9._:/@,=+-]` and spaces and inside
its bound (`in`, full-match `matches`, `any`); a value stands only in `do` / `ensure` / `require` (a table: the Done-when
cell); the parsed run has the same skeleton (ids, kinds, who, after, within, confirm, else, curator) as the concept parsed
with its placeholders in place; the concept, includes and `concept-file:` hashes equal the record's; and the limit window is
not full. Otherwise the run is a draft with the reason (exit 3; 0 agreed, 1 refused; `--json`). The bounds are checked on
one read of the bytes whose hash goes into the record, and the count, the decision, the record and the concept's append-only
journal are one step under a per-concept lock, so two triggers cannot both pass a limit of one and deleting a run folder
resets nothing. Drafts made by autorun are limited by the same number and announced once per period, not one by one; the
person is told of every started run in one line after the fact. A person's step or a Confirm go inside such a run still waits.
The review of 06.12 added: the name is looked up only in `concept_dirs` and the person's records (never in the concepts of runs),
`off` by name withdraws every record of that name, and the verb takes a path; only `<dir>/plan.md` may carry the block; only a
caller whose role is in `by:` — verified against its own session id — takes the autorun path, anyone else gets the ordinary
`new --case`; the verb is refused from a session with a role or a background one; a space is allowed only in a value of an
explicit `in (…)` list. The verb is refused when any claude process up the chain has `--agent`, `--bg` or `-p`/`--print`. Honest limit: on one machine all sessions are one OS user, so "only the bot's role" is procedural protection (a bot that sets `CLAUDE_CODE_SESSION_ID`, rewrites a recipe, escapes the claude chain with `setsid` or calls the hook handler directly gets past it); the Mattermost
plugin will enforce it by account. A pair form (`--concept … --values …`) is not a door: it has no folder to hold to
`values.env`. Change: `openspec/changes/playbook-autorun`.
