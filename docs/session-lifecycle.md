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
provider. So **a return never reads it**: `restart.return_command` (and `sessions.up`, `tab open`, `compact.relaunch_bg`,
which read the recipe, the role file and the call only) builds the line from scratch.

The live command line is read in exactly one place — **the recorder** (`recipe.record`, run by the SessionStart hook and by
`aia restart run` for a session that has no recipe yet): the migration. It puts the **person's own extras** into the recipe's
`args` (`--add-dir`, `--mcp-config`, a hand-written `--settings`, flags this plugin does not know). After that the recipe is
the declared state; the person sees and edits it with `aia recipe show` / `aia recipe set <name> args '<flags>'`
(an edited `args` is kept against the next SessionStart: it joins `user_set`).

Everything the builder (or a wrapper) generates — profile files, inline `--settings` snapshots, `--model` that came from
`settings.model` — is *derived*: the recorder does not record it, and a return builds it again from the declared state.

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
| person's extras | recipe `args` (recorded once from the live line, editable) | verbatim |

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
2. Build the line from the declared state: the recipe's `args` (the person's extras), the builder's one `--settings` and one `--model`.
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

## How the old line is read (done)

One allow-list in `launch.py` — `launch.carried` / `launch.without_derived`, the owned set named once in `launch.OWNED`
(`ALWAYS_REBUILT`, `REBUILT_IF_DERIVED`, `IDENTITY`; the constants carry their own comment) — is used by the recorder to fill
`args`, and again at a return to clean an `args` that an older version wrote with leftovers in it.

- **Rebuilt, never copied**: `--resume`/`-r`/`--session-id`/`--continue`/`-c` and the trailing prompt; a `--settings` the
  builder generates (a provider profile file, an inline snapshot of a configured provider's profile or of plain claude's
  managed keys: thresholds, autocompact, window); `--model` when the call, the session's `model` setting or the editor's
  applied model decides it; `--agent`/`-n` (the recipe's `agent` and the name).
- **Recorded as the person's**: other flags; a hand-written `--settings` (inline JSON or a file that is not a provider
  profile) — at a return it joins the builder's ONE `--settings` as the explicit layer, so the new thresholds and the
  person's keys both arrive; a `--model` nobody declared.
- **Decision, a session without a recipe is recorded first.** `aia restart run` records the recipe from the live process, then
  restarts from it; `return_command` called without a recipe refuses with a reason. (The other choice, refusing the restart,
  would stop every session that predates the hook.)
- **Decision, unknown flags are KEPT** in `args`: only the OWNED set is rebuilt. A value flag that is not in `launch.TAKES`
  is recorded without its value (the value looks like the trailing prompt) — add it to `TAKES` when one appears; or fix
  `args` by hand.
- **Decision, the bypass flag is recorded once, not owned.** A person may have typed it and the shell wrapper may add it;
  the restart refuses when the recipe had it and the line lost it, and a switch to a provider adds it when the config asks. A
  bypass that only the old launcher added still rides along in `args` to plain claude — the one leftover not told apart
  from the person's own (`aia recipe set <name> args …` removes it).
- **Limit**: a hand-written `--settings` whose only keys are the managed ones (thresholds, autocompact, window) is
  indistinguishable from a snapshot and is not recorded.
- **Limit**: the panel's session form does not show or edit `args` yet (the CLI does).
- Two reads of the process stay outside the line itself: `restart.provider_note` (a SessionStart context note) reads `--agent`
  of the process it was started with, and `restart.run` reads the pane shell's parent line to type the fresh environment.
  Neither builds a launch line.
- `Test: tests/test_launch.py::Carried`,
  `tests/test_restart.py::ReturnCommand::test_the_live_command_line_is_not_read_by_a_return`,
  `tests/test_restart.py::ReturnCommand::test_a_session_without_a_recipe_is_refused_by_the_builder`,
  `tests/test_restart.py::Restart::test_a_session_without_a_recipe_is_recorded_first_and_then_restarted`,
  `tests/test_restart.py::ReturnCommand::test_leftovers_of_three_earlier_launches_do_not_come_back_on_plain_claude`,
  `tests/test_restart.py::ReturnCommand::test_the_old_snapshot_of_plain_claude_is_not_an_explicit_layer`,
  `tests/test_restart.py::ReturnCommand::test_a_persons_extras_and_hand_written_settings_survive`,
  `tests/test_restart.py::ReturnCommand::test_an_unknown_flag_the_person_set_survives_through_the_recipe`,
  `tests/test_restart.py::ReturnCommand::test_the_persons_edit_of_the_args_is_kept_against_the_live_line`,
  `tests/test_restart.py::ReturnCommand::test_a_cleared_model_does_not_stay_on_the_line`,
  `tests/test_recipe.py::Record::test_the_args_are_shown_and_edited_by_the_cli_and_survive_the_hook`,
  `tests/test_sessions.py::Up::test_no_role_up_carries_the_persons_extras_and_drops_the_old_plain_snapshot`.
