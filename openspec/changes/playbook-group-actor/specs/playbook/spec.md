# Playbook — delta for `playbook-group-actor`

## ADDED Requirements

### Requirement: A step may name several performers
`who:` of a step MAY list several performers (`who: a, b`); any listed performer MAY start the step once it may start, and
the journal SHALL record who did. A step with one name SHALL behave, and a playbook without a list SHALL digest, exactly
as before. `check` SHALL refuse an unknown name, a duplicate (a session and its role included), an empty element, a list of persons
and a list that mixes a person with actors. A step with a list SHALL have one holder — the performer whose `start` the
journal records first — and only the holder SHALL mark it.

#### Scenario: either of two performers starts
- **WHEN** step 2 has `who: ai-most, devops` and `devops` runs `aia playbook start <name> 2`
- **THEN** the step starts, the journal names `devops`, and a later `start` by `ai-most` is refused naming `devops`
Test: `tests/test_plan_blocks_run.py` (Group)

### Requirement: A started step can be taken over
`aia playbook take <name> <n> --why "<…>"` SHALL let another listed performer take a started or rolling-back step (a Confirm
step then needs the person's go again; a waiting, done, stopped or skipped step is refused): the journal records
`from`, `by` and `why`, the previous owner's later marks are refused, and the previous owner and the curator are told. The
agreement is untouched.

#### Scenario: the owner is gone
- **WHEN** `ai-most` started step 2 and `devops` takes it with `--why "session died"`
- **THEN** `devops` can mark it done, and `ai-most`'s `done` is refused as "step 2 is now devops's"
Test: `tests/test_plan_blocks_run.py` (Group)
