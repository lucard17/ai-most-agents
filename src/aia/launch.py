"""One builder of the `claude` launch. Every place that starts or restarts a session asks it for the arguments instead
of assembling them: a second `--settings` REPLACES the first, so the layers must be merged into ONE.

Layers, later = more specific = wins:  provider profile  ->  role tiers row (thresholds, 5th value = window)  ->
session settings (recipe `settings`: thresholds, window and model)  ->  explicit flags
(`extra_args`). The model layers: provider profile -> session `model` -> an explicit `--model`; only the session one is
emitted by the builder (`--model <m>`), the others are already on the command line.

The provider profile (`~/.claude/providers/<provider>.json`) may carry a hand-written block
`"aia": {"max_context": {"<model>": tokens}}`: a hard ceiling of the model's window. The builder strips the block before
the profile goes into `--settings`; a requested window above the ceiling is clamped (a warning says so). An OAuth
subscription or plain Claude Code has no table of its own: the ceiling comes from the same rules
`claude.session_window` knows (`rule_ceiling`). Checks are static: no network, no probe call. Pure functions; the only
I/O is reading the profile (`tiers.provider_settings`)."""

from __future__ import annotations

import fnmatch
import json
import os
import shlex
from typing import List, Optional, Sequence

from . import claude, effective, providers, session_settings, tiers

BYPASS = "--dangerously-skip-permissions"
WINDOW = "CLAUDE_CODE_MAX_CONTEXT_TOKENS"
OAUTH = "CLAUDE_CODE_OAUTH_TOKEN"
MANAGED_ENV = (OAUTH, "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE", tiers.ENV, WINDOW)


class Launch:
    def __init__(self):
        self.settings = ""
        self.args: List[str] = []
        self.layers: List[dict] = []
        self.warnings: List[str] = []
        self.errors: List[str] = []

    def layer(self, key: str, value, layer: str) -> None:
        self.layers.append({"key": key, "value": str(value), "layer": layer})


def _int(v) -> Optional[int]:
    try:
        n = int(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def aia_of(program: str, profile: dict) -> dict:
    """Our block of a provider: `<provider>.aia.json` first, else the `aia` block of the profile (the fallback)."""
    own = tiers.provider_aia(program)
    if own:
        return own
    block = profile.get("aia")
    return block if isinstance(block, dict) else {}


def ceiling(aia: dict, model: str) -> Optional[int]:
    table = aia.get("max_context") if isinstance(aia, dict) else None
    return _int(table.get(model)) if isinstance(table, dict) and model else None


def claude_own_rules(cfg: dict, program: str) -> bool:
    """The model's ceiling is the one Claude Code itself knows (`claude.session_window` rules): plain Claude Code, or
    an OAuth subscription (a config-driven provider whose object says `"oauth": true`). A key gateway's window is its
    profile's table — the name rule is not applied there."""
    base = os.path.basename(program or "") or "claude"
    if base == "claude":
        return True
    if not (base.startswith("claude-") and base != "claude-"):
        return False
    sec = providers.provider_object(cfg, base[len("claude-"):])
    return bool(sec.get("oauth"))


def rule_ceiling(cfg: dict, model: str) -> Optional[int]:
    """The ceiling of a model by the static part of the rules `claude.session_window` uses where no provider ceiling
    table exists: a `[1m]` suffix (1M), the config's `context.windows` rows, and the model name — opus, fable, mythos
    are 1M, haiku is 200k; another family (a bare `sonnet` alias) is unknown at launch (the runtime rule sees its
    tokens), so None."""
    if not model:
        return None
    if claude._ends_1m(model):
        return 1_000_000
    rows = (cfg.get("context") or {}).get("windows") or []
    if isinstance(rows, (list, tuple)):
        for row in rows:
            if isinstance(row, (list, tuple)) and len(row) >= 2 and fnmatch.fnmatchcase(model, str(row[0])):
                n = _int(row[1])
                if n:
                    return n
                break
    low = model.lower()
    if any(t in low for t in ("opus", "fable", "mythos")):
        return 1_000_000
    if "haiku" in low:
        return 200_000
    return None


def ceiling_of(cfg: dict, program: str, profile: dict, model: str) -> tuple:
    """(ceiling, source): `table` — the provider's `aia.max_context`; `rule` — the rules of `claude.session_window`
    (an OAuth subscription or plain Claude Code, which have no table of their own); (None, "") — unknown."""
    c = ceiling(aia_of(program, profile), model)
    if c:
        return c, "table"
    if model and claude_own_rules(cfg, program):
        c = rule_ceiling(cfg, model)
        if c:
            return c, "rule"
    return None, ""


ALIASES = ("sonnet", "opus", "haiku")


def resolve_model(model: str, profile: dict) -> str:
    """A Claude Code model alias (`sonnet`, `opus`, `haiku`) -> the real model the provider profile maps it to
    (`ANTHROPIC_DEFAULT_<ALIAS>_MODEL`); the alias itself when the profile says nothing."""
    key = (model or "").strip().lower()
    if key not in ALIASES:
        return model
    real = str((profile.get("env") or {}).get("ANTHROPIC_DEFAULT_%s_MODEL" % key.upper()) or "").strip()
    return real or model


def strip(profile: dict) -> dict:
    return {k: v for k, v in profile.items() if k != "aia"}


def _provider_program(cfg: dict, program: str) -> bool:
    base = os.path.basename(program or "")
    return base.startswith("claude-") and base != "claude-"


def _profile_path(program: str) -> str:
    """The profile file the `claude-<provider>` launcher passes itself (`~/.claude/providers/<p>.json`, or
    $AI_DELEGATE_PROVIDERS_DIR); "" for a plain launcher."""
    base = os.path.basename(program or "")
    if not base.startswith("claude-") or base == "claude-":
        return ""
    d = os.environ.get("AI_DELEGATE_PROVIDERS_DIR") or os.path.expanduser("~/.claude/providers")
    return os.path.realpath(os.path.join(d, base[len("claude-"):] + ".json"))


def _is_own_profile(value: str, program: str, cwd: str = "") -> bool:
    """An explicit `--settings` that is just the launcher's own profile file is the provider layer, not a more specific
    one: the launcher passes the file itself (the command line of a `claude-go` session shows it), so merging it again as
    explicit would override what the builder computed from tiers/recipe (live 2026-12-17: a 1M window fell back to the
    profile's 200000 on restart)."""
    own = _profile_path(program)
    if not own or (value or "").strip().startswith("{"):
        return False
    path = os.path.expanduser(value.strip())
    if cwd and not os.path.isabs(path):
        path = os.path.join(cwd, path)
    return os.path.realpath(path) == own


def any_profile(value: str, cwd: str = "") -> bool:
    """`--settings` pointing at ANY provider's profile file (`~/.claude/providers/<p>.json`): the live command line of a
    `claude-<p>` session shows it, but it belongs to the launcher that was, not to the one the session returns on — keeping
    it would bring the old provider's address and model back (live 2026-12-17: a session switched to plain claude came
    back on the Go profile). The builder adds the profile of the program it builds for."""
    v = (value or "").strip()
    if not v or v.startswith("{"):
        return False
    d = os.path.realpath(os.environ.get("AI_DELEGATE_PROVIDERS_DIR") or os.path.expanduser("~/.claude/providers"))
    path = os.path.expanduser(v)
    if cwd and not os.path.isabs(path):
        path = os.path.join(cwd, path)
    path = os.path.realpath(path)
    # the proxy/TZ file `bin/claude-compat` writes for its own launch, `<providers dir>/<provider>/claude-settings.json`: kept in
    # a recipe it outlives the provider folder (a renamed provider), and the launcher that sees a `--settings` adds none
    own = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "providers")
    if os.path.basename(path) == "claude-settings.json" and os.path.dirname(os.path.dirname(path)) == os.path.realpath(own):
        return True
    return os.path.dirname(path) == d and path.endswith(".json") and not path.endswith(".aia.json")


def old_provider_settings(value: str, programs, cwd: str = "") -> bool:
    """A `--settings` that belongs to a provider the session ran on: its profile file, or an inline snapshot the builder wrote
    for one of `programs` (the provider launchers of the config). On a command line it is the launch that was — the new
    launch gets its own from the builder (live 2026-12-17: a session set to plain claude came back on Go because the inline
    Go snapshot of its old command line was kept as the person's explicit layer)."""
    if any_profile(value, cwd):
        return True
    return any(generated_settings(value, p, cwd) for p in programs if p)


# What the RECORDER takes from a live command line into the recipe's `args` (the migration: the one place a command line is
# read; a return is built from the recipe and never looks at the process — docs/session-lifecycle.md). The line records the
# launch that WAS, so what the builder, the recipe or the role owns is not copied; everything else is the person's own and
# is carried unchanged — including a flag this plugin has never heard of (unknown flags are KEPT; only the OWNED set is
# rebuilt).
#   ALWAYS_REBUILT   — never carried: the conversation id (`--resume` and its kin come from the recipe's session id), and
#                      the trailing prompt (a positional is the launch prompt of that start, not repeated).
#   REBUILT_IF_DERIVED — not carried only when the builder generates it: `--settings` that is a provider profile file or a
#                      snapshot of a configured provider's / plain claude's managed keys; `--model` when the call, the
#                      session's `model` setting or the editor's applied model decides it. A hand-written `--settings`
#                      (inline JSON or a file that is not a provider profile) and a `--model` nobody declared stay.
#   IDENTITY         — `-n`, `--name`, `--agent`: read into the recipe's `agent` and the name, not into `args`; a return
#                      writes them again from the recipe.
#   the bypass flag  — is not owned: a provider needs it, a person may have typed it; it is carried once and added when the
#                      config asks for it (a restart refuses only when it was lost).
ALWAYS_REBUILT = frozenset({"--session-id", "--resume", "-r", "--continue", "-c"})
REBUILT_IF_DERIVED = frozenset({"--settings", "--model"})
IDENTITY = frozenset({"-n", "--name", "--agent"})
OWNED = ALWAYS_REBUILT | REBUILT_IF_DERIVED | IDENTITY
# flags of `claude` that take a value (`claude --help`): the value is carried with the flag (it is not the trailing prompt)
_ONE = ("-n", "--name", "--agent", "--agents", "--model", "--permission-mode", "--append-system-prompt",
        "--append-system-prompt-file", "--system-prompt", "--system-prompt-file", "--fallback-model", "--setting-sources",
        "--plugin-dir", "--plugin-url", "--permission-prompt-tool", "--permission-prompts", "--max-turns", "--output-format",
        "--input-format", "--effort", "--debug-file", "--json-schema", "--max-budget-usd", "--autocompact", "--environment",
        "--system-prompt-snapshot", "--remote-control-session-name-prefix")
# flags that take SEVERAL values (`--add-dir /a /b`): every following token that is not a flag belongs to it
_MANY = ("--add-dir", "--allowed-tools", "--disallowed-tools", "--tools", "--mcp-config", "--betas", "--file")


def _camel(flag: str) -> str:
    parts = flag[2:].split("-")
    return "--" + parts[0] + "".join(p.capitalize() for p in parts[1:])


TAKES_MANY = frozenset(_MANY) | frozenset(_camel(f) for f in _MANY if "-" in f[2:])
TAKES = frozenset(_ONE) | frozenset(_camel(f) for f in _ONE if f.startswith("--") and "-" in f[2:]) | TAKES_MANY
_DROP_VALUE = frozenset({"--session-id"})          # dropped with its value
_DROP_OPTIONAL = frozenset({"--resume", "-r"})     # dropped with its value only if one follows (alone it opens the picker)
# flags of `claude` with an OPTIONAL value (`--debug [filter]`): a following token that is not a flag is their value;
# alone (or before a flag) they are carried without one. `--resume`/`-r` are dropped above, not carried.
_OPTIONAL = ("-d", "--debug", "--cloud", "--from-pr", "--prompt-suggestions", "--remote-control", "--teleport", "-w",
             "--worktree")
OPTIONAL = frozenset(_OPTIONAL) | frozenset(_camel(f) for f in _OPTIONAL if f.startswith("--") and "-" in f[2:])


def person_settings(value: str, programs, cwd: str = "", builder_env=None, cfg=None) -> Optional[str]:
    """What of an INLINE `--settings` value is the person's (or the project's), not the builder's: a key is taken out only
    when its value EQUALS what the builder gives for it — the value in a configured provider's profile (top-level keys and
    env keys: `apiKeyHelper`, `model`, `ANTHROPIC_BASE_URL`…), or, for a managed env key (thresholds, autocompact, window),
    a value in `builder_env` (a dict, or a list of dicts: what the builder would write for this session now, as each
    configured program). A key the builder would not set, or set to
    another value, is kept. The rest, compact JSON, is returned (None — nothing left). A file path, or text that is not a
    JSON object, is returned as it is: the path stays a path."""
    if not isinstance(value, str) or value.strip()[:1] != "{":
        return value
    try:
        data = _load(value, cwd)
    except ValueError:
        return value
    profiles = [strip(providers.profile_for(p, cfg)) for p in programs if p]
    envs = [builder_env] if isinstance(builder_env, dict) else list(builder_env or [])

    def same(a, b) -> bool:
        return a == b or str(a) == str(b)

    rest = {}
    for k, v in data.items():
        if k == "env" and isinstance(v, dict):
            kept = {}
            for ek, ev in v.items():
                if ek in MANAGED_ENV and any(ek in be and same(be[ek], ev) for be in envs):
                    continue
                if any(ek in (pr.get("env") or {}) and same(pr["env"][ek], ev) for pr in profiles):
                    continue
                kept[ek] = ev
            if kept:
                rest["env"] = kept
        elif k == "enabledPlugins":
            continue  # the builder's own plugin switches (agent / session `plugins`): rebuilt at every launch
        elif not any(k in pr and same(pr[k], v) for pr in profiles):
            rest[k] = v
    return json.dumps(rest, separators=(",", ":")) if rest else None


def without_derived(args: Sequence[str], programs, cwd: str = "") -> List[str]:
    """`args` without the `--settings` the builder generates (a provider profile file, an inline snapshot of one of
    `programs`); a hand-written one stays."""
    out, i, args = [], 0, list(args)
    while i < len(args):
        a = args[i]
        if a == "--settings" and i + 1 < len(args) and old_provider_settings(args[i + 1], programs, cwd):
            i += 2
        elif a.startswith("--settings=") and old_provider_settings(a[len("--settings="):], programs, cwd):
            i += 1
        else:
            out.append(a)
            i += 1
    return out


def carried(args: Sequence[str], programs=(), cwd: str = "", drop_model: bool = False, wrapper=(),
            subtract: Optional[dict] = None, skipped: Optional[list] = None, cfg=None) -> List[str]:
    """The part of a command line (without the program) that is the person's own: everything but the OWNED set above.
    `programs` — the launchers whose generated `--settings` are old snapshots; `drop_model` — the model is declared
    elsewhere, so the `--model` is not carried; `wrapper` — bare flags the shell's wrapper adds again by itself;
    `subtract` (the recorder's first reading of a live line: a dict or list of dicts, what the builder writes into the env)
    — take the builder's own keys out of an inline `--settings`, by value (`person_settings`). A flag without a value is carried once. A value flag whose next token is
    another flag (or nothing) is NOT carried — it would eat that flag at a return; its name goes to `skipped`."""
    out, i, args = [], 0, list(args)
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--model" or a.startswith("--model="):
            if drop_model:
                i += 0 if "=" in a else 1
                continue
        if a == "--settings" or a.startswith("--settings="):
            joined = a != "--settings"
            val = a[len("--settings="):] if joined else (args[i] if i < len(args) else None)
            if not joined:
                i += 1 if val is not None else 0
            if val is None:
                out.append(a)
                continue
            if any_profile(val, cwd) if subtract is not None else old_provider_settings(val, programs, cwd):
                continue
            if subtract is not None:
                val = person_settings(val, programs, cwd, subtract, cfg)
                if val is None:
                    continue
            out += ["--settings=" + val] if joined else [a, val]
            continue
        if a in _DROP_VALUE:
            i += 1
            continue
        if a in _DROP_OPTIONAL:
            if i < len(args) and not args[i].startswith("-"):
                i += 1
            continue
        if a in ("--continue", "-c") or any(a.startswith(d + "=") for d in _DROP_VALUE | _DROP_OPTIONAL):
            continue
        if a in OPTIONAL:
            val = args[i] if i < len(args) and not args[i].startswith("-") else None
            if val is not None:
                i += 1
            out += [a, val] if val is not None else [a]
            continue
        if a in TAKES:
            vals = []
            while i < len(args) and not args[i].startswith("-") and (not vals or a in TAKES_MANY):
                vals.append(args[i])
                i += 1
            if not vals:
                if skipped is not None:
                    skipped.append(a)
                continue
            out += [a] + vals
            continue
        if a.startswith("-"):
            if a not in out and a not in wrapper:  # a wrapper may add the flag again on every return
                out.append(a)
        # a positional is the launch prompt: not repeated
    return out


def split_settings(args: Sequence[str]) -> tuple:
    """(args without any `--settings`, the values of those). Both `--settings V` and `--settings=V`."""
    out, vals, i = [], [], 0
    args = list(args)
    while i < len(args):
        a = args[i]
        if a == "--settings":
            if i + 1 < len(args):
                vals.append(args[i + 1])
            i += 2
        elif a.startswith("--settings="):
            vals.append(a[len("--settings="):])
            i += 1
        else:
            out.append(a)
            i += 1
    return out, vals


def _load(value: str, cwd: str = "") -> dict:
    """An explicit `--settings`: inline json or a json file (a relative path is the session's, from `cwd`). ValueError when
    it is neither; the text of an inline value is never repeated (it may hold a key)."""
    text = value.strip()
    if not text.startswith("{"):
        path = os.path.expanduser(value)
        if cwd and not os.path.isabs(path):
            path = os.path.join(cwd, path)
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except OSError as e:
            raise ValueError("--settings %s: %s" % (value[:60], e.strerror or e))
        what = "--settings %s" % value[:60]
    else:
        what = "--settings inline json (%d characters)" % len(value)
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ValueError("%s: not json (invalid at position %s)" % (what, getattr(e, "pos", "?")))
    if not isinstance(data, dict):
        raise ValueError("%s: not a json object" % what)
    return data


def generated_settings(value: str, program: str, cwd: str = "") -> bool:
    """An inline `--settings` JSON the builder itself could have written — the provider profile plus our managed env
    keys (thresholds, autocompact, window). It is an old snapshot, not the person's explicit layer."""
    if not isinstance(value, str) or value.strip()[:1] != "{":
        return False
    profile = strip(tiers.provider_settings(program))
    try:
        data = _load(value, cwd)
    except ValueError:
        return False
    if not data:
        return False
    allowed_env = set(MANAGED_ENV) | set((profile.get("env") or {}).keys())
    for k, v in data.items():
        if k == "env":
            if not isinstance(v, dict) or not set(v) <= allowed_env or not (set(v) & set(MANAGED_ENV)):
                return False
        elif k not in profile and k != "enabledPlugins":
            return False
    return True


def _raw(value: str, cwd: str) -> dict:
    try:
        return _load(value, cwd)
    except ValueError:
        return {}


def _merge(base: dict, top: dict) -> dict:
    """Deep merge, `top` wins; lists and scalars are replaced."""
    out = dict(base)
    for k, v in top.items():
        out[k] = _merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def without_model(args: Sequence[str]) -> List[str]:
    """The args without any `--model <v>` / `--model=<v>` pair."""
    out, i, args = [], 0, list(args)
    while i < len(args):
        a = args[i]
        if a == "--model":
            i += 2
        elif a.startswith("--model="):
            i += 1
        else:
            out.append(a)
            i += 1
    return out


def flag_model(args: Sequence[str]) -> str:
    return _flag_value(args, "--model")


def _flag_value(args: Sequence[str], flag: str) -> str:
    args = list(args)
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(flag + "="):
            return a[len(flag) + 1:]
    return ""


DEFAULT_INNER = "claude-capped"          # what a wrapper runs when `AIA_INNER` is unset: plain claude under a memory cap
LEAK = ("AIA_INNER", "AIA_IDENTITY")      # the variables of this launch: never inherited from the process that starts it


def compose(identity: Optional[str], program: Optional[str], args: Sequence[str] = ()) -> List[str]:
    """The program and its arguments as one command. With an identity: `AIA_INNER=<provider program> AIA_IDENTITY=<identity>
    <identity wrapper> <args>` — both variables always set explicitly (plain claude runs `claude-capped`), so nothing is
    inherited from whoever starts it; the wrapper ends with an `exec` of the program named by `AIA_INNER`, and
    `AIA_IDENTITY` survives an inner provider wrapper that sets `AIA_LAUNCHER` itself. Without: `<program> <args>` exactly
    as before. Join with `shell_join` (an assignment word must not be quoted as a whole). Names only; a wrapper is never read."""
    prog = program or "claude"
    if not identity:
        return [prog] + list(args)
    inner = DEFAULT_INNER if prog == "claude" else prog
    return ["AIA_INNER=" + inner, "AIA_IDENTITY=" + identity, identity] + list(args)


def shell_join(words: Sequence[str]) -> str:
    """A shell line from `compose` words: leading `AIA_INNER=`/`AIA_IDENTITY=` assignments keep their name bare and quote
    only the value (a path with a space stays one value); every other word is quoted whole."""
    out = []
    for w in words:
        k, eq, v = w.partition("=")
        out.append(k + "=" + shlex.quote(v) if eq and k in LEAK else shlex.quote(w))
    return " ".join(out)


def unset_prefix(identity: Optional[str]) -> str:
    """`unset AIA_INNER AIA_IDENTITY && ` for a typed launch WITHOUT an identity when this process carries them (it is
    a session on an identity, or a tmux server started from one: a new tab inherits them); "" otherwise."""
    if identity or not any(k in os.environ for k in LEAK):
        return ""
    return "unset %s && " % " ".join(LEAK)


NO_BG = "CLAUDE_CODE_DISABLE_AGENT_VIEW"   # Claude Code: no `/background`, `--bg`, `claude agents`, on-demand daemon


def no_bg_prefix(cfg: Optional[dict], name: str) -> str:
    """`CLAUDE_CODE_DISABLE_AGENT_VIEW=1 ` for the line typed into an INTERACTIVE tab (`aia tab open`, the return after
    a restart): inside the tab `/background` is refused, so the role is not sent to the background (where Claude Code
    closes an idle session after an hour). Only this process: `claude --bg`, `claude agents --json` of the tools and the
    provider's settings never carry it. `tab.block_bg: false` turns it off, `tab.bg_allowed` (name globs) keeps it off
    for those sessions; "" then."""
    tab = (cfg or {}).get("tab") or {}
    if not tab.get("block_bg", True):
        return ""
    if any(fnmatch.fnmatchcase(name or "", str(g)) for g in tab.get("bg_allowed") or []):
        return ""
    return NO_BG + "=1 "


def runner(identity: Optional[str], program: Optional[str]) -> tuple:
    """(program to run, env to set) of a launch that is not typed into a shell (`claude --bg`). With an identity: the
    wrapper with `AIA_INNER` and `AIA_IDENTITY` set; without: the program, and both variables removed (value `None`)."""
    prog = program or "claude"
    if not identity:
        return prog, {k: None for k in LEAK}
    return identity, {"AIA_INNER": DEFAULT_INNER if prog == "claude" else prog, "AIA_IDENTITY": identity}


def real_bypass(cfg: dict, rec: Optional[dict]) -> Optional[bool]:
    """What a session of this recipe really runs with: True when its recipe args or the config's `tab.bg_args` have the
    bypass flag (for the panel and `aia launch show`), else None."""
    on = BYPASS in ((rec or {}).get("args") or []) or BYPASS in ((cfg.get("tab") or {}).get("bg_args") or [])
    return True if on else None


def provider_plugins(cfg: dict, program: str) -> Optional[dict]:
    """`enabledPlugins` of the provider's own Claude config dir ({name: bool}); None when the file or key is absent.
    Names only. The base of the plugin layers (docs/session-settings.md)."""
    from . import provider_dir
    d = providers.claude_dir_for(cfg, program) if program and program != "claude" else ""
    d = d or provider_dir.main_claude_dir()
    try:
        with open(os.path.join(d, "settings.json"), encoding="utf-8") as f:
            ep = json.load(f).get("enabledPlugins")
    except (OSError, ValueError, AttributeError):
        return None
    return {str(k): bool(v) for k, v in sorted(ep.items())} if isinstance(ep, dict) else None


def plugin_layers(cfg: dict, name: str, program: str, settings: Optional[dict] = None) -> dict:
    """The effective plugins with their sources: provider's map <- the agent manifest's `plugins` <- the session's
    `plugins`. -> {name: {"value": bool, "source": "provider"|"agent"|"session", "base": bool}}; `base` is the provider's own
    value (absent = off). Only names an upper layer touches or the provider lists."""
    prov = provider_plugins(cfg, program) or {}
    out = {k: {"value": v, "source": "provider", "base": v} for k, v in prov.items()}
    for src, layer in (("agent", session_settings.agent_plugins(name, cfg)),
                       ("session", session_settings.plugins_in(settings))):
        for k, v in layer.items():
            out[k] = {"value": v, "source": src, "base": bool(prov.get(k))}
    return out


def build(cfg: dict, name: str, program: str, *,
          settings: Optional[dict] = None, extra_args: Sequence[str] = (), bypass: Optional[bool] = None,
          via_shell: bool = False, strict: bool = False, have: Sequence[str] = (), cwd: str = "") -> Launch:
    """`extra_args` — the caller's flags (the explicit layer): every `--settings` in them is merged into the one, the
    explicit one winning; `--model` there picks the ceiling. `cwd` — the session's directory (a relative `--settings` file is looked up there). `have` — flags already on the command line that the caller
    keeps itself (not emitted): they count for the `--model` and bypass checks.
    `bypass`: True — the session needs `--dangerously-skip-permissions`: added once, unless `extra_args` has it or
    `via_shell` and `restart.wrapper_adds` says the shell's `claude` wrapper adds it (a command typed in a shell, plain
    `claude` only; a binary started directly never has the wrapper). None — not decided here.
    Static check: a provider launcher with a profile, when the config wants bypass (`tab.bg_args`) and the flag is not
    there, is a warning; `strict` (restart run) makes it an error."""
    b = Launch()
    base = os.path.basename(program or "") or "claude"
    profile = providers.profile_for(program, cfg, name)
    provider = _provider_program(cfg, program)
    listed = base in set(providers.table(cfg).values())
    if provider and listed and not profile:
        b.warnings.append("%s: no provider profile (~/.claude/providers/%s.json) — nothing of its address and model is "
                          "merged into the launch" % (base, base[len("claude-"):]))
    if provider:
        b.layer("provider", base, "provider")
    env_over: dict = {}
    rest, explicit = split_settings(extra_args)
    explicit = [v for v in explicit if not _is_own_profile(v, program, cwd)]
    model = str(profile.get("model") or (profile.get("env") or {}).get("ANTHROPIC_MODEL") or "")
    mlayer = "provider"
    smodel = session_settings.model_in(settings)
    # the agent manifest's `session` dict: the default under the session's own settings (docs/agent.md)
    alayer, awarn = session_settings.agent_layer(name, cfg) if name else ({}, [])
    b.warnings += awarn
    amodel = session_settings.model_in(alayer)
    emit_model = ""
    if _flag_value(list(have) + rest, "--model"):
        model, mlayer = _flag_value(list(have) + rest, "--model"), "flag"
    elif smodel:
        model, mlayer, emit_model = smodel, "session", smodel
    elif amodel:
        model, mlayer, emit_model = amodel, "agent", amodel
    model = resolve_model(model, profile)
    if model:
        b.layer("model", model, mlayer)
    # thresholds: percentages of the applied window; the session's own setting wins over the role row
    t, tsrc = effective.tiers(cfg, name, settings=settings or {}, fallback=False)
    tlayer = {"session": "session", "agent": "agent", "role": "tiers"}.get(tsrc, "tiers")
    if t:
        t = tuple(t)
        env_over["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] = str(t[2])
        env_over[tiers.ENV] = "%d %d %d" % t
        b.layer("thresholds", "%d %d %d" % t, tlayer)
    # window: session setting > tiers row > the model's ceiling > the profile's own
    ceil, csrc = ceiling_of(cfg, program, profile, model)
    if ceil:
        b.layer("ceiling", str(ceil), csrc)
    own = _int((profile.get("env") or {}).get(WINDOW))
    window, layer = None, ""
    sw = session_settings.window_in(settings)
    aw = session_settings.window_in(alayer)
    if sw:
        window, layer = sw, "session"
    elif aw:
        window, layer = aw, "agent"
    elif tiers.window(cfg, name):
        window, layer = tiers.window(cfg, name), "tiers"
    elif ceil and csrc == "table":
        window, layer = ceil, "provider"  # a gateway's table is also its default window
    elif own:
        window, layer = own, "provider"
    if window and ceil and window > ceil:
        b.warnings.append("window %d requested, %d applied: ceiling of %s" % (window, ceil, model))
        window = ceil
    if profile and model and not ceil and window:
        b.warnings.append("the profile's model %s has no known ceiling (aia.max_context) — the window is not checked"
                          % model)
    if window:
        b.layer("window", window, layer)
        if window != own:
            env_over[WINDOW] = str(window)
    elif model:
        b.layer("window", "Claude Code", "rule" if ceil else "default")
    if profile and profile.get("apiKeyHelper"):  # a provider key must win: the account token of the user settings would only warn
        env_over[OAUTH] = ""
    parsed = []
    for v in explicit:
        try:
            parsed.append(strip(_load(v, cwd)))
        except ValueError as e:
            b.errors.append(str(e))
    # plugins: only the names whose effective value differs from the provider's own map go into the one --settings
    pl = plugin_layers(cfg, name, program, settings) if name else {}
    plugin_diff = {k: e["value"] for k, e in sorted(pl.items()) if e["source"] != "provider" and e["value"] != e["base"]}
    for k, v in plugin_diff.items():
        b.layer("plugin", "%s=%s" % (k, "on" if v else "off"), pl[k]["source"])
    merge_needed = bool(env_over or plugin_diff or (parsed and profile) or len(parsed) > 1 or
                        any("aia" in _raw(v, cwd) for v in explicit))
    if merge_needed:  # nothing to add -> no --settings: a provider launcher passes its own profile
        data = strip(profile)
        data["env"] = dict(data.get("env") or {}, **env_over)
        if not data["env"]:
            del data["env"]
        if plugin_diff:
            data["enabledPlugins"] = dict(data.get("enabledPlugins") or {}, **plugin_diff)
        for top in parsed:
            data = _merge(data, top)
        b.settings = json.dumps(data, separators=(",", ":"))
        b.args += ["--settings", b.settings]
    else:
        if "aia" in profile and not explicit:
            b.warnings.append("the wrapper passes the raw profile with the aia block of %s — keep ours in %s.aia.json" %
                              (base, base[len("claude-"):]))
        for v in explicit:  # one explicit settings and nothing to merge: as the caller gave it
            b.args += ["--settings", v]
        if parsed:
            b.settings = json.dumps(parsed[0], separators=(",", ":"))
    extra = rest
    # the shell's `claude` wrapper stands for plain `claude` only, and only for a command typed in a shell (restart.py)
    adds = via_shell and base == "claude" and BYPASS in set((cfg.get("restart") or {}).get("wrapper_adds") or [])
    if BYPASS in extra or BYPASS in have:
        b.layer("bypass", "on", "flag")
    elif bypass and not adds:
        b.args.append(BYPASS)  # before the caller's arguments: the last of them may be a prompt
        b.layer("bypass", "on", "flag")
    elif bypass:
        b.layer("bypass", "by the launcher's wrapper", "provider")
    if emit_model:
        b.args += ["--model", emit_model]  # the alias as given: Claude Code maps it itself
    b.args += extra
    wants = BYPASS in set((cfg.get("tab") or {}).get("bg_args") or [])
    if provider and profile and wants and BYPASS not in b.args and BYPASS not in have:
        msg = ("%s: a provider launcher runs without %s and nothing adds it — the session will stop at permission "
               "questions" % (base, BYPASS))
        (b.errors if strict else b.warnings).append(msg)
    return b
