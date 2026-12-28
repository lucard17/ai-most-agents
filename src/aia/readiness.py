"""Readiness of a role's launch: can its recipe start at all right now.

Checked read-only, without starting anything and without printing a key:
  launcher  a config provider (`claude-<alias>` whose alias is a value of config `providers`) or a program on PATH;
  provider  the provider has a key (folder key, env, key_file) or is an OAuth subscription;
  model     the session's `model` setting belongs to the provider (a Claude alias opus/sonnet/haiku is always fine —
            a provider wrapper maps it to its own model);
  window    the session's `window` setting does not exceed the provider's window ceiling.

`problems(cfg, name)` returns lines starting `error: ` or `warning: `. `pass_once(cfg)` checks every Claude role of the
wake list and writes `{data}/readiness.json` (`{"at": epoch, "roles": {name: [line, ...]}}`) — the panel's Attention
reads it; `aia dispatch once` runs it as the `ready` step.

Test: tests/test_readiness.py.
"""
from __future__ import annotations

import json
import os
import shutil
import time
from typing import List, Optional

from . import config, providers, recipe, state, wakelist

CLAUDE_ALIASES = ("opus", "sonnet", "haiku", "fable")


def _provider_of(cfg: dict, launcher: str):
    """The provider alias whose program is `launcher` (config `providers` value), or ""."""
    alias = providers.alias_of(cfg, launcher)
    return "" if alias == "claude" else alias


def _model_ok(model: str, alias: str, cfg: dict, default_model: str) -> bool:
    base = model.split("[")[0].strip()
    if base in CLAUDE_ALIASES:
        return True
    known = providers.models(cfg).get(alias) or []
    return base == default_model or base in known


def problems(cfg: dict, name: str, env: Optional[dict] = None) -> List[str]:
    """What stops (`error: `) or misleads (`warning: `) the launch of `name` from its recipe; [] when it is ready or
    has no recipe. Never reads or prints a key value."""
    rec = recipe.read(name)
    if not rec:
        return []
    out: List[str] = []
    launcher = str(rec.get("launcher") or "").strip()
    prov = str(rec.get("provider") or "").strip()
    if not launcher or launcher == "claude":
        if prov and providers.resolve(cfg, prov) is None:
            out.append("error: provider %s is not in config providers — the role cannot start (move it: aia session move %s <provider>)"
                       % (prov, name))
        return out
    runnable = os.path.exists(launcher) if os.sep in launcher else bool(shutil.which(launcher))
    alias = prov if prov and providers.resolve(cfg, prov) is not None else _provider_of(cfg, launcher)
    if not alias:
        pn = prov or providers.provider_name_of(launcher)      # claude-<name> whose name is not a provider in the config any more
        if pn:
            out.append("error: provider %s is not in config providers — launcher %s has no provider, the role cannot start"
                       % (pn, launcher))
        elif not runnable:
            out.append("error: launcher %s is not on PATH — the role cannot start" % launcher)
        return out
    if not runnable:
        out.append("error: launcher %s is not on PATH — the role cannot start" % launcher)
    if not providers.provider_object(cfg, alias):
        return out      # a hand-written wrapper (not config-driven): its key and model are its own business
    from . import provider_spec
    try:
        sp = provider_spec.spec(cfg, alias, str(rec.get("agent") or ""), env)
    except Exception as e:  # a broken provider object must not hide the other checks
        out.append("error: provider %s cannot be resolved: %s" % (alias, type(e).__name__))
        return out
    if not sp.get("oauth") and not sp.get("key_source"):
        out.append("error: provider %s has no key (folder key, env or key_file) — set it or move the role" % alias)
    st = rec.get("settings") or {}
    model = str(st.get("model") or "")
    if model and not _model_ok(model, alias, cfg, str(sp.get("model") or "")):
        known = ", ".join(providers.models(cfg).get(alias) or []) or "?"
        out.append("warning: model %s is not one of provider %s models (%s)" % (model, alias, known))
    win, pwin = st.get("window"), sp.get("window")
    try:
        if win and pwin and int(win) > int(pwin):
            out.append("warning: window %s is larger than provider %s ceiling %s" % (win, alias, pwin))
    except (TypeError, ValueError):
        pass
    return out


def report_path() -> str:
    return os.path.join(state.data_dir(), "readiness.json")


def pass_once(cfg: Optional[dict] = None, dry: bool = False) -> dict:
    """Check every Claude role of the wake list; roles with problems go to readiness.json (unless dry) and to stdout.
    -> {"count": roles with problems}."""
    cfg = config.load() if cfg is None else cfg
    roles = {}
    entries = wakelist.by_name(cfg)
    for name in sorted(entries):
        if entries[name].harness != "claude":
            continue
        probs = problems(cfg, name)
        if probs:
            roles[name] = probs
            for p in probs:
                print("%s: %s" % (name, p))
    if not dry:
        path = report_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": int(time.time()), "roles": roles}, f, ensure_ascii=False)
        os.replace(tmp, path)
    return {"count": len(roles)}
