"""aia.limits — the subscription list: aliases of config `providers`, their families and options."""

from __future__ import annotations

import os
from .. import providers
from .base import _limits_cfg, _opts


def _so(cfg: dict, sub: dict, family: str) -> dict:
    """Adapter options: legacy `limits.<family>` (or `limits.jev`) overridden by the entry's own options."""
    base = dict(_opts(cfg, family))
    extra = sub.get("options")
    if isinstance(extra, dict):
        base.update(extra)
    return base


def subscriptions(cfg: dict) -> list:
    """One entry per subscription.

    With `limits.providers` (a map alias -> {"source": <adapter>, ...options}, or an alias -> source string) the map is
    the whole list: the person says which providers are shown and by which source their limits are read; each entry
    also carries the source's own options (url, cmd, dir, journal, price_usd_per_1m, launcher) and may name the
    provider config object (`provider`, when several subscriptions share one source, e.g. minimax and minimax-b each
    with its own key). Without it the list is the aliases of `providers` with the family taken from the
    launcher/preset/family, plus the jev source when `limits.jev.journal` is set (jev is not a session launcher: an
    external orchestrator calls it)."""
    table = providers.table(cfg)
    out = []
    explicit = _limits_cfg(cfg).get("providers")
    if isinstance(explicit, dict) and explicit:
        for alias, ent in explicit.items():
            if not isinstance(alias, str) or not alias.strip():
                continue
            if isinstance(ent, str):
                ent = {"source": ent}
            if not isinstance(ent, dict):
                continue
            source = str(ent.get("source") or ent.get("family") or alias)
            fam = str(ent.get("family") or source)
            launcher = str(table.get(alias) or ent.get("launcher") or "")
            prov = ent.get("provider")
            if not isinstance(prov, str) or not prov:
                prov = alias if alias != source and providers.provider_object(cfg, alias) else source
            out.append({"alias": alias, "family": fam, "provider": prov, "launcher": launcher,
                        "options": {k: v for k, v in ent.items() if k not in ("family", "launcher", "source", "provider")}})
        out.sort(key=lambda s: s["alias"])
        return out
    for alias in table:
        launcher = str(table[alias] or "")
        base = os.path.basename(launcher)
        if base.startswith("claude-") and base != "claude-":
            provider = base[len("claude-"):]
        else:
            provider = base or str(alias)
        fam = providers.family_of(cfg, launcher or str(alias))
        out.append({"alias": str(alias), "family": str(fam), "provider": str(provider), "launcher": launcher})
    if _opts(cfg, "jev").get("journal") and not any(s["family"] == "jev" for s in out):
        out.append({"alias": "jev", "family": "jev", "provider": "jev", "launcher": ""})
    out.sort(key=lambda s: s["alias"])
    return out
