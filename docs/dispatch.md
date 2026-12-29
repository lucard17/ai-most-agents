# The session dispatcher pass — `aia agent reconcile`

The pass is **`aia agent reconcile [--dry-run] [--json]`** (`docs/agent.md`, "Reconcile"); `aia dispatch once` is its
synonym — the same code path and the same log line — and the timer keeps calling it until the unit is switched.
`aia dispatch once [--dry-run] [--json]` is the one scheduled pass of the session dispatcher (the session domain is
`src/aia/session.py`, `docs/session-lifecycle.md`; the pass sits above it and runs its scheduled jobs). It runs the
three jobs that used to be three separate user timers, in this order, with the same rules and thresholds, plus five
more steps, `ask`, `fallback`, `desired`, `ready` and `tasks`:

1. **limits** — `aia limits --refresh` (`limits.collect(cfg, refresh=True, now=…)`): poll the subscriptions, append the
   history, send threshold/reset events (`docs/usage-and-spend.md`);
2. **idle** — `aia idle once` (`idle._pass`): retry `/compact` requests left in `.busy` (the input line was busy at
   the first try), then compact idle sessions by the cache window or the token threshold (`docs/idle-compaction.md`);
3. **sleep** — `aia sleep once` (`sleep._pass`): inside `sleep.window` nudge the roles with a persistent home to
   `/sleep` (`docs/hooks-and-work-home.md`); an agent whose manifest says `sleep: false` is skipped there (`sleep.roles`);
4. **ask** — `ask_answer.once` (`aia ask once`): answers given in chat or a panel are typed into the still open question
   dialogs of live sessions (`docs/hooks-and-work-home.md`, "An answer from chat closes the terminal dialog"). Only with
   `ask_answer.dispatch: true` (default off: `… skipped (off)`); the count is the dialogs answered; `--dry-run` presses
   nothing. Test: `tests/test_ask_answer.py::Once::test_the_dispatcher_runs_the_pass_only_when_switched_on`.
5. **fallback** — `fallback.once`: a live Claude session with a provider chain moves along it on repeated API errors or a
   nearly full subscription, and back when it is healthy (`docs/fallback.md`). `fallback.mode` `apply` (default) | `report`;
   no chain — nothing happens; `--dry-run` never restarts.
6. **desired** — `agent.reconcile_pass`: bring the agents with a manifest to their `state` (`docs/agent.md`). Config
   `agent.reconcile` = `report` (default: only lists what it would raise) | `apply`; `agent.reconcile_max` (2 raises per
   pass); `agent.reconcile_backoff` (1800 s before a failed raise is tried again). `--dry-run` never raises.
7. **ready** — `readiness.pass_once`: every Claude role of the wake list whose recipe cannot start — the launcher has no
   provider in the config any more (or is not on PATH), the provider has no key, the session's model or window does not
   fit the provider — written to `{data}/readiness.json` for the panel's Attention (`docs/agent.md`, "Readiness"); the
   count is the roles with problems; `--dry-run` writes no file. `Test: tests/test_readiness.py`.
8. **tasks** — `tasks.pass_once` (`docs/tasks.md`): for each session switched on in `tasks.sessions`, the open
   obligations — the ai-plan stages of its agent, the hanging rows, the home control dates — as a digest with a
   signature, delivered (the idle remind's channel) when the signature changed and the session is free; independent of
   the idle thresholds; a server error is a digest of its own, once. The count is the sessions delivered (dry: would).
   `Test: tests/test_tasks.py::Pass::test_the_dispatcher_pass_runs_the_tasks_step`.

One user timer, `contrib/systemd/aia-dispatch.timer` (every 5 minutes), runs `aia dispatch once`
(`contrib/systemd/aia-dispatch.service`). The old three units `aia-idle.*`, `aia-limits.*`, `aia-sleep.*` stay in
`contrib/systemd/` and on the machine to roll back: disable `aia-dispatch.timer`, enable the old timers again.

- **One failure never hides the next step**: a step's exception becomes its `error` in the result and in `dispatch.log`,
  the other steps still run; the command exits 1 when any step failed, 0 otherwise, 2 on bad arguments.
- **One pass line**: every pass appends `pass: limits N, idle N, sleep N, ask N, fallback N, desired N, ready N, tasks N (0.4s)` (or `pass dry: …`, `… error (…)`,
  `… skipped (dry-run)`) to `{state}/dispatch.log`; the steps keep their own detailed logs (`limits.log`, `idle.log`,
  `sleep.log`, `tasks.log`).
- `--dry-run` passes dry to idle and sleep (prints what would be done, writes nothing) and skips the limits poll (no
  network, no history, no notifications).
- `--json` prints `{"at", "dry", "steps": {"limits": {"count"…}, "idle": …, "sleep": …}, "duration_ms"}`; stdout is exactly
  one JSON document: what a step prints meanwhile is not shown but kept as that step's `output` (list of lines, only when
  non-empty). Without `--json` the steps print as before.
- The domain does not include rebalance/spend rules (limits-based moves): those are not part of the pass — the
  subscription rebalance is its own process and timer (`aia rebalance`, `docs/rebalance.md`).
- Test: `tests/test_dispatch.py::T::test_once_runs_limits_idle_sleep_in_order_and_writes_one_pass_line`,
  `test_a_failing_step_is_logged_and_never_hides_the_others`, `test_bad_sleep_window_is_a_step_error`,
  `test_dry_run_skips_the_limits_poll_and_passes_dry_to_idle_and_sleep`,
  `test_json_stdout_is_one_document_with_what_a_step_printed`,
  `test_cli_once_prints_the_summary_and_json_and_exits_1_on_a_step_error`,
  `test_the_dispatch_timer_unit_runs_dispatch_once_every_five_minutes`,
  `tests/test_agent_reconcile.py::Entry::test_dispatch_once_and_agent_reconcile_run_the_same_steps`,
  `tests/test_fallback.py::Pass::test_the_dispatcher_pass_runs_the_fallback_step_before_desired_and_obeys_dry_run`.
- One pass at a time: `aia dispatch once` (like `aia idle once|check` and `aia sleep once`) runs under
  `locks.held("dispatch", 0)`. A second pass that starts meanwhile does not wait: it logs "pass skipped: another pass is
  running", prints that (with `--json`: `{"skipped": true, "reason": …, "holder": …}`) and exits 0. Inside the pass each
  session is worked under its own session lock (`wait=0`), and the sleep pass skips a locked session the same way as idle.
  Test: `tests/test_locks_typing.py::Dispatcher::test_a_held_dispatch_lock_skips_the_second_pass`,
  `tests/test_locks_typing.py::SleepPass::test_a_locked_session_is_skipped_and_the_other_is_slept`,
  `tests/test_locks_typing.py::SleepPass::test_a_role_that_raises_does_not_stop_the_next_one`,
  `tests/test_locks_typing.py::SleepPass::test_a_held_dispatch_lock_skips_the_pass`.
