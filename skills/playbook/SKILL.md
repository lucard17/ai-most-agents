---
name: playbook
description: Work by an agreed playbook — draft a playbook of an important, easily checked piece of work across sessions (steps, who, done when, if not), get the person's one agreement, then do your steps without asking, with a proof for each, and the tool hands the work over. Use on "playbook", "agreed plan", "/playbook", when the tool tells you "playbook X, step N is yours", or before multi-session work where every step's success can be checked. Also the person's `/playbook agree …` and `/playbook autorun …`: the hook has already applied it — relay its line.
argument-hint: "[agree <playbook> [<step>|<if> yes|no] | autorun <concept> [off] | free]"
---

# Playbook — one agreement, then no questions between steps

`aia` is this plugin's CLI. A playbook is `{data}/playbooks/<name>/plan.md` (`aia playbook show <name>` prints it with
the marks; the file inside kept the old name). The working mode below is in force for the conversation this skill was
invoked into; `/playbook free` (the person types it) ends the mode there — from then on ask as you usually do. Nothing
about the mode is stored: it lives in this conversation only.

## The working mode
- While a playbook is agreed and you are working it: run its steps **without asking the person between steps** — the
  agreement was the confirmation. A merge, a rollout or a production write included when a step names it.
- Anything the playbook does not say (another merge request, another host, an extra change): **do not do it** —
  `aia playbook stop <name> <N> --why "…"` and ask the person with a button (AskUserQuestion, or the bridge).
- Done with the playbook, or `/playbook free`: back to ordinary confirmations for everything.

## The person's command (relay, do nothing else)
`/playbook agree <playbook>` (and the old `/agree …`, deprecated for one release) is applied by the plugin's
`UserPromptSubmit` hook, from the person's own prompt: its result is in this turn's context as a line starting with
`⚙️ /playbook agree:` (or `⚙️ /agree:` for the alias). **Relay that line in one or two lines and do nothing else** —
do not call tools, do not start steps yourself: the tool tells the next actor (you too, if the step is yours). No such
line in the context — the hook did not run (the plugin is not enabled here, or the text did not come from the person's
prompt). Say so and do nothing: an agreement only counts when the person types it.

`/playbook autorun <concept> [off]` is the same kind of command (its line starts with `⚙️ /playbook autorun:`): the person
agrees once that a concept — with its scripts — may start runs without them, or withdraws it. Relay it and do nothing else.

## Drafting (any session)
1. `aia playbook new <name>`, then fill the table: every step has an actor (a session name, a role, or a person),
   `After` (what it waits for), **a checkable "Done when"** (a number, a link, a `command`, CI green, merged, returns
   200) and `If not` (`fix <N>`, `rollback`, `stop`). Work whose steps cannot be checked is not for a playbook.
2. `aia playbook check <name>` until it is clean.
3. Ask the person to agree: show it (`aia playbook show <name>`) and say "type `/playbook agree <name>`", or
   `aia playbook ask <name>` (the chat button, with the bridge). Do not agree for the person — there is no such command (the one exception is a run inside a standing agreement, below).
4. A person's step is the person's to mark: they type `/playbook agree <name> <step>` where the playbook's journal
   lives, or the waiting session runs `aia playbook ask <name> <step>` — the person answers with a chat button and the
   answer is written into the playbook's own journal (this is how a playbook running on another machine gets its
   person's marks). A declined or expired ask marks nothing.

## Blocks, conditions, loops, recovery (the second format)
For work that does not fit a table row write the playbook as blocks: a `## Proposal` (**Why.** **What changes.** **What
does not change.** **Risks.** **Rollback.**) and a fenced ```` ```plan ```` block (the fence kept its name):
```
step <id> [confirm]
  who:  <actor>          after: <ids>          within: 30m
  require  <check before acting — not met: aia playbook stop <playbook> <id> --why "require: …">
  do       <hosts, files, commands>
  ensure   <checkable result: a number, a `command`, a link, a state>
  else     fix <N> (rounds of fixing THIS step) | rollback (<how>) | stop | run <recovery id>
if <id>: <checkable condition>   (who/after; then <body>; otherwise <body>)
for <var> in <items> [confirm]:  <body>   → steps <id>[<item>]; after: <id> waits for every iteration
recovery <id>                     runs only from `else run <id>`; the playbook stops after it
noreturn <step id>                past it no `else rollback` — the way back is a recovery
```
A reusable playbook: a **concept** with `${NAME}` and the **values** of one case (`NAME=value`, `#` comments) —
`aia playbook new <case> --concept <file> --values <file>` (read in place: the agreement is of the two files; an edit
of the concept withdraws every case built on it). Hosts and addresses go into the values, never into the concept.
`${PLAN}` is built in: the name of the case.
Shared text (an access check every host move needs) lives in one file, pulled in by a `# include: <path>` line of the
concept: the text is spliced in at that line before the values are substituted, and its sha256 joins the agreement — an
edit of the fragment withdraws the agreement of every case that includes it. Depth 1: a fragment may not include. A
case folder (`values.env` + `README.md`, agreed together): `aia playbook new --case <dir>`, `aia playbook render
--case <dir>`. Every other file of the folder (a `scripts/` directory) is agreed too, as `file:<path>`: an edit, an added
or a removed script withdraws the agreement; `result.md`, logs and bytecode are not part of it, symlinks are refused.
A concept named `plan.md` in its own folder agrees the files beside it too (`work-plans/<plan>/scripts/`, as
`concept-file:<path>`, `runs/` excluded): an edit, an added or a removed file withdraws the agreement of every case of it.
A concept with another name owns no folder — `check` warns, and the neighbours are not agreed.
A step that runs a script starts with `aia playbook verify <case>` (read-only, exit 0 only while the files match).
`aia playbook show <name>` prints the expanded playbook before the agreement — show it to the person in full.

A step may name several performers (`Who: a, b` — any of them may do it): the first to `start` holds it, only the holder
marks it; if the holder is gone another listed performer runs `aia playbook take <playbook> <n> --why "<…>"` (check what
was already done before repeating anything; a Confirm step asks the person's go again).

A condition: its actor checks it and answers once — `aia playbook decide <playbook> <if> yes|no --proof "<…>"`; a
person's condition — the person types `/playbook agree <playbook> <if> yes|no`, or the waiting session runs
`aia playbook ask <playbook> <if>` and the person presses ✅/❌ (no press decides `no`; no answer marks nothing). The
branch not taken is skipped.

## A concept the person agreed to once (autorun)
A concept may carry an `autorun:` block in its own text, outside the table and the fence:
```
autorun:
  by:     <bot role>, <bot role>
  values: HOST in (host-a, host-b); SERVICE matches /[a-z-]+/; REASON any
  limit:  3 per 1d
```
The block is allowed only in a concept named `plan.md` in its own folder. Every value the concept uses must be named in `values:`; a value stands only in `do`, `ensure` and `require` (never in who,
after, within, for, if, else, confirm, a table cell other than Done-when, the title), and its characters are
`[A-Za-z0-9._:/@,=+-]` (a space only in a value of an explicit `in (…)` list). `aia playbook concepts` lists the concepts, `aia playbook show concept <name>` prints what
the person agrees to. The person gives the standing agreement once — `/playbook autorun <name>` (and `off` to withdraw it);
an edit of the concept, an include or a file beside it withdraws it. You cannot give it, and the person's verb is refused from a session that has a role or runs in the background.

If you are a named bot session whose **role** is in `by:` (any other session — or a person — uses the ordinary `new --case`) and a trigger woke you: write the run folder with **only**
`values.env` (a `# concept: <path>` line and the values; the reason of the run is a value too — no README, no other file),
then `aia playbook new --case <dir> [--json]`. Exit 0 — the run is agreed by the standing agreement (the person is told in one
line) and you start its steps at once, as in "Doing a step". Exit 3 — a draft: the reason is printed (out of bounds, limit
reached, not listed, no standing agreement); the person agrees it as any run, and you do not start it. Exit 1 — refused.
A person's step or a Confirm go inside such a run still waits for the person.

## Doing a step (the actor)
- When the tool says "playbook <name>, step N is yours": `aia playbook start <name> <N>`. It refuses outside the
  agreed playbook, before the steps it waits for, or if the step is not yours — then do nothing and say so.
- Inside the step do exactly what it says **without asking the person**. Do not ask "shall I go on?" between steps.
- Anything the step does not say: **do not do it** — `aia playbook stop <name> <N> --why "…"` and ask the person with
  AskUserQuestion.
- Done: `aia playbook done <name> <N> --proof "<link, number, output>"` — the tool tells the next actor itself.
- Failed: `aia playbook fail <name> <N> --why "…"` — it follows the step's `If not` (fix and start again, roll back
  and then `--rolled-back`, or stop).

## Curating a playbook (the session named in `Curator:`)
You do no steps. You get every mark and every stop, and `aia playbook watch` tells you about steps running longer than
their `Within`. A step overdue: ask its actor what is going on (`aimost inbox put` / its pane); no answer by the next
notice — bring it to the person. A stop: find the cause (`aia playbook show`, the proofs, the actor's output) and bring
the person the options with AskUserQuestion — "edit it and agree again" (draft the edit yourself) or "leave it stopped".
Keep one status post in its thread, edited in place. You cannot agree, start or mark steps — the tool refuses.

A step marked `Confirm`: `aia playbook start` asks the person for the go first; without the bridge the person types
`/playbook agree <playbook> <n>`.

An edit of `plan.md` after the agreement withdraws it: every start is refused until the person agrees again.
