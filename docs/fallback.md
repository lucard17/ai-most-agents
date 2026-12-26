# Provider fallback — a session moves along its chain

A session that fails on its provider (repeated API errors) or whose subscription is nearly full moves, by itself, to the
next provider of its chain — **the same conversation**, restarted on the new provider and told about it — and moves back
when the own provider is healthy again. The StopFailure hook only records; the dispatcher pass decides and moves.

## The chain

The agent's chain is the list of providers it may move to, in order of preference, the paid API provider last:
manifest key `fallback` (`aia agent set <name> fallback=sub-a,sub-b,api`; `-` removes it), else config `fallback.chain`
(default `[]`). **No chain, nothing happens** — a session without one is never touched. The session's own provider is not
part of the chain (it is skipped if listed). Test: `tests/test_fallback.py::Pass::test_a_session_without_a_chain_is_untouched`,
`tests/test_fallback.py::Pass::test_the_manifest_chain_beats_the_config_chain`,
`tests/test_fallback.py::Surface::test_the_manifest_takes_a_fallback_list_and_aia_agent_set_writes_it`.

## Failures (the hook)

`hooks.classify_failure(error, text)` is the one classifier: `billing` (billing_error, account_on_hold, a credit or
balance text), `rate_limit` (429, quota, usage limit), `overloaded` (529), `server_error` (5xx, bad gateway, upstream),
`connection` (ECONNRESET, ETIMEDOUT, fetch failed …); a rejected key, an invalid request and a cut output are not
failures of the provider. The StopFailure hook appends `{t, launcher, class}` to `{state}/fallback/<session>.jsonl`
(atomic append, trimmed when large) and never restarts anything. Today's limit notice is unchanged. Test:
`tests/test_fallback.py::Classifier::test_the_sample_errors_get_their_class`,
`tests/test_fallback.py::Classifier::test_rejected_keys_and_invalid_requests_are_not_provider_failures`,
`tests/test_fallback.py::Hook::test_the_stop_failure_hook_appends_the_failure_and_restarts_nothing`.

## The decision (the `fallback` step of the pass)

For each live Claude session with a chain (`fallback.once`, before `desired`; `aia fallback ls` shows the same decision):

- **move on errors** — at least `fallback.errors` (2) failures of `fallback.classes` within `fallback.window` (600 s) on
  the session's current provider;
- **move ahead of failure** — the own subscription's fullest window is at `fallback.move_pct` (95) or more;
- **the target** — the first chain provider (not the own one, not the current one) whose `aia limits` row is known and
  every window is below `fallback.headroom_pct` (90); a money-based provider (a row with balances or spend and no
  quota windows — an API provider) is taken only while its spend over the last 24 hours is below `fallback.daily_usd`
  (5): the priced events of the usage database (`aia usage`), and the limits row's own `spend.today` where the source
  has one; the larger counts. No provider fits — `blocked`: one note to the owner, repeated only when the reason changes or after
  6 hours;
- **back** — the session was moved, the own subscription is below `fallback.back_pct` (80) and there was no failure and no
  move for `fallback.quiet` (1800) seconds; failures before the move are not counted after it; failing again on the
  fallback moves it on along the chain (the original provider stays the original);
- **stay** otherwise.

Test: `tests/test_fallback.py::Decide::test_n_failures_in_the_window_move_to_the_first_chain_provider_with_headroom`,
`tests/test_fallback.py::Decide::test_fewer_failures_old_failures_and_other_classes_do_not_move`,
`tests/test_fallback.py::Decide::test_a_provider_over_headroom_is_skipped`,
`tests/test_fallback.py::Decide::test_an_unknown_limits_row_is_skipped_too`,
`tests/test_fallback.py::Decide::test_an_api_provider_over_its_daily_money_is_skipped_and_the_owner_is_told`,
`tests/test_fallback.py::Decide::test_an_api_provider_under_its_daily_money_takes_the_session`,
`tests/test_fallback.py::Decide::test_the_own_subscription_over_move_pct_moves_before_any_failure`,
`tests/test_fallback.py::Decide::test_below_move_pct_nothing_moves`,
`tests/test_fallback.py::Decide::test_no_provider_with_headroom_is_blocked_not_moved`,
`tests/test_fallback.py::Back::test_it_goes_back_when_the_own_subscription_is_below_back_pct_and_it_was_quiet`,
`tests/test_fallback.py::Back::test_not_back_while_the_own_subscription_is_over_back_pct_or_not_quiet_yet`,
`tests/test_fallback.py::Back::test_failures_before_the_move_do_not_count_after_it`,
`tests/test_fallback.py::Back::test_failing_again_on_the_fallback_goes_on_along_the_chain_not_back`,
`tests/test_fallback.py::Back::test_a_session_moved_by_hand_forgets_the_record`.

## The move

The same code as `aia restart run <name> --provider <to> --then "/wake-up <what happened>"`, under the session lock
(`wait 0`): the session must be idle (busy — next pass), a held lock — skipped. At most `fallback.max_moves` (2) per pass;
a failed move leaves the session alone for `fallback.backoff` (1800) s. The record `{state}/fallback/<name>.json`
= `{from, to, why, at}` tells "back" where home is. Every move, back, failure and block is one line in `fallback.log`
and one note to `limits.notify_role` (sender `aia-fallback`). `fallback.mode` `apply` (default) | `report` (log and print
only); `--dry-run` only prints. Test: `tests/test_fallback.py::Pass::test_a_busy_session_waits_for_the_next_pass`,
`tests/test_fallback.py::Pass::test_a_locked_session_is_skipped`,
`tests/test_fallback.py::Pass::test_at_most_two_moves_per_pass`,
`tests/test_fallback.py::Pass::test_a_failed_move_backs_off_for_half_an_hour_and_says_so`,
`tests/test_fallback.py::Pass::test_report_mode_never_restarts_and_never_writes_a_record`,
`tests/test_fallback.py::Pass::test_dry_run_never_restarts`,
`tests/test_fallback.py::Pass::test_the_dispatcher_pass_runs_the_fallback_step_before_desired_and_obeys_dry_run`.

## Looking

`aia fallback ls [--json]` — per live session: provider, chain, failures in the window, the chain's fullness and the
decision; it only reads. `aia agent show` and the panel's agent section show the chain and the current move (`fallback` in
the agent view). Test: `tests/test_fallback.py::Surface::test_ls_json_lists_the_live_sessions_with_their_decision`,
`tests/test_fallback.py::Surface::test_the_agent_view_shows_the_chain_and_the_move`,
`tests/test_fallback.py::Surface::test_the_config_schema_knows_the_section`,
`panel/tests/test_web_static.py::Static::test_the_agent_section_is_collapsed_by_default_and_its_open_state_is_in_the_address`.
