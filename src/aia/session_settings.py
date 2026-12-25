"""Per-session settings kept in the session's recipe: `settings` object there — thresholds (`tiers`), context `window`,
the `model` (a `--model` value), idle compaction ping (`ping`: mode, pct, tokens, lead, growth, period). Every key is
optional; absent — the role/config default. This is the one place that reads and validates the block; `recipe.record()` carries it over, `refresh()` keeps it.
"""

from __future__ import annotations

import copy
import json
import os
import re
from typing import Optional, Tuple

from . import claude, locks, recipe

PING_MODES = ("off", "remind", "force")
PING_ACTIONS = ("compact", "clear")   # what the scheduled reset does: /compact (a summary) or /clear (a fresh conversation)
PING_RANGES = {"pct": (1, 100), "tokens": (0, 10_000_000), "lead": (0, 86400),
               "growth": (0, 10_000_000), "period": (0, 86400)}
PING_KEYS = ("mode", "pct", "tokens", "lead", "growth", "period")
MODEL = re.compile(r"^[A-Za-z0-9~][A-Za-z0-9._/~:@+\[\]-]{0,100}\Z")
MODEL_RULE = ("model: latin letters (any case), digits and . _ / ~ : @ + [ ] - , starting with a letter, digit or ~, "
              "at most 101 characters, no spaces")


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def tiers_in(settings: Optional[dict]) -> Optional[Tuple[int, int, int]]:
    t = settings.get("tiers") if isinstance(settings, dict) else None
    if not isinstance(t, (list, tuple)) or len(t) != 3 or not all(_is_int(x) for x in t):
        return None
    a, r, c = t
    return (a, r, c) if 1 <= a <= r <= c <= 100 else None


def window_in(settings: Optional[dict]) -> Optional[int]:
    w = settings.get("window") if isinstance(settings, dict) else None
    return w if _is_int(w) and claude.WINDOW_MIN <= w <= claude.WINDOW_MAX else None


def model_in(settings: Optional[dict]) -> Optional[str]:
    m = settings.get("model") if isinstance(settings, dict) else None
    return m if isinstance(m, str) and MODEL.match(m) else None


def ping_in(settings: Optional[dict]) -> dict:
    p = settings.get("ping") if isinstance(settings, dict) else None
    if not isinstance(p, dict):
        return {}
    out = {}
    if p.get("mode") in PING_MODES:
        out["mode"] = p["mode"]
    if p.get("action") in PING_ACTIONS:
        out["action"] = p["action"]
    for k, (lo, hi) in PING_RANGES.items():
        v = p.get(k)
        if _is_int(v) and lo <= v <= hi:
            out[k] = v
    return out


PLUGIN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9._-]*\Z")
PLUGIN_RULE = "plugin: <name>@<marketplace> (letters, digits, . _ -), set to on, off or - (back to the agent's / provider's)"


def plugins_in(settings: Optional[dict]) -> dict:
    """The valid `plugins` map of a settings dict: {name@marketplace: bool}."""
    p = settings.get("plugins") if isinstance(settings, dict) else None
    if not isinstance(p, dict):
        return {}
    return {k: v for k, v in p.items() if isinstance(k, str) and PLUGIN.match(k) and isinstance(v, bool)}


def agent_layer(name: str, cfg: Optional[dict] = None) -> Tuple[dict, list]:
    """The agent manifest's `session` dict as a settings dict, validated key by key (the same rules as `aia session set`):
    ({tiers, window, model, ping}, warnings). An invalid value or a key that is not a settings key is skipped with a warning,
    never an error; no manifest (or a manifest of another version) — ({}, []). Dotted `ping.pct` and nested `ping` both work.
    The layer below the session's own settings and above the role (docs/agent.md)."""
    if not name:
        return {}, []
    try:
        from . import agent, config as _config
        cfg = cfg or _config.load()
        man, _problems = agent.load_manifest(cfg, name)
    except Exception:
        return {}, []
    sess = (man or {}).get("session") if isinstance(man, dict) and man.get("version") == 1 else None
    if not isinstance(sess, dict):
        return {}, []
    items = []
    for k, v in sess.items():
        if k == "ping" and isinstance(v, dict):
            items += [("ping." + str(x), y) for x, y in v.items()]
        else:
            items.append((str(k), v))
    out: dict = {}
    warns: list = []
    for k, v in items:
        if k not in KEYS:
            warns.append("warning: manifest session key %r is not applied (settings keys: %s)" % (k, " ".join(KEYS)))
            continue
        try:
            _apply(out, k, v)
        except ValueError as e:
            warns.append("warning: manifest session %s skipped: %s" % (k, e))
    return out, warns


def agent_plugins(name: str, cfg: Optional[dict] = None) -> dict:
    """The manifest's top-level `plugins` map ({name: bool}, valid names only); {} without a manifest."""
    try:
        from . import agent, config as _config
        man, _p = agent.load_manifest(cfg or _config.load(), name or "")
    except Exception:
        return {}
    p = (man or {}).get("plugins") if isinstance(man, dict) and man.get("version") == 1 else None
    return plugins_in({"plugins": p})


def of(name: str) -> dict:
    """A copy of the recipe's `settings` ({} if none or no such recipe)."""
    rec = recipe.read(name or "")
    s = rec.get("settings") if rec else None
    return copy.deepcopy(s) if isinstance(s, dict) else {}


# Roles of a harness with the "settings" capability (Codex, OpenCode) have no Claude recipe (a stale recipe of the same
# name from an older Claude incarnation is not theirs): their settings object lives in
# `{data}/<harness>-settings/<role>.json`, same keys and validation. One generic store per harness name; the
# `codex_*` / `opencode_*` functions below are its two named faces.
def _role_of(kind: str, name: str) -> bool:
    from . import config as _config, harness
    try:
        return bool(name) and harness.get(kind).role(_config.load(), name) is not None
    except Exception:
        return False


def store_path(kind: str, name: str) -> str:
    from . import state
    return os.path.join(state.data_dir(kind + "-settings"), name + ".json")


def store_of(kind: str, name: str) -> dict:
    """A copy of a harness role's `settings` object ({} if none or not a role of that harness)."""
    if not _role_of(kind, name):
        return {}
    try:
        with open(store_path(kind, name), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    s = d.get("settings") if isinstance(d, dict) else None
    return copy.deepcopy(s) if isinstance(s, dict) else {}


def _store_write(kind: str, name: str, s: dict) -> None:
    p = store_path(kind, name)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    locks.atomic_write(p, json.dumps({"name": name, "settings": s}, ensure_ascii=False))


def store_set_values(kind: str, name: str, items: dict) -> None:
    """Set or remove (None) several settings keys of a harness role in ONE write (KeyError if not its role)."""
    if not _role_of(kind, name):
        raise KeyError(name)
    with locks.held("settings-" + name, 5, "settings update of " + name):   # read-modify-write
        s = store_of(kind, name)
        for key, value in items.items():
            _apply(s, key, value)
        _store_write(kind, name, s)


def codex_path(name: str) -> str:
    return store_path("codex", name)


def codex_of(name: str) -> dict:
    return store_of("codex", name)


def codex_set_values(name: str, items: dict) -> None:
    store_set_values("codex", name, items)


def codex_set_value(name: str, key: str, value_or_none) -> None:
    codex_set_values(name, {key: value_or_none})


def opencode_path(name: str) -> str:
    return store_path("opencode", name)


def opencode_of(name: str) -> dict:
    return store_of("opencode", name)


def opencode_set_values(name: str, items: dict) -> None:
    store_set_values("opencode", name, items)


def opencode_set_value(name: str, key: str, value_or_none) -> None:
    opencode_set_values(name, {key: value_or_none})


def by_sid(sid: str) -> dict:
    """Settings of the recipe whose `session_id == sid` ({} if none)."""
    rec = recipe.find_by_sid(sid) if sid else None
    s = rec.get("settings") if rec else None
    return copy.deepcopy(s) if isinstance(s, dict) else {}


def tiers_of(name: str) -> Optional[Tuple[int, int, int]]:
    return tiers_in(of(name)) or tiers_in(agent_layer(name)[0])


def window_of(name: str) -> Optional[int]:
    return window_in(of(name)) or window_in(agent_layer(name)[0])


def ping_of(name: str) -> dict:
    """The session's ping keys over the agent's, key by key."""
    return dict(ping_in(agent_layer(name)[0]), **ping_in(of(name)))


def model_of(name: str) -> Optional[str]:
    return model_in(of(name)) or model_in(agent_layer(name)[0])


KEYS = ("tiers", "window", "model", "ping.mode", "ping.action") + tuple("ping." + k for k in PING_RANGES)


def _apply(s: dict, key: str, value_or_none) -> None:
    """Put one validated key into the settings dict `s` (None removes it). ValueError on an unknown key or bad value."""
    if key == "model":
        if value_or_none is None:
            s.pop("model", None)
        elif isinstance(value_or_none, str) and MODEL.match(value_or_none):
            s["model"] = value_or_none
        else:
            raise ValueError(MODEL_RULE)
    elif key == "tiers":
        if value_or_none is None:
            s.pop("tiers", None)
        else:
            t = tiers_in({"tiers": value_or_none})
            if not t:
                raise ValueError("tiers are three percentages from 1 to 100, rising (advice <= require <= autocompact)")
            s["tiers"] = list(t)
    elif key == "window":
        if value_or_none is None:
            s.pop("window", None)
        else:
            w = window_in({"window": value_or_none})
            if not w:
                raise ValueError("window is a number of tokens from %d to %d" % (claude.WINDOW_MIN, claude.WINDOW_MAX))
            s["window"] = w
    elif key.startswith("plugins."):
        pname = key[len("plugins."):]
        if not PLUGIN.match(pname):
            raise ValueError(PLUGIN_RULE)
        p = dict(s.get("plugins")) if isinstance(s.get("plugins"), dict) else {}
        if value_or_none is None:
            p.pop(pname, None)
        elif isinstance(value_or_none, bool):
            p[pname] = value_or_none
        else:
            raise ValueError(PLUGIN_RULE)
        if p:
            s["plugins"] = p
        else:
            s.pop("plugins", None)
    elif key.startswith("ping."):
        sub = key[len("ping."):]
        p = s.get("ping")
        p = dict(p) if isinstance(p, dict) else {}
        if sub == "mode":
            if value_or_none is None:
                p.pop("mode", None)
            elif isinstance(value_or_none, str) and value_or_none in PING_MODES:
                p["mode"] = value_or_none
            else:
                raise ValueError("ping mode is off, remind or force")
        elif sub == "action":
            if value_or_none is None:
                p.pop("action", None)
            elif isinstance(value_or_none, str) and value_or_none in PING_ACTIONS:
                p["action"] = value_or_none
            else:
                raise ValueError("ping action is compact or clear")
        elif sub in PING_RANGES:
            lo, hi = PING_RANGES[sub]
            if value_or_none is None:
                p.pop(sub, None)
            elif _is_int(value_or_none) and lo <= value_or_none <= hi:
                p[sub] = value_or_none
            else:
                raise ValueError("ping %s is a whole number from %d to %d" % (sub, lo, hi))
        else:
            raise ValueError("unknown setting %r" % key)
        if p:
            s["ping"] = p
        else:
            s.pop("ping", None)
    else:
        raise ValueError("unknown setting %r" % key)


def check(key: str, value_or_none):
    """Validate one key without writing: the value as it would be stored (None — cleared). ValueError otherwise."""
    s: dict = {}
    _apply(s, key, value_or_none)
    if value_or_none is None:
        return None
    if key.startswith("ping."):
        return s["ping"][key[len("ping."):]]
    if key.startswith("plugins."):
        return s["plugins"][key[len("plugins."):]]
    return s[key]


def set_values(name: str, items: dict) -> None:
    """Set or remove (None) several keys in ONE write; nothing is written when one of them is bad (ValueError).
    KeyError when the recipe does not exist."""
    with locks.held("recipe-" + (name or ""), 5, "settings update of %s" % name):   # read-modify-write of the recipe
        rec = recipe.read(name or "")
        if not rec:
            raise KeyError(name)
        old = rec.get("settings")
        s = copy.deepcopy(old) if isinstance(old, dict) else {}
        for key, value in items.items():
            _apply(s, key, value)
        if "model" in items:
            # remember the model the editor put on the session, also after it is cleared (see restart.return_command)
            recipe.set_settings(name, s, applied_model=s.get("model") or model_in(old))
        else:
            recipe.set_settings(name, s)


def set_value(name: str, key: str, value_or_none) -> None:
    """Set or remove (None) one key: `tiers`, `window`, `model`, `ping.mode` or `ping.<pct|tokens|lead|growth|period>`.
    ValueError with a human message on an unknown key or a bad value; KeyError when the recipe does not exist."""
    set_values(name, {key: value_or_none})
