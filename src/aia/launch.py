"""One builder of the `claude` launch. Every place that starts or restarts a session asks it for the arguments instead
of assembling them: a second `--settings` REPLACES the first, so the layers must be merged into ONE.

Layers, later = more specific = wins:  provider profile  ->  role tiers row (thresholds, 5th value = window)  ->
recipe (`requested_window`)  ->  explicit flags (`extra_args`).

The provider profile (`~/.claude/providers/<provider>.json`) may carry a hand-written block
`"aia": {"max_context": {"<model>": tokens}}`: a hard ceiling of the model's window. The builder strips the block before
the profile goes into `--settings`; a requested window above the ceiling is clamped (a warning says so). Checks are static:
no network, no probe call. Pure functions; the only I/O is reading the profile (`tiers.provider_settings`)."""

from __future__ import annotations

import json
import os
from typing import List, Optional, Sequence

from . import providers, tiers

BYPASS = "--dangerously-skip-permissions"
WINDOW = "CLAUDE_CODE_MAX_CONTEXT_TOKENS"


class Launch:
    def __init__(self):
        self.settings = ""
        self.args: List[str] = []
        self.layers: List[dict] = []
        self.warnings: List[str] = []
        self.errors: List[str] = []

    def layer(self, key: str, value, layer: str) -> None:
        self.layers.append({"key": key, "value": str(value), "layer": layer})


def _int(v) -> Optional[int]:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def ceiling(profile: dict, model: str) -> Optional[int]:
    block = profile.get("aia")
    table = block.get("max_context") if isinstance(block, dict) else None
    return _int(table.get(model)) if isinstance(table, dict) and model else None


def strip(profile: dict) -> dict:
    return {k: v for k, v in profile.items() if k != "aia"}


def _provider_program(cfg: dict, program: str) -> bool:
    base = os.path.basename(program or "")
    return base.startswith("claude-") and base != "claude-"


def _without_settings(args: Sequence[str]) -> tuple:
    out, dropped, i = [], False, 0
    args = list(args)
    while i < len(args):
        a = args[i]
        if a == "--settings":
            i += 2
            dropped = True
        elif a.startswith("--settings="):
            i += 1
            dropped = True
        else:
            out.append(a)
            i += 1
    return out, dropped


def build(cfg: dict, name: str, program: str, *, requested_window: Optional[int] = None,
          extra_args: Sequence[str] = (), bypass: Optional[bool] = None) -> Launch:
    """`bypass`: True — the session needs `--dangerously-skip-permissions` (added once, unless the launcher's wrapper adds
    it: `restart.wrapper_adds`, plain `claude` only); False — it must run without; a provider launcher that does not add it itself is then an
    error; None — not decided here (the flag stays as `extra_args` has it)."""
    b = Launch()
    base = os.path.basename(program or "") or "claude"
    profile = tiers.provider_settings(program)
    provider = _provider_program(cfg, program)
    listed = base in set(providers.table(cfg).values())
    if provider and listed and not profile:
        b.errors.append("%s: no provider profile (~/.claude/providers/%s.json) — the launcher would start without its "
                        "address and model" % (base, base[len("claude-"):]))
    if provider:
        b.layer("provider", base, "provider")
    env_over: dict = {}
    model = str(profile.get("model") or (profile.get("env") or {}).get("ANTHROPIC_MODEL") or "")
    if model:
        b.layer("model", model, "provider")
    # thresholds: percentages of the applied window
    t = tiers.get(cfg, name)
    if t:
        env_over["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] = str(t[2])
        env_over[tiers.ENV] = "%d %d %d" % t
        b.layer("thresholds", "%d %d %d" % t, "tiers")
    # window: request (recipe) > tiers row > the model's ceiling > the profile's own
    ceil = ceiling(profile, model)
    own = _int((profile.get("env") or {}).get(WINDOW))
    window, layer = None, ""
    if requested_window and _int(requested_window):
        window, layer = int(requested_window), "recipe"
    elif tiers.window(cfg, name):
        window, layer = tiers.window(cfg, name), "tiers"
    elif ceil:
        window, layer = ceil, "provider"
    elif own:
        window, layer = own, "provider"
    if window and ceil and window > ceil:
        b.warnings.append("window %d requested, %d applied: ceiling of %s" % (window, ceil, model))
        window = ceil
    if profile and model and not ceil:
        b.warnings.append("the profile's model %s has no known ceiling (aia.max_context) — the window is not checked"
                          % model)
    if window:
        b.layer("window", window, layer)
        if window != own:
            env_over[WINDOW] = str(window)
    if env_over:  # nothing to add -> no --settings: a provider launcher passes its own profile
        data = strip(profile)
        data["env"] = dict(data.get("env") or {}, **env_over)
        b.settings = json.dumps(data, separators=(",", ":"))
    extra, dropped = _without_settings(extra_args) if b.settings else (list(extra_args), False)
    if dropped:
        b.warnings.append("a second --settings in the arguments was dropped: it would replace the merged one")
    if b.settings:
        b.args += ["--settings", b.settings]
    # the shell's `claude` wrapper stands for plain `claude` only: another launcher does not add the flag (restart.py)
    adds = base == "claude" and BYPASS in set((cfg.get("restart") or {}).get("wrapper_adds") or [])
    covered = BYPASS in extra or adds
    if BYPASS in extra:
        b.layer("bypass", "on", "flag")
    elif bypass and not covered:
        b.args.append(BYPASS)  # before the caller's arguments: the last of them may be a prompt
        b.layer("bypass", "on", "flag")
    elif bypass:
        b.layer("bypass", "by the launcher's wrapper", "provider")
    b.args += extra
    if bypass is False and provider and not covered:
        b.errors.append("%s: a provider launcher needs %s and nothing adds it (restart.wrapper_adds is the place to say "
                        "its wrapper does)" % (base, BYPASS))
    return b
