---
name: offpeak
description: Off-peak planning — check whether it is peak or off-peak now (`aia offpeak`), plan autonomous, heavy, non-interactive work for the next off-peak window with `aimost remind add`, and let interactive or short work go as it comes. Use on "/offpeak", or before starting autonomous or heavy work.
---

# /offpeak — plan work by off-peak

Autonomous and heavy work goes to off-peak; interactive and short work goes as it comes; do not throttle peak work
beyond that. The schedule is `usage.peak_utc` of the config (the same rule as the priced money and the report split).

1. **Check the state.** `aia offpeak --json` (or `aia offpeak` for words): `peak` is true inside a peak window;
   `next_offpeak.remind_at` is the next off-peak start in the local time `aimost remind add` takes.
2. **Interactive or short work** — the person's request, an answer, a small edit, a quick check: do it now, at any
   hour, in peak too. Never delay such work to the night.
3. **Autonomous, non-interactive and heavy work** — a long stage, a bulk run, an analysis or scan, a migration, a
   self-check, anything that does not need the person:
   - off-peak now: do it now;
   - peak now and it can wait: queue it for the next off-peak start
     `aimost remind add "<next_offpeak.remind_at>" "<what to do, briefly>"`
     and write the queued item into your home `context.md` (what, when). Do not start it at peak and do not idle
     waiting for the hour.
4. **Started at night — finish it.** A task launched in off-peak runs to the end of its stage or turn; the morning peak
   is no reason to stop it.
5. **Timers.** `aia-dispatch.timer` runs one dispatcher pass every 5 minutes: `/sleep` inside `sleep.window`, idle
   compaction and the limits poll (`docs/dispatch.md`); a reminder is the queue that wakes the role at an off-peak time.

The full rule is `docs/off-peak.md` of ai-most-agents.
