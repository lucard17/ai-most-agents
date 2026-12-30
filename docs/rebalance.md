# Subscription rebalance — `aia rebalance`

A separate process that periodically moves idle sessions between interchangeable subscriptions so that no quota
window runs dry before its reset while another subscription of the same pool sits idle. It is **not** a step of the
dispatcher pass (`docs/dispatch.md`): its own timer, `contrib/systemd/aia-rebalance.timer`, runs `aia rebalance once`
every 30 minutes. Unlike `fallback` (a temporary move away, with a way back when the own subscription recovers), a
rebalance move is a **permanent reassignment**: the recipe names the new launcher, the conversation is the same.

## Pools and spill

`rebalance.pools` — groups of interchangeable providers: same model, compatible context window, e.g.
`{"go": ["go-a", "go-b", "go-c", "go-tess"]}`. Empty `pools` (the default) — nothing moves.
`rebalance.spill` — providers outside a pool taken as targets on the same footing as the pool's:
`{"go": ["minimax"]}` (its window is smaller, 400K, so only a session whose context fits `rebalance.fit_pct` of it may
go there); a spill target competes with the pool targets by coldness alone. Test:
`tests/test_rebalance.py::Plan::test_spill_stands_equal_with_the_pool_targets_by_coldness`,
`tests/test_rebalance.py::Plan::test_spill_takes_a_session_when_no_pool_target_fits`.

## Hot and cold

Each `aia limits` window (`5h` 300 min, `week` 10080, `month` 43200) gives its `used_percent` and `resets_at`; the
elapsed share of the period is `period - (resets_at - now)`, so **the projection to the reset** is
`used% x period / elapsed` (the pace stays). A subscription is:

- **hot** — any window at `rebalance.used_max` (85) % or more, OR its projection at 100% x `rebalance.pace_max` (1.0) or
  more (it would run dry before the reset at the current pace);
- **cold** (a target) — its fullest window below `rebalance.target_used` (70) %; the projection does not block a
  target: an old burn inside the month window can leave a subscription idle now (week 1 %) yet projected hot, and
  such a subscription is a target all the same (when it is hot too, it is both — a source for its own sessions and
  a target for the cooler ones);
- unknown (`no row`, `status: error`, no usable windows) — never a target and never a source.

Test: `tests/test_rebalance.py::Plan::test_hot_window_moves_the_biggest_burner_to_the_coldest_provider`,
`tests/test_rebalance.py::Plan::test_projection_marks_a_subscription_hot_below_the_used_threshold`,
`tests/test_rebalance.py::Plan::test_a_stale_month_projection_does_not_block_a_cold_target`,
`tests/test_rebalance.py::Plan::test_cold_needs_every_window_below_the_target`,
`tests/test_rebalance.py::Plan::test_unknown_or_failed_limits_rows_are_never_targets`.

## The move

From the hottest provider (largest projection) of a pool: the live session that burnt most on it (weighted tokens
`eq` of the usage database over `rebalance.window_days`, default 7) among those that are not in `rebalance.skip`,
were not moved by rebalance within `rebalance.cooldown_h` (12 h), and are not in a fallback move (fallback returns
them itself). The session goes to the coldest cold target (pool and spill together, by coldness) whose context window
holds the session's context — `ctx_tokens <= fit_pct` (85) % of the target's window; the context tokens come from the
last answer of the session's transcript. At most `rebalance.max_moves` (1) per pass; one session per target per pass.
The move is the same code as `aia restart run <name> --provider <to> --then "/wake-up …"` — only when the session is
idle (busy — next pass) and under the session lock. The record `{state}/rebalance/<name>.json` = `{from, to, why, at}`
is the cooldown; every move or failure is one line in `rebalance.log` and one note to `rebalance.notify_role` (empty
= `limits.notify_role`, sender `aia-rebalance`). Test:
`tests/test_rebalance.py::Plan::test_the_biggest_burner_of_two_sessions_goes_first`,
`tests/test_rebalance.py::Plan::test_context_must_fit_the_target_window`,
`tests/test_rebalance.py::Plan::test_a_pool_target_with_a_smaller_window_is_fit_checked_too`,
`tests/test_rebalance.py::Plan::test_skipped_session_is_left_alone`,
`tests/test_rebalance.py::Plan::test_a_session_in_cooldown_is_not_moved_again`,
`tests/test_rebalance.py::Plan::test_a_session_in_a_fallback_move_is_left_to_fallback`,
`tests/test_rebalance.py::Plan::test_max_moves_limits_one_pass`,
`tests/test_rebalance.py::Pass::test_apply_moves_records_notifies_and_asks_for_a_wake_up`,
`tests/test_rebalance.py::Pass::test_a_busy_session_waits_for_the_next_pass`,
`tests/test_rebalance.py::Pass::test_a_failed_move_leaves_no_record_and_notifies`,
`tests/test_rebalance.py::Pass::test_a_moved_session_is_in_cooldown_for_the_next_pass`.

## Modes, the pass and the timer

`rebalance.mode` — `off` (nothing), `report` (default: `once` logs and prints what it would move, moves nobody,
notifies nobody) or `apply`. `--dry-run` only prints. One pass at a time under
`locks.held("rebalance", 0)`. Test: `tests/test_rebalance.py::Pass::test_report_mode_never_moves`,
`tests/test_rebalance.py::Pass::test_off_mode_does_nothing`, `tests/test_rebalance.py::Pass::test_dry_run_never_moves`.
The timer unit is `contrib/systemd/aia-rebalance.timer` (every 30 min, `OnBootSec=4min`, `OnUnitActiveSec=30min`) with
`aia-rebalance.service` running `aia rebalance once`; not installed by `deploy/install.sh`, like `aia-dispatch.*`.

## Config

`rebalance.mode`, `rebalance.pools`, `rebalance.spill`, `rebalance.used_max`, `rebalance.pace_max`,
`rebalance.target_used`, `rebalance.fit_pct`, `rebalance.max_moves`, `rebalance.cooldown_h`,
`rebalance.window_days`, `rebalance.skip`, `rebalance.notify_role` — the defaults and the docs are in
`src/aia/config.py`. Test: `tests/test_rebalance.py::Surface::test_the_config_schema_knows_the_section`.

## Looking

`aia rebalance plan [--json]` (alias `ls`) — read-only: the pool providers with `fullest` / `projected`, the moves a
pass would make and the notes. It reads limits, the usage database and the live sessions; it never moves or notifies.
Test: `tests/test_rebalance.py::Surface::test_plan_prints_the_pools_and_the_plan`.
