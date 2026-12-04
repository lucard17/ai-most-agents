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

### Tables (sketch)
- `playbook(name, title, repo, case_path, created_at, created_by)`
- `agreement(playbook, digest, entries_json, agreed_by, agreed_at, via)` — `entries_json` is the list of entries of the
  digest (key → sha256), so a mismatch can be said per file.
- `event(id, playbook, step, ev, actor, via, sha, proof, why, at)` — append-only; no update, no delete.
The fold (marks per step) is computed by the plugin from `event` + the current `agreement`, with the same rules as the
local fold.

### One fold, two languages — the shared test vectors
The local fold is Python; a plugin is Go. Two implementations of the same rules drift. The rules live as **JSON test
vectors** in the repository (`tests/vectors/fold/*.json`: events in, marks out), run by both the Python tests and the
plugin's Go tests; a change to the rules is a change of the vectors first.

### Who may write what (the part that makes it safe)
- **Agreement:** only a **person** (a Mattermost user who is not a bot) — through the interface or the button of an
  interactive message. The API refuses an agreement from a bot account or from an access token of an agent. This is what
  keeps an agent from agreeing to its own plan.
- **Marks** (start, done, fail, stop, take, decide): by the bot account of the actor, and only for a step whose `who`
  includes that actor; a person's step — only by that person (the press of the button).
- The identity is the account the Mattermost server authenticated; the plugin never trusts a name in the request body.

### Autonomy is kept
A local playbook never talks to the server. A shared one does; if the server is unreachable `start` of a step falls back
to the **cached agreement** (the digest is deterministic — a cached digest that matches the files is as good as the
server's) and the journal is queued locally and sent when the server is back. The queued marks are flagged as late. A
shared playbook that has never been fetched cannot start offline.

### aia side
Stdlib only (`urllib`); the bot token and the server URL come from the config / the environment of the session, never
printed. `aia playbook share` publishes; `sync` pushes the queue and pulls the folded state; the local files stay the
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

## Open questions (the maintainer answers before the «да»)

1. **Language and layout.** A Mattermost server plugin must be Go (the webapp part — React). The repository was «Python
   without dependencies»: it gets a `mattermost-plugin/` directory with its own toolchain, built and released separately.
   Accept? (needs a Go toolchain on this machine)
2. **Bots.** One bot account per role (as the ai-most bridge already has) writes the marks of that role; the plugin
   learns the bot-to-actor mapping from the bot's username. Accept, or a token per `aia` session?
3. **Offline.** Start from a cached agreement and queue the marks — as proposed — or refuse to start without the server?
4. **Who agrees.** Any Mattermost user, or only the users named by the playbook / a list in the plugin settings?
5. **The test server.** The local Mattermost team edition (the maintainer's own) as the test target — confirmed? The
   plugin upload needs the system admin.
