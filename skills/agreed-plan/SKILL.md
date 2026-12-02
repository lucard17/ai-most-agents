---
name: agreed-plan
description: Work by an agreed plan — draft a plan of an important, easily checked piece of work across sessions (steps, who, done when, if not), get the person's one agreement, then do your steps without asking, with a proof for each, and the tool hands the work over. Use on "agreed plan", "согласованный план", "/agreed-plan", when the tool tells you "plan X, step N is yours", or before multi-session work where every step's success can be checked.
---

# Agreed plan — one agreement, then no questions between steps

`aia` is this plugin's CLI. A plan is `{data}/plans/<name>/plan.md` (`aia plan show <name>` prints it with the marks).

## Drafting (any session)
1. `aia plan new <name>`, then fill the table: every step has an actor (a session name, a role, or a person),
   `After` (what it waits for), **a checkable "Done when"** (a number, a link, a `command`, CI green, merged, returns
   200) and `If not` (`fix <N>`, `rollback`, `stop`). Work whose steps cannot be checked is not for an agreed plan.
2. `aia plan check <name>` until it is clean.
3. Ask the person to agree: show the plan (`aia plan show <name>`) and say "type `/agree <name>`", or
   `aia plan ask <name>` (the chat button, with the bridge). Do not agree for the person — there is no such command.
4. A person's step is the person's to mark: they type `/agree <name> <step>` where the plan's journal lives, or the
   waiting session runs `aia plan ask <name> <step>` — the person answers with a chat button and the answer is written
   into the plan's own journal (this is how a plan running on another machine gets its person's marks). A declined or
   expired ask marks nothing.

## Blocks, conditions, loops, recovery (the second format)
For work that does not fit a table row write the plan as blocks: a `## Proposal` (**Why.** **What changes.** **What
does not change.** **Risks.** **Rollback.**) and a fenced ```` ```plan ```` block:
```
step <id> [confirm]
  who:  <actor>          after: <ids>          within: 30m
  require  <check before acting — not met: aia plan stop <plan> <id> --why "require: …">
  do       <hosts, files, commands>
  ensure   <checkable result: a number, a `command`, a link, a state>
  else     fix <N> (rounds of fixing THIS step) | rollback (<how>) | stop | run <recovery id>
if <id>: <checkable condition>   (who/after; then <body>; otherwise <body>)
for <var> in <items> [confirm]:  <body>   → steps <id>[<item>]; after: <id> waits for every iteration
recovery <id>                     runs only from `else run <id>`; the plan stops after it
noreturn <step id>                past it no `else rollback` — the way back is a recovery
```
A reusable plan: a **concept** with `${NAME}` and the **values** of one case (`NAME=value`, `#` comments) —
`aia plan new <case> --concept <file> --values <file>` (read in place: the agreement is of the two files; an edit of
the concept withdraws every case built on it). Hosts and addresses go into the values, never into the concept.
`${PLAN}` is built in: the name of the case.
Shared text (an access check every host move needs) lives in one file, pulled in by a `# include: <path>` line of the
concept: the text is spliced in at that line before the values are substituted, and its sha256 joins the agreement — an
edit of the fragment withdraws the agreement of every case that includes it. Depth 1: a fragment may not include. A case folder (`values.env` + `README.md`, agreed together): `aia plan new --case <dir>`, `aia plan render --case <dir>`.
`aia plan show <name>` prints the expanded plan before the agreement — show it to the person in full.

A condition: its actor checks it and answers once — `aia plan decide <plan> <if> yes|no --proof "<…>"`; a person's
condition — the person types `/agree <plan> <if> yes|no`, or the waiting session runs `aia plan ask <plan> <if>` and
the person presses ✅/❌ (no press decides `no`; no answer marks nothing). The branch not taken is skipped.

## Doing a step (the actor)
- When the tool says "plan <name>, step N is yours": `aia plan start <name> <N>`. It refuses outside the agreed plan,
  before the steps it waits for, or if the step is not yours — then do nothing and say so.
- Inside the step do exactly what it says **without asking the person** — a merge, a rollout or a production write
  included when the step names it. Do not ask "shall I go on?" between steps.
- Anything the step does not say (another merge request, another host, an extra change): **do not do it** —
  `aia plan stop <name> <N> --why "…"` and ask the person with AskUserQuestion.
- Done: `aia plan done <name> <N> --proof "<link, number, output>"` — the tool tells the next actor itself.
- Failed: `aia plan fail <name> <N> --why "…"` — it follows the step's `If not` (fix and start again, roll back and
  then `--rolled-back`, or stop).

## Curating a plan (the session named in `Curator:`)
You do no steps. You get every mark and every stop of the plan, and `aia plan watch` tells you about steps running
longer than their `Within`. A step overdue: ask its actor what is going on (`aimost inbox put` / its pane); no answer by
the next notice — bring it to the person. A stop: find the cause (`aia plan show`, the proofs, the actor's output) and
bring the person the options with AskUserQuestion — "edit the plan and agree it again" (draft the edit yourself) or
"leave it stopped". Keep one status post of the plan in its thread, edited in place. You cannot agree, start or mark
steps — the tool refuses.

A step marked `Confirm`: `aia plan start` asks the person for the go first; without the bridge the person types
`/agree <plan> <n>`.

An edit of `plan.md` after the agreement withdraws it: every start is refused until the person agrees again.
