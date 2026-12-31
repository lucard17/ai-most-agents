# Return recipes and restarts — behaviour canon

A named session keeps a return recipe: how to bring the same conversation back — directory, role, session id, launch
flags, the program it runs through, per-session settings. Starting (`aia up`, `aia tab open|bg`), restarting
(`aia restart run`, `/self-restart`) and stopping (`aia close`) follow it. This file is the source of rules; `Test:`
names the tests that keep them.

## The recipe file

`{data}/recipes/<name>.json`, schema version 1:

```json
{"version": 1, "name": "...", "session_id": "<uuid>", "cwd": "/abs/dir", "agent": "role or null",
 "kind": "interactive | background", "args": ["other launch flags"], "launcher": "provider program (only when not plain claude)",
 "provider": "provider alias of the config providers table (written with launcher)",
 "identity": "account wrapper (only when set)",
 "env_read": true, "command": "cd ... && ...", "user_set": ["fields the person set"],
 "updated": "ISO time", "settings": {"per-session overrides — see session-settings.md"}}
```

- Written by the `SessionStart` hook for every named session (a `-p`/`--print` run gets none). Name rules:
  `[A-Za-z0-9][A-Za-z0-9._-]*`. One recipe per session id: after a rename the stale file is removed and what the person
  set in it (`user_set` fields) and its `settings` move to the new recipe.
  A second session that starts under the name of a **live** one (a duplicate tab, a rogue background wake) does not
  overwrite its recipe: the newcomer is not recorded while the owner's process is alive; once the owner is gone, a new
  start refreshes the recipe as usual (live 2026-12-20: failed wake jobs with the same name rewrote the `session_id` of
  live roles onto their dead attempts).
  `Test: tests/test_recipe.py::test_rename_keeps_the_settings`,
  `tests/test_recipe.py::test_a_second_session_under_a_live_name_does_not_steal_the_recipe`.
- `cwd` — the claude process's real working directory (`/proc/<pid>/cwd`), not the hook payload's `cwd`: the payload
  follows the Bash tool's `cd` (after a `/compact` it is e.g. the work home), the process keeps its launch directory,
  and a restart must start there so the project's `.claude/settings.json` hooks load. Unreadable — the payload's value;
  a `user_set` `cwd` always wins.
  `Test: tests/test_recipe.py::test_cwd_is_the_process_launch_dir_not_the_bash_tools_dir`,
  `tests/test_recipe.py::test_unreadable_process_cwd_falls_back_to_the_payload`,
  `tests/test_recipe.py::test_user_set_cwd_still_wins_over_the_process_cwd`.
- `user_set` — the fields corrected by hand with `aia recipe set` (`cwd`, `agent`, `launcher`, `identity`); the hook never
  overwrites them. Everything else is refreshed at session start (and by `UserPromptSubmit` when the recipe has no
  `env_read` mark or its launcher decision disagrees with the session's environment).
- `launcher` — the PROVIDER program the live process came through (`AIA_LAUNCHER`, or the person's choice); never the
  role's `launch:` line. Recorded only when it is not plain `claude`.
- `provider` — the alias of the config `providers` table whose launcher the recipe names; the config is the one
  source of the program (`recipe.read` resolves `launcher` from it; an alias re-pointed in the config moves the
  session, an alias gone from it refuses the launch by name). Written with `launcher`; a recipe without it derives it
  from `launcher` on read. See [`multi-provider.md`](multi-provider.md), "The provider by name".
  `Test: tests/test_provider_name.py::RecipeProvider`.
- `identity` — the account wrapper the session runs through (the person's choice, or the live `AIA_IDENTITY` /
  `AIA_LAUNCHER` when it names an identity — an executable on `PATH` whose name starts with a
  `protected_launcher_prefixes` entry, or listed in `identities`). A cleared one is stored as `null` and stays a mark of
  the person (a process cannot say otherwise). **Migration:** a recipe whose `launcher` starts with a protected prefix
  (the old shape: the wrapper was the launcher) is read as `identity=<that>`, `launcher` unset, and its `user_set` mark
  moves with it; the file keeps its shape until the next write, which writes the new one. Without protected prefixes
  nothing migrates (the `identities` config list counts as well). The command of a session with an identity is
  `AIA_INNER=<launcher> AIA_IDENTITY=<identity> <identity> <args>` (plain claude: `AIA_INNER=claude-capped`) — see [`session-settings.md`](session-settings.md), "Identity", for the wrapper contract.
  `Test: tests/test_identity.py::Recipe`.
- `env_read: true` — the launcher decision was made from the session's real environment. Without the mark the recipe
  is not trusted when the environment is unknown.
- `launcher_unknown: true` with `provider_vars` (names only, never values) — the session runs on a provider whose
  program the plugin could not name; no launcher is recorded and `command` is a comment that does nothing.
- `command` — the same launch as one shell line without environment.
- `settings` — per-session overrides of thresholds, window, idle ping (`docs/session-settings.md`); not a `recipe set`
  field, never in `user_set`, kept by every rewrite.

Commands: `aia recipe show [<name>]`, `aia recipe set [<name>] cwd <dir> | agent <role>|- | launcher <program>|claude | identity <program>|-`,
`aia recipe off`. Without a name the calling session is meant (`CLAUDE_CODE_SESSION_ID`). A `launcher` and an `identity` must be
executables on `PATH` (or absolute executable paths); a `launcher` that names an identity wrapper is recorded as the identity. A role change takes effect only for a new conversation of that
name (Claude Code stores the agent in the transcript, and `--resume` brings it back) — switch it with
`aia restart run <name> --new`.

## Which program comes back

`return_program` decides the PROVIDER program before anything is stopped (names only are ever printed, never environment
values); an `AIA_LAUNCHER` that names an identity is not a provider (plain `claude` underneath). `return_identity` decides the
account wrapper in the same way: the recipe's `identity` when the person set it (also `null`) → the live `AIA_IDENTITY`, else
`AIA_LAUNCHER` when it names an identity → the recipe's recorded one when the environment is unknown; it must exist before
anything is stopped. The typed or started line is `launch.compose(identity, program, args)`
(`AIA_INNER=<program> AIA_IDENTITY=<identity> <identity> <args>`); without an identity it is exactly the program and its args.
`Test: tests/test_identity.py::Return`, `tests/test_identity.py::Starts`.

`return_program`:

1. the person's `launcher` in the recipe (`user_set`; `claude` — plain);
2. else `AIA_LAUNCHER` of the session's own environment;
3. else plain `claude` if that environment has no `ANTHROPIC_BASE_URL`;
4. else refused: the session runs on a provider the plugin cannot name — say `aia recipe set <name> launcher <program>`
   (or `claude` for plain).

When the environment cannot be read, only a recipe marked `env_read` (and not `launcher_unknown`) answers — its
recorded launcher, or plain `claude`. A `launcher_unknown` recipe with `provider_vars`, a recipe without the mark, or
no recipe at all is refused. The program must exist before anything is stopped.
`Test: tests/test_restart_provider.py::ReturnProgram`.

The role's claude-harness flags come from the agent's manifest (`harnesses.claude.args` — see
[`agent.md`](agent.md); an older role `launch:` line is read as the same flags, a role file names no provider — see
[`multi-provider.md`](multi-provider.md)): a return puts them first and never takes a program from them — the
program is the live process's own (the recipe's `provider` / `launcher`).

## The return command

The rules of this section live in `src/aia/launch_plan.py` (`return_program`, `return_identity`, `return_line`,
`recipe_extras`); `restart` keeps the same names (`restart.return_command` reads the recipe when it is not given one) —
[`launch-builder.md`](launch-builder.md), "One place for what to run".

`return_command` builds the command that brings the session back **from the recipe, never from the live command line**
(the rule: [`session-lifecycle.md`](session-lifecycle.md)). A session without a recipe is recorded first by `aia restart run`
(the recorder reads the live process's line into `args` once); `return_command` itself refuses without one.

- program from `return_program` (the process's environment, or the recipe's `launcher`) + the agent's claude-harness
  flags (manifest `harnesses.claude.args`, or an older role `launch:` line — flags only) + `--agent` (recipe) +
  `-n <name>`, then the recipe's `args` (the person's own extras); a role with no flags — the extras first, then
  `--agent` + `-n <name>`. Flags
  the shell's `claude` wrapper adds itself (`restart.wrapper_adds`, plain `claude` typed in a shell only) are not repeated; a
  conversation flag or a builder snapshot found in an old recipe's `args` is not carried (`launch.carried`).
- `--settings`: fresh from the launch builder (profile, role tiers, session settings — `launch.py`); a `--settings` of the
  agent's claude-harness flags (or an older role `launch:` line) and a hand-written one of the recipe's `args` are
  merged into it as the explicit layer; a provider return carries the profile once.
- `--model <m>` (when given): any old `--model <v>` / `--model=<v>` pair of the recipe's `args` is dropped and one
  `--model <m>` is put before `--resume <session id>`; the builder gets the new model in its flags (old model pairs
  stripped first), so the ceiling and thresholds are computed for it.
  `Test: tests/test_restart.py::ReturnCommand::test_model_override_drops_the_old_model_and_the_builder_sees_the_new_one`.
- `--resume <session id>` at the end.
- The built launch is appended (`launch.build`), with the bypass flag when the session needs it: switching a plain
  session to a provider launcher adds `--dangerously-skip-permissions` (a plain session never had it, a provider has
  no permission classifier).
  `Test: tests/test_restart.py::test_a_provider_return_carries_the_profile_once_and_keeps_the_bypass`,
  `tests/test_restart.py::test_a_switch_to_a_provider_adds_the_bypass_the_plain_session_never_had`.

A restart refuses if the return would lose a bypass flag the recipe's `args` had
(`tests/test_restart_provider.py::ReturnProgram::test_a_restart_that_lost_the_bypass_is_refused_before_anything_is_stopped`).

## Continued sessions (superseded)

A session that Claude Code continued in another process (an interactive session moved to the background: the
transcript's tail carries a `continued-in` record with `continuedInSessionId`) is a live process with a stale
conversation. While the continued session is live, the old row stays in the live lists (`aia restart ls`, `aia tab ls`,
`aia idle ls`, `aia sleep ls`) with the status `superseded → <new id>` — a visible process to close, not a hidden
duplicate; when the continued session is not live, the old one is listed and handled as usual.
Actions never touch a superseded row: `aia restart ask|run` refuses it, the idle pass skips it, delivery and background
relaunch refuse it, sleep skips the role. Only the tail of the transcript is read (`claude.CONTINUED_TAIL` bytes), never
the whole file.
`Test: tests/test_continued_in.py::ContinuedIn::test_a_live_continued_in_marks_the_old_row_and_by_name_returns_the_new_one`,
`tests/test_continued_in.py::ContinuedIn::test_new_not_live_shows_the_old_one_as_usual`,
`tests/test_continued_in.py::ContinuedIn::test_without_the_record_nothing_is_marked`,
`tests/test_continued_in.py::ContinuedIn::test_tail_read_does_not_scan_the_whole_big_transcript`,
`tests/test_continued_in.py::LiveLists::test_restart_ls_marks_the_old_row`,
`tests/test_continued_in.py::LiveLists::test_restart_run_refuses_a_superseded_session`,
`tests/test_continued_in.py::LiveLists::test_tab_ls_marks_the_old_row`,
`tests/test_continued_in.py::LiveLists::test_idle_ls_marks_the_old_row_and_once_skips_it`,
`tests/test_continued_in.py::Actions::test_delivery_and_pane_typing_do_not_touch_a_superseded_row`,
`tests/test_continued_in.py::Actions::test_sleep_skips_a_superseded_role`,
`tests/test_continued_in.py::Actions::test_background_relaunch_refuses_a_superseded_session`.

## `aia restart` commands

- `aia restart ls` — live sessions: name, kind, status, last answer, watched child processes; a superseded row shows
  `superseded → <new id>`.
- `aia restart ls` also shows a pending self-restart request (`self: after this turn, → <provider>/<model>`).
  `Test: tests/test_restart_self_provider.py::AskAnswer::test_ls_shows_the_pending_request`.
- `aia restart ask <name> [--provider P] [--model M] [--then TEXT]` — ask an idle session whether it may be restarted
  now (the question is delivered to the session — by the ai-most bridge or into its pane; busy or waiting sessions and
  a superseded name are refused). The wanted options are kept with the question, with the asker (the calling session's
  name, `-` from a plain shell); an unknown provider or bad model is exit 2 and nothing is asked.
  `Test: tests/test_restart_self_provider.py::AskAnswer::test_ask_stores_the_options_and_the_asker`.
- `aia restart answer yes|no "<why>"` — the asked session answers (its name from `CLAUDE_CODE_SESSION_ID`). Answers are
  kept per name in the state dir. A `yes` to a question asked by this version **restarts the session by itself**: it
  files the same request as `aia restart self --provider P --model M` with the stored options (`--then` replaces the
  default `/wake-up`), so the restart happens right after its own turn ends — the asker runs nothing more. `no` files
  nothing. When that restart has run, the asker (if a session) gets one inbox message from `aia-restart`:
  `restarted <name> on <provider>/<model>: ok`, or `…: FAILED (exit N) <last stderr line>`; with no way to deliver it
  the line stays in the restart log.
  `Test: tests/test_restart_self_provider.py::AskAnswer::test_answer_yes_files_a_self_request_with_the_options`,
  `tests/test_restart_self_provider.py::AskAnswer::test_answer_no_files_nothing`,
  `tests/test_restart_self_provider.py::AskAnswer::test_fire_after_answer_tells_the_asker_ok_and_failure`.
- `aia restart run <name> [--force] [--wait <s>] [--then <text>] [--provider P] [--model M] [--new] [--dry]`:
  - waits up to `--wait` seconds for idle (default: must be idle now); refuses busy sessions and `waiting` ones
    except on the exit dialog of an earlier `/exit`; the refusal names the state (`not idle (status busy)`,
    `not idle (background, state blocked)`);
  - a stored answer `no` refuses unless `--force`; `--force` also overrides a busy session — an interactive one or a
    background one whose state is not `done` — cutting its turn; `--dry` reports that refusal the same way
    (`not idle (…)`, with the `--force` hint), which the panel turns into a question to the person and retries with
    `--force`;
    `Test: tests/test_restart.py::Restart::test_force_restarts_a_busy_interactive_session`,
    `tests/test_restart.py::Restart::test_force_stops_a_busy_background_session`,
    `tests/test_restart.py::Restart::test_dry_refuses_a_busy_session_without_force`;
  - `--provider P` — alias from config `providers` → launcher program: recorded in the recipe first (`launcher` in
    `user_set`) — the desired state; the files follow at the start (`session_move.reconcile`: transcript + sidecar,
    trust, usage.db paths, a model of another family reset; a newer/equal copy in the target refuses the start before
    `/exit` is typed); the session's identity is kept and composed with it; an alias whose program is itself an identity
    wrapper is refused;
  - `--model M` — relaunch on this model instead of the role's `model:` / recipe's `--model`; the
    model name passes the rule of `aia tab bg --model` (latin letters of any case, digits and `. _ / ~ : @ + [ ] -`,
    an `mcode` role takes it as its `--model` override;
    no spaces, not starting with `-`), a bad or missing value is a usage error (exit 2); the background resume passes
    it to `compact.relaunch_bg`, the interactive one to `return_command` (see above);
    `Test: tests/test_restart.py::ModelRestart::test_background_run_passes_model_to_relaunch_bg`.
  - `--new` — a NEW conversation of the same session: the return command carries `--session-id <new uuid>` instead of
    `--resume <sid>`, the role (recipe `agent`), cwd, provider and settings stay, the home pin follows the new id, the
    old transcript stays in `/resume`, and `/wake-up` is typed after it by default (or `--then <text>`). The way a role
    change takes effect (a resumed conversation keeps the role it was started with). Refused for a background session
    and for a role of another harness (exit 2).
    `Test: tests/test_restart.py::ReturnCommand::test_new_conversation_asks_for_a_session_id_not_resume`,
    `tests/test_restart.py::Restart::test_new_conversation_keeps_the_role_and_wakes_up`.
  - `--dry` prints what would be done, changes nothing;
  - background session: stopped and resumed (`compact.relaunch_bg`) with `/wake-up` unless `--then <text>`;
  - interactive: the pane is located, it must hold a shell that stays after `/exit`, the input line must be empty (or be
    the exit dialog); `/exit` is typed, the old process awaited up to `restart.exit_timeout`; the return command is
    typed `cd <cwd> && <command>`; the new session is awaited up to `restart.up_timeout` to become idle; the home pin
    moves to the new session id;
  - `--then <text>` is typed into the session once it is back; if the exit dialog stopped session tasks, a reminder
    about them is delivered to the session.
- The restart log is in the state dir (`aia` log `restart`), the answers in `answers.json`.

Fresh environment (`restart.fresh_env`, default true): the return command is typed from a one-shot private shell
script that starts from the service manager's environment instead of the old pane shell's, keeping the session's
working directory and a few markers; plugin bin dirs of the old session are dropped from `PATH`.
`Test: tests/test_restart.py::FreshEnvironment`.

Exit codes of `restart`: 0 done; 1 refused or not finished; 2 usage.

## `/self-restart` — `aia restart self [--no-wake] [--provider P] [--model M]`

The session asks to be restarted after its current turn:

1. The command checks immediately, in the session's own turn, that the return program is known (refuses with the
   message readable now), writes a request `self-<sid>.json` (valid 900 s) and tells the model to end the turn.
2. The `Stop` hook starts `aia restart run <name> --force --wait 120 [--then /wake-up]` detached from the session
   process (through `systemd-run` when available, with the session's `PATH` and `PYTHONPATH`), so the restart outlives
   the process it stops. One request runs once; a stale request is not executed.
3. Without `--no-wake` the session is woken with `/wake-up` after the restart; with `--no-wake` it is not.
   `Test: tests/test_restart.py::SelfRestart`.
4. `--provider P` / `--model M` move the session onto them: the request carries them and the Stop hook runs
   `aia restart run <name> … --provider P --model M` — the same code as `run --provider` (the recipe records the
   provider; the files are reconciled at the start, the recipe put back when the launch is refused while the old process
   still runs; wrapper checked). An unknown provider or a bad model is exit 2 at the request and no request file is
   written; `--provider` from a non-Claude role is refused as `run` refuses it. A request without options is unchanged.
   The request-time return-program check is skipped with `--provider` (the recipe sets the launcher; the deferred run
   checks after it). `Test: tests/test_restart_self_provider.py::SelfProvider`.

A restart of a background session stops it and resumes the conversation in the background; the home pin follows the
new session id.

On a **Codex role** (`adapter = "codex"`, skill `$ai-most-agents:self-restart`) `aia restart self` resolves the role by
`AIMOST_ROLE` and the session map, checks the role's tmux window and the trust of the engine's hooks
(`aia codex-hooks check`; untrusted — refuses and names `aia restart run <role>`), and writes the same request; the
Codex `Stop` hook (`turn_id` payload) fires it: the window is closed and opened again on the same mapped session
(`codex resume`), then `--then` (the wake-up skill mention `$ai-most-agents:wake-up`, not `/wake-up`) is typed into
its composer; `--no-wake` restarts without it. `Test: tests/test_codex.py::SelfRestart`.

## Wrapper contract — `aia identity`

An identity wrapper must END with an `exec` of the program named by `AIA_INNER` (`"${AIA_INNER:-claude-capped}"`);
a hard `exec claude-capped …` makes a provider change do nothing. `aia identity` brings a wrapper there without hand editing
([`session-settings.md`](session-settings.md), "Identity", has the contract itself):

- `aia identity ls [--json]` — the discovered identities (`providers.identities`): `name`, `path`, `ok` (the static check), `sessions`
  (recipes with that identity). Names and paths only, never file contents.
  `Test: tests/test_identity_tool.py::Listing`.
- `aia identity check <name> [--json]` — exit 0 when the last `exec` line runs `AIA_INNER` (forms `"$AIA_INNER"`, `${AIA_INNER:-…}`, with or
  without quotes), 1 with what is missing. An `AIA_INNER` mentioned elsewhere does not count. `Test: tests/test_identity_tool.py::Check`.
- `aia identity fix <name> [--dry] [--yes]` — the minimal edit: the program of the last line `exec claude-capped|claude …` becomes
  `"${AIA_INNER:-claude-capped}"`, its arguments stay. It prints a unified diff of that one line (no context lines). Without `--yes` (or with `--dry`) it
  stops there. With `--yes`: a backup `<file>.aia-bak-<UTC stamp>` beside the real file (mode 0600, so it is never executable and never
  taken for an identity), an atomic write (temp file in the directory, the file's mode kept, a symlink's target edited), a re-check, and on any failure the
  original is restored. A file that changed since it was read, or one the person cannot write (or whose directory), is left alone.
  An already met wrapper: "nothing to do". `Test: tests/test_identity_tool.py::Fix`.
- Refused with a reason and "not changed" (exit 1) — never a guess: no shell shebang (only sh/bash/zsh/dash/ksh), binary, CRLF or empty file; no `exec claude…`
  line, several of them, or one that is not the last command; an indented exec; a path (`/usr/bin/claude-capped`), a variable or another program; a continuation
  line (`\`) before or after; a pipe, list, redirection, backtick or `$(…)` after the program; `AIA_INNER` already used in another way.
  `Test: tests/test_identity_tool.py::Refusals`.
- `aia identity undo <name>` — restores the newest backup (and removes it); none — exit 1. `Test: tests/test_identity_tool.py::Undo`.
- Only a discovered identity found as a real file on `PATH` is ever touched (a path argument or an unknown name is exit 2).

## `aia up` and `aia close`

- An `mcode` role (an ai-most wake list entry for the name with `adapter = "mcode"`; `aia.mcode`, config
  `mcode.wake_list`, default `~/.config/aimost/wake.list`, env `AIA_MCODE_WAKE_LIST`) is not a Claude session: no role
  file, no transcript, no `claude agents --json` row. Its `--cwd` and `--model` come from the entry's `args` (the flags
  only `mcode exec` knows — `--permission`, `--max-steps`, `--timeout`, `--output-format`, … — are dropped for the TUI,
  `--no-ptc` and other TUI flags stay), its session id from the bridge's map `~/.local/state/aimost/adapters/mcode-sessions.json`
  (env `AIA_MCODE_SESSIONS`). It is live while a tmux window named after it runs `minimax-code`; its journal tail
  (`~/.minimax/v2/sessions/…/messages.jsonl`, env `AIA_MCODE_ROOT`) says whether a turn is running: an assistant record
  with a `stopReason` other than `toolUse` is idle, a user/assistant/`toolResult` record last is busy, no journal is
  unknown.
- `aia up <mcode role>` — refuses `already live (pid N)` when its window exists (the panel turns that into «перезапустить?»),
  refuses `--provider` (exit 2; the model comes from the wake list, `--model M` overrides it), needs the entry's `--cwd`
  directory, opens a tmux window named after the role in the role's tmux session (`agents`) running
  `cd <cwd> && exec mcode [--session <id>] [--model <m>] <TUI flags> <extra>` and waits for the `minimax-code` window;
  `--dry` prints the plan. `Test: tests/test_mcode.py::Up`.
- `aia close <mcode role>` — TERM the `minimax-code` pane process, wait up to `close.exit_timeout`, take the window
  down (`kill-window`); busy or unknown by the journal refuses `not idle (mcode: …)` unless `--force`; without `--yes`
  it only shows the plan. `Test: tests/test_mcode.py::Close`.
- `aia restart run <mcode role>` — the window is taken down and opened again on the same mapped session (`--model M`
  override; `--dry` prints the plan or the busy refusal with the `--force` hint; `--provider` and `--then` are refused,
  exit 2). `Test: tests/test_mcode.py::Restart`.

- `aia up <name> [--provider P] [--model M] [--dry] [--ephemeral] [--cwd DIR] [--home DIR]
  [--dangerously-skip-permissions] [--wake [--relaunch on|warn|off]] [--task TEXT | --task-file FILE]
  [-- <aia tab open args>]` — the one-command start (the short guide: [`launch-quickstart.md`](launch-quickstart.md)).
  Refuses a live interactive name; a
  live **background** session is moved into a tmux tab: `claude stop <id>`, wait until it is gone, then `aia tab open`
  with `--resume <the background session's conversation id>` (the live id, not a possibly stale recipe one); `--dry`
  shows that plan and stops nothing. `--provider`
  records the launcher in the recipe first; for a name without a recipe yet the alias is not recorded but rides to
  `aia tab open --provider P` for this start (an identity wrapper is refused as a provider). `--model M` (same rule as
  `aia tab bg --model`; a bad name or a missing value is a usage error, exit 2) rides to `aia tab open` as a claude
  argument after `--` (`-- --model M`); for a session without a role the recipe's old `--model <old>` /
  `--model=<old>` pair is dropped so the launch has exactly one `--model <M>` (the override), every other recipe arg
  stays. `--cwd DIR` — the directory of a session without a role file (refused, exit 2, when `<name>` has a role file;
  a missing directory is exit 2): the start is there, and the recipe's conversation is not resumed by force (tab open
  resumes `<name>` in that directory when it has one); a name with neither a role file nor a recipe nor `--cwd` is
  refused. `--home DIR` pins the session's work home (`aia tab open --home`). `--dangerously-skip-permissions` puts the
  flag on the claude line unless the role line or the recipe's args already have it. `--wake` records the name in the
  ai-most wake list (`aimost wake add <name> [--relaunch …]`, default relaunch `warn`; `--relaunch on|warn|off` implies
  `--wake`); an entry already in the wake list is never overwritten — said and left alone. `--task TEXT` /
  `--task-file FILE` (one or the other, exit 2; the file is read before anything starts, an empty task is exit 2) puts
  the task into the session's ai-most inbox (`aimost inbox put <name> <text> --from <AIMOST_ROLE or aia> --kind
  message`). The order is: tab → wrapper check (pid, `is up`) → wake → task; wake and task happen only when the
  session came up; a wake/task failure (or no ai-most bridge, `AIA_AIMOST=-`) says so and exits 1 — the tab is already
  open. `--dry` prints the whole plan (tab args, wake, task) and does nothing. A role session is opened by
  its role (and resumes the recipe's conversation, going to the transcript's directory if the role has no `workdir:`);
  a session without a role file is opened from its recipe: the recipe's directory, session id and arguments — old
  builder-generated `--settings` snapshots are dropped and rebuilt from the current recipe settings, a
  user-supplied `--settings` is kept. Default tmux session is `agents`; after start
  the wrapper is checked (`aia check` for all): the session must not have `CLAUDE_CODE_CHILD_SESSION`, and must have
  `AIA_LAUNCHER` (or `AIA_IDENTITY`) when its recipe names a launcher or an identity. A role of another harness
  (`mcode`, `codex`, `opencode`, `pi`) refuses `--cwd`, `--home` and `--dangerously-skip-permissions` (exit 2);
  `--task`/`--task-file` are delivered after its window is up, `--wake` finds it in the wake list already.
  `Test: tests/test_sessions.py::Up::test_no_role_up_rebuilds_settings_from_the_recipe`,
  `tests/test_sessions.py::Up::test_model_rides_to_tab_open_for_a_role_session`,
  `tests/test_sessions.py::Up::test_model_overrides_the_recipes_old_model`,
  `tests/test_sessions.py::Up::test_a_live_background_session_is_moved_into_a_tab`,
  `tests/test_sessions.py::Up::test_dry_up_of_a_background_session_shows_the_move_and_stops_nothing`,
  `tests/test_sessions.py::Up::test_one_command_starts_the_tab_wake_and_task_from_a_directory`,
  `tests/test_sessions.py::Up::test_wake_leaves_an_existing_entry_alone`,
  `tests/test_sessions.py::Up::test_a_task_file_is_read_and_delivered`,
  `tests/test_sessions.py::Up::test_task_and_task_file_are_refused_together`,
  `tests/test_sessions.py::Up::test_a_missing_or_empty_task_file_is_a_usage_error_and_starts_nothing`,
  `tests/test_sessions.py::Up::test_wake_and_task_without_a_bridge_fail_loudly_after_the_start`,
  `tests/test_sessions.py::Up::test_dry_prints_the_wizard_plan_and_changes_nothing`,
  `tests/test_sessions.py::Up::test_cwd_is_refused_for_a_role_and_for_a_missing_directory`,
  `tests/test_sessions.py::Up::test_no_role_args_with_a_directory_override_does_not_resume_the_recipes_conversation`,
  `tests/test_sessions.py::Up::test_provider_for_a_name_without_a_recipe_rides_to_tab_open`,
  `tests/test_sessions.py::Up::test_skip_permissions_is_not_duplicated`.
- `aia close <name> [--yes] [--force]` — an idle session whose process is a real `claude` session of its own (not the
  background daemon, not an ancestor of the command itself). A busy session (interactive status, or a background one
  whose state is not `done` — e.g. `blocked`) refuses with `not idle (…)` unless `--force`, which closes it anyway
  (the turn is cut; interactive: TERM, then KILL after `close.exit_timeout`). A background session is stopped through
  `claude stop <id>` (the daemon's pid is not killed); an interactive one: the process and its wrappers (shells above
  it that carry `-n <name>` or `close.wrapper_markers`, up to tmux), waits up to `close.exit_timeout`, removes tmux
  windows named `<name>` (browser views excepted). Without `--yes` it only shows what it would stop.
  `Test: tests/test_sessions.py::Close::test_busy_is_closed_with_force`,
  `tests/test_sessions.py::Close::test_background_close_stops_by_claude_stop_after_force_when_blocked`,
  `tests/test_sessions.py::Close::test_background_idle_is_closed_without_force`.
- `aia provider <name>` — the recipe's launcher (and identity) and whether a person set it.
- `aia session copy <from> <to>` — a new named session from a recipe (`session-settings.md`).

## `aia tab` commands

- `aia tab open <role> [--new | --resume <uuid>] [--name <name>] [--home <dir>] [--provider <alias>] [--identity <wrapper>] [--session <s>] [--no-verify] [--ephemeral] [-- <claude args>]`
  — opens the session in a tmux tab of the `agents` session. Without `--new`/`--resume` it resumes the most recent
  transcript named `<name>` in the session's directory; a role whose recipe names a conversation (`session_id`) and
  has no such transcript there takes the recipe's session and opens it in the transcript's own directory.
  `aia tab open <name> --cwd <dir>` is a session without a role.
  The launch goes through `launch.build`; the agent's claude-harness flags (manifest `harnesses.claude.args`, else an
  older role `launch:` line — flags only; the default `tab.launch` line supplies the program and `--agent`/`-n`), the
  session's provider from its recipe (`launcher`, else `--provider <alias>` of this call for a session without a
  recipe, else plain `claude`) and the person's provider choice in the recipe apply.
  The account wrapper (identity): the recipe's when it is the person's word (`user_set`, also a cleared one), else the
  recipe's recorded one (its `launcher` or `identity` being an identity wrapper — then the provider program is plain
  `claude`); `--identity <wrapper>` (a discovered one, else exit 2) beats all — the
  panel's «Новый агент» uses it. The line typed is `AIA_INNER=<provider> AIA_IDENTITY=<identity> <identity> …`.
  `Test: tests/test_tab.py::Open::test_resumes_last_session_of_the_name_from_role_dir_with_bars`,
  `tests/test_tab.py::Open::test_role_with_a_recipe_resumes_its_conversation_from_another_directory`.
- **No `/background` in an interactive tab.** The line `aia tab open` types (and the line `aia restart` types for the
  return) starts with `CLAUDE_CODE_DISABLE_AGENT_VIEW=1`: Claude Code then refuses `/background` and `/bg` inside the
  tab (a role sent to the background by hand was closed by Claude Code after an hour idle). Only that process carries
  the variable: `aia tab bg`, `claude --bg` and its relaunch, and the tools' own `claude agents --json` never do (a
  `CLAUDE_CODE_*` variable of a calling session is dropped — `freshenv`), and nothing is written into the provider's
  `settings.json` (it would break `--bg`, the bridge's relaunch and the liveness poll). `tab.block_bg: false` turns it
  off for all, `tab.bg_allowed` (name globs) for those sessions. The session stays an ordinary interactive one for
  `claude agents --json` and `aia restart ls`.
  `Test: tests/test_tab.py::Open::test_interactive_tab_blocks_background_by_environment_and_the_config_can_turn_it_off`,
  `tests/test_tab.py::Background::test_bg_never_carries_the_agent_view_block`,
  `tests/test_restart.py` (the typed return line starts with the variable).
- `aia tab bg <role> [--name <name>] [--resume <uuid>] [--model <m>] [--no-verify] [--ephemeral] ["<prompt>"]` — a background session
  (`claude --bg`); with `--resume` the prompt defaults to `/wake-up`, the home pin moves to the new session id. The
  recipe's own `args` (the person's extras) are carried; a `--model` of the recipe is replaced by the call's or the
  session's model. The
  model name: latin letters of any case, digits and `. _ / ~ : @ + [ ] -`, starting with a letter, digit or `~`, up to
  101 characters, no spaces; `Test: tests/test_tab.py::Background::test_model_and_tiers`.
- `--ephemeral` (`aia tab open`, `aia tab bg`, `aia up`) — a one-shot session: the launcher exports `AIA_EPHEMERAL=1`
  into the session; `recipe.record` sees it in the SessionStart hook's environment and marks the recipe `ephemeral: true`
  (a later start of the same name keeps the mark). The panel forgets a stopped ephemeral agent from its registry — no
  «не запущен» stand-in; a live one is shown as any agent; the recipe, transcript and usage stay. `aia forget <name>… |
  --match GLOB [--stopped]` removes names from the panel registry by hand.
  `Test: tests/test_tab.py::Open::test_ephemeral_flag_exports_the_marker_and_a_recipe_mark_keeps_it`,
  `tests/test_tab.py::Background::test_bg_ephemeral_flag_sets_the_marker_in_the_session_environment`,
  `tests/test_sessions.py::Up::test_ephemeral_flag_is_passed_to_tab_open_before_the_extras`,
  `tests/test_recipe.py::Record::test_ephemeral_mark_comes_from_the_environment_and_stays`, `tests/test_forget.py`.
- `aia tab attach <name>` — a background session in a new tab (`claude attach <name>`).
- `aia tab ls` — tabs of the multiplexer sessions: live state, pid, status (`superseded → <new id>` for an old row whose
  conversation continues in another live session).

All of them ask `launch.build` for the launch (see [`launch-builder.md`](launch-builder.md)).
