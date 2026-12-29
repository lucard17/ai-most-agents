---
name: ask
description: Ask the owner a question with buttons in chat — a question card; record it in ai-plan when it is about a plan stage, post the card with `aimost post --ask`, then end the turn. The answer arrives in this session's inbox as an `answer` event. Use on "/ask", "$ask", "ask the owner", or when a decision of the owner is needed.
---

# /ask on Codex — ask the owner with a card

`aimost` and `aia` are on `PATH` (`~/.local/bin`). A Codex session has no question dialog that the owner can see in the
TUI: the built-in `request_user_input` / `request_user_input_async` tool answers `{"accepted":true}` and the question
hangs unseen (the owner does not see it, no card appears). A question to the owner goes to chat as a **card with
buttons** through the bridge, and the answer comes back into this session's inbox as an `answer` event (which wakes the
session).

## Before the question

1. **Do not ask what can be read.** Code, docs, plan, logs, memory — read them. Ask only a decision that is the owner's
   (an exception, a risk, a price, a disagreement with an agreement).
2. **One decision per question**; several decisions — parts of one spec (`parts`), not a list in the text.
3. **Check understanding** when the question rests on a guess about what the owner meant: say in one line what
   changes if the answer is X and what does not.
4. **Ask as soon as the need is known.** A decision of the owner that holds a step or a piece of work — lifting flags,
   putting something back in service, a production action, a window, confirming a precondition — is asked with a card
   (`aimost post --ask`) at once, as soon as it is known the step will need it: do not wait for other preconditions
   (catch-up, acceptance, the window) and do not write in the thread "waits for the owner's word" — that is not a
   question: without a card the owner does not see it. If the question can only be asked later — name when exactly
   it will be asked.
5. **A wait is a decision, not a status.** Before reporting «waiting for a window / until morning / for a reset»:
   name the rule you are waiting on and the goal (`Цель:` in `focus.md`); if the rule, the window or the limit
   contradicts the owner's goal now — say so plainly, propose a bypass or ask the owner with a card at once. After
   an action with a premise (stopped X to get effect Y) — measure the effect: did not confirm — put it back and say
   so. A watcher goes on the result event (job finished), not on an intermediate object (unit stopped, process gone).
   If the wait is justified, write it in `focus.md` as a control date `Проверить: YYYY-MM-DD HH:MM — what` — the
   dispatcher brings it back when due (`docs/self-check.md`).
5. **Format** (as the owner reads it): the question is one sentence, full names, no internal codes; `context` — 2–4
   lines, the first line ≤200 characters, a paragraph ≤350; each option — label ≤40 characters and meaning in 2–3
   sentences (what happens, what it costs, how to roll back); the recommended option first, its label ending
   `(Recommended)` and `"rec": 1` in the spec. No absolute personal paths (`~`, `/home/...`) in the card.
6. **A plan stage is blocked by the question** — record it in ai-plan first:
   `plan ask <plan>[/<stage>,<stage>…] "<question>" --option "…"… --rec "…" --cost "…"` → prints `<plan>/Q-<n>`.
   Then post the card with the sink so the press writes the answer into aiplan itself:
   `aimost post --ask <spec>.json --sink plan --ref <plan>/Q-<n>`. No stage — a plain card without `--sink`.

## Post the card

1. Write the spec file into your work home with the Write tool, e.g. `ask-<topic>.json`:

   ```json
   {"context": "…",
    "parts": [{"title": "<the question>",
               "options": [{"label": "<short label> (Recommended)", "text": "<what it does, cost, rollback>"},
                           {"label": "<other option>", "text": "…"}],
               "rec": 1}]}
   ```

2. Post it from a Bash call:

   ```bash
   aimost post --ask ask-<topic>.json
   ```

   - The role and the connection come from `AIMOST_ROLE` (your role); without `--channel` the card goes into the
     owner's direct message (the connection's `OWNER`), and the buttons are accepted from the owner — `--to <login>` is
     only needed outside a direct message. A role with its own bot posts in its chat thread;
     a role **without a bot** (a lead) posts through the connection's relay bot into the owner's direct message, signed
     `from session <role> · via relay …` — that is the normal way, the card and its buttons are the same.
   - `--thread <root>` — the thread of the matter (only a thread the role may post into; for a relay — a thread of this
     session in the owner's direct message). Not sure — omit: the card goes to the owner's direct message.
     `--new-thread` starts a new thread there.
   - `--ttl <hours>` — unanswered by then, the bridge cancels the card by itself; `--blocking` — the work stands
     without the answer (the card says so; use it when nothing can move on).
   - `--sink plan --ref <plan>/Q-<n>` — for a question recorded with `plan ask` (step 6 above).
   - The command prints the question id and the card as the owner sees it. Keep the id in your work home (`context.md`).

3. **End the turn at once**, with one line: "Question asked (<id>); the answer will come into the inbox — starting
   nothing that depends on it." After the card — no tool calls and no dependent work until the answer arrives.

## After the answer

- The answer comes as an inbox event (`answer`, with the question id); handle it as the owner's word and do what was
  asked. With `--sink plan` the press already wrote `aiplan answer` itself — do not repeat it; record the usual events
  of the stage (`plan log` / `start` / `done --effect`).
- The question lost its point — `aimost post --cancel <id> "<why>"`; a plan question — also
  `plan drop-question <plan>/Q-<n> --why "…"`.
- Open questions of this role: `aimost post --open-asks`; plan ones: `plan questions --plan <plan> --open`.
- Questions and their form are canonical in `~/p/mp/docs/agent-chat.md` (the owner's questions) and
  `~/p/mp/docs/agent-messages.md` (the shape of a message).
