"""Provider aliases (`--provider go`) -> launcher programs, and the identities (account wrappers).

Config (`providers`, `protected_launcher_prefixes`, `identities`) — nothing personal is built in beyond the generic defaults:
  providers                   {alias: launcher}; merged over the defaults below (a launcher `claude` = plain claude)
  protected_launcher_prefixes executables on PATH whose name starts with one of these are identities: wrappers that
                              carry an account (git/GitLab account of a bot) and run the provider program named by
                              `AIA_INNER`; an old recipe whose `launcher` starts with one is read as `identity`
  identities                  more identity wrapper names (optional)
An identity and a provider are independent: changing the provider keeps the identity.
"""

from __future__ import annotations

import io
from contextlib import redirect_stdout
import os
from typing import Callable, List, Optional

from . import cli_recipe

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
    if is_identity(cfg, launcher):
        say("provider %r is the identity wrapper %s (it carries an account): choose it as the identity, not as a provider"
            % (alias, os.path.basename(launcher)))
        return 1
    if dry:
        say("(dry) would record launcher %s in the recipe of %s" % (launcher, name))
        return 0
    with redirect_stdout(io.StringIO()):
        rc = cli_recipe.main(["set", name, "launcher", launcher])
    if rc == 0:
        say("recipe %s: launcher = %s" % (name, launcher))
    return rc


def prefixes(cfg: dict) -> list:
    return [p for p in (cfg.get("protected_launcher_prefixes", DEFAULT_PROTECTED) or []) if isinstance(p, str) and p]


def is_identity(cfg: dict, program: str) -> bool:
    """A program name that is an identity wrapper: starts with a protected prefix, or is in the config list `identities`.
    Names only; nothing is read from the program."""
    base = os.path.basename(program or "")
    if not base:
        return False
    return any(base.startswith(p) for p in prefixes(cfg)) or base in {
        os.path.basename(x) for x in (cfg.get("identities") or []) if isinstance(x, str) and x}


def identities(cfg: dict) -> List[str]:
    """Sorted names of the identity wrappers: executables on PATH whose name starts with a protected prefix, plus the
    config list `identities`. Names only — a wrapper's contents are never read."""
    found = {os.path.basename(x) for x in (cfg.get("identities") or []) if isinstance(x, str) and x}
    pre = prefixes(cfg)
    if pre:
        for d in (os.environ.get("PATH") or "").split(os.pathsep):
            try:
                names = os.listdir(d or ".")
            except OSError:
                continue
            for n in names:
                if any(n.startswith(p) for p in pre) and os.path.isfile(os.path.join(d or ".", n)) \
                        and os.access(os.path.join(d or ".", n), os.X_OK):
                    found.add(n)
    return sorted(found)


def models(cfg: dict) -> dict:
    """{alias: [model, ...]} from the provider profiles: `model`, `ANTHROPIC_DEFAULT_*_MODEL` and the keys of the
    `aia.max_context` ceiling table; a config-driven launcher without a profile (`claude-minimax`) names its models in
    the config object of the provider (`"minimax": {"models": [...], "model": ...}`). A missing or unreadable profile —
    no models for it, no exception; names only, never a secret."""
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
            if not found and launcher != "claude":
                preset = os.path.basename(str(launcher))
                preset = preset[len("claude-"):] if preset.startswith("claude-") else ""
                sec = cfg.get(preset) if preset and isinstance(cfg.get(preset), dict) else {}
                for v in sec.get("models") or []:
                    add(v)
                add(sec.get("model"))
            if launcher == "claude":  # plain Claude Code: its model aliases, then whatever a profile names
                found = [m for m in PLAIN_MODELS if m not in found] + found
            if found:
                out[alias] = found
        except Exception:
            continue
    return out
