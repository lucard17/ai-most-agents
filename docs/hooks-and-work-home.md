# Work home and hooks — behaviour canon

The plugin (`hooks/hooks.json`, `bin/aia-hook`) gives every named Claude Code session a pinned work home, records its
return recipe, tells it its real context size, applies `/session-config`, runs its self-compaction and self-restart
requests, and guards the unattended flow. This file is the source of rules; `Test:` names the test that keeps each rule.

## Work home

A work home is one folder per task, pinned to the session id. Its files are read in order — **`focus.md` → `context.md`
→ `log.md`** → everything else the task keeps:
- `focus.md` — the brief for the first moves: the owner's goal for now as a line `Цель: …` (also `Goal:`; the
  self-check nudge quotes it, [`self-check.md`](self-check.md)), the next step (1–3 concrete actions), what waits for
  the person, timers/deadlines, pointers; ≤ 15 lines, cleared and written anew before every compaction/restart;
- `context.md` — the current state, rewritten in place before every compaction;
- `log.md` — the history (what was done and checked), appended over time;
plus whatever else the task keeps. What goes into the home is sorted by class — no size limits, by importance
(proposal of the infra-2 role, accepted by l17 29.12): **A — the turn's entry** (`focus.md`), **B — the state**
(`context.md`, rewritten in place; a fact that no longer bears on the next decision leaves A and B), **C — on demand**
(`log.md`, catalogues, old reports: kept by pointer, read by grep, never loaded whole), **D — not in the home**
(reproducible by a command or in the primary source: a link or the bin). `/pre-compact` writes the home by these
classes and `/sleep` cleans it by them. Secrets (keys, tokens, passwords) are never kept in the home — only a pointer
line saying where one lives, without the value; a secret found in a home is not moved or deleted while no copy is
confirmed — the owner of its store confirms the copy by comparing hashes without printing the values, writes the
verdict with a date into the home's `context.md`, and only then the file goes to the bin (`mv`, not `rm`).
`Test: tests/test_precompact_skill.py`, `tests/test_sleep_skill.py::Texts::test_the_rules_of_the_sleep_are_in_the_skill`.
The pin file is config `home.pin` (default
`{data}/pins/{session_id}`); its first line is the home path — absolute, or relative to the project root when the pin
keeps the project's own pin format (`home.pin` in the project's `.claude/ai-most-agents.json`).
`Test: tests/test_home.py::Home::test_pin_means_the_same_from_any_project_dir`,
`tests/test_home.py::Home::test_project_pin_template_keeps_relative_paths`.

- `aia home set [<dir>]` pins the given dir (created if needed), else the default `<main copy of the repo>/.work/<session
  name>/`. The session must have a name (`/rename`) and its directory must be in a git repository; the home is put in
  the main working copy, not a linked worktree (a removed worktree would take the home with it), and an explicit home
  inside a linked worktree gets a warning. `/` and spaces in the name become `-`.
  `Test: tests/test_home.py::Home::test_default_home_is_repo_work_session_name`,
  `tests/test_home.py::Home::test_from_a_linked_worktree_the_home_goes_to_the_main_copy`,
  `tests/test_home.py::Home::test_explicit_home_in_a_linked_worktree_warns`,
  `tests/test_home.py::Home::test_unnamed_session_refused`, `tests/test_home.py::Home::test_outside_git_refused`.
- A home inside a `.work/` directory makes that directory ignore itself (`.work/.gitignore` = `*`); an existing
  `.gitignore` is kept. `Test: tests/test_home.py::Home::test_work_dir_stays_out_of_git`.
- `aia home show` prints the pinned home and the age of its `context.md`; no pin — exit 1 with the hint.
- A resumed background session gets a new session id: `home.rebind` moves the pin to it, never over an existing pin.
- A launcher with `--home <dir>` (`AIA_HOME_PIN` in the session's environment) pins that home at `SessionStart` only
  when the session has none; an existing pin is never overwritten.
  `Test: tests/test_tiers_budget.py::SessionStart::test_launcher_home_is_pinned_when_none_exists`,
  `tests/test_tiers_budget.py::SessionStart::test_launcher_home_never_overwrites_a_pin`.
- `context.md` is rewritten by `/pre-compact`, read back by `/wake-up` (check every anchor line against the world) and
  required fresh before a self-compaction request (see [`idle-compaction.md`](idle-compaction.md)).
- `focus.md` is the first file of the home: `/pre-compact` rewrites it, `/wake-up` reads it first, and
  `aia compact request` with no argument takes the focus from it (whitespace-normalized to one line; an explicit argument
  wins); a request with neither gives code 2 naming `focus.md`.
  `Test: tests/test_compact.py::Home::test_no_argument_reads_focus_md_of_the_home`,
  `tests/test_compact.py::Home::test_an_explicit_argument_wins_over_focus_md`,
  `tests/test_compact.py::Home::test_no_argument_and_no_focus_md_is_code_2`.
- Hygiene: `rm-home` lets a plain `rm` whose every path resolves inside the session's own home (the pin, else the launcher's `AIA_HOME_PIN`, else the default
  `<main copy>/.work/<session name>/` — so also a session with no pinned home; or a scratch path
  carrying the session id) through without the permission prompt. It never denies, never deletes, and is silent
  everywhere else (outside paths, `..`, command substitution, chaining, non-plain `rm`).
  `Test: tests/test_rm_home.py::RmHome::test_plain_rm_in_home_allows`,
  `tests/test_rm_home.py::RmHome::test_scratch_path_carrying_the_session_id_allows`,
  `tests/test_rm_home.py::RmHome::test_path_outside_is_silent`,
  `tests/test_rm_home.py::RmHome::test_chaining_is_silent`.
- **Named work homes — the home guard** (`src/aia/home_guard.py`, config `home.guard_dir`): off by default (empty).
  A project whose cross-session homes are named folders under one directory (the mp workspace: `temp/<name>/`) sets
  `home.guard_dir` (e.g. `temp`); the passport file is `home.guard_passport` (default `CLAUDE.md`), a home is
  *living* when its passport or folder was touched within `home.guard_fresh_days` (45), and at most
  `home.guard_max_listed` (12) are listed. Then `SessionStart` lists the living homes (`<guard_dir>/<name> — <desc>`
  from the passport's `**Что …**` line or its `# heading`, newest first; `sessions` and `agent-state` skipped) and the
  session's pin; an owner prompt pins a home on phrases like «пин папки temp/<имя>» / «работаем в temp/…» / `/pin`
  (an existing folder, an owned role/session home not yet created — with the reminder to create the folder and
  passport — else a bare word naming an existing folder; nothing matched — a refusal naming the phrase) and unpins on
  «сними пин» / `unpin` (a `не … пин` phrase is not an unpin); pinning injects the head of the home's passport (4000
  characters), a folder without a passport gets a warning; a prompt that starts as another session's message
  (`<cross-session-message`, `Another Claude session sent a message:`, `<task-notification>`,
  `[SYSTEM NOTIFICATION`) never pins or unpins. `PreToolUse` of `Edit`/`Write`/`NotebookEdit`/`MultiEdit` and writing
  `Bash` commands refuses a target in the guard folder outside the pinned home when it is `<guard_dir>/sessions/**`,
  a new top-level folder that is not an owned role/session home, or a path with `..`; a new owned home is allowed
  with the passport reminder; an existing folder (even another home) and every read are allowed — the pin declares a
  home, it does not lock the session in; a heredoc body and non-target arguments are data, not targets. The pin lives
  in `{data}/home-guard/<session_id>` (relative path from the project root).
  `Test: tests/test_home_guard.py`, `tests/test_home_guard.py::Texts::test_session_start_lists_living_homes_newest_first_and_skips_state_and_old`,
  `tests/test_home_guard.py::Pin::test_a_message_of_another_session_or_a_notice_never_pins`,
  `tests/test_home_guard.py::Writes::test_a_write_into_sessions_is_refused`.

## Hooks

Every hook is `bin/aia-hook <name>` with the hook JSON on stdin. Every hook exits 0 and only speaks as hook JSON on
stdout; an exception is logged (`state.log("hooks", …)`) and never breaks the session.
`Test: tests/test_tiers_budget.py::Budget::test_never_fails` (the `budget` hook; the other hooks share the same wrapper).

### `StopFailure` — `stop-failure`

A turn failed with an API error (Claude Code's `StopFailure` hook; payload `error` — `rate_limit`, `billing_error`,
`account_on_hold`, `overloaded`, … —, `error_details`, `last_assistant_message`, `session_id`, `cwd`). A limit-class
failure — `error` in `rate_limit` / `billing_error` / `account_on_hold`, or an error text naming a quota / limit —
is reported to `limits.notify_role`'s ai-most inbox as
`<role> встала по лимиту: <error> (подписка <provider>)` (`aimost inbox put <target> … --from <role>`); the role comes
from the recipe by session id (else the session title, else the cwd basename) and the provider from the recipe's
launcher without `claude-`. One report per role+error per `limits.notify_cooldown` (default 600 s, kept in
`{data}/limit-stops.json`); an empty `notify_role` only logs. Other error classes are silent. Besides that notice, every
failure of a provider class (`hooks.classify_failure`: rate_limit, overloaded, server_error, connection, billing — the one
place the classes are decided) is appended to `{state}/fallback/<session>.jsonl` for the provider fallback
(`docs/fallback.md`); the hook never restarts anything.
`Test: tests/test_limit_watch.py::StopFailure::test_a_limit_stop_is_reported_once_and_a_cooldown_applies`,
`tests/test_limit_watch.py::StopFailure::test_non_limit_errors_are_silent_and_a_quota_text_counts`,
`tests/test_limit_watch.py::StopFailure::test_empty_notify_role_and_missing_recipe_still_report_the_role_name`,
`tests/test_limit_watch.py::StopFailure::test_the_hook_cli_dispatches_stop_failure_and_exits_zero`,
`tests/test_limit_watch.py::StopFailure::test_the_plugin_declares_the_stop_failure_hook`,
`tests/test_fallback.py::Classifier::test_the_sample_errors_get_their_class`,
`tests/test_fallback.py::Hook::test_the_stop_failure_hook_appends_the_failure_and_restarts_nothing`.

### `SessionStart` — `session-start`

1. With no pinned home and `AIA_HOME_PIN` set, pins that home (see above).
2. Emits one context line: the pinned home and `context.md` age (`missing` / `updated N min ago`), or — no home — the
   hint to pin one (`aia home set`).
   `Test: tests/test_tiers_budget.py::SessionStart::test_pinned_home`,
   `tests/test_tiers_budget.py::SessionStart::test_pinned_home_without_context`,
   `tests/test_tiers_budget.py::SessionStart::test_no_pin_hint`,
   `tests/test_tiers_budget.py::SessionStart::test_no_session_id_silent`.
3. Records the session's return recipe (see [`recipes-and-restart.md`](recipes-and-restart.md)).
4. On `source = "clear"` (`/clear` gives the same process a new session id): the home pin of the previous conversation
   moves to the new id (`home.rebind`, before step 2 so the emitted line already names the home); the recipe is
   re-recorded with the new id by step 3; the quiet window of a self-clear follows the new id (`quiet.carry`).
   `Test: tests/test_compact.py::ClearSessionStart::test_session_start_on_clear_moves_the_home_pin_and_rerecords_the_recipe`.
5. On `source = "compact"` the session's quiet window closes (`{state}/quiet/<sid>.json`, [`idle-compaction.md`](idle-compaction.md)):
   the compaction is done and the session may receive messages again.
   `Test: tests/test_compact.py::QuietWindow::test_the_session_start_after_the_compaction_closes_the_window`.

### `UserPromptSubmit` — `prompt`

1. Refreshes the recipe when it is of an older version or disagrees with the session's environment.
2. Applies `/session-config …` by the session id (`session_config.handle`) and emits its one-line answer.
3. Else, if the reply-shape mode is `remind` and the previous answer was a wall of text, emits the one-line reminder;
   else the self-check `remind` mark of the previous answer (`docs/self-check.md`).
   `Test: tests/test_reply_shape.py::Guard::test_remind_does_not_block_and_the_next_prompt_carries_one_line`,
   `tests/test_self_check.py::Guard::test_remind_marks_and_the_next_prompt_carries_the_line`.
   The self-check turn counter of the session id is reset here (a new prompt starts a new turn).
   A Codex payload (`turn_id`) skips steps 1–2 (a Codex role has no slash-command hook and its config is the
   `aia session-config` skill/CLI) and only emits the reply-shape reminder.
   `Test: tests/test_reply_shape.py::CodexGuard::test_remind_mode_and_the_next_codex_prompt_carries_the_line`.
4. Closes the session's quiet window of a self-compaction (`{state}/quiet/<sid>.json`) on any prompt except
   `/compact` and `/clear`: the typed `/compact` keeps it open, the queued `/wake-up` or a person's own prompt ends it.
   `Test: tests/test_compact.py::QuietWindow::test_interactive_compact_keeps_the_window_until_the_compaction_ends`.

### `Stop` — `stop`

The guard runs first; a blocked stop does not start anything that waits for the turn's end.

1. `ask_guard`: when the turn's last lines end with a question to the person and `AskUserQuestion` was not called in
   this turn, the stop is blocked (`decision: block`) with a reminder to ask with buttons. Never for a session without
   a person (background, `-p`), never on the repeated stop (`stop_hook_active`); a rhetorical question mid-text is not
   a question to the person; `ask_guard.enabled: false` switches it off.
   On a Codex payload (`turn_id`, `last_assistant_message`, `transcript_path` = the rollout) the buttons are
   `request_user_input` (a `function_call`/`custom_tool_call` named `request_user_input*` or a `RequestUserInput`
   item in the last turn of the rollout), the reason names that tool, and `codex exec`/`codex review` sessions have
   no person (`procs.codex_exec_ancestor`).
   `Test: tests/test_ask_guard.py::Guard::test_text_question_blocks`,
   `tests/test_ask_guard.py::Guard::test_buttons_in_this_turn_pass`,
   `tests/test_ask_guard.py::Guard::test_a_blocked_stop_does_not_fire_the_compaction`,
   `tests/test_ask_guard.py::CodexGuard::test_text_question_blocks_and_names_request_user_input`,
   `tests/test_ask_guard.py::CodexGuard::test_request_user_input_in_this_turn_passes`,
   `tests/test_ask_guard.py::CodexGuard::test_request_user_input_item_completed_counts_too`,
   `tests/test_ask_guard.py::CodexGuard::test_a_call_in_an_earlier_turn_does_not_count`,
   `tests/test_ask_guard.py::CodexGuard::test_codex_exec_has_no_person`,
   `tests/test_ask_guard.py::CodexGuard::test_a_blocked_stop_does_not_fire_the_compaction`.
2. `reply_shape`: a wall-of-text answer (after cutting code and quotes: longer than `short` chars and no markup, or a
   paragraph longer than `paragraph_chars` / `paragraph_lines`) is handled by the mode — `off`, `remind` (a mark, no
   block, the next prompt carries the reminder) or `block` (the stop is blocked once per turn). The mode is the
   session's `/session-config reply-shape …`, else `reply_shape.mode`. A session without a person is never judged;
   every judged answer is logged and `aia stats` counts the firings. The same runs for a Codex Stop payload (text
   from `last_assistant_message`).
   `Test: tests/test_reply_shape.py::Guard::test_block_mode_blocks_a_wall_once`,
   `tests/test_reply_shape.py::Guard::test_the_question_check_comes_first`,
   `tests/test_reply_shape.py::CodexGuard::test_block_mode_blocks_a_codex_wall_once`,
   `tests/test_reply_shape.py::CodexGuard::test_a_codex_exec_session_is_not_judged`,
   `tests/test_reply_shape.py::CodexGuard::test_question_check_comes_first_for_codex`,
   `tests/test_reply_shape.py::CodexGuard::test_codex_session_config_sets_the_reply_shape_mode`.
2a. `self_check`: a turn whose last answer reports waiting on a rule, a window or a limit is judged by
   `self_check.mode` — `off`, `remind` or `block` (the default; blocked once per turn); the reason asks for the goal,
   the contradiction and a bypass or a card, the result event as the watch target and the premise of a done action
   ([`self-check.md`](self-check.md)). A question asked with buttons in the turn passes; the same runs for Codex.
   `Test: tests/test_self_check.py::Guard::test_block_mode_blocks_a_wait_once`,
   `tests/test_self_check.py::CodexGuard::test_a_codex_wait_blocks_and_names_the_card`,
   `tests/test_self_check.py::Guard::test_the_question_check_comes_first`.
3. `compact.fire <sid>` — executes a pending self-compaction request, if any
   ([`idle-compaction.md`](idle-compaction.md)); `restart.fire_self <sid>` — a pending `/self-restart` request
   ([`recipes-and-restart.md`](recipes-and-restart.md)).

### `PostToolUse` (`*`) — `budget`

Tells the session its real context size at its thresholds.

- Remembers the session's own process environment (`claude.remember_env`) for idle and stats whatever the thresholds.
- Thresholds (`effective.tiers`, order in `session-settings.md`): the session recipe's `tiers`, else the role row of
  `context.tiers`, else the environment `AIA_CONTEXT_TIERS` (`<advice> <require> <autocompact>`), else config
  `context.default_tiers`. No thresholds: silent. `Test: tests/test_effective.py::AllCallersAgree::test_role_row`.
  `Test: tests/test_tiers_budget.py::Budget::test_recipe_tiers_override_env`,
  `tests/test_tiers_budget.py::Budget::test_default_tiers_from_config`,
  `tests/test_tiers_budget.py::Budget::test_silent_without_thresholds`.
- Context tokens from the last usage record of the transcript; window from `claude.session_window`; `pct = 100 ×
  tokens // window`. Level 2 at `require`, level 1 at `advice`; the level is kept per session id in the budget state
  dir — each threshold fires once per crossing, going below the lower threshold resets it, falling from `require` to
  `advice` does not advise again. Level 2: «run `/self-compact` now, at this step boundary»; level 1: «plan a
  `/self-compact` at the next step boundary».
  `Test: tests/test_tiers_budget.py::Budget::test_require_crossing_once`,
  `tests/test_tiers_budget.py::Budget::test_advice_once_then_require`,
  `tests/test_tiers_budget.py::Budget::test_below_advice_is_silent_and_resets`,
  `tests/test_tiers_budget.py::Budget::test_falling_from_require_to_advice_does_not_advise`.
- The same entry runs the self-check nudge ([`self-check.md`](self-check.md)): after `self_check.every_tools` tool
  calls (or `self_check.every_minutes` minutes) of one turn the context gets one reminder line quoting the `Цель:` line
  of the pinned home's `focus.md`. `Test: tests/test_self_check.py::Nudge::test_the_nudge_fires_on_the_tool_threshold_and_quotes_the_goal`,
  `tests/test_self_check.py::Nudge::test_the_prompt_resets_the_turn_counter`.

### `PreToolUse` (`Bash`) — `rm-home` and `bash-lint`

- `rm-home` — see "Work home" above.
- `bash-lint` — refuses a Bash command with `${` inside double quotes (Claude Code would stop for a permission prompt
  on it), with a hint how to rewrite it; single quotes, backslash escapes, the bodies of quoted heredocs (`<<'EOT'`,
  `<<"EOT"`, `<<\EOT`, `<<-`) and the body of `$( … )` are not flagged. It also refuses a backtick inside double
  quotes — bash runs the text between backticks as a command (a message with `` `yes` `` in it hung a session for 17
  minutes with an endless command substitution, 30.12), with a hint to put the text in single quotes, a quoted
  heredoc or a file (or to use `$( … )` for a real command).
  Codex normalises its shell tool to `tool_name: "Bash"` with `tool_input.command`, so the same hook and deny answer
  (`hookSpecificOutput.permissionDecision: "deny"`, `permissionDecisionReason`) work on its `PreToolUse` payload.
  It also refuses a command that calls the panel's answer endpoint (`/api/ask/answer` with curl, wget, python, node …):
  a session never answers a question for the owner (`docs/node-and-panel.md`, "Questions").
  `Test: tests/test_bash_lint.py::BashLint::test_a_session_cannot_call_the_panels_answer_endpoint`,
  `tests/test_bash_lint.py::BashLint::test_brace_in_double_quotes_is_denied_with_a_hint`,
  `tests/test_bash_lint.py::BashLint::test_backtick_in_double_quotes_is_denied_with_a_hint`,
  `tests/test_bash_lint.py::BashLint::test_safe_shapes_pass_silently`,
  `tests/test_bash_lint.py::BashLint::test_codex_pre_tool_use_payload_uses_the_same_normalised_tool_name`.

## An answer from chat closes the terminal dialog

A question asked with `AskUserQuestion` is also mirrored into chat by the bridge ai-most. An answer given there (or in a
panel) only changes the bridge's record; this part types it into the dialog, which otherwise stays open.

1. PreToolUse of `AskUserQuestion` (`aia-hook ask-watch`) starts one detached watcher per tool use (`aia ask watch`) and
   returns at once with no output: it never delays or refuses the question. No watcher for a subagent, a background or
   `-p` session, a session outside tmux, without `aimost`, or with `ask_answer.enabled: false`.
   `Test: tests/test_ask_answer.py::Hook::test_starts_one_detached_watcher`, `tests/test_ask_answer.py::Hook::test_no_watcher`,
   `tests/test_ask_answer.py::Hook::test_one_watcher_per_tool_use`.
2. The watcher reads the record (`aimost ask ls|show`) every `ask_answer.poll` s (3). It ends when the question is
   answered in the terminal or cancelled, the transcript has the dialog's tool result, the session process is gone, or
   after `ask_answer.max_hours` (24). A failing `aimost` call is retried.
   `Test: tests/test_ask_answer.py::Watch::test_ends_without_a_key`,
   `tests/test_ask_answer.py::Watch::test_part_of_an_answer_waits_and_a_failing_aimost_is_retried`.
3. It types only an answer from chat or a panel that covers every question of the dialog, under the session's lock, and
   only while the screen shows this very dialog: at the bottom of the pane, with the question's text and every option's
   label and description (compared without whitespace). The screen is read before every key and checked after it. An
   input line, another question, a cut-off question or a pane in copy mode get no key; after `ask_answer.tries` (5)
   failed tries it gives up. `Test: tests/test_ask_answer.py::NothingPressed::test_another_question_on_the_screen`,
   `tests/test_ask_answer.py::NothingPressed::test_the_same_question_with_other_options`,
   `tests/test_ask_answer.py::NothingPressed::test_an_input_line_and_a_closed_dialog`,
   `tests/test_ask_answer.py::NothingPressed::test_a_question_cut_off_by_a_small_pane`,
   `tests/test_ask_answer.py::Watch::test_gives_up_after_the_tries`, `tests/test_ask_answer.py::Watch::test_a_locked_session_is_not_typed_into`.
4. A single choice is picked by its number; a multi-select sets each checkbox and confirms; several questions are
   walked in order and the submit screen is confirmed only when it lists these answers. An answer that is not an option's
   label goes into the "Type something" row as one line without control characters (at most 1500 characters); a text
   somebody already typed there is left alone. `Test: tests/test_ask_answer.py::Keys::test_single_choice`,
   `tests/test_ask_answer.py::Keys::test_free_text_goes_to_the_type_something_row_on_one_line`,
   `tests/test_ask_answer.py::Keys::test_multi_select_and_its_free_text`, `tests/test_ask_answer.py::Keys::test_several_questions_and_the_submit_screen`,
   `tests/test_ask_answer.py::NothingPressed::test_text_somebody_else_typed_is_left_alone`,
   `tests/test_ask_answer.py::NothingPressed::test_the_submit_screen_is_not_sent_with_other_answers`.
5. The log `ask-answer.log` in the state dir has the question id, the tool id and the outcome, never the question or the
   answer. `Test: tests/test_ask_answer.py::Watch::test_an_answer_is_typed_and_the_log_holds_no_text`.

6. `aia ask once [--dry-run]` (every 30 s with `contrib/systemd/aia-ask.timer`; idle and busy sessions are skipped without asking the bridge,
   Test: `tests/test_ask_answer.py::Once::test_the_bridge_is_not_asked_while_no_session_can_have_a_dialog`) is the same for sessions that run without the hook: one pass over the bridge's dialog
   questions asked in the last 24 h and answered in chat or a panel. A key is pressed only for a live session whose pane
   shows that dialog and whose transcript has the call without its result, through the same code and the same per-dialog
   lock as the watcher, so the two never press together. It prints `<q> <verdict>`; `--dry-run` presses nothing
   (`would type`). `aia dispatch once` runs it with `ask_answer.dispatch: true` (default off).
   `Test: tests/test_ask_answer.py::Once::test_the_open_dialog_of_a_live_session_is_answered`,
   `tests/test_ask_answer.py::Once::test_dry_run_presses_nothing`,
   `tests/test_ask_answer.py::Once::test_no_key_for_a_closed_old_or_watched_question`,
   `tests/test_ask_answer.py::Once::test_the_dispatcher_runs_the_pass_only_when_switched_on`.

The screens are those of Claude Code 2.1.358 (`tests/fixtures/ask/`); a version that draws the dialog differently gets
no key. End to end: `deploy/container/tests/test_ask_answer.sh`.

## Skills and project extra steps

The plugin's skills: `home` (pin/show the work home), `pre-compact` (move state into files before compaction),
`wake-up` (read the home and check it against the world; step 7 runs `aia tasks show` and actualises the state —
`docs/tasks.md`), `self-compact`, `self-restart`, `session-config`, `sleep`
(nightly self-care of the role's own home and memory without a person: obvious junk cleaned, `context.md` rewritten in
place, memory checked against the world, a `## Sleep <date>` block as the summary; never edits repository instructions —
only proposals — or anything outside the role's own home and memory; no chat posts, no commits;
`Test: tests/test_sleep_skill.py`), `ask` (a question to the owner in the place the bridge chooses — the
`AskUserQuestion` dialog in `cli` mode (its mirror card is posted by the bridge), a chat card with buttons
`aimost post --ask <spec>.json` in `chat` mode; one decision per question, the recommended option first, the answer
as an `answer` event; `Test: tests/test_skill_ask.py`). The same text is installed into the container image
(`/opt/aia-plugin/skills`).
`aia steps pre-compact|wake-up|sleep` prints the project's extra steps for a skill — config `extra_steps.<skill>`
(default `.claude/sessions/<skill>.md` for all three, relative to the project root) — the skill follows them when
present.

### MiniMax Code (`mcode`) roles — `mcode/skills/` and `bin/aia-mcode-skills`

mcode does not read Claude Code plugins: its skills live in `~/.minimax/skills/<name>/SKILL.md` (project ones under
`<dir>/.minimax/skills`, `<dir>/.claude/skills`, `<dir>/.agents/skills`) and it reads `CLAUDE.md` instructions from the
project root down to the cwd (AGENTS.md when a directory has no CLAUDE.md; its global instructions are
`~/.minimax/AGENTS.md`). The seven skills for mcode roles are kept in `mcode/skills/<name>/SKILL.md` of this repo;
`bin/aia-mcode-skills [install [--force] | remove | status]` symlinks them into `~/.minimax/skills/<name>` (env
`AIA_MCODE_SKILLS_DIR`); names that exist there and are not our links (ai-most's own skills share the directory) are
never touched. `wake-up`, `pre-compact`, `home` and `sleep` are the same texts as the Claude plugin ones (`sleep` names
`~/.local/bin/aia` on mcode); `self-compact`, `self-restart` and `session-config` say what an mcode role has instead —
there is no Stop hook (the person types `/compact` then `/wake-up`, and the restart is `aia restart run <role>` from
outside), no Claude session recipe and no `/session-config` settings.

An mcode shell has no `CLAUDE_CODE_SESSION_ID`; in one (a `__MAVIS_MCODE_TOOLS_*` variable is set) `aia` resolves the
calling session by the cwd — the wake-list mcode role whose `--cwd` is the cwd or the nearest directory above it, then
the session id the bridge maps for that role (`aia.mcode.calling_session_id`; env `AIA_MCODE_WAKE_LIST`,
`AIA_MCODE_SESSIONS`). `aia home set|show` work with it; the default home is `<main copy>/.work/<role name>/`. With
that id `aia compact request` does not promise typing: it prints the manual `/compact <focus>` / `/wake-up <focus>`
lines (exit 3, the Stop hook is not installed on mcode). `Test: tests/test_mcode.py::Calling`.

### Codex roles — wake list `adapter = "codex"`

A Codex role is an ai-most wake-list entry with `adapter = "codex"` (`args`: `-C <dir>`, `-m <model>` and Codex's own
flags). `aia up <role>` opens a tmux window named after the role running `codex` from PATH with `AIMOST_ROLE=<role>`
and `-C <dir>` (`codex resume -C <dir> … <id>` when the bridge maps a session for the role in
`~/.local/state/aimost/adapters/codex-sessions.json`); the launch always carries `--no-daemon` (added once, also when
the wake list already names it), so the TUI does not attach to the shared app-server daemon, whose environment would
run the turn and its hooks without `AIMOST_ROLE` and the window's proxy; `aia close` stops it, `aia restart run` stops
and opens it again.
The turn state (busy/idle), model, tokens and context window come from the session rollout under
`~/.codex/sessions/…/rollout-*<id>.jsonl`: the nearest `event_msg` `task_started` / `task_complete` / `turn_aborted`
is searched for backwards from the end of the file (a long turn may put it megabytes behind the tail), model from the
last `turn_context` / `token_usage_record`, tokens from the last `token_count` (`last_token_usage.total_tokens`, else
input + output — `input_tokens` already includes the cached part) and the window from its `model_context_window`;
the panel shows the share as the context percent (tokens / window). The panel shows stopped Codex roles as stand-ins
and live ones with their status; `aia home show|set` works in a Codex session shell through `AIMOST_ROLE` and the
session map. `Test: tests/test_codex.py`, `panel/tests/test_codex.py`.

Codex reads user skills from `~/.codex/skills/<name>/SKILL.md`; `bin/aia-codex-skills [install [--force] | remove |
status]` symlinks the shared `home`, `pre-compact`, `sleep` and `wake-up` skills from `mcode/skills/` and the Codex-only
`self-compact`, `self-restart`, `session-config` and `ask` from `codex/skills/` (env `AIA_CODEX_SKILLS_DIR`, default
`~/.codex/skills`), never touching a name that is not our link. `ask` is the Codex replacement of the Claude `/ask`
command: a question to the owner goes to chat as a card with buttons (`aimost post --ask <spec>.json`; a role
without a bot posts through the relay into the owner's direct message; a question on a plan stage is recorded first
with `plan ask` and posted with `--sink plan --ref <plan>/Q-<n>`), then the turn ends and the answer comes as an
`answer` event into the inbox. The Codex built-in `request_user_input` / `request_user_input_async` tool is not that
card — the TUI shows no question the owner sees, it only answers `{"accepted":true}`
(`Test: tests/test_codex_skills.py::Texts::test_ask_skill_sends_the_question_as_a_chat_card`). Codex invokes a skill by
a `$` mention (`$ai-most-agents:wake-up`) or `/skills`, not as a slash command; it has its own built-in `/compact` (with
an optional focus in 0.174+) and auto-compaction. A running Codex process reads its skill catalog at start — a newly
installed skill shows up after the role is restarted (`aia restart run <role>`).

`aia codex-hooks install|remove|status|check` manages the engine's groups in `$CODEX_HOME/hooks.json` (default
`~/.codex/hooks.json`): `SessionStart` matcher `^(startup|resume|clear|compact|fork)$` — `<aia> hook role` (timeout
10, `aia: role`, `additionalContextLimit` 0): the role's agent file as developer context (below); `Stop` — `<aia>
hook stop` (timeout 30, statusMessage `aia: self-compact`): the quality checks
(ask-guard, reply-shape) first, then a pending self-compaction / self-restart; `PostToolUse` matcher `.*` — `<aia>
hook budget` (timeout 10, `aia: context budget`); `PreToolUse` matcher `^Bash$` — `<aia> hook bash-lint` (timeout 10,
`aia: bash-lint`); `UserPromptSubmit` — `<aia> hook prompt` (timeout 10, `aia: reply-shape`): the reply-shape
reminder. It appends them after the owner's and the bridge's groups (never moving existing groups — Codex keys trust
by position), writes nothing when current, keeps a `hooks.json.aia-<UTC>.bak` copy before every write, refuses a file
that is not valid hooks JSON or a `config.toml` that declares hooks inline (prints the block as
`[[hooks.<Event>]]` TOML instead), and never writes trust: the person trusts the groups in `/hooks` (CLI) or
Settings → Hooks (desktop app); `check` exits 1 while a group is missing, stale or untrusted (`[hooks.state]` of
`config.toml`, keys `<hooks file>:<event>:<group>:<handler>`), `status` prints the same read-only. A running Codex
process reads `hooks.json` at start, so new groups appear only after a restart; that start shows `Hooks need review` —
pick `Trust all and continue` (or review in `/hooks`), then `aia codex-hooks check` exits 0.
`Test: tests/test_codex_hooks.py`.

`SessionStart` gives a Codex role its agent file — the Codex counterpart of Claude Code's `--agent` role (a Codex
prompt has no role switch: the role text typed once into the thread is compacted with it and absent in a new thread).
The handler `<aia> hook role` takes the role from `AIMOST_ROLE` and only when it is a Codex wake-list role, finds the
file through `tab.agent_dirs` (`launch_plan.role_file`, symlinks followed), drops the YAML frontmatter and passes the
Markdown body as `SessionStart` `hookSpecificOutput.additionalContext` — so the first request of a start, resume,
clear, compact or fork sees the current role, and an ordinary next turn does not add it again. No role, a role of
another adapter or no file — nothing (a missing file is named on stderr and logged); a body longer than
`hooks.ROLE_MAX_CHARS` (60000) is cut with a line naming the file. The handler carries `additionalContextLimit` 0 —
Codex's default ~2500-token cut would drop the middle of a long role — and the hook's own ceiling is that boundary.
A role file changed on disk reaches the session at its next start, resume or compaction; a thread created before this
hook already carries the role prompt in its history and gets the file once more on its next SessionStart.
`Test: tests/test_codex_role.py`, `tests/test_codex_hooks.py`.

`self-compact` on a Codex role works like on Claude Code: `aia compact request "<focus>"` in the role's shell resolves
the session by `AIMOST_ROLE` and the session map, checks the home, and writes the request; a Codex `Stop` hook running
`aia hook stop` (installed by `aia codex-hooks install`, trusted in `/hooks`; its payload carries `turn_id`) fires the
request after the turn and `type` waits for Codex's composer (`›`, empty while it shows `Ask Codex to do anything`;
only the left column before the panel border `│` is read, the right sidebar's text on the same row is not input),
types bare `/compact` and picks it from the slash-command popup with a Ctrl+Enter key event sent through the
multiplexer (`send-keys … C-Enter`; raw `\n` inserts a newline, raw CSI-u does nothing on the popup; Codex 0.174 takes
no inline focus: text after `/compact` is sent as an ordinary user message), waits for the compaction event
(`"type":"compacted"` record) in the session rollout
(`compact.codex_compact_timeout`, default 600 s), then types the wake-up skill mention `$ai-most-agents:wake-up <focus>`.
A new `turn_aborted` of the compaction turn (a person stopped it) or its `task_complete` without a compaction event
ends the wait at once and puts the request back to `.busy` — the session lock is released for the idle pass to retry
(an old `task_complete` before the turn's own `task_started` is ignored).
with the keymap's submit key. Without the hook trust, outside tmux or an ambiguous pane `aia compact request` prints the
manual lines (bare `/compact`, then the mention) and exits 3; a `--no-wake` request types only `/compact`. A Codex
`PostToolUse`
hook `aia hook budget` (installed by `aia codex-hooks install`, trusted in `/hooks`; its payload also carries
`turn_id`) reads the context share from the rollout and emits the tier advice / requirement message, with thresholds
from `context.tiers` matching the role, else `AIA_CONTEXT_TIERS` / `context.default_tiers`; the crossing is remembered
per session in the budget state dir.
`Test: tests/test_codex.py`, `tests/test_codex.py::Budget`, `tests/test_compact.py::CodexCompact`,
`tests/test_compact.py::CodexScreen`, `tests/test_codex_skills.py`, `tests/test_codex_hooks.py`.

`/self-restart` on a Codex role (skill `$ai-most-agents:self-restart`): `aia restart self` writes the request by role
and mapped session id; the Codex `Stop` hook (`aia hook stop`, `turn_id` payload) fires it and `restart run <role>
--force --then $ai-most-agents:wake-up` closes the tmux window, opens it again on the same mapped session
(`codex resume`) and types the wake-up skill mention into its composer. Without trusted engine hooks the command
refuses and names `aia restart run <role>`. `Test: tests/test_codex.py::SelfRestart`, `tests/test_codex_skills.py`.

`/session-config` on a Codex role is `aia session-config [args…]` (skill `$ai-most-agents:session-config`): show,
`mode`, `pin`, `compact`, `ping`, `tiers`, `window`, `model` and `reply-shape`, stored in
`{data}/codex-settings/<role>.json` (reply-shape: the per-session mode file keyed by the session id);
`codex.launch_argv` applies the session model and window at the next start, `aia hook budget` reads the tiers and
`aia idle` the ping settings. `Test: tests/test_session_config.py::CodexConfig`.

### Nightly sleep — `aia sleep` (run by `aia dispatch once`)

Roles with a persistent work home (the session id has a pin — `aia home`; an mcode role may name it with `--home <dir>`
in its wake-list entry) run `/sleep` inside the night window (`sleep.window`, default `03:00-05:00` local time, may
cross midnight). `aia sleep once [--dry-run]` is one pass; the user timer (`contrib/systemd/aia-dispatch.timer`, every 5
minutes) runs it as one step of `aia dispatch once` (`docs/dispatch.md`) and the pass does nothing outside the window.
One run per role per night (`sleep/done.json` in the
durable data dir). A live idle role is nudged through the ai-most dispatcher (`aimost inbox put <role> … --from
aia-sleep`), else its pane; a closed Claude role is resumed in the background with `--resume <id> /ai-most-agents:sleep`
when its wake-list entry has `relaunch = "on"` (as a wake raises a closed role); a closed mcode role runs
`mcode exec … --session <id> /sleep` detached, also only with `relaunch = "on"`. A Codex role (`adapter = "codex"`)
is nudged through the dispatcher with the skill mention `$ai-most-agents:sleep` while live and idle; a closed one with
`relaunch = "on"` runs `codex exec resume <id> $ai-most-agents:sleep` detached in its cwd with `AIMOST_ROLE=<role>`
(`sleep-codex-<role>.log`; the TUI's `-C`/`--no-daemon` are dropped, `-c`, `-m` and the bypass flag are kept). Busy and
non-idle roles are skipped and tried again at the next tick; skip notes are logged once per role per night (`sleep.log`).
`aia sleep ls` lists the roles with a persistent home; a role whose session was continued in another live one shows
`superseded → <new id>` and is skipped by the pass
(`Test: tests/test_continued_in.py::Actions::test_sleep_skips_a_superseded_role`). The timer runs with the user
manager's PATH (no mise):
`claude.run` appends the existing user tool dirs it lacks (`~/.local/bin`, mise's shims) to the child's PATH, so
`claude` and its wrappers are found.
`Test: tests/test_sleep.py`, `tests/test_sleep.py::CodexRole`.
