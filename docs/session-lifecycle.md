# Session lifecycle — create, configure, stop, start (behaviour canon)

One page that says how a named session is born, configured, stopped and brought back, and where every part of its launch
line comes from. The details live in [`recipes-and-restart.md`](recipes-and-restart.md) (commands),
[`session-settings.md`](session-settings.md) (the settings) and [`launch-builder.md`](launch-builder.md) (the builder);
this file is the map, and the rules below must hold on every path.

## The one rule

**A launch line is built from what is declared, never copied from what ran before.**

Declared state of a session, in this order of strength (a stronger one wins):

1. the **call** — an explicit flag of this very command (`--model`, `--provider`, `--wait`…);
2. the **session recipe** — `{data}/recipes/<name>.json`: `settings` (model, window, tiers, ping), `launcher` (provider),
   `identity` (account wrapper), `cwd`, `agent`, `args` the person set;
3. the **role file** — its `model:`, `launch:` line, thresholds;
4. the **provider profile** — `~/.claude/providers/<p>.json` and its ceilings;
5. the **config** — defaults.

Not a source: the **command line of the process that is running now**. It records the launch that was. It carries leftovers
of every earlier configuration of the session (a profile of a provider the session has left, a snapshot of thresholds, a
model). Reading it back as if it were the person's choice is what makes a session come back on the wrong model or
provider.

What the live command line is still good for, and only that:

- the **person's own extras** that are not in the recipe (`--add-dir`, `--mcp-config`, a hand-written `--settings`, flags a
  role does not know) — carried over unchanged;
- **migration**: a session that has no recipe yet gets one recorded from its live process once (`SessionStart` hook),
  after which the recipe is the declared state.

Everything the builder (or a wrapper) generates — profile files, inline `--settings` snapshots, `--model` that came from
`settings.model` — is *derived*, so it is dropped from the live line and built again from the declared state.

## Parts of the launch line and their sources

| Part | Comes from | Notes |
| --- | --- | --- |
| program | recipe `launcher` (provider), else plain `claude` | `return_program` decides before anything is stopped |
| account wrapper | recipe `identity` | runs the program named by `AIA_INNER`; sets `AIA_IDENTITY` |
| `--agent`, `-n` | recipe `agent`, name | the role is fixed by the transcript on resume |
| `--model` | call → `settings.model` → role `model:` → provider default | one `--model`, aliases resolved through the profile |
| `--settings` | the builder: provider profile + role tiers + `settings` (window, tiers) + the person's explicit one | exactly one, merged |
| bypass flag | launcher/`tab.bg_args` | a provider has no permission classifier |
| `--resume <id>` | recipe `session_id` | last |
| person's extras | live line / recipe `args` | verbatim |

## Lifecycle

### 1. Create

- From a role file: `aia tab open <role>` / `aia up <role>`. From the panel «Новый агент»: the same, with provider, model and
  identity. A copy of a session: `aia session copy <from> <to>` (role, identity, provider, settings; new name, new home,
  fresh conversation).
- The first `SessionStart` of the new process records the recipe (what ran, what the person set stays in `user_set`).

### 2. Configure (while it runs or stopped)

- `aia session set <name> key=value…` / the panel «Конфигурация» / `/session-config` write only the recipe (`settings`,
  `launcher`, `identity`, `cwd`). Nothing is applied to the live process except the keys that act at once (ping, inbox
  mode, home pin, reply-shape).
- Launch-time keys (provider, model, window, thresholds, cwd, identity) are *pending* until the next start; the form shows
  «ждёт перезапуска» by comparing the recipe with the live process.

### 3. Stop

- `/exit` typed into an idle session's pane (restart), or `aia close` (stop the process and its wrappers, remove tmux
  windows). Busy sessions are refused unless forced; the transcript and the recipe stay.
- A restart decides the return program and builds the whole return line **before** anything is stopped; a refusal leaves the
  session untouched.

### 4. Start / restart

1. Read the declared state (recipe, role, call) → resolve provider, identity, model.
2. Build the line with the builder: one `--settings`, one `--model`, then the person's extras from the old line.
3. Type it into the pane (`cd <cwd> && …`) from a fresh environment (no variables of the old shell), `--resume <session id>`.
4. Wait for idle; move the home pin; the new process's `SessionStart` rewrites the recipe's *observed* fields.
5. The long steps run as panel jobs: the page gets a job id at once and reports the result in the jobs bar.

## Invariants (each is a test)

- A session set to plain `claude` never comes back with a provider's profile file or inline snapshot, however it ran before.
  `Test: tests/test_restart.py::ReturnCommand::test_a_switch_to_plain_claude_drops_the_old_providers_profile`,
  `tests/test_restart.py::ReturnCommand::test_a_switch_to_plain_claude_drops_the_old_providers_inline_snapshot`,
  `tests/test_sessions.py::Up::test_no_role_up_drops_a_provider_profile_file_of_an_old_launch`.
- The model the editor set comes back on a restart and a cleared one does not stay on the old command line.
  `Test: tests/test_restart.py::ReturnCommand::test_model_override_drops_the_old_model_and_the_builder_sees_the_new_one`.
- A provider return carries the profile exactly once and keeps the bypass flag.
  `Test: tests/test_restart.py::ReturnCommand::test_a_provider_return_carries_the_profile_once_and_keeps_the_bypass`.
- Provider and identity are independent: changing the provider keeps the account wrapper and the wrapper runs the new
  provider through `AIA_INNER`. `Test: tests/test_identity.py` (composition and the full circle through the hook).
- A launch-time change is pending, not applied, until a start. `Test: tests/test_session_edit.py` (pending).
- The panel never holds a request open for a restart: a long action is a job. `Test: panel/tests/test_builder_api.py::Api::test_long_action_answers_at_once_with_a_job_and_the_result_comes_later`.

## What is not yet as clean as the rule

The return line is still built from the live command line with filters: each kind of leftover (profile file, inline
snapshot, model) was added to the filters after it came back once. The rule above says the line should be built from the
declared state and only the person's extras taken from the old line. Moving `return_command` to that shape — a short list
of flags that are *kept* instead of a growing list of flags that are *dropped* — is the next step; until it is done, a
new kind of leftover on the live line can still come back.
