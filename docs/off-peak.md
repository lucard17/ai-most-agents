# Off-peak planning — behaviour canon

Providers charge less in off-peak hours (DeepSeek: the same tokens at half price), and the subscriptions' limits last
longer when heavy work is not piled on peak hours. The rule of the house: **autonomous, non-interactive work is
planned for off-peak; interactive and short work goes as it comes; peak is not throttled beyond that** ("без
фанатизма" — the owner's word: do not turn the rule into a refusal to work during the day).

## The schedule

One schedule for the whole engine — `usage.peak_utc` in the config: `{"hours": [[from, to], …], "weekdays": [0..6]}`
in UTC, `[from, to)` hours, `0` = Monday, all other time off-peak; provider holidays are not modelled. The defaults:
weekdays Monday–Friday, hours `01–04` and `06–10` UTC. The same rule is used by the money of priced models
(`docs/usage-and-spend.md`) and by the peak / off-peak split of the reports; `usage.off_peak_factor` is the price
ratio of off-peak (default 0.5). No separate off-peak setting exists.

## `aia offpeak`

`aia offpeak [--json] [--at EPOCH]` reports the state now (or at `EPOCH`, epoch seconds) and when the window changes:

- `peak` — true inside a peak window, false in off-peak;
- `schedule` — `hours_utc`, `weekdays`, `off_peak_factor`, and `text`: the schedule in words (`weekdays Mon-Fri, UTC
  hours 01-04, 06-10`, or `always off-peak` when the hours or weekdays are empty);
- `next_change` — `{ts, peak, in_sec, local}`: the next hour boundary where the state flips (`peak` is the state after
  it); `null` when the schedule has no peak at all;
- `next_offpeak` — `{ts, in_sec, local, remind_at}`: the next moment off-peak starts (now when already off-peak);
  `local` and `remind_at` are the machine's local time formatted as `YYYY-MM-DD HH:MM`, the form `aimost remind add`
  takes.

The text says `now: peak` / `now: off-peak`, the schedule, the next change with the time left, and — while it is
peak — the `aimost remind add "<remind_at>" "<what to do>"` line to schedule work for off-peak. Bad arguments exit 2.
`Test: tests/test_offpeak.py::Status::test_the_default_schedule_is_weekdays_one_four_and_six_ten_utc`,
`tests/test_offpeak.py::Status::test_off_peak_now_and_the_next_peak_start`,
`tests/test_offpeak.py::Status::test_the_outside_hours_evening_and_the_weekend`,
`tests/test_offpeak.py::Status::test_exact_hour_boundaries_flip`,
`tests/test_offpeak.py::Status::test_a_custom_schedule_and_always_off_peak`,
`tests/test_offpeak.py::Status::test_the_text_names_the_state_and_the_remind_command_only_in_peak`,
`tests/test_offpeak.py::Cli::test_json_text_and_the_state_now_from_aia_now`,
`tests/test_offpeak.py::Cli::test_bad_arguments_exit_2`.

## The rule for roles and sessions

The Claude Code plugin carries it as the skill `/offpeak` (`skills/offpeak/SKILL.md`):

1. **Autonomous, non-interactive, heavy work goes to off-peak** — long stages, bulk runs, analyses and scans,
   migrations, self-checks, anything that does not need the person. If it is peak now and the work can wait: queue it
   for the next off-peak start with `aimost remind add "<next_offpeak.remind_at>" "<what to do, briefly>"` (the
   bridge's dispatcher puts a reminder event into the role's inbox and wakes the role) and note the queued item in the
   role's home (`context.md`) or plan. Do not start it at peak and do not idle waiting for the hour.
2. **Interactive and short work goes as it comes** — the person's request, an answer, a small edit, a dialog, a quick
   check: at any hour, in peak too. The rule never blocks such work and does not delay it to night.
3. **Night work is not stopped at dawn** — a task started at night runs to the end of its stage or turn; the morning
   peak is no reason to interrupt it.
4. **Night timers and the queue** — the timers stay as they are, now one user timer: `aia-dispatch.timer` runs
   `aia dispatch once` every 5 minutes (`docs/dispatch.md`): `/sleep` inside `sleep.window` (03:00–05:00 local,
   `docs/hooks-and-work-home.md`), idle compaction around the clock, and the subscription limits poll. The queue for night work is the reminder
   (`aimost remind`, `ai-most`): a reminder at an off-peak time is the wake-up, and the role's home keeps the list of
   what was queued. `aia` stores no queue of its own; `aia offpeak` gives the time to put into the reminder.

## The reports show the split

The same `usage.peak_utc` rule splits the reports so the balance is visible without guessing:

- `aia usage report` — every role row and provider row carries `peak_requests`, `offpeak_requests`,
  `peak_subagent_requests`, `offpeak_subagent_requests` and `offpeak_share_pct` (the off-peak share of the row by
  weighted tokens, parents and sub-agents together); `total` carries the same counts and share. The text adds the
  `off%` column to both tables and the line `peak/off-peak answers: P / O, sub-agents: PS / OS (N% off-peak by
  weighted tokens)`.
- `aia usage providers` — the same counts and `offpeak_share_pct` on each provider, family and the total; the text adds
  the `off%` column and the same total line.
- `aia usage provider` — carries `offpeak_share_pct` (the counts were already there); the text prints the answers
  split always, peak and off-peak, with the money when a model is priced.
- `aia usage compare` — already split the money into `peak` / `offpeak` per model and subscription.
`Test: tests/test_usage_provider.py::PeakSplit::test_the_report_splits_roles_providers_and_the_total_into_peak_and_off_peak`,
`tests/test_usage_provider.py::PeakSplit::test_providers_view_splits_providers_families_and_the_total`,
`tests/test_usage_provider.py::PeakSplit::test_provider_view_carries_the_off_peak_share_and_its_text_shows_the_split_unpriced`,
`tests/test_usage_provider.py::PeakSplit::test_the_text_shows_the_off_peak_columns_and_the_total_line`,
`tests/test_usage_views.py::ProviderView::test_totals_models_days_and_the_peak_split`.
