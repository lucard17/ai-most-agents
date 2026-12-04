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

### The plan text lives on the server
The server cannot see the files (they are in git) but it must know the steps (who, order, recovery, loops, conditions) to
fold marks and to check "this step is yours". `share` sends the **expanded plan text** and the digest entries; the person
agrees to **that text** (its sha256 is part of the agreement, next to the entries); a second `share` after an agreement is
refused (a new agreement needs the person again). The server parses the text itself — a port of the parser
(`plan_format`, `plan_blocks`: loops, `if`, `after`, recovery) — which is the largest item of phase 1.

### Tables (sketch)
- `playbook(name, title, repo, case_path, text, text_sha, created_at, created_by)`
- `agreement(playbook, digest_v2, entries_json, text_sha, agreed_by, agreed_at, via)` — `entries_json`: key (path from the
  repository root) → sha256, so a mismatch is named per file.
- `event(id, playbook, step, ev, actor, via, sha, sfp, value, proof, why, ts, at)` — append-only; `ev` covers start, go,
  done, fail, rolled-back, stop, take, decide, skip, approve; no update, no delete (the plugin has no such route; the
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
An actor is a Mattermost account: a person or a bot (every person has their own bots, as in the ai-most bridge — decided
04.12). The **username** of the authenticated account is the actor name in `who:`; there is no mapping table. A step is
marked only by the account whose username is its `who` (a person's step — by that person). Two sessions that share one bot
share its name — the same as a role today.

### Who may write what (the part that makes it safe)
- **Agreement:** only a **person** — an account that is not a bot, in a **web or mobile client session**, never a personal
  access token or an agent's credential (the plugin checks the session type, so a person's token left in an agent's
  environment cannot agree); through the interface or the button of an interactive message. The button is not trusted: the
  post must be the plugin's own, and the content (playbook, digest, step) is read from the database by id, never from the
  button's `context`; otherwise a bot could post its own button with a forged context and a person would press it.
- **Marks:** by the account that is the step's actor (see above); the server validates the transition itself.
- The identity is the account the Mattermost server authenticated; the body of a request is never trusted for it.
- Any Mattermost user may agree (decided 04.12) — for the work server, phase 3 **replaces** this with the agreeing users named
  by the playbook or the plugin settings; a work rollout is not done before that rule exists.

### Autonomy is kept
A local playbook never talks to the server and works exactly as today. A shared one does: while the server is unreachable
a step does not start (decided 04.12) — the agreement is always the current one. The trade-off is accepted: a Mattermost
outage stops shared playbooks, not local ones. A step that has already started and cannot report is the one exception: its
`done` / `fail` is sent when the server is back (the time is the server's) — the work done must not be lost.

### aia side
Stdlib only (`urllib`); the bot token and the server URL come from the config / the environment of the session, never
printed. `aia playbook share` publishes; `sync` pulls the folded state; the local files stay the
cache. `verify` stays read-only.

### Interface (phase 2)
A page of the plugin in the Mattermost web app: the list of shared playbooks, one playbook with its steps, the performers,
the marks with their proofs, who waits for whom, the agreement and a button for the person's steps. Interactive messages
(buttons in a post) for the person's ok and the agreement come in phase 1.

### Phases
1. The server plugin: tables, migrations, API, the rules of who may write what, interactive messages; the `aia` client;
   the vectors. Tested against a local Mattermost.
2. The web interface.
3. The work Mattermost — a rollout, by the maintainer's word.

## Resolved (the maintainer, 04.12)

1. **Language and layout:** Go in `mattermost-plugin/`; the toolchain runs in a Docker container (no Go on the host).
2. **Bots and people:** actors are people and their bots, each person has their own — the same as the ai-most bridge; the
   username is the actor name (no mapping table).
3. **Offline:** a step of a shared playbook does not start while the server is unreachable.
4. **Who agrees:** any Mattermost user for now (phase 3 replaces it).
5. **The test server:** the maintainer's own local Mattermost.
6. **Digest v2** for all playbooks, nothing to re-agree; **the server stores the expanded plan text**, its sha is part of the
   agreement.

## Open Questions

None.
