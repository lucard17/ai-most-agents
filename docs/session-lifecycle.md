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
4. the **provider profile** — `~/.claude/providers/<p>.json` and its ceilings; and the provider folder
   `~/.config/providers/<p>/` (`key`, `proxy`, `tz`, `claude/` — its own `CLAUDE_CONFIG_DIR`, [`multi-provider.md`](multi-provider.md));
5. the **config** — defaults.

Config loading (`aia.config.load`): defaults <- user `config.json` <- project `.claude/ai-most-agents.json`. A file with a
JSON syntax error is ignored (hooks keep working) but not silently: one warning line on stderr names the file and the
position, and `cfg["_errors"]` lists it. An override of the wrong type over an object default (`{"compact": null}`) is
dropped, the default stays, and `cfg["_errors"]` gets a line. `Test: tests/test_config.py`.

Not a source: the **command line of the process that is running now**. It records the launch that was. It carries leftovers
of every earlier configuration of the session (a profile of a provider the session has left, a snapshot of thresholds, a
model). Reading it back as if it were the person's choice is what makes a session come back on the wrong model or
provider. So **a return never reads it**: `restart.return_command` (and `sessions.up`, `tab open`, `compact.relaunch_bg`,
which read the recipe, the role file and the call only) builds the line from scratch.

The live command line is read in exactly one place — **the recorder** (`recipe.record`, run by the SessionStart hook and by
`aia restart run` for a session that has no recipe yet): the migration, and **only ONCE per recipe**: while the recipe has no
`args_observed` mark. It puts the **person's own extras** into the recipe's `args` (`--add-dir`, `--mcp-config`, a
hand-written `--settings`, flags this plugin does not know) and sets the mark. After that `args` change only by the person:
a later process's line already carries what the builder merged (thresholds, window, profile) and reading it back would freeze
those values as if the person had chosen them. The person sees and edits `args` with `aia recipe show` / `aia recipe set <name>
args '<flags>'` (it also sets the mark and joins `user_set`); `aia session copy` marks the copy. The other observed fields
(session id, environment mark, program, identity, `claude_dir`) keep being refreshed at every start. `agent` is still read from the process
at every start (`--agent r` or `--agent=r`) and is written into the recipe; a return takes it from the recipe — that is a
deliberate change: before, the old line's `--agent` came back as it was, now a recipe whose `agent` the person set
(`aia recipe set agent …`) wins.

Everything the builder (or a wrapper) generates — profile files, inline `--settings` snapshots, `--model` that came from
`settings.model` — is *derived*: the recorder does not record it, and a return builds it again from the declared state.

## One domain — `src/aia/session.py`

**A named session is one domain.** Which harness runs it (`claude`, `mcode`, `codex`, `opencode`) and every lifecycle
operation over it — inspect/configure (`show`, `set`), `move` to another provider, `copy`, `up`, `close`, `restart`,
`forget` — have one caller-facing home: `session.get(name)` (or `aia session show|set|move|copy …`). The CLI commands
`aia up|close|restart|forget|session` are routed by `src/aia/cli.py` through `session` (`cli_up`, `cli_close`,
`cli_restart`, `cli_forget`, `main`); the implementations still live in `sessions`, `tab`, `restart`, `session_edit`,
`providers`/`session_move`, `cli_forget`. Harness detection is written once, in `session.role_harness` /
`session.live_harness` / `session.harness` (live row first, then the wake-list role); `session.roles(harness)` lists a
non-Claude harness's wake-list roles.

**One table, no chains.** `restart run`, `up` and `close` ask `harness.of(cfg, name)` (`harness.py`) and call its methods:
`windows`, `status`, `role`, `up`, `close`, the `then` capability, `article_name` / `cwd_flag` for the messages. The three
non-Claude harnesses share ONE implementation of `up` (`sessions.open_role`), of `close` (`sessions.close_role`) and of
`restart run` (`restart._restart_role`); what differs is on the table (`up_prepare`: the launch argv and the dry line; the
opencode V2 session creation). `Harness.up|close` run `sessions.open_role|close_role`; tests patch those methods on the harness object. `aia up`
looks only at the wake-list role when no Claude row is live. Test: `tests/test_mcode.py::Up`, `tests/test_codex.py`,
`tests/test_opencode.py::Up`, `tests/test_restart.py`, `tests/test_sessions.py`.

- **Who runs as `sid`**: `session.name_of_sid(sid)` (the recipe carrying the id, else the adapter's session map, else
  the Claude title) and `session.of_sid(sid)` (a `Session` or None); `session.recipe_names()` / `session.ephemeral_names()`
  read the recipe folder. The panel's action layer (`panel/collectors/actions.py`: `session_show`, `recipe_launcher`,
  `mcode_roles|codex_roles|opencode_roles`, `recipe_names`, `ephemeral_names`) calls these instead of the modules.
- **Hooks** (`src/aia/hooks.py`) ask the domain for their lifecycle work: `session.on_start(cfg, sid, source, env)` (after
  `/clear` the home pin follows the new id; a launcher's `AIA_HOME_PIN` pins a home), `session.record` / `session.refresh`
  (recipe of the running process), `session.fire_pending(sid)` (Stop: pending self-compaction and self-restart).
- `aia session move <name> <provider> [--model M] [--dry] [--json]` is the same all-or-nothing change as
  `aia session set <name> provider=<provider> model=<M|default>`: it records the desired provider (launcher in
  `user_set`) and model in the recipe — the files follow at the session's next start
  (`session_move.reconcile`: transcript + sidecar, trust, usage.db paths, a model of another family reset;
  [`multi-provider.md`](multi-provider.md) «Moving a session to another provider»); `model` defaults to the provider's
  own default.
- The domain does not include rebalance/spend rules (limits, `go-rebalance`): those are a layer above the session, not
  part of it.
- Test: `tests/test_session_domain.py::T::test_role_harness_names_the_adapter_of_each_wake_list_entry`,
  `test_harness_prefers_a_live_claude_row_over_a_role_entry`, `test_move_validates_and_dry_runs_like_set_provider_model`,
  `test_cli_session_move_prints_the_set_result`, `test_session_forget_removes_the_name_from_the_panel_registry`,
  `test_name_of_sid_uses_the_recipe_then_the_harness_map_then_the_title`,
  `test_roles_returns_each_harness_wake_list_and_nothing_for_claude`,
  `test_recipe_names_and_ephemeral_names_read_the_data_dir`,
  `test_on_start_moves_the_home_pin_after_clear_and_pins_a_launcher_home`.

## Parts of the launch line and their sources

| Part | Comes from | Notes |
| --- | --- | --- |
| program | recipe `launcher` (provider), else plain `claude` | `return_program` decides before anything is stopped |
| account wrapper | recipe `identity` | runs the program named by `AIA_INNER`; sets `AIA_IDENTITY` |
| `--agent`, `-n` | recipe `agent`, name | the role is fixed by the transcript on resume |
| role's claude-harness flags | agent manifest `harnesses.claude.args` (else an older role `launch:` line) | right after the program, before `--agent`/`-n`; `{role}`/`{name}` replaced |
| `--model` | call → `settings.model` → role `model:` → provider default | one `--model`, aliases resolved through the profile |
| `--settings` | the builder: provider profile + role tiers + `settings` (window, tiers) + the person's explicit one | exactly one, merged |
| `CLAUDE_CONFIG_DIR` | provider folder's `claude/` (or the config object's `claude_dir`) | set by `claude-compat`; that dir has its own sessions, transcripts and `claude agents` rows, and the recipe keeps the observed `claude_dir` |
| bypass flag | launcher/`tab.bg_args` | a provider has no permission classifier |
| `--resume <id>` | recipe `session_id` | last |
| person's extras | recipe `args` (taken from the first live line only, then edited by the person) | verbatim |

## Lifecycle

### 1. Create

- From a role file: `aia tab open <role>` / `aia up <role>`. From the panel «Новый агент»: the same, with provider, model and
  identity. A copy of a session: `aia session copy <from> <to>` (role, identity, provider, settings; new name, new home,
  fresh conversation).
- The one-command start — tab, home pin, provider, wake list, a task in the inbox, the pid/wrapper check — is
  `aia up <name> --cwd … --home … --wake --task …`; the short rule is [`launch-quickstart.md`](launch-quickstart.md).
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
2. Reconcile the files with the desired provider — `session_move.reconcile` (actual transcript dir vs the target): the
   conflict check (a newer or the same age copy in the target refuses the start), the model of another family reset to
   the target's default, trust, then (after a restart's old process is gone) the transcript and its sidecar move, the
   older target copy renamed `.stale-<UTC>`, usage.db paths following.
3. Build the line from the declared state: the recipe's `args` (the person's extras), the builder's one `--settings` and one `--model`.
4. Type it into the pane (`cd <cwd> && …`) from a fresh environment (no variables of the old shell), `--resume <session id>`.
5. Wait for idle; move the home pin; the new process's `SessionStart` rewrites the recipe's *observed* fields.
6. The long steps run as panel jobs: the page gets a job id at once and reports the result in the jobs bar.

## Invariants (each is a test)

- A session set to plain `claude` never comes back with a provider's profile file or inline snapshot, however it ran before.
  `Test: tests/test_restart.py::ReturnCommand::test_a_switch_to_plain_claude_drops_the_old_providers_profile`,
  `tests/test_restart.py::ReturnCommand::test_a_switch_to_plain_claude_drops_the_old_providers_inline_snapshot`,
  `tests/test_sessions.py::Up::test_no_role_up_drops_a_provider_profile_file_of_an_old_launch`.
- The model the editor set comes back on a restart and a cleared one does not stay on the old command line.
  `Test: tests/test_restart.py::ReturnCommand::test_model_override_drops_the_old_model_and_the_builder_sees_the_new_one`.
- A provider return carries the profile exactly once and keeps the bypass flag.
  `Test: tests/test_restart.py::ReturnCommand::test_a_provider_return_carries_the_profile_once_and_keeps_the_bypass`.
- Choosing a provider only records the desired state (the recipe): `aia session set provider=…`, `aia session move`,
  `aia restart run --provider P`, `aia up --provider P`. Every start reconciles the files (`session_move.reconcile`):
  the transcript and sidecar move to the target provider's config dir (an older target copy renamed `.stale-<UTC>`; a
  newer or the same age one refuses the start), trust, usage.db paths, a model of another family resets. In a restart
  the conflict check and the model reset happen before anything is stopped; the files move only after the old process
  is gone. When `aia restart run --provider P` refuses while the old process still runs (busy, declined, no pane, a
  refused line…), the recipe file is put back and nothing has moved; once the old process is gone the change stays: the
  next start runs on P. `Test: tests/test_restart_provider.py::ProviderChangeRefused::test_a_busy_session_keeps_its_provider_transcript_and_recipe`,
  `test_a_restart_that_went_through_keeps_the_new_provider`, `test_a_restart_that_failed_after_the_stop_keeps_the_new_provider`;
  `tests/test_restart_provider.py::ReconcileAtStart::test_a_restart_reconciles_before_the_launch`,
  `test_a_refused_reconcile_stops_the_restart_before_the_exit`;
  `tests/test_provider_move.py::Move` (the reconcile rules).
- Provider and identity are independent: changing the provider keeps the account wrapper and the wrapper runs the new
  provider through `AIA_INNER`. `Test: tests/test_identity.py` (composition and the full circle through the hook).
- A launch-time change is pending, not applied, until a start. `Test: tests/test_session_edit.py` (pending).
- The panel never holds a request open for a restart: a long action is a job. `Test: panel/tests/test_builder_api.py::Api::test_long_action_answers_at_once_with_a_job_and_the_result_comes_later`.

## Locks

One module, `src/aia/locks.py`, holds every lock and every atomic write of the engine; callers do not call `fcntl` or write a
state file whole themselves.

- `held(key, wait=30, what="")` — an exclusive `flock` on `<state>/locks/<key>.lock` (key characters other than
  `[A-Za-z0-9._-]` become `_`; keys stay readable: `session-<name>`, `limits`, `dispatch`). `wait > 0` polls every 0.05 s and
  then raises `Busy`; `wait = 0` tries once. The holder writes `{pid, what, since}` into the file; `holder(key)` reads it, so a
  refusal can say "restart of X is already running (pid 123, since 21:04)". Closing the fd releases the lock, so a crashed
  process never leaves a stale one. `Busy` carries `key` and `holder`.
- Reentrant inside one process: a nested `held` of a key the process already holds only counts and does not lock again (a
  second `flock` on a second fd of the same file would wait for itself); the lock goes at the outer exit.
- `session(name, …)` is `held("session-" + name, …)` — the one lock of a session for restart, close, compact typing, the idle
  and sleep passes and panel actions.
- `atomic_write(path, data, mode=0o600)` — a temp file in the same directory, fsync, `os.replace`; a failure removes the temp,
  a reader sees the old file or the new one, never half. `atomic_write_json` adds `ensure_ascii=False`, indent 2 and a newline.
- `update_json(path, fn, key=None, wait=30)` — read (missing or broken: `{}`), `fn(old)` (`None` means `old` was mutated),
  atomic write, all under one lock, so parallel read-modify-write never loses an update.

- Lifecycle commands: `aia restart run` (with or without `--provider`: one lock across the provider change, the restart and
  the rollback), `aia up` and `aia close` take `session(name)` and wait `LOCK_WAIT` (10 s); a held lock — one stderr line
  "session X is busy: … (restart of X pid 123, since 21:04)" and exit code 3. The nested `run` inside the provider path takes
  the lock again (reentrant); a detached child (`aia compact type`) is never waited for under the lock.
- Recipe and session settings: the recipe file is written with `atomic_write` (unique temp, same bytes: `indent=1`, UTF-8);
  every read-modify-write of one recipe (`record`, `set_field`, `set_settings`, session-settings `set_values`) runs under
  `held("recipe-<name>", 5)`; the Codex / OpenCode settings files are written atomically and updated under
  `held("settings-<name>", 5)`.

`Test: tests/test_locks.py::Held::test_a_second_process_gets_busy_with_wait_zero`,
`tests/test_locks.py::Held::test_a_waiting_process_gets_the_lock_when_the_first_releases`,
`tests/test_locks.py::Held::test_wait_runs_out_into_busy`,
`tests/test_locks.py::Held::test_holder_names_the_pid_and_what`,
`tests/test_locks.py::Held::test_reentrant_in_one_process_releases_only_on_the_outer_exit`,
`tests/test_locks.py::Held::test_an_error_inside_releases_the_lock`,
`tests/test_locks.py::Writes::test_atomic_write_leaves_no_temp_and_sets_the_mode`,
`tests/test_locks.py::Writes::test_a_reader_never_sees_a_partial_file`,
`tests/test_locks.py::Update::test_parallel_increments_are_not_lost`,
`tests/test_locks_lifecycle.py::Commands::test_restart_run_of_a_held_session_exits_3_with_the_holder`,
`tests/test_locks_lifecycle.py::Commands::test_restart_run_with_provider_of_a_held_session_exits_3`,
`tests/test_locks_lifecycle.py::Commands::test_up_of_a_held_session_exits_3`,
`tests/test_locks_lifecycle.py::Commands::test_close_of_a_held_session_exits_3`,
`tests/test_locks_lifecycle.py::Commands::test_another_session_is_not_blocked`,
`tests/test_locks_lifecycle.py::Commands::test_the_provider_path_holds_one_lock_across_the_nested_run`,
`tests/test_locks_lifecycle.py::Writes::test_parallel_recipe_updates_lose_nothing`,
`tests/test_locks_lifecycle.py::Writes::test_recipe_file_format_is_kept`,
`tests/test_locks_lifecycle.py::Writes::test_set_field_waits_for_the_recipe_lock`.

Background actors (delivery, compact typing child, idle and sleep passes) wait little or not at all (`wait` 0 to 5 s, the busy
window for compact typing) and on `Busy` skip that session for this pass; the whole dispatcher pass is `held("dispatch", 0)`;
idle and sleep state files go through `atomic_write` and `held("idle-state")` / `held("sleep-state")`. Rules and tests —
`docs/idle-compaction.md` (Locks, background actors) and `docs/dispatch.md`.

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
- **Decision, an unreadable recipe file is not overwritten.** If `<name>.json` exists but cannot be read, `aia restart run`
  refuses with the reason instead of recording a new one over it (it may hold what the person set in `user_set`);
  `aia recipe off` removes it so it can be recorded afresh.
- **Decision, unknown flags are KEPT** in `args`: only the OWNED set is rebuilt. Value flags are listed in `launch.TAKES`
  (from `claude --help`; `TAKES_MANY` take several values: `--add-dir /a /b`); `--agent=r`/`--name=x` are understood. A value
  flag whose next token is another flag (or nothing) is NOT recorded — it would eat that flag at a return — and is listed in the
  recipe's `args_skipped`; `aia recipe show` warns. Flags with an OPTIONAL value (from `claude --help`: `--debug [filter]`,
  `--worktree [name]`…) are listed in `launch.OPTIONAL`: the next token that is not a flag is their value; alone they are
  carried bare. A flag outside `TAKES`/`OPTIONAL` that takes a value loses that value (it looks like
  the trailing prompt): add it to `TAKES`, or set `args` by hand.
- **Decision, the bypass flag is not owned, but a provider's own is not recorded.** A person may have typed it and the shell
  wrapper may add it, so it is recorded; except when the recorded program is a provider launcher and the config wants the bypass
  for background sessions (`tab.bg_args`): the return adds it for a provider itself, so it is not copied and does not follow
  the session to plain claude. The restart refuses when the session needs the bypass (recipe `args` have it, or the config wants
  it and the program is a provider) and the line lost it.
- **Decision, an inline `--settings` is subtracted by VALUE** (first reading only, `launch.person_settings`): a key is taken
  out when its value equals what the builder gives for it now — a configured provider's profile value (`apiKeyHelper`,
  `model`, `ANTHROPIC_BASE_URL`…) or, for a managed env key (thresholds, autocompact, window), the value the builder would write
  for this session (for its program and for each configured provider). A key the builder would not set, or sets differently,
  is the person's or the project's and stays in `args` (a project's own `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` with no plugin tiers
  keeps working). A snapshot of OLDER thresholds that differ from today's cannot be told from a person's value and stays too;
  at a return only a provider profile FILE is dropped from marked `args` (an older recipe without the mark is still cleaned by
  shape). A file path stays a path (never inlined).
- **The editor's `args` key**: the configuration tab's field «Доп. флаги (args)» and `aia session set <name> args='…'`
  show and edit the recipe's `args` as one shell-quoted line (an empty line or `default` clears); the engine is
  `session_edit` (`tests/test_session_edit.py::Show`, `Pending`, `Apply`).
- Two reads of the process stay outside the line itself: `restart.run` reads the pane shell's parent line to type the
  fresh environment, and `restart.return_command` reads the live process's environment (through `return_program`). `compact.relaunch_bg` and `tab.cmd_bg` carry the recipe's
  `args` (a background session keeps its extras).
  Neither builds a launch line. `Test: tests/test_tab.py::Background::test_bg_carries_the_persons_extras_of_the_recipe`.
- `Test: tests/test_launch.py::Carried`,
  `tests/test_restart.py::ReturnCommand::test_the_live_command_line_is_not_read_by_a_return`,
  `tests/test_restart.py::ReturnCommand::test_a_session_without_a_recipe_is_refused_by_the_builder`,
  `tests/test_restart.py::Restart::test_a_session_without_a_recipe_is_recorded_first_and_then_restarted`,
  `tests/test_restart.py::ReturnCommand::test_leftovers_of_three_earlier_launches_do_not_come_back_on_plain_claude`,
  `tests/test_restart.py::ReturnCommand::test_the_old_snapshot_of_plain_claude_in_an_older_recipe_is_not_an_explicit_layer`,
  `tests/test_restart.py::ReturnCommand::test_a_persons_extras_and_hand_written_settings_survive`,
  `tests/test_restart.py::ReturnCommand::test_an_unknown_flag_the_person_set_survives_through_the_recipe`,
  `tests/test_restart.py::ReturnCommand::test_the_persons_edit_of_the_args_is_kept_against_the_live_line`,
  `tests/test_restart.py::ReturnCommand::test_the_circle_does_not_freeze_what_the_builder_merged`,
  `tests/test_restart.py::ReturnCommand::test_the_first_reading_takes_only_the_persons_part_of_a_merged_settings`,
  `tests/test_restart.py::ReturnCommand::test_the_ceiling_is_the_one_of_the_roles_own_model`,
  `tests/test_restart.py::ReturnCommand::test_a_one_shot_model_of_a_call_does_not_stick`,
  `tests/test_restart.py::ReturnCommand::test_a_value_flag_that_would_eat_the_next_flag_is_not_recorded`,
  `tests/test_restart.py::ReturnCommand::test_the_bypass_a_provider_adds_does_not_follow_the_session_to_plain_claude`,
  `tests/test_restart.py::Restart::test_an_unreadable_recipe_is_not_overwritten_by_a_restart`,
  `tests/test_compact.py::Background::test_relaunch_bg_carries_the_extras_of_the_recipe`,
  `tests/test_restart.py::ReturnCommand::test_a_cleared_model_does_not_stay_on_the_line`,
  `tests/test_recipe.py::Record::test_the_args_are_shown_and_edited_by_the_cli_and_survive_the_hook`,
  `tests/test_sessions.py::Up::test_no_role_up_carries_the_persons_extras_and_drops_the_old_plain_snapshot`.
