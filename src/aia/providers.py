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
import shlex
import shutil
from typing import Callable, List, Optional

from . import cli_recipe

DEFAULT_PROVIDERS = {"claude": "claude"}
DEFAULT_PROTECTED: list = []
PLAIN_MODELS = ("opus", "sonnet", "haiku")  # the model aliases plain `claude` takes with no profile


def table(cfg: dict) -> dict:
    return dict(cfg.get("providers") or DEFAULT_PROVIDERS)


def resolve(cfg: dict, alias: str) -> Optional[str]:
    return table(cfg).get(alias)


def alias_of(cfg: dict, program: str) -> str:
    """The provider alias whose launcher is `program` (the same program or the same basename), "" when none does."""
    base = os.path.basename(program or "")
    if not base:
        return ""
    for alias, prog in table(cfg).items():
        if isinstance(prog, str) and prog and (prog == program or os.path.basename(prog) == base):
            return str(alias)
    return ""


def unknown(cfg: dict, alias: str) -> str:
    return "provider %r is unknown; known: %s" % (alias, " ".join(table(cfg)))


def apply(cfg: dict, name: str, alias: str, dry: bool, say: Callable[[str], None]) -> int:
    """Record the provider in the recipe of `name` as the person's word — the desired state; dry — only say it.
    -> 0 (go on) or an error code. The files do not move here: every start of the session reconciles them with the
    recipe (`session_move.reconcile`: transcript + sidecar to the provider's own config dir, trust, usage.db paths, a
    model of another family reset to the target's default). `dry` previews that work and its window warnings."""
    from . import session_move
    launcher = resolve(cfg, alias)
    if launcher is None:
        say(unknown(cfg, alias))
        return 2
    if is_identity(cfg, launcher):
        say("provider %r is the identity wrapper %s (it carries an account): choose it as the identity, not as a provider"
            % (alias, os.path.basename(launcher)))
        return 1
    if dry:
        session_move.reconcile(cfg, name, launcher, True, say)
        say("(dry) would record launcher %s in the recipe of %s" % (launcher, name))
        return 0
    with redirect_stdout(io.StringIO()):
        rc = cli_recipe.main(["set", name, "launcher", launcher])
    if rc:
        return rc
    say("recipe %s: launcher = %s (the files follow at the next start)" % (name, launcher))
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


def providers_root() -> str:
    """The providers folder: `$AIA_PROVIDERS_DIR`, else `$XDG_CONFIG_HOME/providers` (default `~/.config/providers`)."""
    env = os.environ.get("AIA_PROVIDERS_DIR")
    if env:
        return os.path.expanduser(env)
    xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(xdg, "providers")


def provider_folder(provider: str) -> str:
    """The folder of one provider account: `<providers root>/<provider>/` (key, proxy, tz, claude/)."""
    return os.path.join(providers_root(), provider)


def proxy_base(cfg: dict, provider: str) -> str:
    """The local failover proxy URL of `provider` (`http://<listen>/<provider>`) when config `proxy_failover` is
    enabled and lists it; '' otherwise (docs/proxy-failover.md)."""
    pf = cfg.get("proxy_failover") if isinstance(cfg.get("proxy_failover"), dict) else {}
    if not pf.get("enabled"):
        return ""
    names = pf.get("providers") if isinstance(pf.get("providers"), list) else []
    if provider not in names:
        return ""
    listen = str(pf.get("listen") or "127.0.0.1:8788")
    return "http://%s/%s" % (listen, provider)


def provider_value(provider: str, name: str) -> str:
    """One trimmed value of the provider folder's files (`key`, `proxy`, `tz`); "" when absent or empty."""
    try:
        with open(os.path.join(provider_folder(provider), name), encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def provider_name_of(program: str) -> str:
    """The provider name of a `claude-<provider>` launcher; "" for anything else (plain `claude`, an identity)."""
    base = os.path.basename(program or "")
    if base.startswith("claude-") and base != "claude-":
        return base[len("claude-"):]
    return ""


def family_of(cfg: dict, name: str) -> str:
    """The one rule of a provider's family: `name` is an alias, a provider or a launcher (`claude-go-b` → `go-b`).
    An explicit `limits.providers.<name>` entry names it (`family`, else `source`); else the provider object's
    `family`, else its `preset`; else the provider itself. Plain `claude`, an empty name and an identity wrapper
    (`claude-<protected prefix>…` or listed in `identities`, also by its stripped name) are `claude`."""
    base = os.path.basename(name or "") or "claude"
    prov = provider_name_of(base) or base
    if is_identity(cfg, base) or is_identity(cfg, "claude-" + prov):
        return "claude"          # an identity wrapper is plain Claude Code under another account
    lim = (cfg.get("limits") or {}).get("providers") if isinstance(cfg.get("limits"), dict) else None
    for key in (base, prov):
        ent = lim.get(key) if isinstance(lim, dict) else None
        if isinstance(ent, str) and ent:
            return ent
        if isinstance(ent, dict):
            v = ent.get("family") or ent.get("source")
            if isinstance(v, str) and v:
                return v
    obj = provider_object(cfg, prov)
    for k in ("family", "preset"):
        v = obj.get(k)
        if isinstance(v, str) and v:
            return v
    return prov


def claude_dir_for(cfg: dict, program: str) -> str:
    """The provider's own CLAUDE_CONFIG_DIR for the launcher `claude-<provider>`: its provider folder's `claude/` when
    it exists, else the object's `claude_dir` field; "" — the main `~/.claude`."""
    provider = provider_name_of(program)
    if not provider:
        return ""
    d = os.path.join(provider_folder(provider), "claude")
    if os.path.isdir(d):
        return d
    sec = provider_object(cfg, provider)
    cd = sec.get("claude_dir")
    if isinstance(cd, str) and cd:
        return os.path.expanduser(cd)
    return ""


def claude_dirs(cfg: Optional[dict] = None) -> List[str]:
    """Every Claude Code config dir in use: the main `~/.claude` first, then the providers' own dirs (an existing
    `~/.config/providers/<provider>/claude` folder and any `claude_dir` in the config objects), without duplicates.
    `$AIA_CLAUDE_CONFIG_DIRS` (os.pathsep) replaces the list (tests, isolation)."""
    env = os.environ.get("AIA_CLAUDE_CONFIG_DIRS")
    if env:
        out: List[str] = []
        for p in env.split(os.pathsep):
            p = os.path.expanduser(p)
            if p and p not in out:
                out.append(p)
        return out
    if cfg is None:
        from . import config
        cfg = config.load()
    out = [os.path.expanduser("~/.claude")]

    def add(d):
        if isinstance(d, str) and d:
            d = os.path.expanduser(d)
            if d not in out:
                out.append(d)

    root = providers_root()
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for n in names:
        d = os.path.join(root, n, "claude")
        if os.path.isdir(d):
            add(d)
    for program in table(cfg).values():
        if isinstance(program, str) and provider_name_of(program):
            d = os.path.join(provider_folder(provider_name_of(program)), "claude")
            if os.path.isdir(d):
                add(d)
    for v in cfg.values():
        if isinstance(v, dict) and isinstance(v.get("claude_dir"), str):
            add(v["claude_dir"])
    return out


def provider_object(cfg: dict, name: str) -> dict:
    """The config object of a config-driven launcher: `claude-<provider>` reads the object named `<provider>`; an
    object with `"preset": "<family>"` inherits the family's object first ("minimax-b" ← "minimax"). {} when absent."""
    raw = cfg.get(name) if isinstance(cfg.get(name), dict) else {}
    fam = raw.get("preset") if isinstance(raw.get("preset"), str) and raw.get("preset") else name
    out = {}
    if fam != name and isinstance(cfg.get(fam), dict):
        out.update(cfg[fam])
    out.update(raw)
    return out


def compat_profile(cfg: dict, provider: str, role: str = "") -> dict:
    """The settings of a config-driven launcher (`claude-<provider>` → bin/claude-compat) made from its config object:
    the gateway env (address, default models, window), the default model, the ceilings (`aia.max_context` from `window`,
    per the object's `models`), and an `apiKeyHelper` that prints the key (`<launcher> --aia-key`) — the key itself is
    never in the settings. With it the builder merges a provider layer into the one `--settings`, so a background
    session (`claude --bg`: its spare process inherits the daemon's environment, not the wrapper's) gets the gateway and
    the model too. An OAuth subscription (`"oauth": true` in the object) has no key and no base_url: the profile carries
    only the env (proxy, TZ, window, an optional model as `ANTHROPIC_MODEL`) and no apiKeyHelper/base_url, so the login
    of the provider's own claude/ dir is what authenticates. {} — no such object.
    Every value comes from `provider_spec.spec` (the one resolution, shared with bin/claude-compat): the family
    defaults, the `<PROVIDER>_*` environment and the role's own `agents.<role>.<provider>` object included."""
    from . import provider_spec
    sec = provider_object(cfg, provider)
    if not sec:
        return {}
    sp = provider_spec.spec(cfg, provider, role)
    oauth = bool(sp["oauth"])
    model = str(sp["model"])
    sub = str(sp["subagent_model"]) or model
    env = {"CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1"}
    if not oauth and sp["base_url"]:
        env["ANTHROPIC_BASE_URL"] = sp["base_url"]
    if model:
        if oauth:
            env["ANTHROPIC_MODEL"] = model
        else:
            env["ANTHROPIC_DEFAULT_OPUS_MODEL"] = model
            env["ANTHROPIC_DEFAULT_SONNET_MODEL"] = model
            env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = sub
    win = sp["window"]
    try:
        win = int(win) if win and int(win) > 0 else 0
    except (TypeError, ValueError):
        win = 0
    if win:
        env["CLAUDE_CODE_MAX_CONTEXT_TOKENS"] = str(win)
    proxy = str(sp["proxy"]).strip()
    if proxy:
        env["HTTPS_PROXY"] = proxy
        env["HTTP_PROXY"] = proxy
        env["ALL_PROXY"] = proxy
    tz = str(sp["tz"]).strip()
    if tz:
        env["TZ"] = tz
    prof = {"env": env}
    if not oauth:
        launcher = "claude-" + provider
        local = os.path.join(os.path.expanduser("~/.local/bin"), launcher)
        which = shutil.which(launcher) or (local if os.access(local, os.X_OK) else launcher)
        prof = {"apiKeyHelper": "%s --aia-key" % shlex.quote(which), "env": env}
    if model:
        prof["model"] = model
    if win:
        merged = provider_spec._merged(cfg, provider, role)[1]
        models = [m for m in (merged.get("models") or []) if isinstance(m, str) and m]
        if model and model not in models:
            models.insert(0, model)
        if models:
            prof["aia"] = {"max_context": {m: win for m in models}}
    return prof


def profile_for(program: str, cfg: Optional[dict] = None, role: str = "") -> dict:
    """The provider settings of a `claude-<provider>` launcher: its profile file (`~/.claude/providers/<p>.json`,
    as `tiers.provider_settings`), else the profile made from its config object (`compat_profile`); {} — neither."""
    from . import tiers
    prof = tiers.provider_settings(program)
    if prof:
        return prof
    base = os.path.basename(program or "")
    if not base.startswith("claude-") or base == "claude-":
        return {}
    if cfg is None:
        from . import config
        cfg = config.load()
    return compat_profile(cfg, base[len("claude-"):], role)


def models(cfg: dict) -> dict:
    """{alias: [model, ...]} from the provider profiles: `model`, `ANTHROPIC_DEFAULT_*_MODEL` and the keys of the
    `aia.max_context` ceiling table; a config-driven launcher without a profile (`claude-minimax`, `claude-minimax-b`)
    names its models in the config object of the provider (`"minimax": {"models": [...], "model": ...}`, inherited via
    `"preset"`). A missing or unreadable profile — no models for it, no exception; names only, never a secret."""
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
            name = os.path.basename(str(launcher))
            name = name[len("claude-"):] if name.startswith("claude-") else ""
            sec = provider_object(cfg, name) if name else {}
            if not found and launcher != "claude":
                for v in sec.get("models") or []:
                    add(v)
                add(sec.get("model"))
            if launcher == "claude" or (name and sec.get("oauth")):
                # plain Claude Code and an OAuth subscription: Claude's own model aliases, then whatever a profile names
                found = [m for m in PLAIN_MODELS if m not in found] + found
            if found:
                out[alias] = found
        except Exception:
            continue
    return out
