# Design: playbook-mattermost

## Context

Today `aia playbook` keeps three things locally: the **agreement** (digest of the case folder, who agreed, when, how), the
**journal** (start / done / fail / stop / take / decide records with the actor, a proof, and the digest of the step), and
the **fold** (the marks of the steps now, computed from the journal under the agreed digest). The content (concept,
values, README, scripts) stays in git. The new store must keep the same meaning; only the place changes.

## Decisions (proposed — the maintainer approves)

### The place: the plugin's own tables in the server database
Mattermost's plugin API gives a plugin the server's database handle (`Store.GetMasterDB()`); the plugin creates its own
tables with its own migrations. This gives SQL (what waits for whom, the history of one playbook) without a separate
database host. The plugin's key-value store is rejected for the journal: no queries. An external database is rejected for
now: one more host to run and back up; the storage sits behind an interface in the plugin so it can be replaced.
The personal and the work Mattermost have separate databases — separate states, no sharing between them.

### Digest v2 — the same on every machine
Today the digest line of `concept`, `values`, `readme` and each include holds the **absolute path** of the file, so the same
files on another machine digest differently (verified by the review: two identical copies of a repository under different
paths gave different digests). The shared mode needs a machine-independent digest: **v2** — the key is the path from the
repository root and no absolute path enters the line; the executable bit and newlines are read from the git blob, not from
the checkout (`core.fileMode`, `autocrlf`). v2 replaces v1 for **all** playbooks (decided 04.12: there is nothing to
re-agree — no agreement worth keeping is lost; an old v1 agreement reads as "not agreed", the person agrees again).

Rules of v2: a file's content is its working-tree bytes normalised by git's filters (`git hash-object --path`), the executable
bit comes from the working tree; a file outside any repository is **refused** for a shared playbook (no git, no shared mode;
`render` in a bare CI image keeps working for local use with v1-style relative keys). Keys: concept, values, readme and includes
by repository-root path (an include from another repository keeps its own repository-relative path prefixed by the repository
name, so keys cannot collide); `file:<path>` stays relative to the case folder as in D20. A table playbook (`plan.md` in the
data directory, no git) is shared by its text sha only. v2 **modifies** the digest requirements of the playbook spec
(see the delta): the pinned reference digest of a plan without includes and of a folder without extra files is re-pinned to the
v2 value.

### The whole playbook is readable in Mattermost
Confirmed with the maintainer on 06.12 (three predictions, all "right"): a person opens a shared playbook in Mattermost and
reads **everything there**, without git or a terminal, and agrees by a button after reading it; a bot sees the same through
the API.
- **The plan:** the README of the case (why, the window, the decisions), then every step with `do`, `ensure`, `else`, the
  conditions with their branches, `after`, loops, recovery — the expanded text and the parsed structure; next to each step its
  status, its holder, who marked it when, with the proof.
- **The files:** `share` uploads a **copy** of every agreed file — the concept, the values, the README, each include, each
  `file:` and `concept-file:` entry — the exact bytes the digest is of. The server keeps them per version (content-addressed by
  sha256, so the same script shared by many cases is stored once) and shows them in the page: a script is readable in full.
  The D20/D23 limits (200 files, 5 MB per folder) bound what is stored.
- **A changed file:** the next `share` of changed content (or `verify` that finds a difference and reports it) uploads the
  new bytes; the page shows the agreed version, that the current one differs, and the line diff between them — the person sees
  exactly what changed before agreeing again.
- The agreement is of what the server holds: the person agrees to the copies shown, and the digest of those copies is the
  agreement digest.

### A shared `start` still compares the files
The server holds the agreed copies, but a step runs on the executor's checkout, so the **local** check stays: every shared
`start` (and `decide`) recomputes digest v2 from the checkout and refuses when it differs from the agreement, naming the file
(the D20 guarantee). A modified client is outside that guarantee — the server cannot see what a machine actually executes;
the plugin says so.

### The plan text and structure on the server
The server parses the uploaded text itself — a port of the parser (`plan_format`, `plan_blocks`: loops, `if`, `after`,
recovery) — to show the steps, fold the marks and check "this step is yours"; this is the largest item of phase 1. `share`
uploads the expanded text (line ends normalised, `${PLAN}` already substituted) and the files above; the person agrees to
**that**. A `share` of changed content for an agreed playbook is accepted as a **new version**: the old agreement stops
counting, the person agrees again, and marks carry by the server-computed `sfp` exactly as D15 — a stopped plan can be fixed
and re-agreed. `check` runs before the agreement button, on the server, with the plugin's list of actors (usernames) and
persons (non-bot accounts).

### Tables (sketch)
- `playbook(name, title, repo, case_path, created_at, created_by)`, `version(playbook, n, text, text_sha, shared_by, shared_at)`
- `blob(sha256, bytes)` — the content of a file, stored once; `version_file(version, key, path, sha256, exec)` — which files a
  version consists of
- `agreement(playbook, digest_v2, entries_json, text_sha, agreed_by, agreed_at, via)` — `entries_json`: key (path from the
  repository root) → sha256, so a mismatch is named per file.
- `event(id, playbook, step, ev, actor, via, sha, sfp, value, proof, why, ts, at)` — append-only; `ev` covers start, go,
  done, fail, rolled-back, stop, take, decide, approve, notified, thread (**skip is not an event**: the fold derives it from
  `decide`, as today); no update, no delete (the plugin has no such route; the
  database grant is not a guarantee and the design says so).
The fold (marks per step) is computed by the plugin from `event` + the current `agreement`, with the local rules.
**`sha` and `sfp` are computed by the server** (the agreement now, the step's own fingerprint from its text); the body of a
request never carries them — otherwise a forged mark could ride on an old digest.

### One fold, two languages — vectors for everything that must match
The rules live as **JSON vectors** (`tests/vectors/…`), run by the Python tests and the plugin's Go tests, and cover not only
the fold (events in, marks out) but the **parser** (plan text in, steps out), the **step fingerprint** (Python's
`json.dumps(sort_keys=True, ensure_ascii=False)` has other separators and escaping than Go's `encoding/json` — the byte
output must be reproduced and has its own vectors), the **digest**, and the **guards** (which transitions are allowed, the
Confirm step's `go`, `after`). A change of the rules is a change of the vectors first.

### Who is an actor
An actor is a **Mattermost account** — a person or one of their bots; each person has their own bots, as in the ai-most
bridge. The **username** is the actor name in `who:`; there is no mapping table. Example: `l17`, `l17-devops`,
`eugenepasternak`, `ep-devops`, `adarenko` are five actors; a plan names any of them in any step (a plan may use only
`l17` and `l17-devops`), and each account marks its own steps. **A person may also mark the steps of the bots she owns**
(a Mattermost bot has an owner; `l17` may mark for `l17` and for `l17-devops`); a bot never marks a person's step, and
never another person's bot's step. A list in `who:` (`playbook-group-actor`) means any of the listed accounts may take the
step, the same rules apply to each.

### Who may write what (the part that makes it safe)
- **Agreement:** only a **person** — an account that is not a bot, in a **web or mobile client session**, never a personal
  access token or an agent's credential (the plugin checks the session type, so a person's token left in an agent's
  environment cannot agree); through the interface or the button of an interactive message. The button is not trusted: the
  post must be the plugin's own, and the content (playbook, digest, step) is read from the database by id, never from the
  button's `context`; otherwise a bot could post its own button with a forged context and a person would press it.
- **A person's acts** — the agreement, a Confirm step's `go`, a person's step `done` and a person's `decide` — are accepted
  only under that rule (a non-bot account in a web or mobile session, or the plugin's own button); never from a bot or a
  token. (Otherwise the bot that runs a Confirm step could give itself the go.) The terminal paths (`/playbook agree`,
  `aia playbook ask` through the bridge's button) are refused for a shared playbook and point to the plugin's button; a ❌
  press decides `no`, no press decides nothing, as today.
- **Marks:** by the account that is the step's actor, or by the person who owns that bot (see above), after the server validated the transition itself; for a step
  with performers (`playbook-group-actor`): the holder, first `start`, `take`, in one database transaction instead of a file
  lock.
- The identity is the account the Mattermost server authenticated; the body of a request is never trusted for it.
- Any Mattermost user may agree (decided 04.12) — for the work server, phase 3 **replaces** this with the agreeing users named
  by the playbook or the plugin settings; a work rollout is not done before that rule exists.

### Handover and watching in shared mode
The plugin owns them: it posts the notices (a ready step to its actor, a stop, the end) from the events it stores, once each
(`notified` and `thread` are events), and runs the `within:` watch itself on a timer; clients do not post duplicates. Only for
a shared playbook — a local one keeps its own handover.

### Autonomy is kept
A local playbook never talks to the server and works exactly as today. A shared one does: while the server is unreachable
a step does not start (decided 04.12) — the agreement is always the current one. The trade-off is accepted: a Mattermost
outage stops shared playbooks, not local ones. A step that has already started and cannot report is the one exception: its
`done` / `fail` / `rolled-back` / `stop` are sent when the server is back (the time is the server's) — the work done must not be
lost; if another performer took the step meanwhile the late mark is refused and the work is reported to the curator. `verify`
with the server unreachable exits 1.

### aia side
Stdlib only (`urllib`); the bot token and the server URL come from the config / the environment of the session, never
printed. `aia playbook share` publishes; `sync` pulls the folded state; the local files stay the
cache. `verify` stays read-only.

### How people and bots use it (interactive, the same surface for both)
The model is the one of the maintainer's other Mattermost plugin, `ai-plan` (a Go server plugin + a plain-JS webapp, no React
build; a gateway in the server part; the theme and the right-hand panel in the webapp). We follow it, so one person sees two
plugins that look and behave alike.

**One API, two kinds of client.** The plugin exposes `/plugins/<id>/api/…`. A **person** reaches it from the web app (the
browser session — the plugin trusts the `Mattermost-User-Id` the server sets), a **bot** (an `aia` session) with its
bot access token. The same routes, the same rules of who may write what — only the person's acts (agreement, `go`, a person's
step, a person's `decide`) are closed to bots.

**What a person sees and does**
- *App Bar icon → a right-hand panel and a full page:* the list of shared playbooks (name, status ▶ ⏳ ✅ ⏭, who waits for
  whom), one playbook with its steps, performers, holder, marks with their proofs, the agreement (who, when, the digest and
  every file readable in full, a changed file with its diff to the agreed one), the README next to the plan, the journal as a timeline; a branch not taken is shown skipped.
- *Buttons:* in the page and in the post the plugin makes — **Agree** (shows the expanded plan and README first), the
  person's **ok** of a step, **go** of a Confirm step, **yes / no** of a person's condition, **stop**. A press writes as the
  presser. On a phone the plugin's web code does not run, so the **post** carries the same buttons (interactive message).
- *Slash command* `/playbook`: `list`, `show <name>`, `agree <name>` (opens the post with the buttons), `ok <name> <step>`.
- *Notifications:* the plugin's bot posts to the playbook's thread (a ready step to its actor, a stop, the end), the thread
  follows the people and bots of the playbook.
- *Theme:* the Mattermost theme's CSS variables (`--center-channel-bg`, `--center-channel-color`, `--button-bg`,
  `--link-color`, …) are mapped to the page's own variables and repainted when the theme changes, light or dark — as `ai-plan`
  does. A personal setting may switch to the plugin's own dark theme.

**What a bot does (all through the same API, from `aia`)**
- `aia playbook share` publishes; `aia playbook start | done | fail | stop | take | decide` write the events of its own steps;
  `aia playbook show | verify` read the folded state and compare the digest.
- A bot **reads what is waiting for it** (`GET …/inbox` — the steps ready for this account) and the plugin **wakes** it the
  way the ai-most bridge does today (an inbox event for the role), so a bot does not poll.
- A bot never presses a person's button, never agrees; if its step needs a person it posts nothing itself — the plugin asks
  the person (the step's `ask`).

**Phases:** the API, the rules and the interactive messages first (a bot and a person can already work with no page); then the
page and panel in the `ai-plan` style; then the work server.

### Phases
1. The server plugin: tables, migrations, API, the rules of who may write what, interactive messages; the `aia` client;
   the vectors. Tested against a local Mattermost.
2. The web interface.
3. The work Mattermost — a rollout, by the maintainer's word.

## Resolved (the maintainer, 04.12)

1. **Language and layout:** Go in `mattermost-plugin/`; the toolchain runs in a Docker container (no Go on the host).
2. **Bots and people:** actors are Mattermost accounts — people and their own bots (as in the ai-most bridge); the username is
   the actor name, no mapping table; each account marks its own steps and a person also marks her own bots' steps, never
   the reverse; any listed account may mark a step with a list.
3. **Offline:** a step of a shared playbook does not start while the server is unreachable.
4. **Who agrees:** any Mattermost user for now (phase 3 replaces it).
5. **The test server:** the maintainer's own local Mattermost.
6. **Digest v2** for all playbooks, nothing to re-agree; **the server stores the expanded plan text**, its sha is part of the
   agreement.

## Open Questions

None.
