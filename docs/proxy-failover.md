# Failover proxy — go-* requests go to deepseek on the fly

`aia proxy serve` is a local Anthropic-compatible HTTP proxy in front of the go-* providers (`go-a`, `go-b`, `go-c`,
`go-tess`). When the primary provider keeps failing (HTTP 429, 500, 502, 503, 504, 529, or a connection that does not
answer before the response starts), the same and following requests go to a fallback API provider (`deepseek`) without
restarting the session — **the same conversation, no restart** — and come back to the primary after a quiet cool-down
and one successful probe. Unlike `fallback.md` (which restarts the session on another provider), here Claude Code only
ever talks to the proxy. Rule and tests: this file, `tests/test_proxy_failover.py`.

## Wiring

- Config `proxy_failover` (defaults in `config.py`): `enabled` (false), `providers` (list of provider names whose
  launcher goes through the proxy), `listen` (`127.0.0.1:8788`), `fallback` (`deepseek`), `errors` (3), `window` (180 s),
  `cool` (300 s), `daily_usd` (5), `map` (`{"deepseek-v4.1-flash": "deepseek-flash", "deepseek-v4-flash":
  "deepseek-flash"}`), `timeout` (600 s).
- `provider_spec.spec(cfg, provider)`: when `enabled` and the provider is in `providers`, `base_url` is
  `http://<listen>/<provider>` (the `<PROVIDER>_BASE_URL` environment override still wins; `direct=True` — the proxy's
  own lookup — never rewrites). `bin/claude-compat` needs no change: it takes `ANTHROPIC_BASE_URL` from the spec; a
  session started before `enabled` was turned on keeps its direct URL until its next start.
- The proxy listens on the loopback address only. `aia proxy serve [--listen HOST:PORT]` runs it in the foreground;
  `deploy/systemd/aia-proxy.service` is the user unit. `aia proxy status [--json] [--listen …]` reads its `GET
  /__status` (states of the accounts, fallback key present or missing, today's USD against the cap — never the key).
- Request path: `http://127.0.0.1:8788/<provider>/<rest>` → the primary upstream `provider_spec.spec(<provider>,
  direct=True)["base_url"] + <rest>`; the client's headers are forwarded (except hop-by-hop and `accept-encoding`), the
  client's own `Authorization` is the primary's key — the proxy never reads or stores the primary's key. The primary's
  own local proxy (`spec.proxy`, e.g. byedpi) is used for its upstream connection.
  `Test: tests/test_proxy_failover.py::Spec::test_a_listed_provider_goes_through_the_proxy_only_when_enabled`,
  `tests/test_proxy_failover.py::Spec::test_the_provider_env_override_beats_the_proxy`,
  `tests/test_proxy_failover.py::Routing::test_a_healthy_primary_answers_and_the_fallback_is_never_touched`,
  `tests/test_proxy_failover.py::OverHttp::test_status_endpoint_and_unknown_provider`.

## Circuit (per primary account)

- **closed** — requests go to the primary. A failure (the codes above, or no response before headers) is counted
  within `window` seconds; a good answer clears the count. A client error (400/401/403/404/413/422 …) is not a failure:
  it is forwarded as it is and does not count.
- Reaching `errors` failures in the window **opens** the circuit; **the failure that opens it is retried on the
  fallback at once**, so the client sees the fallback's answer, not the error. Earlier failures below the threshold are
  answered with the primary's error (the client retries by itself and reaches the threshold).
- **open** — every request goes to the fallback; the primary is not called.
- After `cool` seconds a request is a **probe** of the primary: a good answer closes the circuit (`circuit …: closed`);
  a failure re-opens it and the probe request is retried on the fallback.
- Failures are counted per account (`go-a`, `go-b`, … are separate circuits). The state lives in the process.
  `Test: tests/test_proxy_failover.py::Routing::test_errors_open_the_circuit_and_the_same_request_is_served_by_the_fallback`,
  `tests/test_proxy_failover.py::Routing::test_a_client_error_passes_through_and_is_not_counted`,
  `tests/test_proxy_failover.py::Routing::test_unreachable_primary_counts_as_a_failure_too`,
  `tests/test_proxy_failover.py::Routing::test_after_cool_a_successful_probe_returns_to_the_primary`,
  `tests/test_proxy_failover.py::Routing::test_a_failed_probe_reopens_the_circuit_and_retries_the_fallback`.

## Fallback call, streaming, model map, keys

- The request body is parsed for `model`; a `/messages` request whose model is not in `map` is **not** failed over (the
  primary's error goes through). For the fallback the body's `model` is replaced by `map[model]`, `Authorization:
  Bearer <fallback key>` replaces the client's auth headers, `x-opencode-session` is dropped; the rest of the headers
  and the body stay.
- The fallback key comes from `provider_spec.key_of(cfg, fallback, role)`: the provider folder
  `~/.config/providers/<fallback>/key` first, then `key_env` / `key_file` (`agents.<role>.<fallback>` overrides) —
  the role is read from the client's `x-opencode-session: <role>-<uuid>` header. No key — the failover is paused and
  the primary's error is kept; `status` shows `key: missing`. The key is never logged or printed.
- The response is passed through byte for byte (status, `Content-Type`, the SSE stream chunk by chunk). While a
  fallback answer streams, its usage is collected from the SSE events (`message_start` usage — input, cache read,
  cache creation; `message_delta` — output tokens) or, for a non-streaming answer, from the JSON `usage`.
- `Test: tests/test_proxy_failover.py::Routing::test_an_unmapped_model_is_not_failed_over`,
  `tests/test_proxy_failover.py::Routing::test_a_missing_fallback_key_keeps_the_primary_error_and_shows_in_status`,
  `tests/test_proxy_failover.py::Routing::test_streaming_passthrough_and_usage_from_sse`,
  `tests/test_proxy_failover.py::OverHttp::test_proxy_serves_primary_then_fallback_over_http_and_counts_the_stream`,
  `tests/test_proxy_failover.py::Spec::test_helpers`.

## The fallback ledger and the daily cap

- Every fallback answer (status < 400) adds one JSON line to `{data}/proxy-failover.jsonl`: `{"t", "account", "role",
  "from", "to", "model", "usage": {"input", "output", "cache_read", "cache_creation"}, "cost_usd", "status", "ms"}`.
  The USD comes from `usage.pricing.Pricing` (the model's price key by `usage.prices` / `price_aliases` and the peak /
  off-peak rule at `t`). Nothing of the prompt or the answer is written.
- `daily_usd` caps today's (UTC day) spend of the fallback: at or above the cap the failover pauses — the primary's
  error (or a 502 "circuit is open" when the request skipped the primary) goes to the client, the event is logged
  (`daily cap … reached … failover paused`, at most once per 10 minutes) and `status` says `paused: true`.
  The ledger is separate from `usage.db`: the transcripts of a proxied session still name the primary's model, so
  `aia usage` counts them on the primary; the fallback's real spend is only in this ledger (a known double-counting
  gap, see the design notes).
- `aia proxy status` prints per account: state (primary / fallback (open) / probe due), failures in window, open time;
  and the fallback: key found/missing, today's USD of the cap.
  `Test: tests/test_proxy_failover.py::Routing::test_daily_cap_stops_the_failover`,
  `tests/test_proxy_failover.py::Routing::test_errors_open_the_circuit_and_the_same_request_is_served_by_the_fallback`.

## Panel

- The Workbench panel reads the same status: `/api/proxy` (`panel/collectors/proxy.py` — `fetch_status` on the configured
  `listen`, 15 s cache; not running gives `running: false` with `enabled`/`listen`; no key ever). The «Расходы» page
  shows a «Прокси-failover» block (per-account state, failures, fallback spend today of the cap, pause); the «Внимание»
  window shows a section only for troubles (circuit open or probe due, paused, key missing, not running while enabled).
  `Test: panel/tests/test_proxy.py::Collector::test_a_running_proxy_status_passes_through_with_running_true`,
  `panel/tests/test_proxy.py::Collector::test_not_running_keeps_enabled_and_listen_of_the_config`,
  `panel/tests/test_proxy.py::Route::test_proxy_route_answers_the_status`,
  `panel/tests/test_web_static.py::Static::test_the_proxy_block_is_in_spend_and_its_troubles_in_attention`.

## Limits

- Context window: Claude Code holds the primary's window (e.g. 1 000 000 for go); the fallback model may have a
  smaller one — a too-large request gets the fallback's 400 and the client sees it. A window override per proxied
  provider is a separate decision.
- A stream cut mid-way is not replayed; the client retries the request itself, and the next request follows the
  current circuit state.
