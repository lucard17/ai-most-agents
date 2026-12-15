"""DeepSeek account balance: the key is found the way `bin/claude-deepseek` finds it, the balance is one GET.

Key, first found wins: the environment variable DEEPSEEK_API_KEY; the variable named by `key_env`; the `key_var` line of the
`key_file` (KEY=value or export KEY=value, read, never sourced). `key_*` come from the config object "deepseek", overridden
for one agent by "agents": {"<name>": {"deepseek": {...}}}.

The key is never returned by anything but `find_key`, never put into an error text, a log or a repr; a failed call gives None.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request

from . import config

BALANCE_URL = "https://api.deepseek.com/user/balance"
TIMEOUT = 8


def settings(cfg: dict | None = None, agent: str | None = None) -> dict:
    cfg = cfg if cfg is not None else config.load()
    d = dict(cfg.get("deepseek") or {})
    over = ((cfg.get("agents") or {}).get(agent) or {}).get("deepseek") if agent else None
    if isinstance(over, dict):
        d.update(over)
    return d


def _from_file(path: str, var: str) -> str:
    pat = re.compile(r"""^\s*(?:export\s+)?%s=["']?([^"'#\s]*)["']?""" % re.escape(var))
    try:
        with open(os.path.expanduser(path), encoding="utf-8", errors="replace") as f:
            for line in f:
                m = pat.match(line)
                if m:
                    return m.group(1)
    except OSError:
        pass
    return ""


def find_key(cfg: dict | None = None, agent: str | None = None, env=None) -> str:
    """The key, or '' when none is configured."""
    env = os.environ if env is None else env
    d = settings(cfg, agent)
    key = env.get("DEEPSEEK_API_KEY") or ""
    if not key and d.get("key_env"):
        key = env.get(str(d["key_env"])) or ""
    if not key and agent and d.get("key_file") and d.get("key_var_template"):
        # one key per agent by name: "DEEPSEEK_KEY_{AGENT}" -> DEEPSEEK_KEY_CHAT_STEWARD (upper case, non-alphanumerics -> _)
        var = str(d["key_var_template"]).replace("{AGENT}", re.sub(r"[^A-Za-z0-9]", "_", agent).upper())
        key = _from_file(str(d["key_file"]), var)
    if not key and d.get("key_file") and d.get("key_var"):
        key = _from_file(str(d["key_file"]), str(d["key_var"]))
    return key


def any_key(cfg: dict | None = None, env=None) -> str:
    """A key for what belongs to the account, not to an agent (the balance is the account's): the default one, else the
    first agent's own. Never used to start a session: a session without its own or a default key gets none."""
    cfg = cfg if cfg is not None else config.load()
    key = find_key(cfg, None, env)
    for name in sorted((cfg.get("agents") or {})):
        if key:
            break
        key = find_key(cfg, name, env)
    return key


def configured(cfg: dict | None = None, agent: str | None = None, env=None) -> bool:
    return bool(find_key(cfg, agent, env))


def balance_usd(key: str, url: str = BALANCE_URL, timeout: float = TIMEOUT):
    """The USD balance as a number, or None on any failure (no network, a bad key, a reply of another shape)."""
    if not key:
        return None
    try:
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + key, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read(100_000).decode("utf-8", "replace"))
        for info in data.get("balance_infos") or []:
            if isinstance(info, dict) and info.get("currency") == "USD":
                v = float(info.get("total_balance"))
                return v if v == v else None
    except Exception:       # nothing of the request (it carries the key) is kept
        return None
    return None
