"""Provider aliases (`--provider go`) -> launcher programs, and the guard that keeps a bot's own wrapper.

Config (`providers`, `protected_launcher_prefixes`) — nothing personal is built in beyond the generic defaults:
  providers                   {alias: launcher}; merged over the defaults below (a launcher `claude` = plain claude)
  protected_launcher_prefixes a recipe whose launcher starts with one of these refuses a provider change: that wrapper
                              carries an identity (git/GitLab account of a bot), another provider would drop it
"""

from __future__ import annotations

import io
from contextlib import redirect_stdout
from typing import Callable, Optional

from . import cli_recipe, recipe

DEFAULT_PROVIDERS = {"claude": "claude"}
DEFAULT_PROTECTED: list = []
PLAIN_MODELS = ("opus", "sonnet", "haiku")  # the model aliases plain `claude` takes with no profile


def table(cfg: dict) -> dict:
    return dict(cfg.get("providers") or DEFAULT_PROVIDERS)


def resolve(cfg: dict, alias: str) -> Optional[str]:
    return table(cfg).get(alias)


def unknown(cfg: dict, alias: str) -> str:
    return "provider %r is unknown; known: %s" % (alias, " ".join(table(cfg)))


def apply(cfg: dict, name: str, alias: str, dry: bool, say: Callable[[str], None]) -> int:
    """Record the provider in the recipe of `name` as the person's word; dry — only say it. -> 0 (go on) or an error code."""
    launcher = resolve(cfg, alias)
    if launcher is None:
        say(unknown(cfg, alias))
        return 2
    rec = recipe.read(name) or {}
    cur = rec.get("launcher") or ""
    prefixes = cfg.get("protected_launcher_prefixes", DEFAULT_PROTECTED) or []
    if any(cur.startswith(p) for p in prefixes):
        say("%s runs through the identity wrapper %s (it sets the bot's git/GitLab account): the provider is not "
            "changed this way. Ask the owner if another one is needed." % (name, cur))
        return 1
    if dry:
        say("(dry) would record launcher %s in the recipe of %s" % (launcher, name))
        return 0
    with redirect_stdout(io.StringIO()):
        rc = cli_recipe.main(["set", name, "launcher", launcher])
    if rc == 0:
        say("recipe %s: launcher = %s" % (name, launcher))
    return rc


def models(cfg: dict) -> dict:
    """{alias: [model, ...]} from the provider profiles: `model`, `ANTHROPIC_DEFAULT_*_MODEL` and the keys of the
    `aia.max_context` ceiling table. A missing or unreadable profile — no models for it, no exception; names only,
    never a secret."""
    from . import launch, tiers
    out = {}
    for alias in table(cfg):
        try:
            launcher = resolve(cfg, alias)
            if not launcher:
                continue
            profile = tiers.provider_settings(launcher)
            found: list = []

            def add(v):
                if isinstance(v, str) and v and v not in found:
                    found.append(v)

            add(profile.get("model"))
            env = profile.get("env") if isinstance(profile.get("env"), dict) else {}
            for k in ("ANTHROPIC_DEFAULT_OPUS_MODEL", "ANTHROPIC_DEFAULT_SONNET_MODEL", "ANTHROPIC_DEFAULT_HAIKU_MODEL"):
                add(env.get(k))
            ceilings = launch.aia_of(launcher, profile).get("max_context")
            if isinstance(ceilings, dict):
                for k in ceilings:
                    add(k)
            if launcher == "claude":  # plain Claude Code: its model aliases, then whatever a profile names
                found = [m for m in PLAIN_MODELS if m not in found] + found
            if found:
                out[alias] = found
        except Exception:
            continue
    return out
