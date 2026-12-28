"""The session's configuration in one place: `show` (everything an editor form needs) and `apply` (validate, then write).
The CLI `aia session show|set` and the panel call these functions; nothing else validates or writes these values.

Editable keys (`KEYS`) and when each acts (`WHEN`):
  now      ping.mode ping.action ping.pct ping.tokens ping.lead ping.growth ping.period  inbox_mode  home  reply_shape
  restart  provider  identity  model  window  tiers  cwd  args      (read at the start of the process: `pending` says a live one runs on
                                                      something else)
Not editable: the role (`--agent`, kept by Claude Code in the transcript), the bypass flag (the launcher / `tab.bg_args`).

Values live where they always did: the recipe's `settings` (`session_settings`), the recipe's `launcher`, `identity`,
`cwd` and `args` (`providers.apply`, `recipe.set_field`), the work-home pin (`home`), the inbox mode (the ai-most bridge) and the reply
shape (`reply_shape`). `apply` is all-or-nothing: one bad value and nothing is written. No secrets pass through here:
names, numbers and paths of the session only.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from typing import Dict, List, Optional

from . import claude, config, deliver, effective, home, idle, launch, procs, providers, recipe, reply_shape, session_config, \
    session_settings, tiers

KEYS = ("provider", "identity", "model", "window", "tiers", "ping.mode", "ping.action", "ping.pct", "ping.tokens", "ping.lead", "ping.growth",
        "ping.period", "inbox_mode", "home", "reply_shape", "cwd", "args")
RESTART_KEYS = ("provider", "identity", "model", "window", "tiers", "cwd", "args")
WHEN = {k: ("restart" if k in RESTART_KEYS else "now") for k in KEYS}
SETTINGS_KEYS = frozenset(session_settings.KEYS)


class NoSession(LookupError):
    """The name has no recipe: there is nothing to show or change."""


# show ----------------------------------------------------------------------------------------------------------------

def _harness_role(name: str) -> str:
    """The non-Claude harness owning this wake-list role (mcode|codex|opencode), "" if none."""
    from . import session
    return session.role_harness(config.load(), name)


def _context(name: str):
    rec = recipe.read(name)
    if not rec:
        harness = _harness_role(name)
        if harness in ("opencode", "codex"):
            path = session_settings.opencode_path(name) if harness == "opencode" else session_settings.codex_path(name)
            raise NoSession("%r is an %s role, not a Claude session — it has no recipe; its settings live in %s "
                            "(show/change: `aia session-config` from its shell); start/stop: `aia up|close %s`"
                            % (name, harness, path, name))
        if harness:
            raise NoSession("%r is an %s role, not a Claude session — it has no recipe; start/stop: `aia up|close %s`"
                            % (name, harness, name))
        raise NoSession("no recipe for %r — a recipe is written when the session first starts" % name)
    # the session's own project config (providers, protected launchers, idle, context), not the caller's directory
    cfg = config.load(rec["cwd"] if os.path.isdir(rec.get("cwd") or "") else None)
    rows = claude.by_name(name)
    row = rows[0] if rows else None
    sid = (row or {}).get("sessionId") or rec.get("session_id") or ""
    return cfg, rec, row, sid


def _alias_of(cfg: dict, launcher: str) -> str:
    launcher = launcher or "claude"
    for alias, program in providers.table(cfg).items():
        if program == launcher or os.path.basename(program) == os.path.basename(launcher):
            return alias
    return launcher


def _live_pid(row: Optional[dict]) -> Optional[int]:
    """The pid of a live session's own claude process (None: not live, or a background session whose pid is the
    daemon's — its command line says nothing about the session)."""
    pid = (row or {}).get("pid")
    if not pid or procs.is_bg_daemon(int(pid)):
        return None
    return int(pid)


def _layer(built, key: str) -> Optional[dict]:
    for l in built.layers:
        if l["key"] == key:
            return l
    return None


def _entry(value, own, source: str, key: str, pending: bool = False, choices=None, rng=None, live=None,
           detail=None) -> dict:
    """`live`: what the live process runs on for this key (None: not live or unknown) — what `pending` compares with.
    `detail`: a short display note (None: nothing to add)."""
    return {"value": value, "own": own, "source": source, "choices": choices,
            "range": list(rng) if rng else None, "when": WHEN[key], "pending": pending, "live": live,
            "detail": detail}


def _ints(text: str) -> Optional[list]:
    try:
        return [int(x) for x in str(text).split()]
    except ValueError:
        return None


def inbox_mode(text: str):
    """(mode, detail) from the bridge's status text: the bare mode and a note built from the known mode words only,
    never a piece of the text itself (it may carry a thread id, a time or a user name)."""
    mode, now = session_config.bare_mode(text)
    return mode, ("%s, answered in %s" % (mode, now)) if mode and now else None


def show(name: str) -> dict:
    """Everything the editor form needs, JSON-able. NoSession when the name has no recipe."""
    cfg, rec, row, sid = _context(name)
    settings = session_settings.of(name)
    program = rec.get("launcher") or "claude"
    built = launch.build(cfg, name, program, bypass=launch.real_bypass(cfg, rec),
                         settings=settings)
    pid = _live_pid(row)
    live_env = procs.proc_env(pid, (launch.WINDOW, tiers.ENV)) if pid else {}
    warnings = list(built.warnings) + list(built.errors)
    keys: Dict[str, dict] = {}

    # provider and cwd: the recipe's word
    alias = _alias_of(cfg, program)
    pending = False
    live_launcher = None
    live_identity = None
    live_known = pid and procs.environ_known(pid) is not None
    if live_known:
        lenv = procs.environ_known(pid)
        live_launcher = os.path.basename(lenv.get("AIA_LAUNCHER") or "claude")
        if providers.is_identity(cfg, live_launcher):  # an account wrapper on its own: the provider is plain claude
            live_launcher = "claude"
        pending = live_launcher != os.path.basename(program)
        wrap = lenv.get("AIA_IDENTITY") or lenv.get("AIA_LAUNCHER") or ""
        live_identity = os.path.basename(wrap) if wrap and providers.is_identity(cfg, wrap) else None
    keys["provider"] = _entry(alias, alias, "recipe", "provider", pending, choices=list(providers.table(cfg)),
                              live=live_launcher)
    want_identity = rec.get("identity") or None  # a name only: the wrapper file is never read
    keys["identity"] = _entry(want_identity, want_identity,
                              "recipe" if want_identity else "default", "identity",
                              bool(live_known and live_identity != (os.path.basename(want_identity) if want_identity else None)),
                              choices=providers.identities(cfg), live=live_identity,
                              detail=None if not want_identity or recipe.program_ok(want_identity)
                              else "not an executable on PATH")
    live_cwd = (row or {}).get("cwd") if pid else None
    keys["cwd"] = _entry(rec.get("cwd"), rec.get("cwd") if "cwd" in (rec.get("user_set") or []) else None, "recipe",
                         "cwd", bool(live_cwd and rec.get("cwd") and
                                     os.path.realpath(live_cwd) != os.path.realpath(rec["cwd"])), live=live_cwd or None)

    # the person's own extras of the launch line (`args`): the recipe's declared extras vs the live process's own
    from . import restart
    model_drop = bool(session_settings.model_of(name))
    want_args = restart.recipe_extras(cfg, rec, program, name, model_drop)
    live_args = None
    if pid:
        try:
            seen, _ = recipe.observed_args(cfg, pid, program, rec.get("cwd") or "", name, rec.get("session_id") or "")
            live_args = restart.recipe_extras(cfg, {"args": seen, "args_observed": True, "agent": rec.get("agent"),
                                                     "cwd": rec.get("cwd")}, program, name, model_drop)
        except Exception:
            live_args = None
    raw_args = recipe.args_of(rec.get("args"))
    args_text = shlex.join(raw_args) if raw_args else None
    keys["args"] = _entry(args_text, args_text, "recipe" if args_text else "default", "args",
                          bool(live_args is not None and want_args != live_args),
                          live=(shlex.join(live_args) or None) if live_args is not None else None)

    # model
    own_model = session_settings.model_in(settings)
    ml = _layer(built, "model")
    live_model = procs.model_arg(pid) if pid else ""
    applied = rec.get("applied_model") if isinstance(rec.get("applied_model"), str) else ""
    # a cleared setting: the live `--model` the editor put there is dropped by the next start
    pending = bool(pid and ((own_model and live_model != own_model) or (not own_model and applied and live_model == applied)))
    if pid and live_model and not own_model and live_model != applied:
        warnings.append("the live process runs with --model %s, which the editor did not set: a restart keeps it unless the model is set here" %
                        live_model)
    keys["model"] = _entry(own_model or (ml["value"] if ml else None), own_model,
                           "session" if own_model else (("agent" if ml["layer"] == "agent" else "provider") if ml else "default"),
                           "model", pending,
                           choices=providers.models(cfg).get(alias) or None, live=live_model or None)

    # window and thresholds
    wl = _layer(built, "window")
    own_window = session_settings.window_in(settings)
    wraw = str(wl["value"]) if wl else ""  # "Claude Code" (layer rule/default): no window of ours is set
    want_w = int(wraw) if wraw.isdigit() else None
    live_w = _ints(live_env.get(launch.WINDOW, ""))
    src = {"session": "session", "agent": "agent", "tiers": "role", "provider": "provider"}
    keys["window"] = _entry(want_w, own_window, (src.get(wl["layer"], "default") if wl and want_w else "default"),
                            "window",
                            bool(pid and want_w != (live_w[0] if live_w and len(live_w) == 1 else None)),
                            rng=(claude.WINDOW_MIN, claude.WINDOW_MAX),
                            live=live_w[0] if pid and live_w and len(live_w) == 1 else None)
    own_tiers = session_settings.tiers_in(settings)
    want_t, wsrc_t = effective.tiers(cfg, name, settings=settings, fallback=False)  # what a launch sets
    detail_t = None
    if want_t:
        value_t, src_t = want_t, wsrc_t
    else:
        dflt, _src = effective.tiers(cfg, name, settings=settings, env=False)  # the hook's built-in default
        value_t, src_t = None, "default"
        if dflt:
            src_t = "config"
            if dflt[2]:
                value_t = dflt
            else:  # advice and require only (no autocompact tier) — not a launch setting
                detail_t = "default %s (advice/require; no autocompact tier)" % "/".join(str(x) for x in dflt[:2])
    live_t = _ints(live_env.get(tiers.ENV, "")) if pid else None
    live_t = live_t if live_t and len(live_t) == 3 else None
    keys["tiers"] = _entry(value_t, list(own_tiers) if own_tiers else None, src_t, "tiers",
                           bool(pid and want_t != _ints(live_env.get(tiers.ENV, "")) and
                                (want_t or live_env.get(tiers.ENV))), rng=(1, 100), live=live_t, detail=detail_t)

    # idle compaction ping
    own_ping = session_settings.ping_in(settings)
    irow = dict(row or {})
    irow.setdefault("name", name)
    if rec.get("agent") and not irow.get("agent"):
        irow["agent"] = rec["agent"]
    mode, msrc = idle.mode_of(cfg, irow, idle._load("marks.json"))
    keys["ping.mode"] = _entry(mode, own_ping.get("mode"),
                               "session" if msrc in ("session", "mark") else (
                                   "agent" if msrc == "agent" else ("role" if msrc.startswith("role") else "default")),
                               "ping.mode", choices=list(session_settings.PING_MODES))
    ag_action = session_settings.ping_in(session_settings.agent_layer(name, cfg)[0]).get("action")
    keys["ping.action"] = _entry(own_ping.get("action", ag_action or (cfg.get("compact") or {}).get("action", "compact")),
                                 own_ping.get("action"),
                                 "session" if "action" in own_ping else ("agent" if ag_action else "default"),
                                 "ping.action", choices=list(session_settings.PING_ACTIONS))
    pg = effective.ping(cfg, name)
    for k in session_settings.PING_RANGES:
        v = pg[k]
        if k == "tokens" and v is None:  # default: compact_pct % (50) of the session window
            v = "%d%% window" % pg["tokens_pct"]
        keys["ping." + k] = _entry(v, own_ping.get(k), pg["sources"][k], "ping." + k,
                                   rng=session_settings.PING_RANGES[k])

    # inbox mode, home pin, reply shape: effective at once
    mode_now = session_config.inbox_mode_of(name)
    if not inbox_mode(mode_now)[0]:
        warnings.append("the ai-most bridge is not installed or does not answer: the inbox mode cannot be read or set")
    bare, detail_m = inbox_mode(mode_now)
    keys["inbox_mode"] = _entry(bare, bare, "session" if bare else "default", "inbox_mode",
                                choices=list(session_config.INBOX_MODES), detail=detail_m)
    pinned = home.home_of(cfg, sid) if sid else None
    keys["home"] = _entry(pinned, pinned, "session" if pinned else "default", "home")
    own_rs = reply_shape.own_mode(sid) if sid else ""
    keys["reply_shape"] = _entry(reply_shape.mode_of(cfg, sid) if sid else None, own_rs or None,
                                 "session" if own_rs else ("config" if (cfg.get("reply_shape") or {}).get("mode") else "default"),
                                 "reply_shape", choices=list(reply_shape.MODES))

    pl = launch.plugin_layers(cfg, name, program, settings)
    return {"name": name, "live": bool(row), "kind": (row or {}).get("kind") or rec.get("kind"),
            "keys": {k: keys[k] for k in KEYS}, "providers": list(providers.table(cfg)),
            "plugins": {k: {"value": e["value"], "source": e["source"], "own": session_settings.plugins_in(settings).get(k),
                            "when": "restart"} for k, e in pl.items()},
            "identities": providers.identities(cfg),
            "models": providers.models(cfg), "warnings": warnings}


def render(data: dict) -> str:
    lines = ["%s: %s, %s" % (data["name"], "live" if data["live"] else "not live", data.get("kind") or "?")]
    for k, e in data["keys"].items():
        mark = ("  [restart" + (": PENDING" if e["pending"] else "") + "]") if e["when"] == "restart" else ""
        lines.append("  %-12s %-24s (%s%s)%s" % (k, "-" if e["value"] is None else e["value"], e["source"],
                                                 "" if e["own"] is None else ", own " + str(e["own"]), mark))
    for k, e in (data.get("plugins") or {}).items():
        if e["source"] != "provider" or e["own"] is not None:
            lines.append("  %-12s %-24s (%s%s)  [restart]" % ("plugins." + k.split("@")[0], "on" if e["value"] else "off", e["source"],
                                                          "" if e["own"] is None else ", own " + ("on" if e["own"] else "off")))
    for w in data["warnings"]:
        lines.append("  warning: " + w)
    return "\n".join(lines)


# apply ---------------------------------------------------------------------------------------------------------------

def _is_clear(v) -> bool:
    return v is None or (isinstance(v, str) and v.strip().lower() == "default")


def _whole(v):
    """A number from an int or its decimal text; anything else unchanged (the validator refuses it)."""
    if isinstance(v, str) and re.fullmatch(r"\s*\d+\s*", v):
        return int(v)
    return v


def _tiers(v):
    if isinstance(v, str):
        parts = [p for p in re.split(r"[,\s]+", v.strip()) if p]
        return [_whole(p) for p in parts]
    if isinstance(v, (list, tuple)):
        return [_whole(p) for p in v]
    return v


def _check_creatable(path: str) -> None:
    """ValueError unless `path` is a directory or can be created (its nearest existing ancestor is a writable folder)."""
    if os.path.isdir(path):
        return
    if os.path.exists(path):
        raise ValueError("%s exists and is not a directory" % path)
    d = os.path.dirname(path)
    while d and not os.path.exists(d):
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    if not os.path.isdir(d) or not os.access(d, os.W_OK | os.X_OK):
        raise ValueError("cannot create %s: %s is not a writable folder" % (path, d))


def _plan(cfg: dict, name: str, rec: dict, row: Optional[dict], sid: str, changes: dict):
    """-> (plan {key: ("settings"|"provider"|..., value)}, errors {key: text})."""
    plan: dict = {}
    errors: dict = {}
    for key, raw in changes.items():
        if key.startswith("plugins."):   # plugins.<name@marketplace>=on|off|-  (a dynamic key; acts at the next start)
            try:
                word = str(raw).strip().lower()
                if word not in ("on", "off", "-", "default"):
                    raise ValueError(session_settings.PLUGIN_RULE)
                plan[key] = ("settings", session_settings.check(key, None if word in ("-", "default") else word == "on"))
            except ValueError as e:
                errors[key] = str(e)
            continue
        if key not in KEYS:
            errors[key] = "unknown setting %r; editable: %s" % (key, " ".join(KEYS))
            continue
        clear = _is_clear(raw)
        try:
            if key in SETTINGS_KEYS:
                value = None if clear else raw
                if value is not None:
                    value = _tiers(value) if key == "tiers" else (value if key in ("model", "ping.mode", "ping.action") else _whole(value))
                    if isinstance(value, bool):
                        raise ValueError("%s is not a boolean" % key)
                plan[key] = ("settings", session_settings.check(key, value))
            elif key == "provider":
                if clear:
                    raise ValueError("the provider cannot be cleared; choose one of: %s" % " ".join(providers.table(cfg)))
                said: List[str] = []
                rc = providers.apply(cfg, name, str(raw), True, said.append)
                if rc:
                    raise ValueError(" ".join(said) or "provider refused")
                launcher = providers.resolve(cfg, str(raw))
                if launcher != "claude" and not recipe.program_ok(launcher):
                    raise ValueError("launcher %s is not an executable file and not on PATH" % launcher)
                plan[key] = ("provider", str(raw))
            elif key == "identity":
                if clear or (isinstance(raw, str) and raw.strip().lower() in ("-", "none")):
                    plan[key] = ("identity", None)
                else:
                    if not isinstance(raw, str) or raw.strip() not in providers.identities(cfg):
                        raise ValueError("%r is not a discovered identity; choose one of: %s (or default to clear)"
                                         % (raw, " ".join(providers.identities(cfg)) or "none found"))
                    if not recipe.program_ok(raw.strip()):
                        raise ValueError("identity %s is not an executable file and not on PATH" % raw.strip())
                    plan[key] = ("identity", raw.strip())
            elif key == "args":
                if clear or (isinstance(raw, str) and not raw.strip()):
                    plan[key] = ("args", None)
                elif not isinstance(raw, str):
                    raise ValueError("args is one shell-quoted line of flags (or default to clear)")
                elif "\0" in raw:
                    raise ValueError("args contains a NUL byte")
                else:
                    try:
                        shlex.split(raw)
                    except ValueError as e:
                        raise ValueError("args: %s" % e)
                    plan[key] = ("args", raw.strip())
            elif key == "cwd":
                if clear or not isinstance(raw, str) or not raw.strip():
                    raise ValueError("the directory cannot be cleared; give an existing directory")
                path = os.path.expanduser(raw.strip())
                if not os.path.isabs(path):
                    raise ValueError("the directory must be an absolute path (or start with ~): %r is relative" % raw.strip())
                path = os.path.normpath(path)
                if not os.path.isdir(path):
                    raise ValueError("no directory %s" % path)
                plan[key] = ("cwd", path)
            elif key == "home":
                if clear or raw == "off":
                    plan[key] = ("home", None)
                elif not isinstance(raw, str) or not raw.strip() or "\0" in raw:
                    raise ValueError("home is a directory path, or off")
                else:
                    target = os.path.expanduser(raw.strip())
                    absolute = os.path.normpath(target if os.path.isabs(target) else os.path.join(cfg["_root"], target))
                    _check_creatable(absolute)
                    plan[key] = ("home", absolute)
                if not claude.UUID.match(sid or ""):
                    raise ValueError("the session has no valid id yet: the home pin is kept by it")
            elif key == "inbox_mode":
                if clear or raw not in session_config.INBOX_MODES:
                    raise ValueError("inbox mode is cli, chat or auto (it has no default to return to)")
                if not deliver.aimost():
                    raise ValueError("the ai-most bridge is not installed")
                refusal = session_config.inbox_mode_refusal(name, raw, (row or rec).get("kind") == "background")
                if refusal:
                    raise ValueError(refusal)
                plan[key] = ("inbox_mode", raw)
            elif key == "reply_shape":
                if not claude.UUID.match(sid or ""):
                    raise ValueError("the session has no valid id yet: the reply shape is kept by it")
                if not clear and raw not in reply_shape.MODES:
                    raise ValueError("reply shape is off, remind, block or default")
                plan[key] = ("reply_shape", None if clear else raw)
        except ValueError as e:
            errors[key] = str(e)
    return plan, errors


def apply(name: str, changes: dict, dry: bool = False) -> dict:
    """Validate every change, then write them (`dry`: only validate). `changes[key]` is the new value, or `None` /
    "default" to clear it (`home`: "off" unpins). Everything that can be checked is checked before the first write; one
    error there and nothing is written. A write that still fails stops the rest and is reported, never raised.
    -> {"applied": {key: value}, "restart": [keys that need a restart], "now": [keys already in force],
        "errors": {key: message}, "written": [keys that WERE written]} (a failed write: `applied` is empty and `written`
        says what was done before it). NoSession when the name has no recipe."""
    cfg, rec, row, sid = _context(name)
    plan, errors = _plan(cfg, name, rec, row, sid, dict(changes or {}))
    out = {"applied": {}, "restart": [], "now": [], "errors": errors, "written": []}
    if errors:
        return out
    if not dry:
        written = out["written"]
        items = {k: v[1] for k, v in plan.items() if v[0] == "settings"}

        def step(keys, text, fn) -> bool:
            """Run one write; on a failure record it under the first key and say False."""
            try:
                bad = fn()
            except Exception as e:  # a write never escapes: the caller must see what was and was not done
                bad = "%s: %s" % (text, type(e).__name__)
            if bad:
                errors[keys[0]] = bad
                return False
            written.extend(keys)
            return True

        def bridge():
            rc, _ = session_config.set_inbox_mode(name, plan["inbox_mode"][1])
            return "the bridge did not change the inbox mode" if rc != 0 else ""

        def settings():
            session_settings.set_values(name, items)
            if "ping.mode" in items:
                idle.clear_mark(name)
            return ""

        def provider():
            said = []
            rc = providers.apply(cfg, name, plan["provider"][1], False, said.append)
            if not rc:
                return ""
            return "; ".join(said) or "provider not changed"

        def pin_home():
            if plan["home"][1] is None:
                session_config.unpin(cfg, sid)
            else:
                session_config.pin(cfg, sid, plan["home"][1])
            return ""

        def shape():
            reply_shape.set_mode(sid, plan["reply_shape"][1] or "default")
            return ""

        def cwd():
            recipe.set_field(name, "cwd", plan["cwd"][1])
            return ""

        def identity():
            recipe.set_field(name, "identity", plan["identity"][1])
            return ""

        def extras():
            recipe.set_field(name, "args", plan["args"][1])
            return ""

        # the bridge first: it is the one write that can fail on the far side; then the recipe, then the rest
        ok = True
        if "inbox_mode" in plan:
            ok = step(["inbox_mode"], "inbox mode", bridge)
        if ok and items:
            ok = step([k for k in KEYS if k in items] + [k for k in items if k.startswith("plugins.")], "settings", settings)
        if ok and "provider" in plan:
            ok = step(["provider"], "provider", provider)
        if ok and "identity" in plan:
            ok = step(["identity"], "identity", identity)
        if ok and "cwd" in plan:
            ok = step(["cwd"], "cwd", cwd)
        if ok and "args" in plan:
            ok = step(["args"], "args", extras)
        if ok and "home" in plan:
            ok = step(["home"], "home", pin_home)
        if ok and "reply_shape" in plan:
            ok = step(["reply_shape"], "reply shape", shape)
        if not ok:
            return out
    for k in list(KEYS) + [k for k in plan if k.startswith("plugins.")]:
        if k in plan:
            out["applied"][k] = plan[k][1]
            out["restart" if WHEN.get(k, "restart") == "restart" else "now"].append(k)
    return out


# copy ----------------------------------------------------------------------------------------------------------------

COPIED = ("agent", "identity", "launcher", "args", "settings", "cwd")  # what a copy takes from the recipe it is made from
COPIED_USER_SET = ("agent", "identity", "launcher")  # the person's words that stay the person's words in the copy


class CopyRefused(ValueError):
    """The copy cannot be made: a bad or taken name, or no recipe to copy."""


def copy(src: str, dst: str, dry: bool = False) -> dict:
    """A new named session from the recipe of `src`: its role (`agent`), `identity`, `launcher`, `args` and `settings`
    (and the directory, which a start needs), under a NEW name, with no `session_id` (a fresh conversation) and no work
    home (it is created when the session starts). Nothing else crosses: no id, no environment mark, no applied model.
    -> {"from", "to", "dry", "copied": [field names]}. CopyRefused: no recipe for `src`, `dst` is not a valid name, a
    recipe of `dst` exists, or a live session carries that name. Names only: no args, no settings, no path in the answer."""
    rec = recipe.read(src)
    if not rec:
        raise CopyRefused("no recipe for %r — a recipe is written when the session first starts" % src)
    if not recipe.NAME_OK.match(dst or ""):
        raise CopyRefused("%r is not a session name (letters, digits, . _ -; starting with a letter or digit)" % dst)
    if recipe.read(dst) is not None or os.path.exists(recipe.path(dst)):
        raise CopyRefused("a session named %r already exists" % dst)
    if claude.by_name(dst):
        raise CopyRefused("a live session is already named %r" % dst)
    if rec.get("kind") == "background":
        raise CopyRefused("%r is a background session: a copy would start as an interactive one with another program "
                          "and role handling — not copied" % src)
    if rec.get("launcher_unknown") and "launcher" not in (rec.get("user_set") or []):
        raise CopyRefused("%r runs on a provider nothing names (its launcher is unknown): set it first — "
                          "`aia recipe set %s launcher <program>|claude` — then copy" % (src, src))
    new = {"name": dst, "cwd": rec.get("cwd"), "agent": rec.get("agent"), "kind": "interactive",
           "args": recipe.args_of(rec.get("args")), "args_observed": True,
           "user_set": sorted(f for f in (rec.get("user_set") or []) if f in COPIED_USER_SET)}
    # what the copy starts with is the person's word for it: a start takes `launcher` and `identity` of a recipe only when
    # they are in `user_set` (the hook of the new process rewrites the others from its own environment)
    if rec.get("launcher"):
        new["launcher"] = rec["launcher"]
        new["user_set"] = sorted(set(new["user_set"]) | {"launcher"})
    if rec.get("identity"):
        new["identity"] = rec["identity"]
        new["user_set"] = sorted(set(new["user_set"]) | {"identity"})
    elif "identity" in rec and "identity" in (rec.get("user_set") or []):
        new["identity"] = None
    if isinstance(rec.get("settings"), dict) and rec["settings"]:
        new["settings"] = json.loads(json.dumps(rec["settings"]))
    if not dry:
        try:
            recipe._write(new, exclusive=True)  # two copies to one name: one wins, the other is refused
        except FileExistsError:
            raise CopyRefused("a session named %r already exists" % dst)
    copied = [f for f in COPIED if (f == "args" and new["args"]) or (f != "args" and new.get(f))]
    return {"from": src, "to": dst, "dry": dry, "copied": copied}


# CLI -----------------------------------------------------------------------------------------------------------------

USAGE = """usage:
  aia session show <name> [--json]
  aia session set <name> <key>=<value>... [--dry] [--json]     key=default clears; tiers=20,35,50; home=off unpins
  aia session move <name> <provider> [--model M] [--dry] [--json]  same as set provider=<provider> model=<M|default>:
                                                               the transcript follows the provider now, the next start uses it
  aia session copy <from> <to> [--dry] [--json]                a new named session from the recipe of <from> (role, identity,
                                                               provider, flags, settings; fresh conversation, new home)
plugins: `aia session set <name> plugins.<plugin@marketplace>=on|off|-` (`-` removes the session's own value); acts at the next start
keys: %s
Exit: 0 done, 1 refused or invalid (copy: no recipe, name taken or bad), 2 usage. `restart` keys act at the next start of the session.""" % " ".join(KEYS)


def _report(res: dict, dry: bool, as_json: bool, name: str = "") -> int:
    if as_json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        for k, v in res["errors"].items():
            print("aia session: %s: %s" % (k, v), file=sys.stderr)
        if res["errors"] and res["written"]:
            print("written before the failure: " + " ".join(res["written"]), file=sys.stderr)
        for k, v in res["applied"].items():
            print("%s%s = %s%s" % ("(dry) " if dry else "", k, "default" if v is None else v,
                                   "  (acts at the next start)" if WHEN.get(k, "restart") == "restart" else ""))
        if res["restart"] and not res["errors"]:
            print("restart to apply: " + " ".join(res["restart"]))
        if not dry and any(k in res["applied"] for k in ("window", "tiers")):
            print(effective.restart_note(name))
    return 1 if res["errors"] else 0


def main(argv: List[str]) -> int:
    if len(argv) < 2 or argv[0] not in ("show", "set", "move", "copy"):
        print(USAGE, file=sys.stderr if argv else sys.stdout)
        return 2
    if argv[0] == "copy":
        return _copy_main(argv[1:])
    if argv[0] == "move":
        return _move_main(argv[1:])
    cmd, name, rest = argv[0], argv[1], argv[2:]
    as_json = "--json" in rest
    dry = "--dry" in rest
    rest = [a for a in rest if a not in ("--json", "--dry")]
    if name.startswith("-") or (cmd == "show" and (rest or dry)) or (cmd == "set" and not rest):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        if cmd == "show":
            data = show(name)
            print(json.dumps(data, ensure_ascii=False, indent=1) if as_json else render(data))
            return 0
        changes = {}
        for a in rest:
            k, eq, v = a.partition("=")
            if not eq or not k or not v:
                print("aia session: %r is not key=value (use key=default to clear)\n%s" % (a, USAGE), file=sys.stderr)
                return 2
            changes[k] = v
        res = apply(name, changes, dry)
    except NoSession as e:
        print("aia session: %s" % e, file=sys.stderr)
        return 1
    return _report(res, dry, as_json, name)


def _move_main(argv: List[str]) -> int:
    as_json = "--json" in argv
    dry = "--dry" in argv
    model, pos, i = None, [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--model":
            model = argv[i + 1] if i + 1 < len(argv) else ""
            i += 1
        elif a.startswith("--model="):
            model = a.split("=", 1)[1]
        elif a not in ("--json", "--dry"):
            pos.append(a)
        i += 1
    if len(pos) != 2 or any(a.startswith("-") for a in pos) or model == "":
        print(USAGE, file=sys.stderr)
        return 2
    from . import session
    try:
        res = session.get(pos[0]).move(pos[1], model, dry)
    except NoSession as e:
        print("aia session: %s" % e, file=sys.stderr)
        return 1
    return _report(res, dry, as_json)


def _copy_main(argv: List[str]) -> int:
    as_json = "--json" in argv
    dry = "--dry" in argv
    pos = [a for a in argv if a not in ("--json", "--dry")]
    if len(pos) != 2 or any(a.startswith("-") for a in pos):
        print(USAGE, file=sys.stderr)
        return 2
    try:
        res = copy(pos[0], pos[1], dry)
    except CopyRefused as e:
        if as_json:
            print(json.dumps({"from": pos[0], "to": pos[1], "dry": dry, "error": str(e)}, ensure_ascii=False))
        else:
            print("aia session: %s" % e, file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(res, ensure_ascii=False))
    else:
        print("%s%s -> %s: copied %s; a fresh conversation, its work home is created when it starts; start it: aia up %s"
              % ("(dry) " if dry else "", res["from"], res["to"], " ".join(res["copied"]) or "nothing", res["to"]))
    return 0
