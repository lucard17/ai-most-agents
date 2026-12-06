# Playbook — delta for `playbook-autorun`

## MODIFIED Requirements

### Requirement: Only the person agrees, to exact content
A session SHALL NOT write an agreement, with one exception: `aia playbook new` writes the `approve` of a run that is inside a
current standing agreement of its concept (`via: autorun`, `by: <the bot>`, `standing_by: <the person>`); nothing else writes
an agreement. The standing agreement itself SHALL be given only by a person (`/playbook autorun <concept>`).

## ADDED Requirements

### Requirement: A concept may be agreed to run on its own, inside bounds
A concept MAY carry an `autorun:` block (`by:`, `values:`, `limit:`); `check` SHALL refuse it when a value the concept uses is
not bounded. Only the person SHALL give the standing agreement (`/playbook autorun <concept>`), and an edit of the concept,
an include or a file beside it SHALL withdraw it.

### Requirement: A run within the bounds is agreed by the standing agreement
A run created by a named bot session whose role is listed in `by:`, whose folder holds only `values.env`, with every value
within the bounds (safe alphabet, placeholders only in do/ensure/require, the parsed skeleton equal to the concept's) and the
limit not reached, SHALL be agreed with
`via: autorun` and SHALL start without the person; otherwise it SHALL stay a draft with the reason. A person's step inside such
a run SHALL still wait for the person.

#### Scenario: a repair starts on its own
- **WHEN** the concept `restart-service` is agreed to autorun with `SERVICE in (api, worker)`, `by: l17-devops`, `limit: 3 per 1d`
  and `l17-devops` creates a run with `SERVICE=api`
- **THEN** the run is agreed by autorun and `l17-devops` starts its first step at once; the person gets one notice

#### Scenario: outside the bounds
- **WHEN** the same bot creates a run with `SERVICE=db`
- **THEN** the run is a draft: "out of bounds: SERVICE=db is not in (api, worker)"
Test: `tests/test_plan_autorun.py`
