---
name: ask
description: Ask the owner a question — one decision at a time, full names and consequences, in the place the bridge chooses (the terminal question dialog or a chat card); the answer comes as an `answer` event. Use on "/ask", "ask the owner", or when the owner's decision is needed.
---

# /ask — ask the owner questions the owner can answer

The argument is the topic to ask about; none — take what waits for the owner's decision in this conversation and in
the work home's `context.md` (open question cards: `aimost post --open-asks`). Resolve the role: `AIMOST_ROLE` if
set, else this session's name (its `/rename` title).

## Before asking

1. **Do not ask what can be read.** Code, docs, plan, logs, memory — read them. Ask only a decision of the owner: a
   correction of the owner's rule, a risk, a price, a disagreement with an agreement.
2. **One decision per question** (the owner's rule). Several decisions — ask one, the next after the answer; the
   owner asked for "all at once" — several `parts` of one card.
3. **Check understanding.** When the question rests on a guess about what the owner meant, say in one line what
   follows: what changes and what does not. Do not ask by buttons what reading can check.
4. **Ask as soon as the need is known.** A decision of the owner that holds a step or a piece of work — lifting flags,
   putting something back in service, a production action, a window, confirming a precondition — is asked with a card
   (`AskUserQuestion` in `cli`/`auto`, `aimost post --ask` in `chat`) at once, as soon as it is known the step will
   need it: do not wait for other preconditions (catch-up, acceptance, the window) and do not write in the thread
   "waits for the owner's word" — that is not a question: without a card the owner does not see it. If the question
   can only be asked later — name when exactly it will be asked.
5. **A wait is a decision, not a status.** Before reporting «waiting for a window / until morning / for a reset»:
   name the rule you are waiting on and the goal (`Цель:` in `focus.md`); if the rule, the window or the limit
   contradicts the owner's goal now — say so plainly, propose a bypass or ask the owner with a card at once. After
   an action with a premise (stopped X to get effect Y) — measure the effect: did not confirm — put it back and say
   so. A watcher goes on the result event (job finished), not on an intermediate object (unit stopped, process gone).
   If the wait is justified, write it in `focus.md` as a control date `Проверить: YYYY-MM-DD HH:MM — what` — the
   dispatcher brings it back when due (`docs/self-check.md`).

## How to put a question — the place decides

Where to ask is decided by the session's mode and the bridge's ask guard: `aimost inbox mode <role>` prints it
(`cli` — the terminal; `chat` — chat; `auto` — where the owner spoke last). The guard refuses the wrong place and
prints the exact command — follow its message.

- **The terminal** (`cli`, or `auto` when the owner spoke in the terminal) — the `AskUserQuestion` tool: 1–4
  questions, the recommended option first with `(Recommended)` in its label, what happens and what it risks in the
  description of every option. The bridge mirrors the dialog into chat as a card itself — do not post a second card.
  End the turn after the dialog.
- **Chat** (`chat`, or `auto` where the owner's latest word is in chat) — a card with buttons:
  `aimost post --via <via> --thread <thread> --to <owner> --ask <spec>.json` (the guard's refusal names the
  connection, the thread and the login; no thread — `--channel <role channel> --new-thread`, or the direct message
  with no `--channel`/`--thread`). Write the spec into the work home with the Write tool:

  ```json
  {"context": "…",
   "parts": [{"title": "<the question>",
              "options": [{"label": "<short label> (Recommended)", "text": "<what happens, cost, rollback>"},
                          {"label": "<other option>", "text": "…"}],
              "rec": 1}]}
  ```

  Then **end the turn**: the answer arrives into the inbox as an `answer` event (the bridge wakes the session).

## How to word a question

- The question — one sentence with full names, no internal codes, plain words: what is asked and why now.
- `context` — 2–4 lines: what is established (numbers, links, `file:///…` paths in backticks), what is decided, what
  is not. The card is checked: the first line ≤200 characters, a paragraph ≤350 — no wall of text; lists as lists.
  No absolute personal paths in a chat card.
- Each option — a label ≤40 characters; its meaning in 2–3 sentences: what will happen, what we risk, how to roll
  it back. No empty yes/no without consequences.
- A question to the owner is not left in the text of the answer: buttons only.

## After the answer

- Act on the answer at once and write the decision where it lives (the work home's `context.md`, the task, the plan).
- The question lost its point — `aimost post --cancel <ask-id> "<why>"`; do not leave it hanging.
- Open question cards of this role: `aimost post --open-asks`.
