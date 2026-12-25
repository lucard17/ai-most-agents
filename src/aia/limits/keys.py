"""aia.limits — API keys of the subscriptions (config / provider profile); a key never goes into a row or an error."""

from __future__ import annotations

import os
import re
import subprocess
from .. import deepseek, providers
from .base import _aia_root


def _config_key(cfg: dict, sub: dict, env=None) -> str:
    """The key of a config-driven launcher, as bin/claude-compat finds it: the provider folder's `key` first (an
    empty file is no key), then <PROVIDER>_API_KEY, key_env, then key_file + key_var (`key_var_template` is per
    agent — for a subscription the deepseek `any_key` covers it)."""
    env = os.environ if env is None else env
    provider = sub["provider"]
    if provider:
        folder_key = "".join(providers.provider_value(provider, "key").split())
        if folder_key:
            return folder_key
    obj = providers.provider_object(cfg, provider)
    pfx = re.sub(r"[^A-Za-z0-9]", "_", provider or "").upper()
    key = env.get(pfx + "_API_KEY") or "" if pfx else ""
    if not key and obj.get("key_env"):
        key = env.get(str(obj["key_env"])) or ""
    if not key and obj.get("key_file") and obj.get("key_var"):
        key = deepseek._from_file(str(obj["key_file"]), str(obj["key_var"]))
    return key


def _profile_key(cfg: dict, sub: dict):
    """(key, "") from the profile's apiKeyHelper (go, kodik), run with the project root as cwd — that is how the
    helper picks its project; when the root is outside its projects, the repository root is tried."""
    profile = providers.profile_for(sub["launcher"], cfg)
    if not profile:
        return "", "no provider profile"
    helper = profile.get("apiKeyHelper")
    if not isinstance(helper, str) or not helper.strip():
        return "", "no apiKeyHelper in the provider profile"
    cwds = []
    for c in (cfg.get("_root") if isinstance(cfg, dict) else None, _aia_root()):
        if c and c not in cwds and os.path.isdir(str(c)):
            cwds.append(str(c))
    cwds.append(None)
    last = "apiKeyHelper failed"
    for cwd in cwds:
        try:
            r = subprocess.run(helper, shell=True, capture_output=True, text=True, timeout=20, cwd=cwd)
        except (OSError, subprocess.SubprocessError) as e:
            last = "apiKeyHelper failed: " + type(e).__name__
            continue
        key = (r.stdout or "").strip()
        if r.returncode == 0 and key:
            return key, ""
        why = " ".join((r.stderr or "").split())[:160]
        if key:
            why = why.replace(key, "***")
        last = "no key" + (": " + why if why else " (apiKeyHelper gave nothing)")
    return "", last
