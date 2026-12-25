"""aia limits [--json] [--refresh] — subscription limits of the providers in one place (limits spec).

A subscription is an alias of config `providers` (alias -> launcher); a second subscription of one family is another
alias whose config object has `"preset": "<family>"` (e.g. minimax-b) or `"family": "<family>"`. The family chooses the
adapter:

  claude    the status line's snapshot: $XDG_RUNTIME_DIR/claude-usage.json (plain claude) or
            claude-usage-<launcher>.json (a session whose launcher is not plain claude); written by the status line
            when Claude Code reports `rate_limits`
  minimax   GET /v1/token_plan/remains (key of the provider object, as bin/claude-compat finds it): interval, week
  deepseek  GET /user/balance (key as the deepseek config finds it): USD balance
  go        GET /inference/go/v1/usage (key: apiKeyHelper of the provider profile): rolling, weekly, monthly
  kodik     GET /v1/me (key: apiKeyHelper of the provider profile): org.credit_balance, RUB
  codex     the newest Codex rollout of the mapped roles (~/.codex/sessions, codex.sessions_map): the account's
            rate limits from its last `event_msg/token_count` (primary/secondary: used_percent, window_minutes,
            resets_at); windows 5h (300 min), week (10080), month (43200), otherwise <N>m
  tesla     `tesla-slot status`: slots busy/free and the server line (no quota)
  local     GET <limits.local.url>: running or not (no quota)
  jev       events of the journal (limits.jev.journal, limits.jev.price_usd_per_1m): spend today / month; no quota API

A row: alias, family, launcher, source, status (ok | error | unknown), error, at (when the source observed, unix),
fetched_at, windows [{key: "5h" | "week" | "month", used_percent, resets_at}], balances [{currency, amount}], notes;
optional spend, capacity, stale, anchor (the one anchor date of the subscription, `limits.providers.<alias>.anchor`;
every count goes from it). A key goes only into a request header: never into a row, an error text or a log.

`aia limits` serves a result younger than limits.max_age seconds from {data}/limits-cache.json (--refresh polls again)
and appends one compact line per subscription to {data}/limits-history.jsonl (w: window percents, wr: their reset
times when known; lines older than limits.history_days are dropped when the file grows past HISTORY_MAX_BYTES).
`aia limits correlate [--days N] [--json]` joins consecutive snapshots with the subscription's tokens and priced money
from the usage database: tokens and USD per 1% of each window. Sources are configurable: limits.<family>.url (go,
kodik, minimax, deepseek, local), limits.claude.dir, limits.tesla.cmd, limits.jev.journal / price_usd_per_1m.
`limits.disabled` is a list of aliases and families left out of every report.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request

from .. import codex, config, deepseek, deliver, locks, providers, state
from . import http
from .base import (  # noqa: F401
    _aia_root,
    _fail,
    _iso_float,
    _iso_ts,
    _limits_cfg,
    _ms_reset,
    _num,
    _ok,
    _opts,
    _used_from_remaining,
)
from .subs import (  # noqa: F401
    _so,
    subscriptions,
)
from .http import (  # noqa: F401
    RETRY_ATTEMPTS,
    RETRY_PAUSE,
    TIMEOUT,
    UA,
    _get_json,
)
from .keys import (  # noqa: F401
    _config_key,
    _profile_key,
)
from .adapters import (  # noqa: F401
    ADAPTERS,
    CLAUDE_STALE,
    DEEPSEEK_URL,
    GO_URL,
    GO_WINDOWS,
    KODIK_URL,
    MINIMAX_URL,
    TESLA_CMD,
    _claude,
    _codex,
    _deepseek,
    _go,
    _jev,
    _kodik,
    _local,
    _minimax,
    _tesla,
)
from .store import (  # noqa: F401
    ALERT_AFTER,
    CACHE_NAME,
    HISTORY_COMPACT_BYTES,
    HISTORY_FULL_HOURS,
    HISTORY_MAX_BYTES,
    HISTORY_NAME,
    _anchor_ts,
    _append_history,
    _compact_history,
    _cost_month,
    _hist_line,
    _history_status,
    _read_cache,
    _trim_history,
    _write_cache,
    alert_after,
    anchors,
    cache_path,
    costs,
    history_days,
    history_path,
    max_age,
)
from .track import (  # noqa: F401
    _track_state,
)
from .notify import (  # noqa: F401
    NOTIFY_NAME,
    RESET_JITTER,
    _notify_alerts,
    _read_notify,
    _write_notify,
    notify_cooldown,
    notify_path,
    notify_pcts,
    notify_reset,
    notify_role,
)
from .poll import (  # noqa: F401
    COLLECT_WAIT,
    _finish,
    _poll,
    collect,
)
from .correlation import (  # noqa: F401
    PER_PER_MONTH,
    _history_rows,
    _pearson,
    correlate,
)
from .render import (  # noqa: F401
    _correlate_text,
    _fmt_spend,
    _fmt_ts,
    _money,
    _pct,
    text,
)
from .cli import (  # noqa: F401
    _correlate_main,
    main,
)
