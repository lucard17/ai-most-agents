# Tasks: plan-person-ok-chat

Code starts after the bridge session's brief and the maintainer's word of 01.12 (the mode: OpenSpec change and a Draft
MR at once).

## 1. The person's answer through the chat
- [x] 1.1 A red run first: asking a person's step through the bridge writes its `done` into the local journal
      (author the person, `via` chat); a press of no and an expiry mark nothing; a session's step is refused without
      a post; no bridge — the terminal route is named; an edit while asked marks nothing (`tests/test_plan.py`, Person)
- [x] 1.2 `plan.ask_step`: `aimost confirm --spec - --timeout <plan.ask_timeout>`; exit codes 0/1/2 are the press —
      yes / no / no answer; a step ok is written by `person_ok(via="chat")`, a condition by `decide(via="chat")`;
      a press of no decides a condition (`tests/test_plan.py`, PersonCondition)
- [x] 1.3 `main()` wiring for `ask <name> <n>`, module docstring, `skills/agreed-plan/SKILL.md`
- [x] 1.4 `tools/mutations-plan.json`: six lines, each a KILL (guard of the person's actor, the expired answer, the
      declined step, the wait window, the yes/no swap, the recorded `via`); the answer branches are one press map so
      each guard has a single mutation point
- [x] 1.5 Spec delta (`specs/plan/spec.md`) for the two requirements
- [x] 1.6 Re-pinned nine pre-existing mutation lines whose patterns rotted in the source since carry-marks (the
      mutation step never ran on CI, so the rot was invisible); each repaired line kills a real existing test
