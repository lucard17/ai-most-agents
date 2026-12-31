# Idle compaction and self-compaction — behaviour canon

Two ways a session's context is compacted without the person typing `/compact`: the session asks for it itself
(`/self-compact`, `aia compact`), and the idle pass asks or forces it when the context is large or the prompt cache is
about to expire (`aia idle`). This file is the source of rules; `Test:` names the test that keeps each rule.

## Self-compaction (`aia compact`)

1. `aia compact request [--no-wake] "<focus>"` is run by the session (a Bash call in its own turn). The focus must be
   non-empty (exit 2 otherwise).
   - It needs the session id (`CLAUDE_CODE_SESSION_ID`), a session name (`/rename`) and — for an interactive session —
     a tmux pane it can find unambiguously by the name and id. Checked in this order: the session id, tmux, the freshness of
     `context.md` (exit 4, below), the name, the pane. Unsatisfied (session id, tmux, name or pane): no request is
     written, exit 3 (the focus is kept in `last-focus.json` for the next try once the name is known), and the
     command prints the two lines `/compact <focus>` and `/wake-up <focus>` for the person to run.
   - With a pinned work home the home's `context.md` must exist and be fresh (at most `compact.context_max_age`, 900 s);
     otherwise exit 4 — rewrite it in place (`/pre-compact`) and request again.
     `Test: tests/test_compact.py::Home::test_missing_context_md_is_code_4`,
     `tests/test_compact.py::Home::test_stale_context_md_is_code_4`.
   - The focus of the last request is kept in `{state}/compact/last-focus.json`: the wake-up brief must not live only in
     the compaction summary. `Test: tests/test_compact.py::TmuxCompact::test_the_last_focus_is_kept`.
   - The request is written to `{state}/compact/<sid>.json`; for a background session
     `{sid, bg: true, cwd, title, focus, wake}` and the return program is checked in the same turn first (refused: exit 1).
   - The same write opens the session's quiet window: `{state}/quiet/<sid>.json` (`sid`, `title`, `at`, `action`).
     The bridge ai-most reads this directory: while a fresh marker of the role (its `title`) is there, the session's
     inbox hook passes without delivering or acking and the dispatcher does not wake the role (`wake-skipped`,
     reason `quiet`). The window closes when the typing is done (`compact._type_run.done`), when the request is stale,
     expires, is superseded or its typing fails; an interactive `/compact` keeps it open past the typed `/wake-up` (it
     waits in the input while the compaction runs) until `SessionStart` with source `compact` or the session's next
     prompt other than `/compact` and `/clear` closes it; after `/clear` the marker follows the new session id
     (`quiet.carry`, `session.on_start`); a retry of a busy request reopens it. A marker older than `quiet.TTL`
     (3600 s) is ignored by the bridge and pruned by the engine.
     `Test: tests/test_compact.py::QuietWindow::test_a_request_opens_the_window_named_after_the_session`,
     `tests/test_compact.py::QuietWindow::test_interactive_compact_keeps_the_window_until_the_compaction_ends`,
     `tests/test_compact.py::QuietWindow::test_the_session_start_after_the_compaction_closes_the_window`,
     `tests/test_compact.py::QuietWindow::test_a_stale_request_closes_the_window`,
     `tests/test_compact.py::QuietWindow::test_a_busy_input_closes_the_window`,
     `tests/test_compact.py::BusyRetry::test_the_quiet_window_opens_on_retry_and_closes_on_a_person_prompt`.
2. The `Stop` hook calls `aia compact fire <sid>` after the turn ends. It never blocks and never fails: a request older
   than `compact.ttl` (900 s) is moved aside as `.stale` and not executed; a live request is renamed `.fired` (one
   request — one run) and a detached child runs `aia compact type <sid> --delay <compact.delay>` (3 s).
   `Test: tests/test_compact.py::TmuxCompact::test_stale_request_not_executed`.
3. `aia compact type` checks the pane is still the same process on the same start time (a reused pane is not typed
   into), waits up to `busy_tries × busy_pause` for an empty input line, and types `/compact <focus>` (chunked);
   with `--no-wake` it stops there. Otherwise after `compact.wake_delay` (2 s) it waits for an empty input again and
   types `/wake-up <focus>`. A busy input is never typed over; the result is logged (`compact.log`). The request then
   stays as `<sid>.json.busy` for the idle pass: it retries the typing while the request is younger than
   `compact.busy_ttl` (900 s) and its session is idle; past that the request becomes `.expired` and
   `limits.notify_role` is told through the ai-most inbox (`aimost inbox put <role>`, sender `aia-compact`); a new
   request of the same session supersedes the busy one. A busy request is not retried when a person wrote to the
   session after it was filed (the request's `at`; the prompt hook keeps `{state}/prompt/<sid>`, aia's own `/compact`,
   `/wake-up`, `/clear` do not count): it becomes `<sid>.json.superseded` and the session itself is nudged through its
   inbox to compact itself when the talk is over — the notify role is not told. A typing run that raises is logged and its request goes back
   to `.busy`; a `<sid>.json.fired` older than `compact.busy_ttl` (the run died without a result) is put back to `.busy`
   by the idle pass and expires by the same rule — unless its typing run still holds the session lock (it waits for
   the compaction before /wake-up, which can take minutes: such a request is in flight, not orphaned)
   (`tests/test_compact.py::BusyRetry::test_a_typing_run_that_raises_puts_the_request_back_to_busy`,
   `tests/test_compact.py::BusyRetry::test_an_orphaned_fired_request_expires_and_is_told_to_the_notify_role`,
   `tests/test_compact.py::BusyRetry::test_an_old_fired_request_whose_typing_run_still_holds_the_lock_is_left_alone`).
   `Test: tests/test_compact.py::TmuxCompact::test_stop_types_compact_then_wake_up_once`,
   `tests/test_compact.py::TmuxCompact::test_busy_input_is_not_typed_over`,
   `tests/test_compact.py::TmuxCompact::test_pane_reused_is_not_typed_into`,
   `tests/test_compact.py::TmuxCompact::test_no_wake`,
   `tests/test_compact.py::BusyRetry::test_a_busy_input_keeps_the_request_for_the_idle_pass`,
   `tests/test_compact.py::BusyRetry::test_the_idle_pass_retries_and_types_once_the_input_is_free`,
   `tests/test_compact.py::BusyRetry::test_a_request_still_busy_stays_for_the_next_pass`,
   `tests/test_compact.py::BusyRetry::test_a_running_turn_is_not_typed_into`,
   `tests/test_compact.py::BusyRetry::test_an_expired_busy_request_is_told_to_the_notify_role`,
   `tests/test_compact.py::BusyRetry::test_a_new_request_supersedes_the_busy_one`,
   `tests/test_compact.py::BusyRetry::test_a_person_who_wrote_after_the_request_supersedes_it_and_the_session_is_nudged`,
   `tests/test_compact.py::BusyRetry::test_a_busy_request_with_no_later_prompt_is_typed_as_before`,
   `tests/test_compact.py::BusyRetry::test_the_commands_aia_types_itself_are_not_a_person_prompt`,
   `tests/test_idle.py::BusyRetry::test_the_idle_pass_retries_a_busy_compact_request`.
4. A background session is stopped and resumed instead: `--resume <sid>` with `/compact <focus>` as the prompt, then
   after a compaction boundary appears in the transcript, stopped and resumed with `/wake-up <focus>`. The new session
   id moves the home pin; the resume goes through `launch.build` with the recipe's settings and the bypass flag
   (see [`recipes-and-restart.md`](recipes-and-restart.md)). No boundary within `compact.bg_compact_timeout` (900 s) —
   `/wake-up` is not sent. Every background relaunch (resume or fresh start) passes `--agent <role>` from the recipe's
   `agent`, before `-n <name>` — as `aia tab bg` and the return line do (the recipe's extras never carry it).
   `Test: tests/test_compact.py::Background::test_background_is_resumed_with_compact_then_wake_up`,
   `tests/test_compact.py::Background::test_relaunch_bg_resume_carries_the_role_of_the_recipe`,
   `tests/test_compact.py::Background::test_no_boundary_no_wake_up`,
   `tests/test_compact.py::Background::test_session_settings_go_into_the_resume`.

`skills/self-compact` drives this: rewrite `context.md`, `/pre-compact`, the pointers-only focus, then the request and
end the turn at once (the compact and wake-up lines arrive after it).

On a **Codex role** (`adapter = "codex"`) the same request is resolved by `AIMOST_ROLE` and the session map (the pane
is found by its window name); a Codex `Stop` payload carries `turn_id`, so `aia hook stop` only calls `compact.fire`.
The type step waits for Codex's composer (its placeholder is empty), types bare `/compact` and picks it from the
slash-command popup with a Ctrl+Enter key event sent through the multiplexer (`send-keys … C-Enter`; raw `\n` inserts a
newline, raw CSI-u does nothing on the popup) — Codex 0.174's `/compact` takes no inline focus (text after `/compact`
is sent as an ordinary user message) — then waits for Codex's compaction event (`"type":"compacted"` record in the
rollout; `compact.codex_compact_timeout`, 600 s) and types the wake-up skill mention `$ai-most-agents:wake-up <focus>`
with the keymap's submit key. A new `turn_aborted` of the compaction turn — or its `task_complete` without a
compaction event — ends the wait at once and puts the request back to `.busy` for the idle pass to retry (the session
lock is released; an old `task_complete` before the turn's `task_started` is ignored). Without the Codex Stop hook,
outside tmux or an ambiguous pane the command prints the manual lines (exit 3): bare `/compact`, then the wake-up
mention. `Test: tests/test_compact.py::CodexCompact`,
`tests/test_compact.py::CodexCompact::test_an_interrupted_compaction_turn_goes_back_to_busy_at_once`,
`tests/test_compact.py::CodexCompact::test_a_compaction_turn_ended_without_the_event_goes_back_to_busy`,
`tests/test_compact.py::CodexCompact::test_an_old_task_complete_before_the_compaction_turn_does_not_end_the_wait`.

### Clear instead of compact (`action = clear`)

A reset may start a **fresh conversation** instead of compacting: `/clear` costs no summarization tokens, and the state
is already in the work home's files. The action is optional: config `compact.action` (`compact` by default; `clear`
turns it on) or the session's `ping.action` (`compact|clear`, overrides the config; see
[`session-settings.md`](session-settings.md)); `aia clear request [--no-wake] "<focus>"` makes the same request with
`action=clear` (skill `/self-clear`). Codex roles stay on compact.

- The request, fire and type pipeline is the same (`aia compact`); the request file carries `action: "clear"`. The
  context.md freshness check (exit 4) and the manual lines (exit 3: `/clear`, then `/wake-up <focus>`) apply as for compact.
- Interactive: `type` types `/clear`, waits for the recipe of the session's name to point at a NEW session id
  (`compact.clear_timeout`, 60 s — the SessionStart hook re-records the recipe on `/clear`), then types
  `/wake-up <focus>`; without a new id the wake-up is not sent.
  `Test: tests/test_compact.py::ClearTmux::test_clear_request_types_clear_waits_for_new_id_then_wake_up`,
  `tests/test_compact.py::ClearTmux::test_no_new_id_means_no_wake_up`,
  `tests/test_compact.py::ClearTmux::test_the_config_action_clear_makes_a_plain_request_clear`,
  `tests/test_compact.py::ClearTmux::test_default_request_stays_compact`.
- Background: the old session is stopped and a FRESH one is started (no `--resume`) with `/wake-up <focus>` and the
  role of the recipe (`--agent <role>`; a fresh conversation has no transcript to carry it); the home pin follows the
  new id.
  `Test: tests/test_compact.py::ClearBackground::test_background_clear_starts_a_fresh_session_without_resume`,
  `tests/test_compact.py::ClearBackground::test_background_clear_starts_the_fresh_session_with_its_role`.
- Idle (`aia idle`) with the action `clear`: `remind` asks for `/self-clear`; `force` types `/clear`, waits for the new
  session id and types `/wake-up`.
  `Test: tests/test_compact.py::ClearSettings::test_remind_text_says_self_clear_in_clear_action`.

## Idle compaction (`aia idle`)

Modes:

- `off` — leave the session alone;
- `remind` — ask the session to `/self-compact` at a step boundary (it moves its state itself and may decline with
  `not now: <why>`);
- `force` — type `/compact <focus>` and `/wake-up` into the empty input line; a background session has nothing to
  type into, so `force` acts as `remind` there.
  `Test: tests/test_idle.py::Remind::test_background_force_is_remind`.

Mode precedence: the session's recipe `ping.mode` (`session`) → `aia idle set` mark (`mark`) → the role file's
frontmatter `idle-compact:` (`role <name>`) → `remind` (`default`). Role lookup tries `--agent` of the live process, the
`agent` field of the live session entry, the session name, and the name without a `-<N>` copy suffix. `aia idle set <name> <mode>` and
`aia idle unset <name>` write the recipe's `ping.mode` when a recipe exists (and clear a legacy mark); without a recipe
they write/remove a mark. `/session-config compact|ping` writes the same setting (see
[`session-settings.md`](session-settings.md)).
`Test: tests/test_idle.py::Remind::test_mark_off_and_role_default`,
`tests/test_idle.py::Remind::test_mark_beats_role`,
`tests/test_idle.py::SessionSettings::test_session_mode_off_beats_mark_and_role`,
`tests/test_idle.py::SessionSettings::test_session_mode_beats_a_mark_even_when_not_off`,
`tests/test_idle.py::SessionSettings::test_idle_set_and_unset_change_the_recipe_ping_mode`.

### When a pass acts

Before the rows, the pass retries the compaction requests left in `compact/<sid>.json.busy` (`compact.retry_busy`):
the idle-mode rules below do not apply to them — a session asked for compaction itself and the input line was busy.

A pass skips a session when its mode is `off`, when it is not idle (interactive: status idle; background: its turn is
done; busy or waiting sessions are only logged), when this answer was already handled (`done.json` holds the answer
timestamp), when the session's `period` has not elapsed since its last real action (`last.json`), or when its context
has not grown `growth` tokens past the smallest context seen since the last ask (`base.json`; a compacted session sits
at its baseline and there is nothing to gain — `test_a_compacted_session_at_its_baseline_is_left_alone`).

One of two triggers then holds:

- **cache window** — the last answer's cache is the 1-hour kind, has not expired yet, expires within `lead` seconds, and
  the context is at least `pct` % of the session window; inside the window the `pct` rule alone decides (below it a
  session is left alone even above the token threshold);
  `Test: tests/test_idle.py::Threshold::test_in_window_below_pct_untouched_even_over_threshold`.
- **token threshold** — outside that window (a 5-minute cache, far from expiry or already expired), the last answer's
  context is at least the threshold: by default `compact_pct` % (50) of the session window — the old 100000 on a
  200000 window, now 500000 on 1M and 200000 on 400k — or an explicit absolute `compact_tokens` when configured; `0`
  disables the trigger.
  `Test: tests/test_idle.py::Threshold::test_far_or_expired_cache_still_acts`,
  `tests/test_idle.py::Threshold::test_zero_disables_the_threshold`,
  `tests/test_idle.py::Threshold::test_boundary_is_the_threshold`,
  `tests/test_idle.py::Threshold::test_default_threshold_is_half_of_the_window`.

Defaults: `pct` 70, `lead` 600 s, `compact_pct` 50, `min_growth` 50000, `period` 0; `compact_tokens` is unset by
default (absolute override; 0 turns the token trigger off). The session's recipe `ping` keys (`pct`, `tokens`, `lead`,
`growth`, `period`) override them; `ping.tokens` beats both the config (including `compact_pct`) and the CLI `--tokens`.
The window comes from `claude.session_window` (see [`session-settings.md`](session-settings.md)).

**Work-home freshness gate.** `force` (and the `clear` action) types over the session only when its work home is fresh —
the same rule as `aia compact request` (exit 4): a pinned home whose `context.md` is absent or older than
`compact.context_max_age` (900 s) is NOT typed over; the pass logs `force <name>: <reason> — remind` and sends the
`remind` instead (the session rewrites `context.md` itself with `/pre-compact`, then `/self-compact`). A session with
no pinned home is not gated. The check is `home.context_stale(cfg, sid)`.
`Test: tests/test_idle.py::FreshnessGate`.

**Harness table.** The rows of the pass, their usage (`Harness.idle_usage`), the force step (`Harness.idle_force`) and the
settings store (`Harness.settings_of|settings_set`) are asked of the registry (`harness.REGISTRY`, capability `idle`):
a harness added to the registry with that capability appears in `aia idle ls` and the pass with no change here.
`Test: tests/test_idle.py::RegistryIterated`.

**Codex roles** (`adapter = "codex"`, live when their tmux window exists) have no transcript and no cache kind in the
rollout: `token_count` gives the current context and window, so the pass acts when the context is at least `pct` % of
that window (and grew by `growth`); the cache-window and token-threshold rules are Claude's. `remind` goes through the
ai-most inbox (`codex queue` wakes an open idle role); `force` types bare `/compact` into Codex's composer, picks it
from the slash-command popup with a Ctrl+Enter key event, waits for the compaction event (`"type":"compacted"`) in the
rollout and then types the wake-up skill mention (`$ai-most-agents:wake-up`); a busy composer or no pane falls back to
`remind`. The
role's mode and ping settings (`pct`, `growth`, `period`, `ping.mode`)
come from its codex-settings file (`session_settings.codex_of`; `/session-config` via `aia session-config`), not from a
stale Claude recipe of the same name. `Test: tests/test_idle.py::CodexIdle`.

**OpenCode V2 roles** (`adapter = "opencode"`, live when their tmux window exists) are rows too: the pass reads
`GET /api/experimental/session/{id}/context/usage` (`window.measured` over `window.limit`, model `providerID/id`),
there is no cache kind, so like Codex the trigger is the share of the window (`pct` %), the token threshold and growth;
settings (`pct`, `growth`, `period`, `ping.mode`) come from `{data}/opencode-settings/<role>.json`. `force` compacts
through the V2 API (`POST /api/session/{id}/compact`, wait for `compactionCount` to grow) and sends the `wake-up` skill
with the focus through `POST /api/session/{id}/prompt` (`skills: [{"id": "wake-up"}]`); `remind` goes through the
ai-most inbox, else the prompt API. Details — [`opencode.md`](opencode.md).
`Test: tests/test_opencode.py::Settings::test_idle_rows_and_usage_from_the_v2_api`,
`tests/test_opencode.py::Settings::test_idle_force_compacts_through_the_api_and_wakes_up`.

**MiniMax Code (`mcode`) roles** are not listed by `aia idle ls` and the idle pass does not touch them: mcode has no
Stop hook or context-budget source in the engine. A role compacts by hand — `/compact` then `/wake-up`; the
`self-compact` skill prints those lines and `aia compact request` exits 3 for an mcode role (see
[`hooks-and-work-home.md`](hooks-and-work-home.md)).

### How a reminder or a force reaches the session

- `remind`: `deliver` tries the ai-most bridge's inbox (`aimost inbox put <name> …`), else for an idle background session
  stops and resumes it with the reminder text, else types into the pane. None reached: an interactive session is logged
  and not retried for this answer; a failed background wake is retried at every tick, logged once per answer
  (`retry.json`), and the answer is not marked done.
  `Test: tests/test_idle.py::NoBridge::test_remind_typed_into_pane`,
  `tests/test_idle.py::NoBridge::test_background_remind_via_resume`,
  `tests/test_idle.py::NoBridge::test_a_refused_background_wake_is_retried_not_lost`.
- `force`: types `/compact <focus>` then `/wake-up` into the empty input line (`deliver.type_into`); no pane or busy
  input — falls back to `remind`. `Test: tests/test_idle.py::NoBridge::test_force_types_compact_then_wake_up`,
  `tests/test_idle.py::NoBridge::test_force_busy_input_falls_back_to_remind`.
- The reminder text names the cache expiry (`%` and time) or the token size over the threshold, invites `/self-compact`
  at a step boundary, allows `not now: <why>`, and names `aia idle set <name> off` to opt out.

### Commands and exit codes

- `aia idle ls` — live sessions: mode (source), context %, cache expiry, status (`superseded → <new id>` for a session
  continued in another live one; the idle pass skips such a row,
  `Test: tests/test_continued_in.py::LiveLists::test_idle_ls_marks_the_old_row_and_once_skips_it`); pending refusals.
- `aia idle once [--dry-run]` — the scheduled pass with the config threshold; always 0. The user timer runs it as the
  idle step of `aia dispatch once` (`contrib/systemd/aia-dispatch.timer`, every 5 minutes; `docs/dispatch.md`).
- `aia idle check [--tokens <N>] [--dry-run]` — the same pass for an external timer with its own threshold: exit 0 —
  no session crossed it; 10 — at least one acted (dry-run: would act); 2 — no threshold at all (no CLI `--tokens`,
  no config `compact_pct` / `compact_tokens` (an explicit `compact_tokens: 0` turns the token trigger off), no live
  session's `ping.tokens`).
  `Test: tests/test_idle.py::Threshold::test_check_cli_threshold_overrides_the_config`,
  `tests/test_idle.py::Threshold::test_check_usage_errors`,
  `tests/test_idle.py::SessionSettings::test_check_uses_a_session_tokens_threshold_when_config_has_none`.
- Dry-run prints what would be done and writes nothing — no `done`, `base`, `last`, no typing, no delivery.
  `Test: tests/test_idle.py::Threshold::test_check_dry_run_reports_without_touching`,
  `tests/test_idle.py::SessionSettings::test_dry_run_writes_no_last_json`.

### Locks (background actors)

The actors that type into a pane or write the state take the engine's locks (`docs/session-lifecycle.md`, Locks):
- `deliver.type_into` reads "the input is free" and types under `locks.session(<name>)`, waiting up to
  `deliver.TYPE_WAIT` (5 s); on `Busy` it returns False (callers treat that as a busy input).
  `Test: tests/test_locks_typing.py::Delivery::test_type_into_a_locked_session_types_nothing`.
- The compact typing child (`aia compact type`) takes the session lock for `/compact` (or `/clear`) and `/wake-up`, waiting
  `busy_tries * busy_pause`; on `Busy` the request goes to `.busy` (the idle pass retries it). The Stop hook spawns the child
  detached and never holds the lock itself, so it never waits for it.
  `Test: tests/test_locks_typing.py::CompactTyping::test_a_locked_session_sends_the_request_to_busy`.
- The idle pass decides and acts per session under that session's lock with `wait=0`: on `Busy` the session is skipped for this
  pass with one `idle.log` line; an exception in one session is logged and the next session still runs.
  `Test: tests/test_locks_typing.py::IdlePass::test_a_locked_session_is_skipped_and_the_other_is_handled`,
  `tests/test_locks_typing.py::IdlePass::test_a_row_that_raises_does_not_stop_the_next_row`.
- The state files are written by `locks.atomic_write` (same JSON options); every read-modify-write runs under `idle-state`.
  `aia idle once` / `check` run under `locks.held("dispatch", 0)`: while another pass runs they print "another pass is
  running" and exit 0.
  `Test: tests/test_locks_typing.py::IdlePass::test_state_files_are_written_whole_never_through_a_fixed_tmp_name`,
  `tests/test_locks_typing.py::IdlePass::test_a_held_dispatch_lock_skips_the_whole_pass`.

### State

Under `$AIA_STATE_DIR/idle` (else `$XDG_STATE_HOME/ai-most-agents/idle`, default `~/.local/state/ai-most-agents/idle`):
`marks.json` (legacy per-name modes), `done.json` (answer handled), `base.json` (smallest context per session),
`last.json` (time of the last real action), `retry.json` (logged failed background wakes). Log — `idle.log` in the
plugin state dir.
