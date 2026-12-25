"""aia usage update|rebuild|report — how much the sessions spend and how often they wake up (usage spec).

Reads Claude Code transcripts (`<projects>/*/*.jsonl`, sub-agents in `<projects>/*/<session>/subagents/*.jsonl`) into a
SQLite file in the plugin's data dir, incrementally: every file keeps a byte offset and a hash of its head, so the next
`update` reads only appended bytes. Only metadata is kept — ids, timestamps, token counts, the session's name and what
woke it; never message text, never a transcript path in any output.

  aia usage update                 read what is new (transcripts and, when configured, the mcode usage journal)
  aia usage rebuild                drop the database and read everything again
  aia usage report [--days N] [--tz ZONE] [--top N] [--json]
  aia usage providers [--days N] [--json]   spend by provider (subscription alias) and by family
  aia usage provider <alias> [--days N] [--json] [--all]   one subscription: models, days, peak / off-peak money
  aia usage compare [--days N] [--json] [--all]   priced models (DeepSeek) by subscription, peak / off-peak money
                                                   (`--all`: the whole period; by default a subscription's anchor date cuts it)
"""

from __future__ import annotations

# Every public and private name of the old module stays reachable here; the submodules look the names that tests patch
# (BUSY_TIMEOUT, COMMIT_EVERY, scan, usage_of, _head_hash, update) up on this package, so patching them here still hits.
from .db import (SCHEMA_VERSION,
    OLD_VERSIONS,
    BUSY_TIMEOUT,
    SCHEMA,
    db_path,
    Busy,
    lock_path,
    locked,
    safe_error,
    connect,
    _migrate,
    _stale_schema,
    db_state)
from .common import (WAKE,
    HOUR,
    SIX_HOURS,
    DAY,
    UNNAMED,
    PERIODS,
    COLD_KINDS,
    _pos,
    _ts,
    _msg,
    _num,
    _int,
    parse_tz,
    tz_label)
from .pricing import (WEIGHTS,
    WEIGHT_KEYS,
    window_days,
    weights,
    Pricing,
    weighted)
from .claude_scan import (SYNTHETIC_MODEL,
    classify,
    usage_of,
    _head_hash,
    _complete_lines,
    _tools,
    _compact,
    _starts_at_boundary,
    scan)
from .attribution import (UNKNOWN_PROVIDER,
    MCODE_PREFIX,
    DEFAULT_MCODE_PROVIDER,
    CODEX_PREFIX,
    DEFAULT_CODEX_PROVIDER,
    OPENCODE_PREFIX,
    DEFAULT_OPENCODE_PROVIDER,
    _recipes,
    _subscription_map,
    _launcher_sub,
    _provider_of,
    _dir_subs,
    _dir_sub,
    model_providers,
    model_provider,
    FAMILY_PREFIX,
    alias_family,
    _alias_family,
    map_family,
    _map_sub,
    _resolve_providers,
    repair_families)
from .ingest import (_codex_sub,
    _read_codex,
    _mcode_sub,
    _read_mcode,
    _opencode_sub,
    _read_opencode)
from .update import (COMMIT_EVERY,
    update,
    _update)
from .views import (cold_kind,
    _new_role,
    _new_prov,
    WINDOW_SECS,
    _window_secs,
    limit_shares,
    compute,
    PAGE_SIZE,
    BUCKET,
    CTX_SESSIONS,
    CTX_POINTS,
    TOP,
    CTX,
    SUMS,
    _of_role,
    _at,
    _cause_label,
    _toks,
    _eq,
    _by_key,
    cost_between,
    TOP_MODELS,
    OTHER,
    model_breakdown,
    models_view,
    providers_view,
    _blank_split,
    _add_split,
    _pub_split,
    provider_view,
    compare_view,
    role_view)
from .render import (_tz_from_config,
    _fmt_dur,
    _text,
    _providers_text,
    _provider_text,
    _compare_text)
from .cli import (main)
