# Open obligations — `aia tasks`

A session forgets what it owes between compactions: open stages, overdue items, the control date it set for itself.
`aia tasks` brings them back — on demand (`aia tasks show`, the `/wake-up` skill's step) and in the dispatcher pass
(`aia dispatch once` step `tasks`, `docs/dispatch.md`) — so the agent can check them against the facts and bring the
state up to date.

## What a session is switched on by

Config `tasks.sessions.<session name>` (only the sessions named there; no other switch):

```json
"tasks": {
  "sessions": {
    "ai-most-agents": {"plan": "ai-most-agents", "agent": "ai-most-agents", "env_file": "~/.config/aiplan/personal.env"}
  },
  "timeout": 15
}
```

- `plan` — the ai-plan plan name (required; an entry without it is ignored);
- `agent` — the agent name on that plan (default: the session name; the server resolves it to its key `<account>.<name>`
  of the token's account);
- `env_file` — the ai-plan connection file (default `~/.config/aiplan/env`): `PLAN_URL`, `PLAN_TOKEN`,
  `PLAN_PUBLIC_URL` as KEY=VALUE lines, never executed as shell; the token is only sent in the request header and
  never printed;
- `tasks.timeout` — seconds one request may take (15).

The mapping is per session, not per project: two sessions of one project may follow different plans or agents.

## What is collected

For a session, `tasks.digest(cfg, session, entry, now, sid)`:

- **open stages** — `GET /api/plans/<plan>/rows`: rows whose `status` is not `done` and whose `agent` is the session's
  agent (`agent.name == agent`, or `agent.key` is the resolved key). Fields kept: `key`, `title`, `status`, `track`,
  `start`, `end`, `now` (the `now` record's text — «what remains»), `waitingOwner`, `waitingExternal`, `mr`; ordered by
  `end`, then `key`;
- **hanging rows** — `GET /api/hanging?agent=<agent>`: only the agent's own rows (`row.agent.key` is the resolved key —
  the response's `agent` field); nobody's stages and other agents' rows are left out. Fields kept: `kind`, `plan`,
  `key`, `title`, `status`, `since`, `why`;
- **the home anchor** — the pinned work home of the session's id: `focus.md` (the brief, whitespace-normalized) and the
  first 8000 characters of `context.md`. A **control date** is a line that starts with a marker and carries a date:

  ```
  Проверить: 2026-12-29 10:00 — ждём ответ ai-playbooks
  Check: 30.12 09:00 — second
  ```

  Markers (case-insensitive, optional list bullet `-`/`*`/`+`, separator `:`, `-`, `—`, `–`): `срок контроля`,
  `контроль`, `проверить`, `проверка`, `next check`, `check`. Dates: `YYYY-MM-DD[ HH:MM]` or `DD.MM[.YYYY][ HH:MM]`
  (no year — this year, or the next one when it is more than 180 days past; no time — the start of that day). A date
  is read in the **session's timezone** — the `TZ` of the live session's process (the provider launcher sets it),
  else the machine's local time (the dispatcher runs in the machine's zone while an agent often sees another one).
  A line without a date is ignored. `due` is the canonical text in that zone (`YYYY-MM-DD HH:MM` with a time,
  `YYYY-MM-DD` without); `due_now` is `now >= due`.
  `Test: tests/test_tasks.py::Collect::test_control_dates_come_from_focus_and_the_head_of_context`,
  `tests/test_tasks.py::Collect::test_a_date_only_control_is_due_from_the_start_of_its_day`,
  `tests/test_tasks.py::Collect::test_control_dates_are_read_in_the_sessions_timezone`,
  `tests/test_tasks.py::Collect::test_the_sessions_timezone_comes_from_its_process`.

The digest (`--json` is the same dict):

```json
{"session": "…", "plan": "…", "agent": "…", "agent_key": "…", "link": "<PLAN_PUBLIC_URL>/p/<plan>", "at": 0,
 "stages": [...], "hanging": [...], "checks": [...], "home": "/…", "focus": "…"}
```

The filter tests: `tests/test_tasks.py::Collect::test_digest_takes_only_the_agents_open_stages_and_own_hanging_rows`,
`tests/test_tasks.py::Collect::test_entries_default_the_agent_and_the_env_file`.

## The signature and the delivery

`tasks.signature(d)` is the fingerprint of the digest: `""` when there are no stages, no hanging rows and no control
dates; `error:<what>` for a failed read; otherwise sha1 over the canonical JSON of the stages (`key, status, end, now,
waitingOwner, waitingExternal, mr`), the hanging rows (`kind, plan, key, status, since, why`) and the control dates
(`ts, due, phase` — `wait` or `due`). The anchor's free text and the dates' wording are **not** in the signature: an
edit of `focus.md` that changes neither the dates nor the plan does not re-sign. The phase is: when a control date's
time comes, `wait` → `due` flips the signature by itself and gives **one** signal («пора проверить»); the due text
names the date only (no growing "overdue by N" counter that would re-sign at every pass).

The dispatcher's `tasks` step (`tasks.pass_once(cfg, dry, now)`) runs for each switched-on **live** session (the
harness's idle rows; a superseded session is skipped), independently of the idle-compaction thresholds:

- compute the digest and its signature; state lives in `{data}/tasks/<session>.json` (`sig` — the last delivered
  signature; `logged`; `warned`);
- signature empty (`all closed`, nothing hanging, no control date) — **silence**: no message, the state file is dropped
  (`clear <session>: no open obligations` in `tasks.log`);
- signature equals the last delivered one — nothing: no message, no log line, no write;
- otherwise, the session must be **free** (idle, as `claude.is_idle`: interactive — status idle; background — its turn
  is done). A busy session is skipped without any write or repeat; the next free pass delivers the same digest once.
  `Test: tests/test_tasks.py::Pass::test_a_busy_session_gets_the_digest_once_at_the_next_free_pass`;
- delivery is the same channel as the idle remind — `deliver.deliver(cfg, row, text, log, sender="aia-tasks")`: the
  ai-most inbox (`aimost inbox put <session> <text> --from aia-tasks --kind message`), else the harness's prompt API or
  the pane; under the session's lock (wait 0: a locked session is retried next pass);
- delivered — `sig` is stored; the message (`tasks.render`) names the plan and the agent, tells what to actualise
  (`aiplan now/wait/mr/done`, `context.md`, `focus.md`), lists the open stages (with `now`, waiting flags; at most 25
  lines, then "… and N more — aia tasks show"), the hanging rows, the control dates (`control date …` or
  `DUE NOW …`), and the anchor (`Home anchor (focus.md)`, 500 characters);
- nowhere to deliver (no bridge, no pane, a refused background wake) — the digest stays undelivered and the fact is
  logged once per signature (`warned`), nothing else is recorded; the next pass tries again.
  `Test: tests/test_tasks.py::Pass::test_a_changed_digest_is_delivered_once_and_an_unchanged_one_is_silent`,
  `tests/test_tasks.py::Pass::test_a_status_change_gives_a_new_digest`,
  `tests/test_tasks.py::Pass::test_closing_everything_leaves_the_digest_and_cleans_the_state`,
  `tests/test_tasks.py::Pass::test_a_control_date_gives_one_signal_when_its_time_comes`,
  `tests/test_tasks.py::Pass::test_editing_the_anchor_text_alone_is_not_a_new_signal`.

**A server that does not answer is not an empty list**: a failed request, an absent connection file (`no aiplan
connection in <file> (PLAN_URL and PLAN_TOKEN)`), an unexpected page or a malformed answer raises `TasksError`, and the
digest becomes `error:<what>` (`server did not answer (HTTP 503)`, `… (timeout)`, `… (connection)`). The error is its
own signature: delivered once with the words "Your open obligations were NOT checked — this is not an empty list" and
logged once; repeated passes with the same error are silent; when the server answers again the digest differs from the
error signature and is delivered.
`Test: tests/test_tasks.py::Pass::test_the_server_error_is_delivered_and_logged_once_and_the_digest_comes_when_it_answers`,
`tests/test_tasks.py::Collect::test_the_error_is_a_digest_of_its_own_not_an_empty_list`,
`tests/test_tasks.py::Collect::test_no_connection_file_is_a_clear_error_without_secrets`.

`--dry-run` (`aia dispatch once --dry-run`, `aia tasks once --dry-run`) reads the plan (GET only), prints
`<session>: would deliver`, writes no state and sends nothing.
`Test: tests/test_tasks.py::Pass::test_dry_run_reads_and_prints_but_writes_and_sends_nothing`.

The step's count is the sessions delivered (dry: would); the pass line in `dispatch.log` carries `tasks N`; the
detailed log is `tasks.log` (`{state}/tasks.log`). `Test: tests/test_tasks.py::Pass::test_the_dispatcher_pass_runs_the_tasks_step`.

## `aia tasks show`

`aia tasks show [<name>] [--json]` — the same digest for a session with the facts to check: the plan link, each open
stage (status, dates, title, `now`, `mr`, waiting flags), the hanging rows, the control dates (`wait` / `DUE NOW`), the
home and the anchor, then the line of what to actualise after the check.

- without a name — the calling session (`CLAUDE_CODE_SESSION_ID`, or the role mapped for the cwd in an mcode / Codex /
  OpenCode shell; the name is the transcript's custom title or the role); a calling session that is not switched on
  prints nothing and exits 0, so the `/wake-up` skill runs it unconditionally;
- with a name that is not switched on — a message and exit 1;
- a failed read — the error on stderr (or `{"error": …}` with `--json`), exit 1; a connection error never contains the
  token.
  `Test: tests/test_tasks.py::Collect::test_show_prints_the_facts_and_the_anchor_and_json_the_same`,
  `tests/test_tasks.py::Collect::test_show_of_an_unswitched_calling_session_is_silent_and_an_unknown_name_is_an_error`.

## The wake-up skill

All `/wake-up` skills (`skills/wake-up`, `mcode/skills/wake-up` — also what Codex gets through
`bin/aia-codex-skills` — and `opencode/skills/wake-up`) have step 7: run `aia tasks show`, check the obligations
against the facts, update `aiplan` (`now`, `wait`, `mr`, `done --effect`), `context.md` (next step, waiting for, control
date) and `focus.md` (a control date line is `Проверить: YYYY-MM-DD HH:MM — what`). pi roles have no wake-up skill
(skills are off for pi): the step does not reach them yet.
`Test: tests/test_tasks.py::Skills::test_every_wake_up_skill_names_the_tasks_step`.
