# Change (Draft): shared work as plans on the plan server

Status: **design only** — the model, what the plugin would ask of the plan server, and the questions for the chat
bridge. No code ships with this change; implementation starts after the server-side contract is agreed with the
`ai-plan` side.

## Why

A plan is marked where its journal lives. A plan of work shared between two machines — the maintainer's and a
teammate's — lives on one of them, so from the other there is nothing to read or mark; the person's route added for
local plans (`aia plan ask`, PR #4) asks through a bridge on the machine where the plan lives and reaches no one on
the other. People do not coordinate by reaching into each other's folders; they coordinate in a shared space. For
this tool the shared space is the chat plus the **plan server**: the state of the shared work lives there, every
machine reads and marks the same state, and a person's press lands in server storage from whichever machine they
happen to sit at. This is the maintainer's decision of 01.12; it explicitly names **no exceptions** for any machine,
including the maintainer's own.

## Model

- **A shared plan is a plan on the plan server.** The server already has the pieces this needs: an append-only event
  journal where every entry carries its author and channel (`via`: ui|cli|agent|chat), agents writing under their
  owner's account with a short agent name, and questions with answers that arrive from chat or CLI. The plugin becomes
  one more client of that state, never a second source of it.
- **The local aia journal stays the home of the role's own work** — context, notes, its own plans. Marks of a shared
  plan on a local machine are a cache of the server journal, not truth.
- **The plan's content stays in git** (the agreed file, folded by the existing digest). The server holds the **state**:
  the plan, one track per grouping, one stage per step with its actor, the marks, the answers. An answer is pinned to
  content by carrying the digest reference (`@sha8`) of the step it agrees to — a press agrees to what was agreed, not
  to whatever the step became after.
- **A person's step is confirmed through the server path only**: an open question on its stage; the person presses in
  chat from any machine; the answer is written to the server journal with the presser's account and `via = chat`.
  A presser who is not the addressee is refused unless the plan names them CONFIRMERS. No local shortcut, no
  machine-specific route — "works from anywhere" is the whole rule.
- **`aia plan ask` (the local chat confirmation, PR #4) stays** as the route for local plans — the role's own home,
  one machine, the person's session absent by definition. For a shared plan it does not duplicate the mechanism: it
  points at the open server question.

## What the plugin would do (draft, once the contract lands)

- `aia plan share <name>` — create the plan on the server from the agreed file: tracks and stages (step ids, actors,
  dependencies), an open question "mark step N done (content @sha8)?" per person's step. Re-share of an edited plan
  re-answers open questions against the new digest (the freshness rule already enforced locally, now on the server).
- `aia plan sync <name>` — push execution events (start, done with proof text, fails) as journal events under the
  agent name, and pull answers; every machine that syncs folds the same server events into the same marks, so no
  machine marks a step on behalf of another.
- `aia plan show <name>` — the fold over the local cache, flagged with the server's event count (a stale cache is
  visible, not silent).

## Contract asks to the plan server (for its maintainer; may already be satisfied — to be checked against the
service, and only then does aia code get written)

1. **Refusal of a foreign press.** A question has an addressee; today an answer from chat carries the presser's
   identity (`via = chat`). Is a press by someone who is not the addressee refused by the server today? If not —
   refuse at the answer route, and give the plan a CONFIRMERS list (a plan field or a convention) the route accepts.
2. **Answer bound to content.** The question text carries `@sha8`; is that the agreed way to pin an answer to
   content, or is a structured field on the question preferred?
3. **Cross-account reading.** Two people, one plan: the stage journal and open questions must be readable by both
   accounts from their own machines (visibility, not rights) — what is the sharing model for that?
4. **Machine-shaped events.** The plugin wants stable, parseable stage events for marks and proofs
   (`mark <step> = done`, proof text, `via = agent`). Which existing route's event shape is the stable one to write
   through?

## Questions to the chat bridge

1. A server question arrives in the addressee's chat as buttons; the press answers **as the presser** with `via =
   chat` — confirm this is the behavior already, and what happens on expiry (the question stays open?).
2. The bridge identifies the person by email (the gateway finds the directory row). Is that email stable enough to
   be the coordination key across two of the person's machines?
3. The plugin must not need bridge-specific configuration to work with server plans — the press reaches the server,
   the plugin reads the server. Confirm there is no path where the answer would land in bridge-local storage.

## Out of scope

- Code (this change is a Draft design; the plugin keeps working with local plans exactly as today).
- Login, accounts, roles — the gateway's domain.
- The chat bridge's own sink of plan answers (its repository).

## Impact

- None yet (Draft). After the contract verdicts: a spec delta on `plan` ("A plan is shared through the server"),
  `aia plan share|sync`, the `ask` fallback wording, a new mutation file.
