"""The effective context window, thresholds and ping settings of a session — each computed in ONE place, with a source
word, for the launch builder, the hooks, idle compaction, stats and every `show`.

Source words (the same everywhere): `session` (the session's own setting), `agent` (the agent manifest's `session` dict), `role` (the `context.tiers` row of its
name), `process` (the thresholds a process was started with — `AIA_CONTEXT_TIERS` of the environment), `config`
(`context.default_tiers`, `context.windows`, the `idle` section), `provider` (a gateway's table), `Claude Code default`
(nothing of ours is set).

Thresholds, the one order (the launch builder's layers, later = more specific = wins, read from the strongest down):
session settings -> agent manifest -> role row -> the process's own environment -> config `context.default_tiers` -> none. The builder
itself asks without the last two (`fallback=False`): it only emits what the session or the role set.
Window: `claude.session_window` (its order is in docs/session-settings.md); here is its public entry.
Test: tests/test_effective.py"""

from __future__ import annotations

import os
from typing import Optional, Tuple

from . import claude, config, recipe, session_settings, tiers as tiers_mod

NONE_WORD = "Claude Code default"


def restart_note(name: str) -> str:
    """The sentence after a change of `window` or `tiers` of a Claude session: the hooks (budget, idle, stats) use the new
    value at once, Claude Code itself reads both when its process starts."""
    return ("The hooks use it now; it takes effect in Claude Code after a restart: aia restart run %s" % (name or "<name>"))


def window(cfg: dict, sid: str, pid: Optional[int] = None, tokens: int = 0, model: str = "",
           own_env: bool = False) -> Tuple[int, str]:
    """(window, source) of a Claude session — see `claude.session_window`."""
    return claude.session_window(cfg, sid, pid, tokens, model, own_env=own_env)


def _settings_of(name: str, sid: str, harness: str) -> dict:
    if harness == "codex":
        return session_settings.codex_of(name)
    if harness == "opencode":
        return session_settings.opencode_of(name)
    return session_settings.by_sid(sid) if sid else session_settings.of(name)


def _who(who: str) -> Tuple[str, str]:
    """(name, sid) from either one: a session id finds its recipe's name."""
    if claude.UUID.match(who or ""):
        return str((recipe.find_by_sid(who) or {}).get("name") or ""), who
    return who or "", ""


def _env_tiers() -> Optional[list]:
    try:
        a, r, c = (int(x) for x in os.environ.get(tiers_mod.ENV, "").split())
        return [a, r, c]
    except ValueError:
        return None


def tiers(cfg: dict, who: str = "", settings: Optional[dict] = None, harness: str = "claude",
          fallback: bool = True, env: bool = True) -> Tuple[Optional[list], str]:
    """([advice, require, autocompact] in % of the window, source) of a session (`who` — its name or its id); None and
    `NONE_WORD` when nothing sets them. `fallback=False` — only the session and the role (what a launch sets); `env=False` —
    without the calling process's own environment (a show from another process). `settings` — the session settings when the caller already has them. The
    autocompact value is 0 for a two-value `default_tiers` (no autocompact tier)."""
    name, sid = _who(who)
    st = settings if settings is not None else _settings_of(name, sid, harness)
    t = session_settings.tiers_in(st)
    if t:
        return list(t), "session"
    t = session_settings.tiers_in(session_settings.agent_layer(name, cfg)[0]) if name else None
    if t:
        return list(t), "agent"
    t = tiers_mod.get(cfg, name) if name else None
    if t:
        return list(t), "role"
    if fallback:
        t = _env_tiers() if env else None
        if t:
            return t, "process"
        d = (cfg.get("context") or {}).get("default_tiers")
        try:
            if isinstance(d, (list, tuple)) and len(d) >= 2:
                return [int(d[0]), int(d[1]), int(d[2]) if len(d) > 2 else 0], "config"
        except (TypeError, ValueError):
            pass
    return None, NONE_WORD


def describe_tiers(cfg: dict, who: str = "", harness: str = "claude") -> str:
    """The one show line: `20/35/50 % (role)`, or the default."""
    t, src = tiers(cfg, who, harness=harness)
    if not t:
        return NONE_WORD
    return "/".join(str(x) for x in (t if t[2] else t[:2])) + " %% (%s)" % src


def idle_config(cfg: dict) -> dict:
    """The `idle` section over its DEFAULTS — the one place the ping defaults live."""
    return dict(config.DEFAULTS["idle"], **(cfg.get("idle") or {}))


def ping(cfg: dict, name: str, harness: str = "claude") -> dict:
    """The idle-compaction settings of a session with their defaults, from ONE place (config DEFAULTS `idle`):
    {"pct", "tokens" (int, or None — then `tokens_pct` % of the window), "tokens_pct", "lead", "growth", "period",
    "sources": {key: "session"|"config"|"default"}}."""
    ic = idle_config(cfg)
    own = session_settings.ping_in(_settings_of(name, "", harness))
    ag = session_settings.ping_in(session_settings.agent_layer(name, cfg)[0])
    out = {"sources": {}, "action": own.get("action", ag.get("action"))}  # action: the session's, the agent's, None — the compact.action default
    for k, ckey in (("pct", "pct"), ("tokens", "compact_tokens"), ("lead", "lead"), ("growth", "min_growth"),
                    ("period", None)):
        if k in own:
            out[k], out["sources"][k] = own[k], "session"
        elif k in ag:
            out[k], out["sources"][k] = ag[k], "agent"
        else:
            out[k] = ic.get(ckey) if ckey else 0
            out["sources"][k] = "config" if ckey else "default"
    try:
        out["tokens_pct"] = int(ic.get("compact_pct", 50))
    except (TypeError, ValueError):
        out["tokens_pct"] = 50
    return out
