# Playbook — delta for `playbook-mattermost`

## ADDED Requirements

### Requirement: A playbook may be shared through the Mattermost plugin
A shared playbook SHALL keep its agreement, expanded plan text and journal in the plugin's tables; a local playbook SHALL
keep working with no server. While the server is unreachable a step of a shared playbook SHALL NOT start; the `done` / `fail`
of a step that had already started SHALL be sent when the server is back.

#### Scenario: the server is down
- **WHEN** a shared playbook's next step is about to start and the server does not answer
- **THEN** `start` is refused saying the server is unreachable, and a local playbook on the same machine still starts
Test: `tests/test_plan_shared.py`

### Requirement: The agreement is the person's, and only a person's
The plugin SHALL accept an agreement only from a Mattermost account that is not a bot, in a web or mobile client session
(not a personal access token), or from the button of its own interactive message whose content it reads from its database.
It SHALL refuse a second `share` of a playbook that has an agreement.

#### Scenario: a bot agrees
- **WHEN** a bot account posts an agreement for a playbook
- **THEN** the plugin refuses it
Test: plugin tests against a live local Mattermost

### Requirement: Marks are written by the step's actor, with server-computed digests
A mark SHALL be accepted only from the account whose username is the step's actor, after the server validated the
transition; `sha` and `sfp` SHALL be computed by the server, never taken from the request. The journal SHALL have no update
and no delete route.

### Requirement: The digest is the same on every machine
The agreement digest SHALL NOT contain an absolute path, and SHALL be computed from the repository-root path and the git
blob of each file.

#### Scenario: the same files in two places
- **WHEN** two checkouts of the same commit under different paths compute the digest
- **THEN** both are equal
Test: `tests/test_plan_blocks_run.py`
