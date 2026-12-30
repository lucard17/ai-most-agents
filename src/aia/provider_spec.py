"""provider_spec — the one place that resolves a provider (`claude-<provider>`): its config object, the built-in family
defaults, the `<PROVIDER>_*` environment overrides, the provider folder and the key. `bin/claude-compat` (bash) asks it
through `aia providers resolve`; `providers.compat_profile` builds the `--settings` profile from it. Rule and tests:
docs/multi-provider.md."""

from __future__ import annotations

import os
import re
import shlex
from typing import Dict, Optional, Tuple

from . import providers

# built-in defaults per preset: (model, subagent model, base url)
FAMILY_DEFAULTS = {
    "deepseek": ("deepseek-flash", "deepseek-flash", "https://api.deepseek.com/anthropic"),
    "minimax": ("DeepSeek-Flash", "DeepSeek-Flash", "https://api.minimax.io/anthropic"),
}

# spec fields, in the order of the shell output
FIELDS = ("provider", "preset", "family", "role", "model", "subagent_model", "base_url", "window", "proxy", "tz",
          "claude_dir", "oauth", "token_present", "key_source")


def env_prefix(provider: str) -> str:
    """`minimax-b` -> `MINIMAX_B` (upper case, anything but A-Z0-9 becomes `_`)."""
    return re.sub(r"[^A-Z0-9]", "_", (provider or "").upper())


def _s(v) -> str:
    return str(v) if v else ""


def _merged(cfg: dict, provider: str, role: str) -> Tuple[str, dict]:
    """(preset, object): the family object < the provider object < `agents.<role>.<provider>`. The preset is the
    object's `preset` or the provider name itself."""
    raw = cfg.get(provider) if isinstance(cfg.get(provider), dict) else {}
    preset = raw.get("preset") if isinstance(raw.get("preset"), str) and raw.get("preset") else provider
    d: dict = {}
    if preset != provider and isinstance(cfg.get(preset), dict):
        d.update(cfg[preset])
    d.update(raw)
    ag = cfg.get("agents") if isinstance(cfg.get("agents"), dict) else {}
    over = (ag.get(role) or {}) if role and isinstance(ag.get(role), dict) else {}
    ov = over.get(provider)
    if isinstance(ov, dict):
        d.update(ov)
    return preset, d


def _read_trim(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _whole(path: str) -> str:
    return re.sub(r"\s+", "", _read_trim(path))


def _first_line(path: str) -> str:
    lines = _read_trim(path).splitlines()
    return lines[0].strip() if lines else ""


def _var_value(path: str, var: str) -> Tuple[bool, str]:
    """`KEY=value` / `export KEY=value`, optional quotes; the first matching line wins; read, never sourced."""
    pat = re.compile(r"^\s*(?:export\s+)?%s=[\"']?([^\"'#\s]*)[\"']?.*" % re.escape(var))
    for line in _read_trim(path).splitlines():
        m = pat.match(line)
        if m:
            return True, m.group(1)
    return False, ""


def key_of(cfg: dict, provider: str, role: str = "", env: Optional[dict] = None) -> Tuple[str, str]:
    """(key, source) of a provider — the key value only for the process that uses it, never for printing. The order:
    the provider folder's `key` (the whole file), `<PROVIDER>_API_KEY`, `key_env`, then `key_file` (`key_var_template`
    per agent, `key_var`, or the whole file when neither is named). ("", "") — none."""
    env = os.environ if env is None else env
    _preset, d = _merged(cfg, provider, role)
    pfx = env_prefix(provider)
    folder = providers.provider_folder(provider)
    pkey = _whole(os.path.join(folder, "key"))
    if pkey:
        return pkey, "folder"
    if env.get(pfx + "_API_KEY"):
        return env[pfx + "_API_KEY"], "env"
    ke = _s(d.get("key_env"))
    if ke and env.get(ke):
        return env[ke], "env"
    kf = os.path.expanduser(_s(d.get("key_file")))
    kv, kt = _s(d.get("key_var")), _s(d.get("key_var_template"))
    if kf and os.access(kf, os.R_OK):
        if kt and role:
            tv = kt.replace("{AGENT}", re.sub(r"[^A-Za-z0-9]", "_", role).upper())
            _ok, val = _var_value(kf, tv)
            if val:
                return val, "%s:%s" % (kf, tv)
        if kv:
            _ok, val = _var_value(kf, kv)
            if val:
                return val, "%s:%s" % (kf, kv)
        if not kt and not kv:
            val = _whole(kf)
            if val:
                return val, kf
    return "", ""


def spec(cfg: dict, provider: str, role: str = "", env: Optional[dict] = None,
         direct: bool = False) -> Dict[str, object]:
    """Everything `claude-<provider>` computes, without the key value (`key_of` has it). `direct` — the provider's own
    base_url, never the local failover proxy (`proxy_failover`; the proxy itself resolves its upstreams that way)."""
    env = os.environ if env is None else env
    preset, d = _merged(cfg, provider, role)
    pfx = env_prefix(provider)
    folder = providers.provider_folder(provider)
    dmodel, dsub, dbase = FAMILY_DEFAULTS.get(preset, ("", "", ""))
    model = env.get(pfx + "_MODEL") or _s(d.get("model")) or dmodel
    sub = env.get(pfx + "_SUBAGENT_MODEL") or _s(d.get("subagent_model")) or dsub or model
    base = env.get(pfx + "_BASE_URL") or _s(d.get("base_url")) or dbase
    if not direct and not env.get(pfx + "_BASE_URL"):
        pbase = providers.proxy_base(cfg, provider)
        if pbase:
            base = pbase
    window = env.get(pfx + "_WINDOW") or _s(d.get("window"))
    proxy = env.get(pfx + "_PROXY") or _first_line(os.path.join(folder, "proxy")) or _s(d.get("proxy"))
    tz = env.get(pfx + "_TZ") or _first_line(os.path.join(folder, "tz")) or _s(d.get("tz"))
    cdir = env.get(pfx + "_CLAUDE_CONFIG_DIR") or (
        os.path.join(folder, "claude") if os.path.isdir(os.path.join(folder, "claude")) else "") \
        or os.path.expanduser(_s(d.get("claude_dir")))
    _key, source = key_of(cfg, provider, role, env)
    return {
        "provider": provider, "preset": preset, "family": providers.family_of(cfg, provider), "role": role,
        "model": model, "subagent_model": sub, "base_url": base, "window": window, "proxy": proxy, "tz": tz,
        "claude_dir": cdir, "oauth": bool(d.get("oauth")),
        "token_present": bool(_whole(os.path.join(folder, "token"))), "key_source": source,
    }


def shell_assignments(sp: dict, key: Optional[str] = None) -> str:
    """`spec_<field>=<quoted>` lines for `eval` in bash (`yes`/`""` for booleans); `key` adds `spec_key=`."""
    lines = []
    for f in FIELDS:
        v = sp.get(f)
        if isinstance(v, bool):
            v = "yes" if v else ""
        lines.append("spec_%s=%s" % (f, shlex.quote(str(v if v is not None else ""))))
    if key is not None:
        lines.append("spec_key=%s" % shlex.quote(key))
    return "\n".join(lines)
