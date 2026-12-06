# Playbook — delta for `playbook-mattermost`

## MODIFIED Requirements

### Requirement: The digest of the agreement (v2)
The digest of every playbook SHALL be v2: keys by repository-root path, no absolute path in the line, file content as git's
filters produce it. A plan without includes and a case folder without extra files digest to the re-pinned v2 value; an
agreement of v1 reads as not agreed. A file outside any repository SHALL be refused for a shared playbook.

## ADDED Requirements

### Requirement: A playbook may be shared through the Mattermost plugin
A shared playbook SHALL keep its agreement, expanded plan text and journal in the plugin's tables; a local playbook SHALL
keep working with no server. While the server is unreachable a step of a shared playbook SHALL NOT start; the `done` / `fail`
of a step that had already started SHALL be sent when the server is back.

#### Scenario: the server is down
- **WHEN** a shared playbook's next step is about to start and the server does not answer
- **THEN** `start` is refused saying the server is unreachable, and a local playbook on the same machine still starts
Test: `tests/test_plan_shared.py`

### Requirement: The whole playbook is readable in Mattermost
The plugin SHALL store a copy of every agreed file (concept, values, README, includes, `file:` and `concept-file:` entries) per
version and SHALL show the expanded plan with every step, the README and each file in full; a changed file SHALL be shown next
to the agreed version with the difference. The agreement digest SHALL be the digest of the stored copies.

#### Scenario: a script changed after the agreement
- **WHEN** `scripts/move.sh` of an agreed shared playbook is edited and shared again
- **THEN** the page shows the agreed `move.sh`, marks the new one as different with the line diff, and the playbook is not
  agreed until the person agrees again
Test: plugin tests against a live local Mattermost

### Requirement: The agreement is the person's, and only a person's
The plugin SHALL accept an agreement only from a Mattermost account that is not a bot, in a web or mobile client session
(not a personal access token), or from the button of its own interactive message whose content it reads from its database.
It SHALL refuse a second `share` of a playbook that has an agreement.

#### Scenario: a bot agrees
- **WHEN** a bot account posts an agreement for a playbook
- **THEN** the plugin refuses it
Test: plugin tests against a live local Mattermost

### Requirement: Marks are written by the step's actor, with server-computed digests
A mark SHALL be accepted only from the account whose username is the step's actor, or from the person who owns that bot, after the server validated the
transition; `sha` and `sfp` SHALL be computed by the server, never taken from the request. The journal SHALL have no update
and no delete route.

### Requirement: A shared start compares the files
Every shared `start` and `decide` SHALL recompute the digest from the checkout and refuse naming the file when it differs from
the server's agreement entries.

### Requirement: A changed text may be re-shared as a new version
A `share` of a changed text for an agreed playbook SHALL create a new version, end the old agreement, and carry marks by the
server-computed `sfp`.

### Requirement: The digest is the same on every machine
The agreement digest SHALL NOT contain an absolute path, and SHALL be computed from the repository-root path and the git
blob of each file.

#### Scenario: the same files in two places
- **WHEN** two checkouts of the same commit under different paths compute the digest
- **THEN** both are equal
Test: `tests/test_plan_blocks_run.py`
