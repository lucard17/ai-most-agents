# Usage and spend — behaviour canon

`aia usage` reads Claude Code transcripts into a local database of metadata; `aia dashboard` shows its numbers;
`aia stats` reads the narrow question "do sessions compact?"; the panel shows spend by model and the DeepSeek balance.
This file is the source of rules; `Test:` names the test that keeps each rule.

## The usage database (`aia usage`)

Code: package `src/aia/usage/` — `db` (schema, lock, connection, migration, state), `common` (time constants, number
coercion, zones), `pricing` (weights, `Pricing`), `claude_scan` (transcript reader), `attribution` (provider and family),
`ingest` (Codex, mcode, OpenCode readers), `update`, `views` (report, models, providers, provider, compare, role page),
`render` (text output), `cli`. `aia.usage` re-exports every name; the names tests patch (`BUSY_TIMEOUT`, `COMMIT_EVERY`,
`scan`, `usage_of`, `_head_hash`, `update`) are looked up on the package by the submodules.

`{data}/usage.db` (SQLite, schema version 3). It is read from the transcripts under every Claude Code config dir's
`projects` directory (`<projects>/*/*.jsonl`, sub-agents in `<projects>/*/<session>/subagents/*.jsonl` — the main
`~/.claude/projects` and each provider's own `claude/projects`, [`multi-provider.md`](multi-provider.md)), incrementally:
every file keeps a
byte offset and a hash of its head, so the next `update` reads only appended bytes. A rewritten or truncated file is
read again; a transcript trimmed at a compaction boundary (`aia transcript archive`) is read again from its start
while the events read before stay (`trimmed`); a file that is no longer there keeps what it held (history outlives the
transcripts); a message seen twice counts once; an unfinished last line is left for the next update. A transcript not
changed within the last `usage.days` (30) days is not read for the first time.
Only metadata is kept — message ids, timestamps, token counts, session name, model, tool names, compactions as numbers,
what woke a turn; never message text, and no transcript path in any output or error.
`Test: tests/test_usage.py::Incremental::test_an_append_reads_only_the_new_bytes`,
`tests/test_usage.py::Incremental::test_a_rewritten_file_is_read_again_from_the_start`,
`tests/test_usage.py::Incremental::test_a_message_seen_twice_counts_once`,
`tests/test_usage.py::Safety::test_errors_show_no_transcript_path`,
`tests/test_usage.py::Numbers::test_the_report_holds_no_text_and_no_path`.

An assistant record whose model is `<synthetic>` is not a model answer: Claude Code writes local placeholders under
that name («No response requested.», an API error text) with zero usage. Such a record makes no event — no request,
no gap and no waker consumed.
`Test: tests/test_usage.py::Incremental::test_a_synthetic_placeholder_is_not_an_answer`.

Schema: versions 1 and 2 are migrated in place (history outlives the transcripts it was read from); any other version is
started over; `rebuild` drops the database and reads everything again, giving the same numbers as `update`.
`Test: tests/test_usage.py::Incremental::test_rebuild_gives_the_same_numbers_as_updates`,
`tests/test_usage_role.py::Reader::test_the_previous_schema_is_migrated_in_place_and_the_history_stays`,
`tests/test_usage_provider.py::Migration::test_version_2_is_migrated_in_place_and_the_history_stays`.

### Provider and family of a session

An event carries `provider` (the subscription alias) and `family` — from the session's return recipe
(`{data}/recipes/<name>.json`, matched by `session_id`, else by the role name the transcript carries): the recipe's
`launcher` (plain `claude` when absent) basename is looked up among the subscriptions of `aia limits` (alias → launcher
→ family; a `claude-<provider>` whose config object has `preset`/`family` gives that family). Sub-agents follow their
parent session. A transcript with no recipe (or a `launcher_unknown` one) that lives in a provider's own
`claude/projects` folder — an ad-hoc `claude-<provider> -p …` run — belongs to that provider. A session with no
recipe, a recipe marked `launcher_unknown`, or a launcher no provider names stays `(unknown)` (NULL) otherwise. The
recipe's launch flags do not change the attribution: the provider is decided by the launcher
alone. An event already attributed keeps its provider; events read before the recipe existed are filled on the next
update, never rewritten. The exception is the model-name map `usage.model_providers`: `{<model-name prefix>:
<subscription alias>}` naming the models a subscription serves (case-sensitive prefix, the longest wins — provider
model names may differ only in case, `DeepSeek-Flash` vs `deepseek-flash`). The map fills in an event whose family is
empty or differs from the alias's family (an old `minimax` event on a `go` model becomes `go`), on every update; an
event whose family already equals the alias's family keeps the provider its launcher (recipe) gave it — a second
subscription of the same family (`go-b`) stays itself. The map is only a fallback: a value may also be `family:<name>` (`{"deepseek-v4.1-flash": "family:go"}`) for a model
served by several subscriptions of one family — such an event gets the family and no alias, and an event whose family
already is that one keeps the provider its launcher gave it (a model pinned to `go-a` no longer drags `go-b` events to
`go-a`). The recipe can lag behind: it is rewritten when a role restarts
on another launcher, while the model name is what the API answered.

**The family rule (one place).** `providers.family_of(cfg, name)` — `name` is an alias, a provider or a launcher: an
explicit `limits.providers.<name>` entry (`family`, else `source`) > the provider object's `family` > its `preset` > the
provider itself; plain `claude` and an identity wrapper (a protected launcher prefix or `identities`, also by its
stripped name) are `claude`. `limits.subscriptions`, the usage attribution (`usage.alias_family`,
`_launcher_sub`) and `aia provider move` (`session_move`) all ask it; none derives a family on its own.

**Repair of stored rows.** Every `aia usage update` (under the usage DB lock) first rewrites events whose stored `family`
disagrees with `family_of(provider)` (`go-b/go-b` → `go-b/go`, an old `claude-ams2/ams2` → `claude`), then the usual
pass fills the events with no provider where a recipe or launcher now answers. The first run that changes rows copies
the database to `<db>.bak-<date>` (once per day); the CLI prints `repaired family of N events`; a second run changes
nothing.
`Test: tests/test_providers_family.py`,
`tests/test_usage_provider.py::Attribution::test_an_event_with_a_stored_alias_family_keeps_its_launcher_provider_not_the_model_pin`,
`tests/test_usage_provider.py::Attribution::test_a_family_value_of_the_model_map_gives_the_family_and_no_alias`,
`tests/test_usage_provider.py::Attribution::test_map_family_reads_a_family_value_and_an_alias`,
`tests/test_usage_provider.py::Attribution::test_update_repairs_the_family_of_stored_rows_once_with_a_backup`,
`tests/test_usage_provider.py::Attribution::test_update_repairs_any_stored_family_that_disagrees_with_the_rule`,
`tests/test_providers_family.py::FamilyOf::test_an_identity_wrapper_is_claude_by_its_launcher_and_by_its_stripped_name`.
`Test: tests/test_usage_provider.py::Attribution::test_the_recipe_launcher_names_the_provider_and_family`,
`tests/test_usage_views.py::Attribution::test_model_providers_pin_the_subscription_over_the_recipe`,
`tests/test_usage_views.py::Attribution::test_the_pin_outlives_a_later_recipe_change_and_update`,
`tests/test_usage_views.py::Attribution::test_without_the_map_the_recipe_decides_as_before`,
`tests/test_usage_provider.py::Attribution::test_a_preset_subscription_is_its_own_provider_of_the_family`,
`tests/test_usage_provider.py::Attribution::test_a_second_subscription_of_the_same_family_stays_itself`,
`tests/test_usage_provider.py::Attribution::test_an_old_event_of_another_family_on_the_go_model_moves_to_go`,
`tests/test_usage_provider.py::Attribution::test_transcripts_of_every_provider_config_dir_are_scanned`,
`tests/test_usage_provider.py::Attribution::test_an_adhoc_run_in_a_provider_folder_belongs_to_that_provider`,
`tests/test_usage_provider.py::Attribution::test_no_recipe_and_an_unknown_launcher_stay_unknown`,
`tests/test_usage_provider.py::Attribution::test_subagents_follow_the_parent_session`,
`tests/test_usage_provider.py::Attribution::test_a_recipe_appearing_later_fills_earlier_events_but_never_rewrites_them`.

### The mcode usage journal

mcode roles are not Claude sessions; the bridge writes their spend to a JSONL journal (`at`, `role`, `model`, `session`,
`message`, `fresh`, `cached`, `cache_write`, `out`), named by `usage.mcode_journal` (empty — not read). Each `update`
reads the whole file into the same tables: one event per message id (`mcode:<message>`) under the file
`mcode:<session>`, the role as the file's title (so the role page and the report see it), waker `mcode`,
`inp=fresh`, `out=out`, `cache_write` as the 5-minute cache write, `cr=cached`; the idle gap is from the previous
event of the session (the first is NULL); known ids are skipped, so an append adds only the new events; a bad line is
skipped. The provider is `usage.mcode_provider` (default `minimax`; its family comes from the subscription config as
for any alias), or the alias `usage.model_providers` names for the event's model.
`Test: tests/test_usage_provider.py::Mcodes::test_the_journal_becomes_events_of_the_role_with_a_gap_between_them`,
`tests/test_usage_views.py::Attribution::test_mcode_journal_events_follow_the_model_provider_map`,
`tests/test_usage_provider.py::Mcodes::test_the_role_is_seen_by_the_report_and_the_role_page`,
`tests/test_usage_provider.py::Mcodes::test_a_second_update_skips_known_messages_and_an_append_gets_its_gap`,
`tests/test_usage_provider.py::Mcodes::test_without_a_journal_nothing_is_read_and_a_missing_file_is_silent`,
`tests/test_usage_provider.py::Mcodes::test_the_configured_subscription_gives_the_provider_and_family`.

### The Codex rollouts

Codex roles spend in their own rollouts (`~/.codex/sessions`, mapped by the bridge's session map: `codex.sessions_root`,
`codex.sessions_map` — the same files the role's status is read from). Each `update` reads the newest rollout of each
mapped role: one event per `token_usage_record` (`codex:<response_id>`) under the file `codex:<session>`, the role as
the file's title, waker `codex`. A record's `input_tokens` include the cached part: `inp = input_tokens −
cached_input_tokens`, `cr = cached_input_tokens`, `cache_write_input_tokens` as the 5-minute cache write,
`out = output_tokens`; the gap is from the previous event of the session. A rollout whose size and mtime match the
recorded file is skipped; known ids are ignored; bad lines are skipped. The provider is `usage.codex_provider`
(default `codex`; its family comes from the subscription config as for any alias), or the alias
`usage.model_providers` names for the event's model.
`Test: tests/test_usage_provider.py::Codexes::test_rollout_records_become_events_of_the_role`,
`tests/test_usage_provider.py::Codexes::test_an_unchanged_rollout_is_skipped_and_an_append_gets_its_gap`,
`tests/test_usage_provider.py::Codexes::test_the_model_provider_map_overrides_the_codex_subscription`,
`tests/test_usage_provider.py::Codexes::test_without_a_session_map_and_with_bad_lines_nothing_breaks`.

### The OpenCode V2 database

OpenCode V2 roles spend in their own database (`~/.local/share/opencode/opencode.db`, mapped by the bridge's session
map: `opencode.sessions_map`, `opencode.db`; see [`opencode.md`](opencode.md)). Each `update` reads every mapped
role's session (`session_v2`, `session_message`, read-only): one event per assistant message with tokens
(`opencode:<message id>`) under the file `opencode:<session>`, the role as the file's title, waker `opencode`. V2
tokens: `inp = input` (fresh input), `cr = cache.read`, `cache.write` as the 5-minute cache write, `out = output +
reasoning`; the gap is from the previous event of the session. Completed compaction messages become `compacts` rows
(`how` = `reason`: manual/auto). The database is read whole each time; known ids are ignored; a message without tokens
or time is skipped. The provider is `usage.opencode_provider` (default `opencode`; its family comes from the
subscription config as for any alias), or the alias `usage.model_providers` names for the event's model.
`Test: tests/test_usage_provider.py::OpenCodes::test_assistant_messages_become_events_of_the_role_with_a_gap_between_them`,
`tests/test_usage_provider.py::OpenCodes::test_a_second_update_skips_known_messages_and_appended_ones_get_their_gap`,
`tests/test_usage_provider.py::OpenCodes::test_the_model_provider_map_overrides_the_opencode_subscription`,
`tests/test_usage_provider.py::OpenCodes::test_without_a_map_or_database_nothing_breaks`.
A second update waits for the first (`BUSY_TIMEOUT` 30 s) and never wipes the database; without waiting a busy database
is reported as an error.
`Test: tests/test_usage.py::Safety::test_a_second_update_waits_and_does_not_wipe_the_database`.

Commands:

- `aia usage update` — read what is new; prints counts (files checked/unchanged/read/rewritten/trimmed/skipped, bytes, events).
- `aia usage rebuild` — drop and read everything again.
- `aia usage report [--days N] [--tz ZONE] [--top N] [--json]` — the numbers; default 14 days, top 25; the zone is
  `usage.tz` of the config or this machine's; an IANA zone needs Python 3.9+; bad arguments exit 2; no database exits 1
  with the hint to run `aia usage update`. Each role row carries `cost_usd` (money of its priced answers, parents) and
  `cost_usd_subagents` — only where a priced model took part — and `providers`: the role's answers split by subscription
  (provider, family, requests, subagent_requests, tokens, subagent_tokens, eq, eq_subagents, share_pct of the role,
  `cost_usd` where priced); `total` sums `cost_usd` / `cost_usd_subagents`; the role row, the provider rows and `total`
  also carry `peak_requests`, `offpeak_requests`, `peak_subagent_requests`, `offpeak_subagent_requests` and
  `offpeak_share_pct` (off-peak share by weighted tokens, `usage.peak_utc`, see [`off-peak.md`](off-peak.md)); the text
  adds the `cost_usd` column, the "by role and provider" table, the `off%` column in both tables and the
  `peak/off-peak answers: …` line. Where a limits-history snapshot exists for the subscription, the provider entry
  also carries `limit_pct`: window key (`5h`, `week`, `month`, `<N>m`) → the role's estimated **percent of that
  subscription's limit window** (2 decimals): the newest snapshot's `used_percent` (when its reset time is still ahead)
  is split among roles by their tokens (input+output+cache write+read, sub-agents included) on that subscription inside
  the window (`resets_at - window length` .. now): `used_percent × role_tokens / alias_tokens` — equivalently
  `role_tokens / tokens_per_pct` of the window (`tokens_per_pct` = window tokens per 1%). A window whose reset has
  passed or that has no tokens in the window is omitted; no history — no `limit_pct` key. The text adds the `limit%`
  column (`5h:2.50 week:3.33`); the panel's «Расходы» dashboard gets the same rows through its `aia usage report` data.
  `Test: tests/test_usage.py::Cli::test_update_report_rebuild`,
  `tests/test_usage.py::Cli::test_report_without_a_database_says_so`,
  `tests/test_usage.py::Cli::test_bad_arguments`,
  `tests/test_usage_provider.py::RoleCosts::test_report_roles_carry_cost_and_provider_breakdown`,
  `tests/test_usage_provider.py::RoleCosts::test_an_unpriced_role_has_no_money_keys`,
  `tests/test_usage_provider.py::RoleCosts::test_the_text_shows_the_money_column_and_the_breakdown`,
  `tests/test_usage_provider.py::RoleLimitPct::test_the_role_share_of_each_window_is_used_percent_times_its_token_share`,
  `tests/test_usage_provider.py::RoleLimitPct::test_a_window_whose_reset_passed_and_a_missing_history_leave_no_limit_pct`,
  `tests/test_usage_provider.py::RoleLimitPct::test_a_snapshot_of_an_unknown_alias_is_skipped`,
  `tests/test_usage_provider.py::PeakSplit::test_the_report_splits_roles_providers_and_the_total_into_peak_and_off_peak`,
  `tests/test_usage_provider.py::PeakSplit::test_the_text_shows_the_off_peak_columns_and_the_total_line`.
- `aia usage providers [--days N] [--json]` — spend by provider (subscription alias) and by family from the same
  database: `providers` (provider, family, requests, subagent_requests, sessions, tokens of the parent answers, `eq`,
  `eq_subagents`, `share_pct`, `peak_requests`, `offpeak_requests`, `peak_subagent_requests`,
  `offpeak_subagent_requests`, `offpeak_share_pct` by `usage.peak_utc` — see [`off-peak.md`](off-peak.md), `cost_usd`
  where a priced model took part, models of the parent answers), `families` (their sums and the providers of each,
  the same counts and share) and `total`. Sub-agent answers count in the provider's share and in
  `eq_subagents`; events of unattributed sessions are `(unknown)`; default 14 days; bad arguments exit 2; no database
  exits 1. The text adds the `off%` column and the `peak/off-peak answers: …` total line.
  `Test: tests/test_usage_provider.py::ProvidersView::test_providers_carry_requests_tokens_models_and_share`,
  `tests/test_usage_provider.py::ProvidersView::test_families_group_the_subscriptions_and_total_sums_them`,
  `tests/test_usage_provider.py::ProvidersView::test_money_only_where_a_priced_model_took_part`,
  `tests/test_usage_provider.py::PeakSplit::test_providers_view_splits_providers_families_and_the_total`,
  `tests/test_usage_provider.py::Cli::test_providers_json_text_days`,
  `tests/test_usage_provider.py::Cli::test_bad_arguments_exit_2`.
- `aia usage provider <alias> [--days N] [--json]` — one subscription in detail: the figures of `providers_view` for
  the alias, `tokens` of the parent answers and `subagent_tokens` of the sub-agents, the answers and money split into
  peak / off-peak and `offpeak_share_pct` (weighted tokens), the breakdown `models` and by UTC day `by_day` (each with
  the same peak split); `peak_cost_usd` / `offpeak_cost_usd` only where a model has a price; the text prints the
  answers split always (and the money when priced); an alias with no events is an empty view; bad arguments exit 2,
  no database exits 1.
  `Test: tests/test_usage_views.py::ProviderView::test_totals_models_days_and_the_peak_split`,
  `tests/test_usage_views.py::ProviderView::test_only_the_period_is_counted`,
  `tests/test_usage_views.py::ProviderView::test_an_unknown_provider_is_an_empty_view`,
  `tests/test_usage_views.py::Cli::test_provider_and_compare_json_and_text`,
  `tests/test_usage_provider.py::PeakSplit::test_provider_view_carries_the_off_peak_share_and_its_text_shows_the_split_unpriced`.
- `aia usage compare [--days N] [--json]` — priced models (DeepSeek) compared by subscription alias: one row per
  (provider, model) of the answers, all tokens (parents and sub-agents), the money by the model's price split into
  `peak` / `offpeak` (requests, subagent_requests, tokens, cost_usd), `cost_per_request`, `cost_per_1k_tokens`,
  `output_per_request`; `providers` folds the rows of an alias, `total` sums everything. One model name served by two
  subscriptions is compared under each. Bad arguments exit 2, no database exits 1.
  `Test: tests/test_usage_views.py::CompareView::test_rows_per_provider_and_model_with_peak_and_off_peak`,
  `tests/test_usage_views.py::CompareView::test_providers_are_ordered_by_money_and_the_period_is_respected`,
  `tests/test_usage_views.py::CompareView::test_an_empty_database_gives_an_empty_comparison`.

### Transcript archive (`aia transcript archive`)

A Claude Code transcript is append-only JSONL and grows without bound (a long-lived role: hundreds of megabytes). A
`compact_boundary` record starts a new context: what precedes the last one is no longer in the model's window.
`aia transcript archive <name|sid> [--dry]` cuts that prefix into
`{data}/transcripts/<sid>/prefix-<UTC stamp>-to-line<N>.jsonl.zst` (gzip when the zstd binary is absent) and leaves the
transcript as the tail from the boundary record on. The session resumes from it; `cwd` and the title are read from the
tail (a `compact_boundary` record carries `cwd`); the archived prefix is the raw JSON lines, nothing changed.
`aia transcript ls [--json]` lists the archives: session id, its name, files, sizes.

A Codex rollout is recognised too (a role name from the wake list / session map, or a session id; the boundary is the
last top-level `{"type":"compacted",…}` record, not the word in tool output). `aia transcript archive` refuses to cut
it: codex 0.174 keeps the paginated thread history in `$CODEX_HOME/thread_history_*.sqlite` with byte offsets into the
rollout (`thread_turns.rollout_byte_offset` / `rollout_end_byte_offset`), so rewriting the file makes them stale;
`--dry` prints the plan and the reason, changing nothing, and `transcript.trim` is Claude-only. `ls` shows a Codex
session's role name as its title.
`Test: tests/test_transcript.py::CodexRollout::test_archive_refuses_to_cut_a_codex_rollout`,
`tests/test_transcript.py::CodexRollout::test_dry_run_shows_the_codex_boundary_and_changes_nothing`,
`tests/test_transcript.py::CodexRollout::test_a_live_codex_role_is_refused`,
`tests/test_transcript.py::CodexRollout::test_no_compacted_record_is_an_error`,
`tests/test_transcript.py::CodexRollout::test_ls_shows_the_codex_role_name_as_the_title`,
`tests/test_transcript.py::CodexRollout::test_trim_is_claude_only`.

The lifecycle paths trim by themselves: `aia up` / `aia tab open` (a resume), `aia restart run`, `aia close` and the
background relaunch call `transcript.trim(sid)` right after the old process is gone (the live list is not asked again).
The prefix must be at least `transcript.archive_over_mb` MB big (default 16; 0 turns it off); the archive and the new
line go to `state.log("transcript")`. The `archive` command refuses a live session; a transcript that changes while
being read or cut is left untouched; no boundary or a boundary already at line 1 — nothing to cut (exit 0).
`Test: tests/test_transcript.py::Archive`, `tests/test_transcript.py::Trim`, `tests/test_transcript.py::Ls`,
`tests/test_sessions.py::Close::test_close_archives_a_big_transcript_prefix_after_the_stop`,
`tests/test_usage_role.py::Reader::test_a_transcript_trimmed_at_a_boundary_keeps_its_events`.

### Transcript archive database (`aia transcript db`)

A cold SQLite archive of **every file** under the Claude Code projects dirs (and the `{data}/transcripts` archives) —
for keeping the old account's transcripts before a wipe and finding/verifying/restoring them later without unpacking
everything: `{data}/transcript-archive.db` (config `transcript.archive_db` overrides the path). Schema: `blobs(sha256
PK, codec, raw_size, data BLOB)` — every distinct file body stored once, compressed (zstd via Python 3.14's stdlib or
the zstd binary; gzip when neither is available), so identical copies left in two config dirs share one blob;
`files(root, rel_path PK, path, sid, kind, raw_size, mtime_ns, sha256, archived_at)` — the index, `sid` parsed from a
`<sid>.jsonl` name or a sidecar path under `<sid>/`; `meta` (schema version 1).

- `aia transcript db archive [--dry] [--level N] [--root DIR ...]` (`aia transcript archive-db` is the same) scans
  every Claude config dir's projects dir plus `{data}/transcripts`: a file whose size and mtime did not change since
  the last run is skipped, a changed one gets a new sha and its unreferenced old blob is dropped; a growing transcript
  is archived as the snapshot read at that moment. `--dry` only counts.
- `aia transcript db ls [--sid SID] [--limit N] [--json]` — totals (files, raw, blobs, stored, ratio) and recent rows.
- `aia transcript db verify` — decompresses every blob, checks sha256 and raw_size, every file row references an
  existing blob of the same size; exit 1 on any problem.
- `aia transcript db extract <sid|path> [--to DIR] [--force] [--stdout]` — restores exact bytes under
  `DIR/<rel_path>` (a sid restores its transcript and sidecar files, one copy per rel_path), verified against sha256;
  an existing file is refused without `--force`; `--stdout` writes one file's bytes raw.
`Test: tests/test_transcript_db.py::Archive::test_archives_all_files_dedupes_blobs_and_is_incremental`,
`tests/test_transcript_db.py::Archive::test_verify_and_corruption`,
`tests/test_transcript_db.py::Archive::test_extract_by_sid_and_by_path_roundtrips_exact_bytes`,
`tests/test_transcript_db.py::Archive::test_cli_db_commands_and_archive_db_alias`,
`tests/test_transcript_db.py::Archive::test_compression_roundtrip_for_every_codec`.

One archive run at a time: `archive` takes the lock `transcript-db` with no wait; when another run holds it, it prints
"another archive run is going" and exits 0 without touching the database (a dry run takes no lock).
`Test: tests/test_transcript_db.py::Archive::test_a_held_archive_lock_skips_the_run`.

### What is counted

- **Share against the limit** — an ESTIMATE, not a bill: token weights `usage.weights` in the config (defaults inp 1.0,
  out 5.0, cache write 1h 2.0, 5m 1.25, cache read 0.05); a bad value falls back to the default. The page says so.
  `Test: tests/test_usage.py::Weights::test_the_weights_come_from_the_config`,
  `tests/test_usage.py::Weights::test_a_bad_weight_falls_back_to_the_default`,
  `tests/test_usage_dashboard.py::Page::test_the_page_says_the_weights_are_estimates`.
- **Wake-up** — an idle gap of at least `WAKE` (300 s) before an answer; the first cause of a turn wins. Idle boundaries
  are bucketed `1-6h`, `6-24h`, `>=24h`, `new-session`. Sub-agents never wake anything and follow their parent.
  `Test: tests/test_usage.py::Numbers::test_idle_boundaries`,
  `tests/test_usage.py::Numbers::test_what_woke_the_session`,
  `tests/test_usage.py::Numbers::test_subagents_never_wake_anything_and_follow_the_parent`.
- **Hour/weekday map** uses the chosen zone; a named zone is checked before use.
  `Test: tests/test_usage.py::Numbers::test_the_map_uses_the_zone`.
- **Money for priced non-Claude models** — config `usage.prices`: USD per 1M tokens at the
  PEAK price, keyed by model-name prefix, longest prefix wins (`hit` cached prompt, `miss` uncached prompt, `out`
  output with thinking); `usage.price_aliases` maps a legacy prefix to its price key; off-peak is `off_peak_factor` of
  the peak price (`usage.peak_utc`: `[from, to)` UTC hours on the given weekdays, all other time off-peak; provider
  holidays are not modelled). A model with no price shows no money; Claude models have no money key. A priced model's
  limit-share weights follow its price ratio (so shares stay comparable across providers). `cost_between` sums the
  priced answers of every role for a window.
  `Test: tests/test_usage_price.py::Keys::test_longest_prefix_wins_and_the_legacy_name_is_an_alias`,
  `tests/test_usage_price.py::Weights::test_priced_weights_follow_the_price_ratio`,
  `tests/test_usage_price.py::Peak::test_the_money_of_a_peak_and_an_off_peak_answer`,
  `tests/test_usage_models.py::ByModel::test_an_unpriced_model_never_gets_money`.

## The dashboard (`aia dashboard`)

A local page with the usage numbers, served on `127.0.0.1` only (`--port`, default 8765); it never opens a browser.

- A request is answered only if its `Host` is `127.0.0.1`/`localhost`/`[::1]` with the server's port, or exactly one
  of `--allow-host NAME` / config `usage.hosts` (any port — a local reverse proxy sends the name). No wildcard, no port
  in a configured name; `X-Forwarded-*` is never read. A foreign Host is refused; cross-site requests are refused before
  any update, except a top-level navigation to the page itself (`Sec-Fetch-Mode: navigate`, `Dest: document`, never for
  `/api/*`), which is let in from any site; every other cross-site request is refused. `Origin` is checked on the API too.
  `Test: tests/test_usage_dashboard.py::Page::test_a_foreign_host_name_is_refused`,
  `tests/test_usage_dashboard.py::Page::test_an_allowed_host_name_is_an_exact_match`,
  `tests/test_usage_dashboard.py::Page::test_a_forwarded_header_changes_nothing`,
  `tests/test_usage_dashboard.py::Page::test_a_cross_site_request_is_refused_before_any_update`.
- Update in a background thread at start and when a page is opened (at most once per `UPDATE_EVERY` 10 s, never two at
  once). A request waits for it at most `UPDATE_WAIT` 1.5 s, then answers with the database's numbers and the label
  "updating"; the page asks again every 5 s, up to 5 minutes, until it is done. The numbers computed while an update
  runs are reused for `SNAP_TTL` 60 s. `--no-update` writes nothing (the note says what to run). An update error is a
  note, not a 500; a busy database still gives a page; a failure gives a plain 500 with no details; errors leave no
  path in the note.
  `Test: tests/test_usage_dashboard.py::Background::test_the_first_request_during_a_long_update_answers_fast_with_a_label`,
  `tests/test_usage_dashboard.py::Background::test_a_failed_update_is_a_note_not_a_500`,
  `tests/test_usage_dashboard.py::Page::test_an_update_error_leaves_no_path_in_the_note`.
- The page is one HTML document with inline CSS, JS and SVG — no external request of any kind (CSP given in
  `dashboard.py`); it carries metadata only: role names, counts, token numbers, model and tool names; a role name is
  escaped. A click on a role opens its page `#/role/<name>` of the same document; data from
  `GET /api/role?name=…&days=…&offset=…[&cause=…][&cold=1][&wake=1][&part=feed]` (JSON, pages of 100, the feed of
  turns/sessions/compactions/tools/models); `role_view` also carries `providers`: the role's answers split by
  subscription alias like the report (`provider`, `family`, requests, tokens, sub-agents, `cost_usd` where priced,
  `limit_pct` — the same `limit_shares` windows as `aia usage report`); bad parameters are a JSON 400, missing/bad
  `name` too. A database of an older schema is rebuilt in the background and the page says so.
  `Test: tests/test_usage_provider.py::RoleLimitPct::test_role_view_carries_its_providers_with_limit_pct`,
  `tests/test_usage_provider.py::PeakSplit::test_role_view_providers_carry_the_cost_of_priced_models`,
  `tests/test_usage_dashboard.py::Page::test_the_page_is_one_document_with_nothing_external`,
  `tests/test_usage_dashboard.py::Page::test_a_role_name_cannot_break_out_of_the_page`,
  `tests/test_usage_role.py::Api::test_missing_or_bad_parameters_are_400_json`,
  `tests/test_usage_role.py::Api::test_too_many_parameters_are_a_400_not_a_crash`.
- `deploy/systemd/aia-dashboard.service` runs `aia dashboard --port 8765 --allow-host usage.localhost`; nginx site
  `usage.localhost` (`deploy/nginx/usage.conf`, loopback only) fronts it for the panel's «Расходы» section.

## `aia stats` — context and compactions

Read-only one-row-per-live-session table (optionally `--all`, `--since YYYY-MM-DD`, `--json`): name, inbox mode (with
ai-most), the process's own `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` and `AIA_CONTEXT_TIERS` (first from the `--settings`
argument in `/proc/<pid>/cmdline`, then `environ`), last answer's context tokens and % of window (window via
`claude.session_window`), compactions since midnight (auto/manual),
time of the last one, and ⚠ when an answer above the autocompact threshold was followed by another request without a
compaction. The threshold comes from the process first (an interactive session: only from its process, absent there —
absent); for a background session whose process and its direct children do not confirm it, from the session's own recipe
tiers (`session_settings.tiers_of`), then the tiers table, marked `50~`.

Codex roles (`adapter = "codex"`, live when their tmux window exists; `--all` adds a closed one with a rollout changed
since `--since`) are rows in the same table: tokens and window from the rollout's last `event_msg/token_count`
(`total_tokens`, else input + output; `model_context_window`), `window_source` `rollout`, the model from the last
`turn_context` / `token_usage_record`; compactions from top-level `compacted` records (a manual `/compact` turn is a
`task_started` without `turn_attribution` right before the record, an automatic compaction happens inside a turn that
has one — the record carries no trigger); `auto%` is `-` and there is no ⚠ because Codex's own automatic threshold is
not exposed; the tiers column shows the session's Codex `tiers` or the role row (`session`/table).
`Test: tests/test_stats.py::Oracle`, `tests/test_stats.py::Thresholds`, `tests/test_stats.py::SlotWindow`,
`tests/test_stats.py::CodexStats::test_tokens_window_compactions_and_model_come_from_the_rollout`,
`tests/test_stats.py::CodexStats::test_codex_tiers_from_session_settings_are_shown`,
`tests/test_stats.py::CodexStats::test_a_closed_role_is_listed_only_with_all_and_a_fresh_rollout`,
`tests/test_stats.py::CodexStats::test_text_row_and_summary_count_codex_compactions`.

OpenCode V2 roles (`adapter = "opencode"`, live when their tmux window exists; `--all` adds a closed one whose session
was updated since `--since`) are rows too: tokens = the last assistant message's prompt from `opencode.db`
(`input + cache.read + cache.write`), the model `providerID/id`; the window is the role's session setting `window`
(`window_source` `session`) or the service's `context/usage` `window.limit` (`usage`; `none` when neither is known);
compactions are the completed `compaction` messages (`reason` auto/manual); `auto%` is `-`, no ⚠ (V2's own
`compactionTrigger` is not exposed here); the tiers column is the role's OpenCode `tiers` or the role row.
`Test: tests/test_stats.py::OpenCodeStats::test_tokens_window_compactions_and_model_come_from_the_database`,
`tests/test_stats.py::OpenCodeStats::test_window_override_and_tiers_from_session_settings`,
`tests/test_stats.py::OpenCodeStats::test_a_closed_role_is_listed_only_with_all_and_a_fresh_update`,
`tests/test_stats.py::OpenCodeStats::test_text_row_and_summary_count_opencode_compactions`.

MiniMax Code (`mcode`) roles are not rows of `aia stats` and their sessions are not in `aia transcript db`: the
bridge's mcode journal has no context/window record (spend only — see «The mcode usage journal» above) and mcode keeps
its sessions in its own store, which the engine does not claim.

## Subscription limits (`aia limits`)

Polling is one at a time: a poll (adapters, then cache, history and notify writes, compaction and trim of the history)
runs under the lock `limits`, waiting up to 5 s. A caller that waited and finds the cache written meanwhile returns it;
one that runs out of the wait returns the current cache and logs one line — never two polls at once. Cache, notify and
the history rewrite use `locks.atomic_write` (no fixed-pattern temp files; content format unchanged).
`Test: tests/test_limits.py::Locking::test_two_concurrent_collects_poll_once`,
`tests/test_limits.py::Locking::test_a_busy_lock_returns_the_cache_and_does_not_poll`,
`tests/test_limits.py::Locking::test_writes_are_atomic_with_the_same_content_and_leave_no_pid_temp`.

`aia limits [--json] [--refresh]` is the one layer over the providers' subscription limits: one row per subscription.
A subscription is an alias of config `providers` (alias → launcher); a second subscription of one family is another
alias whose config object has `"preset": "<family>"` or `"family": "<family>"` (e.g. `minimax-b` inherits the
`minimax` object with its own key). The family picks the adapter:

| family | source | normalized |
| --- | --- | --- |
| `claude` | status line snapshot: `$XDG_RUNTIME_DIR/claude-usage.json` (plain `claude`) or `claude-usage-<launcher>.json` (session with another `AIA_LAUNCHER`; the snapshot has `"launcher"`) | windows `5h`, `week` (`used_percentage`, `resets_at`); a snapshot older than 2 h is `stale` with a note |
| `codex` | the newest rollout of the Codex roles mapped in the bridge's session map (`codex.sessions_root`, `codex.sessions_map`): the account's rate limits from its last `event_msg/token_count` (`rate_limits.primary` / `secondary`) | windows `week` (10080 min), `5h` (300), `month` (43200), otherwise `<N>m`; `used_percent` and `resets_at` as the event saw them; the plan type as a note; a snapshot older than 2 h is `stale` with a note |
| `minimax` | `GET /v1/token_plan/remains` through the provider's proxy (`limits.minimax.proxy` or the provider folder's `proxy`); the key as `bin/claude-compat` finds it: the provider folder's `key` first (an empty file is no key), then (`<PROVIDER>_API_KEY`, `key_env`, `key_file` + `key_var`) | windows `5h`, `week` — `used_percent = 100 − remaining`; `resets_at` from `remains_time` / `weekly_remains_time` (ms) |
| `deepseek` | `GET /user/balance`; the key as the `deepseek` config finds it (per-agent template included) | balance `USD` |
| `go` | `GET /inference/go/v1/usage` through the provider's proxy (options `proxy`, the profile env `HTTPS_PROXY`/`HTTP_PROXY`, or the provider folder's `proxy`); the key from the profile's `apiKeyHelper` (cwd = the project root, else the repo root; `claude-compat --aia-key` reads the provider folder's `key`) | windows `5h`, `week`, `month` (`percent`, `resetsAt`); a status other than `ok` is a note |
| `kodik` | `GET /v1/me` (direct, no proxy); the key from the profile's `apiKeyHelper` | balance `RUB` (`org.credit_balance`) |
| `tesla` | `tesla-slot status` | `capacity` (`total`/`used`/`free` slots) and the server line as a note |
| `local` | `GET <limits.local.url>` | note `running`; `unknown` when no URL is configured |
| `jev` | journal events (`limits.jev.journal`, `limits.jev.price_usd_per_1m`); not a launcher — a row only when its journal is configured | `spend`: today / month requests, input tokens, USD, month errors |

A row: `alias`, `family`, `launcher`, `source`, `status` (`ok` | `error` | `unknown`), `error`, `at` (when the source
observed, unix), `fetched_at`, `windows` (`key` — `5h` | `week` | `month` — `used_percent`, `resets_at`), `balances`
(`currency`, `amount`), `notes`; optional `spend`, `capacity`, `stale`, `last_ok` (the last successful poll of that
subscription, unix), and on a failed row `error_count` (consecutive failed polls) and `error_since` (when the streak
began). A failed poll keeps the previous known state of the subscription — `windows` with their reset times,
`balances`, `capacity` — from the previous cache row, else from the newest history line that had it, and marks the row
`stale` (the history line of the failure stays bare, without the carried `w`/`b`): a transient error never blanks the
numbers in the panel or in `aia limits --json`. The scheduled poll is `aia dispatch once` (timer, every 5 minutes;
`docs/dispatch.md`) — its limits step runs `limits.collect(refresh=True)`, so the state and the history are collected
whether or not the panel is open; the panel only reads the cache. A transient network failure of an HTTP poll
(`URLError`, `OSError`/`TimeoutError`, HTTP 429 or 5xx) is retried
up to 3 attempts (`RETRY_ATTEMPTS`) with a doubling pause (0.4 s, 0.8 s — `RETRY_PAUSE`); a client HTTP error or a
broken JSON answer is returned at once. A key goes only into a request header — never
into a row, an error text or a log; an adapter's failure is its row's error and never hides the other rows.
`Test: tests/test_limits.py::Minimax::test_windows_are_used_percent_and_resets_from_ms`,
`tests/test_limits.py::Minimax::test_a_providers_own_proxy_goes_with_the_request`,
`tests/test_limits.py::Minimax::test_a_second_subscription_uses_its_own_key_and_preset`,
`tests/test_limits.py::Minimax::test_the_provider_folder_key_is_read_first_and_an_empty_one_is_no_key`,
`tests/test_limits.py::ClaudeSnapshot::test_another_subscription_reads_its_own_snapshot`,
`tests/test_limits.py::Codex::test_windows_come_from_the_newest_rollout_token_count`,
`tests/test_limits.py::Codex::test_the_newest_snapshot_across_roles_wins_and_an_old_one_is_stale`,
`tests/test_limits.py::Codex::test_a_named_role_option_and_missing_sources_are_errors`,
`tests/test_limits.py::Go::test_windows_come_from_the_profile_key`,
`tests/test_limits.py::Go::test_a_providers_own_proxy_goes_with_its_own_key`,
`tests/test_limits.py::Go::test_get_json_builds_an_opener_with_the_given_proxy`,
`tests/test_limits.py::DeepSeek::test_the_balance_uses_the_per_agent_key`,
`tests/test_limits.py::Kodik::test_unauthorized_is_reported`,
`tests/test_limits.py::Tesla::test_slots_are_capacity`,
`tests/test_limits.py::LocalAndFlash::test_local_health`,
`tests/test_limits.py::Jev::test_spend_comes_from_the_journal`,
`tests/test_limits.py::LocalAndFlash::test_an_unknown_family_is_an_error`,
`tests/test_limits.py::Go::test_a_failing_helper_never_shows_its_key`,
`tests/test_limits.py::Subscriptions::test_families_come_from_launchers_preset_and_family`.

`aia limits` serves a result younger than `limits.max_age` seconds (120) for the same aliases from
`{data}/limits-cache.json`; `--refresh` or a changed alias list polls again. Every poll appends one compact line per
subscription to `{data}/limits-history.jsonl` (`at`, `alias`, `family`, `status`, `w`/`b`/`c` when present; `wr` —
the reset time of each window when the source reported one; on a failed row `e` — the error text, `ec` — the streak
count, `lo` — `last_ok`); lines older than `limits.history_days` (30) are dropped
when the file passes `HISTORY_MAX_BYTES` (4 MB). A failure writes `{state}/limits.log` on its first poll and at the
alert threshold, and a recovery logs how many polls failed (`limits.alert_after`, default 3 — consecutive failed polls
of one subscription before the panel's «Внимание» shows it). `--json` prints `{at, subscriptions: [...]}`; bad arguments
exit 2. `contrib/systemd/aia-dispatch.timer` runs `aia dispatch once` every 5 minutes (`docs/dispatch.md`); its limits
step calls `limits.collect(..., refresh=True)` so the history is dense.
`Test: tests/test_limits.py::CacheAndHistory::test_a_fresh_cache_is_served_and_refresh_polls_again`,
`tests/test_limits.py::CacheAndHistory::test_a_changed_subscription_list_bypasses_the_cache`,
`tests/test_limits.py::CacheAndHistory::test_every_poll_appends_history_and_old_lines_are_trimmed`,
`tests/test_limits.py::RetryAndErrors::test_a_transient_network_error_is_retried_with_a_doubling_pause`,
`tests/test_limits.py::RetryAndErrors::test_a_client_error_and_a_bad_answer_are_not_retried`,
`tests/test_limits.py::RetryAndErrors::test_persistent_failure_gives_the_last_error_name_once_after_all_attempts`,
`tests/test_limits.py::RetryAndErrors::test_failed_polls_keep_last_ok_count_the_streak_and_are_logged`,
`tests/test_limits.py::RetryAndErrors::test_the_history_recovers_the_streak_when_the_cache_is_gone`,
`tests/test_limits.py::RetryAndErrors::test_the_alert_threshold_is_configurable`,
`tests/test_limits.py::RetryAndErrors::test_a_failed_poll_keeps_the_last_known_windows_from_the_cache`,
`tests/test_limits.py::RetryAndErrors::test_without_the_cache_a_failed_poll_restores_the_last_known_windows_from_the_history`,
`tests/test_limits.py::RetryAndErrors::test_a_failed_balance_poll_keeps_the_last_balance`,
`tests/test_limits.py::Cli::test_json_holds_the_rows_and_no_key`,
`tests/test_limits.py::Cli::test_a_bad_argument_exits_2`,
`tests/test_limits.py::Correlate::test_history_line_carries_reset_times_only_when_known`.

With `limits.notify_role` set (a role name whose ai-most inbox is notified), every fresh poll also sends limit events
there: `aimost inbox put <notify_role> "<text>" --from aia-limits --kind message`. A window crossing a threshold upward
(`limits.notify_pct`, default `[90, 95, 100]`; the highest newly crossed threshold is reported; 100 adds «подписка
исчерпана») and a window that had alerted resetting (`limits.notify_reset`, default on) each become one event, e.g.
`minimax: окно week 92.0% (порог 90%), сброс 26.12 11:16 MSK` / `minimax: окно week сброшено (было 100.0%, стало
0.0%)`. Fired thresholds are remembered per (alias, window, reset time) in `{data}/limits-notify.json`; a reset
timestamp moving by no more than `RESET_JITTER` (120 s) is the same window (a countdown recomputed from `now`), a shift
beyond it is a reset; a failed send is retried at the next fresh poll; a failed poll (a row without windows) keeps the alias's remembered
state, so the next good poll neither repeats an alert nor misses a reset that happened meanwhile; an empty `notify_role`
sends nothing.
`Test: tests/test_limit_watch.py::Alerts::test_a_threshold_is_reported_once_and_reset_is_reported`,
`tests/test_limit_watch.py::Alerts::test_a_failed_send_is_retried_on_the_next_poll`,
`tests/test_limit_watch.py::Alerts::test_an_empty_notify_role_sends_nothing`,
`tests/test_limit_watch.py::Alerts::test_the_thresholds_are_configurable`,
`tests/test_limits.py::NotifyAcrossFailedPoll::test_a_failed_poll_neither_repeats_an_alert_nor_hides_a_reset`.

`aia limits correlate [--days N] [--json]` joins the snapshots with the usage database: for each alias and window a
run goes from the snapshot where the window last changed to the snapshot where it rose again, with no reset between
them (the percent did not fall; the reset time recorded in both is the same; a gap over 5 h restarts the run for the
rolling 5h window) and counts the tokens and priced USD of that subscription's events in between (the tokens of the
intervals where the whole percent had not ticked yet pile up to the next rise) — `pairs`, `delta_pct`, `tokens`,
`cost_usd`, `tokens_per_pct`, `usd_per_pct`,
Pearson `r` (percent step vs tokens) and `r_usd`, the full-window estimate (per 1% × 100) and the share of the alias'
tokens. `latest` carries the last snapshot's windows with their reset times. No history gives an empty answer.
`Test: tests/test_limits.py::Correlate::test_tokens_and_money_per_percent_of_each_window`,
`tests/test_limits.py::Correlate::test_a_changed_reset_time_breaks_the_pair_and_a_long_5h_gap_is_skipped`,
`tests/test_limits.py::Correlate::test_no_history_is_an_empty_answer`,
`tests/test_limits.py::Correlate::test_cli_json_text_and_bad_argument`.

Sources are configurable. `limits.providers` is a map alias → `{"source": <adapter>, ...options}` (or alias → source
string): it is the whole list of shown providers and says how each one's limits are read — an alias not in the map is
not polled and not shown (e.g. omit `claude` to switch its limits off). Several subscriptions of one family are several
aliases with the same source (`minimax`, `minimax-b`); an entry defaults to the provider config object named by the
alias when one exists (own key) and can name it explicitly with `provider`. Entry options (`url`, `cmd`, `dir`,
`journal`, `price_usd_per_1m`, `launcher`, `provider`, `anchor`, `role`, `root`, `sessions_map`) override the per-family
settings `limits.<family>.url` (`go`, `kodik`, `minimax`, `deepseek`, `local`), `limits.claude.dir`,
`limits.tesla.cmd`, `limits.jev.journal / price_usd_per_1m`; for `codex` the roles come from the wake list unless the
entry names `role`. Without `limits.providers` the list is the aliases of `providers` with the family from
launcher/preset/family, plus jev when its journal is set. The status line writes the snapshot with `"launcher"` taken
from `AIA_LAUNCHER` (plain `claude` keeps `claude-usage.json`).
`Test: tests/test_limits.py::Subscriptions::test_explicit_providers_configure_the_list_and_the_sources`,
`tests/test_limits.py::Subscriptions::test_two_subscriptions_of_one_source_keep_their_own_provider_objects`,
`tests/test_limits.py::Subscriptions::test_entry_options_beat_the_family_options`.

An entry may carry `anchor` — the one anchor date of the subscription, from which every count and reset goes: a unix
second, an ISO date/time (`"2026-12-16T04:44:19Z"`; a naive one is local time) or a date (`"2026-12-16"`, local
midnight). The row gets `anchor` (unix) when it parses, the history line `an`, and the panel shows «отсчёт с …» under
the windows; a missing or bad anchor changes nothing. A new subscription period after a pause gets a new anchor. An
entry may also carry `cost_usd_month` — the subscription price in USD per month (e.g. `10` or `55`): the row gets
`cost_usd_month`, the history line `cm`, and `aia limits correlate` adds `monthly_value_usd` (a full window x windows
per month: a month is itself, a week x 4.35; None for the rolling 5h window) and `value_multiple` — that value over the
price; a subscription with a monthly window is bounded by it, so its weekly window gets no monthly extrapolation. The
panel shows the price under the windows and the «отдача $/$» column of the limit yield table. The
yield analytics is of the current subscription period only: `provider_view(anchor=…)`, `compare_view(anchors={alias:
unix})` and `limits.correlate` cut the events and history lines before the anchor of that alias (the panel takes the
anchors from the config for `/api/usage-provider`); providers without an anchor keep the whole period. The history is
compacted: past 256 KB, lines older than 48 h are kept only when their state changed (status,
windows and their resets, balances, slots, anchor), the recent part keeps every sample — the change points
`correlate` joins stay.
`Test: tests/test_limits.py::Anchor::test_anchor_is_parsed_into_the_row_and_the_history_line`,
`tests/test_limits.py::Anchor::test_no_or_bad_anchor_leaves_the_row_without_one`,
`tests/test_limits.py::Anchor::test_plain_subscriptions_without_an_anchor_keep_their_row`,
`tests/test_limits.py::Correlate::test_anchor_cuts_the_period_before_it`,
`tests/test_limits.py::Correlate::test_anchors_helper_reads_the_provider_map`,
`tests/test_limits.py::Correlate::test_old_repeats_are_compacted_and_change_points_survive`,
`tests/test_limits.py::Correlate::test_cost_usd_month_gives_the_value_multiple`,
`tests/test_usage_views.py::AnchorView::test_provider_view_cuts_before_the_anchor`,
`tests/test_usage_views.py::AnchorView::test_compare_cuts_before_the_anchor`,
`panel/tests/test_usage_detail.py::Collectors::test_provider_detail_lists_models_and_days_with_the_peak_split`.

## Panel spend collectors

- **Spend by provider** (`panel/collectors/usage_providers.py`, `/api/usage-providers?days=N`, the «Расходы» tab):
  read-only over `usage.db` via `usage.providers_view` (days clamped 1..30, default 3; answer kept 60 s); no database,
  a busy one or an older schema gives an empty breakdown, never an error. The tab asks it together with `/api/limits`
  and draws one card per subscription alias: its limit row (windows, balances, journal spend, slots; shared with
  «Сессии» via `ui/limits.js`), then requests with sub-agents, sessions, tokens, share and money where priced (the
  tokens line also names the money of the output tokens — `output_cost_usd`, the output part of the price, sub-agents
  included, peak / off-peak applied), the models inside the provider, and the live sessions standing on the provider
  now (`/api/provider-sessions`: `{alias: [name, …]}` from the tree's live items whose launcher is that provider's
  launcher; names link to the session card in «Сессии»); family totals stand above the cards. `(unknown)` (events
  without a recipe) is a card of its own; a subscription with no answers in the period keeps its card with its limits
  only. One period selector for the cards and the by-model chart lives in the address (`#/usage?d=7`); the DeepSeek
  balance block and the `aia dashboard` frame stay below.
  `Test: panel/tests/test_usage_providers.py::Collector::test_reads_providers_and_families_read_only`,
  `panel/tests/test_usage_providers.py::Collector::test_no_database_is_an_empty_breakdown`,
  `panel/tests/test_usage_providers.py::Collector::test_an_old_schema_is_an_empty_breakdown_not_an_error`,
  `panel/tests/test_usage_providers.py::Route::test_route_answers_the_providers_view`,
  `panel/tests/test_usage_providers.py::Route::test_bad_days_is_400`,
  `panel/tests/test_usage_providers.py::Route::test_provider_sessions_route_answers_the_live_sessions_by_provider`,
  `panel/tests/test_actions.py::T::test_provider_sessions_lists_live_sessions_by_the_providers_launcher`,
  `panel/tests/test_web_static.py::Static::test_the_usage_tab_shows_providers_and_subscriptions_with_one_period`.
- **Role spend** (`panel/collectors/usage_roles.py`, `/api/usage-roles?days=N`, the **Роли за N д** table of the
  «Расходы» tab): the same numbers as `aia usage report` — `usage.compute` over the read-only `usage.db` (days clamped
  1..30, default 3; answer kept 60 s, dropped on a `usage` event): per role and subscription alias requests, tokens,
  `cost_usd` where a priced model took part and `limit_pct` (the role's percent of the subscription's limit windows);
  no database, a busy one or an older schema gives an empty list, never an error; a bad days is a 400. The agent card
  shows the same per-provider rows (`providers` of `/api/role`, `role_view`) in its «Расход за N д» block: provider,
  $ and the `%` of the subscription windows. The panel still has no token counting of its own — both read the usage
  database through the `aia` package.
  `Test: panel/tests/test_usage_roles.py::Collector::test_roles_carry_money_and_the_percent_of_their_subscriptions_limit`,
  `panel/tests/test_usage_roles.py::Collector::test_without_history_there_is_no_limit_pct_but_the_spend_stays`,
  `panel/tests/test_usage_roles.py::Collector::test_no_database_is_an_empty_list`,
  `panel/tests/test_usage_roles.py::Collector::test_days_are_clamped`,
  `panel/tests/test_usage_roles.py::Route::test_route_answers_roles_and_clamps_days`,
  `panel/tests/test_usage_roles.py::Route::test_bad_days_is_400`,
  `panel/tests/test_web_static.py::Static::test_role_spend_shows_money_and_the_percent_of_the_subscription_limit`.
- **One provider in detail** (`/api/usage-provider?alias=…&days=N`, `collectors/usage_providers.provider` → 
  `usage.provider_view`): the card's header click opens the models and UTC days with the peak / off-peak money; the open
  alias is in the address (`#/usage?p=go`); alias must match `[A-Za-z0-9._()-]{1,60}`, bad alias or days is a 400.
  `Test: panel/tests/test_usage_detail.py::Collectors::test_provider_detail_lists_models_and_days_with_the_peak_split`,
  `panel/tests/test_usage_detail.py::Collectors::test_provider_without_database_is_empty_and_days_are_clamped`,
  `panel/tests/test_usage_detail.py::Routes::test_provider_route_passes_alias_and_days`,
  `panel/tests/test_usage_detail.py::Routes::test_provider_route_bad_alias_or_days_is_400`,
  `panel/tests/test_usage_detail.py::Routes::test_the_removed_compare_route_is_a_404`.
- **Spend by model** (`panel/collectors/models.py`, the usage tab): read-only over `usage.db` via `usage.models_view`;
  all roles together, top eight models plus "other"; no database or a busy one gives an empty breakdown, never an error.
  `Test: tests/test_usage_models.py::ByModel::test_the_top_eight_stay_and_the_rest_is_other`,
  `tests/test_usage_models.py::ByModel::test_all_roles_together`.
- **DeepSeek balance** (`panel/collectors/deepseek.py`, `/api/deepseek`): the panel asks the balance at most once per
  `EVERY` 600 s, only when a key is configured (`aia.deepseek`, as `bin/claude-deepseek`; a failed request leaves no
  sample and no error, the key never appears in answers, logs or errors), and keeps samples for 14 days in `panel.db`
  (`ds_balance`). "Spent by balance" is the sum of drops between adjacent samples over 24 h (a top-up rise is not
  counted); "by our count" is `usage.cost_between` over the same 24 h, to compare the two — the balance API lags.
- **Proxy failover** (`panel/collectors/proxy.py`, `/api/proxy`, cache 15 s): what `aia proxy status --json` sees — the
  proxy's `GET /__status` on `proxy_failover.listen` from the aia config (`aia.proxy_failover.fetch_status`); never a
  key (accounts closed/open/half, fallback key found/missing, today's USD against `daily_usd`, paused). Not running —
  `{running: false, enabled, listen}`. The «Расходы» page has a «Прокси-failover» block (`Proxy` in
  `web/views/usage.js`: per-account state and failures in window, fallback spend today of the cap, pause); the
  «Внимание» window polls the same route and shows a «Прокси-failover» section only for troubles (open probe, paused,
  key missing, proxy not running while enabled). Details of the proxy itself — `docs/proxy-failover.md`.
  `Test: panel/tests/test_proxy.py::Collector::test_a_running_proxy_status_passes_through_with_running_true`,
  `panel/tests/test_proxy.py::Collector::test_not_running_keeps_enabled_and_listen_of_the_config`,
  `panel/tests/test_proxy.py::Route::test_proxy_route_answers_the_status`,
  `panel/tests/test_web_static.py::Static::test_the_proxy_block_is_in_spend_and_its_troubles_in_attention`.
